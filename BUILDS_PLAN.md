# Builds plan: from one build to any build

Written 16 December 2026, revised the same day after a review of the code. Steps A0, L, A, B, C and D were approved on 16 December; the table under Steps says what is done. It replaces Step 10 ("a second build: Cyclone") in [MVP_PLAN.md](MVP_PLAN.md).

## The goal

1. See at a glance which builds people publish for each ascendancy, and which are rising.
2. Open any of them, not only Eviscerate.
3. Load a character that plays something new and have the app explain it, or say what it still needs.

## What was wrong before step A

- `web.py` has one fixed build: `BUILD = "eviscerate"`. Every page is about it.
- A character is always compared with the two Eviscerate creators when nobody else is chosen. lucawzz (level 96, Sunder, Master at Arms) loads, but is told to add Eviscerate and Engage, buy two Greentusks and follow the Eviscerate ascendancy path.
- `builds/eviscerate.yaml` is 1,239 lines written by AI with hand-checked sources. That does not scale to hundreds of builds.
- The Items page is fixed to Eviscerate too: its list comes from `/api/build` and its lookup from `/api/drop`, both of which use the one build.

## What a build is

**A main skill on an ascendancy**, such as Sunder on Master at Arms. A loaded character already tells us both: Path of Building names the skill its damage is for. A character can have a clear skill and a single-target skill, so the main skill is still a guess; the player can correct it. The correction is kept with the saved character, not in a build file.

A build is known by the game's own ids for the skill and the ascendancy, not by the names on the cards. Two spellings of one skill must not become two builds. A build file will name the key it belongs to; `eviscerate.yaml` will name Eviscerate on Duelist1. Display names are only for the page.

On the published list, 142 of 144 skill headings match a skill in the game data; "Companion" matches none, and "Uncategorized" is the site's heading for videos without a skill. Many names, such as Spark, belong to several ids: the gem, what it triggers, or its totem. All the ids with one gem name count as the same build, so no hand-made table is needed. A heading that matches nothing is kept in the record and shown as unmatched, never guessed.

A video that names only a class (49 of 691, such as "Shadow") is listed under that class and counts for no ascendancy and no top 3.

A build has one of three depths, and the page always says which:

| Depth | Comes from | Shows |
|---|---|---|
| **Listed** | The published list | Skill, ascendancy, how many creators, how new, links to the videos |
| **Basic** | At least one character, no AI | What they share: skills and supports, uniques, weapon sets, passives and kinds of points, with the game's own wording |
| **Full** | Basic, plus AI | How it works and why, as the Eviscerate page does now |

## The pages

`Builds` (was Map) · `Items` · `Prices` · `Characters`

**Builds, the top level**

- A menu of classes and their ascendancies.
- For the chosen ascendancy, or all: the **top 3** builds, then **new or rising** ones, then the rest.
- Each card shows its depth, the number of creators and the number of characters we hold.
- Your own characters' builds come first.
- A tie at the cutoff is shown together, or broken by a rule written on the page. It is not settled silently.
- A search box, and every build has its own address so the overview can link to it.
- This page reads only the list. It never prepares every build.

**One build.** Today's Map page, with sections that appear only when there is something to put in them. Every build has the same address. A build with only a listed page, or with no basic data yet, says so; it never falls back to Eviscerate.

**Items.** The Items page answers "what should I pick up for this build", so it follows the build being looked at. It either sits under the build or has the same build menu as the build page. With no build chosen it never shows Eviscerate by default.

## Top 3 and rising

Count **different creators**, not videos or views. One creator posting four videos is one vote. A creator is identified by a stable id from the source, not by a display name that can be spelled two ways.

- **Top:** most creators who published the build in the current league.
- **New:** creators whose first publication of the build is inside the last 7 days, next to how many had published it before.
- A creator who published the build before the window and posts again inside it is not new.
- Only builds from the current league are counted; videos about an older league are left out. The list names the league on every card.

The list is a **record over time**, so it is kept as one:

- Each day's page is stored raw, with when it was read, and a build's first-seen date comes from those records.
- **Rising needs at least two weeks of our own daily records.** Until then the section is called **New this week**, not "rising", and does not imply momentum. Five days into a league, nearly every build is new.
- A build with five new creators and none before is new, not proven to be growing.

It measures what is *published*, not what is *played*, and the page must say so. Views are not used for the ranking.

The lists are a sample. A build with no entry may simply not have been read yet.

