<div align="center">

<img src="assets/skyfall.png" width="112" alt="Skyfall frosted pearl orb icon" />

# Skyfall

**Local-first Windows 10/11 desktop AI assistant with live voice, parallel multi-cursor swarm, privacy shield, and an autonomous site builder.**

[![Platform: Windows 10/11](https://img.shields.io/badge/platform-Windows%2010%2F11-0f62fe?style=flat-square)](https://github.com/SaiSankeerth-dev/Skyfall)
[![Tools: 88 Non-Blocking](https://img.shields.io/badge/tools-88%20non--blocking-15803d?style=flat-square)](#key-capabilities)
[![Tests: 42 Passing](https://img.shields.io/badge/tests-42%20passing-15803d?style=flat-square)](#verification--secret-scanning)
[![Secrets: 0 Leaks](https://img.shields.io/badge/secrets-0%20leaks-0f766e?style=flat-square)](#safety--security)
[![Release: v2.0.0](https://img.shields.io/badge/release-v2.0.0-d4a843?style=flat-square)](CHANGELOG.md)

[Demo](#-demo) · [What's New](#-whats-new-in-v200) · [Architecture](#-architecture) · [Install](#-quick-install-windows) · [Web Design Skills](#-site-builder--12-web-design-skills) · [Safety](#-safety--security) · [Changelog](CHANGELOG.md)

</div>

---

Skyfall pairs **Gemini Live** (plus optional **Antigravity** and local **Ollama** planner fallback) with native Windows automation—DXGI capture, Windows UI Automation, persistent warm WinRT OCR, a 5-tier grounding router, and human-in-the-loop safety gates. Everything sensitive stays local and per-Windows-user isolated.

> **Platform note:** Built specifically for **Windows 10/11** (`dxcam`, Win32 `SendInput`, Windows UI Automation, WinRT OCR, `System.Speech`, and Edge WebView2).

## Demo

[![Skyfall Demo](brag-output/demo.gif)](https://github.com/SaiSankeerth-dev/Skyfall/raw/main/brag-output/brag.mp4)

- **Full 1080p MP4 with audio:** [Play / Download brag.mp4](https://github.com/SaiSankeerth-dev/Skyfall/raw/main/brag-output/brag.mp4) *(GitHub README strips inline `<video>` elements for repo `.mp4` files, so the GIF auto-plays above.)*
- Storyboard & preview frame: [brag-output/brag-plan.md](brag-output/brag-plan.md) · [brag-output/brag.jpg](brag-output/brag.jpg)

## What's New in v2.0.0

See the full release notes in [CHANGELOG.md](CHANGELOG.md). Highlights:

- **Multi-Cursor Parallel Swarm (`skyfall/swarm.py`)** — up to 4 concurrent non-GUI specialist workers (`Screen Scout`, `Analyst`, `Researcher`, `Planner`, `Scheduler`, `Coder`, `Verifier`) with glowing, labeled, click-through floating cursors, shared blackboard, and HTML report output (`Double-Esc` kills all immediately).
- **Autonomous Expert Site Builder + 12 Web Design Skills (`skyfall/site_builder.py`, `skyfall/web_skills.py`)** — Art Director + parallel HTML/CSS/JS specialists + 29-check QA Critic, blank-canvas live multi-cursor build replay, custom domain profiles, anti-AI-slop enforcement, zero-key real photo fetching (NASA Public Domain + Openverse CC with `assets/CREDITS.md`), interactive 3D `<canvas>` stage, cursor spotlight/tilt/magnetic physics, keyboard lightbox, favicon/manifest/robots, FAQ, and local preview form.
- **Privacy Shield & Zero-Token Screen Watcher (`skyfall/privacy_shield.py`, `skyfall/screen_watcher.py`)** — blocks cloud frames and OCR when password managers, `.env`/key files, or 2FA windows are visible (`0.35 ms`), plus local background watches (`text_appears`, `screen_changes`, `screen_settles`) consuming zero cloud tokens.
- **Warm WinRT OCR (`skyfall/_win_ocr_worker.ps1`)** — persistent background OCR worker (`~25.8 ms` warm vs cold PowerShell spawn).
- **Per-User Daily Planner & Calendar Automation (`skyfall/daily_planner.py`, `skyfall/calendar_tools.py`)** — conflict-free day planning in `%LOCALAPPDATA%\Skyfall\users\<user>\daily_tasks.db`, `.ics` + `VALARM` reminders, optional Google Calendar links, and a **`•••` → Today** tab.
- **Read-Only Gmail Checker & Repo Security Inspector (`skyfall/email_reader.py`, `skyfall/repo_audit.py`)** — IMAP `readonly=True` Gmail polling with OTP masking and prompt-injection flagging, plus mandatory static read-only malware/lifecycle-hook/secret scanning before installing external repos.
- **Custom MCP Client Bridge & Smart Model Router (`skyfall/mcp_client.py`, `skyfall/model_router.py`)** — per-user loopback/HTTPS JSON-RPC 2.0 MCP tool discovery/execution and zero-token local vs Ollama vs fast/heavy Gemini routing.
- **One-Click Windows Desktop App & Signature Orb Icon** — Device-Guard-safe `pythonw.exe scripts\skyfall_app.pyw` launcher with supersampled `assets/skyfall.ico` / `assets/skyfall.png`, live **`Captures: Shown / Hidden`** toggle (`WDA_NONE` by default so Skyfall shows in screenshots and recordings), floating **Live Captions**, compact **`596×92dp` confirmation bar**, and smarter `launch_app()` existing-window focus + Start Menu shortcut resolution.

## Architecture

```mermaid
flowchart LR
    U["User<br/>(Voice · Text · Hotkeys)"] --> UI["Skyfall Desktop UI<br/>(WebView2 Pill · Orb · Captions · Swarm Cursors)"]
    UI --> Core["Skyfall Core (agent.py)<br/>Gemini Live + 88 Non-Blocking Tools"]
    Core --> Guard["SafetyGuard & Privacy Shield<br/>(HITL Confirm · Double-Esc · 0.35 ms Scan)"]
    Core --> Ground["5-Tier Smart Grounding<br/>Custom HTTP → Companion → CDP → UIA → Warm WinRT OCR"]
    Core --> Swarm["Multi-Cursor Swarm<br/>(4 Parallel Workers + Site Builder + 12 Web Skills)"]
    Core --> Life["Local Productivity & Security<br/>(Daily Planner · Calendar .ics · Read-Only Gmail · Repo Audit · MCP)"]
    Core --> Plan["Dual-Brain Planner<br/>(gemini-3.5-flash-lite / 3.1-flash-lite · Ollama fallback)"]
```

## Key Capabilities

| Area | Details |
|---|---|
| **88 Non-Blocking Tools** | Desktop/UIA/OCR control, 5-tier `smart_click`, Flows & conditional workflows, undo checkpoints, dry-run mode, swarm orchestration, `build_website`, `list_web_skills`, daily planner, `.ics` calendar, read-only Gmail, repo audit, MCP client, and model router |
| **Desktop Presence** | Compact translucent pill, 46dp voice-reactive Orb, tray icon, single-instance lock, `Alt+Tab` hiding (`WS_EX_TOOLWINDOW`), meeting auto-hide (`Zoom`/`Meet`/`Teams`/`Webex`), and screenshot/recording visibility toggle (**`•••` → Safety → Captures: Shown / Hidden**) |
| **Live Captions & Permissions** | Click-through floating subtitle pill while speaking; strict ask-before-acting prompts for app launches, debug Chrome, calendar events, and risky clicks; compact `596×92dp` confirm bar |
| **Swarm & Site Studio** | Up to 4 concurrent specialist workers on a shared board with floating cursors and autonomous HTML/CSS/JS site generation + blank-canvas replay |
| **Performance** | DXGI hardware capture (`dxcam`), persistent warm WinRT OCR (`~25.8 ms`), cached bounds & CDP probing, and zero-token local watchers & fast paths |
| **Privacy & Isolation** | Per-Windows-user SQLite task storage (`%LOCALAPPDATA%\Skyfall\users\<user>\`), local `.env` secrets, OTP masking, and NFKC/zero-width prompt-injection detection |

## Site Builder & 12 Web Design Skills

Call `list_web_skills()` or include any keyword below in a `build_website` prompt:

| Skill | What it activates | Example keywords |
|---|---|---|
| `images` | Local real photos (`NASA` / `Openverse CC` + `CREDITS.md`; opt-in Gemini Image API) | `image`, `photo`, `gallery`, `poster`, `key art`, `movie`, `cinema` |
| `three_d` | Interactive 3D `<canvas id="scene-3d">` (drag orbit, scroll zoom, model switcher) | `3d`, `3d model`, `webgl`, `threejs`, `orbit`, `tesseract`, `hologram` |
| `cinematic` | Full-bleed `100vh` hero, scrims, Ken Burns motion, act-based chapters | `cinematic`, `cinema`, `movie`, `trailer`, `imax`, `epic`, `scrollytelling` |
| `cursor_fx` | Spotlight glow, 3D card tilt, magnetic buttons, optical cursor ring | `cursor`, `mouse`, `hover`, `tilt`, `magnetic`, `spotlight`, `parallax` |
| `scroll_motion` | Top scroll-progress bar & GPU-only reveal choreography *(always on)* | `scroll`, `parallax`, `gsap`, `reveal`, `motion`, `60fps` |
| `gallery_lightbox` | Responsive gallery + fullscreen lightbox (`Prev`/`Next`, arrows, `Esc`) | `gallery`, `lightbox`, `carousel`, `portfolio`, `screenshots`, `stills` |
| `typography_editorial` | Fluid `clamp()` scales, hairline grids, editorial restraint | `editorial`, `minimal`, `luxury`, `swiss`, `serif`, `typography` |
| `bento_glass` | Asymmetric bento cards & clear stat hierarchy | `bento`, `dashboard`, `saas`, `glass`, `analytics`, `metrics` |
| `ecommerce_menu` | Filter chips, variant selectors, live estimators | `shop`, `store`, `menu`, `restaurant`, `cafe`, `pricing`, `catalog` |
| `audio_media` | Framed `<video>` / audio player + visualizer | `video`, `audio`, `music`, `podcast`, `player`, `visualizer` |
| `forms_utility` | Accessible tabs, `<details>` FAQ, search, local preview forms | `form`, `contact`, `search`, `calculator`, `docs`, `faq`, `accordion` |
| `a11y_seo_perf` | Favicon, OG/Twitter SEO meta, skip link, `<noscript>`, reduced motion *(always on)* | `a11y`, `accessible`, `seo`, `responsive`, `wcag`, `performance` |

## Quick Install (Windows)

```powershell
irm https://raw.githubusercontent.com/SaiSankeerth-dev/Skyfall/main/install.ps1 | iex
```

From a cloned repo:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Optional flags: `-EnableStartup`, `-WithPdf`, `-NoPrompt`, `-CheckOnly`.

To refresh Desktop & Start Menu shortcuts using the Device-Guard-safe `pythonw.exe` launcher and signature Skyfall Orb icon:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\build_launcher.ps1
```

Manual start / stop via the desktop app helper:

```powershell
pythonw.exe .\scripts\skyfall_app.pyw --start
pythonw.exe .\scripts\skyfall_app.pyw --stop
```

## First-Time Setup (Inside Skyfall)

1. Double-click **Skyfall** on your Desktop (or run `Start-Skyfall.cmd`).
2. Click **`•••` → Guide** to complete onboarding:
   - Paste your API key in **API Key** (**Gemini** powers live voice & screen; saved locally in `.env`).
   - Click **Enroll Voice** for the local spectral owner-voice filter *(lightweight filter, not cryptographic anti-spoofing)*.
   - Click **Calibrate Mic** (stay quiet for 1.5s) to tune the ambient noise gate.
   - Optional: click **Copy Folder** and load `extension/` via `chrome://extensions` → **Developer mode** → **Load unpacked** so Skyfall can control signed-in tabs without debug port `9222`.
   - Optional: use **`•••` → Today** to manage per-user tasks and daily plans, or **`•••` → Agents → Run Live Demo** to launch the 4-worker cursor swarm.

## Safety & Security

- **Double-`Esc`** or **`Ctrl+Shift+X`**: stop immediately and revoke control, pending confirmations, reminders, swarm workers, and background jobs.
- **`Ctrl+Shift+Space`**: pause / resume.
- **Top-left corner failsafe**: move pointer to `(0, 0)` to pause instantly.
- **Editable live rules**: `safety_rules.json` and `task_rules.json` reload live (also editable in **`•••` → Safety**) with schema & ReDoS validation.
- **Hardened local controls**: no `cmd /c start` shell bypass, no `--remote-allow-origins=*`, token-authenticated Companion WebSocket (`extension/pairing.json`, gitignored), env-var TTS invocation, CSP-safe `data-*` UI handlers, loopback-only default MCP/endpoint validation, secret redaction across logs/memory/clipboard/OCR/DOM/voice/email, NFKC + zero-width prompt-injection scanning, ID-keyed HITL confirmations, and read-only repo inspection before installs.
- **Zero committed secrets**: `.env`, `.env.*`, `extension/pairing.json`, `voice_profile.npz`, `*.db`, `*.log`, `custom_actions.json`, and `exports/` are all gitignored.

## Verification & Secret Scanning

```powershell
python -m compileall -q skyfall tests
python -m unittest discover -s tests -p "test_*.py" -v
python scripts\check_secrets.py
```

Latest release check: `42/42` unit tests passing, `SECRET_SCAN_OK (0 leaks)`, `compileall` clean, `node --check` passing on UI/site scripts.
