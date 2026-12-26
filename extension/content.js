// Skyfall Companion recursive DOM + open Shadow DOM + same-origin iframe helper.
(() => {
  if (window.__skyfallCompanion) return;
  window.__skyfallCompanion = {
    findAndClick(query) {
      const q = String(query || "").trim().toLowerCase();
      if (!q) return { ok: false, error: "empty query" };
      const sel = 'a,button,input,textarea,select,[role="button"],[role="link"],[role="tab"],[role="menuitem"],[role="option"],[tabindex]';
      let best = null;
      let bestScore = 0;

      const walk = (root) => {
        if (!root || !root.querySelectorAll) return;
        for (const el of root.querySelectorAll(sel)) {
          const r = el.getBoundingClientRect();
          if (r.width < 4 || r.height < 4 || r.bottom < 0 || r.right < 0) continue;
          const label = (
            el.innerText || el.value || el.getAttribute("aria-label") ||
            el.getAttribute("title") || el.getAttribute("placeholder") || ""
          ).trim().replace(/\s+/g, " ");
          if (!label) continue;
          const low = label.toLowerCase();
          let sc = 0;
          if (low === q) sc = 100;
          else if (low.startsWith(q)) sc = 85;
          else if (low.includes(q)) sc = Math.max(55, 78 - Math.floor((low.length - q.length) / 4));
          if (sc > bestScore) {
            bestScore = sc;
            best = { el, label };
          }
        }
        for (const node of root.querySelectorAll("*")) {
          if (node.shadowRoot) walk(node.shadowRoot);
          if (node.tagName === "IFRAME") {
            try { if (node.contentDocument) walk(node.contentDocument); } catch (_) {}
          }
        }
      };

      walk(document);
      if (!best) return { ok: false, error: `Element '${query}' not found in tab DOM.` };
      best.el.scrollIntoView({ block: "center", behavior: "instant" });
      best.el.click();
      return { ok: true, element: best.label.slice(0, 80), score: bestScore, method: "companion_dom" };
    },

    readText(maxChars) {
      const cap = Math.max(200, Math.min(12000, Number(maxChars || 4000)));
      const parts = [];
      const walk = (root) => {
        if (!root) return;
        if (root.innerText) parts.push(root.innerText);
        if (root.querySelectorAll) {
          for (const node of root.querySelectorAll("*")) {
            if (node.shadowRoot) walk(node.shadowRoot);
            if (node.tagName === "IFRAME") {
              try { if (node.contentDocument && node.contentDocument.body) walk(node.contentDocument.body); } catch (_) {}
            }
          }
        }
      };
      walk(document.body);
      const text = parts.join("\n").replace(/\n{3,}/g, "\n\n").slice(0, cap);
      return { ok: true, chars: text.length, title: document.title, url: location.href, text };
    },

    scroll(direction, amount) {
      const amt = Math.max(100, Math.min(2400, Number(amount || 500)));
      const d = String(direction || "down").toLowerCase();
      const dx = d === "left" ? -amt : (d === "right" ? amt : 0);
      const dy = d === "up" ? -amt : (d === "down" ? amt : 0);
      window.scrollBy({ left: dx, top: dy, behavior: "instant" });
      return { ok: true, direction: d, amount: amt };
    },

    swarmInspect(maxAgents) {
      const count = Math.max(2, Math.min(4, Number(maxAgents || 4)));
      const colors = ["#00E5FF", "#00F5A0", "#FFB800", "#FF4D79"];
      const roles = ["Scout", "Links", "Buttons", "Audit"];
      const sel = "h1,h2,h3,a[href],button,[role='button'],input,textarea";
      const nodes = Array.from(document.querySelectorAll(sel)).filter((el) => {
        const r = el.getBoundingClientRect();
        return r.width > 24 && r.height > 14 && r.top >= 0 && r.left >= 0 && r.bottom <= window.innerHeight && r.right <= window.innerWidth;
      });
      const step = Math.max(1, Math.floor(nodes.length / Math.max(1, count * 2)));
      const picks = [];
      for (let i = 0; i < nodes.length && picks.length < count; i += step) {
        picks.push(nodes[i]);
      }
      const old = document.getElementById("__skyfall_swarm_layer");
      if (old) old.remove();
      const layer = document.createElement("div");
      layer.id = "__skyfall_swarm_layer";
      layer.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483647;";
      document.documentElement.appendChild(layer);
      const findings = [];
      picks.forEach((el, idx) => {
        const r = el.getBoundingClientRect();
        const col = colors[idx % colors.length];
        const role = roles[idx % roles.length];
        const text = (el.innerText || el.value || el.getAttribute("aria-label") || el.tagName).trim().replace(/\s+/g, " ").slice(0, 56);
        findings.push({ role, tag: el.tagName.toLowerCase(), text, href: el.href || "" });
        const box = document.createElement("div");
        box.style.cssText = `position:fixed;left:${r.left - 3}px;top:${r.top - 3}px;width:${r.width + 6}px;height:${r.height + 6}px;border:2px solid ${col};border-radius:8px;box-shadow:0 0 14px ${col}88;transition:opacity 0.3s ease;`;
        const tag = document.createElement("div");
        tag.textContent = `${role}: ${text.slice(0, 22)}`;
        tag.style.cssText = `position:fixed;left:${Math.max(6, Math.min(window.innerWidth - 160, r.left))}px;top:${Math.max(6, r.top - 22)}px;background:${col};color:#07111E;font:600 11px 'Segoe UI',sans-serif;padding:2px 8px;border-radius:99px;white-space:nowrap;box-shadow:0 2px 10px rgba(0,0,0,0.22);`;
        layer.appendChild(box);
        layer.appendChild(tag);
      });
      setTimeout(() => { try { layer.remove(); } catch (_) {} }, 2600);
      return { ok: true, count: findings.length, title: document.title, url: location.href, findings };
    },
  };
})();