A one-off trial on 16 December (now day 1 of our own record: 544 cards, 691 videos, 258 creators):

| Top | Creators | New | Creators in 3 days | Before |
|---|---|---|---|---|
| Cyclone, Master at Arms | 10 | Eviscerate, Master at Arms | 9 | 1 |
| Eviscerate, Master at Arms | 10 | Viper Strike, Assassin | 6 | 1 |
| Sunder, Titan | 7 | Shrapnel Trap, Infiltrator | 5 | 0 |

Freezing Trap (Infiltrator) and Viper Strike (Assassin) also have 7. Sunder on Master at Arms has 2. The league is five days old, so nearly everything is new and "rising" says little until at least two weeks of our own daily counts exists.

## Where the data may come from

| Source | Use | Verdict |
|---|---|---|
| poebuilds.cc `/poe2/skills` | The list: one page, once a day | robots.txt allows it and only closes `/top` and `/new`. No rule against it on its About and Privacy pages; it has no terms page. **The user said yes on 16 December** to reading the list page once a day. Keep it to the list page and never walk the build pages. robots.txt allowing it is not the same as permission, so write to its owner if that seems right; do not hold up the work waiting for a reply. |
| poebuilds.cc build page | A creator's Path of Building code, for a build the user opens | Same. One page for one press, and only when the player asks for more of that build. 74 of the 691 videos link a code directly, and 180 have a build page. Both Eviscerate creators have no link on their card, and their codes came from their build pages, so a press tries the build page too. How many of the 180 hold a code is not known yet. **The user said yes on 16 December** to a page for each press, and to the second request it needs: the code is not in the page, its Copy button gets it from `/api/build-pob`. So one press is two requests, and none once we hold the code. All 74 linked codes also have a build page, so pobb.in, poe.ninja and Maxroll are never asked. |
| poe.ninja builds | Who really plays what | Still blocked. The Chrome button stays: one press, one character. |
| MetaRoad | Ladder shares | **Removed on 16 December.** Its terms forbid collecting or reusing its data "by automated or manual means" without permission. This is more than the ladder numbers: it also covers the ascendancy text, the listed guides, the header fields and the "?" source row. Record in `sources.yaml` that it was removed for its terms. |
| YouTube API | New videos | Its policy forbids making new metrics from its data, so it cannot drive the rising list. |

A source may be collected automatically only after `sources.yaml` says so. Record the decision that allowed poebuilds.cc, and the date.

## A build nobody has analysed

1. The character is loaded. The app names the build: "Sunder, Master at Arms".
2. A basic page is there at once, made from game data and characters of the same skill on the same ascendancy.
3. It says how sure it is:

| Other characters of this build | What the page may say |
|---|---|
| 0 | What this player uses. No advice. "Needs more characters", with where to get them |
| 1 or 2 | Differences, named after the player. No "most players" |
| 3 or more | Suggestions, by the rule of today: more than half must agree |

"Other characters" means the same build, in the current league: the ones saved on this PC and the published ones the build lists. The page shows how many there are and their levels. Three characters is still a small sample, so it says the count, not just "3 or more". Three level 20 characters must not read as a verdict on a level 96 one, so a character counts towards the table only within 15 levels of yours, or when both are 85 or higher. The others can still be compared by choosing them.

Passives: the game data names an effect (`stun_threshold_+% 20`) but has no sentence for it, and RePoE's file of sentences is empty for this version. The app takes the sentence from an item modifier with the same effect when only one fits, and a keystone's text from the game's glossary. The rest is shown by the files' own name, marked as such. About half of the effects have a sentence so far.

A Path of Building code does not name its league; only a poe.ninja address does. A character without one counts, and is labelled "league unknown".

4. "Find more" lists creators' versions of the same build, each loadable with one press when its card links a code or has a build page, and links to poe.ninja for ladder players. One press fetches one page for one card; it never fetches all of them. The page says how many of its cards can be tried. Most builds will not reach three characters quickly, so the page does not promise it.
5. "Analyse" asks AI for the full page.

**Same skill, other ascendancy:** Sunder on Titan may be compared for skills, supports, gear and common passives, but never for ascendancy points or the build's ascendancy path, and it is labelled. Comparisons for a basic build never invent a path from another ascendancy.

## The AI step

