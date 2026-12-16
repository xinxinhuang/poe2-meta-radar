const APP = "http://localhost:8810";

// Runs inside the page you have open, and only when you press the button. It reads the Path of Building code
// the page already shows. It asks the site for nothing.
function readCharacter() {
  const code = [...document.querySelectorAll("input, textarea")].map(box => box.value.trim()).find(text => /^e[AFJN][\w+/=-]{500,}$/.test(text));
  if (!code) return null;
  // The address ends in /character/<name> on a profile, and in /character/<account>/<name> in the builds list
  const inAddress = location.pathname.match(/\/character\/(?:[^/]+\/)?([^/]+)\/?$/)?.[1];
  return { code, name: (inAddress ? decodeURIComponent(inAddress) : document.querySelector("h1")?.textContent.trim() ?? "").slice(0, 60), url: location.origin + location.pathname };
}

// The character goes to the app on this PC and nowhere else.
async function send(character) {
  let answer;
  try {
    answer = await fetch(`${APP}/api/characters`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(character) });
  } catch {
    throw new Error("Meta Radar is not running on this PC. Start it, then press the button again.");
  }
  const kept = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(typeof kept.detail === "string" ? kept.detail : "Meta Radar could not read this character.");
  return kept.id;
}

async function open(id, beside) {
  const url = `${APP}/me?loaded=${id}`, [tab] = await chrome.tabs.query({ url: `${APP}/me*` });
  if (!tab) return chrome.tabs.create({ url, index: beside.index + 1, windowId: beside.windowId });
  await chrome.tabs.update(tab.id, { url, active: true });
  await chrome.windows.update(tab.windowId, { focused: true });
}

chrome.action.onClicked.addListener(async tab => {
  const run = (func, ...args) => chrome.scripting.executeScript({ target: { tabId: tab.id }, func, args });
  try {
    const [{ result: character }] = await run(readCharacter);
    if (!character) throw new Error("There is no character on this page.\n\nOpen a character on poe.ninja, wait until its gear shows, then press the button again.");
    await open(await send(character), tab);
  } catch (error) {
    // Chrome's own pages cannot show a message, so the button is marked too
    await chrome.action.setBadgeBackgroundColor({ color: "#b3261e" });
    await chrome.action.setBadgeText({ tabId: tab.id, text: "!" });
    setTimeout(() => chrome.action.setBadgeText({ tabId: tab.id, text: "" }).catch(() => {}), 4000);
    await run(message => alert(message), error.message).catch(() => {});
  }
});
