# Comp Updater ![Nuke](https://img.shields.io/badge/Nuke-F5C518?style=flat-square)

Lets compositors pick shots and send them to the farm to be updated to the latest lighting and camera, then rendered for dailies.

| File | What it does |
|---|---|
| `compUpdater.py` | The panel for picking shots, plus the shared functions for versioning and updating. |
| `create_comp_update_jobs.py` | Creates and sends one Tractor job per shot. |
| `update_comp.py` | Headless script each farm job runs to version up the comp, update Reads and cameras, and render for review. |

UI credits to Victor Luong. Breakdown on [yvonneyang.me](https://yvonneyang.me/).
