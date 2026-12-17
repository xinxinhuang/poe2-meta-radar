# pobzh.cn public-build evaluation — 2026-12-16

Small, manual sample to decide whether pobzh.cn (流放者营地) is a usable source for Meta Radar. **Not wired into the app or the scheduled collector.** Raw sample data is local under `data/raw/pobzh_eval/` (ignored by Git).

## Access and evidence

- `https://pobzh.cn/robots.txt` (read 2026-12-16) allows public pages, sets `Crawl-delay: 1`, and disallows `/char-export`, account/editing/admin paths, favorites, settings and notifications. The script refuses those paths even if robots changes to allow them.
- Site rules (`/api/announcements/site-rules`) are about posting, comments, reposts, moderation and account penalties. They ask reposts to attribute source and author. No crawler/API licence was found; public robots permission is not a formal data licence. Keep this for local analysis and do not republish raw codes or builds.
- Sample script: `scripts/pobzh_evaluate.mjs`. It reads robots again, waits `1300ms + response time` between requests, checks the host and protected prefixes, uses a descriptive User-Agent, and does not authenticate.
- 17 HTTP requests: robots, three public list pages, 11 public build details and two public `/s/<id>` short-link resolutions. `requests.jsonl` records status, bytes and path.
- The public SPA calls `GET /api/builds?game=poe2&sort=…&page=…&pageSize=…` and `GET /api/builds/<uuid>?view=detail`. A detail includes metadata, `pobUrl`, parsed `pobData`, and optional `snapshots`. The script keeps only fields needed for evaluation; it drops fields such as `ownerEmail` and viewer/account data.

## List quality

The API reports **164 public PoE2 builds** in total. Each of the three list sorts returned 24 entries on page 1:

| Sort | Entries by “国际服构筑精选” | Distinct owners | Seasons shown |
|---|---:|---:|---|
| new | 23 / 24 | 2 | all 瓦尔克拉斯征服者 |
| recommended | 22 / 24 | 3 | all 瓦尔克拉斯征服者 |
| popular | 12 / 24 | 12 | current + older 奥杜尔秘符 / 0.5 / 旋风1.0 |

“国际服构筑精选” describes itself as automatically selecting and translating overseas PoE1/PoE2 builds and strategies from Maxroll, YouTube and pobb.in. So **“new” is mostly a curated/imported guide feed, not a stream of original Chinese ladder characters**. The site is a BD/guide community, not a character leaderboard. All 57 unique entries seen on those three pages had `follow_gate_enabled = 0`.

## 11-build detail sample

Chosen from the top of recommended/new/popular plus the two ordinary current-season authors visible there. All 11 were active public PoE2 builds and all exposed a usable PoB code after the documented public fields were read.

- **11 / 11** codes were decoded by the existing `radar.character.read`.
- **9** were direct codes; **2** were `https://pobzh.cn/s/<id>` links whose plain-text response is the PoB code (`GET`, public, robots-allowed).
- **3 / 11** had usable site-side damage stats (`totalDPS` / `fullDPS` / `combinedDPS`): 江南侯's level-97 Flameblast build, Rulic's level-75 Permafrost Bolts leveling build, and 正火战士's level-93 Incendiary Shot build. The other eight had no usable computed DPS; six were current-season “海外精选” imports with `stats: {}`.
- **2 / 11** older-season builds use a legacy code shape with no `gemId`/`skillId` on gems and sometimes no class/ascendancy fields on `<Build>`. The existing reader decodes them but counts **52 and 53 “skills”** by treating support gems as active skills, and one loses its class. These need a separate legacy adapter or must be skipped; they are not ready for current gem statistics.
- The ordinary current-season builds (Rulic and 正火战士) decoded sensibly with real trees, gems, gear and many raw stats. 江南侯's older complete export also had substantive computed stats. The six current “海外精选” imports decode to sensible trees/gems/gear but carry no calculated DPS, so importing them cannot fill a DPS chart without a PoB calculation engine.
- Rulic's build has **7 snapshot stages** with different trees/items/levels, while its top-level `pobUrl` points to the publicly resolved short link; treat staged builds separately rather than assuming one snapshot is the final build.

## Recommendation

Useful as a **manual/opt-in source of public Chinese and curated build guides with real import codes**, especially current-season community builds. Not a replacement for poe.ninja character/ladder data, and not something to schedule or crawl broadly yet:

1. Scope any future connector to public, explicitly allowlisted API endpoints and keep the crawler's rate limit and path guards.
2. Store provenance: original pobzh URL, author/curator, season/version, fetch time, short-link/code source, and whether stats came from the site or from the PoB code.
3. Validate `pobData` and raw XML before importing; mark legacy missing-ID codes as unsupported rather than feeding wrong skill counts into Meta Radar.
4. Ask the site operator before regular or larger use; robots.txt only expresses crawl preferences, not a data licence.
