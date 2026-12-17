const DEFAULT_SERVER = "http://localhost:8810";
const serverInput = document.getElementById("server");
const tokenInput = document.getElementById("token");
const statusEl = document.getElementById("status");

function setStatus(text, ok) {
  statusEl.textContent = text;
  statusEl.className = ok ? "ok" : "err";
}

async function loadInitial() {
  const stored = await chrome.storage.sync.get(["server", "token", "password"]);
  if (stored.server || stored.token || stored.password) {
    serverInput.value = stored.server || DEFAULT_SERVER;
    tokenInput.value = stored.token || "";
    return;
  }
  try {
    const resp = await fetch(chrome.runtime.getURL("config.json"));
    if (resp.ok) {
      const cfg = await resp.json();
      serverInput.value = cfg.server || DEFAULT_SERVER;
      tokenInput.value = cfg.token || cfg.password || "";
      return;
    }
  } catch { /* no bundled config */ }
  serverInput.value = DEFAULT_SERVER;
  tokenInput.value = "";
}

document.getElementById("form").addEventListener("submit", async event => {
  event.preventDefault();
  let origin;
  try {
    const parsed = new URL(serverInput.value.trim());
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") throw new Error("bad scheme");
    origin = parsed.origin;
  } catch {
    setStatus("Enter a valid http:// or https:// URL.", false);
    return;
  }

  // Request host permission if this is a custom domain beyond localhost / trycloudflare.com
  const pattern = `${origin}/*`;
  const already = await chrome.permissions.contains({ origins: [pattern] });
  if (!already) {
    const granted = await chrome.permissions.request({ origins: [pattern] });
    if (!granted) {
      setStatus("Chrome needs site access for that URL to send captures.", false);
      return;
    }
  }

  await chrome.storage.sync.set({ server: origin, token: tokenInput.value.trim() });
  await chrome.storage.sync.remove(["password"]);
  serverInput.value = origin;
  setStatus(`Saved (${origin}).`, true);
});

document.getElementById("reset").addEventListener("click", async () => {
  await chrome.storage.sync.remove(["server", "token", "password"]);
  await loadInitial();
  setStatus("Loaded the account bundled with this extension copy.", true);
});

loadInitial();
