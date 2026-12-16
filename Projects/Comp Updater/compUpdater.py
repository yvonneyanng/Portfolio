'''
Comp Updater: a panel to pick shots and send one farm job per shot. Each job runs bin/update_comp.py, which versions up the
artist's latest comp workfile, points its lighting Reads and cameras at the latest versions, and renders it for review.
The module-level functions here are also used by update_comp.py.
'''

import os
import glob
import re
import shutil
from pathlib import Path
import nuke
import shotgun_utils
from nukescripts import panels
from nuke_pipeline import create_comp_update_jobs
import compHelpers

if nuke.NUKE_VERSION_MAJOR < 16:
    from PySide2 import QtCore, QtWidgets
else:
    from PySide6 import QtCore, QtWidgets


def find_latest_workfile(shot: str, artist: str) -> tuple:
    '''
    Resolves the shot's comp task folder from the wip_shot_task_root template, then finds the artist's latest comp workfile in it.
    Returns (path, version, first_name, last_name).
    '''
    tk = shotgun_utils.get_tk()

    fields = {}
    fields['Shot'] = shot
    fields['Sequence'] = shot.split("_")[0]
    fields['Step'] = compHelpers.COMP_STEP
    fields['Task'] = compHelpers.COMP_TASK

    base_path = tk.templates["wip_shot_task_root"].apply_fields(fields)

    return get_latest_version_info(base_path, shot, artist)


def get_latest_version_info(sequence_path: str, shot: str, artist: str) -> tuple:
    '''
    Globs <sequence_path>/<artist>/nuke/build/<shot>_<step>_<task>.v*.nk, keeps only the artist's own folder (case-insensitive),
    and picks the highest version. Raises RuntimeError if the artist has no workfile.
    Returns (path, version, first_name, last_name).
    '''
    pattern = os.path.join(
        sequence_path,
        "*",
        "nuke",
        "build",
        f"{shot}_{compHelpers.COMP_STEP}_{compHelpers.COMP_TASK}.v*.nk",
    )

    files = [path for path in glob.glob(pattern) if Path(path).parts[-4].lower() == artist.lower()]

    if not files:
        raise RuntimeError("No comp work file found for %s by %s in %s" % (shot, artist, sequence_path))

    latest_file = max(files, key=get_version_num)

    latest_version = get_version_num(latest_file)

    first_name, last_name = get_name(latest_file)

    return latest_file, latest_version, first_name, last_name


def get_next_version_path(latest_path: str) -> str:
    '''
    Bumps the version in latest_path through the nuke_wip_shot_build_path template.
    Raises RuntimeError if that version already exists, so nothing gets overwritten.
    '''
    template = shotgun_utils.get_tk().templates["nuke_wip_shot_build_path"]

    fields = template.get_fields(latest_path)
    fields['version'] += 1

    next_path = template.apply_fields(fields)

    if os.path.exists(next_path):
        raise RuntimeError("Next version already exists: %s" % next_path)

    return next_path


def open_next_version(latest_path: str) -> str:
    '''
    Copies the latest workfile to the next version on disk and opens the copy.
    Returns the new path.
    '''
    next_path = get_next_version_path(latest_path)

    shutil.copy(latest_path, next_path)

    nuke.scriptOpen(next_path)

    return next_path


def find_shot_cameras(shot: str) -> list:
    '''
    Finds the Camera nodes that read from a file and whose path matches one of the shot's camera templates.
    Returns [(cameraNode, templateName)].
    '''
    tk = shotgun_utils.get_tk()
    cameras = []
    camera_nodes = [
        node for node in nuke.allNodes() 
        if node.Class().startswith("Camera") and node.knob("file")
    ]

    for camera_node in camera_nodes:
        template = compHelpers.get_camera_template(camera_node, tk, shot)
        if template == None:
            continue
        
        cameras.append((camera_node, template))

    return cameras


def update_cameras(shot: str) -> list:
    '''
    Points each of the shot's Camera nodes at the latest published camera for its template, and reloads it.
    Cameras with no newer publish are left as they are.
    Returns [(nodeName, oldPath, newPath)] for every camera checked.
    '''
    updates = []
    latest_paths = {}

    for node, template_name in find_shot_cameras(shot):
        old_path = node["file"].value()

        if template_name not in latest_paths:
            latest_paths[template_name] = compHelpers.find_latest_camera_path(shot, template_name)
        latest_path = latest_paths[template_name]
        if not latest_path:
            print("No latest camera found for %s, leaving it as is" % node.name())
            latest_path = old_path

        if latest_path != old_path:
            node["file"].setValue(latest_path)
            if node.knob("Reload"):
                node["Reload"].execute()

        updates.append((node.name(), old_path, latest_path))

    return updates


