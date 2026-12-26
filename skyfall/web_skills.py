"""Composable web-design skills, keyword router, local key-art image generator, 3D engine & cursor FX."""

from __future__ import annotations

import io
import json
import math
import os
from pathlib import Path
import re
from typing import Any
import urllib.parse
import urllib.request

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .safety import redact_secrets

# Complete web-designing skill & trigger-keyword taxonomy injected into Skyfall's Site Builder.
WEB_SKILL_REGISTRY: dict[str, dict[str, Any]] = {
    "images": {
        "title": "Visual Art Direction & Local Raster Images",
        "keywords": [
            "image", "images", "img", "photo", "photos", "picture", "pictures",
            "gallery", "poster", "banner", "art", "artwork", "illustration",
            "visual", "visuals", "hero image", "background image", "key art",
            "wallpaper", "thumbnail", "media", "avengers", "doomsday", "movie", "cinema", "film",
        ],
        "rules": (
            "Include real local <img> artwork (assets/hero.png, assets/scene-1.png, assets/scene-2.png) "
            "with descriptive alt text, object-fit: cover, aspect-ratio framing, dark/light gradient scrims "
            "for readable text contrast, and loading='lazy' below the fold. NEVER use broken stock URLs."
        ),
    },
    "three_d": {
        "title": "Interactive 3D Models & Depth Stage",
        "keywords": [
            "3d", "3d model", "3d models", "webgl", "threejs", "three.js", "gltf", "glb",
            "obj", "orbit", "rotate", "perspective", "cube", "sphere", "torus", "planet",
            "tesseract", "hologram", "model viewer", "mesh", "wireframe", "camera",
            "shader", "particles", "avengers", "doomsday", "sci-fi", "space",
        ],
        "rules": (
            "Include an interactive 3D <canvas id='scene-3d'> driven by scene-3d.js supporting "
            "drag-to-orbit, mouse-parallax camera tilt, scroll zoom, specular/glow depth sorting, "
            "and switchable 3D models/modes (tesseract, orbital, crystal, terrain, helix)."
        ),
    },
    "cinematic": {
        "title": "Cinematic Key-Art View & Scrollytelling",
        "keywords": [
            "cinematic", "cenimatic", "cinema", "movie", "film", "trailer", "dramatic",
            "widescreen", "imax", "epic", "teaser", "key art", "poster", "storytelling",
            "scrollytelling", "avengers", "doomsday", "marvel", "sci-fi", "fantasy", "dark", "moody",
        ],
        "rules": (
            "Use a full-bleed 100vh theatrical hero, subtle film-grain & vignette scrims, "
            "slow Ken Burns zoom on imagery, disciplined display typography (Cinzel / Syne / Instrument Serif), "
            "atmospheric depth layering, and bold act-based storytelling sections."
        ),
    },
    "cursor_fx": {
        "title": "Cursor-Interactive Physics (Spotlight, 3D Tilt, Magnetic)",
        "keywords": [
            "cursor", "mouse", "interactive", "hover", "tilt", "3d tilt", "magnetic",
            "spotlight", "parallax", "pointer", "trail", "follow", "micro-interaction",
            "microinteraction", "reactive", "glow follow", "3d", "cinematic", "cenimatic",
        ],
        "rules": (
            "Wire cursor-fx.js for pointer-following card spotlight glows, 3D perspective card tilt "
            "with glare sweep, magnetic pull on primary buttons, smooth optical cursor ring on desktop, "
            "and subtle pointer parallax on hero art — disabled on touch and prefers-reduced-motion."
        ),
    },
    "scroll_motion": {
        "title": "60fps Scroll Choreography & Progress",
        "keywords": [
            "scroll", "parallax", "gsap", "reveal", "animate", "animation", "motion",
            "60fps", "smooth scroll", "sticky", "timeline", "progress bar", "transitions",
        ],
        "rules": (
            "Add a hairline top scroll-progress bar, GPU-only transform/opacity staggered reveals, "
            "optional [data-parallax] depth offsets, and crisp cubic-bezier easing."
        ),
    },
    "gallery_lightbox": {
        "title": "Visual Gallery & Keyboard Lightbox",
        "keywords": [
            "gallery", "lightbox", "carousel", "slider", "showcase", "portfolio",
            "screenshots", "masonry", "case study", "frames", "stills", "concept art",
        ],
        "rules": (
            "Include responsive image showcase frames with click-to-expand fullscreen lightbox "
            "supporting Escape, ArrowLeft, and ArrowRight keyboard navigation."
        ),
    },
    "typography_editorial": {
        "title": "Editorial Typography & Swiss Grid",
        "keywords": [
            "editorial", "minimal", "luxury", "magazine", "swiss", "serif",
            "clean", "human", "craft", "premium", "brutalist", "bauhaus", "typography",
        ],
        "rules": "Use fluid clamp() type scales, tight display tracking, hairline dividers, generous whitespace, and WCAG >= 4.5:1 contrast.",
    },
    "bento_glass": {
        "title": "Bento Grid, Frosted Glass & Data Viz",
        "keywords": [
            "bento", "dashboard", "saas", "glass", "glassmorphism", "modern", "app",
            "startup", "analytics", "metrics", "stats", "table", "chart", "kpi",
        ],
        "rules": "Use asymmetric bento cards, inline SVG/Canvas data visuals, subtle frosted blur only when legible, and clear stat hierarchy.",
    },
    "ecommerce_menu": {
        "title": "Catalog, Filters & Live Estimator",
        "keywords": [
            "shop", "store", "product", "buy", "cart", "menu", "restaurant",
            "cafe", "bakery", "pricing", "checkout", "filter", "booking", "catalog",
        ],
        "rules": "Use category filter chips, variant selectors, and live client-side totals (never fake payment collection).",
    },
    "audio_media": {
        "title": "Video Frame, Audio Player & Visualizer",
        "keywords": ["video", "audio", "music", "podcast", "player", "sound", "visualizer", "equalizer", "mp4", "demo video"],
        "rules": "Frame <video controls playsinline preload='metadata'> with a crisp poster image and optional Canvas visualizer bars.",
    },
    "forms_utility": {
        "title": "Search, Accordions, Tabs & Live Tools",
        "keywords": ["form", "contact", "search", "calculator", "converter", "quiz", "tool", "docs", "faq", "accordion", "tabs", "modal", "cli", "command"],
        "rules": "Include keyboard-accessible tabs, <details> accordions, instant client-side filtering, and live toast confirmations.",
    },
    "a11y_seo_perf": {
        "title": "Accessibility, SEO & Performance Hygiene",
        "keywords": ["a11y", "accessible", "seo", "responsive", "mobile", "fast", "wcag", "performance", "core web vitals"],
        "rules": "Always include viewport meta, description meta, semantic landmarks, focus-visible outlines, reduced-motion fallbacks, and zero secrets.",
    },
}


