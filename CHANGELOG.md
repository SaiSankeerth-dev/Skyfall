# Changelog

All notable changes to **Skyfall** are documented in this file.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [2.0.0] - 2026-12-26

### Added
- **Multi-Cursor Parallel Swarm (`skyfall/swarm.py`)**
  - Bounded pool of up to 4 concurrent non-GUI specialist workers (`Screen Scout`, `Analyst`, `Researcher`, `Planner`, `Scheduler`, `Coder`, `Verifier`) with a shared blackboard, secret redaction, glowing labeled floating cursors, HTML report output (`exports/swarm_report.html`), and instant `Double-Esc` cancellation.
- **Autonomous Expert Site Builder & 12 Composable Web Design Skills (`skyfall/site_builder.py`, `skyfall/web_skills.py`, `skyfall/custom_instructions.py`, `skyfall/custom_instructions.json`)**
  - 4-agent pipeline (`Art Director → HTML Architect → UI Designer → JS Engineer → QA Critic`) with 6 domain profiles, anti-AI-slop detection, one-shot drift repair, blank-canvas 6-stage multi-cursor build replay (`swarm-replay.js`), and `list_web_skills` tool (tool count raised to **88 non-blocking tools**).
  - Automatic keyword routing across 12 skills (`images`, `three_d`, `cinematic`, `cursor_fx`, `scroll_motion`, `gallery_lightbox`, `typography_editorial`, `bento_glass`, `ecommerce_menu`, `audio_media`, `forms_utility`, `a11y_seo_perf`).
  - Zero-key real image pipeline (opt-in Gemini Image API → NASA Public Domain → single batched Openverse CC request with local crop/resize & `assets/CREDITS.md` → honest `procedural_offline` fallback), plus `preserve_existing_images`.
  - Production bundle essentials: `assets/favicon.svg`, `manifest.webmanifest`, `robots.txt`, Open Graph / Twitter Card / `theme-color` meta, `<noscript>` reveal fallback, skip-to-content link, mobile hamburger nav drawer, active scroll-spy, back-to-top button, FAQ `<details>` accordion, local preview updates form, 3-column footer, interactive 3D `<canvas id="scene-3d">`, cursor spotlight/tilt/magnetic physics, and keyboard gallery lightbox (`Prev`/`Next`, arrows, `Esc`).
  - Expanded QA Critic to **29 automated checks** (including `no_raw_aesthetic_eyebrow`, `reveal_class_contract`, `no_root_slash_links`, `has_local_images`, `has_interactive_3d`, `has_cursor_fx`, `has_favicon`, `has_og_seo_meta`, `has_skip_link`, `has_noscript_reveal`, `has_faq_accordion`, `has_contact_form`, `has_mobile_menu`, and `has_manifest_and_robots`).
- **Privacy Shield & Zero-Token Screen Watcher (`skyfall/privacy_shield.py`, `skyfall/screen_watcher.py`)**
  - Blocks cloud screenshot frames and OCR output when password managers, `.env`/key files, or banking/2FA windows appear (`~0.35 ms`).
  - Local background screen watchers (`text_appears`, `screen_changes`, `screen_settles`) via DXGI + offline OCR using zero cloud tokens.
- **Persistent Warm WinRT OCR Worker (`skyfall/_win_ocr_worker.ps1`)**
  - Keeps Windows OCR initialized across calls (`~25.8 ms` warm).
- **Per-User Daily Planner & Calendar Automation (`skyfall/daily_planner.py`, `skyfall/calendar_tools.py`)**
  - Isolated per-Windows-user SQLite storage (`%LOCALAPPDATA%\Skyfall\users\<user>\daily_tasks.db`), auto-armed 24h local reminders, conflict-free time-blocked `plan_day()` scheduling with calendar `.ics` + `VALARM` integration, optional Google Calendar links, and **`•••` → Today** UI tab.
- **Read-Only Gmail Checker & Repo Security Inspector (`skyfall/email_reader.py`, `skyfall/repo_audit.py`)**
  - Strictly read-only IMAP SSL Gmail polling (`readonly=True`, `BODY.PEEK[]`) with OTP masking (`[OTP_REDACTED]`), prompt-injection flagging, and actionable-item extraction.
  - Mandatory static read-only GitHub/local malware, install-hook, secret, and prompt-injection scanner before installing external repositories.
