#!/usr/bin/env node
// Small, polite evaluation crawler for pobzh.cn's PUBLIC PoE2 build pages.
//
// Safety boundary (checked 2026-12-16):
// - Never calls login, admin, editing, favorites, notifications, settings or /char-export.
// - Reads the public builds API used by https://pobzh.cn/builds, then one detail per selected build.
// - Obeys the current robots.txt Crawl-delay with an extra margin, and does not follow redirects off-site.
// - Keeps a small local sample under data/raw/pobzh_eval (ignored by Git), dropping account-like fields.
//
// Usage: node scripts/pobzh_evaluate.mjs [--details 12]
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const BASE = "https://pobzh.cn";
const ORIGIN = new URL(BASE).origin;
const UA = "poe2-meta-radar/0.1 (local PoE2 build evaluation; respects robots.txt; low-rate sample)";
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = path.join(root, "data", "raw", "pobzh_eval");
const detailsDir = path.join(out, "builds");
const detailCount = (() => {
  const at = process.argv.indexOf("--details");
  const n = at >= 0 ? Number.parseInt(process.argv[at + 1], 10) : 10;
  return Number.isFinite(n) && n > 0 ? Math.min(n, 24) : 12;
})();
const forbidden = ["/admin", "/api/admin", "/builds/create", "/builds/mine", "/atlas/create", "/favorites", "/settings", "/notifications", "/char-export"];
const shortLink = /^https:\/\/pobzh\.cn\/s\/[A-Za-z0-9_-]+$/;
const log = [];
let robots;
let lastFinished = 0;

const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const regexFor = rule => new RegExp(`^${rule.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*")}`);

function parseRobots(text) {
  const groups = [];
  let group = null;
  let agents = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, "").trim();
    if (!line || !line.includes(":")) continue;
    const at = line.indexOf(":");
    const key = line.slice(0, at).trim().toLowerCase();
    const value = line.slice(at + 1).trim();
    if (key === "user-agent") {
      if (group && group.rules.length) { group = null; agents = []; }
      agents.push(value.toLowerCase());
      if (!group || group.rules.length === 0) {
        group = { agents, rules: [], delay: 0 };
        groups.push(group);
      }
    } else if (group && (key === "allow" || key === "disallow")) {
      group.rules.push({ allow: key === "allow", path: value });
    } else if (group && key === "crawl-delay") {
      const seconds = Number(value);
      if (Number.isFinite(seconds) && seconds >= 0) group.delay = Math.max(group.delay, seconds);
    }
  }
  return groups;
}

function allowedFor(robotsText, pathname) {
  const groups = parseRobots(robotsText).filter(group => group.agents.includes("*") || group.agents.includes("poe2-meta-radar"));
  let delay = 1;
  for (const group of groups) {
    delay = Math.max(delay, group.delay);
    const matching = group.rules.filter(rule => rule.path && regexFor(rule.path).test(pathname));
    if (!matching.length) continue;
    const longest = Math.max(...matching.map(rule => rule.path.length));
    const winners = matching.filter(rule => rule.path.length === longest);
    if (!winners.some(rule => rule.allow)) return { allowed: false, delay };
  }
  return { allowed: true, delay };
}

