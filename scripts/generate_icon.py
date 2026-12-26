"""Render the exact signature Skyfall Orb as a supersampled (1024x1024) transparent Windows icon."""

from __future__ import annotations

import os
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

S = 1024


def build_orb_icon(out_ico: Path, out_png: Path | None = None) -> None:
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32)
    cx = cy = S * 0.5
    dx = xx - cx
    dy = yy - cy
    dist = np.sqrt(dx * dx + dy * dy)

    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # 1. Soft ambient blue-slate halo + grounded drop shadow (transparent background!)
    outer_shadow = np.exp(-((np.sqrt(dx * dx + (dy - 24.0) ** 2)) / 390.0) ** 2.6) * 0.34
    sh = np.zeros((S, S, 4), dtype=np.uint8)
    sh[:, :, 0] = 10
    sh[:, :, 1] = 28
    sh[:, :, 2] = 68
    sh[:, :, 3] = np.clip(outer_shadow * 255.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(sh, mode="RGBA"))

    # 2. Outer luminous orbital arc ring (matching .orb-ring: #0f62fe -> #38bdf8 -> fade)
    r_mid = 432.0
    half_w = 24.0
    ring_band = np.clip(1.0 - np.abs(dist - r_mid) / half_w, 0.0, 1.0)
    # Soft anti-aliased radial profile
    ring_alpha = np.power(ring_band, 0.55)
    angle = np.arctan2(dy, dx)  # -pi..pi
    # Make a sleek sweeping arc covering ~250 degrees peaking at top-right (-pi/3)
    delta = np.angle(np.exp(1j * (angle + 1.05)))
    arc_env = np.clip(1.0 - np.abs(delta) / 2.25, 0.0, 1.0)
    arc_taper = np.power(arc_env, 0.72)
    total_ra = ring_alpha * (0.16 + 0.84 * arc_taper)

    # Smooth cobalt-to-sky color sweep along arc
    mix = np.clip((delta + 2.2) / 4.4, 0.0, 1.0)
    rr = 14.0 * (1.0 - mix) + 56.0 * mix
    rg = 98.0 * (1.0 - mix) + 189.0 * mix
    rb = 254.0 * (1.0 - mix) + 248.0 * mix
    ring_arr = np.zeros((S, S, 4), dtype=np.uint8)
    ring_arr[:, :, 0] = np.clip(rr, 0, 255).astype(np.uint8)
    ring_arr[:, :, 1] = np.clip(rg, 0, 255).astype(np.uint8)
    ring_arr[:, :, 2] = np.clip(rb, 0, 255).astype(np.uint8)
    ring_arr[:, :, 3] = np.clip(total_ra * 245.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(ring_arr, mode="RGBA"))

    # Tiny luminous bead at the arc leading tip (pure RGB white/sky, no black halo!)
    tip_ang = -1.05 + 1.15
    tx = cx + np.cos(tip_ang) * r_mid
    ty = cy + np.sin(tip_ang) * r_mid
    bd_tip = np.sqrt((xx - tx) ** 2 + (yy - ty) ** 2)
    tip_glow = np.exp(-(bd_tip / 24.0) ** 2) * 0.92
    tip_arr = np.zeros((S, S, 4), dtype=np.uint8)
    tip_arr[:, :, 0] = 215
    tip_arr[:, :, 1] = 242
    tip_arr[:, :, 2] = 255
    tip_arr[:, :, 3] = np.clip(tip_glow * 255.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(tip_arr, mode="RGBA"))

    # 3. Main pearl-frost glass sphere (matching .orb-wrap: white -> #e7eef9 -> #d0dff6)
    orb_r = 368.0
    sphere_mask = np.clip((orb_r - dist) * 0.65, 0.0, 1.0)
    # 3D sphere shading from upper-left light (0.32, 0.28)
    ld = np.sqrt(((xx - (cx - 122.0)) / (orb_r * 1.38)) ** 2 + ((yy - (cy - 144.0)) / (orb_r * 1.38)) ** 2)
    lt = np.clip(ld, 0.0, 1.0)
    # Specular glossy glass highlight near top-left
    hd = np.sqrt(((xx - (cx - 118.0)) / 150.0) ** 2 + ((yy - (cy - 138.0)) / 108.0) ** 2)
    spec = np.exp(-hd * hd * 2.1) * 0.85

    # Soft bottom-right sky bounce light inside the glass orb
    bd = np.sqrt(((xx - (cx + 108.0)) / 220.0) ** 2 + ((yy - (cy + 148.0)) / 170.0) ** 2)
    bounce = np.exp(-bd * bd * 2.0) * 0.22

    # Crisp rim Fresnel tint along glass border
    rim = np.clip((dist - (orb_r - 22.0)) / 22.0, 0.0, 1.0) * sphere_mask

    sr = 255.0 * (1.0 - lt) + 198.0 * lt + spec * 45.0 - bounce * 40.0 - rim * 92.0
    sg = 255.0 * (1.0 - lt) + 216.0 * lt + spec * 45.0 - bounce * 8.0 - rim * 48.0
    sb = 255.0 * (1.0 - lt) + 247.0 * lt + spec * 45.0 + bounce * 20.0 + rim * 12.0

    # Thin crisp cobalt border right around sphere perimeter (matching .orb-wrap border)
    border = np.clip(1.0 - np.abs(dist - orb_r) / 6.5, 0.0, 1.0)
    sr = sr * (1.0 - border * 0.72) + 15.0 * (border * 0.72)
    sg = sg * (1.0 - border * 0.72) + 98.0 * (border * 0.72)
    sb = sb * (1.0 - border * 0.72) + 254.0 * (border * 0.72)

    sphere_arr = np.zeros((S, S, 4), dtype=np.uint8)
    sphere_arr[:, :, 0] = np.clip(sr, 0, 255).astype(np.uint8)
    sphere_arr[:, :, 1] = np.clip(sg, 0, 255).astype(np.uint8)
    sphere_arr[:, :, 2] = np.clip(sb, 0, 255).astype(np.uint8)
    sphere_arr[:, :, 3] = np.clip(np.maximum(sphere_mask, border * 0.92) * 255.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(sphere_arr, mode="RGBA"))

    # Subtle glossy crescent reflection on upper glass dome (pure white RGB, zero dark halo!)
    gd = np.sqrt(((xx - (cx - 48.0)) / 185.0) ** 2 + ((yy - (cy - 196.0)) / 92.0) ** 2)
    g_alpha = np.exp(-gd * gd * 1.9) * 0.44 * sphere_mask
    g_arr = np.zeros((S, S, 4), dtype=np.uint8)
    g_arr[:, :, 0] = 255
    g_arr[:, :, 1] = 255
    g_arr[:, :, 2] = 255
    g_arr[:, :, 3] = np.clip(g_alpha * 255.0, 0, 255).astype(np.uint8)
    canvas.alpha_composite(Image.fromarray(g_arr, mode="RGBA"))

    # 4. Exact signature 4-point Skyfall star from skyfall/web/index.html
    # M12 2 L14.6 9.4 L22 12 L14.6 14.6 L12 22 L9.4 14.6 L2 12 L9.4 9.4 Z
    scale = 20.5
    off = cx - 12.0 * scale

    def sp(x: float, y: float) -> tuple[float, float]:
        return (off + x * scale, off + y * scale)

    star_pts = [
        sp(12, 2), sp(14.6, 9.4), sp(22, 12), sp(14.6, 14.6),
        sp(12, 22), sp(9.4, 14.6), sp(2, 12), sp(9.4, 9.4),
    ]

    # Soft cobalt contact shadow beneath the star inside the orb
    st_sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(st_sh).polygon([(x, y + 18) for (x, y) in star_pts], fill=(15, 62, 165, 96))
    canvas.alpha_composite(st_sh.filter(ImageFilter.GaussianBlur(radius=18)))

    # Faceted sapphire-cobalt 4-point star (light upper-left facets, deep royal lower-right facets)
    center = sp(12, 12)
    facets = [
        ([sp(12, 2), sp(14.6, 9.4), center], (56, 134, 255)),     # Top-right mid-bright
        ([sp(12, 2), center, sp(9.4, 9.4)], (118, 178, 255)),     # Top-left bright
        ([sp(9.4, 9.4), center, sp(2, 12)], (72, 146, 255)),      # Left-top bright
        ([sp(2, 12), center, sp(9.4, 14.6)], (15, 98, 254)),      # Left-bottom core
        ([sp(14.6, 9.4), sp(22, 12), center], (20, 108, 254)),    # Right-top core
        ([sp(22, 12), sp(14.6, 14.6), center], (10, 68, 212)),    # Right-bottom deep
        ([sp(9.4, 14.6), center, sp(12, 22)], (14, 78, 226)),     # Bottom-left deep
        ([sp(14.6, 14.6), sp(12, 22), center], (8, 52, 178)),     # Bottom-right shadow
    ]
    star_layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(star_layer)
    for pts, col in facets:
        sd.polygon(pts, fill=(*col, 255))
    # Crisp bright hairline highlight on top-left star edge + subtle white core glint
    sd.line([sp(2, 12), sp(9.4, 9.4), sp(12, 2)], fill=(224, 242, 255, 190), width=4)
    sd.ellipse([center[0] - 18, center[1] - 18, center[0] + 18, center[1] + 18], fill=(235, 246, 255, 95))
    canvas.alpha_composite(star_layer)

    out_ico.parent.mkdir(parents=True, exist_ok=True)
    if out_png is not None:
        canvas.resize((512, 512), Image.Resampling.LANCZOS).save(out_png, format="PNG")
    sizes = [256, 128, 64, 48, 32, 16]
    canvas.resize((256, 256), Image.Resampling.LANCZOS).save(out_ico, format="ICO", sizes=[(sz, sz) for sz in sizes])
    print(f"ORB_ICON_OK: {out_ico} ({out_ico.stat().st_size} B)")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    ico = Path(os.environ.get("SKYFALL_ICO_OUT", str(root / "assets" / "skyfall.ico")))
    png = Path(os.environ.get("SKYFALL_PNG_OUT", str(root / "assets" / "skyfall.png")))
    build_orb_icon(ico, png)
