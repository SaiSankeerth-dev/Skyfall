"""Daylight-frost Visual Manager dialog for Memory, Knowledge Graph, Macros, and Safety Rules."""

from __future__ import annotations

import json
from pathlib import Path
import threading
import tkinter as tk
from tkinter import ttk
from typing import Any, Callable

from .knowledge_graph import KnowledgeGraph
from .macros import MacroStore
from .memory import MemoryStore
from .safety import RULES_PATH, SafetyGuard


BG_MAIN = "#F7F8FA"
BG_CARD = "#FFFFFF"
BG_SUB = "#ECEEF3"
BORDER = "#CFD6E2"
INK = "#161922"
INK_MUTED = "#5B6474"
ACCENT = "#0F62FE"
GOOD = "#15803D"
ERR = "#B91C1C"
ERR_BG = "#FEE2E2"


class SkyfallManagerWindow:
    """Tabbed light-mode inspector for Memory, Knowledge Graph, Macros, and live Safety Rules."""

    def __init__(
        self,
        root: tk.Tk,
        memory: MemoryStore,
        kg: KnowledgeGraph,
        macros: MacroStore,
        guard: SafetyGuard,
        on_run_macro: Callable[[str], None],
        on_rules_changed: Callable[[], None],
        scale: float = 1.0,
    ) -> None:
        self._root = root
        self._memory = memory
        self._kg = kg
        self._macros = macros
        self._guard = guard
        self._on_run_macro = on_run_macro
        self._on_rules_changed = on_rules_changed
        self._scale = scale
        self._win: tk.Toplevel | None = None

    def show(self) -> None:
        if self._win is not None and self._win.winfo_exists():
            self._win.deiconify()
            self._win.lift()
            self._win.focus_force()
            return
        win = tk.Toplevel(self._root)
        self._win = win
        win.title("Skyfall Manager")
        win.configure(bg=BG_MAIN)
        win.attributes("-topmost", True)
        w = round(560 * max(1.0, self._scale * 0.7))
        h = round(410 * max(1.0, self._scale * 0.7))
        sw, sh = self._root.winfo_screenwidth(), self._root.winfo_screenheight()
        win.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        self._build_memory_tab(nb)
        self._build_kg_tab(nb)
        self._build_macros_tab(nb)
        self._build_rules_tab(nb)

    def _build_memory_tab(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG_MAIN, padx=8, pady=8)
        nb.add(tab, text="Memory")
        top = tk.Frame(tab, bg=BG_MAIN)
        top.pack(fill="x", pady=(0, 6))
        q_var = tk.StringVar()
        tk.Entry(top, textvariable=q_var, bg=BG_CARD, fg=INK, relief="flat", highlightbackground=BORDER, highlightthickness=1).pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)
        lst = tk.Listbox(tab, bg=BG_CARD, fg=INK, relief="flat", highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 8))
        lst.pack(fill="both", expand=True, pady=(0, 6))
        detail = tk.Text(tab, height=5, bg=BG_CARD, fg=INK, relief="flat", wrap="word", font=("Segoe UI", 8), highlightbackground=BORDER, highlightthickness=1)
        detail.pack(fill="x", pady=(0, 6))
        items_ref: list[dict[str, Any]] = []

        def _refresh() -> None:
            res = self._memory.search(q_var.get().strip(), limit=20)
            items_ref.clear()
            items_ref.extend(res.get("results") or [])
            lst.delete(0, "end")
            for it in items_ref:
                lst.insert("end", f"{it['key']}  [{it.get('tags','')}]")
            detail.delete("1.0", "end")

        def _on_sel(_e: tk.Event) -> None:
            sel = lst.curselection()
            detail.delete("1.0", "end")
            if sel and sel[0] < len(items_ref):
                detail.insert("1.0", items_ref[sel[0]]["content"])

        def _del() -> None:
            sel = lst.curselection()
            if sel and sel[0] < len(items_ref):
                self._memory.delete(items_ref[sel[0]]["key"])
                _refresh()

        lst.bind("<<ListboxSelect>>", _on_sel)
        tk.Button(top, text="Search", bg=ACCENT, fg="white", relief="flat", padx=10, pady=2, command=_refresh).pack(side="left", padx=2)
        tk.Button(top, text="Delete", bg=ERR_BG, fg=ERR, relief="flat", padx=10, pady=2, command=_del).pack(side="left", padx=2)
        _refresh()

    def _build_kg_tab(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG_MAIN, padx=8, pady=8)
        nb.add(tab, text="Knowledge Graph")
        top = tk.Frame(tab, bg=BG_MAIN)
        top.pack(fill="x", pady=(0, 6))
        q_var = tk.StringVar()
        tk.Entry(top, textvariable=q_var, bg=BG_CARD, fg=INK, relief="flat", highlightbackground=BORDER, highlightthickness=1).pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)
        box = tk.Text(tab, bg=BG_CARD, fg=INK, relief="flat", wrap="word", font=("Consolas", 8), highlightbackground=BORDER, highlightthickness=1)
        box.pack(fill="both", expand=True)

        def _refresh() -> None:
            res = self._kg.query(q_var.get().strip(), limit=30)
            box.delete("1.0", "end")
            edges = res.get("edges") or []
            if not edges:
                box.insert("1.0", "No learned workflow edges yet. Use Skyfall and transitions auto-record here.")
            else:
                for ed in edges:
                    box.insert("end", f"{ed['src']}  --[{ed['rel']} ({ed['weight']})]-->  {ed['dst']}\n")

        tk.Button(top, text="Filter", bg=ACCENT, fg="white", relief="flat", padx=10, pady=2, command=_refresh).pack(side="left")
        _refresh()

    def _build_macros_tab(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG_MAIN, padx=8, pady=8)
        nb.add(tab, text="Macros")
        lst = tk.Listbox(tab, bg=BG_CARD, fg=INK, relief="flat", highlightbackground=BORDER, highlightthickness=1, font=("Segoe UI", 8))
        lst.pack(fill="both", expand=True, pady=(0, 6))
        row = tk.Frame(tab, bg=BG_MAIN)
        row.pack(fill="x")
        names_ref: list[str] = []

        def _refresh() -> None:
            res = self._macros.list_macros()
            names_ref.clear()
            lst.delete(0, "end")
            for m in res.get("macros") or []:
                names_ref.append(m["name"])
                lst.insert("end", f"{m['name']}  ({m['steps']} steps)  {m.get('description','')}")

        def _run() -> None:
            sel = lst.curselection()
            if sel and sel[0] < len(names_ref):
                name = names_ref[sel[0]]
                threading.Thread(target=self._on_run_macro, args=(name,), daemon=True).start()

        def _del() -> None:
            sel = lst.curselection()
            if sel and sel[0] < len(names_ref):
                self._macros.delete(names_ref[sel[0]])
                _refresh()

        tk.Button(row, text="Run Selected", bg=ACCENT, fg="white", relief="flat", padx=10, pady=3, command=_run).pack(side="left", padx=(0, 6))
        tk.Button(row, text="Delete", bg=ERR_BG, fg=ERR, relief="flat", padx=10, pady=3, command=_del).pack(side="left", padx=(0, 6))
        tk.Button(row, text="Refresh", bg=BG_SUB, fg=INK, relief="flat", padx=10, pady=3, command=_refresh).pack(side="right")
        _refresh()

    def _build_rules_tab(self, nb: ttk.Notebook) -> None:
        tab = tk.Frame(nb, bg=BG_MAIN, padx=8, pady=8)
        nb.add(tab, text="Safety Rules")
        txt = tk.Text(tab, bg=BG_CARD, fg=INK, relief="flat", font=("Consolas", 8), highlightbackground=BORDER, highlightthickness=1)
        txt.pack(fill="both", expand=True, pady=(0, 6))
        try:
            txt.insert("1.0", Path(RULES_PATH).read_text(encoding="utf-8"))
        except Exception:
            txt.insert("1.0", json.dumps(self._guard.rules, indent=2))
        status_var = tk.StringVar(value="Edit JSON and click Save & Reload.")
        row = tk.Frame(tab, bg=BG_MAIN)
        row.pack(fill="x")
        lbl = tk.Label(row, textvariable=status_var, fg=INK_MUTED, bg=BG_MAIN, font=("Segoe UI", 8))
        lbl.pack(side="left")

        def _save_rules() -> None:
            from .safety import _safe_compile
            raw = txt.get("1.0", "end-1c")
            try:
                if len(raw) > 64000:
                    raise ValueError("Rules file too large.")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    raise ValueError("Root must be a JSON object.")
                for field in ("dangerous_patterns", "sensitive_input_patterns"):
                    if field in parsed:
                        items = parsed[field]
                        if not isinstance(items, list) or any(not isinstance(p, str) or _safe_compile(p) is None for p in items):
                            raise ValueError(f"Invalid or unsafe regex in '{field}'.")
                Path(RULES_PATH).write_text(json.dumps(parsed, indent=2), encoding="utf-8")
                self._guard.reload_rules()
                self._on_rules_changed()
                status_var.set("Saved and reloaded live.")
                lbl.config(fg=GOOD)
            except Exception as exc:
                status_var.set(f"Invalid rules: {exc}")
                lbl.config(fg=ERR)

        tk.Button(row, text="Save & Reload", bg=ACCENT, fg="white", relief="flat", padx=12, pady=3, command=_save_rules).pack(side="right")
