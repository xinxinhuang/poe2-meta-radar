# Performance Optimization & Weapon DPS Report

**Date:** 15 December 2026  
**Scope:** Backend SQLite/Python profiling, in-memory game-version indexing, HTTP payload compression, frontend DOM rendering on `/me`, and PoE2 weapon damage/DPS calculation.

## 1. Benchmark Summary (Before vs. After)

Measured against the live `data/radar.db` (`1.0.0.4.3`, ~106 MB) and 7 compared characters (5 saved + 2 build characters):

| Endpoint / Action | Before | After | Speedup |
|---|---:|---:|---:|
| **`GET /api/compare` (cold — first open of `/me`)** | `2,588.4 ms` | **`350.9 ms`** | **7.4× faster** |
| **`GET /api/compare` (warm — switching characters, tabs, or 8s art refresh)** | `2,584.8 ms` | **`221.9 ms`** | **11.6× faster** |
| **`GET /api/build` (warm — reloading Map/Items or moving the level dial)** | `433.1–602.0 ms` | **`134.0–147.9 ms`** | **3.2×–4.5× faster** |
| **`GET /api/build` (cold — first server request)** | `1,509.9 ms` | **`1,276.5 ms`** | **1.2× faster** |
| **`GET /api/tree` (warm — 327 KB passive tree layout)** | `26.8 ms` | **`32.3 ms` (gzipped)** | Cached in memory + compressed |
| **HTTP Wire Payloads (`/api/compare` `418 KB`, `/api/tree` `327 KB`)** | Uncompressed JSON | **`gzip` (~85% smaller)** | **~6× less transfer** |

All **231 unit and integration tests** pass (`python -m pytest`). Zero database schema migrations, URL changes, or breaking API changes were required.

---

## 2. Root Causes Identified via `cProfile`

Profiling `GET /api/compare` (~3.09 seconds, 3.04 million Python function calls) and `GET /api/build` (~0.60 seconds warm) revealed five dominant bottlenecks:

1. **Repeated N+1 full-table scans on `trade_codes` (`1,550 ms` / request):**
   `gear.compare()` created a per-request `functools.cache` around `trade.codes(db, version, pool)`. Every request queried `SELECT DISTINCT line, code FROM trade_codes WHERE version = ?` and joined `pool_mods` **32 separate times** (once per item pool), discarding the result when the HTTP response finished.
2. **Repeated `modifiers.kinds()` SQL + regex parsing (`498 ms` / request):**
   `modifiers.kinds()` re-queried and regex-parsed all special/essence/desecrated modifiers and pool tiers **25 times per request**, also discarding the cache after each request.
3. **720+ per-request `art.find()` queries & 389 `gear.base_row()` queries (`368 ms` / request):**
   Every skill gem, support gem, passive node, and worn item issued individual `UNION ALL` / `ORDER BY length(name) DESC` SQLite queries during character comparison.
4. **34,574 redundant `Character.passives` set allocations (`350 ms` / request) & repeated PoB XML unpacking:**
   `Character.passives` was a plain `@property` evaluated inside the inner loop of `character._passives()` (`~5,000` tree nodes × `7` characters = `34,574` set rebuilds and `2.09 million` generator steps). In addition, `character.load_all()` and `character.follow()` base64-decoded, zlib-decompressed, and XML-parsed every character file on every API call.
5. **Unnecessary loot-filter parsing & build quote reviews on warm requests (`410 ms` / request):**
   `web.subject()` re-read and regex-parsed the 477-rule `.filter` file on every request — including `/api/compare`, `/api/plan`, and `/api/tree`, which never use filter rules. On `/api/build`, `view.overview()` re-ran all 132 `builds.review()` SQLite quote checks (`246 ms`) and 283 filter drop judgments (`163 ms`) every time the player moved the level slider.

---

## 3. Optimizations Applied

### 3.1 Process-Wide Versioned Indexing for Game Facts
Because game facts (`trade_codes`, `mods`, `pool_mods`, `art`, `passive_nodes`, `passive_links`) only change when a new PoE2 patch is imported, they are now indexed in memory and keyed by `(db_path, db_mtime_ns, version)` (falling back to `(id(db), db.total_changes, version)` for `:memory:` test databases so tests remain completely isolated):

- **[`radar/trade.py`](radar/trade.py) (`codes`)**: Builds the base unambiguous trade-code map once and resolves ambiguous lines across `pool_mods` in a single indexed pass without an unindexed SQL join. Cleared automatically on `trade.update()`.
- **[`radar/modifiers.py`](radar/modifiers.py) (`kinds`)**: Caches parsed `Kind` tuples and regex roll ranges both for special modifiers (`_special_cache`) and per item pool (`_pool_cache`).
- **[`radar/art.py`](radar/art.py) (`find`)**: Loads all artwork rows for the active game version in a single `SELECT` and serves `art.find()` from an `O(1)` dictionary lookup (`_art_index` + per-connection fast path `_art_conn`). Cleared automatically on `art.import_paths()`.
- **[`radar/gear.py`](radar/gear.py) (`base_lookup`, `base_row`)**: Pre-indexes `bases` once at the start of `gear.compare()` by `id`, exact `name`, and substring fallback for magic items, replacing ~390 individual SQLite queries with one query.
- **[`radar/view.py`](radar/view.py) (`tree_layout`)**: Caches the 327 KB passive-tree node/link coordinate dictionary per `(db_path, version, node_count)`.

