"""Autonomous multi-agent website studio (Art Director -> parallel HTML/CSS/JS specialists -> QA Critic)."""

from __future__ import annotations

import html as _html
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Callable

from .custom_instructions import classify_domain_and_logic, detect_ai_slop, format_instruction_block
from .planner import _call_planner, _extract_json_block
from .safety import ROOT_DIR, SECRET_RE, redact_secrets
from .web_skills import detect_web_skills, format_skills_directive, inject_web_skills_assets

SITES_DIR = ROOT_DIR / "exports" / "sites"

_SWARM_REPLAY_JS = r"""(() => {
  const ROLES = [
    { id: "art",  name: "Art Director",   color: "#38BDF8" },
    { id: "html", name: "HTML Architect", color: "#00E5FF" },
    { id: "css",  name: "UI Designer",    color: "#C084FC" },
    { id: "svg",  name: "SVG Artist",     color: "#FFB800" },
    { id: "qa",   name: "JS & QA",        color: "#00F5A0" },
  ];
  const SVG_NS = "http://www.w3.org/2000/svg";
  const STYLE_ID = "sf-build-style";
  let state = null;

  function inkFor(hex) {
    const h = String(hex || "#00E5FF").replace("#", "");
    if (h.length < 6) return "#07111E";
    const r = parseInt(h.slice(0, 2), 16);
    const g = parseInt(h.slice(2, 4), 16);
    const b = parseInt(h.slice(4, 6), 16);
    const lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
    return lum > 0.62 ? "#06101B" : "#FFFFFF";
  }

  function parseRgb(str) {
    const m = String(str || "").match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
    if (!m) return [8, 12, 22];
    return [Number(m[1]), Number(m[2]), Number(m[3])];
  }

  function isDarkColor(rgb) {
    const lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255;
    return lum < 0.45;
  }

  function ensureStyles() {
    if (document.getElementById(STYLE_ID)) return;
    const st = document.createElement("style");
    st.id = STYLE_ID;
    st.textContent = [
      "[data-sf-hide='1']{visibility:hidden !important;}",
      "[data-sf-paint='wait']{clip-path:inset(0 100% 0 0) !important;opacity:0.01 !important;}",
      "[data-sf-paint='go']{clip-path:inset(0 0 0 0) !important;opacity:1 !important;transition:clip-path 0.5s cubic-bezier(0.22,1,0.36,1),opacity 0.25s ease !important;}",
      "@keyframes sfBlink{0%,49%{opacity:1}50%,100%{opacity:0}}",
      "@keyframes sfRipple{0%{transform:translate(-50%,-50%) scale(0.35);opacity:0.95}100%{transform:translate(-50%,-50%) scale(2.4);opacity:0}}",
      ".sf-caret{display:inline-block;width:2px;height:1.05em;margin-left:1px;vertical-align:text-bottom;border-radius:1px;animation:sfBlink 0.65s steps(1) infinite;}",
      ".sf-replay-btn{position:fixed;right:18px;bottom:18px;z-index:2147483645;border:1px solid rgba(148,163,184,.34);background:rgba(9,14,26,.88);backdrop-filter:blur(12px);color:#F8FAFC;font:600 12px 'Segoe UI',system-ui,sans-serif;padding:9px 15px;border-radius:999px;cursor:pointer;box-shadow:0 10px 28px rgba(0,0,0,.35);display:inline-flex;align-items:center;gap:7px;transition:transform .18s ease,border-color .18s ease;}",
      ".sf-replay-btn:hover{transform:translateY(-2px);border-color:#00E5FF;}",
      ".sf-replay-dot{width:8px;height:8px;border-radius:50%;background:#00F5A0;box-shadow:0 0 10px #00F5A0;}"
    ].join("\n");
    document.head.appendChild(st);
  }

  function clearState() {
    if (!state) return;
    state.dead = true;
    state.timers.forEach((id) => clearTimeout(id));
    state.intervals.forEach((id) => clearInterval(id));
    state.rafs.forEach((id) => cancelAnimationFrame(id));
    state.hiddenEls.forEach((el) => {
      el.removeAttribute("data-sf-hide");
      el.removeAttribute("data-sf-paint");
    });
    if (state.docLayer) state.docLayer.remove();
    if (state.fixedLayer) state.fixedLayer.remove();
    if (state.hud) state.hud.remove();
    state = null;
  }

  function wait(s, ms, fn) {
    const id = setTimeout(() => {
      if (!s.dead) fn();
    }, Math.max(0, ms));
    s.timers.push(id);
    return id;
  }

  function createCursorNode(role) {
    const wrap = document.createElement("div");
    wrap.style.cssText = "position:fixed;left:0;top:0;pointer-events:none;will-change:transform,opacity;opacity:0;transition:opacity 0.25s ease;z-index:2147483642;";
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("width", "26");
    svg.setAttribute("height", "26");
    svg.setAttribute("viewBox", "0 0 26 26");
    svg.style.filter = `drop-shadow(0 0 9px ${role.color})`;
    const path = document.createElementNS(SVG_NS, "path");
    path.setAttribute("d", "M3 2 L5.5 21 L11 15.5 L19.5 14 Z");
    path.setAttribute("fill", role.color);
    path.setAttribute("stroke", "#FFFFFF");
    path.setAttribute("stroke-width", "1.9");
    path.setAttribute("stroke-linejoin", "round");
    svg.appendChild(path);

    const pill = document.createElement("div");
    pill.textContent = role.name;
    pill.style.cssText = `position:absolute;left:18px;top:17px;background:${role.color};color:${inkFor(role.color)};font:700 10.5px 'Segoe UI',system-ui,sans-serif;letter-spacing:0.01em;padding:3px 9px;border-radius:999px;white-space:nowrap;border:1px solid rgba(255,255,255,.92);box-shadow:0 0 16px ${role.color}88,0 3px 10px rgba(0,0,0,.35);`;
    const sub = document.createElement("div");
    sub.style.cssText = `position:absolute;left:18px;top:37px;background:rgba(7,12,24,.9);color:#E2E8F0;font:500 9.5px 'Cascadia Code','Consolas',monospace;padding:2px 6px;border-radius:5px;white-space:nowrap;border:1px solid ${role.color}66;opacity:0;transition:opacity .18s ease;`;
    wrap.appendChild(svg);
    wrap.appendChild(pill);
    wrap.appendChild(sub);
    return { role, el: wrap, sub, x: window.innerWidth * 0.5, y: 36, tx: window.innerWidth * 0.5, ty: 36 };
  }

  function moveCursor(s, cur, docX, docY, durMs, note, alsoRipple) {
    if (s.dead) return;
    const vx = Math.max(10, Math.min(window.innerWidth - 110, docX - window.scrollX));
    const vy = Math.max(10, Math.min(window.innerHeight - 48, docY - window.scrollY));
    cur.el.style.opacity = "1";
    cur.el.style.transition = `transform ${Math.max(40, durMs)}ms cubic-bezier(0.22,1,0.36,1), opacity 0.25s ease`;
    cur.el.style.transform = `translate3d(${vx}px, ${vy}px, 0)`;
    cur.x = vx;
    cur.y = vy;
    if (note) {
      cur.sub.textContent = note;
      cur.sub.style.opacity = "1";
    } else {
      cur.sub.style.opacity = "0";
    }
    if (alsoRipple) {
      const r = document.createElement("div");
      r.style.cssText = `position:absolute;left:${docX}px;top:${docY}px;width:22px;height:22px;border-radius:50%;border:2px solid ${cur.role.color};box-shadow:0 0 14px ${cur.role.color};pointer-events:none;animation:sfRipple 0.55s ease-out forwards;`;
      s.docLayer.appendChild(r);
      wait(s, 580, () => r.remove());
    }
  }

  function setHud(s, stageText, pct) {
    if (s.dead) return;
    s.hudStage.textContent = stageText;
    s.hudPct.textContent = `${Math.round(pct)}%`;
    s.hudBar.style.width = `${Math.max(0, Math.min(100, pct))}%`;
  }

  function docRect(el) {
    const r = el.getBoundingClientRect();
    return {
      left: r.left + window.scrollX,
      top: r.top + window.scrollY,
      width: r.width,
      height: r.height,
    };
  }

  function collectBoxes() {
    const sel = "header, .hero, .hero-visual, .showcase, .bench-band, .grid > *, .bento > *, .cta-band, footer, section > article";
    const raw = Array.from(document.querySelectorAll(sel));
    const seen = new Set();
    const out = [];
    for (const el of raw) {
      if (el.id === "sf-doc-layer" || el.id === "sf-fixed-layer" || el.id === "sf-hud" || el.classList.contains("sf-replay-btn")) continue;
      if (seen.has(el)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 60 || r.height < 28) continue;
      seen.add(el);
      out.push(el);
      if (out.length >= 16) break;
    }
    if (!out.length) {
      for (const el of Array.from(document.querySelectorAll("main > *, section, footer")).slice(0, 12)) {
        const r = el.getBoundingClientRect();
        if (r.width >= 60 && r.height >= 28) out.push(el);
      }
    }
    out.sort((a, b) => docRect(a).top - docRect(b).top || docRect(a).left - docRect(b).left);
    return out;
  }

  function collectTextTargets() {
    const candidates = Array.from(document.querySelectorAll("h1, h2, h3, .eyebrow, .badge, .lead, .brand, .idx, .stat-val, .stat-lbl, p, .cmd, a.btn, button.btn, button.cta, a.cta, .nav-links a, .tab-btn, .seg-btn"));
    const out = [];
    const seen = new Set();
    for (const el of candidates) {
      if (el.closest("#sf-doc-layer,#sf-fixed-layer,#sf-hud") || el.classList.contains("sf-replay-btn")) continue;
      if (seen.has(el)) continue;
      const style = getComputedStyle(el);
      if (style.display === "none" || style.visibility === "hidden" || Number(style.opacity) === 0) continue;
      // Only take leaf text blocks so parent + child aren't typed twice.
      const hasBlockChild = Array.from(el.children).some((ch) => {
        const tag = ch.tagName.toLowerCase();
        return ["h1","h2","h3","p","div","section","article","button","a","svg"].includes(tag) && ch.textContent.trim().length > 0;
      });
      if (hasBlockChild) continue;
      const txt = (el.textContent || "").replace(/\s+/g, " ").trim();
      if (!txt || txt.length < 2) continue;
      const r = docRect(el);
      if (r.width < 12 || r.height < 10) continue;
      seen.add(el);
      out.push({ el, txt: txt.slice(0, 180), rect: r, style });
      if (out.length >= 28) break;
    }
    out.sort((a, b) => a.rect.top - b.rect.top || a.rect.left - b.rect.left);
    return out;
  }

  function collectVisuals() {
    const out = [];
    for (const el of Array.from(document.querySelectorAll("svg, img, canvas"))) {
      if (el.closest("#sf-doc-layer,#sf-fixed-layer,#sf-hud")) continue;
      if (el.id === "swarm-canvas") continue;
      const r = docRect(el);
      if (r.width < 28 || r.height < 28) continue;
      out.push({ el, rect: r, tag: el.tagName.toLowerCase() });
      if (out.length >= 8) break;
    }
    return out;
  }

  function extractTokens() {
    const cs = getComputedStyle(document.documentElement);
    const out = [];
    for (const [k, label] of [
      ["--bg", "bg"],
      ["--surface", "surface"],
      ["--accent", "accent"],
      ["--accent2", "accent2"],
      ["--cyan", "cyan"],
      ["--mint", "mint"],
      ["--ink", "ink"],
    ]) {
      const v = cs.getPropertyValue(k).trim();
      if (v) out.push({ label, value: v });
      if (out.length >= 5) break;
    }
    if (!out.length) {
      out.push({ label: "accent", value: "#00E5FF" }, { label: "ink", value: "#F8FAFC" });
    }
    return out;
  }

  function finishBuild(s) {
    if (!s || s.dead) return;
    setHud(s, "Build complete — live & interactive", 100);
    s.hiddenEls.forEach((el) => {
      el.removeAttribute("data-sf-hide");
      el.removeAttribute("data-sf-paint");
    });
    if (s.docLayer) {
      s.docLayer.style.transition = "opacity 0.55s ease";
      s.docLayer.style.opacity = "0";
    }
    if (s.fixedLayer) {
      s.fixedLayer.style.transition = "opacity 0.45s ease";
      s.fixedLayer.style.opacity = "0";
    }
    if (s.hud) {
      s.hud.style.transition = "opacity 0.45s ease, transform 0.45s ease";
      s.hud.style.opacity = "0";
      s.hud.style.transform = "translate(-50%, -16px)";
    }
    wait(s, 580, () => {
      clearState();
      replayBtn.style.opacity = "1";
    });
  }

  function runScratchBuild() {
    clearState();
    ensureStyles();
    window.scrollTo({ top: 0, behavior: "instant" });

    const bodyBgCss = getComputedStyle(document.body).backgroundColor || "rgb(6, 10, 18)";
    const dark = isDarkColor(parseRgb(bodyBgCss));
    const blankBg = dark ? "#04070E" : "#F8FAFC";
    const gridColor = dark ? "rgba(56, 189, 248, 0.085)" : "rgba(15, 23, 42, 0.065)";
    const docH = Math.max(document.documentElement.scrollHeight, window.innerHeight);

    // Measure final site geometry BEFORE hiding elements.
    const boxes = collectBoxes();
    const texts = collectTextTargets();
    const visuals = collectVisuals();
    const tokens = extractTokens();
    const topBodyEls = Array.from(document.body.children).filter((el) => {
      const t = el.tagName.toLowerCase();
      return !["script","style"].includes(t) && !el.classList.contains("sf-replay-btn") && el.id !== "swarm-canvas";
    });

    const s = {
      dead: false,
      timers: [],
      intervals: [],
      rafs: [],
      hiddenEls: [],
      docLayer: null,
      fixedLayer: null,
      hud: null,
      hudStage: null,
      hudPct: null,
      hudBar: null,
    };
    state = s;
    replayBtn.style.opacity = "0.25";

    // Hide real content while drafting canvas constructs it from blank.
    topBodyEls.forEach((el) => {
      el.setAttribute("data-sf-hide", "1");
      s.hiddenEls.push(el);
    });
    boxes.forEach((el) => {
      el.setAttribute("data-sf-hide", "1");
      if (!s.hiddenEls.includes(el)) s.hiddenEls.push(el);
    });

    // Document-space drafting layer (scrolls in lockstep with real coordinates).
    const docLayer = document.createElement("div");
    docLayer.id = "sf-doc-layer";
    docLayer.style.cssText = [
      "position:absolute", "left:0", "top:0", "width:100%", `height:${docH}px`,
      "z-index:2147483635", "pointer-events:none", "overflow:hidden",
      `background-color:${blankBg}`,
      `background-image:linear-gradient(${gridColor} 1px, transparent 1px),linear-gradient(90deg, ${gridColor} 1px, transparent 1px)`,
      "background-size:36px 36px",
    ].join(";");
    document.body.appendChild(docLayer);
    s.docLayer = docLayer;

    // Background atmosphere paint disc (revealed by Art Director in Stage 1).
    const bgPaint = document.createElement("div");
    bgPaint.style.cssText = [
      "position:absolute", "inset:0", "pointer-events:none",
      `background:${getComputedStyle(document.body).backgroundImage !== "none" ? getComputedStyle(document.body).backgroundImage : "radial-gradient(circle at 20% 10%, rgba(0,229,255,.14), transparent 50%)"}`,
      "clip-path:circle(0% at 50% 12%)",
      "transition:clip-path 1.15s cubic-bezier(0.22,1,0.36,1),opacity 0.5s ease",
      "opacity:0.95",
    ].join(";");
    docLayer.appendChild(bgPaint);

    // Fixed cursor layer.
    const fixedLayer = document.createElement("div");
    fixedLayer.id = "sf-fixed-layer";
    fixedLayer.style.cssText = "position:fixed;inset:0;z-index:2147483641;pointer-events:none;overflow:hidden;";
    document.body.appendChild(fixedLayer);
    s.fixedLayer = fixedLayer;

    const cursors = {};
    ROLES.forEach((role, i) => {
      const c = createCursorNode(role);
      const sx = window.innerWidth * (0.14 + i * 0.17);
      c.el.style.transform = `translate3d(${sx}px, -40px, 0)`;
      fixedLayer.appendChild(c.el);
      cursors[role.id] = c;
    });

    // Top-center compact build HUD with live progress + Skip.
    const hud = document.createElement("div");
    hud.id = "sf-hud";
    hud.style.cssText = "position:fixed;top:14px;left:50%;transform:translate(-50%,0);z-index:2147483646;display:flex;align-items:center;gap:12px;padding:8px 14px;border-radius:999px;background:rgba(6,10,18,.90);backdrop-filter:blur(12px);border:1px solid rgba(56,189,248,.42);box-shadow:0 10px 30px rgba(0,0,0,.45),0 0 22px rgba(0,229,255,.16);color:#F8FAFC;font:600 12px 'Segoe UI',system-ui,sans-serif;pointer-events:auto;";
    const dot = document.createElement("span");
    dot.style.cssText = "width:8px;height:8px;border-radius:50%;background:#00E5FF;box-shadow:0 0 10px #00E5FF;";
    const hudStage = document.createElement("span");
    hudStage.textContent = "Blank canvas initialized";
    hudStage.style.cssText = "white-space:nowrap;max-width:290px;overflow:hidden;text-overflow:ellipsis;";
    const barWrap = document.createElement("div");
    barWrap.style.cssText = "width:96px;height:5px;border-radius:99px;background:rgba(148,163,184,.25);overflow:hidden;";
    const hudBar = document.createElement("div");
    hudBar.style.cssText = "width:0%;height:100%;border-radius:99px;background:linear-gradient(90deg,#00E5FF,#C084FC,#00F5A0);transition:width .25s ease;";
    barWrap.appendChild(hudBar);
    const hudPct = document.createElement("span");
    hudPct.textContent = "0%";
    hudPct.style.cssText = "font:600 11px 'Cascadia Code','Consolas',monospace;color:#38BDF8;min-width:30px;text-align:right;";
    const skipBtn = document.createElement("button");
    skipBtn.textContent = "Skip";
    skipBtn.style.cssText = "border:1px solid rgba(148,163,184,.35);background:transparent;color:#CBD5E1;font:600 11px 'Segoe UI',sans-serif;padding:2px 9px;border-radius:99px;cursor:pointer;";
    skipBtn.onclick = () => finishBuild(s);
    hud.append(dot, hudStage, barWrap, hudPct, skipBtn);
    document.body.appendChild(hud);
    s.hud = hud;
    s.hudStage = hudStage;
    s.hudPct = hudPct;
    s.hudBar = hudBar;

    // Helper: gently scroll viewport only if target Y is outside the comfortable band.
    function focusScroll(docY) {
      const target = Math.max(0, Math.min(docH - window.innerHeight, docY - window.innerHeight * 0.34));
      if (Math.abs(target - window.scrollY) > window.innerHeight * 0.28) {
        window.scrollTo({ top: target, behavior: "smooth" });
      }
    }

    // ---------------- STAGE 1: Art Director paints atmosphere & drops token swatches (0.2s - 1.3s) ----------------
    wait(s, 180, () => {
      setHud(s, "Art Director: painting atmosphere & tokens", 10);
      moveCursor(s, cursors.art, window.innerWidth * 0.5, 160, 420, "tokens.css", true);
      bgPaint.style.clipPath = "circle(125% at 50% 12%)";

      const tray = document.createElement("div");
      tray.style.cssText = "position:fixed;left:18px;bottom:18px;z-index:2147483644;display:flex;align-items:center;gap:6px;padding:7px 11px;border-radius:12px;background:rgba(7,12,24,.90);border:1px solid rgba(56,189,248,.35);box-shadow:0 8px 24px rgba(0,0,0,.38);font:600 10.5px 'Cascadia Code','Consolas',monospace;color:#E2E8F0;opacity:0;transition:opacity .3s ease;";
      tokens.forEach((tk) => {
        const chip = document.createElement("span");
        chip.style.cssText = "display:inline-flex;align-items:center;gap:5px;padding:2px 6px;border-radius:6px;background:rgba(255,255,255,.06);";
        const sw = document.createElement("i");
        sw.style.cssText = `display:inline-block;width:10px;height:10px;border-radius:3px;background:${tk.value};border:1px solid rgba(255,255,255,.5);`;
        const lb = document.createElement("span");
        lb.textContent = tk.label;
        chip.append(sw, lb);
        tray.appendChild(chip);
      });
      fixedLayer.appendChild(tray);
      wait(s, 220, () => { tray.style.opacity = "1"; });
      wait(s, 4200, () => { tray.style.opacity = "0"; });
    });

    // ---------------- STAGE 2: HTML Architect drags wireframe boxes from 0x0 (1.05s - 3.0s) ----------------
    const wireMap = new Map();
    const tWireStart = 950;
    const wireStep = 145;
    boxes.forEach((el, idx) => {
      wait(s, tWireStart + idx * wireStep, () => {
        const r = docRect(el);
        const cur = idx % 2 === 0 ? cursors.html : cursors.css;
        if (idx === 0) setHud(s, "HTML Architect: drawing layout wireframes", 22);
        else setHud(s, `HTML Architect: wireframe ${idx + 1}/${boxes.length}`, 22 + (idx / Math.max(1, boxes.length)) * 18);
        focusScroll(r.top);

        const wf = document.createElement("div");
        const col = cur.role.color;
        wf.style.cssText = [
          "position:absolute",
          `left:${r.left}px`, `top:${r.top}px`,
          "width:0px", "height:0px",
          `border:1.5px dashed ${col}`,
          `background:${dark ? "rgba(0,229,255,0.03)" : "rgba(15,98,254,0.035)"}`,
          "border-radius:10px",
          `box-shadow:0 0 18px ${col}33`,
          "transition:width 0.34s cubic-bezier(0.22,1,0.36,1),height 0.34s cubic-bezier(0.22,1,0.36,1),opacity 0.35s ease",
        ].join(";");
        const dim = document.createElement("span");
        dim.textContent = `${Math.round(r.width)} × ${Math.round(r.height)}`;
        dim.style.cssText = `position:absolute;right:6px;bottom:5px;font:600 9.5px 'Cascadia Code','Consolas',monospace;color:${col};background:rgba(4,7,14,.78);padding:1px 5px;border-radius:4px;opacity:0;transition:opacity .2s ease;`;
        wf.appendChild(dim);
        docLayer.appendChild(wf);
        wireMap.set(el, wf);

        moveCursor(s, cur, r.left, r.top, 120, `<${el.tagName.toLowerCase()}>`, true);
        wait(s, 35, () => {
          wf.style.width = `${r.width}px`;
          wf.style.height = `${r.height}px`;
          moveCursor(s, cur, r.left + r.width - 10, r.top + r.height - 10, 300, `${Math.round(r.width)}×${Math.round(r.height)}`, false);
        });
        wait(s, 300, () => { dim.style.opacity = "0.9"; });
      });
    });

    // ---------------- STAGE 3: Parallel character-by-character typing (2.1s - 6.0s) ----------------
    const tTypeBase = Math.min(2400, tWireStart + Math.min(boxes.length, 6) * wireStep + 180);
    const typingClones = [];
    const lanes = [cursors.html, cursors.art, cursors.css];
    const laneEnd = [tTypeBase, tTypeBase + 140, tTypeBase + 260];

    texts.forEach((item, idx) => {
      const lane = idx % lanes.length;
      const startAt = laneEnd[lane];
      const maxChars = item.txt.length;
      const tickMs = maxChars > 70 ? 10 : (maxChars > 35 ? 14 : 20);
      const stepChars = maxChars > 110 ? 3 : (maxChars > 55 ? 2 : 1);
      const totalMs = Math.min(1100, Math.ceil(maxChars / stepChars) * tickMs);
      laneEnd[lane] = startAt + totalMs + 95;

      wait(s, startAt, () => {
        if (idx === 0) setHud(s, "Swarm typing headings & copy character-by-character", 44);
        else if (idx % 4 === 0) setHud(s, `Typing copy ${idx + 1}/${texts.length}`, 44 + (idx / Math.max(1, texts.length)) * 24);
        focusScroll(item.rect.top);

        const st = item.style;
        const clone = document.createElement("div");
        clone.style.cssText = [
          "position:absolute",
          `left:${item.rect.left}px`,
          `top:${item.rect.top}px`,
          `width:${Math.max(item.rect.width + 6, 40)}px`,
          `font-family:${st.fontFamily}`,
          `font-size:${st.fontSize}`,
          `font-weight:${st.fontWeight}`,
          `line-height:${st.lineHeight}`,
          `letter-spacing:${st.letterSpacing}`,
          `text-align:${st.textAlign}`,
          `text-transform:${st.textTransform}`,
          `color:${st.color}`,
          "white-space:pre-wrap",
          "word-break:break-word",
          "pointer-events:none",
          "transition:opacity 0.3s ease",
        ].join(";");
        const spanTxt = document.createElement("span");
        const caret = document.createElement("span");
        caret.className = "sf-caret";
        caret.style.background = lanes[lane].role.color;
        clone.append(spanTxt, caret);
        docLayer.appendChild(clone);
        typingClones.push(clone);

        let pos = 0;
        const cur = lanes[lane];
        moveCursor(s, cur, item.rect.left + 8, item.rect.top + Math.min(20, item.rect.height * 0.5), 110, "typing...", false);

        const iv = setInterval(() => {
          if (s.dead) { clearInterval(iv); return; }
          pos = Math.min(maxChars, pos + stepChars);
          spanTxt.textContent = item.txt.slice(0, pos);
          const prog = maxChars ? pos / maxChars : 1;
          const cx = item.rect.left + Math.min(item.rect.width - 6, item.rect.width * Math.min(0.95, prog));
          const cy = item.rect.top + Math.min(item.rect.height - 6, Math.max(10, item.rect.height * 0.55));
          moveCursor(s, cur, cx, cy, tickMs + 25, `${pos}/${maxChars}`, false);
          if (pos >= maxChars) {
            clearInterval(iv);
            caret.remove();
          }
        }, tickMs);
        s.intervals.push(iv);
      });
    });

    // ---------------- STAGE 4: SVG Artist traces inline SVG strokes & reveals imagery ----------------
    const tSvgStart = tTypeBase + 420;
    const svgClones = [];
    visuals.forEach((v, idx) => {
      wait(s, tSvgStart + idx * 520, () => {
        setHud(s, `SVG Artist: drawing ${v.tag === "svg" ? "vector artwork" : "visual media"} (${idx + 1}/${visuals.length})`, 66 + (idx / Math.max(1, visuals.length)) * 10);
        focusScroll(v.rect.top);
        moveCursor(s, cursors.svg, v.rect.left + 12, v.rect.top + 12, 220, v.tag === "svg" ? "draw <svg>" : "render media", true);

        if (v.tag === "svg") {
          const clone = v.el.cloneNode(true);
          clone.style.cssText = `position:absolute;left:${v.rect.left}px;top:${v.rect.top}px;width:${v.rect.width}px;height:${v.rect.height}px;overflow:visible;pointer-events:none;transition:opacity 0.35s ease;`;
          docLayer.appendChild(clone);
          svgClones.push(clone);
          const shapes = Array.from(clone.querySelectorAll("path,circle,ellipse,rect,line,polyline,polygon"));
          shapes.forEach((sh, si) => {
            const origFill = sh.getAttribute("fill");
            if (origFill !== "none") sh.style.fillOpacity = "0";
            if (!sh.getAttribute("stroke") || sh.getAttribute("stroke") === "none") {
              sh.setAttribute("stroke", "#00E5FF");
              sh.setAttribute("stroke-width", sh.getAttribute("stroke-width") || "1.4");
            }
            let len = 360;
            try {
              if (typeof sh.getTotalLength === "function") {
                const l = sh.getTotalLength();
                if (isFinite(l) && l > 0) len = l;
              }
            } catch (_) {}
            sh.style.strokeDasharray = `${len}`;
            sh.style.strokeDashoffset = `${len}`;
            sh.style.transition = `stroke-dashoffset 0.72s cubic-bezier(0.22,1,0.36,1) ${si * 55}ms, fill-opacity 0.45s ease ${260 + si * 55}ms`;
            wait(s, 30, () => {
              sh.style.strokeDashoffset = "0";
              sh.style.fillOpacity = "1";
            });
          });
          // Sweep SVG Artist cursor in a figure path across the illustration.
          wait(s, 220, () => moveCursor(s, cursors.svg, v.rect.left + v.rect.width * 0.85, v.rect.top + v.rect.height * 0.25, 320, "stroke paths", false));
          wait(s, 540, () => moveCursor(s, cursors.svg, v.rect.left + v.rect.width * 0.5, v.rect.top + v.rect.height * 0.82, 340, "fill gradients", false));
        } else {
          const box = document.createElement("div");
          box.style.cssText = `position:absolute;left:${v.rect.left}px;top:${v.rect.top}px;width:${v.rect.width}px;height:${v.rect.height}px;border:1.5px solid #FFB800;border-radius:12px;background:linear-gradient(120deg,rgba(255,184,0,.20),rgba(0,229,255,.16));clip-path:inset(0 100% 0 0);transition:clip-path 0.6s ease,opacity 0.3s ease;`;
          docLayer.appendChild(box);
          svgClones.push(box);
          wait(s, 40, () => { box.style.clipPath = "inset(0 0 0 0)"; });
          wait(s, 260, () => moveCursor(s, cursors.svg, v.rect.left + v.rect.width * 0.9, v.rect.top + v.rect.height * 0.85, 420, "rasterize", false));
        }
      });
    });

    // ---------------- STAGE 5: UI Designer paints live CSS glass/surfaces over wireframes ----------------
    const maxTypeDone = Math.max(...laneEnd);
    const maxSvgDone = tSvgStart + visuals.length * 520 + 650;
    const tPaintStart = Math.max(maxTypeDone + 120, maxSvgDone - 250);

    wait(s, tPaintStart, () => {
      setHud(s, "UI Designer: painting CSS surfaces, gradients & motion", 80);
      topBodyEls.forEach((el) => el.removeAttribute("data-sf-hide"));
      // Fade blank drafting background so painted live DOM shines cleanly.
      docLayer.style.transition = "background-color 0.5s ease";
      docLayer.style.backgroundColor = "transparent";
      docLayer.style.backgroundImage = "none";
      bgPaint.style.opacity = "0";
      boxes.forEach((el) => {
        el.removeAttribute("data-sf-hide");
        el.setAttribute("data-sf-paint", "wait");
      });
    });

    boxes.forEach((el, idx) => {
      wait(s, tPaintStart + 110 + idx * 105, () => {
        const r = docRect(el);
        focusScroll(r.top);
        const cur = idx % 2 === 0 ? cursors.css : cursors.art;
        moveCursor(s, cur, r.left + r.width * 0.55, r.top + Math.min(40, r.height * 0.4), 160, "paint styles", false);
        el.setAttribute("data-sf-paint", "go");
        el.classList.add("in");
        const wf = wireMap.get(el);
        if (wf) wf.style.opacity = "0";
      });
    });

    wait(s, tPaintStart + 260, () => {
      typingClones.forEach((c) => { c.style.opacity = "0"; });
      svgClones.forEach((c) => { c.style.opacity = "0"; });
    });

    // ---------------- STAGE 6: JS Engineer tests controls & QA Critic stamps badges ----------------
    const tQaStart = tPaintStart + 220 + boxes.length * 105 + 160;
    wait(s, tQaStart, () => {
      setHud(s, "JS & QA: verifying interactivity, A11y & 60fps", 93);
      window.scrollTo({ top: 0, behavior: "smooth" });
      const ctrls = Array.from(document.querySelectorAll("button, a.btn, a.cta")).filter((b) => !b.classList.contains("sf-replay-btn") && !b.closest("#sf-hud")).slice(0, 3);
      ctrls.forEach((b, i) => {
        wait(s, i * 240, () => {
          const r = docRect(b);
          moveCursor(s, cursors.qa, r.left + r.width * 0.5, r.top + r.height * 0.5, 200, "bind click", true);
        });
      });
      const badges = ["Semantic HTML ✓", "Reduced Motion ✓", "Zero Leaks ✓", "QA 100/100 ✓"];
      badges.forEach((txt, i) => {
        wait(s, 140 + i * 130, () => {
          const chip = document.createElement("div");
          chip.textContent = txt;
          chip.style.cssText = `position:fixed;right:20px;top:${68 + i * 32}px;background:rgba(4,24,18,.92);color:#00F5A0;border:1px solid #00F5A088;padding:4px 10px;border-radius:999px;font:700 10.5px 'Segoe UI',sans-serif;box-shadow:0 0 16px rgba(0,245,160,.28);opacity:0;transform:translateX(12px);transition:opacity .25s ease,transform .25s ease;`;
          fixedLayer.appendChild(chip);
          wait(s, 25, () => { chip.style.opacity = "1"; chip.style.transform = "translateX(0)"; });
        });
      });
    });

    wait(s, tQaStart + 1150, () => finishBuild(s));
  }

  const replayBtn = document.createElement("button");
  replayBtn.className = "sf-replay-btn";
  const rdot = document.createElement("span");
  rdot.className = "sf-replay-dot";
  const rlbl = document.createElement("span");
  rlbl.textContent = "Replay Build";
  replayBtn.append(rdot, rlbl);
  replayBtn.onclick = runScratchBuild;

  const prefersReduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  function mount() {
    ensureStyles();
    document.body.appendChild(replayBtn);
    if (!prefersReduced) {
      setTimeout(runScratchBuild, 120);
    }
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mount);
  } else {
    mount();
  }
})();
"""