- It gets the basic page, the characters and the game's wording. It writes the same kind of file as `eviscerate.yaml`, marked as a draft.
- **The existing check decides what is proven, not what is true.** `builds.review` checks that the quote behind a claim is in the game's text. It does not prove the advice drawn from that quote is right. A claim that fails the check is dropped or shown as untested. A claim about what players do must come from the characters, with its count; anything else is `untested`.
- It runs when asked, never for every build. A result is kept until the game version, the characters, the model or the prompt changes; it records which model and prompt made it.
- How to run it: see the proposal below.
- The measure is a fixed set of claims from at least three builds, read by hand once, not one lucky page. Every claim must have evidence; every count must carry its characters; every reference must exist in the game data.

### Proposal for step E (16 December; E1 approved and built the same day, E2 not approved)

**Where E1 stands:** the packet, the checks, the draft page and the marking sheet are built, and the first of the three drafts (Sunder on Master at Arms) is written. Still open: the two other drafts, and the user's marks on all 30 claims.

Settled while building it:

- **Rare items are in the packet too**, as "player 1's Totemic Greatclub, weapon set 2". Much of what a build does hangs on them.
- **Facts from the code can be quoted**, such as "Player 1 has it on Sunder" or "only for weapon set 2". Without them a claim about what supports what had nothing to point at.
- **The ten claims are picked from those not marked untested**, because an untested claim already says that it may be wrong. The page shows how many are untested.
- **Real size:** the packet for lucawzz's Sunder is 69,000 letters, rules and format included, or very roughly 17,000 tokens. The estimate below was 50,000. More characters make it longer.
- **What the checks missed:** the first version of the Sunder draft passed them all and still said that an Aftershock repeats the fissure's damage, while another line of the same gem says 70% less. Claude found it by rereading the draft and corrected it, along with a few loose wordings, before it was shown. So the 30 marks measure a draft that its writer reread once. E2 has to do that rereading too, or its result will be worse than what E1 measures.

**Prove it by hand first, then decide about money.** The app prepares everything the AI may read, as one file. Whoever writes the page gets that file and gives back a draft, and the app checks the draft the same way whoever wrote it. So the quality can be measured on three builds before paying for a button.

| | What is built | Cost to run | Done when |
|---|---|---|---|
| **E1** | The packet, the checks, the draft page, and a sheet to mark claims. Claude writes the draft in a Claude Code chat when the user asks, such as "analyse Sunder on Titan". No button on the page | No API bill; it uses the plan Claude Code runs on | The measure of step E: 30 claims from three builds, 9 of 10 right |
| **E2** | An Analyse button, with the price shown before the press and a monthly limit in the app | See below | A press gives a draft that passes the same checks |

E2 starts only if E1 passes, and needs its own yes. If asking in the chat turns out to be enough, E2 is not needed.

**Ways to write the draft**

| Way | Cost per build | Verdict |
|---|---|---|
| Claude in a Claude Code chat | No API bill | **E1.** It is how the Eviscerate page was made. It needs the user to ask here, so it cannot be a button |
| Claude API, Opus 5.5 | About $1 to $1.50 | **E2.** Needs a Claude Console account, which is separate from claude.ai |
| Claude API, Sonnet 5.5 | About half of that | Try it on the same three builds in E2, and use it if it passes too |
| Local Qwen3 14B | Free | Not for the whole page: it holds 40,960 tokens, answer included, and the packet alone is about that. It could be tried on one part at a time, later |
| agy, the agent on this PC | Not checked | Not proposed. It is made to work on files by itself, which is more than this job needs |

The costs are an estimate, not a measurement: about 50,000 tokens read, 30,000 to 45,000 written with the thinking, and one round of corrections, at $4 and $20 per million tokens for Opus 5.5 (prices as of November 2026). The sizes come from lucawzz's Sunder: 36,000 characters of basic page, 25,000 of gem wording, 15,000 of glossary and a shortened Eviscerate page as the example. E1 measures the real size.

**What the AI reads:** the basic page, the wording of the gems, uniques, ascendancy points and passives these characters use, the glossary entries those texts name, and the rules. Players are "player 1" and "player 2": no names, profile links or video titles. It gets no web access, so everything it says has to come from the packet.

**What it writes:** how the build works as steps, the options for each step, what each needs and costs, setups that combine them, why the ascendancy points and main passives matter, and what it could not answer. It leaves out what it cannot know: prices, trade site codes, amulet recipes, the mini filter and guides. Those parts stay off the page.

**Checks, on top of `builds.review`:**

