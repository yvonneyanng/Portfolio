"""Farm task that submits a review movie to ShotGrid.

Run with hython as a surfacing job's Submit Review task, after the movie is
made from the contact sheet JPGs.
"""

import sys
from optparse import OptionParser

import hou
import houdini_pipeline.shotgun as hpshotgun


def main() -> None:
    """Submits the review movie and frames given on the command line.

    Exits with an error if a required option is missing or the submission
    fails.
    """
    p = OptionParser()
    p.add_option("--movie", dest='movie', action='store')
    p.add_option("--frames", dest='frames', action='store')
    p.add_option("--description", dest='description', action='store')
    p.add_option("--project", dest='project', action='store')
    p.add_option("--context", dest='context', action='store')
    p.add_option("--version", dest='version', action='store', type='int')
    p.add_option("--task", dest='task', action='store')
    p.add_option("--step", dest='step', action='store')
    p.add_option("--asset", dest='asset', action='store')
    p.add_option("--shot", dest='shot', action='store')
    p.add_option("--seq", dest='seq', action='store')
    p.add_option("--dry_run", dest='dry_run', action='store_true', default=False)

    opts, args = p.parse_args()

    required = ["movie", "frames", "project", "context", "version", "task", "step"]
    missing = [name for name in required if getattr(opts, name) is None]
    if missing:
        sys.exit(f"Error: missing {', '.join('--' + name for name in missing)}")

    result = hpshotgun.submit_review(opts.movie, opts.frames, opts.description, opts.project, opts.context,
                                     opts.version, opts.task, opts.step,
                                     asset=opts.asset, shot=opts.shot, seq=opts.seq,
                                     dry_run=opts.dry_run, do_log=True)

    if not result["success"]:
        sys.exit(f"Submit review failed: {result['message']}")


if __name__ == "__main__":
    main()

    # Exit through Houdini cuz Python's own shutdown caused segfault when freeing hou (SWIG_Python_DestroyModule)
    sys.stdout.flush()
    hou.exit(0, suppress_save_prompt=True)
