"""Farm task that publishes a surfacing hip, and optionally its USD, to ShotGrid.

Run with hython as a surfacing job's last task, after the review is submitted.
"""

import os
import sys
from optparse import OptionParser, Values
from typing import Optional

import hou
import houdini_pipeline.shotgun as hpshotgun


def main() -> None:
    """Writes the USD if needed and publishes the hip and USD.

    The USD is published with the hip as a dependency, and both share one
    version number. Exits with an error if a required option is missing.
    """
    p = OptionParser()
    p.add_option("--hip", dest="hip", action="store")
    p.add_option("--rop", dest="rop", action="store")
    p.add_option("--project", dest="project", action="store")
    p.add_option("--asset", dest="asset", action="store")
    p.add_option("--task", dest="task", action="store")
    p.add_option("--step", dest="step", action="store")
    p.add_option("--comment", dest="comment", action="store", default="")
    p.add_option("--skip_usd", dest="skip_usd", action="store_true", default=False)

    opts, args = p.parse_args()

    required = ["hip", "project", "asset", "task", "step"]
    if not opts.skip_usd:
        required.append("rop")
    missing = [name for name in required if getattr(opts, name) is None]
    if missing:
        sys.exit(f"Error: missing {', '.join('--' + name for name in missing)}")

    usd_path = None
    if not opts.skip_usd:
        hou.hipFile.load(opts.hip, suppress_save_prompt=True, ignore_load_warnings=True)
        usd_path = write_usd(opts.rop)

    filepaths = [opts.hip] + ([usd_path] if usd_path else [])
    version = resolve_version(filepaths, opts)

    hip_publish = publish(opts.hip, opts, version_number=version)
    if usd_path:
        publish(usd_path, opts, dependency_paths=[hip_publish["pub_path"]], version_number=version)


def write_usd(rop_path: str) -> str:
    """Renders the USD ROP and checks the file was written.

    Exits with an error if the ROP is missing or bypassed, or the USD file is
    missing, empty or wasn't updated by this render.

    Args:
        rop_path: The USD ROP node path.

    Returns:
        The written USD path.
    """
    rop = hou.node(rop_path)
    if not rop:
        sys.exit(f"Error: missing node {rop_path}")
    if rop.isBypassed():
        sys.exit(f"Error: {rop_path} is bypassed, no USD would be written")

    usd_path = rop.parm("lopoutput").eval()
    mtime_before = os.path.getmtime(usd_path) if os.path.exists(usd_path) else None

    rop.render()

    if not os.path.isfile(usd_path) or os.path.getsize(usd_path) == 0:
        sys.exit(f"Error: USD was not written: {usd_path}")
    if os.path.getmtime(usd_path) == mtime_before:
        sys.exit(f"Error: USD was not updated by this job: {usd_path}")

    print(f"Wrote USD: {usd_path}")

    return usd_path


def resolve_version(filepaths: list[str], opts: Values) -> int:
    """Picks one publish version number for all the files.

    Uses the highest next version ShotGrid gives any of them, so the hip and
    USD publish as the same version. Exits with an error if a publish
    destination already exists.

    Args:
        filepaths: The files to publish.
        opts: The command-line options.

    Returns:
        The version number.
    """
    version = max(publish(f, opts, dry_run=True)["version_number"] for f in filepaths)
    for f in filepaths:
        pub_path = publish(f, opts, version_number=version, dry_run=True)["pub_path"]
        if os.path.exists(pub_path):
            sys.exit(f"Error: publish destination already exists: {pub_path}")

    return version


def publish(filepath: str, opts: Values, dependency_paths: Optional[list[str]] = None,
            version_number: Optional[int] = None, dry_run: bool = False) -> dict:
    """Publishes a file to the asset in ShotGrid.

    Exits with an error if the publish fails.

    Args:
        filepath: The file to publish.
        opts: The command-line options.
        dependency_paths: Published files this one depends on.
        version_number: The version to publish as, or None for the next one.
        dry_run: Whether to only work out the publish without doing it.

    Returns:
        The publish result, including pub_path and version_number.
    """
    result = hpshotgun.publish_file(filepath, opts.comment, "Asset", opts.asset, opts.project, opts.task, opts.step,
                                    "", "", dependency_paths=dependency_paths, version_number=version_number,
                                    dry_run=dry_run)
    if not result["success"]:
        sys.exit(f"Publish failed for {filepath}: {result['message']}")

    if not dry_run:
        print(f"Published {result['pub_path']}")

    return result


if __name__ == "__main__":
    main()

    # Exit through Houdini cuz Python's own shutdown caused segfault when freeing hou (SWIG_Python_DestroyModule)
    sys.stdout.flush()
    hou.exit(0, suppress_save_prompt=True)
