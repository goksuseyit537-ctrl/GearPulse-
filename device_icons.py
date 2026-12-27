"""Line glyphs and battery text for the taskbar strip and the tray icons.

The glyphs come from the icon font that Windows itself uses in its taskbar, so
every device type is drawn in the same thin-line style as the Windows icons.
"""

from __future__ import annotations

import sys
from functools import lru_cache
from typing import Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFont


# Code points shared by Segoe Fluent Icons (Windows 11) and Segoe MDL2 Assets
# (Windows 10 and 11).
GLYPHS = {
    "headset": "\ue7f6",
    "mouse": "\ue962",
    "keyboard": "\ue765",
    "controller": "\ue7fc",
    "phone": "\ue8ea",
    "speaker": "\ue7f5",
    "microphone": "\ue720",
    "other": "\ue702",      # Bluetooth sign: the type could not be determined
    "app": "\ue83f",        # battery: GearPulse itself
}

LOW_BATTERY = 20
MAX_STRIP_DEVICES = 6

_ICON_FONTS = ("C:/Windows/Fonts/SegoeIcons.ttf", "C:/Windows/Fonts/segmdl2.ttf")
_TEXT_FONTS = (
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)
_BOLD_FONTS = (
    "C:/Windows/Fonts/seguisb.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)

Device = Tuple[str, Optional[int], str]
Color = Tuple[int, int, int, int]


def taskbar_uses_light_theme() -> bool:
    """Return whether the Windows taskbar is currently light."""
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            return bool(winreg.QueryValueEx(key, "SystemUsesLightTheme")[0])
    except OSError:
        return False


def glyph_color(light: bool) -> Color:
    return (26, 26, 26, 255) if light else (255, 255, 255, 255)


def level_color(level: Optional[int], light: bool) -> Color:
    """Battery text looks like normal taskbar text and only turns red when low."""
    if level is not None and level <= LOW_BATTERY:
        return (196, 43, 28, 255) if light else (255, 120, 110, 255)
    return glyph_color(light)


def level_text(level: Optional[int]) -> str:
    return "–" if level is None else f"{max(0, min(100, int(level)))}%"


@lru_cache(maxsize=64)
def _load_font(paths: Tuple[str, ...], size: int) -> Optional[ImageFont.FreeTypeFont]:
    for path in paths:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return None


def _text_font(paths: Tuple[str, ...], size: int):
    return _load_font(paths, size) or ImageFont.load_default(size=size)


def _draw_glyph(draw, center: Tuple[float, float], kind: str, size: int, color: Color) -> None:
    font = _load_font(_ICON_FONTS, size)
    if font is not None:  # Always present on Windows 10 and 11.
        draw.text(center, GLYPHS.get(kind, GLYPHS["other"]), font=font, fill=color, anchor="mm")


def make_strip_image(
    devices: Sequence[Device], height: int, scale: float, light: bool
) -> Image.Image:
    """Render "glyph percentage" pairs like the native items beside the clock."""
    px = lambda value: max(1, round(value * scale))
    # Devices with a reading come first, so a long nearby list cannot hide them.
    ordered = sorted(devices, key=lambda device: device[1] is None)
    shown = ordered[:MAX_STRIP_DEVICES]
    font = _text_font(_TEXT_FONTS, px(12))
    labels = [level_text(level) for _name, level, _kind in shown]
    widths = [round(font.getlength(label)) for label in labels]
    more = f"+{len(ordered) - len(shown)}" if len(ordered) > len(shown) else ""

    glyph, gap, spacing, padding = px(16), px(6), px(14), px(8)
    width = 2 * padding + sum(glyph + gap + text for text in widths)
    width += spacing * (len(shown) - 1)
    if more:
        width += spacing + round(font.getlength(more))

    # A window pixel with alpha 0 lets clicks through. Alpha 1 is invisible but
    # keeps the whole strip usable for hovering and the right-click menu.
    # It has the text's color, or the soft edges of the text would turn grey.
    image = Image.new("RGBA", (width, height), (*glyph_color(light)[:3], 1))
    draw = ImageDraw.Draw(image)
    middle = height / 2
    x = padding
    for (_name, level, kind), label, text_width in zip(shown, labels, widths):
        _draw_glyph(draw, (x + glyph / 2, middle), kind, glyph, glyph_color(light))
        x += glyph + gap
        draw.text((x, middle), label, font=font, fill=level_color(level, light), anchor="lm")
        x += text_width + spacing
    if more:
        draw.text((x, middle), more, font=font, fill=glyph_color(light), anchor="lm")
    return image


def make_tray_icon(level: Optional[int], kind: str, light: bool = False) -> Image.Image:
    """Render a square tray icon: glyph above the number, never overlapping."""
    size = 64
    image = Image.new("RGBA", (size, size), (*glyph_color(light)[:3], 0))
    draw = ImageDraw.Draw(image)
    if level is None:
        _draw_glyph(draw, (size / 2, size / 2), kind, 60, glyph_color(light))
        return image

    _draw_glyph(draw, (size / 2, 17), kind, 34, glyph_color(light))
    draw.text(
        (size / 2, 63),
        str(max(0, min(100, int(level)))),
        font=_text_font(_BOLD_FONTS, 37),
        fill=level_color(level, light),
        anchor="ms",
    )
    return image
