# POE2 Meta Radar: MVP Plan

**Version:** 0.12. The current state is in [HANDOFF.md](HANDOFF.md). Steps 0 to 6 are complete. The price trends page is also done; `radar web` opens all three pages: Map, Items and Prices.
**Date:** 15 December 2026 (game version 1.0.0.4, league Conquerors of Wraeclast)
**Builds on:** Early Idea Exploration v0.1 and the v0.2 revision, both in Downloads

> **Later change:** the automatic schedule was changed after this plan was written. It now checks at logon and every 15 minutes, starts the first run of the day once 6 hours have passed since the previous run, then allows slots 6 hours apart up to 3 a day. A slot missed while the PC is off is skipped. See [README.md](README.md).

## 1. The thesis

> The product's value is not knowing what is popular. It is turning how a build works into an exact list of drops worth picking up, with the evidence for each one.

Popularity is already covered by poe.ninja, and the data behind it is closed to us. Headline items are repriced within minutes of a big video, so a tool that checks three times a day will never win that race.

The slower question is only half answered today: *"This white sword just dropped. Does any build want it, at what item level, and why?"* NeverSink's filter already highlights good bases in general. It does not say which build wants one or why. That missing explanation can come from game data, which is free and already on patch 1.0.

**So the product has to add something to NeverSink, not repeat it.**

**So the MVP puts facts first and opinions second.** v0.2 does the reverse: it starts with YouTube and Reddit sentiment and leaves bases, prices and the filter for later.

### A first test of the idea

Using only the public game data files, I looked for anything related to the Eviscerate loop:

1. Eviscerate needs Frenzy Charges. Engage grants one when it hits a **Parried** enemy.
2. The guides I found give two ways to get Parried: the unique sword Greentusk, or a one-handed sword with a buckler.
3. The game data shows a third candidate. **Balanced Longsword** (level 79) and **Flourished Longsword** (level 33) are ordinary two-handed swords whose built-in modifier grants a two-handed Parry.

**Step 0 correction:** Balanced Longsword is not overlooked at endgame. NeverSink's 1.0.0a filter already lists it among its 70 top bases at item level 82 and above, in a subdued style. Flourished Longsword, the levelling version, is not named anywhere in the Regular filter. What the tool can add is the reason (two-handed Parry for this build) and the levelling base.

**Step 2 correction:** Parry is far more common than the guides suggest. The full import shows it built into 23 one-handed sword bases (while in the off-hand), 97 buckler and targe bases, the Parrying Dagger (off-hand) and these two longswords. So the longswords are one route among several, not a special find. Their only clear difference is giving Parry on a two-hander. The game files have no display text for these modifiers, so this was first read from their internal names.

**Step 4 update:** The skill data confirms it. The game has a separate two-handed sword Parry that "Inflicts Parried on Hit". How it feels to play is still untested.

None of the guides I found mention either base. **This is an untested hypothesis, not a recommendation.** It may be clunky, already known or useless, and it does not copy Greentusk's effect, where Engage applies Parried by itself. It is still the kind of lead the product should produce, and no scraping was needed to find it.

Greentusk shows the other half of the thesis. Its poe.ninja price has fallen **86%** in the three days since it was first tracked, to about 0.19 Divine with 9,650 listings. The headline item was priced in before a tool like this could have helped.

## 2. Where I disagree with the documents