def inject_swarm_replay(site_dir: Path, html_text: str) -> str:
    """Attach the zero-dep from-scratch multi-cursor live build engine to any generated site."""
    (site_dir / "swarm-replay.js").write_text(_SWARM_REPLAY_JS, encoding="utf-8")
    if "swarm-replay.js" in html_text:
        return html_text
    tag = '<script src="swarm-replay.js"></script>\n</body>'
    if "</body>" in html_text.lower():
        return re.sub(r"</body>", tag, html_text, count=1, flags=re.I)
    return html_text + '\n<script src="swarm-replay.js"></script>\n'


_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```$", re.S)


def _strip_fences(raw: str) -> str:
    txt = str(raw or "").strip()
    m = _FENCE_RE.match(txt)
    if m:
        txt = m.group(1).strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    if "</html>" in txt.lower():
        txt = re.sub(r"</html>.*$", "</html>", txt, flags=re.I | re.S)
    return txt.strip()


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return s[:36] or "site"


def _js_syntax_ok(code: str) -> bool:
    node = shutil.which("node")
    if not node:
        return True
    tmp_p = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(code)
            tmp_p = Path(tf.name)
        r = subprocess.run([node, "--check", str(tmp_p)], capture_output=True, text=True, check=False)
        return r.returncode == 0
    except Exception:
        return False
    finally:
        if tmp_p is not None:
            tmp_p.unlink(missing_ok=True)


def _is_skyfall_prompt(prompt: str) -> bool:
    low = prompt.lower()
    return any(k in low for k in ("skyfall", "desktop ai", "windows ai", "voice assistant", "cursor swarm"))


def _fallback_brief(prompt: str, *, err_note: str = "") -> dict[str, Any]:
    prof = classify_domain_and_logic(prompt)
    domain = prof["domain"]
    palette = prof["palette"]
    fonts = prof["fonts"]
    if _is_skyfall_prompt(prompt):
        brand = "Skyfall"
        aesthetic = prof["theme_mood"]
        hero_title = "A local-first Windows assistant that works directly on your desktop."
        hero_sub = (
            "Voice-controlled with Gemini Live, hidden from Alt+Tab and meeting shares, "
            "guarded by a 0.35 ms Privacy Shield, and built with 88 non-blocking tools."
        )
        cta_primary = "Copy Installer"
        cta_secondary = "Read Architecture"
        sections = [
            {"title": "Privacy Shield (0.35 ms)", "detail": "Blocks cloud screenshots and OCR whenever password managers, .env files, or 2FA tabs appear."},
            {"title": "Warm WinRT OCR (25.8 ms)", "detail": "85× faster offline text reading with zero-token local screen watchers that wait quietly."},
            {"title": "88 Non-Blocking Tools", "detail": "Calendar .ics automation, daily planner, read-only Gmail/repo scans, MCP client, Flows, undo checkpoints, and ask-before-acting gates."},
            {"title": "Multi-Cursor Swarm", "detail": "Runs up to 4 parallel specialist workers across DOM, files, schedules, and code with Double-Esc stop."},
        ]
    elif domain == "commerce_hospitality":
        brand = "Roast & Crumb"
        aesthetic = prof["theme_mood"]
        hero_title = prompt.strip().rstrip(".")[:72] or "Small-Batch Coffee, Roasted Daily."
        hero_sub = "Single-origin harvests, careful roast curves, and morning bakes made fresh in small batches."
        cta_primary = "View Menu"
        cta_secondary = "Hours & Visit"
        sections = [
            {"title": "Seasonal Roasts", "detail": "Single-origin lots rotated monthly from small family farms."},
            {"title": "Espresso Bar", "detail": "Dialed extraction and textured milk calibrated each morning."},
            {"title": "Daily Bakehouse", "detail": "Sourdough loaves and laminated pastries straight from the oven."},
            {"title": "Whole-Bean Bags", "detail": "Roasted weekly and packed whole or ground to your brewer."},
        ]
    elif domain == "editorial_studio":
        brand = "Northline Practice"
        aesthetic = prof["theme_mood"]
        hero_title = prompt.strip().rstrip(".")[:72] or "Quiet spaces shaped by daylight."
        hero_sub = "Measured timber, stone, and natural ventilation composed for residential and civic work."
        cta_primary = "Start a Conversation"
        cta_secondary = "Selected Work"
        sections = [
            {"title": "Site & Daylight", "detail": "Orientation studies and seasonal light modeling before drawing walls."},
            {"title": "Material Honesty", "detail": "Quarried stone, lime plaster, and FSC millwork built to age cleanly."},
            {"title": "Passive Comfort", "detail": "Low-demand building envelopes tuned for year-round comfort."},
            {"title": "Full Delivery", "detail": "Concept models through permit sets and on-site construction review."},
        ]
    else:
        words = [w for w in re.sub(r"[^A-Za-z0-9 ]+", "", prompt).split() if len(w) > 2][:3]
        brand = " ".join(words).title()[:26] or "Fieldwork"
        aesthetic = prof["theme_mood"]
        hero_title = prompt.strip().rstrip(".")[:72] or f"{brand} — Clear, reliable software."
        hero_sub = "Designed around the subject with calm hierarchy, honest copy, readable typography, and domain-specific logic."
        cta_primary = "Get Started"
        cta_secondary = "See How It Works"
        sections = [
            {"title": "Purpose-Built Layout", "detail": "Structure follows the visitor's real task rather than a reusable template."},
            {"title": "Calm Typography", "detail": "High-contrast readable type with disciplined spacing and hairline borders."},
            {"title": "Domain Logic", "detail": prof.get("interactive_logic", "Tailored interactive controls.")},
            {"title": "Production Hygiene", "detail": "Semantic HTML5, reduced-motion respect, accessible contrast, and zero secret leaks."},
        ]
    out: dict[str, Any] = {
        "brand": brand,
        "domain": domain,
        "hero_title": hero_title,
        "hero_sub": hero_sub,
        "aesthetic": aesthetic,
        "fonts": fonts,
        "colors": palette,
        "cta_primary": cta_primary,
        "cta_secondary": cta_secondary,
        "interactive_widget": prof.get("interactive_logic", "Domain-matched interactive switcher"),
        "sections": sections,
        "mode": "offline_fallback",
    }
    if err_note:
        out["fallback_reason"] = redact_secrets(err_note)[:220]
    return out


def generate_design_brief(prompt: str, *, api_key: str | None = None, skills: list[str] | None = None) -> dict[str, Any]:
    """Art Director agent: predict the RIGHT domain-authentic design tokens & logic using custom instructions."""
    safe_prompt = redact_secrets(prompt).strip()[:600]
    prof = classify_domain_and_logic(safe_prompt)
    inst_block = format_instruction_block(safe_prompt, profile=prof)
    active_skills = skills if skills is not None else detect_web_skills(safe_prompt)
    skills_block = format_skills_directive(safe_prompt, active_skills)
    skyfall_ctx = (
        "\nVerified Skyfall product facts (stick STRICTLY to these — NEVER invent version numbers, ARM64 support, 'Military-Grade', or 'memory wipe'): "
        "Windows 10/11 local-first AI desktop assistant, 88 non-blocking tools, Gemini Live voice + "
        "gemini-3.5-flash-lite planner + optional Ollama offline fallback, 0.35 ms Privacy Shield "
        "(blocks cloud frames on password/.env/2FA windows), 25.8 ms warm WinRT OCR (85x faster than cold spawn), "
        "0.011 ms cached CDP check, 1.35 ms list_windows(), Zero-Token Screen Watcher, hidden from Alt+Tab "
        "& Zoom shares, Live Captions, Calendar .ics + VALARM automation, Ask-Before-Acting gates, "
        "Multi-Cursor Swarm (up to 4 parallel specialist workers), Double-Esc kill switch (immediately stops voice, "
        "swarm, and desktop actions), one-line installer: "
        "`irm https://raw.githubusercontent.com/SaiSankeerth-dev/Skyfall/main/install.ps1 | iex`, "
        "GitHub: https://github.com/SaiSankeerth-dev/Skyfall."
        if _is_skyfall_prompt(safe_prompt) else ""
    )
    llm_prompt = (
        "You are a principal web Art Director who designs calm, authentic, human-crafted websites (NOT generic AI templates).\n"
        f"{inst_block}\n"
        f"{skills_block}\n"
        f"Client brief: {safe_prompt}{skyfall_ctx}\n"
        "Return ONLY valid JSON with exact keys:\n"
        '{"brand":"...","domain":"' + prof["domain"] + '","hero_title":"...","hero_sub":"...","aesthetic":"...",'
        '"fonts":{"display":"...","body":"..."},'
        '"colors":{"bg":"#...","surface":"#...","ink":"#...","muted":"#...","accent":"#...","accent2":"#...","border":"rgba(...)"},'
        '"cta_primary":"...","cta_secondary":"...","interactive_widget":"...",'
        '"sections":[{"title":"...","detail":"..."},{"title":"...","detail":"..."},{"title":"...","detail":"..."},{"title":"...","detail":"..."}]}'
    )
    raw, meta = _call_planner(llm_prompt, api_key=api_key, timeout_ms=30000)
    if raw:
        parsed = _extract_json_block(raw)
        if parsed and parsed.get("brand") and isinstance(parsed.get("colors"), dict):
            parsed.setdefault("domain", prof["domain"])
            parsed["mode"] = meta
            parsed["skills"] = active_skills
            return parsed
        fb = _fallback_brief(safe_prompt, err_note=f"invalid_json from {meta}")
        fb["skills"] = active_skills
        return fb
    fb = _fallback_brief(safe_prompt, err_note=meta)
    fb["skills"] = active_skills
    return fb


