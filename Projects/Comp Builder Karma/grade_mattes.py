'''
Builds the inside of a GradeMattes group: copies every puzzle matte layer from the upstream lighting Reads into the comp stream,
adds one layer per lighting pass holding that pass's alpha in red (e.g. char01_matte.red), and adds a puzzle_sky layer that covers
everything the solid passes don't.
'''

import re

import nuke

READ_KNOBS = ('file', 'first', 'last', 'origfirst', 'origlast', 'before', 'after', 'on_error')
SOLID_PASS_RE = re.compile(r'/((?:env|prop|char)[^/]*)/lightgroups/')
PASS_RE = re.compile(r'/([^/]+)/lightgroups/')
VERSION_RE = re.compile(r'/v(\d+)/')
MATTE_PASS_RE = re.compile(r'/((?:char|prop)[^/]*|env)/lightgroups/')


def on_create(group: nuke.Node) -> None:
    '''
    onCreate entry point for the GradeMattes group.
    Builds straight away, or waits until the script has finished loading if it is called while a script is still opening.
    '''
    try:
        nuke.root().name()
    except ValueError:
        build_after_script_load(group.name())
    else:
        build(group)


def build_after_script_load(group_name: str) -> None:
    '''
    Registers a one-off onScriptLoad callback that builds the named group once the script is loaded, then removes itself.
    '''
    def run() -> None:
        nuke.removeOnScriptLoad(run)
        group = nuke.toNode(group_name)
        if group:
            build(group)
    nuke.addOnScriptLoad(run)


def build(group: nuke.Node) -> None:
    '''
    (Re)builds the group's internals from the Reads upstream of it:
    1. points the internal puzzleMatteSource Read at the Read that carries puzzle mattes
    2. rebuilds one Copy per puzzle layer, one <pass>_matte layer per lighting pass, then the puzzle_sky layer
    3. sets any downstream WriteTank to write all channels
    Leaves the internals as they are if no puzzle layers are found.
    '''
    root_reads = find_upstream_reads(group)
    pass_read = find_matte_read(root_reads)
    solid_reads = find_solid_reads(root_reads)
    pass_reads = find_pass_reads(root_reads)

    with group:
        comp = nuke.toNode('comp')
        source = nuke.toNode('puzzleMatteSource')
        output = nuke.toNode('Output1')
        if pass_read:
            copy_read_knobs(pass_read, source)
        layers = sorted({c.split('.')[0] for c in source.channels() if c.lower().startswith('puzzle') and not c.startswith('puzzle_sky')})
        if layers:
            delete_built_nodes()
            tail = build_layer_copies(comp, source, layers)
            tail = build_pass_alphas(comp, tail, pass_reads)
            tail = build_puzzle_sky(comp, source, tail, solid_reads)
            output.setInput(0, tail)
            output.setYpos(tail.ypos() + 100)

    set_write_tank_channels(group)


def find_upstream_reads(node: nuke.Node) -> list:
    '''
    Walks every input (including hidden inputs) upstream of node and collects the Read nodes found.
    Disabled Reads and Reads with an error (such as a missing file) are skipped, so they don't end up in the mattes.
    Returns them sorted by file path.
    '''
    reads = []
    pending = list(node.dependencies(nuke.INPUTS | nuke.HIDDEN_INPUTS))
    seen = set()
    while pending:
        n = pending.pop()
        if n.fullName() in seen:
            continue
        seen.add(n.fullName())
        if n.Class() == 'Read' and not n['disable'].value() and not n.hasError():
            reads.append(n)
        pending.extend(n.dependencies(nuke.INPUTS | nuke.HIDDEN_INPUTS))
    return sorted(reads, key=lambda n: n['file'].value())


def find_matte_read(reads: list) -> nuke.Node:
    '''
    Picks the Read to source puzzle mattes from, out of the char, prop and env passes that have puzzle channels.
    Only the ones at the highest lighting version among them are considered, so the mattes match the latest render,
    then a char pass is picked first, then env, then prop.
    Returns None if no char, prop or env pass has puzzle channels.
    '''
    puzzle_reads = [
        n for n in reads
        if MATTE_PASS_RE.search(n['file'].value()) and any(c.lower().startswith('puzzle') for c in n.channels())
    ]
    if not puzzle_reads:
        return None
    latest = max(read_version(n) for n in puzzle_reads)
    puzzle_reads = [n for n in puzzle_reads if read_version(n) == latest]

    def pass_name(n: nuke.Node) -> str:
        return MATTE_PASS_RE.search(n['file'].value()).group(1)

    return (
        next((n for n in puzzle_reads if pass_name(n).startswith('char')), None)
        or next((n for n in puzzle_reads if pass_name(n) == 'env'), None)
        or next(iter(puzzle_reads), None)
    )


def read_version(read: nuke.Node) -> int:
    '''
    Returns the lighting version from the /v###/ folder in the Read's file path, or 0 if there isn't one.
    '''
    match = VERSION_RE.search(read['file'].value())
    return int(match.group(1)) if match else 0


def find_solid_reads(reads: list) -> dict:
    '''
    Finds the solid passes among the Reads: any pass whose folder name before /lightgroups/ starts with env, prop or char.
    Returns {passName: read}, keeping the Read with the highest lighting version per pass.
    '''
    solid_reads = {}
    for n in reads:
        match = SOLID_PASS_RE.search(n['file'].value())
        if match and (match.group(1) not in solid_reads or read_version(n) > read_version(solid_reads[match.group(1)])):
            solid_reads[match.group(1)] = n
    return solid_reads