| # | The documents say | My view | Change |
|---|---|---|---|
| 1 | Start with creator-versus-player sentiment (v0.2) | This is the noisiest and most restricted data. Game data and prices are cleaner and free. | Facts first, opinions in Step 8 |
| 2 | Auto-Rank, such as "B+ 76/100" | 5 to 10 videos cannot support a two-digit score. It would look precise and be wrong. | Show claims, counts and quotes. No overall score. |
| 3 | A creator/player gap means a "bait build" | It may only mean different budgets. People with problems also comment more. | Call it "disputed" and record the budget and conditions |
| 4 | Track views per hour and similar momentum | YouTube's API policy bars creating "new or derived data or metrics" and storing public statistics beyond 30 days. | List new uploads only. No velocity score without YouTube's permission. |
| 5 | Show build popularity and growth | No permitted source today. poe.ninja's build API is internal, and GGG is not processing new API applications. | Drop from the MVP |
| 6 | "Greentusk versus a rare two-handed sword" | They do different jobs. Greentusk is a one-handed sword that feeds the charge loop; the two-hander deals the damage. Guides use both, in different weapon sets. | Model each item by its job in the loop |
| 7 | Research Amor Mandragora | First dropped, because no 1.0 Eviscerate guide seemed to use it. That was wrong: two do, for the Skill Speed it gives after a Ferocious Roar. | **Added 15 Dec** as the "Warcry swap" route |
| 8 | Hidden Gem Index with six weights | The weights are guesses, so the score would be too. | Use plain yes/no rules with reasons |
| 9 | Leave the loot filter until late | A full filter studio should wait. A filter of about 10 rules is cheap and is the quickest real test in-game. | Small filter in Step 7 |
| 10 | Poll every 15 to 30 minutes (v0.2) | Your three checks a day are enough for this thesis. | First check of the day, then 6-hour slots, at most 3 a day |

**What I would keep:** one build first, facts kept separate from opinions, conditions instead of flat lists, a source on every claim, no graph interface yet, and no FilterBlade clone.

## 3. Scraping: what we can and cannot do

Three runs a day is a sensible pace, but **a slow pace is not permission**. Some sites forbid automated collection at any speed. The good news is that the MVP barely needs scraping. The verdicts below are also in [sources.yaml](sources.yaml), which the collector must obey.

| Source | Gives us | Finding | MVP use |
|---|---|---|---|
| RePoE game data | Bases, modifiers, gems, uniques | Public files, version 1.0.0.4. Tested. | **Automatic** |
| GGG Currency Exchange | Official hourly trade data for currency, essences, runes, gems and more | Public, no login. Tested: 696 items in our league, all matched to names. | **Automatic** |
| poe.ninja economy | Unique item prices, such as Greentusk | Docs allow public use of economy data. Unique prices tested. No category for PoE2 white bases. | **Automatic** |
| NeverSink filter | What players already see highlighted | Public GitHub files. Tested. | **Automatic**, for comparison only |
| YouTube Data API | New uploads from chosen creators | Official. Needs your free API key. The daily quota is far more than we need. | **Automatic, Step 9** |
| Mobalytics guides | Creator builds | Answers our client with a bot check, so automated access is refused. | Manual: you open the guide and paste |
| Reddit | Player feedback | Third-party reports say new API apps need approval and personal projects are rarely approved. | Manual paste |
| Official trade site | Prices for rare items and white bases | GGG does not allow use of undocumented website APIs. | Manual lookup |
| Maxroll | Guides | Its robots.txt notice prohibits scraping and AI use without written permission. | **Never automated**; read it yourself |
| poe.ninja builds | Popularity | Internal API, not for third parties. | **Not used** |

### The in-house collector

One small collector with a separate adapter per source:

- Starts its first run when the PC becomes available, then offers slots **6 hours after that first start**, at most **3 a day**. A slot missed while the PC is off is **skipped**; data the exchange missed is still caught up by the next run.
- Loses no exchange data between runs, because GGG publishes every hour as its own file.
- Reads a source list marking each site `automatic`, `manual` or `blocked`, and refuses anything not marked `automatic`.
- Identifies itself honestly, sends one request at a time, and skips files that have not changed.
- Stops for the day when a site answers "forbidden" or "too many requests".
- Never uses proxies, fake browsers, logins or CAPTCHA workarounds. If a site needs those, it has said no.

## 4. The stack