def _skyfall_orb_svg() -> str:
    return (
        '<svg class="orb-art" viewBox="0 0 360 320" width="360" height="320" role="img" aria-label="Skyfall Orb and Multi-Cursor Swarm illustration">'
        '<defs>'
        '<radialGradient id="sfCore" cx="38%" cy="32%" r="65%">'
        '<stop offset="0%" stop-color="#FFFFFF"/>'
        '<stop offset="32%" stop-color="#7DD3FC"/>'
        '<stop offset="68%" stop-color="#00E5FF"/>'
        '<stop offset="100%" stop-color="#0F62FE"/>'
        '</radialGradient>'
        '<radialGradient id="sfHalo" cx="50%" cy="50%" r="50%">'
        '<stop offset="0%" stop-color="#00E5FF" stop-opacity="0.48"/>'
        '<stop offset="60%" stop-color="#4F8CFF" stop-opacity="0.12"/>'
        '<stop offset="100%" stop-color="#060A12" stop-opacity="0"/>'
        '</radialGradient>'
        '</defs>'
        '<circle cx="180" cy="160" r="142" fill="url(#sfHalo)"/>'
        '<circle cx="180" cy="160" r="120" fill="none" stroke="#38BDF8" stroke-opacity="0.32" stroke-width="1.4" stroke-dasharray="6 8"/>'
        '<ellipse cx="180" cy="160" rx="136" ry="52" transform="rotate(-18 180 160)" fill="none" stroke="#00E5FF" stroke-opacity="0.62" stroke-width="1.8"/>'
        '<ellipse cx="180" cy="160" rx="126" ry="44" transform="rotate(24 180 160)" fill="none" stroke="#C084FC" stroke-opacity="0.58" stroke-width="1.6"/>'
        '<circle cx="180" cy="160" r="64" fill="url(#sfCore)" stroke="#E0F2FE" stroke-opacity="0.7" stroke-width="1.6"/>'
        '<path d="M148 160 L166 160 L174 134 L184 186 L194 148 L202 160 L214 160" fill="none" stroke="#06101B" stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '<g class="node-a"><path d="M74 96 L79 121 L86 113 L97 111 Z" fill="#00E5FF" stroke="#fff" stroke-width="1.6"/><rect x="94" y="114" width="66" height="20" rx="10" fill="#00E5FF"/><text x="127" y="128" text-anchor="middle" font-size="10" font-weight="700" fill="#06101B" font-family="Segoe UI,sans-serif">Scout</text></g>'
        '<g class="node-b"><path d="M276 74 L281 99 L288 91 L299 89 Z" fill="#C084FC" stroke="#fff" stroke-width="1.6"/><rect x="236" y="102" width="76" height="20" rx="10" fill="#C084FC"/><text x="274" y="116" text-anchor="middle" font-size="10" font-weight="700" fill="#06101B" font-family="Segoe UI,sans-serif">Designer</text></g>'
        '<g class="node-c"><path d="M250 226 L255 251 L262 243 L273 241 Z" fill="#00F5A0" stroke="#fff" stroke-width="1.6"/><rect x="268" y="244" width="66" height="20" rx="10" fill="#00F5A0"/><text x="301" y="258" text-anchor="middle" font-size="10" font-weight="700" fill="#06101B" font-family="Segoe UI,sans-serif">QA 100</text></g>'
        '<g class="node-d"><path d="M56 220 L61 245 L68 237 L79 235 Z" fill="#FFB800" stroke="#fff" stroke-width="1.6"/><rect x="76" y="238" width="68" height="20" rx="10" fill="#FFB800"/><text x="110" y="252" text-anchor="middle" font-size="10" font-weight="700" fill="#06101B" font-family="Segoe UI,sans-serif">Analyst</text></g>'
        '</svg>'
    )


def _is_cinematic_skill_set(skills: list[str] | None, prompt: str = "") -> bool:
    s = set(skills or [])
    if _is_skyfall_prompt(prompt) and not ({"three_d", "cinematic"} & s):
        return False
    return bool({"three_d", "cinematic", "images"} & s)


def _short_eyebrow(brief: dict[str, Any], skills: list[str] | None = None, prompt: str = "") -> str:
    """Crisp short eyebrow label — never dumps truncated raw aesthetic prose."""
    s = set(skills or [])
    domain = str(brief.get("domain", "")).lower()
    if "three_d" in s and "cinematic" in s:
        return "Interactive 3D Cinema Experience"
    if "cinematic" in s:
        return "Cinematic Feature Showcase"
    if "three_d" in s:
        return "Interactive 3D Experience"
    if _is_skyfall_prompt(prompt or str(brief.get("brand", ""))):
        return "Windows 10/11 Local-First Utility"
    mapping = {
        "desktop_utility": "Precision Desktop Utility",
        "commerce_hospitality": "Small-Batch Craft & Menu",
        "editorial_studio": "Selected Work & Studio",
        "learning_docs": "Reference Guide & Docs",
        "saas_b2b": "Workflow & Analytics Platform",
        "creative_launch": "Featured Concept Showcase",
    }
    return mapping.get(domain, "Curated Digital Showcase")


