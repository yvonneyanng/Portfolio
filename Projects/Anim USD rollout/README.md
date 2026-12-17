# Anim USD Rollout ![Maya](https://img.shields.io/badge/Maya-36A9AE?style=flat-square)

When a new rig version is published, updates every anim shot that uses it and republishes their caches.

| File                  | What it does                                                                                                   |
| --------------------- | -------------------------------------------------------------------------------------------------------------- |
| `ala_UsdRollout.py`   | Maya UI. Finds the shots that depend on the rig, then runs and tracks the rollout.                             |
| `anim_usd_rollout.py` | Headless script for one shot. Opens the next version, updates the rig, and validates and publishes the caches. |

UI credits to Victor Luong.