async function rawGet(url, what) {
  const target = new URL(url);
  if (target.origin !== ORIGIN) throw new Error(`Refusing off-site URL: ${url}`);
  if (what !== "robots" && (forbidden.some(prefix => target.pathname === prefix || target.pathname.startsWith(`${prefix}/`)) || target.pathname.startsWith("/api/admin/"))) {
    throw new Error(`Refusing robots-disallowed path: ${target.pathname}`);
  }
  if (robots) {
    const check = allowedFor(robots.text, target.pathname);
    if (!check.allowed) throw new Error(`robots.txt now disallows ${target.pathname}; stopping`);
  }
  const wait = lastFinished + (robots?.delayMs ?? 1500) - Date.now();
  if (wait > 0) await sleep(wait);
  const started = Date.now();
  const response = await fetch(target, { headers: { "User-Agent": UA, "Accept": what === "robots" ? "text/plain" : "application/json" }, redirect: "manual" });
  const body = await response.text();
  lastFinished = Date.now();
  log.push({ at: new Date(started).toISOString(), ms: lastFinished - started, status: response.status, bytes: Buffer.byteLength(body), path: target.pathname + target.search });
  if (response.status >= 300 && response.status < 400) throw new Error(`Unexpected redirect (${response.status}) for ${url}`);
  if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}: ${body.slice(0, 160)}`);
  return body;
}

function addCandidate(picked, item, via) {
  if (!item || item.game !== "poe2") return;
  if (!picked.has(item.id)) picked.set(item.id, { via: [], item });
  if (!picked.get(item.id).via.includes(via)) picked.get(item.id).via.push(via);
}

function smallBuild(build) {
  return {
    id: build.id, title: build.title, game: build.game, class: build.class, ascendancy: build.ascendancy,
    version: build.version ?? null, tags: build.tags ?? [], description: build.descriptionMd ?? "",
    owner: build.ownerDisplayName ?? build.owner?.displayName ?? null,
    owner_creator_key: build.ownerCreatorKey ?? null,
    created_at: build.createdAt ?? null, updated_at: build.updatedAt ?? null,
    views: build.viewCount ?? null, likes: build.likeCount ?? null, favorites: build.favoriteCount ?? null,
    comments: build.commentCount ?? null, has_guide: build.hasGuide ?? null,
    follow_gate_enabled: Boolean(build.followGateEnabled), visibility: build.visibility ?? null, status: build.status ?? null,
    pob_url: typeof build.pobUrl === "string" ? build.pobUrl : null,
    pob_data: build.pobData ?? null,
    snapshots: Array.isArray(build.snapshots) ? build.snapshots.map(one => ({ id: one.id, label: one.label, title: one.title, level_range: one.levelRange ?? null })) : [],
  };
}

// Some guides put a pobzh.cn short link in pobUrl instead of the code itself. That public link returns
// the Path of Building code as plain text. Follow it only when it is pobzh.cn's own /s/ link.
async function importCodeFor(build) {
  const source = typeof build.pobUrl === "string" ? build.pobUrl.trim() : "";
  if (!source) return { code: null, kind: "missing" };
  if (shortLink.test(source)) {
    const code = (await rawGet(source, "pob-short")).trim();
    return { code, kind: "pobzh-short-link" };
  }
  if (/^https?:\/\//i.test(source)) return { code: null, kind: "unrecognised-url" };
  return { code: source, kind: "code" };
}

// Get the rules fresh from the site instead of assuming yesterday's copy still applies.
{
  const response = await fetch(`${BASE}/robots.txt`, { headers: { "User-Agent": UA } });
  if (!response.ok) throw new Error(`robots.txt HTTP ${response.status}`);
  const text = await response.text();
  const groups = parseRobots(text);
  const delay = Math.max(1, ...groups.filter(group => group.agents.includes("*")).map(group => group.delay));
  robots = { text, delayMs: Math.ceil(delay * 1000) + 300 };
  for (const pathname of ["/api/builds", "/api/builds/00000000-0000-0000-0000-000000000000"]) {
    if (!allowedFor(text, pathname).allowed) throw new Error(`robots.txt disallows the public builds endpoint (${pathname})`);
  }
  for (const pathname of forbidden) {
    const check = allowedFor(text, pathname);
    if (pathname !== "/api/admin" && check.allowed) console.warn(`Warning: robots.txt now allows ${pathname}; this script still refuses it.`);
  }
  lastFinished = Date.now();
  log.push({ at: new Date().toISOString(), status: response.status, bytes: Buffer.byteLength(text), path: "/robots.txt" });
}

await mkdir(detailsDir, { recursive: true });
console.log(`robots.txt read; crawl delay ${robots.delayMs}ms plus response time; output ${out}`);

const picks = [["recommended", 3], ["new", 3], ["popular", 4]];
const lists = {};
const chosen = new Map();
for (const [sort, take] of picks) {
  const body = await rawGet(`${BASE}/api/builds?game=poe2&sort=${sort}&page=1&pageSize=24`, "json");
  const found = JSON.parse(body);
  lists[sort] = found;
  await writeFile(path.join(out, `list-${sort}.json`), JSON.stringify({ fetched_at: new Date().toISOString(), url: `${BASE}/api/builds?game=poe2&sort=${sort}&page=1&pageSize=24`, ...found }, null, 1), "utf8");
  console.log(`${sort}: total=${found.total}, returned=${found.items?.length ?? 0}; taking ${take}`);
  for (const item of (found.items ?? []).slice(0, take)) addCandidate(chosen, item, sort);
}

// The first ten new builds shown above are all from the overseas-curator account. Include one ordinary
// community build from the recommended page when there is one, so the sample is not all a single importer.
for (const sort of ["recommended", "new"]) {
  for (const item of lists[sort]?.items ?? []) {
    if (item.owner_creator_key !== "overseas-curator") { addCandidate(chosen, item, `ordinary-community-${sort}`); break; }
  }
}
const selected = [...chosen.values()].slice(0, detailCount);
const results = [];
for (const [number, { via, item }] of selected.entries()) {
  const apiUrl = `${BASE}/api/builds/${encodeURIComponent(item.id)}?view=detail`;
  let outcome = { id: item.id, list_title: item.title, via, ok: false };
  try {
    const body = await rawGet(apiUrl, "json");
    const payload = JSON.parse(body);
    const build = payload.build;
    if (!build || build.id !== item.id) throw new Error("detail response did not match the listed build");
    if (build.game !== "poe2" || build.visibility !== "public" || build.status !== "active") throw new Error("not an active public PoE2 build");
    const kept = smallBuild(build);
    const imported = await importCodeFor(build);
    kept.pob_code = imported.code;
    kept.pob_code_source = imported.kind;
    await writeFile(path.join(detailsDir, `${item.id}.json`), JSON.stringify({ fetched_at: new Date().toISOString(), api_url: apiUrl, build: kept }, null, 1), "utf8");
    const data = build.pobData ?? {};
    outcome = {
      ...outcome, ok: true, title: build.title, class: build.class, ascendancy: build.ascendancy, version: build.version,
      owner: kept.owner, follow_gate_enabled: kept.follow_gate_enabled,
      code: Boolean(imported.code), code_source: imported.kind, code_length: imported.code?.length ?? 0,
      data_keys: Object.keys(data), parsed: Boolean(data && typeof data === "object" && Object.keys(data).length),
      levels: data.level ?? null, snapshot_count: kept.snapshots.length, snapshots: kept.snapshots.map(one => one.title),
      stages: Array.isArray(build.snapshots) ? build.snapshots.map(one => one.label || one.title) : [],
    };
  } catch (error) {
    outcome = { ...outcome, error: error.message };
  }
  results.push(outcome);
  console.log(`${number + 1}/${selected.length} ${outcome.ok ? "OK" : "FAIL"} | ${outcome.title || outcome.list_title} | ${outcome.version || ""} | code=${outcome.code ? outcome.code_length + " chars" : "none"} | pobData=${outcome.parsed ? outcome.data_keys?.join(",") : "none"} | ${outcome.error || ""}`);
}

const manifest = {
  fetched_at: new Date().toISOString(), source: BASE, user_agent: UA, robots_delay_ms: robots.delayMs,
  lists: Object.fromEntries(Object.entries(lists).map(([sort, found]) => [sort, { total: found.total, returned: found.items?.length ?? 0, seasons: found.seasons ?? [] }])),
  chosen: selected.map(entry => ({ id: entry.item.id, title: entry.item.title, via: entry.via, owner_creator_key: entry.item.owner_creator_key })),
  results,
};
await writeFile(path.join(out, "manifest.json"), JSON.stringify(manifest, null, 1), "utf8");
await writeFile(path.join(out, "requests.jsonl"), log.map(entry => JSON.stringify(entry)).join("\n") + "\n", "utf8");
console.log(`Done: ${results.filter(one => one.ok).length}/${results.length} details saved; ${log.length} HTTP requests logged.`);
