# Reliability follow-up

**Date:** 15 December 2026  
**Follows:** the five highest-priority concerns in [ARCHITECTURE_AND_API_REVIEW.md](ARCHITECTURE_AND_API_REVIEW.md).

| # | Concern | Status |
|---|---|---|
| 1 | One missing GGG exchange hour blocks all later hours | **Fixed** |
| 2 | No backup and no version control | **Fixed** |
| 3 | Missing pictures retried on every run | **Fixed** |
| 4 | Rate-limit headers and GGG User-Agent wording | **Headers fixed; User-Agent remains an external confirmation item** |
| 5 | Future YouTube/Claude quota, cost and policy rules | **Guardrails recorded; neither integration is enabled** |

The full test suite passed after these changes: **161 tests**. The database schema is version 8.

## 1. GGG exchange gaps no longer block later hours

Previously, `collect_exchange()` raised on the first unavailable hour. Because missing hours are processed oldest-first, one permanently missing hour meant every later hour was never reached.

Now:

- `FetchFailed` carries the HTTP status.
- If GGG answers **404 or 410** for one hour, that hour is written to the new `exchange_gaps` table with its reason and check time.
- The loop continues with the next hour and stores newer data.
- `missing_hours()` excludes recorded gaps, so that hour is not requested on every later run.
- `radar status` and the run summary report how many hours are recorded as unavailable.

Transient failures (network errors, 5xx, format changes) are deliberately **not** recorded as permanent gaps. They still fail the job and are retried later; the fix is for an hour GGG no longer serves, which is the failure documented in GGG's API reference.

## 2. Backup and version control

### Backups

`radar/backup.py` makes a consistent copy with SQLite's online backup API. The default destination is:

```text
OneDrive\POE2 Meta Radar Backups
```

The Windows user setting `POE2_RADAR_BACKUP` overrides that folder. The newest 14 daily files (`radar-YYYY-MM-DD.db`) are kept.

The manual command:

```powershell
.\.venv\Scripts\python -m radar backup
```

The scheduled tick now creates that day's copy after a due collection if it does not already exist. The first backup was made on 15 December. A manual backup made earlier the same day is reused rather than replaced by the scheduled run.

### Version control

The project is now a Git repository with an initial commit. `.gitignore` already keeps `data/` and `.venv/` out of Git, so the large generated and private data stays in the backup location instead of Git. No remote has been configured; add one if you want the code history backed up off this PC.

The code and the data have separate protections: Git for code, the OneDrive SQLite copy for the irreplaceable price history.

## 3. Missing artwork is remembered

The new `art_missing` table is keyed by game version and artwork path. When RePoE returns 404/410 or sends something that is not WebP, the path is remembered for that version. Later runs still include it in the "not available" report but do not send another request.

A new game version starts a fresh check. Later on 15 December the 25 ascendancy icons RePoE lacked were found on PoE2DB's image CDN and fetched once, together with the ascendancy class illustrations. `art_missing` remains the backstop for any path that neither source has.

## 4. Rate-limit handling and the GGG User-Agent

The collector now reads GGG's `X-Rate-Limit-Rules` and `X-Rate-Limit-<rule>` headers. From each `hits:period:penalty` value it derives a minimum request spacing and uses the larger of that spacing and the configured two seconds. A `429` still stops the source for the local day; the stop reason now records any `Retry-After` value supplied by the server.

The User-Agent wording is **not** changed. GGG's developer policy shows an OAuth-prefixed format tied to a registered client ID. This is a public, unauthenticated exchange endpoint and the project has no registered GGG OAuth client; inventing an OAuth client ID would misrepresent the application. The current User-Agent identifies the app and the contact. This should be confirmed with GGG before public distribution, or changed if a client ID is registered.

## 5. Guardrails for future sources

YouTube and Claude are not part of the current collector:

- `youtube_data_api` remains marked **manual** in `sources.yaml`, and a test now checks that the allow-list refuses it.
- If YouTube is added later, the key belongs in a Windows user setting, not the project. Use uploads-playlist requests where possible, handle `quotaExceeded`, keep the existing no-derived-metrics rule, and handle the default data refresh/deletion requirements.
- Claude extraction is not wired into the scheduled path. Anything from YouTube comments or guide text needs an explicit opt-in decision before it is sent to a paid external API.

These are policy gates to satisfy before adding code, not features implemented here.

## Related files

- [`radar/prices.py`](radar/prices.py) — per-hour catch-up and gaps
- [`radar/collector.py`](radar/collector.py) — HTTP status, rate-limit spacing and Retry-After reporting
- [`radar/art.py`](radar/art.py) — artwork cache and missing-path memory
- [`radar/backup.py`](radar/backup.py) — consistent SQLite backup and rotation
- [`radar/db.py`](radar/db.py) — migration 8 for `exchange_gaps` and `art_missing`
- [`radar/scheduler.py`](radar/scheduler.py) — automatic-run timing
- [`README.md`](README.md) — commands and backup instructions
- [`SCHEDULING.md`](SCHEDULING.md) — automatic collection schedule