def detect_web_skills(prompt: str) -> list[str]:
    """Detect every applicable web-design skill from the user's prompt (always includes a11y_seo_perf + scroll_motion)."""
    low = redact_secrets(prompt or "").lower()
    active: list[str] = []
    for key, spec in WEB_SKILL_REGISTRY.items():
        if key in ("a11y_seo_perf", "scroll_motion"):
            continue
        if any(
            (kw in low) if " " in kw else bool(re.search(rf"\b{re.escape(kw)}\b", low) or (len(kw) >= 4 and kw in low))
            for kw in spec["keywords"]
        ):
            active.append(key)
    # Cinematic / 3D / showcase sites automatically get visual artwork + cursor physics!
    if "three_d" in active or "cinematic" in active:
        for auto in ("images", "cursor_fx", "gallery_lightbox"):
            if auto not in active:
                active.append(auto)
    if "scroll_motion" not in active:
        active.append("scroll_motion")
    if "a11y_seo_perf" not in active:
        active.append("a11y_seo_perf")
    return active


def list_web_skills() -> dict[str, Any]:
    """Return the complete web-designing skill & keyword catalog for UI/tools."""
    return {
        "ok": True,
        "count": len(WEB_SKILL_REGISTRY),
        "skills": [
            {"id": k, "title": v["title"], "keywords": v["keywords"], "rules": v["rules"]}
            for k, v in WEB_SKILL_REGISTRY.items()
        ],
    }


def format_skills_directive(prompt: str, skills: list[str] | None = None) -> str:
    chosen = skills if skills is not None else detect_web_skills(prompt)
    lines = ["Activated Web-Design Skills (MUST be visibly implemented in the output):"]
    for k in chosen:
        sp = WEB_SKILL_REGISTRY.get(k)
        if sp:
            lines.append(f"- [{k}] {sp['title']}: {sp['rules']}")
    return "\n".join(lines)


def _hex_to_rgb(hex_color: str, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    h = str(hex_color or "").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) >= 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            pass
    return fallback


