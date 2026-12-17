"""Builds the hoiiotool command for a surfacing contact sheet frame.

Each frame tiles the four passes in a 2x2 grid, each pass showing its beauty
and AOVs with labels. Writes an EXR, then a display-referred JPG for review.
"""

import hou


EXR_PATTERN = "$RENDER_PATH/$HIPNAME/`@CONTEXT`/contactsheet/`@CONTEXT`_contactsheet_v`padzero(3,$SG_VERSION)`.$F4.exr"
JPG_PATTERN = "$RENDER_PATH/$HIPNAME/`@CONTEXT`/jpg/`@CONTEXT`_v`padzero(3,$SG_VERSION)`.$F4.jpg"

PASS_TITLES = {
    "extHighKey": "Exterior High Key",
    "extLowKey": "Exterior Low Key",
    "intHighKey": "Interior High Key",
    "intLowKey": "Interior Low Key",
}

MEDIUM_AOVS = {
    "combineddiffuse": "diffuse",
    "combinedglossyreflection": "reflection",
    "glossytransmission": "transmission",
}
SMALL_AOVS = {
    "albedo": "albedo",
    "coat": "coat",
    "combinedemission": "emission",
    "sss": "sss",
}

TITLE_SIZE = 80
MEDIUM_LABEL_SIZE = 40
SMALL_LABEL_SIZE = 20

FONT = "$HFS/houdini/fonts/Utopia-Regular.pfa"

OCIO_FROM_SPACE = "ACEScg"
OCIO_DISPLAY = "Rec.1886 Rec.709 - Display"
OCIO_VIEW = "ACES 1.0 - SDR Video"
JPEG_QUALITY = 100


def get_output_paths(frames: list[int], pattern: str) -> dict[int, str]:
    """Expands an output path pattern for each frame.

    Args:
        frames: The frame numbers.
        pattern: The path pattern, e.g. EXR_PATTERN or JPG_PATTERN.

    Returns:
        Each frame mapped to its path.
    """
    return {f: hou.text.expandStringAtFrame(pattern, f) for f in frames}


def build_command(pass_exrs: dict[str, str], exr_output: str, jpg_output: str) -> list[str]:
    """Builds the hoiiotool command for one contact sheet frame.

    Args:
        pass_exrs: Each pass name mapped to its rendered EXR for the frame. The
            names must be in PASS_TITLES.
        exr_output: The contact sheet EXR to write.
        jpg_output: The contact sheet JPG to write.

    Returns:
        The command's argv.
    """
    argv = ["hoiiotool"]
    for pass_name, exr in pass_exrs.items():
        argv += get_pass_block_args(exr, PASS_TITLES[pass_name])

    argv += ["--mosaic", "2x2", "-o", exr_output]
    argv += get_jpg_args(jpg_output)

    return argv


def get_pass_block_args(exr: str, title: str) -> list[str]:
    """Builds the hoiiotool args that tile one pass into a block.

    Layout:

        mosaic_2x1(
            beauty,
            mosaic_2x2(
                diffuse,
                reflection,
                transmission,
                mosaic_2x2(albedo, coat, emission, sss)
            )
        )

    Args:
        exr: The pass's rendered EXR.
        title: The title drawn on the beauty.

    Returns:
        The args, which leave the block as one image on the hoiiotool stack.
    """
    args = [exr, "--subimage", "C", "--ch", "R,G,B,A"]
    args += get_label_args(title, TITLE_SIZE)
    for aov, label in MEDIUM_AOVS.items():
        args += get_aov_args(exr, aov, "50%")
        args += get_label_args(label, MEDIUM_LABEL_SIZE)
    for aov, label in SMALL_AOVS.items():
        args += get_aov_args(exr, aov, "25%")
        args += get_label_args(label, SMALL_LABEL_SIZE)

    args += ["--mosaic", "2x2"]
    args += ["--mosaic", "2x2"]
    args += ["--mosaic", "2x1"]

    return args


def get_aov_args(exr: str, aov: str, scale: str) -> list[str]:
    """Builds the hoiiotool args that load an AOV as RGB and resize it.

    Args:
        exr: The pass's rendered EXR.
        aov: The AOV's subimage name in the EXR.
        scale: The resize amount, e.g. 50%.

    Returns:
        The args.
    """
    return [
        exr, "--subimage", aov, "--ch", f"R={aov}.R,G={aov}.G,B={aov}.B",
        "--resize", scale,
    ]


def get_label_args(label: str, size: int) -> list[str]:
    """Builds the hoiiotool args that draw white text on the top-left of an image.

    Args:
        label: The text.
        size: The font size in pixels.

    Returns:
        The args.
    """
    x = int(size * 0.3)
    y = size
    font = hou.text.expandString(FONT)
    return [f"--text:x={x}:y={y}:size={size}:color=1,1,1:font={font}", label]


def get_jpg_args(jpg_output: str) -> list[str]:
    """Builds the hoiiotool args that write the contact sheet as a review JPG.

    Drops alpha and converts from ACEScg to the display view.

    Args:
        jpg_output: The JPG to write.

    Returns:
        The args.
    """
    return [
        "--ch", "R,G,B",
        "--iscolorspace", OCIO_FROM_SPACE,
        "--ociodisplay", OCIO_DISPLAY, OCIO_VIEW,
        "--compression", f"jpeg:{JPEG_QUALITY}",
        "-o", jpg_output,
    ]