def _domain_modes_from_brief(brief: dict[str, Any]) -> dict[str, dict[str, str]]:
    secs = list(brief.get("sections") or [])
    brand = str(brief.get("brand") or "Featured")
    labels = ("Chapter I", "Chapter II", "Chapter III")
    metrics = ("Scene 01", "Scene 02", "Scene 03")
    out: dict[str, dict[str, str]] = {}
    for idx, key in enumerate(("mode-1", "mode-2", "mode-3")):
        if idx < len(secs) and isinstance(secs[idx], dict):
            title = str(secs[idx].get("title") or labels[idx]).strip()
            desc = str(secs[idx].get("detail") or brief.get("hero_sub") or "").strip()
        else:
            title = labels[idx]
            desc = str(brief.get("hero_sub") or f"Explore {brand}.").strip()
        out[key] = {"title": title, "desc": desc, "metric": metrics[idx]}
    return out


def _trim_words(text: str, limit: int = 120) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    cut = s[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:")
    return (cut or s[:limit].rstrip()) + "…"


def _human_widget_title(raw: Any, fallback: str) -> str:
    s = str(raw or fallback).strip()
    if "[" in s or "]" in s or ":" in s or len(s) > 42:
        return "Interactive Dossier"
    if "_" in s and " " not in s:
        s = s.replace("_", " ").title()
    return s or fallback


def _production_sections_html(brief: dict[str, Any], *, is_cine: bool = False) -> tuple[str, str, str]:
    """Build domain-authentic FAQ accordion, updates form, and multi-column footer HTML."""
    brand = _html.escape(str(brief.get("brand") or "Showcase"))
    secs = list(brief.get("sections") or [])
    s0_t = _html.escape(str(secs[0].get("title", "Overview"))) if len(secs) > 0 else "Overview"
    s0_d = _html.escape(str(secs[0].get("detail", brief.get("hero_sub", "")))) if len(secs) > 0 else _html.escape(str(brief.get("hero_sub", "")))
    if is_cine:
        faqs = [
            ("How do I interact with the 3D stage?", "Drag anywhere on the hero canvas to orbit in 3D, scroll to zoom in or out, and use the Tesseract, Orbital, or Crystal pills to switch models. Motion pauses automatically if your OS enables reduced motion."),
            ("How do I inspect gallery artwork fullscreen?", "Click any image in the Visual Gallery to open the keyboard-accessible lightbox. Use Left/Right arrow keys or Prev/Next buttons to browse frames, and press Escape to close."),
            ("Where do the images come from and are they watermark-free?", "All images are stored locally inside assets/ with zero external hotlinks or watermarks. Attribution details are documented in assets/CREDITS.md."),
            ("Does this preview transmit my email anywhere?", "No. The updates form below validates locally in your browser as a static preview and never sends or stores data on an external server."),
        ]
    else:
        faqs = [
            (f"What is included in {brand}?", f"{s0_t}: {s0_d}"),
            ("Is this site mobile-friendly and accessible?", "Yes — semantic HTML landmarks, skip-to-content navigation, keyboard focus rings, responsive mobile menu drawer, and reduced-motion styles are all included."),
            ("Does the contact form send external emails?", "No. It validates locally as a client-side preview so no personal data leaves your browser."),
        ]
    faq_items = "\n".join(
        f'        <details class="faq-item">\n          <summary>{_html.escape(q)}</summary>\n          <p>{_html.escape(a)}</p>\n        </details>'
        for q, a in faqs
    )
    faq_html = (
        '    <section id="faq" class="faq-section reveal" aria-label="Frequently asked questions">\n'
        '      <div class="sec-head">\n'
        '        <p class="eyebrow">Details &amp; FAQ</p>\n'
        '        <h2>Frequently Asked Questions</h2>\n'
        '      </div>\n'
        '      <div class="faq-list">\n'
        f'{faq_items}\n'
        '      </div>\n'
        '    </section>\n'
    )
    form_html = (
        '      <form id="updates-form" class="updates-form" novalidate>\n'
        '        <label for="updates-email" class="sr-only">Email address</label>\n'
        '        <input id="updates-email" class="updates-input" type="email" name="email" placeholder="you@example.com" autocomplete="email" required />\n'
        '        <button type="submit" class="btn">Notify Me</button>\n'
        '      </form>\n'
        '      <p id="form-status" class="form-status" role="status" aria-live="polite">Local preview — no email is transmitted externally.</p>\n'
    )
    footer_html = (
        '  <footer class="footer">\n'
        '    <div class="footer-grid">\n'
        '      <div class="footer-col">\n'
        f'        <a class="brand" href="#top"><span class="mark" aria-hidden="true"></span>{brand}</a>\n'
        f'        <p class="footer-note">{_html.escape(_trim_words(str(brief.get("hero_sub") or brand), 120))}</p>\n'
        '      </div>\n'
        '      <div class="footer-col">\n'
        '        <h3>Explore</h3>\n'
        '        <a href="#work">Highlights</a>\n'
        f'        {"<a href=\"#gallery\">Gallery</a>" if is_cine else ""}\n'
        '        <a href="#interactive">Interactive</a>\n'
        '        <a href="#faq">FAQ</a>\n'
        '      </div>\n'
        '      <div class="footer-col">\n'
        '        <h3>Resources</h3>\n'
        '        <a href="assets/CREDITS.md">Image Credits</a>\n'
        '        <a href="manifest.webmanifest">App Manifest</a>\n'
        '        <a href="#contact">Updates</a>\n'
        '        <a href="#top">Back to Top ↑</a>\n'
        '      </div>\n'
        '    </div>\n'
        f'    <div class="footer-base"><span>&copy; {brand}</span><span>Built locally with Skyfall Site Builder · Privacy-first static bundle</span></div>\n'
        '  </footer>'
    )
    return faq_html, form_html, footer_html


def _fallback_cinematic_html(brief: dict[str, Any], skills: list[str] | None = None) -> str:
    brand = _html.escape(str(brief.get("brand") or "Showcase"))
    raw_title = str(brief.get("hero_title") or brand)
    title_html = _html.escape(raw_title)
    sub_html = _html.escape(str(brief.get("hero_sub") or ""))
    meta_desc = _html.escape(str(brief.get("hero_sub") or raw_title)[:155])
    bg_hex = _html.escape(str((brief.get("colors") or {}).get("bg") or "#0A0E0C"))
    eyebrow = _html.escape(_short_eyebrow(brief, skills, raw_title))
    disp = str((brief.get("fonts") or {}).get("display", "Syne")).replace(" ", "+")
    body = str((brief.get("fonts") or {}).get("body", "Inter")).replace(" ", "+")
    cta1 = _html.escape(str(brief.get("cta_primary") or "Explore 3D Stage"))
    cta2 = _html.escape(str(brief.get("cta_secondary") or "View Gallery"))
    s_set = set(skills or [])
    has_3d = "three_d" in s_set
    has_img = "images" in s_set
    secs = list(brief.get("sections") or [])
    cards = "\n".join(
        f'      <article class="card reveal"><span class="idx">0{i+1}</span><h3>{_html.escape(str(s.get("title", "Sequence")))}</h3><p>{_html.escape(str(s.get("detail", "")))}</p></article>'
        for i, s in enumerate(secs[:4])
    )
    modes = _domain_modes_from_brief(brief)
    m1 = modes["mode-1"]
    t1, t2, t3 = (_html.escape(_trim_words(modes[k]["title"], 22).rstrip("…& ")) for k in ("mode-1", "mode-2", "mode-3"))
    c1 = _html.escape(str(secs[0].get("title", "Key Visual I"))) if len(secs) > 0 else "Key Visual I"
    c2 = _html.escape(str(secs[1].get("title", "Key Visual II"))) if len(secs) > 1 else "Key Visual II"
    c3 = _html.escape(str(secs[2].get("title", "Key Visual III"))) if len(secs) > 2 else "Key Visual III"
    d1_cap = _html.escape(_trim_words(str(secs[0].get("detail", raw_title)), 112)) if len(secs) > 0 else title_html
    d2_cap = _html.escape(_trim_words(str(secs[1].get("detail", raw_title)), 112)) if len(secs) > 1 else title_html
    d3_cap = _html.escape(_trim_words(str(secs[2].get("detail", raw_title)), 112)) if len(secs) > 2 else title_html
    widget_title = _html.escape(_human_widget_title(brief.get("interactive_widget"), str(brief.get("brand") or "Dossier")))
    faq_html, form_html, footer_html = _production_sections_html(brief, is_cine=True)

    hero_img_tag = (
        f'    <img src="assets/hero.png" class="hero-bg-img" alt="{brand} cinematic key art backdrop" />\n'
        if has_img else ""
    )
    canvas_tag = (
        '    <canvas id="scene-3d" class="scene-canvas" aria-label="Interactive 3D model stage — drag to orbit, scroll to zoom"></canvas>\n'
        if has_3d else ""
    )
    model_controls = (
        '        <div class="model-bar" role="group" aria-label="3D model selector">\n'
        '          <button type="button" class="model-btn active" data-model="tesseract" aria-pressed="true">Tesseract</button>\n'
        '          <button type="button" class="model-btn" data-model="orbital" aria-pressed="false">Orbital</button>\n'
        '          <button type="button" class="model-btn" data-model="crystal" aria-pressed="false">Crystal</button>\n'
        '        </div>\n'
        '        <p id="scene-mode-label" class="hud-line">3D MODEL: TESSERACT CORE · DRAG TO ORBIT · SCROLL TO ZOOM</p>\n'
        if has_3d else ""
    )
    hud_chip = (
        '    <div class="scene-hud-chip" aria-live="polite"><span class="hud-dot" aria-hidden="true"></span><span id="scene-hud">026° / 021° · 100%</span></div>\n'
        if has_3d else ""
    )
    specs_html = (
        '    <section id="specs" class="specs-strip reveal" aria-label="Key production highlights">\n'
        '      <div class="spec-item"><span class="spec-val">4K 16:9</span><span class="spec-lbl">Local key-art stills</span></div>\n'
        f'      <div class="spec-item"><span class="spec-val">{"3 Models" if has_3d else "Curated"}</span><span class="spec-lbl">{"Interactive 3D stage" if has_3d else "Editorial layout"}</span></div>\n'
        '      <div class="spec-item"><span class="spec-val">Lightbox</span><span class="spec-lbl">Arrow keys &amp; Esc</span></div>\n'
        '      <div class="spec-item"><span class="spec-val">Offline-Ready</span><span class="spec-lbl">Zero broken hotlinks</span></div>\n'
        '    </section>\n'
    )
    gallery_html = (
        '    <section id="gallery" class="gallery-section reveal" aria-label="Visual concept gallery">\n'
        '      <div class="sec-head">\n'
        '        <p class="eyebrow">Concept Frames</p>\n'
        '        <h2>Visual Gallery</h2>\n'
        '        <p class="lead-sm">Click any frame for the fullscreen lightbox — use Arrow keys or Prev/Next, and Esc to close.</p>\n'
        '      </div>\n'
        '      <div class="gallery-grid">\n'
        '        <figure class="media-card">\n'
        f'          <img src="assets/scene-1.png" class="gallery-img" loading="lazy" data-lightbox="1" data-caption="{c1}" alt="{c1} — atmospheric concept frame" />\n'
        f'          <figcaption><strong>{c1}</strong><span>{d1_cap}</span></figcaption>\n'
        '        </figure>\n'
        '        <figure class="media-card">\n'
        f'          <img src="assets/scene-2.png" class="gallery-img" loading="lazy" data-lightbox="1" data-caption="{c2}" alt="{c2} — architectural concept frame" />\n'
        f'          <figcaption><strong>{c2}</strong><span>{d2_cap}</span></figcaption>\n'
        '        </figure>\n'
        '        <figure class="media-card">\n'
        f'          <img src="assets/scene-3.png" class="gallery-img" loading="lazy" data-lightbox="1" data-caption="{c3}" alt="{c3} — orbital horizon concept frame" />\n'
        f'          <figcaption><strong>{c3}</strong><span>{d3_cap}</span></figcaption>\n'
        '        </figure>\n'
        '      </div>\n'
        '    </section>\n'
        if has_img else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="description" content="{meta_desc}" />
  <meta name="theme-color" content="{bg_hex}" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{brand} — {_html.escape(raw_title[:52])}" />
  <meta property="og:description" content="{meta_desc}" />
  <meta property="og:image" content="assets/hero.png" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{brand} — {_html.escape(raw_title[:52])}" />
  <meta name="twitter:description" content="{meta_desc}" />
  <meta name="twitter:image" content="assets/hero.png" />
  <title>{brand} — {_html.escape(raw_title[:52])}</title>
  <link rel="icon" type="image/svg+xml" href="assets/favicon.svg" />
  <link rel="manifest" href="manifest.webmanifest" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link href="https://fonts.googleapis.com/css2?family={disp}:wght@600;700;800&family={body}:wght@400;500;600&family=JetBrains+Mono:wght@500&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="styles.css" />
  <noscript><style>.reveal{{opacity:1!important;transform:none!important;}}</style></noscript>
</head>
<body class="cine-body">
  <a class="skip-link" href="#main-content">Skip to content</a>
  <header class="nav cine-nav">
    <a class="brand" href="#top"><span class="mark" aria-hidden="true"></span>{brand}</a>
    <button type="button" id="nav-toggle" class="nav-toggle" aria-label="Toggle navigation" aria-expanded="false" aria-controls="primary-nav">☰</button>
    <nav id="primary-nav" class="nav-links" aria-label="Primary">
      <a href="#work">Chapters</a>
      {"<a href=\"#gallery\">Gallery</a>" if has_img else ""}
      <a href="#interactive">Dossier</a>
      <a href="#faq">FAQ</a>
      <a href="#contact" class="btn sm">{cta1}</a>
    </nav>
  </header>
  <section id="top" class="hero cine-hero">
{hero_img_tag}    <div class="hero-scrim" aria-hidden="true"></div>
{canvas_tag}{hud_chip}    <div class="cine-hero-inner">
      <div class="hero-copy">
        <p class="eyebrow">{eyebrow}</p>
        <h1>{title_html}</h1>
        <p class="lead">{sub_html}</p>
        <div class="cta-row">
          <a href="{"#gallery" if has_img else "#interactive"}" class="btn">{cta1}</a>
          <a href="#interactive" class="btn ghost">{cta2}</a>
        </div>
{model_controls}        <p id="toast-msg" class="toast-msg" role="status"></p>
      </div>
    </div>
  </section>
  <main id="main-content" class="container">
{specs_html}    <section id="work" class="grid-section" aria-label="Story chapters">
      <div class="sec-head reveal">
        <p class="eyebrow">Overview</p>
        <h2>Core Sequences</h2>
      </div>
      <div class="grid">
{cards}
      </div>
    </section>
{gallery_html}    <section id="interactive" class="showcase reveal">
      <div class="show-hdr">
        <div>
          <p class="eyebrow">Interactive Brief</p>
          <h2>Explore {widget_title}</h2>
        </div>
        <div class="seg" role="tablist" aria-label="Dossier chapters">
          <button type="button" class="seg-btn active" data-tier="mode-1" role="tab" aria-selected="true">{t1}</button>
          <button type="button" class="seg-btn" data-tier="mode-2" role="tab" aria-selected="false">{t2}</button>
          <button type="button" class="seg-btn" data-tier="mode-3" role="tab" aria-selected="false">{t3}</button>
        </div>
      </div>
      <div class="show-body">
        <div>
          <p id="tier-title" class="tier-title">{_html.escape(m1["title"])}</p>
          <p id="tier-desc" class="lead-sm">{_html.escape(m1["desc"])}</p>
        </div>
        <div class="tier-price-box">
          <span id="tier-price" class="tier-price">{_html.escape(m1["metric"])}</span>
          <button type="button" id="tier-cta" class="btn sm">Inspect</button>
        </div>
      </div>
    </section>
{faq_html}    <section id="contact" class="cta-band reveal">
      <p class="eyebrow">Stay Updated</p>
      <h2>{title_html}</h2>
      <p>{sub_html}</p>
{form_html}    </section>
  </main>
{footer_html}
  <script src="app.js"></script>
</body>
</html>
"""


def _fallback_cinematic_css(brief: dict[str, Any]) -> str:
    c = brief.get("colors") or {}
    f = brief.get("fonts") or {}
    return f""":root {{
  --bg: {c.get("bg", "#0A0E0C")};
  --surface: {c.get("surface", "#111815")};
  --ink: {c.get("ink", "#F1EFE9")};
  --muted: {c.get("muted", "#9CA8A1")};
  --accent: {c.get("accent", "#22C55E")};
  --accent2: {c.get("accent2", "#D4A843")};
  --border: {c.get("border", "rgba(241,239,233,0.14)")};
  --font-display: "{f.get("display", "Syne")}", "Segoe UI", system-ui, sans-serif;
  --font-body: "{f.get("body", "Inter")}", "Segoe UI", system-ui, sans-serif;
  --font-mono: "JetBrains Mono", "Cascadia Code", monospace;
}}
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0;
  font-family: var(--font-body);
  background: var(--bg);
  color: var(--ink);
  line-height: 1.55;
  overflow-x: hidden;
}}
.cine-body {{ background: var(--bg); }}
.nav {{
  position: fixed; top: 0; left: 0; right: 0; z-index: 40;
  display: flex; align-items: center; justify-content: space-between;
  padding: 16px clamp(20px, 4vw, 52px);
  background: linear-gradient(180deg, rgba(6, 10, 8, 0.86) 0%, rgba(6, 10, 8, 0) 100%);
  backdrop-filter: blur(8px);
}}
.cine-nav {{ border-bottom: 1px solid rgba(255, 255, 255, 0.06); }}
.brand {{ display: inline-flex; align-items: center; gap: 10px; font-family: var(--font-display); font-weight: 700; font-size: 16px; letter-spacing: 0.04em; text-transform: uppercase; color: var(--ink); text-decoration: none; }}
.mark {{ width: 12px; height: 12px; border-radius: 2px; background: var(--accent); transform: rotate(45deg); border: 1px solid var(--accent2); }}
.nav-links {{ display: flex; align-items: center; gap: 22px; font-size: 13.5px; }}
.nav-links a {{ color: var(--muted); text-decoration: none; font-weight: 500; transition: color 0.16s ease; }}
.nav-links a:hover {{ color: var(--ink); }}
.hero {{ position: relative; }}
.cine-hero {{
  position: relative; width: 100%; min-height: 100svh;
  display: flex; align-items: center; overflow: hidden;
  border-bottom: 1px solid var(--border);
}}
.hero-bg-img {{
  position: absolute; inset: 0; width: 100%; height: 100%;
  object-fit: cover; object-position: center;
  opacity: 0.82; transform: scale(1.03);
  animation: sfKenBurns 22s ease-in-out infinite alternate;
}}
@keyframes sfKenBurns {{ from {{ transform: scale(1.02); }} to {{ transform: scale(1.09); }} }}
.hero-scrim {{
  position: absolute; inset: 0; z-index: 1; pointer-events: none;
  background:
    linear-gradient(90deg, rgba(6, 10, 8, 0.90) 0%, rgba(6, 10, 8, 0.56) 46%, rgba(6, 10, 8, 0.24) 100%),
    linear-gradient(180deg, rgba(6, 10, 8, 0.35) 0%, rgba(6, 10, 8, 0) 45%, var(--bg) 100%);
}}
.scene-canvas {{
  position: absolute; inset: 0; width: 100%; height: 100%;
  z-index: 2; cursor: grab; touch-action: none;
}}
.scene-canvas:active {{ cursor: grabbing; }}
.scene-hud-chip {{
  position: absolute; right: clamp(18px, 4vw, 48px); bottom: 26px; z-index: 5;
  display: inline-flex; align-items: center; gap: 8px;
  padding: 7px 12px; border-radius: 999px;
  background: rgba(10, 14, 12, 0.72); border: 1px solid var(--border);
  backdrop-filter: blur(8px); font-family: var(--font-mono); font-size: 11px; color: var(--ink);
  pointer-events: none;
}}
.hud-dot {{ width: 7px; height: 7px; border-radius: 50%; background: var(--accent); }}
.cine-hero-inner {{
  position: relative; z-index: 4; width: 100%; max-width: 1220px; margin: 0 auto;
  padding: 110px clamp(20px, 4vw, 52px) 72px; pointer-events: none;
}}
.hero-copy {{ max-width: 560px; pointer-events: auto; }}
.eyebrow {{ margin: 0 0 12px; font-family: var(--font-mono); font-size: 11.5px; font-weight: 500; letter-spacing: 0.14em; text-transform: uppercase; color: var(--accent2); }}
h1 {{ margin: 0 0 18px; font-family: var(--font-display); font-size: clamp(38px, 6vw, 76px); line-height: 0.98; letter-spacing: -0.03em; color: var(--ink); }}
h2 {{ margin: 0; font-family: var(--font-display); font-size: clamp(26px, 3.4vw, 40px); letter-spacing: -0.02em; color: var(--ink); }}
.lead {{ margin: 0 0 26px; font-size: clamp(15.5px, 1.8vw, 18.5px); color: #D7DAD4; max-width: 50ch; line-height: 1.62; }}
.lead-sm {{ margin: 8px 0 0; color: var(--muted); font-size: 15px; max-width: 60ch; line-height: 1.6; }}
.cta-row {{ display: flex; flex-wrap: wrap; gap: 12px; }}
.btn {{
  display: inline-flex; align-items: center; justify-content: center;
  padding: 11px 22px; border-radius: 6px;
  border: 1px solid var(--accent); background: var(--accent); color: #05110A;
  font-weight: 700; font-size: 13.5px; letter-spacing: 0.01em;
  text-decoration: none; cursor: pointer;
  transition: transform 0.16s ease, opacity 0.16s ease, border-color 0.16s ease;
}}
.btn:hover {{ opacity: 0.92; }}
.btn:focus-visible, .seg-btn:focus-visible, .model-btn:focus-visible {{ outline: 2px solid var(--accent2); outline-offset: 2px; }}
.btn.sm {{ padding: 8px 14px; font-size: 12.5px; }}
.btn.ghost {{ background: rgba(17, 24, 21, 0.56); color: var(--ink); border-color: var(--border); backdrop-filter: blur(8px); }}
.model-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 24px; }}
.model-btn {{
  background: rgba(17, 24, 21, 0.72); color: var(--muted);
  border: 1px solid var(--border); border-radius: 999px;
  padding: 7px 14px; font-family: var(--font-mono); font-size: 11px; letter-spacing: 0.08em; text-transform: uppercase;
  cursor: pointer; transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
}}
.model-btn:hover, .model-btn.active {{ color: var(--ink); border-color: var(--accent2); background: rgba(212, 168, 67, 0.16); }}
.hud-line {{ margin: 10px 0 0; font-family: var(--font-mono); font-size: 10.5px; letter-spacing: 0.1em; color: var(--muted); }}
.toast-msg {{ min-height: 20px; margin: 12px 0 0; font-size: 13px; color: var(--accent); font-weight: 500; }}
.container {{ max-width: 1180px; margin: 0 auto; padding: 72px clamp(20px, 4vw, 40px) 92px; display: flex; flex-direction: column; gap: 76px; }}
.grid-section {{ display: flex; flex-direction: column; gap: 26px; }}
.sec-head {{ max-width: 620px; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 18px; }}
.card {{
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  padding: 26px; transition: border-color 0.2s ease, transform 0.2s ease;
}}
.card:hover {{ border-color: var(--accent2); }}
.idx {{ font-family: var(--font-mono); font-size: 11.5px; font-weight: 500; color: var(--accent2); }}
.card h3 {{ margin: 12px 0 8px; font-family: var(--font-display); font-size: 20px; color: var(--ink); }}
.card p {{ margin: 0; color: var(--muted); font-size: 14.5px; line-height: 1.58; }}
.gallery-section {{ display: flex; flex-direction: column; gap: 26px; }}
.gallery-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 20px; }}
.media-card {{
  margin: 0; background: var(--surface); border: 1px solid var(--border);
  border-radius: 12px; overflow: hidden; transition: border-color 0.2s ease, transform 0.2s ease;
}}
.media-card:hover {{ border-color: var(--accent); }}
.gallery-img {{ display: block; width: 100%; aspect-ratio: 16 / 10; object-fit: cover; }}
.media-card figcaption {{ padding: 16px 20px; display: flex; flex-direction: column; gap: 4px; }}
.media-card figcaption strong {{ font-family: var(--font-display); font-size: 17px; color: var(--ink); }}
.media-card figcaption span {{ font-size: 13.5px; color: var(--muted); line-height: 1.5; }}
.showcase {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: clamp(24px, 4vw, 38px); }}
.show-hdr {{ display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 22px; }}
.seg {{ display: flex; flex-wrap: wrap; gap: 4px; background: var(--bg); padding: 4px; border-radius: 8px; border: 1px solid var(--border); }}
.seg-btn {{ border: 1px solid transparent; background: transparent; color: var(--muted); padding: 8px 14px; border-radius: 6px; font-weight: 600; font-size: 12.5px; cursor: pointer; }}
.seg-btn.active {{ background: var(--surface); color: var(--ink); border-color: var(--accent2); }}
.show-body {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 18px; border-top: 1px solid var(--border); padding-top: 22px; }}
.tier-title {{ margin: 0; font-family: var(--font-display); font-size: 22px; font-weight: 700; color: var(--ink); }}
.tier-price-box {{ display: flex; align-items: center; gap: 16px; }}
.tier-price {{ font-family: var(--font-mono); font-size: 16px; font-weight: 500; color: var(--accent2); letter-spacing: 0.06em; text-transform: uppercase; }}
.cta-band {{
  position: relative; text-align: center;
  background: linear-gradient(180deg, var(--surface) 0%, #070A08 100%);
  border: 1px solid var(--border); border-radius: 14px; padding: clamp(40px, 6vw, 68px) 28px;
}}
.cta-band p {{ color: var(--muted); margin: 12px auto 24px; max-width: 56ch; }}
.footer {{ max-width: 1180px; margin: 0 auto; padding: 36px clamp(20px, 4vw, 40px) 44px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 28px; font-size: 13px; color: var(--muted); }}
.footer-grid {{ display: grid; grid-template-columns: minmax(220px, 1.4fr) repeat(2, minmax(140px, 1fr)); gap: 28px; }}
.footer-col {{ display: flex; flex-direction: column; gap: 9px; }}
.footer-col h3 {{ margin: 0 0 4px; font-family: var(--font-display); font-size: 13px; letter-spacing: 0.08em; text-transform: uppercase; color: var(--ink); }}
.footer-col a {{ color: var(--muted); text-decoration: none; font-size: 13.5px; }}
.footer-col a:hover {{ color: var(--ink); }}
.footer-note {{ margin: 8px 0 0; max-width: 34ch; line-height: 1.55; color: var(--muted); }}
.footer-base {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 10px; border-top: 1px solid var(--border); padding-top: 18px; font-size: 12.5px; }}
.skip-link {{ position: absolute; left: -9999px; top: 8px; z-index: 9999; background: var(--accent); color: #05110A; padding: 8px 14px; border-radius: 6px; font-weight: 700; text-decoration: none; }}
.skip-link:focus {{ left: 12px; }}
.sr-only {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); border: 0; }}
.nav-toggle {{ display: none; border: 1px solid var(--border); background: rgba(17,24,21,0.7); color: var(--ink); border-radius: 6px; padding: 6px 10px; font-size: 18px; cursor: pointer; }}
.nav-links a.is-active {{ color: var(--ink); border-bottom: 1px solid var(--accent2); padding-bottom: 2px; }}
.specs-strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 18px; border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); padding: 26px 0; }}
.spec-item {{ display: flex; flex-direction: column; gap: 4px; }}
.spec-val {{ font-family: var(--font-display); font-size: clamp(20px, 2.5vw, 26px); font-weight: 700; color: var(--ink); }}
.spec-lbl {{ font-size: 12.5px; color: var(--muted); letter-spacing: 0.02em; }}
.faq-section {{ display: flex; flex-direction: column; gap: 22px; }}
.faq-list {{ display: flex; flex-direction: column; gap: 10px; }}
.faq-item {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px 20px; }}
.faq-item summary {{ font-family: var(--font-display); font-size: 16px; font-weight: 600; color: var(--ink); cursor: pointer; }}
.faq-item p {{ margin: 10px 0 0; color: var(--muted); font-size: 14.5px; line-height: 1.6; }}
.updates-form {{ display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; max-width: 480px; margin: 0 auto; }}
.updates-input {{ flex: 1 1 240px; min-width: 200px; padding: 11px 14px; border-radius: 6px; border: 1px solid var(--border); background: var(--bg); color: var(--ink); font-size: 14px; }}
.form-status {{ min-height: 20px; margin: 12px 0 0; font-size: 12.5px; color: var(--accent2); }}
.reveal {{ opacity: 0; transform: translateY(18px); transition: opacity 0.6s ease, transform 0.6s cubic-bezier(0.22, 1, 0.36, 1); }}
.reveal.in {{ opacity: 1; transform: translateY(0); }}
@media (max-width: 820px) {{
  .cine-hero {{ min-height: 92svh; }}
  .nav-toggle {{ display: inline-flex; align-items: center; justify-content: center; }}
  .nav-links {{ display: none; position: fixed; top: 64px; right: 16px; left: 16px; flex-direction: column; align-items: stretch; gap: 12px; padding: 18px; border-radius: 12px; background: rgba(10,14,12,0.96); border: 1px solid var(--border); backdrop-filter: blur(12px); }}
  .nav-links.nav-open {{ display: flex; }}
  .footer-grid {{ grid-template-columns: 1fr; }}
  .scene-hud-chip {{ left: 20px; right: auto; bottom: 16px; }}
}}
@media (prefers-reduced-motion: reduce) {{
  .hero-bg-img {{ animation: none; }}
  .reveal {{ opacity: 1; transform: none; transition: none; }}
  .btn, .card, .media-card, .model-btn {{ transition: none; }}
}}
"""


def _fallback_html(brief: dict[str, Any], skills: list[str] | None = None) -> str:
    if _is_cinematic_skill_set(skills, str(brief.get("hero_title", "")) + " " + str(brief.get("brand", ""))):
        return _fallback_cinematic_html(brief, skills)
    brand = _html.escape(str(brief.get("brand", "Skyfall")))
    disp = str((brief.get("fonts") or {}).get("display", "Space Grotesk")).replace(" ", "+")
    body = str((brief.get("fonts") or {}).get("body", "Inter")).replace(" ", "+")
    is_sf = _is_skyfall_prompt(brand + " " + str(brief.get("hero_title", "")))
    meta_desc = _html.escape(str(brief.get("hero_sub", brief.get("hero_title", brand)))[:155])
    eyebrow = _html.escape(_short_eyebrow(brief, skills, brand + " " + str(brief.get("hero_title", ""))))
    cards = "\n".join(
        f'      <article class="card reveal"><span class="idx">0{i+1}</span><h3>{_html.escape(str(s.get("title", "Feature")))}</h3><p>{_html.escape(str(s.get("detail", "")))}</p></article>'
        for i, s in enumerate((brief.get("sections") or [])[:4])
    )
    visual_svg = _skyfall_orb_svg() if is_sf else (
        '<svg class="orb-art" viewBox="0 0 360 280" width="360" height="280" role="img" aria-label="Abstract product geometry">'
        '<rect x="34" y="28" width="292" height="224" rx="22" fill="none" stroke="var(--accent)" stroke-opacity="0.55" stroke-width="2"/>'
        '<circle cx="136" cy="126" r="56" fill="none" stroke="var(--accent2)" stroke-width="2.5"/>'
        '<circle cx="212" cy="154" r="72" fill="none" stroke="var(--accent)" stroke-width="2" stroke-dasharray="7 7"/>'
        '<path d="M72 204 Q146 116 208 168 T298 92" fill="none" stroke="var(--accent)" stroke-width="3.2" stroke-linecap="round"/>'
        '</svg>'
    )
    install_block = (
        '<div class="cmd-wrap"><code id="install-cmd" class="cmd">irm https://raw.githubusercontent.com/SaiSankeerth-dev/Skyfall/main/install.ps1 | iex</code>'
        '<button id="copy-cmd" class="btn sm">Copy</button></div>'
        if is_sf else ""
    )
    bench_html = (
        '    <section id="benchmarks" class="bench-band reveal" aria-label="Measured local latency">\n'
        '      <div class="stat"><span class="stat-val">0.35 ms</span><span class="stat-lbl">Privacy Shield frame scan</span></div>\n'
        '      <div class="stat"><span class="stat-val">25.8 ms</span><span class="stat-lbl">Warm WinRT OCR (85× faster)</span></div>\n'
        '      <div class="stat"><span class="stat-val">0.011 ms</span><span class="stat-lbl">Cached CDP port probe</span></div>\n'
        '      <div class="stat"><span class="stat-val">88</span><span class="stat-lbl">Non-blocking desktop tools</span></div>\n'
        '    </section>\n'
        if is_sf else ""
    )
    page_title = f"{brand} — Local-First Desktop AI" if is_sf else f"{brand} — {_html.escape(str(brief.get('hero_title', brand))[:48])}"
    secs = list(brief.get("sections") or [])
    t1_raw = str(secs[0].get("title", "Overview")) if len(secs) > 0 else "Overview"
    t2_raw = str(secs[1].get("title", "Details")) if len(secs) > 1 else "Details"
    t3_raw = str(secs[2].get("title", "Experience")) if len(secs) > 2 else "Experience"
    t1 = _html.escape(t1_raw)
    t1_tab = _html.escape(_trim_words(t1_raw, 22).rstrip("…& "))
    t2_tab = _html.escape(_trim_words(t2_raw, 22).rstrip("…& "))
    t3_tab = _html.escape(_trim_words(t3_raw, 22).rstrip("…& "))
    d1 = _html.escape(str(secs[0].get("detail", brief.get("hero_sub", "")))) if len(secs) > 0 else _html.escape(str(brief.get("hero_sub", "")))
    if is_sf:
        tabs_html = (
            '          <button class="seg-btn active" data-tier="mode-1" role="tab" aria-selected="true">Voice + Vision</button>\n'
            '          <button class="seg-btn" data-tier="mode-2" role="tab" aria-selected="false">Cursor Swarm</button>\n'
            '          <button class="seg-btn" data-tier="mode-3" role="tab" aria-selected="false">Privacy Shield</button>'
        )
        show_heading = "Explore Architecture Modes"
        init_title = "Real-time Gemini Live + Local Desktop Control"
        init_desc = "Speaks naturally with live floating captions, executes 88 non-blocking tools, and hides from Alt+Tab and Zoom shares."
        init_metric = "88 Tools"
        cta_band_html = (
            f'      <h2>Ready to run {brand} on Windows?</h2>\n'
            '      <p>Open-source, local-first, BYO Gemini or offline Ollama — zero lock-in and Double-Esc always stops everything.</p>\n'
            '      <a href="https://github.com/SaiSankeerth-dev/Skyfall" target="_blank" rel="noreferrer" class="btn">View on GitHub</a>'
        )
    else:
        tabs_html = (
            f'          <button class="seg-btn active" data-tier="mode-1" role="tab" aria-selected="true">{t1_tab}</button>\n'
            f'          <button class="seg-btn" data-tier="mode-2" role="tab" aria-selected="false">{t2_tab}</button>\n'
            f'          <button class="seg-btn" data-tier="mode-3" role="tab" aria-selected="false">{t3_tab}</button>'
        )
        show_heading = f"Explore {brand}"
        init_title = t1
        init_desc = d1
        init_metric = "Scene 01"
        cta_lbl = _html.escape(str(brief.get("cta_primary", "Learn More")))
        cta_band_html = (
            f'      <h2>Experience {brand}</h2>\n'
            f'      <p>{_html.escape(str(brief.get("hero_sub", ""))[:180])}</p>\n'
            f'      <a href="#top" class="btn">{cta_lbl}</a>'
        )
    faq_html, form_html, footer_html = _production_sections_html(brief, is_cine=False)
    bg_hex = _html.escape(str((brief.get("colors") or {}).get("bg") or "#F7F6F2"))
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="description" content="{meta_desc}" />
  <meta name="theme-color" content="{bg_hex}" />
  <meta property="og:type" content="website" />
  <meta property="og:title" content="{page_title}" />
  <meta property="og:description" content="{meta_desc}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{page_title}" />
  <meta name="twitter:description" content="{meta_desc}" />
  <title>{page_title}</title>
  <link rel="icon" type="image/svg+xml" href="assets/favicon.svg" />
  <link rel="manifest" href="manifest.webmanifest" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link href="https://fonts.googleapis.com/css2?family={disp}:wght@600;700;800&family={body}:wght@400;500;600&display=swap" rel="stylesheet" />
  <link rel="stylesheet" href="styles.css" />
  <noscript><style>.reveal{{opacity:1!important;transform:none!important;}}</style></noscript>
</head>
<body>
  <a class="skip-link" href="#top">Skip to content</a>
  <header class="nav">
    <a class="brand" href="#top"><span class="mark" aria-hidden="true"></span>{brand}</a>
    <button type="button" id="nav-toggle" class="nav-toggle" aria-label="Toggle navigation" aria-expanded="false" aria-controls="primary-nav">☰</button>
    <nav id="primary-nav" class="nav-links" aria-label="Primary">
      <a href="#work">Highlights</a>
      <a href="#interactive">Explore</a>
      <a href="#faq">FAQ</a>
      <a href="#contact" class="btn sm">{_html.escape(str(brief.get("cta_primary", "Explore")))}</a>
    </nav>
  </header>
  <main id="top" class="container">
    <section class="hero reveal">
      <div class="hero-copy">
        <p class="eyebrow">{eyebrow}</p>
        <h1>{_html.escape(str(brief.get("hero_title", brand)))}</h1>
        <p class="lead">{_html.escape(str(brief.get("hero_sub", "")))}</p>
        <div class="cta-row">
          <a href="#contact" class="btn">{_html.escape(str(brief.get("cta_primary", "Explore")))}</a>
          <a href="#interactive" class="btn ghost">{_html.escape(str(brief.get("cta_secondary", "Details")))}</a>
        </div>
        {install_block}
        <p id="toast-msg" class="toast-msg" role="status"></p>
      </div>
      <div class="hero-visual">{visual_svg}</div>
    </section>
{bench_html}    <section id="work" class="grid" aria-label="Highlights">
{cards}
    </section>
    <section id="interactive" class="showcase reveal">
      <div class="show-hdr">
        <h2>{show_heading}</h2>
        <div class="seg" role="tablist" aria-label="Interactive sections">
{tabs_html}
        </div>
      </div>
      <div class="show-body">
        <div>
          <p id="tier-title" class="tier-title">{init_title}</p>
          <p id="tier-desc" class="lead-sm">{init_desc}</p>
        </div>
        <div class="tier-price-box">
          <span id="tier-price" class="tier-price">{init_metric}</span>
          <button id="tier-cta" class="btn sm">Inspect</button>
        </div>
      </div>
    </section>
{faq_html}    <section id="contact" class="cta-band reveal">
{cta_band_html}
{form_html}    </section>
  </main>
{footer_html}
  <script src="app.js"></script>
</body>
</html>
"""


