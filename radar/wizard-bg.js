/* Interactive dot field behind the profile wizard: slow diagonal drift, a soft cursor wave, and save ripples. */
(() => {
  // The sign-in page has its own dotted artwork; don't draw the interactive dot field there.
  if (document.body.classList.contains("auth-login")) return;
  const SPACING = 32;
  const DRIFT = 0.5;                 // px per second: one whole spacing every 64 seconds
  const TAU = Math.PI * 2;
  const canvas = document.createElement("canvas");
  canvas.id = "wizard-bg";
  canvas.setAttribute("aria-hidden", "true");
  document.body.append(canvas);
  const ctx = canvas.getContext("2d");
  if (!ctx) return;

  let width = 0, height = 0, ratio = 1, ink = "#888";
  let raf = 0, startedAt = performance.now();
  let lastMoveRipple = 0;
  let lastPointer = null;
  const motion = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  let calm = Boolean(motion && motion.matches);
  const pointer = { x: 0, y: 0, tx: 0, ty: 0, has: false };
  const ripples = [];

  function resize() {
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  }

  function readInk() {
    const value = getComputedStyle(document.documentElement).getPropertyValue("--ink").trim();
    if (value) ink = value;
  }

  function loop() {
    raf = 0;
    if (!width || !height) resize();
    draw(performance.now());
    raf = requestAnimationFrame(loop);
  }

  function wake() {
    if (calm) {
      if (!width || !height) resize();
      draw(performance.now());
      return;
    }
    if (!raf) raf = requestAnimationFrame(loop);
  }

  function draw(now) {
    ctx.clearRect(0, 0, width, height);
    const time = calm ? 0 : (now - startedAt) / 1000;
    const drift = (time * DRIFT) % SPACING;
    const cols = Math.ceil(width / SPACING) + 2;
    const rows = Math.ceil(height / SPACING) + 2;

    if (pointer.has) {
      pointer.x += (pointer.tx - pointer.x) * 0.11;
      pointer.y += (pointer.ty - pointer.y) * 0.11;
    }
    for (let i = ripples.length - 1; i >= 0; i--) {
      if ((now - ripples[i].t) / 1000 > ripples[i].life) ripples.splice(i, 1);
    }

    ctx.fillStyle = ink;
    for (let row = 0; row < rows; row++) {
      for (let col = 0; col < cols; col++) {
        let x = -SPACING + col * SPACING + drift;
        let y = -SPACING + row * SPACING + drift;
        let offsetX = 0, offsetY = 0, glow = 0;

        if (pointer.has && !calm) {
          const dx = x - pointer.x, dy = y - pointer.y;
          const distance = Math.hypot(dx, dy) + 0.001;
          if (distance < 230) {
            const influence = Math.exp(-(distance * distance) / (2 * 88 * 88));
            const phase = distance * 0.085 - time * 2.4;
            const wave = Math.sin(phase) * 2.1;
            const pull = Math.exp(-(distance * distance) / (2 * 42 * 42)) * 0.55;
            offsetX += (dx / distance) * (wave + pull) * influence;
            offsetY += (dy / distance) * (wave + pull) * influence;
            glow += influence * 0.45;
          }
        }
        if (!calm) for (const ripple of ripples) {
          const age = (now - ripple.t) / 1000;
          if (age < 0) continue;
          const dx = x - ripple.x, dy = y - ripple.y;
          const distance = Math.hypot(dx, dy) + 0.001;
          const radius = age * ripple.speed;
          const band = Math.exp(-Math.pow((distance - radius) / ripple.width, 2));
          const fade = Math.exp(-age * ripple.decay);
          const push = band * fade * ripple.amp;
          offsetX += (dx / distance) * push;
          offsetY += (dy / distance) * push;
          glow += band * fade * ripple.glow;
        }
        const alpha = Math.min(0.58, 0.22 + glow * 0.3);
        ctx.globalAlpha = alpha;
        ctx.beginPath();
        ctx.arc(x + offsetX, y + offsetY, 1.05 + Math.min(0.8, glow * 0.55), 0, TAU);
        ctx.fill();
      }
    }
    ctx.globalAlpha = 1;
  }

  function burst(x = width / 2, y = height / 2, power = 1) {
    if (calm) return;
    const now = performance.now();
    ripples.push(
      { x, y, t: now, amp: 15 * power, speed: 560, width: 72, life: 2.8, decay: 1.1, glow: 0.7 },
      { x, y, t: now, amp: 10 * power, speed: 370, width: 58, life: 2.4, decay: 1.35, glow: 0.45 },
      { x, y, t: now + 80, amp: 7 * power, speed: 230, width: 46, life: 1.9, decay: 1.7, glow: 0.28 },
    );
    wake();
  }

  function activate() {
    resize();
    readInk();
    startedAt = performance.now();
    wake();
  }

  window.addEventListener("resize", () => {
    if (!width && !height) return;
    resize();
    wake();
  });
  window.addEventListener("pointermove", event => {
    const now = performance.now();
    pointer.has = true;
    pointer.tx = event.clientX;
    pointer.ty = event.clientY;
    if (!pointer.initialized) {
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      pointer.initialized = true;
    }
    if (lastPointer && now - lastMoveRipple > 230) {
      const moved = Math.hypot(event.clientX - lastPointer.x, event.clientY - lastPointer.y);
      if (moved > 10) {
        ripples.push({ x: event.clientX, y: event.clientY, t: now, amp: 0.8, speed: 190, width: 40, life: 1.25, decay: 2.2, glow: 0.18 });
        lastMoveRipple = now;
      }
    }
    lastPointer = { x: event.clientX, y: event.clientY };
    wake();
  }, { passive: true });
  window.addEventListener("pointerleave", () => { pointer.has = false; });

  // This runs on every app page; the Builds page also calls WizardBG.burst when a build is chosen.
  activate();

  window.WizardBG = { burst };
})();