1. Every quote is in the game's text, as today, and every id is in the packet, not just somewhere in the game data.
2. Every number in a claim is in one of its quotes. A number that is worked out is marked as untested.
3. Who uses a thing is counted by the app from the characters. The AI never writes a count.
4. With fewer than three other characters it explains and never recommends: "player 1 takes this because", not "take this". The app adds "most players" only from its own counts.
5. The ascendancy points shown are ones a character here really took.
6. A claim that fails is sent back once, then dropped or shown as untested. The page says how many were dropped.

These catch an invented quote, number or item. They do not catch a wrong conclusion from a right quote, which is why 30 claims are read by a person.

**What the user sees:** the draft looks like the Eviscerate page with a "Draft by AI" label instead of "Full page", how many characters it is from, the date and model, and a Remove button. Nothing in it changes the filter in the game folder. Drafts stay in `data/`, not in Git, and the page says when the game or the characters have changed since.

**The measure:** Sunder on Master at Arms (lucawzz is here), Sunder on Titan and Shadow Assault on Assassin (2 and 3 creators link a code). They are three ascendancies of three classes, and none has a file to copy from. The user loads the last two with Load. Ten claims of each, picked at random by the app, are shown beside their quotes to mark Right, Wrong or Can't tell; "Can't tell" counts as wrong. Claude does not mark its own claims.

## What the code will need

- One fixed build and one prepared thing per request cannot serve hundreds of builds. Split the cheap catalog and counts from preparing a build; prepare a build only when it is opened, and keep it until its data changes.
- A build's own address, and the same key passed through the build, drop and items endpoints.
- The comparison code assumes a build file (`s.build`). A basic build has none, so it must work without one. Most of what a basic page needs already exists in `character.compare` and `gear.compare`.
- Saved characters need a stored main-skill correction, and the existing Eviscerate build file needs an alias to its key so the current page does not change identity.

## Steps

| Step | Build | Done when |
|---|---|---|
| **A0. Remove MetaRoad** (done 16 Dec) | Delete its numbers, its quoted text and the guides that point at it; make the ladder fields optional; record the source as rejected | No MetaRoad numbers, links or guide entries remain, and the "?" panel no longer names it. Yelloxin's page otherwise checks out |
| **A. Any build fits** (done 16 Dec) | Builds tab; build no longer fixed in the code; builds known by game ids; a character's own build is recognised, with a stored correction; compared with the same build only | lucawzz gets no Eviscerate advice, and Yelloxin still resolves to Eviscerate and keeps every section not from MetaRoad |
| **L. Keep the list** (done 16 Dec) | With the user's yes: one raw snapshot a day of poebuilds.cc's list; creator id, skill, ascendancy, date and whether a code is linked | A day's page is stored once and read again without adding it twice. A build's first sight is findable by date. No build page is fetched automatically |
| **B. Basic page** (done 16 Dec) | Made from characters and game data, with the count and levels, working without a build file | lucawzz has a Sunder page without AI, saying it needs more characters |
| **C. Builds overview** (done 16 Dec) | Ascendancy menu, top 3, new/rising, all builds, search, your own first, an address for each build | Two presses from the home page to any listed build. A tie at the cutoff is shown or broken by a written rule. New is not called rising until 14 days of snapshots exist |
| **D. Find more** (done 16 Dec) | One press loads a creator's version when its card links a code or has a build page; a press fetches one page for one card | A Sunder card with a code loads without pasting anything, and the page says how many of its cards have codes |
| **E1. Analyse, by hand** (built 16 Dec, not measured yet) | The packet, the checks, the draft page and the sheet to mark claims; Claude writes the draft when asked in a Claude Code chat | A fixed set of at least 30 claims from three builds: 9 of 10 hold up when read by hand, every claim carries evidence, every count carries its characters |
| **E2. Analyse, as a button** (only if E1 passes) | The same through the Claude API, with the price shown and a monthly limit | A press gives a draft that passes the same checks, and the limit stops a press |

The order is A0, L, A, B, C, D, E1, E2. A0 is separate so the MetaRoad data leaves the files before the rest is built; the Git history still has it, and the repository is private. L needs nothing from A, and every day without it is a day the "rising" list comes later, so it goes second. B before C, so that opening a build from the overview leads somewhere.

## Not now

- Tier lists or a "best build" score. We have no honest measure for it.
- Analysing every build ahead of time.
- Any automated reading of poe.ninja characters.
- Crawling poebuilds.cc's build pages in bulk.
- Comparing different skills, except the labelled same-skill other-ascendancy case above.