def _fallback_css(brief: dict[str, Any], skills: list[str] | None = None) -> str:
    if _is_cinematic_skill_set(skills, str(brief.get("hero_title", "")) + " " + str(brief.get("brand", ""))):
        return _fallback_cinematic_css(brief)
    c = brief.get("colors") or {}
    f = brief.get("fonts") or {}
    return f""":root {{
  --bg: {c.get("bg", "#060A12")};
  --surface: {c.get("surface", "#0E1626")};
  --ink: {c.get("ink", "#F8FAFC")};
  --muted: {c.get("muted", "#94A3B8")};
  --accent: {c.get("accent", "#00E5FF")};
  --accent2: {c.get("accent2", "#4F8CFF")};
  --border: {c.get("border", "rgba(148,163,184,0.18)")};
  --font-display: "{f.get("display", "Space Grotesk")}", "Segoe UI", system-ui, sans-serif;
  --font-body: "{f.get("body", "Inter")}", "Segoe UI", system-ui, sans-serif;
}}
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0;
  font-family: var(--font-body);
  background:
    radial-gradient(circle at 14% 8%, color-mix(in srgb, var(--accent) 18%, transparent) 0%, transparent 42%),
    radial-gradient(circle at 86% 18%, color-mix(in srgb, var(--accent2) 16%, transparent) 0%, transparent 45%),
    var(--bg);
  color: var(--ink);
  line-height: 1.55;
  min-height: 100vh;
}}
.nav {{
  max-width: 1120px; margin: 0 auto; padding: 20px 26px;
  display: flex; align-items: center; justify-content: space-between;
  border-bottom: 1px solid var(--border);
}}
.brand {{ display: flex; align-items: center; gap: 10px; font-family: var(--font-display); font-weight: 700; font-size: 18px; color: var(--ink); text-decoration: none; letter-spacing: -0.02em; }}
.mark {{ width: 14px; height: 14px; border-radius: 3px; background: var(--accent); }}
.nav-links {{ display: flex; align-items: center; gap: 22px; font-size: 14px; }}
.nav-links a {{ color: var(--muted); text-decoration: none; font-weight: 500; }}
.nav-links a:hover {{ color: var(--ink); }}
.container {{ max-width: 1120px; margin: 0 auto; padding: 36px 26px 80px; display: flex; flex-direction: column; gap: 36px; }}
.hero {{
  display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(260px, 0.75fr); align-items: center; gap: 36px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: clamp(28px, 4.5vw, 52px);
}}
.hero-visual {{ display: flex; align-items: center; justify-content: center; }}
.orb-art {{ max-width: 100%; height: auto; }}
.eyebrow {{ margin: 0 0 12px; font-size: 12px; font-weight: 600; letter-spacing: 0.08em; text-transform: uppercase; color: var(--accent); }}
h1 {{ margin: 0 0 16px; font-family: var(--font-display); font-size: clamp(32px, 4.4vw, 52px); line-height: 1.07; letter-spacing: -0.03em; max-width: 18ch; color: var(--ink); }}
h2 {{ margin: 0; font-family: var(--font-display); font-size: clamp(22px, 2.8vw, 30px); letter-spacing: -0.02em; color: var(--ink); }}
.lead {{ margin: 0 0 24px; font-size: clamp(15.5px, 1.8vw, 18px); color: var(--muted); max-width: 56ch; line-height: 1.6; }}
.lead-sm {{ margin: 6px 0 0; color: var(--muted); font-size: 15px; max-width: 60ch; line-height: 1.6; }}
.cta-row {{ display: flex; flex-wrap: wrap; gap: 12px; }}
.btn {{
  display: inline-flex; align-items: center; justify-content: center;
  border: 1px solid var(--accent); background: var(--accent); color: #FFFFFF;
  padding: 11px 20px; border-radius: 8px; font-weight: 600; font-size: 14px;
  text-decoration: none; cursor: pointer;
  transition: transform 0.16s ease, opacity 0.16s ease;
}}
.btn:hover {{ transform: translateY(-1px); opacity: 0.92; }}
.btn.sm {{ padding: 7px 13px; font-size: 13px; }}
.btn.ghost {{ background: transparent; color: var(--ink); border-color: var(--border); }}
.cmd-wrap {{
  margin-top: 18px; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px;
}}
.cmd {{ font-family: "Cascadia Code", "Consolas", monospace; font-size: 12px; color: var(--ink); overflow-x: auto; white-space: nowrap; }}
.bench-band {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 20px;
  border-top: 1px solid var(--border); border-bottom: 1px solid var(--border); padding: 24px 0;
}}
.stat {{ display: flex; flex-direction: column; gap: 4px; }}
.stat-val {{ font-family: var(--font-display); font-size: clamp(24px, 3vw, 34px); font-weight: 700; color: var(--ink); letter-spacing: -0.025em; }}
.stat-lbl {{ font-size: 13px; color: var(--muted); }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(235px, 1fr)); gap: 16px; }}
.card {{
  background: var(--surface);
  border: 1px solid var(--border); border-radius: 12px; padding: 24px;
  transition: border-color 0.18s ease, transform 0.18s ease;
}}
.card:hover {{ transform: translateY(-2px); border-color: var(--ink); }}
.idx {{ font-family: "Cascadia Code", "Consolas", monospace; font-size: 12px; font-weight: 600; color: var(--accent); }}
.card h3 {{ margin: 10px 0 8px; font-family: var(--font-display); font-size: 19px; color: var(--ink); }}
.card p {{ margin: 0; color: var(--muted); font-size: 14.5px; line-height: 1.55; }}
.showcase {{
  background: var(--surface);
  border: 1px solid var(--border); border-radius: 12px; padding: 28px 32px;
}}
.show-hdr {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 18px; }}
.seg {{ display: flex; gap: 4px; background: var(--bg); padding: 4px; border-radius: 8px; border: 1px solid var(--border); }}
.seg-btn {{ border: none; background: transparent; color: var(--muted); padding: 7px 14px; border-radius: 6px; font-weight: 600; font-size: 13px; cursor: pointer; }}
.seg-btn.active {{ background: var(--surface); color: var(--ink); border: 1px solid var(--border); }}
.show-body {{ display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 16px; border-top: 1px solid var(--border); padding-top: 18px; }}
.tier-title {{ margin: 0; font-family: var(--font-display); font-size: 20px; font-weight: 700; color: var(--ink); }}
.tier-price-box {{ display: flex; align-items: center; gap: 14px; }}
.tier-price {{ font-family: var(--font-display); font-size: 28px; font-weight: 700; color: var(--accent); letter-spacing: -0.02em; }}
.toast-msg {{ min-height: 20px; margin: 12px 0 0; font-size: 13px; color: var(--accent2); font-weight: 500; }}
.cta-band {{
  background: var(--ink); color: #FAF9F7;
  border-radius: 14px; padding: 44px 32px; text-align: center;
}}
.cta-band h2 {{ color: #FAF9F7; }}
.cta-band p {{ color: rgba(250, 249, 247, 0.78); margin: 10px auto 22px; max-width: 58ch; }}
.cta-band .btn {{ background: #FAF9F7; color: var(--ink); border-color: #FAF9F7; }}
.footer {{ max-width: 1120px; margin: 0 auto; padding: 28px 26px 40px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 22px; font-size: 13px; color: var(--muted); }}
.footer-grid {{ display: grid; grid-template-columns: minmax(220px, 1.4fr) repeat(2, minmax(140px, 1fr)); gap: 24px; }}
.footer-col {{ display: flex; flex-direction: column; gap: 8px; }}
.footer-col h3 {{ margin: 0 0 4px; font-family: var(--font-display); font-size: 13px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--ink); }}
.footer-col a {{ color: var(--muted); text-decoration: none; font-size: 13.5px; }}
.footer-col a:hover {{ color: var(--ink); }}
.footer-note {{ margin: 6px 0 0; max-width: 34ch; line-height: 1.5; }}
.footer-base {{ display: flex; justify-content: space-between; flex-wrap: wrap; gap: 10px; border-top: 1px solid var(--border); padding-top: 16px; font-size: 12.5px; }}
.skip-link {{ position: absolute; left: -9999px; top: 8px; z-index: 9999; background: var(--accent); color: #FFFFFF; padding: 8px 14px; border-radius: 6px; font-weight: 700; text-decoration: none; }}
.skip-link:focus {{ left: 12px; }}
.sr-only {{ position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); border: 0; }}
.nav-toggle {{ display: none; border: 1px solid var(--border); background: var(--surface); color: var(--ink); border-radius: 6px; padding: 6px 10px; font-size: 18px; cursor: pointer; }}
.nav-links a.is-active {{ color: var(--ink); border-bottom: 1px solid var(--accent); padding-bottom: 2px; }}
.faq-section {{ display: flex; flex-direction: column; gap: 16px; }}
.faq-list {{ display: flex; flex-direction: column; gap: 10px; }}
.faq-item {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 14px 18px; }}
.faq-item summary {{ font-family: var(--font-display); font-size: 16px; font-weight: 600; color: var(--ink); cursor: pointer; }}
.faq-item p {{ margin: 8px 0 0; color: var(--muted); font-size: 14.5px; line-height: 1.55; }}
.updates-form {{ display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; max-width: 480px; margin: 18px auto 0; }}
.updates-input {{ flex: 1 1 240px; min-width: 200px; padding: 10px 14px; border-radius: 6px; border: 1px solid rgba(255,255,255,0.28); background: rgba(255,255,255,0.1); color: #FAF9F7; font-size: 14px; }}
.form-status {{ min-height: 20px; margin: 10px 0 0; font-size: 12.5px; opacity: 0.86; }}
.reveal {{ opacity: 0; transform: translateY(16px); transition: opacity 0.55s ease, transform 0.55s cubic-bezier(0.22,1,0.36,1); }}
.reveal.in {{ opacity: 1; transform: translateY(0); }}
@media (max-width: 820px) {{
  .hero {{ grid-template-columns: 1fr; }}
  .nav-toggle {{ display: inline-flex; }}
  .nav-links {{ display: none; position: fixed; top: 64px; right: 16px; left: 16px; flex-direction: column; align-items: stretch; gap: 12px; padding: 16px; border-radius: 12px; background: var(--surface); border: 1px solid var(--border); z-index: 60; }}
  .nav-links.nav-open {{ display: flex; }}
  .footer-grid {{ grid-template-columns: 1fr; }}
}}
@media (prefers-reduced-motion: reduce) {{
  .reveal {{ opacity: 1; transform: none; transition: none; }}
  .btn, .card {{ transition: none; }}
}}
"""


