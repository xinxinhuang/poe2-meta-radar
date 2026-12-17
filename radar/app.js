// Shared by the pages
const $ = id => document.getElementById(id);

function el(tag, options = {}, ...children) {
  const { data, ...properties } = options;
  const node = Object.assign(document.createElement(tag), properties);
  Object.assign(node.dataset, data);
  node.append(...children.filter(child => child !== null && child !== undefined && child !== ""));
  return node;
}

const line = (text, className = "") => el("div", { textContent: text, className });
const list = words => words.length < 2 ? words.join("") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`;

// A sentence with its key words marked. The build file guarantees that each one is in the text.
function marked(text, words = [], className = "") {
  const parts = [], spots = words.map(word => [text.indexOf(word), word]).filter(([at]) => at >= 0).sort((a, b) => a[0] - b[0]);
  let from = 0;
  for (const [at, word] of spots) {
    parts.push(text.slice(from, at), el("mark", { textContent: word }));
    from = at + word.length;
  }
  return el("p", { className }, ...parts, text.slice(from));
}

// A picture on its dark plate. Without one, the first letter stands in.
function art(url, kind, name, className = "") {
  const plate = el("span", { className: `art ${className}`, data: { kind } });
  plate.append(url ? el("img", { src: url, alt: "", loading: "lazy" }) : name.slice(0, 1));
  return plate;
}

// The app never visits the trade site itself; this opens it in a new tab.
const tradeLink = (href, text, name = "") => el("a", { href, target: "_blank", rel: "noopener noreferrer", textContent: `${text} ↗`, ariaLabel: name ? `Find ${name} on the trade site` : text });

// Your level, kept in this browser. The server does the rest: what you can use, what to wait for, and the trade searches.
const AHEAD_MOST = 20;
const player = {
  level: +localStorage.getItem("radar.level") || null,
  ahead: +(localStorage.getItem("radar.ahead") ?? 2),
  query: () => player.level ? { mine: player.level, ahead: player.ahead } : {},
  save() {
    localStorage.setItem("radar.level", player.level);
    localStorage.setItem("radar.ahead", player.ahead);
  },
};

// A number with − and + on either side
function dial(label, value, min, max, show, change) {
  const set = next => { const n = Math.min(max, Math.max(min, Math.round(next) || min)); if (n !== value) change(n); };
  const input = el("input", { value: show(value), inputMode: "numeric", ariaLabel: label, onfocus: () => { input.value = value; input.select(); },
    onblur: () => { input.value = show(value); }, onchange: () => set(+input.value), onkeydown: event => {
      if (event.key === "ArrowUp") set(value + 1); else if (event.key === "ArrowDown") set(value - 1); else if (event.key === "Enter") set(+input.value); else return;
      event.preventDefault();
    } });
  const step = (text, by, name) => el("button", { textContent: text, ariaLabel: `${name} ${label.toLowerCase()}`, disabled: by < 0 ? value <= min : value >= max, onclick: () => set(value + by) });
  return el("div", { className: "dial" }, el("span", { textContent: label }), el("div", {}, step("−", -1, "Lower"), input, step("+", 1, "Raise")));
}

// Asks for your level the first time, then shows the dials. `reload` fetches the page's data again.
function showPlayer(facts, reload) {
  const focused = $("player").contains(document.activeElement) && document.activeElement.ariaLabel;
  drawPlayer(facts, reload);
  if (focused) [...$("player").querySelectorAll("button, input")].find(node => node.ariaLabel === focused)?.focus();
}

// Redraws after a dial changes: the number at once, the rest when the server has answered the last change
let turn = 0;
function reloader(facts, load) {
  const reload = async () => {
    const mine = ++turn;
    showPlayer(facts(), reload);
    await new Promise(done => setTimeout(done, 250));
    if (mine !== turn) return;
    try { await load(); } catch (error) { loadFailed(error); }
  };
  return reload;
}

function drawPlayer(facts, reload) {
  const box = $("player"), change = changes => { Object.assign(player, changes); player.save(); reload(); };
  box.classList.toggle("card", !player.level);
  if (!player.level) {
    const input = el("input", { type: "number", min: 1, max: 100, placeholder: "65", ariaLabel: "Your level" });
    box.replaceChildren(el("form", { onsubmit: event => { event.preventDefault(); if (input.value >= 1 && input.value <= 100) change({ level: Math.round(+input.value) }); } },
      el("div", {}, el("h2", { textContent: "What level is your character?" }), line("Items and trade searches will then only show what you can use. You can change it any time.", "muted small")),
      input, el("button", { className: "go", textContent: "Set level" }), el("button", { type: "button", textContent: `Level ${facts.top} or above`, onclick: () => change({ level: facts.top }) })));
    return;
  }
  const maxed = player.level >= facts.top;
  const jump = facts.advice?.jump, needed = jump ? jump - player.level : 0;
  // replaceChildren would print null, so the empty parts are dropped first
  box.replaceChildren(...[
    dial("Your level", Math.min(player.level, facts.top), 1, facts.top, n => n >= facts.top ? "Max" : String(n), level => change({ level })),
    maxed ? null : dial("Look ahead", player.ahead, 0, AHEAD_MOST, n => `+${n}`, ahead => change({ ahead })),
    el("div", { className: "hint" },
      el("strong", { textContent: maxed ? "Every item is open to you. Searches show the best there is." : `Searches show items up to level ${facts.reach}.` }),
      ...(facts.advice ? [el("p", {}, `${facts.weapon}: ${facts.advice.lines.join(" ")}`)] : []),
      jump && needed <= AHEAD_MOST ? el("button", { textContent: `Look ahead to level ${jump}`, onclick: () => change({ ahead: needed }) }) : null)].filter(Boolean));
}

// Which build the page is about: the one in its address, or else the one your main character on the Characters page plays
const COMPARED = "meta-radar.compare";
function whose() {
  const build = new URLSearchParams(location.search).get("build"), asked = build ? { build } : {};
  try { return { ...asked, you: JSON.parse(localStorage.getItem(COMPARED))?.you ?? "" }; } catch { return asked; }
}

const pageOf = build => `/?${new URLSearchParams({ build: build.address })}`;
const buildLink = (page, one) => el("a", { href: `${page}?${new URLSearchParams({ build: one.address })}`, textContent: `${one.skill}, ${one.where}` });

// On the Items page, for a build without a file: what there is instead
function noItems({ build, full_builds }) {
  return [el("h2", { textContent: build?.skill ? `${build.skill} on ${build.where} has no list of items to look for yet` : "Which build do you play?" }),
    el("p", {}, build?.skill ? "See what we know about it on " : "Your main character's code names no main skill. Choose it on the ", build?.skill ? el("a", { href: pageOf(build), textContent: "its own page" }) : el("a", { href: "/me", textContent: "Characters page" }), "."),
    full_builds.length ? el("p", {}, `Builds that have one: `, ...full_builds.flatMap((one, index) => [index ? " · " : "", buildLink("/items", one)])) : null].filter(Boolean);
}

async function loadBuild() {
  const response = await fetch(`/api/build?${new URLSearchParams({ ...whose(), ...player.query() })}`);
  const build = await response.json();
  if (!response.ok) throw new Error(build.detail);
  const full = build.build?.full;
  $("title").textContent = full ? build.name : build.build?.skill || "Builds";
  const items = location.pathname === "/items", where = full ? build.character : build.build?.where;
  $("character").replaceChildren(...[where, where && " · ", items ? build.build?.skill && el("a", { href: pageOf(build.build), textContent: "About this build" }) : el("a", { href: "/builds", textContent: "All builds" }),
    ...(items && whose().build ? [" · ", el("a", { href: "/items", textContent: "Items for my own build" })] : [])].filter(Boolean));
  // The Items page follows the build being looked at
  if (!items) document.querySelector('nav [href^="/items"]').href = `/items?${new URLSearchParams({ build: build.build.address })}`;
  const checked = build.prices_checked && new Date(build.prices_checked).toLocaleString("en", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  $("footer").replaceChildren(
    el("p", {}, full ? el("span", { className: build.check_ok ? "" : "warn", textContent: `${build.check}. ` }) : "", `Game data and pictures for ${build.version}, from RePoE.`),
    el("p", { textContent: checked ? `Unique prices from poe.ninja, ${build.league}, checked ${checked}.` : "No unique prices collected yet." }),
    el("p", { textContent: build.filter ? `Compared with ${build.filter}. Lists use level ${build.level} drops with no sockets, quality or corruption. Unidentified rares of a higher tier may be treated differently.` : "No loot filter found to compare with." }),
    el("p", { textContent: "This product isn’t affiliated with or endorsed by Grinding Gear Games in any way. Game art belongs to Grinding Gear Games." }));
  return build;
}

function loadFailed(error) {
  $("title").textContent = "The build could not be loaded";
  $("summary").textContent = error instanceof TypeError ? "The app is not responding. Is it still running?" : error.message;
}
