const DEFAULT_APP = "http://localhost:8810";

function normalizeServer(raw) {
  const text = (raw || "").trim().replace(/\/+$/, "");
  if (!text) return DEFAULT_APP;
  try {
    const url = new URL(text);
    if (url.protocol !== "http:" && url.protocol !== "https:") return DEFAULT_APP;
    return url.origin;
  } catch {
    return DEFAULT_APP;
  }
}

async function bundledConfig() {
  try {
    const url = chrome.runtime.getURL("config.json");
    const response = await fetch(url);
    if (!response.ok) return {};
    return await response.json();
  } catch {
    return {};
  }
}

async function getConfig() {
  const bundled = await bundledConfig();
  const stored = await chrome.storage.sync.get(["server", "token", "password"]);
  if (stored.token) {
    return { server: normalizeServer(stored.server || bundled.server), token: stored.token, password: "" };
  }
  if (bundled.token) {
    return { server: normalizeServer(bundled.server), token: bundled.token, password: "" };
  }
  if (stored.password) {
    return { server: normalizeServer(stored.server || bundled.server), token: "", password: stored.password };
  }
  return { server: normalizeServer(stored.server || bundled.server), token: "", password: bundled.password || "" };
}

// Runs inside the page you have open, and only when you press the button. It reads the Path of Building code
// the page already shows. It asks the site for nothing.
function readCharacter() {
  const code = [...document.querySelectorAll("input, textarea")].map(box => box.value.trim()).find(text => /^e[AFJN][\w+/=-]{500,}$/.test(text));
  if (!code) return null;
  // The address ends in /character/<name> on a profile, and in /character/<account>/<name> in the builds list
  const inAddress = location.pathname.match(/\/character\/(?:[^/]+\/)?([^/]+)\/?$/)?.[1];
  return { code, name: (inAddress ? decodeURIComponent(inAddress) : document.querySelector("h1")?.textContent.trim() ?? "").slice(0, 60), url: location.origin + location.pathname };
}

// Runs only when you press the button on a builds list, and reads only the rows the page has already rendered.
// It sends nothing to poe.ninja. Every cell is kept as shown; the app derives the useful fields.
function readBuildsPage() {
  const squash = text => (text || "").replace(/\s+/g, " ").trim();
  const textOf = element => {
    if (!element) return "";
    const copy = element.cloneNode(true);
    copy.querySelectorAll("svg, script, style, option, noscript").forEach(node => node.remove());
    return squash(copy.textContent);
  };
  const tables = [...document.querySelectorAll("table")].filter(table => table.querySelector("thead th"));
  const table = tables.find(candidate => [...candidate.querySelectorAll("thead th")].some(header => textOf(header).includes("DPS")))
    || tables.sort((a, b) => b.querySelectorAll("tbody tr").length - a.querySelectorAll("tbody tr").length)[0];
  if (!table) return { error: "There is no builds table on this page yet. Wait for the rows to load, then press the button again." };

  const headers = [...table.querySelectorAll("thead th")].map(header => {
    const label = header.querySelector("button [data-tooltip-trigger], button > span");
    return squash(label?.textContent) || textOf(header.querySelector("button")) || textOf(header);
  });
  const rows = [...table.querySelectorAll("tbody > tr")].map(row => ({ cells: [...row.children].filter(cell => cell.tagName === "TD").map(cell => ({
    text: textOf(cell),
    images: [...cell.querySelectorAll("img")].map(image => ({ alt: squash(image.getAttribute("alt") || image.getAttribute("aria-label")), title: squash(image.getAttribute("title")), src: image.getAttribute("src") || "" })),
    links: [...cell.querySelectorAll("a[href]")].map(link => ({ text: textOf(link), href: link.getAttribute("href") || "" }))
  })) }));

  const selected = select => squash(select?.selectedOptions?.[0]?.textContent);
  const found = (document.body.innerText || "").match(/Found[\s\u00a0]+([\d,]+)[\s\u00a0]+characters/i);
  const declared = found ? Number(found[1].replace(/,/g, "")) : null;
  return {
    url: location.origin + location.pathname + location.search,
    title: document.title,
    league: selected(document.getElementById("League")),
    time_machine: selected(document.getElementById("Time machine")),
    filters: [...document.querySelectorAll('[aria-label="Active filters"] button[aria-label^="Clear filter"]')].map(textOf).filter(Boolean),
    declared_total: Number.isSafeInteger(declared) ? declared : null,
    headers,
    rows
  };
}