def _fallback_js(brief: dict[str, Any] | None = None) -> str:
    if brief and not _is_skyfall_prompt(str(brief.get("brand", "")) + " " + str(brief.get("hero_title", ""))):
        modes = _domain_modes_from_brief(brief)
    else:
        modes = {
            "mode-1": {
                "title": "Real-time Gemini Live + Local Desktop Control",
                "desc": "Speaks naturally with live floating captions, executes 88 non-blocking tools, and hides from Alt+Tab and Zoom shares.",
                "metric": "88 Tools",
            },
            "mode-2": {
                "title": "Multi-Cursor Parallel Swarm & Site Studio",
                "desc": "Runs up to 4 concurrent specialist workers across DOM highlights, Downloads scans, schedules, and code builds.",
                "metric": "4 Workers",
            },
            "mode-3": {
                "title": "0.35 ms Privacy Shield + Double-Esc Kill Switch",
                "desc": "Blocks cloud frames and OCR when password managers, .env files, or 2FA tabs appear. Double-Esc halts everything instantly.",
                "metric": "0.35 ms",
            },
        }
    modes_json = json.dumps(modes, indent=2)
    return f"""const MODES = {modes_json};
const toast = document.getElementById("toast-msg");
const btns = document.querySelectorAll(".seg-btn");
let activeMode = "mode-1";
btns.forEach((b) => {{
  b.addEventListener("click", () => {{
    activeMode = b.dataset.tier || "mode-1";
    btns.forEach((x) => {{
      const on = x === b;
      x.classList.toggle("active", on);
      x.setAttribute("aria-selected", on ? "true" : "false");
    }});
    const m = MODES[activeMode] || MODES["mode-1"];
    if (m) {{
      const tEl = document.getElementById("tier-title");
      const dEl = document.getElementById("tier-desc");
      const pEl = document.getElementById("tier-price");
      if (tEl) tEl.textContent = m.title;
      if (dEl) dEl.textContent = m.desc;
      if (pEl) pEl.textContent = m.metric;
    }}
  }});
}});
const copyBtn = document.getElementById("copy-cmd");
const cmdEl = document.getElementById("install-cmd");
if (copyBtn && cmdEl) {{
  copyBtn.addEventListener("click", async () => {{
    try {{
      await navigator.clipboard.writeText(cmdEl.textContent.trim());
      if (toast) toast.textContent = "Copied Windows installer command to clipboard.";
    }} catch (_) {{
      if (toast) toast.textContent = "Select the command above and press Ctrl+C.";
    }}
  }});
}}
const checkBtn = document.getElementById("tier-cta");
if (checkBtn) {{
  checkBtn.addEventListener("click", () => {{
    const m = MODES[activeMode] || MODES["mode-1"];
    if (toast && m) toast.textContent = `Selected: ${{m.title}} (${{m.metric}}).`;
  }});
}}
const io = new IntersectionObserver((entries) => {{
  entries.forEach((e) => {{
    if (e.isIntersecting) {{
      e.target.classList.add("in");
      io.unobserve(e.target);
    }}
  }});
}}, {{ threshold: 0.12 }});
document.querySelectorAll(".reveal").forEach((el) => io.observe(el));
"""


