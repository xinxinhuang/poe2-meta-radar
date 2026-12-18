// The passive tree's board, shared by the Map and Characters pages. Each page has a #tree-board and a #tree-zoom, and keeps `state.view`.
const SVG = "http://www.w3.org/2000/svg";
function svgNode(tag, attributes = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [key, value] of Object.entries(attributes)) {
    // CSP blocks setAttribute("style"), while the CSSOM property is the allowed way for a trusted script to size a node.
    if (key === "style") node.style.cssText = value;
    else node.setAttribute(key, value);
  }
  node.append(...children);
  return node;
}

const pathOf = (a, b, bend) => `M${a[1]},${a[2]}${bend ? `A${Math.abs(bend)},${Math.abs(bend)} 0 0 ${bend > 0 ? 1 : 0} ` : "L"}${b[1]},${b[2]}`;


// The key passives are kept the same size on screen however far you zoom
function showView(view) {
  const board = $("tree-board"), svg = board.querySelector("svg");
  if (!svg) return;
  state.view = view;
  board.classList.toggle("moved", view.width !== view.home);
  svg.setAttribute("viewBox", `${view.x - view.width / 2} ${view.y - view.height / 2} ${view.width} ${view.height}`);
  const unit = Math.max(view.width / svg.clientWidth, view.height / svg.clientHeight) || 1;
  const marks = [...svg.querySelectorAll("[data-x]")].map(node => ({ node, x: node.dataset.x / unit, y: node.dataset.y / unit }));
  // Numbers that would cover each other are pushed apart, each with a line back to its passive
  const spots = marks.filter(mark => mark.node.matches(".spot"));
  for (let round = 0; round < 30; round++) for (const [index, a] of spots.entries()) for (const b of spots.slice(index + 1)) {
    const dx = b.x - a.x, dy = b.y - a.y, apart = Math.hypot(dx, dy), push = (27 - apart) / 2;
    if (push <= 0) continue;
    const ux = apart ? dx / apart : 1, uy = apart ? dy / apart : 0;
    a.x -= ux * push; a.y -= uy * push; b.x += ux * push; b.y += uy * push;
  }
  for (const { node, x, y } of marks) {
    node.setAttribute("transform", `scale(${unit}) translate(${x} ${y})`);
    node.querySelector(".lead")?.setAttribute("d", `M0,0L${node.dataset.x / unit - x},${node.dataset.y / unit - y}`);
  }
  state.zoomed?.(svg, unit);
}

function zoomTree(by, at = state.view) {
  const { x, y, width, height, home, most } = state.view;
  const factor = Math.min(most / width, Math.max(1500 / width, by));
  showView({ x: at.x + (x - at.x) * factor, y: at.y + (y - at.y) * factor, width: width * factor, height: height * factor, home, most });
}

function fitTree(points, room = 700) {
  const xs = points.map(node => node[1]), ys = points.map(node => node[2]), svg = $("tree-board").querySelector("svg");
  const left = Math.min(...xs) - room, right = Math.max(...xs) + room, top = Math.min(...ys) - room, bottom = Math.max(...ys) + room;
  const shape = svg.clientWidth / svg.clientHeight || 1, width = Math.max(right - left, (bottom - top) * shape);
  return { x: (left + right) / 2, y: (top + bottom) / 2, width, height: width / shape };
}

// Puts a drawing on the board, with its buttons. `shown` are the passives to start on.
function placeTree(svg, nodes, shown, label) {
  // Drag to move. A click that did not move still opens the passive under it.
  let held = null;
  svg.addEventListener("pointerdown", event => { if (event.button === 0) held = { x: event.clientX, y: event.clientY, view: state.view, moved: false }; });
  svg.addEventListener("pointermove", event => {
    if (!held || (event.pointerType === "touch" && !$("tree-board").classList.contains("moved"))) return;
    const dx = event.clientX - held.x, dy = event.clientY - held.y, unit = held.view.width / svg.clientWidth;
    if (!held.moved && Math.hypot(dx, dy) < 5) return;
    if (!held.moved) svg.setPointerCapture(event.pointerId);
    held.moved = true;
    showView({ ...held.view, x: held.view.x - dx * unit, y: held.view.y - dy * unit });
  });
  for (const end of ["pointerup", "pointercancel"]) svg.addEventListener(end, () => { held = null; });
  svg.addEventListener("wheel", event => {
    if (!event.ctrlKey && !event.metaKey) return;   // a plain wheel still scrolls the page
    event.preventDefault();
    const box = svg.getBoundingClientRect(), view = state.view;
    zoomTree(event.deltaY > 0 ? 1.2 : 1 / 1.2, { x: view.x + ((event.clientX - box.left) / box.width - .5) * view.width, y: view.y + ((event.clientY - box.top) / box.height - .5) * view.height });
  }, { passive: false });

  $("tree-board").querySelector("svg")?.remove();
  $("tree-board").prepend(svg);
  const all = fitTree([...nodes.values()], 300), mine = fitTree(shown.map(number => nodes.get(number)).filter(Boolean));
  const own = { ...mine, home: mine.width, most: all.width };
  showView(own);
  const button = (text, name, onclick) => el("button", { type: "button", textContent: text, ariaLabel: name, onclick });
  $("tree-zoom").replaceChildren(button("−", "Zoom out", () => zoomTree(1.4)), button("+", "Zoom in", () => zoomTree(1 / 1.4)),
    button(label, "Show the passives taken", () => showView(own)), button("Whole tree", "Show the whole tree", () => showView({ ...all, home: mine.width, most: all.width })));
}

// Draws again when the board gets another width, such as when a phone is turned
function watchTree(draw) {
  const board = $("tree-board");
  let width = board.clientWidth;
  new ResizeObserver(() => { if (state.layout && board.isConnected && board.clientWidth && board.clientWidth !== width) { width = board.clientWidth; draw(); } }).observe(board);
}
