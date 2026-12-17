"""Submits surfacing renders to the farm from the Farm Submitter node.

Spools a Tractor job that renders the four lighting passes for the asset with
karma_render_frame.sh, builds a contact sheet per frame, makes a review movie
and submits it to ShotGrid, then publishes the hip and optionally the USD.
Afterwards saves the work file as the next version.
"""

import os
import re
import subprocess
import time
import uuid
import calendar
from datetime import datetime
from pathlib import Path
import hou
import tractor.api.author as author

import shotgun_utils
from houdini_pipeline.direct_karma_submission import surfacing_contact_sheet


HOUDINI_PYTHON_PATH = "$REZ_HOUDINI_PIPELINE_ROOT/python/houdini_pipeline/direct_karma_submission"
PUBLISH_SCRIPT = f"{HOUDINI_PYTHON_PATH}/surfacing_publish.py"
SGREVIEW_SCRIPT = f"{HOUDINI_PYTHON_PATH}/sgreview.py"

LOPNET = "/obj/lopnet1"
SUBMITTER_NODE = f"{LOPNET}/Farm_Submitter"
USD_ROP = f"{LOPNET}/OUT_USD"
SCHEDULER_NODE = "/obj/topnet1/alatractorscheduler1"
PASSES = ["extHighKey", "extLowKey", "intHighKey", "intLowKey"]

# Fixed range for the surfacing template
FRAME_START = 1001
FRAME_END = 1200

MOVIE_DIR = "$RENDER_PATH/$HIPNAME/`@CONTEXT`/sgvideos"
MOVIE_FPS = "24"
MJPEG_QUALITY = "4"

# ------------------------------------ MAIN ------------------------------------

def submit_surfacing_job() -> None:
    """Submits the surfacing job for the current asset.

    Asks for confirmation if Publish USD is off. Sets the asset context, saves
    the hip, spools the job, then saves the work file as the next version.
    With a UI, failures are shown in a message instead of raised.

    Raises:
        RuntimeError: If a check fails and there is no UI.
    """
    try:
        submitter_node = hou.node(SUBMITTER_NODE)
        if not submitter_node:
            raise RuntimeError(f"Missing node: {SUBMITTER_NODE}")

        comment = submitter_node.parm("comment").evalAsString()
        publish_usd = bool(submitter_node.parm("publish_usd").eval())

        if not publish_usd and hou.isUIAvailable():
            choice = hou.ui.displayMessage(
                "The submission will not publish your materials to USD, do you want to proceed?",
                buttons=("Yes", "Cancel"), default_choice=1, close_choice=1,
                severity=hou.severityType.Warning, title="Farm Submission")
            if choice != 0:
                return

        asset = hou.getenv("SG_ASSET")
        if not asset:
            raise RuntimeError("SG_ASSET is not set in this session")

        set_asset_context(asset)
        check_version_availability()
        hou.hipFile.save()

        inputs = collect_inputs(asset, comment, publish_usd)

        env_vars = turret_cache_gen_cook(asset)

        job = build_job(asset, inputs, env_vars)

        job_id = job.spool()
        print("Job Spooled: Id -", job_id)

        version_up_workfile()

    except RuntimeError as e:
        if not hou.isUIAvailable():
            raise
        hou.ui.displayMessage(f"Submission failed:\n{e}", severity=hou.severityType.Error, title="Farm Submission")
        return

    if hou.isUIAvailable():
        hou.ui.displayMessage(f"Surfacing job for {asset} submitted.\nTractor job ID: {job_id}", title="Farm Submission")

# --------------------------------- VERSIONING ---------------------------------

def check_version_availability() -> None:
    """Checks the current version hasn't been submitted already.

    Raises:
        RuntimeError: If the version's sgvideos folder already exists.
    """
    movie_dir = hou.text.expandString(MOVIE_DIR)
    if os.path.isdir(movie_dir):
        raise RuntimeError(f"Version {hou.getenv('SG_VERSION')} has already been submitted.\n"
                           "Please version up before submitting.")

