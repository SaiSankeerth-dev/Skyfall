"""Conditional branching playbook engine (if/then/else, retries, pause gates) for Skyfall."""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Callable

from .safety import ROOT_DIR


WORKFLOWS_PATH = ROOT_DIR / "workflows.json"


class WorkflowEngine:
    """Executes declarative JSON playbooks with conditional branches safely through tool dispatch."""

    def __init__(self, path: Path = WORKFLOWS_PATH) -> None:
        self.path = path

    def _load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            items = data.get("workflows") if isinstance(data, dict) else []
            return [w for w in (items or []) if isinstance(w, dict) and w.get("name")]
        except Exception:
            return []

    def list_workflows(self) -> dict[str, Any]:
        rows = [
            {
                "name": str(w["name"]),
                "description": str(w.get("description", ""))[:120],
                "steps": len(w.get("steps") or []),
            }
            for w in self._load()
        ]
        return {"ok": True, "count": len(rows), "workflows": rows}

    def run(
        self,
        name: str,
        exec_tool: Callable[[str, dict[str, Any]], dict[str, Any]],
        *,
        get_windows: Callable[[], list[dict[str, Any]]],
        ocr_text_fn: Callable[[], str] | None = None,
        max_steps: int = 25,
    ) -> dict[str, Any]:
        target = next((w for w in self._load() if str(w["name"]).lower() == name.strip().lower()), None)
        if target is None:
            return {"ok": False, "error": f"Workflow {name!r} not found."}
        t0 = time.perf_counter()
        log: list[dict[str, Any]] = []
        state = {"count": 0}

        def _exec_list(steps: list[dict[str, Any]]) -> tuple[bool, str]:
            for step in steps:
                if state["count"] >= max_steps:
                    return False, f"Workflow hit max_steps ({max_steps})."
                if "if_window_contains" in step:
                    needle = str(step["if_window_contains"]).lower()
                    titles = [str(w.get("title", "")).lower() for w in get_windows()]
                    matched = any(needle in t for t in titles)
                    log.append({"branch": f"if_window_contains:{needle}", "matched": matched})
                    sub = step.get("then" if matched else "else") or []
                    ok, err = _exec_list(sub)
                    if not ok:
                        return False, err
                    continue
                if "if_screen_contains" in step:
                    needle = str(step["if_screen_contains"]).lower()
                    text = (ocr_text_fn() if ocr_text_fn else "").lower()
                    matched = needle in text
                    log.append({"branch": f"if_screen_contains:{needle}", "matched": matched})
                    sub = step.get("then" if matched else "else") or []
                    ok, err = _exec_list(sub)
                    if not ok:
                        return False, err
                    continue
                tool = str(step.get("tool") or "").strip()
                if not tool or tool in ("workflow_run", "macro_run", "batch_actions"):
                    return False, f"Invalid/recursive workflow step: {tool!r}"
                args = step.get("args") or {}
                retries = max(0, min(3, int(step.get("retries", 0))))
                res: dict[str, Any] = {"ok": False}
                for attempt in range(retries + 1):
                    state["count"] += 1
                    res = exec_tool(tool, args)
                    if res.get("ok", True):
                        break
                    if attempt < retries:
                        time.sleep(0.2)
                log.append({"tool": tool, "ok": bool(res.get("ok", True)), "error": res.get("error", "") if not res.get("ok", True) else ""})
                if not res.get("ok", True):
                    return False, str(res.get("error") or f"Step '{tool}' failed.")
            return True, ""

        ok, err = _exec_list(list(target.get("steps") or []))
        return {
            "ok": ok,
            "workflow": target["name"],
            "executed": state["count"],
            "error": err,
            "log": log,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
        }