DOM_CONTRACT = (
    "Shared DOM/CSS/JS Contract (ALL 3 parallel specialists MUST use these exact semantic classes & IDs — "
    "NO Tailwind utility classes like max-w-7xl, grid-cols-, bg-[#...], text-[#...], lg:col-span-, and NO inline onclick= handlers):\n"
    "- Header: <header class=\"nav\"> with <a class=\"brand\"> (<span class=\"mark\">) and <nav class=\"nav-links\"> (<a class=\"btn sm\">)\n"
    "- Main: <main id=\"top\" class=\"container\">\n"
    "- Hero: <section class=\"hero reveal\"> with <div class=\"hero-copy\"> (<p class=\"eyebrow\">, <h1>, <p class=\"lead\">, "
    "<div class=\"cta-row\"> with .btn and .btn.ghost, optional <div class=\"cmd-wrap\"><code id=\"install-cmd\" class=\"cmd\">...</code>"
    "<button id=\"copy-cmd\" class=\"btn sm\">Copy</button></div>, <p id=\"toast-msg\" class=\"toast-msg\" role=\"status\"></p>) "
    "and <div class=\"hero-visual\"> containing custom inline <svg class=\"orb-art\" viewBox=\"0 0 360 320\">\n"
    "- Stats strip: <section id=\"benchmarks\" class=\"bench-band reveal\"> with 4 <div class=\"stat\"><span class=\"stat-val\">...</span><span class=\"stat-lbl\">...</span></div>\n"
    "- Features grid: <section id=\"work\" class=\"grid\"> with 4 <article class=\"card reveal\"><span class=\"idx\">01</span><h3>...</h3><p>...</p></article>\n"
    "- Interactive widget: <section id=\"interactive\" class=\"showcase reveal\"> with <div class=\"show-hdr\">, <h2>, "
    "<div class=\"seg\" role=\"tablist\"> containing 3 <button class=\"seg-btn\" data-tier=\"mode-1|mode-2|mode-3\" role=\"tab\"> (MUST use exact keys mode-1, mode-2, mode-3), "
    "<div class=\"show-body\"> with #tier-title (.tier-title), #tier-desc (.lead-sm), .tier-price-box, #tier-price (.tier-price), #tier-cta (.btn.sm)\n"
    "- CTA band: <section id=\"contact\" class=\"cta-band reveal\"> with <h2>, <p>, <a class=\"btn\">\n"
    "- Footer: <footer class=\"footer\">"
)

_TAILWIND_LEAK_RE = re.compile(r"\b(?:bg-\[#|text-\[#|border-\[#|max-w-7xl|lg:col-span-|md:grid-cols-|sm:px-6|antialiased)\b")
_INLINE_ONCLICK_RE = re.compile(r'\bonclick\s*=\s*["\']([A-Za-z_][A-Za-z0-9_]*)\s*\(', re.I)


def _dom_contract_for(skills: list[str] | None, prompt: str = "", brief: dict[str, Any] | None = None) -> str:
    tabs_note = ""
    if brief and not _is_skyfall_prompt(prompt):
        modes = _domain_modes_from_brief(brief)
        tabs_note = (
            f" EXACT tab button labels MUST match: mode-1=\"{modes['mode-1']['title'][:22]}\", "
            f"mode-2=\"{modes['mode-2']['title'][:22]}\", mode-3=\"{modes['mode-3']['title'][:22]}\"."
        )
    if _is_cinematic_skill_set(skills, prompt):
        return (
            "Cinematic / 3D / Image DOM Contract (NO Tailwind utility classes, NO inline onclick= handlers, NO truncated aesthetic prose in .eyebrow, NO href=\"/\" — use href=\"#top\"):\n"
            "- Header: <header class=\"nav cine-nav\"> with <a href=\"#top\" class=\"brand\"> and <nav class=\"nav-links\"> (<a href=\"#contact\" class=\"btn sm\">)\n"
            "- Full-bleed Hero: <section id=\"top\" class=\"hero cine-hero\"> containing <img src=\"assets/hero.png\" class=\"hero-bg-img\" alt=\"...\">, "
            "<div class=\"hero-scrim\"></div>, <canvas id=\"scene-3d\" class=\"scene-canvas\"></canvas>, "
            "<div class=\"scene-hud-chip\"><span class=\"hud-dot\"></span><span id=\"scene-hud\"></span></div>, "
            "and <div class=\"cine-hero-inner\"><div class=\"hero-copy\"> (.eyebrow short 3-5 words, <h1>, .lead, .cta-row with <a href=\"#gallery\" class=\"btn\"> and <a href=\"#interactive\" class=\"btn ghost\"> — use links, NOT dead buttons, .model-bar with buttons [data-model=tesseract|orbital|crystal], #scene-mode-label, #toast-msg)</div></div>\n"
            "- Main: <main class=\"container\"> with <section id=\"work\" class=\"grid-section\"><div class=\"grid\"> (4 <article class=\"card reveal\">), "
            "<section id=\"gallery\" class=\"gallery-section reveal\"><div class=\"gallery-grid\"> with 2 <figure class=\"media-card\"><img src=\"assets/scene-1.png|assets/scene-2.png\" class=\"gallery-img\" data-lightbox=\"1\" loading=\"lazy\" alt=\"...\"><figcaption>...</figcaption></figure>, "
            "<section id=\"interactive\" class=\"showcase reveal\"><div class=\"show-hdr\"><h2>...</h2><div class=\"seg\" role=\"tablist\">"
            " (3 <button type=\"button\" class=\"seg-btn\" data-tier=\"mode-1|mode-2|mode-3\" role=\"tab\">)</div></div>"
            "<div class=\"show-body\"><div><p id=\"tier-title\" class=\"tier-title\">...</p><p id=\"tier-desc\" class=\"lead-sm\">...</p></div>"
            "<div class=\"tier-price-box\"><span id=\"tier-price\" class=\"tier-price\">...</span><button type=\"button\" id=\"tier-cta\" class=\"btn sm\">Inspect</button></div></div></section>, "
            "<section id=\"contact\" class=\"cta-band reveal\">, and <footer class=\"footer\">. "
            "Scroll reveal class MUST be `.reveal` -> `.reveal.in` (NEVER `.reveal.active`)."
            + tabs_note
        )
    return DOM_CONTRACT + tabs_note


def build_html_expert(brief: dict[str, Any], prompt: str, *, api_key: str | None = None, skills: list[str] | None = None) -> tuple[str, str]:
    active_skills = skills if skills is not None else detect_web_skills(prompt)
    is_cine = _is_cinematic_skill_set(active_skills, prompt)
    inst = format_instruction_block(prompt)
    skills_block = format_skills_directive(prompt, active_skills)
    contract = _dom_contract_for(active_skills, prompt, brief)
    visual_rule = (
        "MUST include <img src=\"assets/hero.png\" class=\"hero-bg-img\">, <canvas id=\"scene-3d\" class=\"scene-canvas\">, "
        "gallery images assets/scene-1.png and assets/scene-2.png with class=\"gallery-img\", and [data-model] buttons — NEVER draw a tiny 4-line placeholder SVG instead of images/3D!"
        if is_cine else
        "Include a clean architectural/editorial inline <svg class=\"orb-art\" viewBox=\"0 0 360 320\"> diagram matching the domain."
    )
    llm_prompt = (
        "You are an expert Frontend Architect building a calm, authentic, human-crafted website (NOT generic AI slop).\n"
        f"{inst}\n"
        f"{skills_block}\n"
        f"Brief: {redact_secrets(prompt)[:420]}\n"
        f"Design tokens JSON: {json.dumps(brief, ensure_ascii=False)[:2000]}\n"
        f"{contract}\n"
        f"Visual requirement: {visual_rule}\n"
        "Output ONLY complete raw semantic HTML5 for index.html (no markdown fences, no commentary). "
        "Include <meta name=\"description\">, viewport meta, Google Fonts matching brief.fonts, link styles.css and script app.js. "
        "Keep .eyebrow to 2–5 crisp words (NEVER paste raw aesthetic descriptions). "
        "Write plain, factual copy; NEVER invent version numbers, ARM64 support, 'Military-Grade', 'Unrivaled', 'Elevate your', or 'memory wipe'. "
        "NO Tailwind classes, NO inline onclick attributes, and zero secrets."
    )
    raw, meta = _call_planner(llm_prompt, api_key=api_key, timeout_ms=35000)
    cleaned = _strip_fences(raw or "")
    low = cleaned.lower()
    raw_aes = str(brief.get("aesthetic") or "").strip().lower()
    eyebrow_leaked = len(raw_aes) >= 48 and raw_aes[:42] in low
    skyfall_leaked = (not _is_skyfall_prompt(prompt)) and any(x in low for x in ("local-first desktop ai", "saisankeerth-dev/skyfall", "voice + vision"))
    has_visual = (
        ("<canvas" in low and "scene-3d" in low and "assets/hero.png" in low)
        if is_cine else ("<svg" in low)
    )
    if is_cine and "three_d" in active_skills:
        has_visual = has_visual and ("data-model=" in low)
    if is_cine and "images" in active_skills:
        has_visual = has_visual and ("assets/scene-1.png" in low)
    if (
        cleaned
        and "<html" in low
        and "<main" in low
        and "<h1" in low
        and has_visual
        and "styles.css" in cleaned
        and "app.js" in cleaned
        and "seg-btn" in low
        and 'href="/"' not in low
        and "atelier north" not in low
        and not eyebrow_leaked
        and not skyfall_leaked
        and not _TAILWIND_LEAK_RE.search(cleaned)
        and not _INLINE_ONCLICK_RE.search(cleaned)
    ):
        return cleaned, meta
    reason = meta if not raw else "html_contract_failed"
    return _fallback_html(brief, skills=active_skills), f"offline_fallback ({reason[:90]})"