def version_up_workfile() -> None:
    """Saves the hip file as the next surfacing WIP version and sets SG_VERSION.

    Raises:
        RuntimeError: If the hip file isn't a ShotGrid work file.
    """
    tk = shotgun_utils.get_tk()
    root_template = "wip_asset_task_root"
    root_template_path = tk.templates[root_template]

    workfile_template = tk.template_from_path(hou.hipFile.path())
    if not workfile_template:
        raise RuntimeError(f"Not a surfacing workfile: {hou.hipFile.path()}")
    fields = workfile_template.get_fields(hou.hipFile.path())

    base_path = root_template_path.apply_fields(fields)

    latest_version = get_latest_surfacing_version(base_path) + 1
    fields['version'] = latest_version

    template = "houdini_wip_asset_build_path"
    template_path = tk.templates[template]
    file_path = template_path.apply_fields(fields)

    Path(file_path).parent.mkdir(parents=True, exist_ok=True)

    hou.hscript(f"setenv SG_VERSION = {latest_version}")
    hou.hipFile.save(file_name=file_path)

def get_latest_surfacing_version(asset_task_path: str) -> int:
    """Finds the highest surfacing build version under a WIP root.

    Args:
        asset_task_path: The asset task's WIP root folder.

    Returns:
        The highest version number, or 0 if there are no builds.
    """
    files = [
        str(p)
        for p in Path(asset_task_path).glob("*/houdini/build/*_surfacing_surfacing.v*.*")
        if p.suffix in {".hip", ".hipnc"}
    ]

    latest_file = max(files, key=get_version_num, default=None)

    return get_version_num(latest_file) if latest_file else 0

def get_version_num(path: str) -> int:
    """Gets the version number from a .v###.hip or .v###.hipnc path.

    Args:
        path: The hip file path.

    Returns:
        The version number.
    """
    return int(re.search(r'\.v(\d+)\.hip(?:nc)?$', path).group(1))

# ---------------------------------- CONTEXT -----------------------------------

def set_asset_context(asset: str) -> None:
    """Sets the context options for an asset and the fixed frame range.

    Args:
        asset: The asset name.
    """
    context = {
        "CONTEXT": asset,
        "CONTEXT_TYPE": "Asset",
        "PROJECT": shotgun_utils.get_project_code(),
        "ASSET": asset,
        "SHOT": "",
        "SEQ": "",
        "FRAMESTART": float(FRAME_START),
        "FRAMEEND": float(FRAME_END),
    }
    for name, value in context.items():
        hou.setContextOption(name, value)

# ------------------------------- COLLECT INPUTS -------------------------------

def collect_inputs(asset: str, comment: str, publish_usd: bool) -> dict:
    """Evaluates every path and setting the job needs.

    Args:
        asset: The asset name.
        comment: The publish comment.
        publish_usd: Whether to publish the USD.

    Returns:
        The hip path, version, frames, and the pass, contact sheet, review and
        publish inputs.

    Raises:
        RuntimeError: If a node the job needs is missing or set up wrong.
    """
    frames = list(range(FRAME_START, FRAME_END + 1))
    version = int(hou.getenv("SG_VERSION"))
    contact_sheet = get_contact_sheet_inputs(frames)

    return {
        "hip": hou.hipFile.path(),
        "version": version,
        "frames": frames,
        "passes": {pass_name: get_pass_inputs(pass_name, frames) for pass_name in PASSES},
        "contact_sheet": contact_sheet,
        "review": get_review_inputs(contact_sheet["jpg_paths"][frames[0]], version),
        "publish": get_publish_inputs(asset, comment, publish_usd),
    }

def get_pass_inputs(pass_name: str, frames: list[int]) -> dict:
    """Gets a pass's render node and output EXRs.

    Args:
        pass_name: The pass name.
        frames: The frame numbers.

    Returns:
        The renderOut node path and each frame's EXR path.

    Raises:
        RuntimeError: If the renderOut node is missing or has no picture parm.
    """
    path = f"{LOPNET}/renderOut_{pass_name}"
    node = hou.node(path)
    if not node:
        raise RuntimeError(f"Missing node: {path}")

    picture = node.parm("picture")
    if not picture:
        raise RuntimeError(f"{path} has no 'picture' parm")

    return {
        "node": node.path(),
        "exr_paths": {f: picture.evalAsStringAtFrame(f) for f in frames},
    }

def get_contact_sheet_inputs(frames: list[int]) -> dict:
    """Gets the contact sheet's output paths.

    Args:
        frames: The frame numbers.

    Returns:
        Each frame's EXR and JPG path.
    """
    return {
        "exr_paths": surfacing_contact_sheet.get_output_paths(frames, surfacing_contact_sheet.EXR_PATTERN),
        "jpg_paths": surfacing_contact_sheet.get_output_paths(frames, surfacing_contact_sheet.JPG_PATTERN),
    }