| Part | Choice | Why |
|---|---|---|
| Language | Python 3.12 | Already installed; strong for data work |
| Fetching | `httpx` | Simple, with good timeout and caching control |
| Data checks | `pydantic` | Catches a changed source format before it enters the database |
| Storage | SQLite, one file | No server; easy to back up |
| Interface | FastAPI and plain HTML templates, local only | Enough for cards, tables and an approve button |
| Schedule | Windows Task Scheduler | Built in, and can catch up missed runs |
| AI extraction | Claude, behind a small replaceable interface | Only in Step 8; every result needs your approval |
| Browser automation | None | No approved source needs it |

## 5. The MVP

**Scope:** one build (Duelist, Master at Arms, Eviscerate / Engage), one league, one user, running on your PC.

**It answers three questions:**

1. How does this build work, and what job does each item do?
2. Which bases and modifiers does it want, and at what item level?
3. An item just dropped: does this build want it, and why?

### Steps

Each step must pass its check before the next begins.

| Step | Build | Done when |
|---|---|---|
| **0. Source check (done)** | Confirm poe.ninja's unique-item categories, Mobalytics' access and PoE2 filter syntax | Every source is marked automatic, manual or blocked |
| **1. Foundation (done)** | Project folder, database, source list, collector shell | A blocked source is refused in a test |
| **2. Game facts (done)** | Import bases, modifiers, gems and uniques, stamped with game version | Any sword base shows its built-in modifier and top modifier tiers with item levels |
| **3. Prices (done)** | Exchange data since league launch, unique prices, three daily runs | Prices survive a missed run with no gaps in exchange data |
| **4. Build record (done)** | The Eviscerate loop as jobs: apply Parried, gain charges, spend charges, deal damage, sustain mana | Every job lists its options, conditions and source |
| **5. Base finder (done)** | Match game data against those jobs, in both directions | It finds Greentusk, the buckler route and the off-hand sword route unaided, explains each result, and marks whether NeverSink already highlights it |
| **6. Build page (done)** | One local page: loop, items by job, bases, prices, open questions | You can answer the three questions without opening another site |
| **7. Mini filter** | About 10 rules placed at the top of a copy of your normal filter (FilterBlade, Semi-Strict) | It loads in the game without errors and highlights a test drop |
| **8. Opinions** | Paste guide or comment text; Claude extracts claims; you approve or reject | At least 8 of 10 extracted claims are correct in your review |
| **9. Creator watchlist** | New uploads from 5 to 10 creators, matched to known skills and items | A new Eviscerate video appears by the next scheduled run |
| **10. Second build** | Add Cyclone using the same structure | No database redesign is needed |

**Steps 0 to 7 are the MVP.** Steps 8 to 10 decide whether it deserves to grow.

### Already answered for Step 2

Top modifier tiers on a standard two-handed sword, from the 1.0.0.4 game data:

| Modifier | Top tier | Needs item level |
|---|---|---:|
| Increased Physical Damage | 170–179% | **82** |
| Level of all Melee Skills | +5 | **81** |
| Attack Speed | 26–28% | 77 |
| Added Physical Damage | (34–51) to (58–86) | 75 |
| Critical Damage Bonus | +23–25% | 73 |
| Mana Leech | 8–8.9% | 65 |
| Chance for an additional Frenzy Charge | 30–50% | 50 |

So **82** is the item level that unlocks every top tier here. The last row is also worth studying for a build that spends Frenzy Charges.

### What Step 3 found (15 December 2026)

- The exchange history is complete: 115 hours with no gaps. The first trades are in the hour from 16:00 on 11 December, local time.
- Divine rose from about 26 Exalted in that first hour to about 203. Exalted is losing value quickly, so long trends are easier to judge in Divine.
- Against poe.ninja's currency list, 52 items came out about 5% lower in the middle case. 27 were within 10% and 44 within 25%.
- The other 8 differ by more, up to about 8 times. Several of them trade only a handful per hour, so one odd trade can set the price. Treat a price with little traded as weak evidence.
- poe.ninja's unique weapon list used 153.6 Exalted per Divine while its currency list, fetched minutes later, used 184.3. For uniques, use the Divine price; the Exalted figure can be out of date.

