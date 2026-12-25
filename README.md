# Skyfall

Free, local-first Windows 10/11 desktop AI assistant powered by **Gemini Live** (with optional **Antigravity** and local **Ollama** planner fallback).

> **Platform note:** Built specifically for **Windows 10/11** (uses DXGI Desktop Duplication, Win32 `SendInput`, Windows UI Automation, Windows OCR, `System.Speech`, and Edge WebView2).

## Demo Video

[![Skyfall Demo](brag-output/demo.gif)](https://github.com/SaiSankeerth-dev/Skyfall/raw/main/brag-output/brag.mp4)

- **Full 1080p MP4 with audio:** [Download / Play brag.mp4](https://github.com/SaiSankeerth-dev/Skyfall/raw/main/brag-output/brag.mp4) *(GitHub README strips inline `<video>` tags for repo `.mp4` files, so the GIF auto-plays above)*
- Storyboard & share copy: [brag-output/brag-plan.md](brag-output/brag-plan.md) · [brag-output/share-copy.txt](brag-output/share-copy.txt) · [brag-output/brag.jpg](brag-output/brag.jpg)

## One-Command Install (Windows)

```powershell
irm https://raw.githubusercontent.com/SaiSankeerth-dev/Skyfall/main/install.ps1 | iex
```

From inside a cloned/downloaded Skyfall folder:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

Or double-click **`Setup-Skyfall.cmd`**. Optional flags: `-EnableStartup` (silent wake-word launch at login), `-WithPdf` (adds `pypdf` for PDF extraction), `-NoPrompt` (skip API key prompt), `-CheckOnly` (verify Python/path only).

## First-Time Setup (Inside Skyfall)

1. Double-click **Skyfall** on your Desktop (or run `Start-Skyfall.cmd`).
2. Click **`•••` → Guide** to complete the checklist:
   - Paste your API key in **API Key** (20-provider dropdown; **Gemini** powers live voice & screen, saved locally in `.env`).
   - Click **Enroll Voice** to enable the local spectral owner-voice filter *(lightweight filter, not cryptographic anti-spoofing)*.
   - Click **Calibrate Mic** (stay quiet for 1.5s) to tune the ambient noise gate.
   - Optional: click **Copy Folder** and load `extension/` via `chrome://extensions` → **Developer mode** → **Load unpacked** so Skyfall can control signed-in tabs without debug port `9222`.

## Safety & Security

- **Double-`Esc`** or **`Ctrl+Shift+X`**: stop immediately and revoke control, pending confirmations, reminders, and background jobs.
- **`Ctrl+Shift+Space`**: pause / resume.
- **Top-left corner failsafe**: move pointer to `(0, 0)` to pause instantly.
- **Editable rules**: `safety_rules.json` and `task_rules.json` reload live (also editable in **`•••` → Safety**), with schema & ReDoS validation.
- **Hardened local controls**: no `cmd /c start` shell bypass, no `--remote-allow-origins=*`, token-authenticated Companion WebSocket (`extension/pairing.json`, gitignored), env-var TTS invocation, CSP-safe `data-*` UI handlers (no inline JS interpolation), loopback-only default endpoint validation, expanded secret redaction across logs/memory/clipboard/OCR/DOM/voice logs, NFKC + zero-width prompt-injection scanning, and ID-keyed HITL confirmations.
- **Never commit secrets**: `.env`, `.env.*`, `extension/pairing.json`, `voice_profile.npz`, `skyfall_memory.db`, `skyfall_actions.log`, `custom_actions.json`, and `exports/` are all gitignored. Run `python scripts\check_secrets.py --staged` before commits.

## Key Features

- Compact translucent WebView2 panel + pure-circle top-middle voice-reactive floating Orb + Win32 system tray icon + single-instance lock
- Hidden from `Alt+Tab`, Taskbar, and Zoom/Meet/Teams/Discord screen shares (`WDA_EXCLUDEFROMCAPTURE`), plus automatic meeting-window hiding
- DXGI hardware capture (`dxcam`) + race-free before/after action verification
- 5-tier smart grounding (`custom_http → companion extension → CDP → UIA → offline Windows OCR`)
- **67 non-blocking tools**: dual-brain planner (`gemini-2.5-flash` + optional Ollama), 10 built-in **Flows** + conditional `if/then/else` Smart Flows, 12 everyday actions + custom actions, hardware model advisor, OpenAdapt-style demo recorder, undo checkpoints, dry-run preview, step/time/loop watchdog, async background queue, direct CSV/ZIP/file tools, focus tracker, and reminders.

## Tests & Secret Check

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
python scripts\check_secrets.py
```
