"""Per-app and per-domain declarative task rulebook loader and evaluator."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import threading
from typing import Any

from .safety import ROOT_DIR, SafetyVerdict, _safe_compile


TASK_RULES_PATH = ROOT_DIR / "task_rules.json"

DEFAULT_TASK_RULE: dict[str, Any] = {
    "id": "default",
    "label": "Default",
    "preferred_tier": "cdp",
    "verify_actions": True,
    "dry_run": False,
    "max_steps": 45,
    "max_no_change_streak": 4,
    "confirm_actions": ["launch_app"],
    "blocked_patterns": [],
}


@dataclass(frozen=True)
class ActiveTaskRule:
    rule_id: str
    label: str
    preferred_tier: str
    verify_actions: bool
    dry_run: bool
    max_steps: int
    max_no_change_streak: int
    confirm_actions: frozenset[str]
    blocked_patterns: tuple[re.Pattern[str], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.rule_id,
            "label": self.label,
            "preferred_tier": self.preferred_tier,
            "verify_actions": self.verify_actions,
            "dry_run": self.dry_run,
            "max_steps": self.max_steps,
            "max_no_change_streak": self.max_no_change_streak,
            "confirm_actions": sorted(self.confirm_actions),
            "blocked_patterns": [p.pattern for p in self.blocked_patterns],
        }


def _compile_rule(raw: dict[str, Any], fallback: dict[str, Any] = DEFAULT_TASK_RULE) -> ActiveTaskRule:
    pats: list[re.Pattern[str]] = []
    for p in raw.get("blocked_patterns", fallback.get("blocked_patterns", [])):
        rx = _safe_compile(p)
        if rx is not None:
            pats.append(rx)
    tier = str(raw.get("preferred_tier", fallback.get("preferred_tier", "cdp"))).lower()
    if tier not in ("cdp", "uia", "ocr"):
        tier = "cdp"
    confirm = frozenset(str(a).lower() for a in raw.get("confirm_actions", fallback.get("confirm_actions", [])))
    return ActiveTaskRule(
        rule_id=str(raw.get("id", "default")),
        label=str(raw.get("label", "Default")),
        preferred_tier=tier,
        verify_actions=bool(raw.get("verify_actions", fallback.get("verify_actions", True))),
        dry_run=bool(raw.get("dry_run", fallback.get("dry_run", False))),
        max_steps=max(1, int(raw.get("max_steps", fallback.get("max_steps", 45)))),
        max_no_change_streak=max(1, int(raw.get("max_no_change_streak", fallback.get("max_no_change_streak", 4)))),
        confirm_actions=confirm,
        blocked_patterns=tuple(pats),
    )


class TaskRuleEngine:
    """Hot-reloadable per-app/per-domain policy engine for Skyfall."""

    def __init__(self, path: Path = TASK_RULES_PATH) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._enabled = True
        self._default_rule = _compile_rule(DEFAULT_TASK_RULE)
        self._rules: list[tuple[tuple[str, ...], ActiveTaskRule]] = []
        self._mtime: float = 0.0
        self.reload(force=True)

    def reload(self, force: bool = False) -> None:
        with self._lock:
            if not self.path.is_file():
                self._enabled = True
                self._default_rule = _compile_rule(DEFAULT_TASK_RULE)
                self._rules = []
                return
            try:
                mtime = self.path.stat().st_mtime
                if not force and mtime == self._mtime:
                    return
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    return
                self._enabled = bool(data.get("enabled", True))
                base_raw = dict(DEFAULT_TASK_RULE)
                if isinstance(data.get("default"), dict):
                    base_raw.update(data["default"])
                self._default_rule = _compile_rule(base_raw)
                compiled: list[tuple[tuple[str, ...], ActiveTaskRule]] = []
                for item in data.get("rules", []):
                    if not isinstance(item, dict):
                        continue
                    titles = tuple(str(t).strip().lower() for t in item.get("match_titles", []) if str(t).strip())
                    if titles:
                        compiled.append((titles, _compile_rule(item, base_raw)))
                self._rules = compiled
                self._mtime = mtime
            except Exception:
                pass

    def resolve(self, window_title: str = "", url_hint: str = "") -> ActiveTaskRule:
        self.reload(force=False)
        with self._lock:
            if not self._enabled:
                return self._default_rule
            hay = f"{window_title} {url_hint}".strip().lower()
            if hay:
                for tokens, rule in self._rules:
                    if any(tok in hay for tok in tokens):
                        return rule
            return self._default_rule

    def evaluate(
        self, action: str, detail: str, window_title: str = "", url_hint: str = ""
    ) -> tuple[ActiveTaskRule, SafetyVerdict]:
        """Evaluate an action against the matched app/domain rulebook."""
        rule = self.resolve(window_title, url_hint)
        act = action.strip().lower()
        target_text = f"{action} {detail}"
        for pat in rule.blocked_patterns:
            if pat.search(target_text):
                return rule, SafetyVerdict(
                    False,
                    True,
                    f"Rule '{rule.label}' requires confirmation for: {detail[:60]}",
                )
        if act in rule.confirm_actions and act != "launch_app":
            return rule, SafetyVerdict(
                False,
                True,
                f"Rule '{rule.label}' asks to confirm '{act}' actions.",
            )
        return rule, SafetyVerdict(True, False)