### What Step 4 found (15 December 2026)

The record is [builds/eviscerate.yaml](builds/eviscerate.yaml): 5 jobs, 25 options and 52 quotes, all matching game version 1.0.0.4. RePoE also publishes the wording of skills, keywords and passives, so no guide was needed as a source.

- **Greentusk's real advantage:** Parry from a shield, sword or dagger only works when an enemy hits you. With Greentusk in the off-hand, Engage applies Parried by itself.
- **Greentusk does a different job in each hand.** In the main hand it does not apply Parried; it stops hits from removing it.
- **Engage gem level 16 matters.** It then grants 3 Frenzy Charges per hit, which is the default maximum. The "additional Frenzy Charge" weapon modifier noted above is therefore probably wasted from that level, unless the maximum is raised.
- **Mana is a real cost:** one Engage and one Eviscerate cost 154 mana together at gem level 20.

### What Step 5 found (15 December 2026)

`radar find eviscerate` searches 1,009 ordinary gear bases, their modifiers and all uniques on poe.ninja's price lists. It uses only the search phrases in each job's `wants`. Removing every option from the build record gives exactly the same results.

- **All the target routes were found unaided:** Greentusk, 43 bucklers and targes, and 24 off-hand swords and daggers. It also found two two-handed swords with Parry, Flourished Longsword and Balanced Longsword.
- **New lead:** Mortuary Sword and Sanctuary Sword have the off-hand Parry and also make Parried last 1 second longer, so 3 seconds instead of 2. This is not tested in-game.
- **What NeverSink already does (Regular 1.0.0a, level 82 items):** it shows every rare base and unique the finder could check. It hides white and magic Mortuary Swords, Flourished Longswords and Greatswords. So our filter can add most on white and magic bases.
- **Your own filter is stricter:** the finder now compares with the FilterBlade filter selected in your game (Semi-Strict). At level 82 it also hides 50 of the 76 rare bases found, including rare Mortuary, Sanctuary and Flourished swords. Unidentified rares of tier 4 or higher are still highlighted.
- **Level matters in NeverSink:** a white Khanda is listed by name up to area level 75 and from item level 82, but hidden in between.

Limits:

- The search finds wording, not strength. Weapon bases are ranked only by physical damage times speed; critical chance is not counted.
- The filter is judged for a plain drop: no sockets, quality or corruption, the lowest unidentified tier, and an area level equal to the item level.
- Runeforged variants are left out. Uniques on bases that only exist as uniques, such as Makoto, have no NeverSink verdict.

### What Step 6 delivers (15 December 2026)

`radar web` answers the three questions:

| Question | Where |
|---|---|
| How does the build work? | Map page: five steps joined by what passes between them, with every way to do each step. Clicking a picture opens its card and lights its connections, and a search box finds anything in the build |
| Which bases and modifiers, at what level? | Items page, "What the build wants", by job or by item type |
| An item dropped: do I want it? | Items page, "Check a drop": type a name and an item level |

**Pictures:** items, skills and gems use the game's own art from RePoE, the source we already use for game data. Only what the build shows is fetched (109 pictures, about 1 MB), once, and it stays on this PC. The links on the map come from `uses` and `makes` in the build file, so a second build gets a map without new code.

**Your level:** both pages ask for it once and keep it in the browser. Lists, pictures and trade searches then stop at your level plus a "look ahead" dial (2 at first), and each base shows whether waiting for the next one is worth it, by plain base damage. Every base is usable from level 80, so that is the "Max" end of the dial.

**Trade site:** every unique, base and gem links to the official trade site with the search filled in. Options about a modifier search for that modifier instead. The app never requests the site; a person clicks. The link format is undocumented. Item, modifier and level-limited links were all confirmed to fill in on 2026-12-15.

**Routes:** a route joins options from several steps into one setup, with its cost, its price and what is still untested. The first is Two Greentusks. Its wording is checked against each patch like every other claim.

