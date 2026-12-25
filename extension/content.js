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
  };
})();
