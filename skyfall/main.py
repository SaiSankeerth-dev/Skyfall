"""Entry point for Skyfall."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEPS = ROOT / ".deps"
if DEPS.is_dir() and str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

def main() -> None:
    start_panel = "--panel" in sys.argv
    start_hidden = "--hidden" in sys.argv
    enable_wake = "--wake" in sys.argv or start_hidden
    use_classic = "--classic" in sys.argv
    allow_multi = "--allow-multi" in sys.argv
    demo_swarm = "--demo-swarm" in sys.argv

    instance_lock = None
    if not allow_multi:
        from skyfall.single_instance import SingleInstanceLock
        instance_lock = SingleInstanceLock()
        if not instance_lock.acquire():
            print("Skyfall is already running.")
            return

    try:
        if not use_classic:
            try:
                from skyfall.web_ui import SkyfallWebApp
                app = SkyfallWebApp(start_as_orb=not start_panel, enable_wake_word=enable_wake, start_hidden=start_hidden)
                if demo_swarm:
                    import threading
                    threading.Timer(1.5, app.run_swarm_demo).start()
                app.run()
                return
            except Exception as exc:
                print(f"WebView2 UI unavailable ({exc}); falling back to classic Tk UI.")

        from skyfall.overlay import SkyfallApp
        app = SkyfallApp(start_as_orb=not start_panel, enable_wake_word=enable_wake, start_hidden=start_hidden)
        app.run()
    finally:
        if instance_lock is not None:
            instance_lock.release()


if __name__ == "__main__":
    main()