It also shows unique prices, what your own filter does with each item, and the open questions. The page and the `drop` command share the same code, so they cannot disagree. White, magic and rare items still have no automatic price.

### Filter syntax confirmed for Step 7

NeverSink's live PoE2 filter uses everything we need: `BaseType ==`, `Class ==`, `Rarity`, `ItemLevel >=`, `AreaLevel`, `UnidentifiedItemTier`, `HasExplicitMod`, `Quality`, `Sockets`, `Corrupted` and `Continue`.

- `Import` is in GGG's general reference, but that PoE2 filter does not use it. We will put our rules at the top of the file instead.
- A filter cannot see the modifiers on an unidentified item, so most rules will match base, rarity and item level.

### The MVP succeeds if

- In one week of normal play, it makes you pick up at least **three items you would have left behind**, and at least one proves useful or sells.
- Every recommendation shows its reason, source and game version.
- It tells you plainly when it does not know a price.

### Stop and rethink if

- The base finder only repeats what the top guides or NeverSink already show.
- White-base prices take so much manual checking that you stop doing it.

## 6. Main risks

| Risk | Response |
|---|---|
| The league is four days old and hotfixes are frequent | Stamp every fact with its version; flag the build for review on each update |
| White and rare bases have no price feed | Show "wanted by this build" separately from "worth money"; record manual price checks |
| Price sources may disagree | Show the source and time beside every price; do not blend them |
| RePoE is a community project and could lag behind a patch | Keep the last good copy and show its version on the page |
| poe.ninja can change without notice | Official exchange prices continue without it |
| Extracting claims from YouTube comments may count as derived data | Keep comments out of automatic collection until this is settled |

## 7. After the MVP

In order of likely value: more Master at Arms builds, demand shared across builds, the in-game Build Planner (GGG documents a `.build` file format that other tools can write), then trend tracking if YouTube or GGG access opens up. The visual graph comes last.

## 8. Evidence

Tested directly on 15 December 2026:

- [RePoE PoE2 game data](https://repoe-fork.github.io/poe2/)
- [GGG API reference](https://www.pathofexile.com/developer/docs/reference), including Currency Exchange
- [GGG developer policy](https://www.pathofexile.com/developer/docs) and [file formats](https://www.pathofexile.com/developer/docs/game)
- [poe.ninja API reference](https://poe.ninja/docs/api) and its PoE2 unique weapon prices
- [NeverSink filter for PoE2](https://github.com/NeverSinkDev/NeverSink-Filter-for-PoE2), version 1.0.0a
- [YouTube developer policies](https://developers.google.com/youtube/terms/developer-policies), section III.E.4, and [quota costs](https://developers.google.com/youtube/v3/determine_quota_cost)

Read through a page-reading tool:

- PoE2DB: [Greentusk](https://poe2db.tw/us/Greentusk), [Engage](https://poe2db.tw/us/Engage), [Eviscerate](https://poe2db.tw/us/Eviscerate), [Amor Mandragora](https://poe2db.tw/us/Amor_Mandragora)
- [Item filter reference](https://www.pathofexile.com/item-filter/about). This is the general page; the PoE2 page requires a login.
- [Maxroll robots.txt](https://maxroll.gg/robots.txt) and [Mobalytics robots.txt](https://mobalytics.gg/robots.txt)

Seen only in search summaries, so confirm before relying on them:

- [Reddit approval reports](https://www.activepieces.com/blog/reddit-api-access-in-2026-how-to-get-started)
- Eviscerate guides: [ThatsRealNeato](https://mobalytics.gg/poe-2/profile/thatsrealneato/builds/greentusk-eviscerate-master-at-arms-the-most-anime-build-ever), [Cyclon Definitiv](https://mobalytics.gg/poe-2/profile/cyclon-definitiv/builds/definitiv-guide-to-eviscerate-master-at-arms-1-0), [Game8](https://game8.co/games/Path-of-Exile-2/archives/650485), [Sportskeeda](https://www.sportskeeda.com/mmo/path-exile-2-eviscerate-build-guide)
