"""Shared high-DPI rendering for the desktop device list and release artwork."""
from PIL import Image, ImageDraw
from device_icons import _text_font, _BOLD_FONTS, _TEXT_FONTS, _draw_glyph, level_text

BG, CARD, EDGE = "#0b1019", "#151e2c", "#263245"
INK, MUTED, MINT, CORAL = "#f2f6fc", "#a2b2ca", "#61edd0", "#ff907e"
WIDTH, HEIGHT = 590, 112


def font(size, bold=False):
    return _text_font(_BOLD_FONTS if bold else _TEXT_FONTS, size * 2)


def card(device, points, threshold):
    """Return a 2x card. Missing or interrupted readings never become zeroes."""
    name, level, kind = device
    im = Image.new("RGB", (2 * WIDTH, 2 * HEIGHT), BG)
    d = ImageDraw.Draw(im)
    low = level is not None and level <= threshold
    accent = MUTED if level is None else CORAL if low else MINT
    d.rounded_rectangle((1, 1, 1178, 207), 32, fill=CARD, outline=EDGE, width=2)
    d.rounded_rectangle((34, 34, 132, 132), 25, fill="#243048")
    _draw_glyph(d, (83, 82), kind, 52, accent)
    title = " ".join(name.split()) or "Bluetooth device"
    title_font = font(17, True)
    if title_font.getlength(title) > 526:
        title = title[:55]
        while title and title_font.getlength(title + "…") > 526:
            title = title[:-1]
        title += "…"
    d.text((165, 52), title, font=title_font, fill=INK, anchor="lm")
    category = "Bluetooth" if kind == "other" else kind.capitalize()
    status = "No reading" if level is None else "Low battery" if low else "Battery OK"
    d.text((165, 108), f"{category}   /   {status}", font=font(12), fill=MUTED, anchor="lm")
    d.text((1138, 73), level_text(level), font=font(30, True), fill=accent, anchor="rm")
    d.rounded_rectangle((40, 164, 1138, 175), 5, fill="#2c3a50")
    if level:
        d.rounded_rectangle((40, 164, 40 + round(1098 * level / 100), 175), 5, fill=accent)
    if level is not None and len(points) >= 2:
        start, end = points[0][0], points[-1][0]
        floor = min(p[1] for p in points)
        span = max(10, max(p[1] for p in points) - floor)
        prev = None
        for stamp, value in points:
            x = 738 + round(204 * (stamp - start) / max(1, end - start))
            y = 105 - round(62 * (value - floor) / span)
            if prev and stamp - prev[2] < 100:
                d.line((prev[0], prev[1], x, y), fill=accent, width=4)
            d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=accent)
            prev = (x, y, stamp)
    return im