def get_review_inputs(first_jpg: str, version: int) -> dict:
    """Gets the review movie path and ShotGrid fields.

    Args:
        first_jpg: The first frame's contact sheet JPG.
        version: The version number.

    Returns:
        The movie path, the JPG sequence as a ShotGrid frames path and an
        ffmpeg pattern, and the ShotGrid fields from the SG_ env vars.
    """
    prefix, _, ext, _ = re.split(r'(\d*)(\..{3}$)', first_jpg)
    movie_dir = hou.text.expandString(MOVIE_DIR)

    return {
        "movie_path": os.path.join(movie_dir, f"{os.path.basename(prefix)}mov"),
        "frames_path": f"{prefix}#{ext}",
        "jpg_sequence": f"{prefix}%04d{ext}",
        "version": version,
        "project": hou.getenv("SHOTGUN_PROJECT"),
        "ctx_type": hou.getenv("SG_CONTEXT"),
        "asset": hou.getenv("SG_ASSET"),
        "task": hou.getenv("SG_TASK"),
        "step": hou.getenv("SG_STEP"),
        "description": hou.getenv("SG_DESCRIPTION"),
    }

def get_publish_inputs(asset: str, comment: str, publish_usd: bool) -> dict:
    """Gets the publish fields and checks the USD ROP if publishing USD.

    Args:
        asset: The asset name.
        comment: The publish comment.
        publish_usd: Whether to publish the USD.

    Returns:
        The project, asset, task, step, comment and publish_usd flag.

    Raises:
        RuntimeError: If publishing USD and the USD ROP is missing or bypassed.
    """
    if publish_usd:
        usd_rop = hou.node(USD_ROP)
        if not usd_rop:
            raise RuntimeError(f"Missing node: {USD_ROP}")
        if usd_rop.isBypassed():
            raise RuntimeError(f"{USD_ROP} is bypassed, so no USD would be written. "
                               "Unbypass it or turn off Publish USD.")

    return {
        "project": shotgun_utils.get_project_code(),
        "asset": asset,
        "task": hou.getenv("SG_TASK"),
        "step": hou.getenv("SG_STEP"),
        "comment": comment,
        "publish_usd": publish_usd,
    }

# ----------------------------------- TURRET -----------------------------------

def turret_cache_gen_cook(asset: str) -> dict[str, str]:
    """Generates a Turret USD cache for an asset's latest published description.

    Args:
        asset: The asset name.

    Returns:
        The env vars the farm job needs to use the cache, or an empty dict if
        the asset has no publishes.

    Raises:
        RuntimeError: If turret_cache_gen_init fails.
    """
    tk = shotgun_utils.get_tk()
    template_path = tk.templates['publish_asset_description_path']
    publishes = sorted(tk.paths_from_template(template_path, {'Asset': asset}))

    if not publishes:
        print(f"No asset description publishes found for {asset}. Skipping turret cache gen.")
        return {}

    session_id = hou.getenv('session_id', str(uuid.uuid4()))
    archive_root = os.path.join(os.path.dirname(hou.hipFile.path()), '.archive', str(time.time()), asset)
    os.makedirs(archive_root, exist_ok=True)

    env_vars = {}

    asset_time = hou.getenv('USD_ASSET_TIME', None)
    if asset_time is None:
        asset_time = str(float(calendar.timegm(datetime.now().timetuple())))
        env_vars["USD_ASSET_TIME"] = asset_time

    cmd = [
        'turret_cache_gen_init',
        '--usd', publishes[-1],
        '--session_id', session_id,
        '--destination', archive_root,
        '--asset_time', asset_time,
    ]
    print("Turret cache gen cmd:", ' '.join(cmd))

    result = subprocess.run(cmd)
    if result.returncode != 0:
        raise RuntimeError(f"Turret cache gen failed with exit code {result.returncode}")

    env_vars["TURRET_USD_ALLOW_LIVE_RESOLVES"] = "1"
    env_vars["TURRET_USD_CACHE_TO_DISK"] = "0"
    env_vars["TURRET_USD_CACHE_LOCATION"] = os.path.join(archive_root, f'usd_{session_id}.turretcache')

    return env_vars

# --------------------------------- BUILD JOB ----------------------------------

