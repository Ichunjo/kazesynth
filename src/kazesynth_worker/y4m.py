"""Y4M checks. The bytes come from ``VideoNode.output(y4m=True)``, which matches ``vspipe -c y4m``."""

import vapoursynth as vs


def check_clip(clip: vs.VideoNode) -> str | None:
    """Return why the clip cannot be written as Y4M, or None if it can."""
    fmt = clip.format
    if fmt.id == vs.PresetVideoFormat.NONE or 0 in [clip.width, clip.height]:
        return "variable format or size"
    if clip.fps.numerator == 0:
        return "variable frame rate"
    if fmt.sample_type != vs.INTEGER or fmt.color_family not in {vs.GRAY, vs.YUV}:
        return f"Y4M needs integer YUV or GRAY, got {fmt.name}"
    return None
