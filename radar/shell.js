/* Shared left rail: primary navigation and the account's saved build profiles. */
(() => {
  const ICONS = {
    prices: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 17l5-5 3.5 3.5L20 6"/><path d="M15 6h5v5"/></svg>',
    builds: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" rx="1.7"/><rect x="13.5" y="3.5" width="7" height="7" rx="1.7"/><rect x="3.5" y="13.5" width="7" height="7" rx="1.7"/><path d="M14 17h6M17 14v6"/></svg>',
    characters: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="9" cy="8" r="3.2"/><path d="M3.5 19c.4-3.3 2.4-5.2 5.5-5.2s5.1 1.9 5.5 5.2"/><path d="M15.5 6.2a3 3 0 0 1 0 5.6M16.8 14.1c2.1.4 3.4 2 3.7 4.4"/></svg>',
    items: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5l8 4.2v8.6l-8 4.2-8-4.2V7.7z"/><path d="M4.2 7.8L12 12l7.8-4.2M12 12v8.4"/></svg>',
    alerts: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z"/><path d="M10 20.5a2.1 2.1 0 0 0 4 0"/></svg>',
    snapshots: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3.5" y="6.5" width="17" height="13" rx="2.2"/><circle cx="12" cy="13" r="3.2"/><path d="M8.5 6.5l1.2-2h4.6l1.2 2"/></svg>',
    account: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="3.3"/><path d="M5 20c.5-3.8 3-5.8 7-5.8s6.5 2 7 5.8"/></svg>',
    plus: '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  };
  const page = (() => {
    const path = location.pathname.replace(/\/+$/, "") || "/";
    if (path === "/prices" || path === "/") return path === "/" && new URLSearchParams(location.search).has("build") ? "builds" : "prices";
    if (path === "/builds") return "builds";
    if (path === "/items") return "items";
    if (path === "/alerts") return "alerts";
    if (path === "/me") return "characters";
    if (path === "/snapshots") return "snapshots";
    if (path === "/account") return "account";
    return "";
  })();
  let nav = { profiles: [], account: { name: "", owner: false, signed_in: false } };
  let adding = false;

  const aside = document.createElement("aside");
  aside.className = "app-rail";
  aside.id = "app-rail";
  aside.setAttribute("aria-label", "Main navigation");
  aside.innerHTML = [
    '<div class="rail-profiles" id="rail-profiles"></div>',
    '<nav class="rail-nav" aria-label="Pages">',
    '<a class="rail-link" data-page="prices" href="/prices">' + ICONS.prices + '<span>Prices</span></a>',
    '<a class="rail-link" data-page="builds" href="/builds">' + ICONS.builds + '<span>Builds</span></a>',
    '<a class="rail-link" data-page="characters" href="/me">' + ICONS.characters + '<span>Characters</span></a>',
    '<a class="rail-link" data-page="items" href="/items">' + ICONS.items + '<span>Items</span></a>',
    '<a class="rail-link" data-page="alerts" href="/alerts">' + ICONS.alerts + '<span>Alerts</span></a>',
    '<a class="rail-link" data-page="snapshots" href="/snapshots">' + ICONS.snapshots + '<span>Snapshots</span></a>',
    '</nav>',
    '<div class="rail-foot"><a class="rail-link rail-account" data-page="account" href="/account" title="Account">',
    ICONS.account, '<span>Account</span></a></div>',
  ].join("");

  function activeId() {
    try { return localStorage.getItem("meta-radar.profile") || ""; } catch { return ""; }
  }

  function caption(text, dim = false) {
    const span = document.createElement("span");
    span.className = "rail-caption" + (dim ? " dim" : "");
    span.textContent = text;
    return span;
  }

  function profileLink(profile, kind) {
    const a = document.createElement("a");
    a.className = "rail-profile rail-profile-" + kind;
    a.href = "/builds?profile=" + encodeURIComponent(profile.id);
    const name = profile.label || profile.skill || profile.skill_name || "Profile";
    a.title = [name, profile.skill && profile.label ? profile.skill : "", profile.where].filter(Boolean).join(" · ");
    a.setAttribute("aria-label", kind === "main" ? "Active profile: " + a.title : "Switch to " + a.title);
    if (profile.image) {
      const img = document.createElement("img");
      img.src = profile.image;
      img.alt = "";
      img.loading = "lazy";
      a.append(img);
    } else {
      a.textContent = (name.trim()[0] || "?").toUpperCase();
    }
    a.addEventListener("click", () => {
      try { localStorage.setItem("meta-radar.profile", profile.id); } catch { /* the Builds page can still read the query */ }
    });
    return a;
  }

  function renderProfiles() {
    const box = aside.querySelector("#rail-profiles");
    if (!box) return;
    box.replaceChildren();
    const profiles = nav.profiles || [];
    if (!profiles.length) {
      adding = false;
      const a = document.createElement("a");
      a.className = "rail-profile rail-profile-main rail-profile-empty";
      a.href = "/builds?new=1";
      a.title = "Create your first profile";
      a.setAttribute("aria-label", "Create your first profile");
      a.textContent = "?";
      box.append(a, caption("Create profile", true));
      return;
    }
    const wanted = activeId();
    const active = profiles.find(one => one.id === wanted) || profiles[0];
    box.append(profileLink(active, "main"), caption(active.label || active.skill || active.skill_name || "Profile"));
    const rest = profiles.filter(one => one.id !== active.id);
    if (rest.length) {
      const list = document.createElement("div");
      list.className = "rail-extra-list";
      rest.forEach(one => list.append(profileLink(one, "extra")));
      box.append(list);
    }
    const add = document.createElement("div");
    add.className = "rail-add" + (adding ? " open" : "");
    const plus = document.createElement("button");
    plus.type = "button";
    plus.className = "rail-plus";
    plus.title = "Add another profile";
    plus.setAttribute("aria-label", "Add another profile");
    plus.setAttribute("aria-expanded", String(adding));
    plus.innerHTML = ICONS.plus;
    plus.addEventListener("click", event => {
      event.stopPropagation();
      adding = !adding;
      renderProfiles();
    });
    const fresh = document.createElement("a");
    fresh.className = "rail-new";
    fresh.href = "/builds?new=1";
    fresh.title = "New profile";
    fresh.setAttribute("aria-label", "Create a new profile");
    fresh.innerHTML = ICONS.plus;
    fresh.addEventListener("click", () => { adding = false; });
    const freshLabel = document.createElement("span");
    freshLabel.className = "rail-caption rail-new-caption";
    freshLabel.textContent = "New profile";
    add.append(plus, fresh, freshLabel);
    box.append(add);
  }

  function renderAccount() {
    const link = aside.querySelector(".rail-account");
    if (!link) return;
    const name = nav.account?.name || "";
    link.title = name ? "Account: " + name : "Account";
    if (name && !nav.account.owner) {
      let avatar = link.querySelector(".rail-avatar");
      if (!avatar) {
        avatar = document.createElement("span");
        avatar.className = "rail-avatar";
        const svg = link.querySelector("svg");
        if (svg) svg.replaceWith(avatar);
        else link.prepend(avatar);
      }
      avatar.textContent = name.trim()[0].toUpperCase();
    }
  }

  function markCurrent() {
    for (const link of aside.querySelectorAll("[data-page]")) {
      if (link.dataset.page === page) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  async function refresh() {
    try {
      const answer = await fetch("/api/nav", { cache: "no-store" });
      if (!answer.ok) return;
      nav = await answer.json();
      renderProfiles();
      renderAccount();
    } catch { /* navigation still works without profile data */ }
  }

  function start() {
    document.body.classList.add("has-rail");
    document.body.prepend(aside);
    markCurrent();
    renderProfiles();
    refresh();
    document.addEventListener("click", event => {
      if (adding && !event.target.closest(".rail-add")) {
        adding = false;
        renderProfiles();
      }
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape" && adding) {
        adding = false;
        renderProfiles();
      }
    });
    document.addEventListener("radar:profiles", refresh);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();

  // Builds page calls this after saving or removing a profile so the circles update without a reload.
  window.RadarRail = { refresh };
})();