def build_job(asset: str, inputs: dict, env_vars: dict[str, str]) -> author.Job:
    """Builds the Tractor job.

    Each frame's contact sheet waits on that frame's renders, the review waits
    on every contact sheet, and the publish waits on the review.

    Args:
        asset: The asset name.
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on every command.

    Returns:
        The job, ready to spool.
    """
    job = create_render_job(asset, inputs["version"])

    render_tasks = create_render_tasks(inputs, env_vars)
    contact_sheet_tasks = create_contact_sheet_tasks(inputs, env_vars)
    review_task = create_submit_review_task(inputs, env_vars, contact_sheet_tasks)
    publish_task = create_publish_task(inputs, env_vars, review_task)

    for task in render_tasks + contact_sheet_tasks + [review_task, publish_task]:
        job.addChild(task)

    return job

def create_render_job(asset: str, version: int) -> author.Job:
    """Creates the job with the template scheduler's farm settings.

    Args:
        asset: The asset name.
        version: The version number.

    Returns:
        The job, with no tasks.

    Raises:
        RuntimeError: If the scheduler node is missing.
    """
    user = hou.getenv("SG_USER")
    scheduler = hou.node(SCHEDULER_NODE)
    if not scheduler:
        raise RuntimeError(f"Missing node: {SCHEDULER_NODE}")

    job = author.Job(
        title=f"{user} Surfacing {asset} v{version:03}"
    )

    job.tier = scheduler.parm("tractor_tier").evalAsString()
    job.priority = float(scheduler.parm("tractor_priority").eval())
    job.service = 'bash'
    job.envkey = [f"rez-pkgs=houdini_pipeline houdini {shotgun_utils.get_project_code()}"]
    job.metadata = scheduler.parm("tractor_metadata").evalAsString()
    if scheduler.parm("usemaxactive").eval():
        job.maxactive = int(scheduler.parm("maxactive").eval())

    return job

def get_render_task_title(frame: int, pass_name: str) -> str:
    """Gets a render task's title, which other tasks use to depend on it.

    Args:
        frame: The frame number.
        pass_name: The pass name.

    Returns:
        The title.
    """
    return f"Frame {frame} | Pass: {pass_name} | Render"

def create_render_tasks(inputs: dict, env_vars: dict[str, str]) -> list[author.Task]:
    """Creates a karma_render_frame.sh task for each pass and frame.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on every command.

    Returns:
        The render tasks.
    """
    render_script = f"{HOUDINI_PYTHON_PATH}/karma_render_frame.sh"
    render_tasks = []

    for pass_name, pass_inputs in inputs["passes"].items():
        for frame in inputs["frames"]:
            render_task = author.Task(title=get_render_task_title(frame, pass_name))

            # Pass %j, %t and %n through to represent the job_id, task_id and number of slots
            tractor_cmd = author.Command(
                argv=[
                    render_script,
                    inputs["hip"],
                    pass_inputs["node"],
                    pass_inputs["exr_paths"][frame],
                    str(frame),
                    "%j",
                    "%t",
                    "%n",
                ]
            )
            add_command_attributes(tractor_cmd, env_vars)

            render_task.addCommand(tractor_cmd)
            render_tasks.append(render_task)

    return render_tasks

def create_contact_sheet_tasks(inputs: dict, env_vars: dict[str, str]) -> list[author.Task]:
    """Creates a contact sheet task for each frame and its output folders.

    Each task waits on its frame's render tasks.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on every command.

    Returns:
        The contact sheet tasks.
    """
    contact_sheet = inputs["contact_sheet"]
    contact_sheet_tasks = []

    for frame in inputs["frames"]:
        exr_output = contact_sheet["exr_paths"][frame]
        jpg_output = contact_sheet["jpg_paths"][frame]
        os.makedirs(os.path.dirname(exr_output), exist_ok=True)
        os.makedirs(os.path.dirname(jpg_output), exist_ok=True)

        contact_sheet_task = author.Task(title=f"Frame {frame} | Contact Sheet")

        pass_exrs = {pass_name: pass_inputs["exr_paths"][frame] for pass_name, pass_inputs in inputs["passes"].items()}
        tractor_cmd = author.Command(argv=surfacing_contact_sheet.build_command(pass_exrs, exr_output, jpg_output))
        add_command_attributes(tractor_cmd, env_vars)

        contact_sheet_task.addCommand(tractor_cmd)

        for pass_name in inputs["passes"]:
            contact_sheet_task.addChild(author.Instance(title=get_render_task_title(frame, pass_name)))

        contact_sheet_tasks.append(contact_sheet_task)

    return contact_sheet_tasks

