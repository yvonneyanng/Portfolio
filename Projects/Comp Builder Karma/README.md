# Comp Builder ![Nuke](https://img.shields.io/badge/Nuke-F5C518?style=flat-square)

Builds a Nuke comp template for a shot from its Karma render passes and camera.

| File | What it does |
|---|---|
| `compBuilderKarma.py` | Main builder and UI. Lays out each pass's column, wires the lanes together, and adds the lens and output blocks. |
| `grade_mattes.py` | Builds the inside of the GradeMattes group, adding puzzle mattes and per-pass alpha layers. |
| `create_auto_comp.py` | Headless version. Builds the comp from the latest lighting version and sends it to the farm for review. |

Breakdown on [yvonneyang.me](https://yvonneyang.me/).