def _render_key_art_png(
    out_path: Path,
    *,
    width: int,
    height: int,
    bg_rgb: tuple[int, int, int],
    accent_rgb: tuple[int, int, int],
    accent2_rgb: tuple[int, int, int],
    variant: str = "hero",
    seed: int = 7,
) -> None:
    """Render a high-res, atmospheric, film-grained procedural key-art PNG locally (0 network/quota failures)."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    nx = xx / max(1.0, float(width - 1))
    ny = yy / max(1.0, float(height - 1))

    # Volumetric atmospheric lighting base
    if variant == "hero":
        px, py = 0.68, 0.44
        r1 = np.sqrt(((nx - px) * 1.15) ** 2 + ((ny - py) * 1.35) ** 2)
        glow1 = np.exp(-(r1 / 0.48) ** 1.85)
        r2 = np.sqrt(((nx - 0.18) * 1.0) ** 2 + ((ny - 0.85) * 1.2) ** 2)
        glow2 = np.exp(-(r2 / 0.55) ** 2.0) * 0.52
    elif variant == "scene1":
        r1 = np.sqrt(((nx - 0.50) * 1.1) ** 2 + ((ny - 0.36) * 1.45) ** 2)
        glow1 = np.exp(-(r1 / 0.40) ** 1.9) * 0.95
        r2 = np.sqrt(((nx - 0.82) * 1.2) ** 2 + ((ny - 0.78) * 1.3) ** 2)
        glow2 = np.exp(-(r2 / 0.48) ** 2.0) * 0.46
    else:
        r1 = np.sqrt(((nx - 0.30) * 1.0) ** 2 + ((ny - 0.58) * 1.4) ** 2)
        glow1 = np.exp(-(r1 / 0.44) ** 1.8) * 0.85
        r2 = np.sqrt(((nx - 0.76) * 1.1) ** 2 + ((ny - 0.24) * 1.2) ** 2)
        glow2 = np.exp(-(r2 / 0.42) ** 2.0) * 0.58

    # Subtle diagonal light shafts + horizon band
    beam = np.exp(-((nx - 0.56 + (ny - 0.5) * 0.42) / 0.16) ** 2) * (0.16 + 0.14 * (1.0 - ny))
    horizon = np.exp(-((ny - 0.74) / 0.09) ** 2) * 0.22

    img_arr = np.zeros((height, width, 3), dtype=np.float32)
    for ch in range(3):
        img_arr[:, :, ch] = (
            bg_rgb[ch] * 0.92
            + accent_rgb[ch] * (glow1 * 0.62 + beam * 0.45)
            + accent2_rgb[ch] * (glow2 * 0.52 + horizon * 0.35)
        )

    # Organic layered noise fog
    low_noise = rng.normal(0.0, 1.0, (max(8, height // 18), max(8, width // 18))).astype(np.float32)
    fog_img = Image.fromarray(np.clip((low_noise * 38.0 + 128.0), 0, 255).astype(np.uint8), mode="L")
    fog = np.array(fog_img.resize((width, height), Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(18)), dtype=np.float32) / 255.0
    fog_strength = (fog - 0.5) * 2.0
    for ch in range(3):
        img_arr[:, :, ch] += fog_strength * (accent_rgb[ch] * 0.14 + 14.0)

    # Subtle film grain & edge vignette
    grain = rng.normal(0.0, 3.2, (height, width)).astype(np.float32)
    vig = np.clip(1.0 - 0.62 * (((nx - 0.5) * 1.45) ** 2 + ((ny - 0.5) * 1.4) ** 2), 0.28, 1.0)
    img_arr = (img_arr + grain[:, :, None]) * vig[:, :, None]

    base = Image.fromarray(np.clip(img_arr, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")

    # Crisp architectural / cinema geometric centerpiece overlay
    ov = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    cx = int(width * (0.68 if variant == "hero" else (0.50 if variant == "scene1" else 0.36)))
    cy = int(height * (0.48 if variant != "scene2" else 0.52))
    rad = int(min(width, height) * (0.34 if variant == "hero" else 0.29))

    if variant == "hero":
        # Concentric portal rings + hexagonal sigil + energy arcs
        for mult, col, w, alpha in (
            (1.22, accent2_rgb, 2, 110),
            (1.02, accent_rgb, 3, 185),
            (0.76, (245, 243, 238), 1, 95),
        ):
            rr = int(rad * mult)
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(*col, alpha), width=w)
        hex_pts = [
            (cx + math.cos(math.radians(a)) * rad * 0.88, cy + math.sin(math.radians(a)) * rad * 0.88)
            for a in range(30, 390, 60)
        ]
        d.polygon(hex_pts, outline=(*accent2_rgb, 185), width=2)
        # Inner dramatic chevron/shard core
        core_pts = [(cx, cy - int(rad * 0.48)), (cx + int(rad * 0.34), cy), (cx, cy + int(rad * 0.52)), (cx - int(rad * 0.34), cy)]
        d.polygon(core_pts, fill=(*accent_rgb, 42), outline=(*accent_rgb, 230), width=3)
        # Distant silhouette monolith ridges along bottom horizon
        ridge_pts = [(0, height)]
        for i in range(0, width + 40, 48):
            h_off = int(height * 0.14 + abs(math.sin(i * 0.006 + seed)) * height * 0.12 + rng.uniform(-14, 18))
            ridge_pts.append((i, height - h_off))
        ridge_pts.append((width, height))
        d.polygon(ridge_pts, fill=(bg_rgb[0], bg_rgb[1], bg_rgb[2], 215))
    elif variant == "scene1":
        # Converging multiverse timeline arcs & fracture grid
        for k in range(-4, 5):
            y_off = k * 36
            pts = [(x, int(height * 0.48 + math.sin(x * 0.005 + k * 0.4) * (58 + abs(k) * 14) + y_off)) for x in range(0, width + 20, 28)]
            col = accent2_rgb if k % 2 == 0 else accent_rgb
            d.line(pts, fill=(*col, 95 if abs(k) > 2 else 170), width=2 if abs(k) <= 1 else 1)
        for rr in (rad * 0.4, rad * 0.72, rad * 1.05):
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=(245, 243, 238, 120), width=2)
    else:
        # Dimensional monolith frames & perspective vanishing lines
        for step in range(1, 7):
            scale = step / 6.5
            hw = int(width * 0.44 * scale)
            hh = int(height * 0.40 * scale)
            col = accent2_rgb if step % 2 == 0 else accent_rgb
            d.rectangle([cx - hw, cy - hh, cx + hw, cy + hh], outline=(*col, int(60 + step * 24)), width=2)
        for corner in ((0, 0), (width, 0), (width, height), (0, height)):
            d.line([(cx, cy), corner], fill=(245, 243, 238, 38), width=1)

    # Crisp floating light sparks
    for _ in range(85):
        sx = int(rng.uniform(0, width))
        sy = int(rng.uniform(0, height))
        sr = int(rng.uniform(1, 3.2))
        sc = accent2_rgb if rng.random() > 0.52 else accent_rgb
        d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=(*sc, int(rng.uniform(90, 225))))

    base.alpha_composite(ov.filter(ImageFilter.GaussianBlur(radius=0.5)))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    base.convert("RGB").save(out_path, format="PNG", optimize=True)


_USER_AGENT = "SkyfallSiteBuilder/1.0 (https://github.com/SaiSankeerth-dev/Skyfall)"


def _domain_photo_queries(prompt: str, brief: dict[str, Any]) -> list[str]:
    low = f"{prompt} {brief.get('brand', '')} {brief.get('domain', '')}".lower()
    if any(k in low for k in ("avengers", "doomsday", "marvel", "sci-fi", "cosmos", "space", "galaxy", "nebula", "multiverse", "planet")):
        return ["nebula", "dark storm sky", "brutalist architecture night", "aurora night"]
    if any(k in low for k in ("coffee", "cafe", "espresso", "roast", "bakery", "pastry")):
        return ["espresso coffee", "artisan bakery bread", "cafe interior warm"]
    if any(k in low for k in ("restaurant", "food", "pizza", "dinner", "kitchen", "tea")):
        return ["fine dining food", "artisan restaurant table", "tea ceremony"]
    if any(k in low for k in ("architect", "interior", "studio", "home", "building", "minimal")):
        return ["modern architecture", "minimalist interior daylight", "concrete courtyard"]
    if any(k in low for k in ("music", "concert", "synth", "audio", "podcast", "festival")):
        return ["concert stage lights", "analog synthesizer", "recording studio"]
    if any(k in low for k in ("fitness", "sport", "gym", "run", "health", "yoga")):
        return ["athlete training", "mountain trail runner", "minimal gym interior"]
    if any(k in low for k in ("travel", "hotel", "mountain", "beach", "nature", "forest")):
        return ["mountain landscape mist", "modern boutique hotel", "coastal cliffs sunset"]
    if any(k in low for k in ("movie", "film", "cinema", "trailer", "game", "gaming")):
        return ["cinematic night city", "dramatic clouds horizon", "film camera studio"]
    # Generic safe fallback derived from 2 meaningful prompt words
    stop = {"the", "and", "for", "with", "build", "make", "create", "website", "site", "page", "app", "web", "images", "image", "model", "models", "cursor", "effects", "interactive", "cinematic", "cenimatic", "gallery", "from", "scratch", "all", "other", "things"}
    words = [w for w in re.findall(r"[a-z]{3,}", low) if w not in stop][:2]
    return [" ".join(words) or "modern workspace", "minimalist design"]


def _save_resized_jpeg(raw_bytes: bytes, out_path: Path, width: int, height: int) -> bool:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            if im.width < 420 or im.height < 260:
                return False
            fitted = ImageOps.fit(im, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.45))
            out_path.parent.mkdir(parents=True, exist_ok=True)
            fitted.save(out_path, format="JPEG", quality=88, optimize=True)
            return True
    except Exception:
        return False


def _download_image_bytes(url: str, *, max_bytes: int = 8_000_000, timeout: float = 12.0) -> bytes | None:
    if not url or not url.lower().startswith("https://"):
        return None
    if "upload.wikimedia.org" in url.lower():
        return None  # Wikimedia commonly returns 403 to automated HTTP clients.
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT, "Accept": "image/*,*/*;q=0.8"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            if ctype and not ("image/" in ctype or "octet-stream" in ctype):
                return None
            data = resp.read(max_bytes + 1)
            return data if 5_000 <= len(data) <= max_bytes else None
    except Exception:
        return None


def _fetch_nasa_candidates(query: str, limit: int = 6) -> list[dict[str, str]]:
    url = f"https://images-api.nasa.gov/search?q={urllib.parse.quote(query)}&media_type=image&page_size={max(4, limit)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=10.0) as resp:
            payload = json.loads(resp.read(200_000).decode("utf-8", errors="ignore"))
        out: list[dict[str, str]] = []
        for it in (payload.get("collection", {}).get("items") or []):
            data0 = (it.get("data") or [{}])[0]
            href = str((it.get("links") or [{}])[0].get("href") or "")
            if not href.lower().startswith("https://"):
                continue
            hi = href.replace("~small.", "~large.").replace("~thumb.", "~large.")
            out.append({
                "url": hi,
                "fallback_url": href,
                "title": str(data0.get("title") or query)[:90],
                "creator": str(data0.get("center") or "NASA Public Domain")[:60],
                "license": "Public Domain (NASA)",
                "source": "nasa",
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _fetch_openverse_candidates(query: str, limit: int = 12) -> list[dict[str, str]]:
    """Fetch CC-licensed real photos (single batched request to avoid anonymous 429 rate limits)."""
    url = (
        f"https://api.openverse.org/v1/images/?q={urllib.parse.quote(query)}"
        f"&page_size={max(6, min(20, limit))}&source=flickr,rawpixel,stockvault,smithsonian"
    )
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        with urllib.request.urlopen(req, timeout=12.0) as resp:
            payload = json.loads(resp.read(300_000).decode("utf-8", errors="ignore"))
        out: list[dict[str, str]] = []
        for it in (payload.get("results") or []):
            w, h = int(it.get("width") or 0), int(it.get("height") or 0)
            if w and h and (w < 640 or h > w * 1.15):
                continue  # Prefer crisp landscape photos
            du = str(it.get("url") or "")
            th = str(it.get("thumbnail") or "")
            if not du.startswith("https://") and not th.startswith("https://"):
                continue
            out.append({
                "url": du if du.startswith("https://") else th,
                "fallback_url": th if th.startswith("https://") else "",
                "title": re.sub(r"<[^>]+>", "", str(it.get("title") or query)).strip()[:90],
                "creator": str(it.get("creator") or "Openverse Contributor")[:60],
                "license": f"CC {str(it.get('license') or 'BY').upper()}",
                "source": f"openverse:{it.get('source', 'cc')}",
                "landing": str(it.get("foreign_landing_url") or ""),
            })
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _try_gemini_image(prompt: str, out_path: Path) -> bool:
    """Opt-in Gemini image generation when SKYFALL_USE_GEMINI_IMAGES=1 and key has quota."""
    if os.getenv("SKYFALL_USE_GEMINI_IMAGES", "").strip() != "1":
        return False
    key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    if not key:
        return False
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=25000))
        model_order = [os.getenv("SKYFALL_IMAGE_MODEL", "").strip(), "gemini-3.1-flash-lite-image", "gemini-2.5-flash-image"]
        for mdl in [m for m in model_order if m]:
            try:
                resp = client.models.generate_content(model=mdl, contents=prompt)
                for cand in (getattr(resp, "candidates", None) or []):
                    for part in (getattr(cand.content, "parts", None) or []):
                        inline = getattr(part, "inline_data", None)
                        if inline and getattr(inline, "data", None):
                            return _save_resized_jpeg(bytes(inline.data), out_path, 1280, 720) if out_path.suffix.lower() in (".jpg", ".jpeg") else (
                                out_path.write_bytes(bytes(inline.data)) or True
                            )
            except Exception as exc:
                if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc):
                    return False  # Free-tier image quota is 0; fail fast cleanly.
    except Exception:
        return False
    return False


def _find_existing_slot_asset(assets_dir: Path, stem: str) -> str | None:
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        p = assets_dir / f"{stem}{ext}"
        if p.is_file() and p.stat().st_size >= 15_000:
            return f"assets/{p.name}"
    return None


def generate_site_images(
    site_dir: Path,
    brief: dict[str, Any],
    prompt: str,
    *,
    allow_network: bool = True,
    preserve_existing: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    """Fetch/save real local images in <site_dir>/assets/ (Gemini opt-in -> NASA / Openverse CC photos -> offline procedural fallback)."""
    assets_dir = site_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    colors = brief.get("colors") or {}
    bg_rgb = _hex_to_rgb(str(colors.get("bg", "#080C0A")), (8, 12, 10))
    ac_rgb = _hex_to_rgb(str(colors.get("accent", "#22C55E")), (34, 197, 94))
    ac2_rgb = _hex_to_rgb(str(colors.get("accent2", "#D4A843")), (212, 168, 67))
    brand = str(brief.get("brand") or prompt[:32])
    seed_base = sum(ord(c) for c in brand) % 997 + 11

    slots = [
        ("hero", 1280, 720, "hero", seed_base),
        ("scene-1", 960, 600, "scene1", seed_base + 17),
        ("scene-2", 960, 600, "scene2", seed_base + 31),
        ("scene-3", 960, 600, "scene2", seed_base + 53),
    ]
    net_ok = allow_network and (os.getenv("SKYFALL_OFFLINE_IMAGES", "").strip() != "1")
    queries = _domain_photo_queries(prompt, brief)
    candidates: list[dict[str, str]] = []
    if net_ok:
        is_space = any(k in f"{prompt} {brief.get('domain', '')}".lower() for k in ("avengers", "doomsday", "marvel", "sci-fi", "space", "cosmos", "nebula", "planet", "galaxy"))
        if is_space:
            candidates.extend(_fetch_nasa_candidates("nebula", limit=6))
            candidates.extend(_fetch_nasa_candidates("aurora earth night", limit=4))
        ov = _fetch_openverse_candidates(queries[0], limit=10)
        if not ov and len(queries) > 1:
            ov = _fetch_openverse_candidates(queries[1], limit=10)
        candidates.extend(ov)

    generated: list[str] = []
    credits: list[str] = []
    sources: dict[str, str] = {}
    used_urls: set[str] = set()
    cand_idx = 0

    for stem, w, h, var, sd in slots:
        if preserve_existing:
            existing = _find_existing_slot_asset(assets_dir, stem)
            if existing:
                generated.append(existing)
                sources[stem] = "existing_local_asset"
                credits.append(f"- `{existing}` — Provided/generated local artwork (curated project asset)")
                continue

        # 1. Opt-in Gemini Image API (if quota enabled)
        jpg_out = assets_dir / f"{stem}.jpg"
        iprompt = f"Widescreen cinematic photograph for {brand}: {prompt[:160]}, no text, no logos"
        if net_ok and _try_gemini_image(iprompt, jpg_out):
            generated.append(f"assets/{jpg_out.name}")
            sources[stem] = "gemini_image_api"
            credits.append(f"- `assets/{jpg_out.name}` — Generated via Gemini Image API")
            continue

        # 2. Zero-key real web photography (NASA Public Domain / Openverse CC Flickr/Rawpixel)
        fetched = False
        while net_ok and cand_idx < len(candidates):
            c = candidates[cand_idx]
            cand_idx += 1
            if c["url"] in used_urls:
                continue
            used_urls.add(c["url"])
            raw = _download_image_bytes(c["url"]) or (
                _download_image_bytes(c["fallback_url"]) if c.get("fallback_url") else None
            )
            if raw and _save_resized_jpeg(raw, jpg_out, w, h):
                generated.append(f"assets/{jpg_out.name}")
                sources[stem] = c["source"]
                link_note = f" ({c['landing']})" if c.get("landing") else ""
                credits.append(f"- `assets/{jpg_out.name}` — \"{c['title']}\" by {c['creator']} · {c['license']} · {c['source']}{link_note}")
                fetched = True
                break
        if fetched:
            continue

        # 3. Last-resort offline procedural backdrop (honestly labeled!)
        png_out = assets_dir / f"{stem}.png"
        _render_key_art_png(png_out, width=w, height=h, bg_rgb=bg_rgb, accent_rgb=ac_rgb, accent2_rgb=ac2_rgb, variant=var, seed=sd)
        generated.append(f"assets/{png_out.name}")
        sources[stem] = "procedural_offline"
        credits.append(f"- `assets/{png_out.name}` — Offline procedural fallback art (no remote image fetched)")

    credits_md = "# Image Assets & Attribution\n\n" + "\n".join(credits) + "\n"
    (assets_dir / "CREDITS.md").write_text(credits_md, encoding="utf-8")
    return generated, {"sources": sources, "credits_path": "assets/CREDITS.md"}


def generate_site_extras(site_dir: Path, brief: dict[str, Any]) -> list[str]:
    """Generate launch-ready site files: favicon.svg, robots.txt, and manifest.webmanifest."""
    colors = brief.get("colors") or {}
    bg = str(colors.get("bg") or "#0A0E0C")
    accent = str(colors.get("accent") or "#22C55E")
    accent2 = str(colors.get("accent2") or "#D4A843")
    brand = str(brief.get("brand") or "Site").strip()
    initial = re.sub(r"[^A-Za-z0-9]", "", brand)[:1].upper() or "S"
    assets_dir = site_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    fav_svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" role="img" aria-label="{brand}">'
        f'<rect width="64" height="64" rx="14" fill="{bg}"/>'
        f'<polygon points="32,8 54,20 54,44 32,56 10,44 10,20" fill="none" stroke="{accent2}" stroke-width="3"/>'
        f'<circle cx="32" cy="32" r="14" fill="{accent}" fill-opacity="0.22" stroke="{accent}" stroke-width="2"/>'
        f'<text x="32" y="39" text-anchor="middle" font-family="Segoe UI,Arial,sans-serif" font-size="22" font-weight="700" fill="#F1EFE9">{initial}</text>'
        '</svg>\n'
    )
    (assets_dir / "favicon.svg").write_text(fav_svg, encoding="utf-8")
    (site_dir / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")
    manifest = {
        "name": brand,
        "short_name": brand[:16],
        "start_url": "./index.html",
        "display": "standalone",
        "background_color": bg,
        "theme_color": bg,
        "description": str(brief.get("hero_sub") or brand)[:160],
        "icons": [{"src": "assets/favicon.svg", "sizes": "any", "type": "image/svg+xml"}],
    }
    (site_dir / "manifest.webmanifest").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return ["assets/favicon.svg", "robots.txt", "manifest.webmanifest"]


SCENE_3D_JS = r"""(() => {
  "use strict";
  const canvas = document.getElementById("scene-3d");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const hudEl = document.getElementById("scene-hud");
  const modeReadout = document.getElementById("scene-mode-label");

  const cs = getComputedStyle(document.documentElement);
  const accent = cs.getPropertyValue("--accent").trim() || "#22C55E";
  const accent2 = cs.getPropertyValue("--accent2").trim() || "#D4A843";
  const ink = cs.getPropertyValue("--ink").trim() || "#F1EFE9";

  const MODELS = {
    tesseract: { label: "TESSERACT CORE", speed: 0.006, spread: 1.0, kind: "tesseract" },
    orbital:   { label: "ORBITAL ARRAY",  speed: 0.010, spread: 1.18, kind: "orbital" },
    crystal:   { label: "PRISM LATTICE",  speed: 0.0085, spread: 1.05, kind: "crystal" },
  };
  let active = MODELS.tesseract;
  let rotX = 0.36, rotY = 0.45, targetZoom = 1.0, zoom = 1.0;
  let velX = 0, velY = 0, dragging = false, lx = 0, ly = 0;
  let W = 0, H = 0, mx = 0, my = 0;

  function resize() {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    W = canvas.clientWidth || window.innerWidth;
    H = canvas.clientHeight || Math.max(420, window.innerHeight * 0.85);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener("resize", resize);

  const cubeV = [];
  for (const x of [-1, 1]) for (const y of [-1, 1]) for (const z of [-1, 1]) cubeV.push([x, y, z]);
  const cubeE = [];
  for (let i = 0; i < 8; i++) for (let j = i + 1; j < 8; j++) {
    if (((cubeV[i][0] !== cubeV[j][0]) + (cubeV[i][1] !== cubeV[j][1]) + (cubeV[i][2] !== cubeV[j][2])) === 1) cubeE.push([i, j]);
  }
  const octV = [[0,1.25,0],[0,-1.25,0],[1,0,0],[-1,0,0],[0,0,1],[0,0,-1]];
  const octE = [[0,2],[0,3],[0,4],[0,5],[1,2],[1,3],[1,4],[1,5],[2,4],[4,3],[3,5],[5,2]];
  const particles = Array.from({ length: 150 }, (_, i) => {
    const phi = (i * 2.39996) % (Math.PI * 2);
    const r = 1.65 + ((i * 53) % 100) / 52;
    const y = (((i * 29) % 100) / 50 - 1) * 1.35;
    return { x: Math.cos(phi) * r, y, z: Math.sin(phi) * r, sz: 1.0 + (i % 3) * 0.85, p: i * 0.41 };
  });

  function rot(p, rx, ry, rz) {
    let [x, y, z] = p;
    let c = Math.cos(ry), s = Math.sin(ry);
    [x, z] = [x * c + z * s, -x * s + z * c];
    c = Math.cos(rx); s = Math.sin(rx);
    [y, z] = [y * c - z * s, y * s + z * c];
    c = Math.cos(rz); s = Math.sin(rz);
    [x, y] = [x * c - y * s, x * s + y * c];
    return [x, y, z];
  }
  function proj(p, cx, cy, sc) {
    const fov = 4.6;
    const d = fov / Math.max(0.9, fov + p[2]);
    return { x: cx + p[0] * sc * d, y: cy + p[1] * sc * d, d, z: p[2] };
  }
  function ring(cx, cy, sc, r, segs, rx, ry, rz, color, lw, dash) {
    ctx.beginPath();
    ctx.setLineDash(dash || []);
    for (let i = 0; i <= segs; i++) {
      const a = (i / segs) * Math.PI * 2;
      const pt = proj(rot([Math.cos(a) * r, Math.sin(a) * r, 0], rx, ry, rz), cx, cy, sc);
      if (i === 0) ctx.moveTo(pt.x, pt.y); else ctx.lineTo(pt.x, pt.y);
    }
    ctx.strokeStyle = color; ctx.lineWidth = lw; ctx.stroke(); ctx.setLineDash([]);
  }

  let t = 0;
  function frame() {
    t += active.speed;
    if (!dragging && !reduced) {
      rotY += active.speed + velY;
      rotX = Math.max(-1.25, Math.min(1.25, rotX + velX));
      velX *= 0.92; velY *= 0.92;
    }
    zoom += (targetZoom - zoom) * 0.1;
    ctx.clearRect(0, 0, W, H);
    const cx = (W > 860 ? W * 0.67 : W * 0.5) + mx * 18;
    const cy = H * 0.50 + my * 14;
    const sc = Math.min(W, H) * 0.25 * active.spread * zoom;

    const g = ctx.createRadialGradient(cx, cy, 4, cx, cy, sc * 1.6);
    g.addColorStop(0, accent + "55");
    g.addColorStop(0.45, accent2 + "18");
    g.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.arc(cx, cy, sc * 1.6, 0, Math.PI * 2); ctx.fill();

    if (active.kind === "tesseract") {
      ring(cx, cy, sc, 1.56, 6, rotX + t * 0.45, rotY, 0.2, accent2, 2.0);
      ring(cx, cy, sc, 1.84, 72, rotX - 0.8, rotY * 1.1, -t * 0.3, accent, 1.5, [7, 7]);
      const pO = cubeV.map((v) => proj(rot([v[0]*0.74,v[1]*0.74,v[2]*0.74], rotX+t*0.35, rotY+t*0.65, t*0.18), cx, cy, sc));
      const ins = 0.50 + Math.sin(t * 2.0) * 0.04;
      const pI = cubeV.map((v) => proj(rot([v[0]*ins,v[1]*ins,v[2]*ins], -rotX+t*0.8, rotY-t*0.55, -t*0.24), cx, cy, sc));
      ctx.strokeStyle = accent; ctx.lineWidth = 1.6;
      cubeE.forEach(([a,b]) => { ctx.beginPath(); ctx.moveTo(pO[a].x,pO[a].y); ctx.lineTo(pO[b].x,pO[b].y); ctx.stroke(); });
      ctx.strokeStyle = accent2; ctx.lineWidth = 1.2;
      cubeE.forEach(([a,b]) => { ctx.beginPath(); ctx.moveTo(pI[a].x,pI[a].y); ctx.lineTo(pI[b].x,pI[b].y); ctx.stroke(); });
      ctx.strokeStyle = ink + "44"; ctx.lineWidth = 0.85;
      for (let i = 0; i < 8; i++) { ctx.beginPath(); ctx.moveTo(pO[i].x,pO[i].y); ctx.lineTo(pI[i].x,pI[i].y); ctx.stroke(); }
    } else if (active.kind === "orbital") {
      for (let k = 0; k < 5; k++) {
        ring(cx, cy, sc, 0.78 + k * 0.28, 72, rotX + k * 0.42 + t * 0.25, rotY + k * 0.3, k * 0.5, k % 2 ? accent2 : accent, k === 2 ? 2.2 : 1.3, k % 2 ? [10, 6] : []);
      }
      const pC = octV.map((v) => proj(rot([v[0]*0.65,v[1]*0.65,v[2]*0.65], rotX, rotY + t, 0), cx, cy, sc));
      ctx.strokeStyle = ink; ctx.lineWidth = 1.6;
      octE.forEach(([a,b]) => { ctx.beginPath(); ctx.moveTo(pC[a].x,pC[a].y); ctx.lineTo(pC[b].x,pC[b].y); ctx.stroke(); });
    } else {
      ring(cx, cy, sc, 1.48, 8, rotX + t * 0.3, rotY - t * 0.2, 0, accent, 1.5);
      const p1 = octV.map((v) => proj(rot([v[0]*1.05,v[1]*1.05,v[2]*1.05], rotX + t*0.5, rotY + t*0.6, 0.2), cx, cy, sc));
      const p2 = octV.map((v) => proj(rot([v[0]*0.68,v[1]*0.68,v[2]*0.68], -rotX, rotY - t, 0.7), cx, cy, sc));
      ctx.strokeStyle = accent2; ctx.lineWidth = 2.0;
      octE.forEach(([a,b]) => { ctx.beginPath(); ctx.moveTo(p1[a].x,p1[a].y); ctx.lineTo(p1[b].x,p1[b].y); ctx.stroke(); });
      ctx.strokeStyle = accent; ctx.lineWidth = 1.5;
      octE.forEach(([a,b]) => { ctx.beginPath(); ctx.moveTo(p2[a].x,p2[a].y); ctx.lineTo(p2[b].x,p2[b].y); ctx.stroke(); });
    }

    ctx.beginPath(); ctx.arc(cx, cy, 5 + Math.sin(t * 2.8) * 1.4, 0, Math.PI * 2);
    ctx.fillStyle = ink; ctx.fill();

    const ps = particles.map((p) => ({
      ...proj(rot([p.x, p.y + Math.sin(t * 1.3 + p.p) * 0.08, p.z], rotX * 0.65, rotY + t * 0.22, 0), cx, cy, sc),
      sz: p.sz, pick: p.p % 2,
    })).sort((a, b) => b.z - a.z);
    ps.forEach((p) => {
      ctx.globalAlpha = Math.max(0.14, Math.min(0.92, (p.d - 0.55) * 0.95));
      ctx.fillStyle = p.pick > 1 ? accent2 : accent;
      ctx.beginPath(); ctx.arc(p.x, p.y, Math.max(0.8, p.sz * p.d), 0, Math.PI * 2); ctx.fill();
    });
    ctx.globalAlpha = 1;

    if (hudEl) {
      const dy = (((rotY * 180) / Math.PI) % 360 + 360) % 360;
      const dx = (((rotX * 180) / Math.PI) % 360 + 360) % 360;
      hudEl.textContent = `${String(Math.round(dy)).padStart(3, "0")}° / ${String(Math.round(dx)).padStart(3, "0")}° · ${Math.round(zoom * 100)}%`;
    }
    if (!reduced) requestAnimationFrame(frame);
  }
  frame();

  canvas.addEventListener("pointerdown", (e) => { dragging = true; lx = e.clientX; ly = e.clientY; try { canvas.setPointerCapture(e.pointerId); } catch (_) {} });
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    mx = ((e.clientX - r.left) / Math.max(1, r.width) - 0.5) * 2;
    my = ((e.clientY - r.top) / Math.max(1, r.height) - 0.5) * 2;
    if (!dragging) return;
    velY = (e.clientX - lx) * 0.008;
    velX = (e.clientY - ly) * 0.008;
    rotY += velY;
    rotX = Math.max(-1.25, Math.min(1.25, rotX + velX));
    lx = e.clientX; ly = e.clientY;
    if (reduced) frame();
  });
  const end = (e) => { dragging = false; try { canvas.releasePointerCapture(e.pointerId); } catch (_) {} };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    targetZoom = Math.max(0.68, Math.min(1.55, targetZoom - e.deltaY * 0.0008));
    if (reduced) frame();
  }, { passive: false });

  document.querySelectorAll("[data-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = MODELS[btn.getAttribute("data-model")];
      if (!m) return;
      active = m;
      document.querySelectorAll("[data-model]").forEach((b) => {
        const on = b === btn;
        b.classList.toggle("active", on);
        b.setAttribute("aria-pressed", on ? "true" : "false");
      });
      if (modeReadout) modeReadout.textContent = `3D MODEL: ${m.label} · DRAG TO ORBIT · SCROLL TO ZOOM`;
      if (reduced) frame();
    });
  });
})();
"""


CURSOR_FX_JS = r"""(() => {
  "use strict";
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const fine = window.matchMedia && window.matchMedia("(pointer: fine)").matches;

  // Scroll progress hairline bar
  const bar = document.createElement("div");
  bar.className = "sf-scroll-progress";
  bar.style.cssText = "position:fixed;top:0;left:0;height:2px;width:0%;z-index:9999;pointer-events:none;background:linear-gradient(90deg,var(--accent,#22C55E),var(--accent2,#D4A843));transition:width 0.08s linear;";
  document.body.appendChild(bar);
  window.addEventListener("scroll", () => {
    const h = document.documentElement.scrollHeight - window.innerHeight;
    bar.style.width = h > 0 ? `${Math.min(100, (window.scrollY / h) * 100)}%` : "0%";
  }, { passive: true });

  // Lightbox with Prev / Next / ArrowLeft / ArrowRight / Escape / Counter / Caption
  const lbImgs = Array.from(document.querySelectorAll(".gallery-img, [data-lightbox]"));
  lbImgs.forEach((img, startIdx) => {
    img.style.cursor = "zoom-in";
    img.addEventListener("click", () => {
      let idx = startIdx;
      const ov = document.createElement("div");
      ov.setAttribute("role", "dialog");
      ov.setAttribute("aria-modal", "true");
      ov.setAttribute("aria-label", "Image gallery viewer");
      ov.style.cssText = "position:fixed;inset:0;z-index:2147483630;background:rgba(5,8,7,0.94);backdrop-filter:blur(12px);display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;padding:28px;";
      const big = document.createElement("img");
      big.style.cssText = "max-width:90vw;max-height:76vh;border-radius:10px;border:1px solid rgba(255,255,255,0.2);box-shadow:0 24px 80px rgba(0,0,0,0.7);object-fit:contain;";
      const meta = document.createElement("div");
      meta.style.cssText = "display:flex;align-items:center;gap:16px;color:#F1EFE9;font:500 13px 'Inter','Segoe UI',sans-serif;max-width:86vw;text-align:center;";
      const prevBtn = document.createElement("button");
      prevBtn.type = "button"; prevBtn.textContent = "← Prev";
      prevBtn.style.cssText = "background:rgba(255,255,255,0.08);color:#F1EFE9;border:1px solid rgba(255,255,255,0.22);padding:6px 14px;border-radius:999px;cursor:pointer;";
      const nextBtn = document.createElement("button");
      nextBtn.type = "button"; nextBtn.textContent = "Next →";
      nextBtn.style.cssText = prevBtn.style.cssText;
      const closeBtn = document.createElement("button");
      closeBtn.type = "button"; closeBtn.textContent = "Close [Esc]";
      closeBtn.style.cssText = "position:absolute;top:18px;right:20px;background:rgba(255,255,255,0.1);color:#F1EFE9;border:1px solid rgba(255,255,255,0.25);padding:7px 14px;border-radius:999px;cursor:pointer;";
      const cap = document.createElement("span");
      const paint = () => {
        const cur = lbImgs[idx];
        big.src = cur.currentSrc || cur.getAttribute("src") || "";
        big.alt = cur.getAttribute("alt") || "";
        const cText = cur.getAttribute("data-caption") || cur.getAttribute("alt") || "";
        cap.textContent = `${idx + 1} / ${lbImgs.length}${cText ? " — " + cText : ""}`;
      };
      const step = (d) => { idx = (idx + d + lbImgs.length) % lbImgs.length; paint(); };
      const close = () => { ov.remove(); document.body.style.overflow = ""; document.removeEventListener("keydown", onKey); };
      const onKey = (e) => {
        if (e.key === "Escape") close();
        else if (e.key === "ArrowRight") step(1);
        else if (e.key === "ArrowLeft") step(-1);
      };
      prevBtn.addEventListener("click", (e) => { e.stopPropagation(); step(-1); });
      nextBtn.addEventListener("click", (e) => { e.stopPropagation(); step(1); });
      closeBtn.addEventListener("click", close);
      ov.addEventListener("click", (e) => { if (e.target === ov) close(); });
      if (lbImgs.length > 1) meta.append(prevBtn, cap, nextBtn); else meta.append(cap);
      ov.append(closeBtn, big, meta);
      document.body.style.overflow = "hidden";
      document.addEventListener("keydown", onKey);
      paint();
      document.body.appendChild(ov);
    });
  });

  // Mobile hamburger menu toggle
  const navToggle = document.getElementById("nav-toggle");
  const primaryNav = document.getElementById("primary-nav");
  if (navToggle && primaryNav) {
    const closeMenu = () => { primaryNav.classList.remove("nav-open"); navToggle.setAttribute("aria-expanded", "false"); };
    navToggle.addEventListener("click", () => {
      const open = primaryNav.classList.toggle("nav-open");
      navToggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    primaryNav.querySelectorAll("a").forEach((a) => a.addEventListener("click", closeMenu));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeMenu(); });
  }

  // Active section scroll-spy on nav links
  const navLinks = Array.from(document.querySelectorAll(".nav-links a[href^='#']"));
  const spyTargets = navLinks.map((a) => ({ a, sec: document.querySelector(a.getAttribute("href")) })).filter((x) => x.sec);
  if (spyTargets.length && "IntersectionObserver" in window) {
    const spy = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          const id = "#" + en.target.id;
          navLinks.forEach((l) => l.classList.toggle("is-active", l.getAttribute("href") === id));
        }
      });
    }, { rootMargin: "-35% 0px -55% 0px", threshold: 0 });
    spyTargets.forEach((x) => spy.observe(x.sec));
  }

  // Back-to-top floating button
  const topBtn = document.createElement("button");
  topBtn.type = "button";
  topBtn.className = "back-top-btn";
  topBtn.setAttribute("aria-label", "Back to top");
  topBtn.textContent = "↑";
  topBtn.style.cssText = "position:fixed;left:18px;bottom:18px;z-index:9990;width:38px;height:38px;border-radius:999px;border:1px solid var(--border,rgba(255,255,255,0.22));background:rgba(12,16,14,0.86);backdrop-filter:blur(8px);color:var(--ink,#F1EFE9);font:700 15px system-ui,sans-serif;cursor:pointer;opacity:0;pointer-events:none;transition:opacity .2s ease,transform .2s ease;";
  topBtn.addEventListener("click", () => window.scrollTo({ top: 0, behavior: reduced ? "auto" : "smooth" }));
  document.body.appendChild(topBtn);
  window.addEventListener("scroll", () => {
    const show = window.scrollY > 360;
    topBtn.style.opacity = show ? "1" : "0";
    topBtn.style.pointerEvents = show ? "auto" : "none";
  }, { passive: true });

  // Local client-side updates / contact form validation (no backend email sent)
  const form = document.getElementById("updates-form");
  const formStatus = document.getElementById("form-status");
  if (form && formStatus) {
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const emailEl = form.querySelector("input[type='email']");
      const val = (emailEl ? emailEl.value : "").trim();
      if (!val || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(val)) {
        formStatus.textContent = "Please enter a valid email address.";
        return;
      }
      formStatus.textContent = "Preview confirmed locally — no email is transmitted or stored externally.";
      form.reset();
    });
  }

  if (reduced || !fine) return;

  // Smooth optical cursor follower ring
  const ring = document.createElement("div");
  ring.style.cssText = "position:fixed;left:0;top:0;width:30px;height:30px;margin:-15px 0 0 -15px;border-radius:50%;border:1.5px solid var(--accent2,#D4A843);pointer-events:none;z-index:9998;opacity:0;transform:translate3d(-100px,-100px,0);transition:width .18s ease,height .18s ease,margin .18s ease,opacity .2s ease,border-color .18s ease;";
  document.body.appendChild(ring);
  let rx = -100, ry = -100, tx = -100, ty = -100;
  window.addEventListener("pointermove", (e) => {
    tx = e.clientX; ty = e.clientY;
    ring.style.opacity = "0.78";
  }, { passive: true });
  window.addEventListener("pointerleave", () => { ring.style.opacity = "0"; });
  function tickRing() {
    rx += (tx - rx) * 0.16;
    ry += (ty - ry) * 0.16;
    ring.style.transform = `translate3d(${rx}px,${ry}px,0)`;
    requestAnimationFrame(tickRing);
  }
  requestAnimationFrame(tickRing);

  // Interactive cursor spotlight + 3D tilt on cards
  document.querySelectorAll(".card, .tilt-card, .media-card").forEach((card) => {
    card.style.position = card.style.position || "relative";
    card.style.overflow = "hidden";
    card.style.transformStyle = "preserve-3d";
    const glow = document.createElement("span");
    glow.setAttribute("aria-hidden", "true");
    glow.style.cssText = "position:absolute;inset:0;pointer-events:none;opacity:0;transition:opacity .25s ease;";
    card.appendChild(glow);
    card.addEventListener("pointermove", (e) => {
      const r = card.getBoundingClientRect();
      const px = e.clientX - r.left;
      const py = e.clientY - r.top;
      const cx = (px / Math.max(1, r.width) - 0.5) * 2;
      const cy = (py / Math.max(1, r.height) - 0.5) * 2;
      card.style.transform = `perspective(900px) rotateX(${(-cy * 4.5).toFixed(2)}deg) rotateY(${(cx * 4.5).toFixed(2)}deg) translateY(-3px)`;
      glow.style.opacity = "1";
      glow.style.background = `radial-gradient(280px circle at ${px}px ${py}px, color-mix(in srgb, var(--accent,#22C55E) 18%, transparent), transparent 65%)`;
    });
    card.addEventListener("pointerleave", () => {
      card.style.transform = "";
      glow.style.opacity = "0";
    });
  });

  // Magnetic pull on primary buttons
  document.querySelectorAll(".btn, .seg-btn").forEach((btn) => {
    btn.addEventListener("pointermove", (e) => {
      const r = btn.getBoundingClientRect();
      const dx = (e.clientX - (r.left + r.width / 2)) * 0.14;
      const dy = (e.clientY - (r.top + r.height / 2)) * 0.14;
      btn.style.transform = `translate(${dx.toFixed(1)}px, ${dy.toFixed(1)}px)`;
      ring.style.width = "42px"; ring.style.height = "42px"; ring.style.margin = "-21px 0 0 -21px";
    });
    btn.addEventListener("pointerleave", () => {
      btn.style.transform = "";
      ring.style.width = "30px"; ring.style.height = "30px"; ring.style.margin = "-15px 0 0 -15px";
    });
  });
})();
"""


def inject_web_skills_assets(
    site_dir: Path,
    html_text: str,
    brief: dict[str, Any],
    prompt: str,
    *,
    skills: list[str] | None = None,
    allow_network: bool = True,
    preserve_existing: bool = False,
) -> tuple[str, list[str], dict[str, Any]]:
    """Generate & inject requested skill assets (real local photos/artwork, favicon, manifest, robots.txt, scene-3d.js, cursor-fx.js)."""
    active = skills if skills is not None else detect_web_skills(prompt)
    injected: list[str] = []
    img_meta: dict[str, Any] = {"sources": {}, "assets": []}

    # Always generate launch-ready extras (favicon.svg, robots.txt, manifest.webmanifest).
    injected.extend(generate_site_extras(site_dir, brief))

    if "images" in active and (not _is_skyfall_like(prompt) or not (site_dir / "assets" / "hero.png").is_file()):
        imgs, meta = generate_site_images(
            site_dir, brief, prompt, allow_network=allow_network, preserve_existing=preserve_existing
        )
        injected.extend(imgs)
        img_meta = {**meta, "assets": imgs}
        # Rewrite any placeholder assets/hero.png|scene-*.png references to actual saved extensions (.jpg / .png).
        by_stem = {Path(p).stem: p for p in imgs}
        for stem, actual_rel in by_stem.items():
            html_text = re.sub(rf"assets/{re.escape(stem)}\.(?:png|jpe?g|webp)", actual_rel, html_text, flags=re.I)

    if "three_d" in active:
        (site_dir / "scene-3d.js").write_text(SCENE_3D_JS, encoding="utf-8")
        injected.append("scene-3d.js")
        if "scene-3d.js" not in html_text:
            html_text = _inject_script_tag(html_text, "scene-3d.js")

    if "cursor_fx" in active:
        (site_dir / "cursor-fx.js").write_text(CURSOR_FX_JS, encoding="utf-8")
        injected.append("cursor-fx.js")
        if "cursor-fx.js" not in html_text:
            html_text = _inject_script_tag(html_text, "cursor-fx.js")

    return html_text, injected, img_meta


def _is_skyfall_like(prompt: str) -> bool:
    return any(k in (prompt or "").lower() for k in ("skyfall", "windows ai", "desktop ai"))


def _inject_script_tag(html_text: str, src: str) -> str:
    tag = f'<script src="{src}"></script>\n</body>'
    if "</body>" in html_text.lower():
        return re.sub(r"</body>", tag, html_text, count=1, flags=re.I)
    return html_text + f'\n<script src="{src}"></script>\n'