def build_css_expert(brief: dict[str, Any], prompt: str, *, api_key: str | None = None, skills: list[str] | None = None) -> tuple[str, str]:
    active_skills = skills if skills is not None else detect_web_skills(prompt)
    is_cine = _is_cinematic_skill_set(active_skills, prompt)
    inst = format_instruction_block(prompt)
    skills_block = format_skills_directive(prompt, active_skills)
    contract = _dom_contract_for(active_skills, prompt, brief)
    req_selectors = (
        (":root", ".nav", ".cine-hero", ".hero-bg-img", ".scene-canvas", ".card", ".gallery-grid", ".media-card", ".btn", ".seg-btn", ".showcase", ".show-hdr", ".seg", ".show-body", ".cta-band", ".reveal.in", "prefers-reduced-motion")
        if is_cine else
        (":root", ".nav", ".hero", ".card", ".btn", ".seg-btn", ".bench-band", ".showcase", ".cta-band", ".reveal.in", "prefers-reduced-motion")
    )
    llm_prompt = (
        "You are a principal UI Designer crafting crisp, human-looking CSS (avoid generic AI dark-neon glow templates).\n"
        f"{inst}\n"
        f"{skills_block}\n"
        f"Brief: {redact_secrets(prompt)[:420]}\n"
        f"Design tokens JSON: {json.dumps(brief, ensure_ascii=False)[:2000]}\n"
        f"{contract}\n"
        "Output ONLY raw CSS for styles.css (no markdown fences, no commentary). "
        f"Style EVERY selector including: {', '.join(req_selectors)}. "
        "CRITICAL: Use `.reveal.in` (NOT `.reveal.active`) for IntersectionObserver visible state, "
        "and keep `.cine-hero-inner { pointer-events: none; }` with `.hero-copy { pointer-events: auto; }` so dragging the 3D canvas works across the whole hero. "
        "Use :root custom properties matching brief.colors and brief.fonts, fluid clamp() typography, "
        "crisp hairline borders, disciplined matte surfaces (NO neon cyan glow shadows, NO gradient h1 text, NO monospace body font), "
        "high-contrast readable buttons, responsive @media (max-width: 820px), and @media (prefers-reduced-motion: reduce)."
    )
    raw, meta = _call_planner(llm_prompt, api_key=api_key, timeout_ms=35000)
    cleaned = _strip_fences(raw or "")
    low = cleaned.lower()
    if cleaned and "{" in cleaned and "}" in cleaned and all(sel in low for sel in req_selectors):
        return cleaned, meta
    reason = meta if not raw else "css_contract_failed"
    return _fallback_css(brief, skills=active_skills), f"offline_fallback ({reason[:90]})"


def build_js_expert(brief: dict[str, Any], prompt: str, *, api_key: str | None = None, skills: list[str] | None = None) -> tuple[str, str]:
    active_skills = skills if skills is not None else detect_web_skills(prompt)
    modes = _domain_modes_from_brief(brief) if not _is_skyfall_prompt(prompt) else {}
    modes_hint = f"\nEXACT tab entries to match HTML verbatim:\n{json.dumps(modes, ensure_ascii=False)[:1200]}" if modes else ""
    llm_prompt = (
        "You are a senior Interactive Frontend Engineer writing vanilla ES6 JS.\n"
        f"{format_skills_directive(prompt, active_skills)}\n"
        f"Brief: {redact_secrets(prompt)[:420]}\n"
        f"Design tokens JSON: {json.dumps(brief, ensure_ascii=False)[:1500]}\n"
        f"{_dom_contract_for(active_skills, prompt, brief)}{modes_hint}\n"
        "Output ONLY raw JavaScript for app.js (no markdown fences, no commentary). "
        "Attach click listeners to '.seg-btn' reading `dataset.tier` (`mode-1`, `mode-2`, `mode-3`) to dynamically update '#tier-title', '#tier-desc', '#tier-price', "
        "plus aria-selected and '.active' class (handle unknown keys safely with fallback to mode-1). "
        "Attach '#copy-cmd' clipboard copy reading '#install-cmd' (if present) and writing status into '#toast-msg'. "
        "Attach '#tier-cta' click handler writing status into '#toast-msg'. "
        "Include IntersectionObserver scroll reveals adding class 'in' to '.reveal'. "
        "CRITICAL: Do NOT create scroll-progress bars, cursor rings, card tilt, magnetic buttons, lightboxes, or Three.js/canvas 3D renderers in app.js — `scene-3d.js` and `cursor-fx.js` are already loaded separately and handle those! "
        "Safe defensive null checks everywhere, NO eval, NO innerHTML, and valid ES6 syntax."
    )
    raw, meta = _call_planner(llm_prompt, api_key=api_key, timeout_ms=30000)
    cleaned = _strip_fences(raw or "")
    dup_fx = (
        ("cursor_fx" in active_skills and ("cursor-ring" in cleaned or "lightbox-overlay" in cleaned))
        or ("three_d" in active_skills and "THREE.WebGLRenderer" in cleaned)
    )
    if (
        cleaned
        and "document." in cleaned
        and "seg-btn" in cleaned
        and "IntersectionObserver" in cleaned
        and "eval(" not in cleaned
        and "innerHTML" not in cleaned
        and not dup_fx
        and _js_syntax_ok(cleaned)
    ):
        return cleaned, meta
    reason = meta if not raw else "js_contract_failed"
    return _fallback_js(brief), f"offline_fallback ({reason[:90]})"


def audit_site_bundle(site_dir: Path, brief: dict[str, Any], *, prompt: str = "", skills: list[str] | None = None) -> dict[str, Any]:
    """QA & Design Critic agent: run syntax, link, skill asset, cross-file contract, anti-AI-slop, accessibility, and secret checks."""
    checks: dict[str, bool] = {}
    active_skills = skills if skills is not None else (list(brief.get("skills") or []) or (detect_web_skills(prompt) if prompt else []))
    html_p = site_dir / "index.html"
    css_p = site_dir / "styles.css"
    js_p = site_dir / "app.js"
    html_txt = html_p.read_text(encoding="utf-8", errors="ignore") if html_p.is_file() else ""
    css_txt = css_p.read_text(encoding="utf-8", errors="ignore") if css_p.is_file() else ""
    js_txt = js_p.read_text(encoding="utf-8", errors="ignore") if js_p.is_file() else ""
    low_h = html_txt.lower()

    checks["html_present"] = len(html_txt) >= 300
    checks["css_present"] = len(css_txt) >= 300
    checks["js_present"] = len(js_txt) >= 120
    checks["links_wired"] = ("styles.css" in html_txt) and ("app.js" in html_txt)
    checks["viewport_meta"] = 'name="viewport"' in low_h
    checks["semantic_main_h1"] = ("<main" in low_h) and ("<h1" in low_h)
    checks["reduced_motion"] = "prefers-reduced-motion" in css_txt.lower()
    checks["inline_svg_visual"] = ("<svg" in low_h) or ("<canvas" in low_h) or ("<img" in low_h)
    checks["no_unloaded_tailwind"] = ("tailwindcss" in low_h) or (not _TAILWIND_LEAK_RE.search(html_txt))
    inline_fns = _INLINE_ONCLICK_RE.findall(html_txt)
    checks["no_missing_inline_handlers"] = all(re.search(rf"\bfunction\s+{re.escape(fn)}\b|\b(?:const|let|var)\s+{re.escape(fn)}\s*=", js_txt) for fn in inline_fns)
    raw_aes = str(brief.get("aesthetic") or "").strip().lower()
    eye_m = re.search(r'<p\s+class="eyebrow"[^>]*>(.*?)</p>', html_txt, flags=re.I | re.S)
    eye_txt = re.sub(r"<[^>]+>", "", eye_m.group(1)).strip().lower() if eye_m else ""
    checks["no_raw_aesthetic_eyebrow"] = not (len(raw_aes) >= 48 and raw_aes[:42] in eye_txt)
    checks["reveal_class_contract"] = (".reveal" not in css_txt.lower()) or (".reveal.in" in css_txt.lower())
    checks["no_root_slash_links"] = 'href="/"' not in low_h
    checks["has_favicon"] = ('rel="icon"' in low_h) and (site_dir / "assets" / "favicon.svg").is_file()
    checks["has_og_seo_meta"] = ("og:title" in low_h) and ('name="description"' in low_h) and ('name="theme-color"' in low_h)
    checks["has_skip_link"] = "skip-link" in low_h
    checks["has_noscript_reveal"] = "<noscript>" in low_h
    checks["has_faq_accordion"] = "<details" in low_h
    checks["has_contact_form"] = "<form" in low_h
    checks["has_mobile_menu"] = "nav-toggle" in low_h
    checks["has_manifest_and_robots"] = (site_dir / "manifest.webmanifest").is_file() and (site_dir / "robots.txt").is_file()

    if "images" in active_skills:
        img_srcs = re.findall(r'<img[^>]+src=["\']([^"\']+)["\']', html_txt, flags=re.I)
        local_ok = [src for src in img_srcs if not src.startswith(("http://", "https://", "data:")) and (site_dir / src).is_file()]
        checks["has_local_images"] = len(local_ok) >= 1
    if "three_d" in active_skills:
        p3d = site_dir / "scene-3d.js"
        ok_3d = ("scene-3d" in low_h) and ("scene-3d.js" in html_txt) and p3d.is_file()
        if ok_3d and shutil.which("node"):
            ok_3d = subprocess.run(["node", "--check", str(p3d)], capture_output=True, text=True, check=False).returncode == 0
        checks["has_interactive_3d"] = ok_3d
    if "cursor_fx" in active_skills:
        pfx = site_dir / "cursor-fx.js"
        ok_fx = ("cursor-fx.js" in html_txt) and pfx.is_file()
        if ok_fx and shutil.which("node"):
            ok_fx = subprocess.run(["node", "--check", str(pfx)], capture_output=True, text=True, check=False).returncode == 0
        checks["has_cursor_fx"] = ok_fx

    html_classes = {
        cls
        for attr in re.findall(r'\bclass\s*=\s*"([^"]+)"', html_txt)
        for cls in attr.split()
        if cls and ":" not in cls and "[" not in cls
    }
    css_classes = set(re.findall(r"\.([A-Za-z_-][A-Za-z0-9_-]*)", css_txt))
    matched_ratio = (len(html_classes & css_classes) / max(1, len(html_classes))) if html_classes else 1.0
    checks["css_selectors_match_html"] = matched_ratio >= 0.65
    checks["zero_secret_leaks"] = sum(len(SECRET_RE.findall(t)) for t in (html_txt, css_txt, js_txt)) == 0
    slop = detect_ai_slop(html_txt, css_txt, prompt=prompt)
    checks["anti_ai_slop"] = slop["ok"]
    if shutil.which("node") and js_p.is_file():
        r = subprocess.run(["node", "--check", str(js_p)], capture_output=True, text=True, check=False)
        checks["js_syntax_ok"] = r.returncode == 0
        rp = site_dir / "swarm-replay.js"
        if rp.is_file():
            rr = subprocess.run(["node", "--check", str(rp)], capture_output=True, text=True, check=False)
            checks["replay_js_ok"] = rr.returncode == 0
    else:
        checks["js_syntax_ok"] = True

    score = round(100 * sum(1 for v in checks.values() if v) / max(1, len(checks)))
    (site_dir / "design-tokens.json").write_text(json.dumps(brief, indent=2), encoding="utf-8")
    readme = (
        f"# {brief.get('brand', 'Skyfall Site')}\n\n"
        f"- **Generated by:** Skyfall Expert Site Builder Swarm ({brief.get('mode', 'local')})\n"
        f"- **Skills:** {', '.join(active_skills) if active_skills else 'core'}\n"
        f"- **Aesthetic:** {brief.get('aesthetic', '')}\n"
        f"- **QA Score:** **{score}/100** (CSS match `{round(matched_ratio * 100)}%`)\n"
        f"- **Checks:** " + ", ".join(f"{k}={'PASS' if v else 'FAIL'}" for k, v in checks.items()) + "\n"
    )
    (site_dir / "README.md").write_text(readme, encoding="utf-8")
    return {"ok": all(checks.values()), "score": score, "checks": checks, "skills": active_skills, "css_match_pct": round(matched_ratio * 100), "slop_issues": slop["issues"], "site_dir": str(site_dir)}


def build_site_pipeline(
    prompt: str,
    site_name: str = "",
    *,
    out_root: Path | None = None,
    api_key: str | None = None,
    use_llm: bool = True,
    fetch_remote_images: bool | None = None,
    preserve_existing_images: bool = False,
    on_stage: Callable[[str, str], None] | None = None,
) -> dict[str, Any]:
    """Convenience single-call wrapper (used by tests & direct CLI)."""
    base = out_root or SITES_DIR
    slug = _slugify(site_name or prompt)
    site_dir = base / slug
    site_dir.mkdir(parents=True, exist_ok=True)
    allow_net = use_llm if fetch_remote_images is None else bool(fetch_remote_images)
    active_skills = detect_web_skills(prompt)
    if on_stage:
        on_stage("Art Director", f"Drafting design tokens ({', '.join(active_skills[:4])})...")
    brief = generate_design_brief(prompt, api_key=api_key, skills=active_skills) if use_llm else _fallback_brief(prompt)
    brief["skills"] = active_skills
    if on_stage:
        on_stage("Frontend Architect", "Writing index.html...")
    h, hm = build_html_expert(brief, prompt, api_key=api_key, skills=active_skills) if use_llm else (_fallback_html(brief, skills=active_skills), "offline_fallback")
    if on_stage:
        on_stage("UI Designer", "Writing styles.css...")
    c, cm = build_css_expert(brief, prompt, api_key=api_key, skills=active_skills) if use_llm else (_fallback_css(brief, skills=active_skills), "offline_fallback")
    if on_stage:
        on_stage("JS Engineer", "Writing app.js...")
    j, jm = build_js_expert(brief, prompt, api_key=api_key, skills=active_skills) if use_llm else (_fallback_js(brief), "offline_fallback")
    h, injected_assets, img_meta = inject_web_skills_assets(
        site_dir, h, brief, prompt, skills=active_skills, allow_network=allow_net, preserve_existing=preserve_existing_images
    )
    h = inject_swarm_replay(site_dir, h)
    brief["image_sources"] = img_meta.get("sources", {})
    (site_dir / "index.html").write_text(h, encoding="utf-8")
    (site_dir / "styles.css").write_text(c, encoding="utf-8")
    (site_dir / "app.js").write_text(j, encoding="utf-8")
    qa = audit_site_bundle(site_dir, brief, prompt=prompt, skills=active_skills)
    repaired: list[str] = []
    # One-shot anti-drift repair: if live LLM output misses quality/slop/reveal/link/production gates, lock to vetted domain assets.
    prod_keys = ("anti_ai_slop", "css_selectors_match_html", "reveal_class_contract", "no_root_slash_links", "has_og_seo_meta", "has_skip_link", "has_noscript_reveal", "has_faq_accordion", "has_contact_form", "has_mobile_menu")
    if use_llm and any(not qa["checks"].get(k, True) for k in prod_keys):
        if on_stage:
            on_stage("QA Critic", f"Upgrading bundle to full production contract...")
        c_fix = _fallback_css(brief, skills=active_skills)
        h_clean = _fallback_html(brief, skills=active_skills) if (
            not detect_ai_slop(h, c_fix, prompt=prompt)["ok"]
            or any(not qa["checks"].get(k, True) for k in ("css_selectors_match_html", "no_root_slash_links", "has_og_seo_meta", "has_skip_link", "has_noscript_reveal", "has_faq_accordion", "has_contact_form", "has_mobile_menu"))
        ) else h
        if h_clean != h:
            h_clean, injected_assets, img_meta = inject_web_skills_assets(
                site_dir, h_clean, brief, prompt, skills=active_skills, allow_network=False, preserve_existing=True
            )
            h_clean = inject_swarm_replay(site_dir, h_clean)
            (site_dir / "index.html").write_text(h_clean, encoding="utf-8")
            hm = f"{hm}->repaired_clean"
            repaired.append("index.html")
        (site_dir / "styles.css").write_text(c_fix, encoding="utf-8")
        cm = f"{cm}->repaired_clean"
        repaired.append("styles.css")
        brief["image_sources"] = img_meta.get("sources", {})
        qa = audit_site_bundle(site_dir, brief, prompt=prompt, skills=active_skills)
    return {
        **qa,
        "repaired": repaired,
        "injected_assets": injected_assets,
        "image_sources": img_meta.get("sources", {}),
        "modes": {"brief": brief.get("mode"), "html": hm, "css": cm, "js": jm},
        "fallback_reason": brief.get("fallback_reason", ""),
        "index_path": str(site_dir / "index.html"),
    }
