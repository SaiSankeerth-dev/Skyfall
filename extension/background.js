// Skyfall Companion MV3 service worker — connects ONLY to local ws://127.0.0.1:9223.
const BRIDGE_URL = "ws://127.0.0.1:9223";
let ws = null;
let retryMs = 1500;

async function ensureHelper(tabId) {
  await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
}

async function activeTab(tabIndex) {
  const tabs = await chrome.tabs.query({});
  const pages = tabs.filter(t => t.url && /^https?:\/\//i.test(t.url));
  if (!pages.length) throw new Error("No open http(s) tabs found.");
  if (typeof tabIndex === "number" && tabIndex > 0 && tabIndex < pages.length) return pages[tabIndex];
  return pages.find(t => t.active) || pages[0];
}

async function handleCmd(msg) {
  const { cmd, args = {} } = msg;
  if (cmd === "ping") return { ok: true, pong: true };
  if (cmd === "list_tabs") {
    const tabs = await chrome.tabs.query({});
    return {
      ok: true,
      tabs: tabs
        .filter(t => t.url && /^https?:\/\//i.test(t.url))
        .map((t, i) => ({ index: i, id: t.id, active: !!t.active, title: t.title || "", url: t.url || "" })),
    };
  }
  if (cmd === "navigate") {
    const url = String(args.url || "");
    if (!/^https?:\/\//i.test(url)) return { ok: false, error: "Blocked non-http URL." };
    const tab = await activeTab(args.tab_index);
    await chrome.tabs.update(tab.id, { url });
    return { ok: true, tab_id: tab.id, url };
  }
  if (cmd === "find_and_click") {
    const tab = await activeTab(args.tab_index);
    await ensureHelper(tab.id);
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (q) => window.__skyfallCompanion.findAndClick(q),
      args: [String(args.query || "")],
    });
    return { ...(result || { ok: false, error: "No result" }), tab_title: tab.title || "" };
  }
  if (cmd === "read_text") {
    const tab = await activeTab(args.tab_index);
    await ensureHelper(tab.id);
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (m) => window.__skyfallCompanion.readText(m),
      args: [Number(args.max_chars || 4000)],
    });
    return result || { ok: false, error: "No result" };
  }
  if (cmd === "scroll") {
    const tab = await activeTab(args.tab_index);
    await ensureHelper(tab.id);
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (d, a) => window.__skyfallCompanion.scroll(d, a),
      args: [String(args.direction || "down"), Number(args.amount || 500)],
    });
    return result || { ok: false, error: "No result" };
  }
  if (cmd === "swarm_inspect") {
    const tab = await activeTab(args.tab_index);
    await ensureHelper(tab.id);
    const [{ result }] = await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      func: (n) => window.__skyfallCompanion.swarmInspect(n),
      args: [Number(args.max_agents || 4)],
    });
    return result || { ok: false, error: "No result" };
  }
  return { ok: false, error: `Unknown cmd: ${cmd}` };
}

function connect() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) return;
  try {
    ws = new WebSocket(BRIDGE_URL);
  } catch (_) {
    setTimeout(connect, retryMs);
    return;
  }
  ws.onopen = async () => {
    retryMs = 1500;
    let token = "";
    try {
      const r = await fetch(chrome.runtime.getURL("pairing.json"));
      if (r.ok) {
        const d = await r.json();
        token = String((d && d.token) || "");
      }
    } catch (_) {}
    try { ws.send(JSON.stringify({ hello: "skyfall-companion", version: "1.0.0", token })); } catch (_) {}
  };
  ws.onmessage = async (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (_) { return; }
    if (!msg || !msg.id) return;
    let res;
    try {
      res = await handleCmd(msg);
    } catch (err) {
      res = { ok: false, error: String(err && err.message || err) };
    }
    try { ws.send(JSON.stringify({ id: msg.id, result: res })); } catch (_) {}
  };
  ws.onclose = () => {
    ws = null;
    retryMs = Math.min(8000, Math.round(retryMs * 1.4));
    setTimeout(connect, retryMs);
  };
  ws.onerror = () => {
    try { ws.close(); } catch (_) {}
  };
}

connect();
setInterval(connect, 10000);