function pageKind(address) {
  try {
    const url = new URL(address);
    const parts = url.pathname.split("/").filter(Boolean);
    if (url.protocol !== "https:" || url.hostname !== "poe.ninja" || parts[0] !== "poe2" || parts[1] !== "builds") return "";
    if (parts.length === 3) return "builds";
    if (parts.length >= 5 && parts[3] === "character") return "character";
  } catch { /* an address Chrome cannot show as a page has no kind */ }
  return "";
}

function reason(answer, fallback) {
  const detail = answer.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg.replace(/^Value error, /, "");
  return fallback;
}

function basicAuthHeader(password) {
  const bytes = new TextEncoder().encode(`radar:${password}`);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return `Basic ${btoa(binary)}`;
}

// The character or table goes only to the configured Meta Radar server.
async function post(config, path, body, fallback) {
  const headers = { "Content-Type": "application/json" };
  if (config.token) headers["Authorization"] = `Bearer ${config.token}`;
  else if (config.password) headers["Authorization"] = basicAuthHeader(config.password);
  let answer;
  try {
    answer = await fetch(`${config.server}${path}`, { method: "POST", headers, body: JSON.stringify(body) });
  } catch {
    throw new Error(`Could not reach Meta Radar at ${config.server}.\n\nCheck that the server is running, or right-click the extension icon → Options to update the URL.`);
  }
  if (answer.status === 401) {
    throw new Error(`Meta Radar at ${config.server} needs your account.\n\nOpen the site, sign in, then download the extension again from Account. For an existing extension, right-click its icon → Options and paste your account token.`);
  }
  const kept = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(reason(kept, fallback));
  return kept;
}

async function open(config, path, beside, list) {
  const url = `${config.server}${path}`, [tab] = await chrome.tabs.query({ url: `${config.server}${list}*` });
  if (!tab) return chrome.tabs.create({ url, index: beside.index + 1, windowId: beside.windowId });
  await chrome.tabs.update(tab.id, { url, active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
}

chrome.action.onClicked.addListener(async tab => {
  const run = (func, ...args) => chrome.scripting.executeScript({ target: { tabId: tab.id }, func, args });
  try {
    const config = await getConfig();
    if (pageKind(tab.url) === "builds") {
      const [{ result: captured }] = await run(readBuildsPage);
      if (captured?.error) throw new Error(captured.error);
      if (!captured?.rows?.length) throw new Error("The builds table has no rows yet. Wait for the characters to load, then press the button again.");
      const kept = await post(config, "/api/snapshots", captured, "Meta Radar could not read this builds table.");
      await open(config, `/snapshots?loaded=${encodeURIComponent(kept.id)}`, tab, "/snapshots");
      return;
    }
    const [{ result: character }] = await run(readCharacter);
    if (!character) throw new Error("There is nothing to save on this page.\n\nOpen a character or a builds list on poe.ninja, wait until it loads, then press the button again.");
    const kept = await post(config, "/api/characters", character, "Meta Radar could not read this character.");
    await open(config, `/me?loaded=${encodeURIComponent(kept.id)}`, tab, "/me");
  } catch (error) {
    // Chrome's own pages cannot show a message, so the button is marked too
    await chrome.action.setBadgeBackgroundColor({ color: "#b3261e" });
    await chrome.action.setBadgeText({ tabId: tab.id, text: "!" });
    setTimeout(() => chrome.action.setBadgeText({ tabId: tab.id, text: "" }).catch(() => {}), 4000);
    await run(message => alert(message), error.message).catch(() => {});
  }
});

// Node's test runner can import the address helpers without changing how Chrome runs this worker.
if (typeof module !== "undefined" && module.exports) module.exports = { pageKind, normalizeServer, getConfig, post, readCharacter };
