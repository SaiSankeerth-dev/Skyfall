"""High-DPI supersampled frosted-pearl Orb artwork (light Windows 11 glass aesthetic)."""

from __future__ import annotations

import math
from typing import Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageTk


RGB = Tuple[int, int, int]

STATE_PALETTE: dict[str, tuple[RGB, RGB]] = {
    "Idle": ((15, 98, 254), (56, 189, 248)),
    "Standby": ((0, 152, 255), (56, 189, 248)),
    "Stopped": ((100, 116, 139), (148, 163, 184)),
    "Connecting": ((245, 158, 11), (251, 191, 36)),
    "Live": ((16, 185, 129), (14, 165, 233)),
    "Acting": ((59, 130, 246), (139, 92, 246)),
    "Paused": ((217, 119, 6), (245, 158, 11)),
    "Blocked": ((220, 38, 38), (248, 113, 113)),
}


def _lerp_color(c1: RGB, c2: RGB, t: float) -> RGB:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def render_orb_image(
    size: int,
    status: str = "Idle",
    phase: float = 0.0,
    angle_deg: float = 0.0,
    bg_hex: str = "#F7F8FA",
    energy: float = 0.0,
) -> Image.Image:
    """Render a smooth 4x-supersampled frosted-pearl glass orb (no black surfaces, voice-reactive)."""
    key = "Connecting" if status.startswith("Connecting") else status
    c1, c2 = STATE_PALETTE.get(key, STATE_PALETTE["Idle"])
    busy = key in ("Acting", "Connecting")
    live = key in ("Live", "Acting", "Standby")
    boost = max(0.0, min(1.0, float(energy)))

    bg_rgb = (int(bg_hex[1:3], 16), int(bg_hex[3:5], 16), int(bg_hex[5:7], 16))
    ss = 4
    S = size * ss
    cx = cy = S / 2.0
    canvas = Image.new("RGBA", (S, S), (*bg_rgb, 255))

    # Vibrant tinted halo (expands smoothly with live mic RMS energy!)
    pulse = 0.5 + 0.5 * math.sin(phase)
    glow = Image.new("RGBA", (S, S), (*c1, 0))
    gd = ImageDraw.Draw(glow)
    outer_r = S * (0.435 + 0.02 * pulse + 0.04 * boost)
    gd.ellipse(
        (cx - outer_r, cy - outer_r, cx + outer_r, cy + outer_r),
        outline=(*c2, min(255, (195 if live or busy else 135) + int(60 * boost))),
        width=max(3, int(S * (0.052 + 0.02 * boost))),
    )
    glow = glow.filter(ImageFilter.GaussianBlur(radius=S * 0.048))
    canvas = Image.alpha_composite(canvas, glow)

    # Crisp luminous pearl glass sphere (higher contrast, zero dull grey cast)
    body_r = S * 0.415
    for i in range(20):
        frac = 1.0 - (i / 20.0) * 0.90
        r = body_r * frac
        outer_col = _lerp_color((216, 232, 254), c1, 0.24 if live or busy else 0.14)
        inner_col = _lerp_color((255, 255, 255), c2, 0.05)
        col = _lerp_color(outer_col, inner_col, i / 19.0)
        ox = -body_r * 0.13 * (i / 19.0)
        oy = -body_r * 0.16 * (i / 19.0)
        ImageDraw.Draw(canvas).ellipse((cx - r + ox, cy - r + oy, cx + r + ox, cy + r + oy), fill=(*col, 255))

    # Vivid satin-glow bezel
    draw = ImageDraw.Draw(canvas)
    bezel_col = _lerp_color((148, 197, 255), c1, 0.62 if live or busy else 0.45)
    draw.ellipse(
        (cx - body_r, cy - body_r, cx + body_r, cy + body_r),
        outline=(*bezel_col, 250),
        width=max(3, int(S * 0.028)),
    )

    # Bright orbiting state arc(s)
    arc_r = S * 0.35
    bbox = (cx - arc_r, cy - arc_r, cx + arc_r, cy + arc_r)
    arc_w = max(3, int(S * 0.044))
    if busy:
        draw.arc(bbox, start=angle_deg, end=angle_deg + 125, fill=(*c1, 255), width=arc_w)
        draw.arc(bbox, start=angle_deg + 180, end=angle_deg + 265, fill=(*c2, 240), width=arc_w)
    elif live:
        span = 84 + 18 * pulse
        draw.arc(bbox, start=angle_deg * 0.45, end=angle_deg * 0.45 + span, fill=(*c1, 245), width=arc_w)
        draw.arc(bbox, start=angle_deg * 0.45 + 180, end=angle_deg * 0.45 + 180 + span * 0.7, fill=(*c2, 210), width=max(2, arc_w - 1))

    # Vivid glowing 4-point star emblem with crisp white center sparkle
    star_layer = Image.new("RGBA", (S, S), (*c1, 0))
    sd = ImageDraw.Draw(star_layer)
    star_outer = S * (0.175 + 0.018 * pulse + 0.045 * boost)
    star_inner = star_outer * 0.36
    pts = []
    for k in range(8):
        ang = math.radians(k * 45 - 90 + (angle_deg * 0.1 if busy else 0))
        rad = star_outer if k % 2 == 0 else star_inner
        pts.append((cx + math.cos(ang) * rad, cy + math.sin(ang) * rad))
    sd.polygon(pts, fill=(*c1, 235))
    star_glow = star_layer.filter(ImageFilter.GaussianBlur(radius=S * 0.036))
    canvas = Image.alpha_composite(canvas, star_glow)

    ImageDraw.Draw(canvas).polygon(pts, fill=(*c1, 255))
    inner_pts = [
        (cx + (px - cx) * 0.42, cy + (py - cy) * 0.42) for px, py in pts
    ]
    ImageDraw.Draw(canvas).polygon(inner_pts, fill=(255, 255, 255, 230))

    # Crisp glass specular highlight
    refl = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    ImageDraw.Draw(refl).ellipse(
        (cx - body_r * 0.60, cy - body_r * 0.74, cx + body_r * 0.28, cy - body_r * 0.16),
        fill=(255, 255, 255, 165),
    )
    refl = refl.filter(ImageFilter.GaussianBlur(radius=S * 0.032))
    canvas = Image.alpha_composite(canvas, refl)

    return canvas.resize((size, size), Image.Resampling.LANCZOS).convert("RGB")


def render_orb_photo(
    size: int,
    status: str = "Idle",
    phase: float = 0.0,
    angle_deg: float = 0.0,
    bg_hex: str = "#F7F8FA",
    energy: float = 0.0,
) -> ImageTk.PhotoImage:
    return ImageTk.PhotoImage(
        render_orb_image(size, status=status, phase=phase, angle_deg=angle_deg, bg_hex=bg_hex, energy=energy)
    )