def find_pass_reads(reads: list) -> dict:
    '''
    Finds every lighting pass among the Reads: the folder name before /lightgroups/ in the file path, skipping _raw passes.
    Returns {passName: read}, keeping the Read with the highest lighting version per pass.
    '''
    pass_reads = {}
    for n in reads:
        match = PASS_RE.search(n['file'].value())
        if match and not match.group(1).endswith('_raw') and (match.group(1) not in pass_reads or read_version(n) > read_version(pass_reads[match.group(1)])):
            pass_reads[match.group(1)] = n
    return pass_reads


def copy_read_knobs(from_read: nuke.Node, to_read: nuke.Node) -> None:
    '''
    Copies the file and frame range knobs in READ_KNOBS from one Read to another, and sets the target's colorspace to scene_linear.
    '''
    for name in READ_KNOBS:
        to_read[name].setValue(from_read[name].value())
    to_read['colorspace'].setValue('scene_linear')


def delete_built_nodes() -> None:
    '''
    Deletes the nodes a previous build created in the current group context (Copy, Expression, Merge2, and every Read
    except puzzleMatteSource), so a rebuild starts clean.
    '''
    for n in nuke.allNodes('Copy') + nuke.allNodes('Expression') + nuke.allNodes('Merge2') + [n for n in nuke.allNodes('Read') if n.name() != 'puzzleMatteSource']:
        nuke.delete(n)


def build_layer_copies(comp: nuke.Node, source: nuke.Node, layers: list) -> nuke.Node:
    '''
    Chains one Copy per puzzle layer, copying that layer from source into the comp stream.
    Returns the last Copy.
    '''
    tail = comp
    for i, layer in enumerate(layers):
        copy = nuke.nodes.Copy(inputs=[tail, source], xpos=comp.xpos(), ypos=comp.ypos() + 100 + i * 60)
        copy['from0'].fromScript('none')
        copy['to0'].fromScript('none')
        copy['channels'].fromScript(layer)
        copy['label'].setValue(layer)
        tail = copy
    return tail


def build_pass_alphas(comp: nuke.Node, tail: nuke.Node, pass_reads: dict) -> nuke.Node:
    '''
    For each lighting pass, adds a Read of that pass named after the pass and a Copy that puts its alpha into the red
    channel of a <pass>_matte layer, chained onto the comp stream.
    The matte goes in red, not alpha, because the farm's EXR to PNG conversion would otherwise take a <pass>_matte.A
    channel as the image's alpha and break the review mov.
    Returns the last Copy, or the given tail unchanged if there are no passes.
    '''
    for pass_name, pass_read in pass_reads.items():
        ypos = tail.ypos() + 60
        alpha_read = nuke.nodes.Read(name=pass_name, xpos=comp.xpos() - 200, ypos=ypos - 40)
        copy_read_knobs(pass_read, alpha_read)

        layer = pass_name + '_matte'
        nuke.Layer(layer, [layer + '.red'])
        copy = nuke.nodes.Copy(inputs=[tail, alpha_read], xpos=comp.xpos(), ypos=ypos)
        copy['from0'].fromScript('rgba.alpha')
        copy['to0'].fromScript(layer + '.red')
        copy['label'].setValue(layer)
        tail = copy
    return tail


def build_puzzle_sky(comp: nuke.Node, source: nuke.Node, tail: nuke.Node, solid_reads: dict) -> nuke.Node:
    '''
    Builds the puzzle_sky layer: a skyAlpha_ Read per solid pass, their alphas added together,
    copied into puzzle_sky.red and inverted, so puzzle_sky covers everything no solid pass covers.
    Returns the new tail, or the given tail unchanged if there are no solid passes.
    '''
    alpha_reads = []
    for i, (pass_name, solid_read) in enumerate(solid_reads.items()):
        alpha_read = nuke.nodes.Read(name='skyAlpha_' + pass_name, xpos=source.xpos() + 150 + i * 120, ypos=source.ypos())
        copy_read_knobs(solid_read, alpha_read)
        alpha_reads.append(alpha_read)
    if not alpha_reads:
        return tail

    alpha_merge = nuke.nodes.Merge2(xpos=alpha_reads[0].xpos(), ypos=source.ypos() + 140)
    alpha_merge['operation'].fromScript('plus')
    for index, alpha_read in enumerate(alpha_reads):
        alpha_merge.setInput(index if index < 2 else index + 1, alpha_read)

    nuke.Layer('puzzle_sky', ['puzzle_sky.red', 'puzzle_sky.green', 'puzzle_sky.blue', 'puzzle_sky.alpha'])
    alpha_copy = nuke.nodes.Copy(inputs=[tail, alpha_merge], xpos=comp.xpos(), ypos=tail.ypos() + 60)
    alpha_copy['from0'].fromScript('rgba.alpha')
    alpha_copy['to0'].fromScript('puzzle_sky.red')
    alpha_copy['label'].setValue('solid alpha')

    sky = nuke.nodes.Expression(inputs=[alpha_copy], xpos=comp.xpos(), ypos=alpha_copy.ypos() + 60)
    sky['channel0'].fromScript('puzzle_sky.red -puzzle_sky.green -puzzle_sky.blue -puzzle_sky.alpha')
    sky['expr0'].setValue('clamp(1 - puzzle_sky.red)')
    sky['label'].setValue('puzzle_sky')
    return sky


def set_write_tank_channels(group: nuke.Node) -> None:
    '''
    Walks downstream of the group and sets every WriteTank it reaches to write all channels, so the puzzle layers get rendered.
    '''
    pending = list(group.dependent())
    seen = set()
    while pending:
        node = pending.pop()
        if node.fullName() in seen:
            continue
        seen.add(node.fullName())
        if node.Class() == 'WriteTank':
            if node['channels'].value() != 'all':
                print('%s: setting %s channels from %s to all' % (group.name(), node.name(), node['channels'].value()))
                node['channels'].fromScript('all')
        else:
            pending.extend(node.dependent())
