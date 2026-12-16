'''
Headless auto comp for a shot: saves a new light lighting WIP Nuke script, builds the comp with compBuilderKarma
from the latest lighting version, points the WriteTank at the review publish path, and sends the render to the farm.
'''

import os
import glob
import re
from pathlib import Path
from optparse import OptionParser
import nuke
import sgtk

import shotgun_utils
import compBuilderKarma
from nuke_pipeline import artist_api


def main() -> None:
    '''
    Parses -s/--shot and -f/--frames, bootstraps tk-nuke if needed, then creates, builds, saves and submits the auto comp.
    '''
    p = OptionParser()
    p.add_option("-s", "--shot", dest='shot', action='store')
    p.add_option("-f", "--frames", dest='frames', action='store')
    p.add_option("-d", "--description", dest='description', action='store')

    usage = 'create_auto_comp.py usage:\n\n'
    usage += '-s --shot shot_code eg: pl_060 (required)\n'
    usage += '-f --frames frame total eg: 1-100 (required)\n'
    usage += '-d --description a comment for shotgun\n'
    usage += 'example: create_auto_comp.py -s pl_060 -f "1-100" -d "qc check of shot"\n'

    # E.g. rez env s126 nuke_pipeline nuke -- bash -c '$NUKE_BIN -t -- create_auto_comp.py -f "1001-1100" -s tst04_070'

    opts, args = p.parse_args()

    if not opts.shot or not opts.frames:
        p.error("Missing required arguments (-s, -f).")

    tk = shotgun_utils.get_tk()

    if not sgtk.platform.current_engine() and not os.environ.get('SHOTGUN_INIT_RUN') and os.environ.get("SHOTGUN_PROJECT"):
        print("Trying to bootstrap tk-nuke")
        shotgun_utils.auth.bootstrap_engine_from_project_name(os.environ["SHOTGUN_PROJECT"], 'tk-nuke')

    file_path, version = create_file(tk, opts.shot)

    output_path = get_output_path(tk, opts.shot, version)
    call_auto_comp(output_path)

    nuke.scriptSave(file_path)

    launch_review_farm_job(opts.frames)


def create_file(tk: sgtk.Sgtk, shot: str) -> tuple:
    '''
    Saves the open script as the next light lighting WIP version of the shot, for the artist in CREWNAME (first.last).
    The version is one above the highest *_light_lighting.v*.nk of any artist on the shot.
    Returns (filePath, version).
    '''
    root_template = "wip_shot_task_root"
    root_template_path = tk.templates[root_template]

    first_name = os.getenv('CREWNAME').split(".")[0] 
    last_name = os.getenv('CREWNAME').split(".")[1] 

    fields = {}
    fields['HumanUser.firstname'] = first_name
    fields['HumanUser.lastname'] = last_name
    fields['Shot'] = shot
    fields['Sequence'] = shot.split("_")[0]
    fields['Step'] = "light"
    fields['Task'] = "lighting"

    base_path = root_template_path.apply_fields(fields)

    latest_version = get_latest_lighting_version(base_path) + 1
    fields['version'] = latest_version

    template = "nuke_wip_shot_build_path"
    template_path = tk.templates[template]
    file_path = template_path.apply_fields(fields)

    Path(file_path).parent.mkdir(parents=True, exist_ok=True)

    nuke.scriptSaveAs(file_path)

    print("Auto Comp File Path: ", file_path)

    return (file_path, latest_version)


def get_latest_lighting_version(sequence_path: str) -> int:
    '''
    Returns the highest version of the *_light_lighting.v*.nk build scripts under the task folder, across all artists,
    or 0 if there are none.
    '''
    pattern = os.path.join(
        sequence_path,
        "*",
        "nuke",
        "build",
        "*_light_lighting.v*.nk",
    )

    files = glob.glob(pattern)

    latest_file = max(files, key=get_version_num, default=None)

    return get_version_num(latest_file) if latest_file else 0


def get_version_num(path: str) -> int:
    '''
    Returns the version number from a .v###.nk path.
    '''
    return int(re.search(r'\.v(\d+)\.nk$', path).group(1))


def call_auto_comp(output_path: str) -> None:
    '''
    Builds the comp at the latest lighting version, then points the first WriteTank's cached paths at output_path.
    '''
    karma = compBuilderKarma.Loader()
    karma.constructComp(karma.latest)

    node = nuke.allNodes("WriteTank")[0]
    node.knob("cached_path").setValue(output_path)
    node.knob("tk_cached_proxy_path").setValue(output_path)


def get_output_path(tk: sgtk.Sgtk, shot: str, version: int) -> str:
    '''
    Builds the review EXR path for this version from the publish_shot_task_review_version_root template:
    <reviewRoot>/exr/<shot>_light_lighting_output1.v###.%04d.exr
    '''
    template = "publish_shot_task_review_version_root"
    template_path = tk.templates[template]

    fields = {}
    fields['Shot'] = shot
    fields['Sequence'] = shot.split("_")[0]
    fields['Step'] = "light"
    fields['Task'] = "lighting"
    fields['version'] = version

    file_path = template_path.apply_fields(fields)
    path = str(Path(file_path) / "exr" / f"{shot}_light_lighting_output1.v{version:03}.%04d.exr")

    return path


def launch_review_farm_job(frames: str) -> None:
    '''
    Switches any WriteTank on linear or default (linear) to scene_linear, then sends the first WriteTank to the farm
    with a Flow upload.
    '''
    for node in nuke.allNodes("WriteTank"):
        if node.knob("colorspace").value() == "linear" or node.knob("colorspace").value() == "default (linear)":
            node.knob("colorspace").setValue("scene_linear")

    write_tank_nodes = [node for node in nuke.allNodes() if node.Class() == "WriteTank"]
    node = write_tank_nodes[0] if write_tank_nodes else None

    artist_api.farm_render(node.name(), frames=frames, sg_upload=True)


if __name__ == "__main__":
    main()