### 3.2 Character Unpacking & Passive Set Caching
- **[`radar/character.py`](radar/character.py)**:
  - Changed `Character.passives` from `@property` to `@cached_property`, eliminating 34,500+ set reconstructions per comparison.
  - Added mtime/size-aware caches (`_saved_cache` and `_follow_cache`) in `_load()` and `_read_followed()` so unchanged `.json` / `.txt` PoB exports are unpacked and XML-parsed once, while any updated character file on disk invalidates its entry immediately via `(path, st_mtime_ns, st_size)`.
  - Batched `_resistances()` across all compared characters so the passive-tree resistance query against `game_texts` runs **once** per comparison instead of once per character.

### 3.3 Cached Build Reviews, Filter Rules, and Verdicts
- **[`radar/neversink.py`](radar/neversink.py) (`parse`)**: Memoizes parsed `list[Rule]` by filter text content (`_parsed_cache`, bounded to 8 entries) so unchanged `.filter` files are not regex-parsed on every HTTP request.
- **[`radar/view.py`](radar/view.py) (`Subject`, `prepare`, `_verdicts`, `overview`)**:
  - `view.prepare()` stores `report=builds.review(...)` and `verdict_cache={}` on the cached `Subject`.
  - Moving the level slider on `/` or `/items` reuses the cached quote-verification report and `(filter_id, base_id, level, rarities)` verdicts instead of recomputing them.
- **[`radar/web.py`](radar/web.py) (`subject`)**:
  - Added `with_filter: bool = True` to `subject()` and passed `with_filter=False` on `/api/compare`, `/api/plan`, and `/api/tree` so character and tree endpoints never touch the game's filter folder.

### 3.4 SQLite Memory Pragmas & HTTP GZip Compression
- **[`radar/db.py`](radar/db.py) (`connect`)**: Added `PRAGMA temp_store = MEMORY` and `PRAGMA cache_size = -32000` (~32 MB page cache per connection) to keep hot B-tree pages in RAM without changing SQLite journaling or durability.
- **[`radar/web.py`](radar/web.py)**: Added FastAPI/Starlette `GZipMiddleware(minimum_size=1000)`, compressing large JSON responses (`/api/compare`, `/api/tree`, `/api/build`, `/api/items`) by ~80–88%.

### 3.5 Frontend DOM Optimizations on `/me`
- **[`radar/me.html`](radar/me.html)**:
  - Scoped `markMain()`'s `TreeWalker` with `NodeFilter.FILTER_REJECT` to skip `<svg>`, `<output>`, `.mods tbody`, and `.skills tbody`, avoiding thousands of text-node regex checks across large modifier and gem comparison tables.
  - Updated `markPlanned()` and weapon DPS baseline cards (`data-dps`, `data-pdps`, `data-baseline`) so clicking or editing a weapon DPS baseline updates only the `#plan` panel and card highlights in place without redrawing the Gear table.

---

## 4. Weapon Damage & DPS Calculation (Reference)

Path of Building exports omit pre-rolled weapon damage/DPS lines because PoE2 weapon base properties are fixed per base type. Meta Radar now computes exact local weapon stats matching in-game and poe.ninja tooltips:

- **Parsed headers ([`radar/character.py`](radar/character.py))**: Preserves `Quality` and `Base Type Id` from `<Item>` blocks.
- **Local weapon formula ([`radar/gear.py`](radar/gear.py) `weapon_stats`)**:
  - Reads `physical_damage_min`, `physical_damage_max`, `attack_time`, `critical_strike_chance`, and hidden base damage conversion/addition implicits from `bases` and `mods`.
  - Sums local `#% increased/reduced Physical Damage`, `Adds # to # <Type> Damage`, `#% increased/reduced Attack Speed`, critical chance modifiers, and alternate-quality modifiers across runes, implicits, and explicits.
  - Applies PoE2's multiplicative quality bonus (`× (1 + quality / 100)`) to physical damage, rounds min/max hit damage and `APS` (`2` decimals), and derives `pDPS`, `eDPS`, and `DPS`.
- **DPS-based trade searches ([`radar/gear.py`](radar/gear.py), [`radar/trade.py`](radar/trade.py), [`radar/me.html`](radar/me.html))**:
  - `Find ≥ X DPS` and the planner's **Weapon DPS baseline** emit `equipment_filters` (`dps` / `pdps`) on the official PoE2 trade site and automatically omit redundant local damage prefixes/attack-speed rolls from the stat filter count unless explicitly starred (`★`).