- **Custom MCP Client Bridge & Smart Model Router (`skyfall/mcp_client.py`, `skyfall/model_router.py`)**
  - Per-user JSON-RPC 2.0 HTTP MCP registry (loopback-only by default unless `SKYFALL_ALLOW_REMOTE_MCP=1`), `SafetyGuard`-gated invocation, and automatic routing between zero-token deterministic commands, local Ollama, fast cloud (`gemini-3.5-flash-lite`), and heavy tasks.
- **Device-Guard-Safe Windows Desktop App & Signature Orb Icon (`scripts/skyfall_app.pyw`, `scripts/generate_icon.py`, `scripts/build_launcher.ps1`, `assets/skyfall.ico`, `assets/skyfall.png`)**
  - Replaces unsigned compiled `.exe` launchers with signed `pythonw.exe scripts\skyfall_app.pyw` Desktop and Start Menu shortcuts featuring a supersampled frosted pearl orb icon.
- **Floating Live Captions & Capture Visibility Toggle (`skyfall/web_ui.py`, `skyfall/overlay.py`, `skyfall/web/index.html`, `safety_rules.json`)**
  - Click-through frosted subtitle pill visible during speech, auto-hiding when idle.
  - Skyfall windows now show in screenshots and screen recordings by default (`allow_screen_capture: true` / `WDA_NONE`), with a live **`Captures: Shown / Hidden`** toggle in **`•••` → Safety** (`WDA_EXCLUDEFROMCAPTURE`) while preserving `Alt+Tab` hiding and meeting auto-hide.

### Changed
- Updated planner default models to `("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")` in `skyfall/planner.py` (retiring `gemini-2.0-flash` / `gemini-2.5-flash` 404 endpoints) with `SKYFALL_PLANNER_MODEL` override and `timeout_ms=35000`.
- Tightened permission gates and `SYSTEM_PROMPT` rules: no silent debug Chrome launches, explicit ask-before-acting confirmations, exact verbatim file paths, mandatory read-only repo scans before installs, and `list_web_skills()` discovery.
- Refreshed `README.md` with architecture diagram, feature table, 12-skill keyword catalog, and verified metrics.

### Fixed
- **Confirm prompt giant white box:** Stopped `_confirm_sync()` from setting `_drawer_open = True`; added a compact `596×92dp` `confirm_open` window shape with auto-restore to Orb / compact pill after `Allow Once` / `Block` or timeout.
- **`launch_app('Antigravity')` `[WinError 2]`:** `DesktopController.launch_app()` now checks already-open non-Skyfall windows first to focus them cleanly, and resolves Start Menu `.lnk` shortcuts and `%LOCALAPPDATA%\Programs\*.exe` before returning a clear error.
- **Swarm & Site Builder polish:** Fixed `plan.get('backend') → 'mode'` in `swarm.py`, removed Skyfall copy leaks from non-Skyfall sites, fixed truncated raw aesthetic eyebrows, escaped HTML *after* word-boundary tab slicing (preventing broken `&amp;`), enforced `.reveal.in` and no `href="/"` contracts, guarded bracket placeholder widget titles, and prevented duplicate cursor rings/lightboxes in generated `app.js`.
- **Self-occlusion & focus restoration:** Added automatic hiding of own-PID windows covering click targets (`_hide_self_under`) and `ensure_user_focus()` restoration.

### Security
- Added `.gitignore` rule for unsigned `Skyfall.exe` and kept `.env`, `extension/pairing.json`, `voice_profile.npz`, `*.db`, `*.log`, and `exports/` excluded.
- Verified `python scripts\check_secrets.py` reports `0 leaks`.
- Added unit tests covering capture affinity flags, compact confirm window sizing, `launch_app` window reuse, read-only repo auditing, per-user daily planner, MCP registry, model router, read-only email OTP masking, swarm parallel timing/redaction, and web skills/site builder QA (**42/42 passing**).
