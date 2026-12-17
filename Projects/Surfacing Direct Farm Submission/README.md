# Surfacing Direct Farm Submission ![Houdini](https://img.shields.io/badge/Houdini-FF4713?style=flat-square)

Sends a surfacing asset straight to the farm, which renders the lighting passes, makes a contact sheet and review movie, and publishes to ShotGrid.

| File | What it does |
|---|---|
| `surfacing_submission.py` | Entry point on the Farm Submitter node. Spools the Tractor job and versions up the work file. |
| `surfacing_contact_sheet.py` | Builds the oiiotool command that tiles the four passes and their AOVs into a contact sheet frame. |
| `sgreview.py` | Farm task that submits the review movie to ShotGrid. |
| `surfacing_publish.py` | Farm task that publishes the hip file, and optionally the USD. |

Breakdown on [yvonneyang.me](https://yvonneyang.me/).