def find_comp_write_node() -> nuke.Node:
    '''
    Finds the comp's output WriteTank, ignoring disabled ones: the one tagged comp_role=comp_output,
    otherwise the first enabled WriteTank. Raises RuntimeError if there is no enabled WriteTank.
    '''
    all_write_tank_nodes = nuke.allNodes("WriteTank")
    write_tank_nodes = [node for node in all_write_tank_nodes if not (node.knob("disable") and node["disable"].value())]

    disabled = [node.name() for node in all_write_tank_nodes if node not in write_tank_nodes]
    if disabled:
        print("Ignoring disabled WriteTanks: %s" % disabled)

    for node in write_tank_nodes:
        if node.knob("comp_role") and node["comp_role"].value() == "comp_output":
            print("Found comp WriteTank by comp_role tag")
            return node

    if not write_tank_nodes:
        raise RuntimeError("No enabled WriteTank found in the script")

    print("No comp_output tag found, using the first WriteTank: %s" % [node.name() for node in write_tank_nodes])
    return write_tank_nodes[0]


def tag_comp_write_node(node: nuke.Node) -> None:
    '''
    Adds a hidden comp_role knob set to comp_output, so find_comp_write_node picks this WriteTank next time.
    '''
    if not node.knob("comp_role"):
        node.addKnob(nuke.String_Knob("comp_role", "comp_role"))
        node["comp_role"].setVisible(False)
    node["comp_role"].setValue("comp_output")
    print("Tagged %s as comp_output" % node.name())


def get_render_settings() -> tuple:
    '''
    Gets what the farm render needs from the comp WriteTank and the root frame range.
    Raises RuntimeError if the render folder for this version already exists.
    Returns (writeNode, renderPath, frames), with frames as 'first-last'.
    '''
    node = find_comp_write_node()

    render_path = node['path_context'].value() + os.sep + node['path_local'].value()
    if os.path.isdir(render_path):
        raise RuntimeError("Render for this version already exists: %s" % render_path)

    frames = "%d-%d" % (nuke.root().firstFrame(), nuke.root().lastFrame())

    return node, render_path, frames


def get_version_num(path: str) -> int:
    '''
    Returns the version number from a v###.nk file name, or 1 if the name has no version.
    '''
    match = re.search(r'v(\d+)\.nk$', Path(path).name)

    if not match:
        return 1

    return int(match.group(1))


def get_name(path: str) -> tuple:
    '''
    Reads the artist's first.last folder name, the folder right above nuke/ in the path.
    Returns (first_name, last_name).
    '''
    parts = Path(path).parts

    nuke_index = parts.index("nuke")

    full_name = parts[nuke_index - 1]

    first_name = full_name.split(".")[0]
    last_name = full_name.split(".")[1]

    return first_name, last_name


class CompUpdater(QtWidgets.QWidget):
    '''
    Panel with a checkable shot tree and an Update button that sends the checked shots to the farm.
    '''
    def __init__(self, parent: QtWidgets.QWidget = None) -> None:
        super().__init__(parent)
        self.tk = shotgun_utils.get_tk()
        self.makeUI()
        self.populateShots()

    def makeUI(self) -> None:
        '''
        Creates the label, shot tree and Update button.
        '''
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("Select the shots you want to update:"))

        self.shotTree = QtWidgets.QTreeWidget()
        self.shotTree.setHeaderHidden(True)
        layout.addWidget(self.shotTree)

        self.updateButton = QtWidgets.QPushButton("Update Selected Shots")
        self.updateButton.clicked.connect(self.onUpdate)
        layout.addWidget(self.updateButton)

    def populateShots(self) -> None:
        '''
        Fills the tree with sequences and shots, with a checkbox per shot.
        '''
        compHelpers.build_shot_tree(self.shotTree, self.tk, True)

    def getSelectedShots(self) -> list:
        '''
        Returns the codes of the checked shots.
        '''
        selected = []
        for seq_index in range(self.shotTree.topLevelItemCount()):
            seq_item = self.shotTree.topLevelItem(seq_index)
            for shot_index in range(seq_item.childCount()):
                shot_item = seq_item.child(shot_index)
                if shot_item.checkState(0) == QtCore.Qt.Checked:
                    selected.append(shot_item.text(0))
        return selected

    def onUpdate(self) -> None:
        '''
        Asks for confirmation, then sends one update job per checked shot through create_comp_update_jobs.
        '''
        shots = self.getSelectedShots()
        if not shots:
            nuke.message("Select at least one shot to update.")
            return

        if not nuke.ask("Update these %d shot(s)?\n\n%s" % (len(shots), "\n".join(shots))):
            return

        print("Comp Updater selected shots:", shots)
        create_comp_update_jobs.send_update_jobs(shots)
        # create_comp_update_jobs.run_update_jobs_locally(shots)

        nuke.message("Submitted %d shot(s) for update." % len(shots))


def compUpdater() -> None:
    '''
    Menu entry point. Opens the Comp Updater panel in the Properties pane if there is a shot context.
    '''
    if not compHelpers.has_shot_context("Comp Jumper"):
        return

    nuke.CompUpdater = CompUpdater
    pane = nuke.getPaneFor('Properties.1')
    panels.registerWidgetAsPanel('nuke.CompUpdater', 'Comp Updater', 'ala.compUpdater', True).addToPane(pane)