def create_submit_review_task(inputs: dict, env_vars: dict[str, str], contact_sheet_tasks: list[author.Task]) -> author.Task:
    """Creates the task that makes the review movie and submits it to ShotGrid.

    Waits on every contact sheet task.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on every command.
        contact_sheet_tasks: The contact sheet tasks.

    Returns:
        The review task.
    """
    review_task = author.Task(title="Submit Review")

    review_task.addCommand(create_movie_command(inputs, env_vars))
    review_task.addCommand(create_sgreview_command(inputs, env_vars))

    for contact_sheet_task in contact_sheet_tasks:
        review_task.addChild(author.Instance(title=contact_sheet_task.title))

    return review_task

def create_movie_command(inputs: dict, env_vars: dict[str, str]) -> author.Command:
    """Creates the ffmpeg command that makes an MJPEG movie from the contact sheet JPGs.

    Also creates the movie's folder.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on the command.

    Returns:
        The command.
    """
    movie_path = inputs["review"]["movie_path"]
    os.makedirs(os.path.dirname(movie_path), exist_ok=True)

    tractor_cmd = author.Command(
        argv=[
            "ffmpeg", "-y",
            "-r", MOVIE_FPS,
            "-start_number", str(inputs["frames"][0]),
            "-i", inputs["review"]["jpg_sequence"],
            "-c:v", "mjpeg",
            "-q:v", MJPEG_QUALITY,
            "-vf", f"fps={MOVIE_FPS},format=yuv420p",
            movie_path,
        ]
    )
    add_command_attributes(tractor_cmd, env_vars)

    return tractor_cmd

def create_sgreview_command(inputs: dict, env_vars: dict[str, str]) -> author.Command:
    """Creates the sgreview.py command that submits the movie to ShotGrid.

    Leaves out any ShotGrid field that isn't set.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on the command.

    Returns:
        The command.
    """
    review = inputs["review"]

    argv = [
        "hython", SGREVIEW_SCRIPT,
        "--movie", review["movie_path"],
        "--frames", review["frames_path"],
        "--version", str(review["version"]),
    ]

    for flag, key in [("--description", "description"), ("--project", "project"), ("--context", "ctx_type"),
                      ("--task", "task"), ("--step", "step"), ("--asset", "asset")]:
        if review[key]:
            argv += [flag, review[key]]

    tractor_cmd = author.Command(argv=argv)
    add_command_attributes(tractor_cmd, env_vars)

    return tractor_cmd

def create_publish_task(inputs: dict, env_vars: dict[str, str], review_task: author.Task) -> author.Task:
    """Creates the surfacing_publish.py task that publishes the hip and USD.

    Waits on the review task. Passes --skip_usd if Publish USD is off.

    Args:
        inputs: The inputs from collect_inputs.
        env_vars: The env vars to set on the command.
        review_task: The review task.

    Returns:
        The publish task.
    """
    publish = inputs["publish"]
    title = "Publish Hip & USD" if publish["publish_usd"] else "Publish Hip"
    publish_task = author.Task(title=title)

    argv = [
        "hython", PUBLISH_SCRIPT,
        "--hip", inputs["hip"],
        "--project", publish["project"],
        "--asset", publish["asset"],
        "--task", publish["task"],
        "--step", publish["step"],
    ]
    if publish["comment"]:
        argv += ["--comment", publish["comment"]]
    if publish["publish_usd"]:
        argv += ["--rop", USD_ROP]
    else:
        argv.append("--skip_usd")

    tractor_cmd = author.Command(argv=argv)
    add_command_attributes(tractor_cmd, env_vars)

    publish_task.addCommand(tractor_cmd)

    publish_task.addChild(author.Instance(title=review_task.title))

    return publish_task

def add_command_attributes(command: author.Command, env_vars: dict[str, str]) -> None:
    """Sets a command's slots, tags, service and env keys.

    Args:
        command: The command to set up.
        env_vars: The env vars to set on the command.
    """
    # Farm settings come from the template's scheduler so they match what the PDG cook uses
    scheduler = hou.node(SCHEDULER_NODE)

    command.atleast = int(scheduler.parm("tractor_atleast").eval())
    if scheduler.parm("tractor_useatmost").eval():
        command.atmost = int(scheduler.parm("tractor_atmost").eval())

    command.tags = scheduler.parm("tractor_limittags").evalAsString().replace(",", " ").split()
    command.service = scheduler.parm("tractor_servicekeys").evalAsString()
    command.envkey = [scheduler.parm("tractor_envkeys").evalAsString()]
    command.envkey += [f"setenv {key}={value}" for key, value in env_vars.items()]
