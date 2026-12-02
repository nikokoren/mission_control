# Mission Control

A TRMNL e-ink plugin ("recipe") showing the next or most recent rocket launch.

## Recipe source

This repo builds `launch.json`, hosts the rocket art, and stores the recipe's
Liquid templates, shared styles, and form fields in `markup/`. The author
supplied the editor copies on November 1, 2026; see `markup/README.md` for the
file-to-editor mapping and manual publishing instructions. A GitHub push does
not automatically update the TRMNL editor.

The imported recipe uses **TRMNL Framework CSS 2.3.7**. New layout work targets
the **latest stable framework** (the author suggested **3.4.4**, pending
verification). OG compatibility and any needed OG layout changes will be
addressed afterward. Read the templates before making layout claims, and
distinguish repository source from any later changes made only in the editor.

For layout, responsive or rocket-art-sizing questions, use the
`trmnl-framework` skill in `.claude/skills/`.

## Layout

- `markup/` - full, half horizontal, half vertical, and quadrant templates,
  shared styles, and form fields from the TRMNL recipe editor.
- `scripts/update_launch.py` - entry point. Picks which launch gets the screen,
  builds the output, writes `launch.json`.
- `scripts/cards.py` - the card builders and the slot/rotation logic.
- `scripts/facts.py` - the rocket fact pool.
- `scripts/history.py` - booster history, fleet and docking lookups, cached in
  `boosters/`. LL2 ignores a `launcher_config` filter on `/launcher/`, so the
  fleet is the whole launcher table in `boosters/_fleet.json`, filtered by
  rocket type in Python. `boosters/_pads.json` holds each pad's first launch
  year, fetched once per pad, for the pad card's lifetime total.
- `rockets/` - rocket art. Mostly PNG, a few JPEG.
- `launch.json` - **generated output, do not hand-edit.** The workflow rebuilds
  and commits it about every 15 minutes. Pre-launch it changes on every run
  because of `countdown`, and that is deliberate: TRMNL skips generating a new
  screen when a polled payload is unchanged, so a countdown computed in the
  markup from `date_ts` would freeze. Post-launch, where the countdown is not
  shown, a run that only moves it writes nothing.

Data source is the Launch Library 2 API (`ll.thespacedevs.com`).

## How the display decides what to show

Launch selection and card selection remain **pure functions of the clock**.
Trivia alone uses durable exposure history, described below.

1. `choose_target()` in `update_launch.py` picks which launch owns the screen,
   from `hours_since` the previous launch and `hours_until` the next.
   `IMMINENT_HOURS` / `FRESH_HOURS` / `QUIET_HOURS` / `STALE_HOURS` tune it.
2. `build_slots()` in `cards.py` picks the cards: two on the OG, three on
   the X (`lg=True`). Fourteen builders each return text or `None`. Each
   launch stage (`launch_stage()`: pre, flight, done, fail) has a ranked pool
   per slot in `POOLS`; a slot takes from its pool what has something to say
   and is not already shown. The rules, agreed card by card in November 2026:
   one booster-family card at a time (`booster`, `record`, `career`, `next`),
   one launch-stats card (`pad`, `cadence`), trivia never in slot A and stats
   there only as a fallback, crew holds slot B when there is a crew, and on the
   X stats and trivia sit in slot C. A qualifying mission brief holds slot A
   before and after launch, with the outcome taking priority on failure.
   Supporting cards and the lead card when no brief qualifies rotate with
   `rotation_step()`. The brief uses source text after filtering stubs,
   copied program descriptions, and known routine constellation batch copy.

## Trivia coverage

`facts.fact_pools()` supplies a canonical family key, family facts, and the
shared general bank. `FactRotation` in `scripts/fact_rotation.py` proposes a
fact without changing history. `main()` passes that candidate into the current
mission's card builder and records it only after successful payload writing
(or when the existing payload already matches) and only if a DID YOU KNOW?
slot actually contains it. Hidden cards and next-launch enrichment consume
nothing.

History is `boosters/_facts.json`, created on the first visible fact and
committed by the existing launch-data workflow with `launch.json`. It must be
retained across fresh workflow checkouts. Each pool exhausts its shuffled bag
before a repeat, with a boundary-repeat guard and stable text-derived IDs.
General facts share one bag across missions; family variants share their
canonical family's bag. Family and general selections alternate where a
family bank exists. Unknown families draw only from the general bank.

A fact holds for two hours from its first publication, or until a new displayed
mission receives a visible fact. Removed catalog entries are skipped; new
entries join the unconsumed bag. Corrupt or unsupported history is preserved
and logged, and mission generation falls back to the old stateless preview.
`get_rocket_fact()` remains available for read-only previews and tests; it does
not consume history. Coverage concerns emitted card data, not proof that a
particular device/person viewed it.

Run `python3 tests/test_copy.py` and `python3 tests/test_facts.py` alongside the
existing card/display checks. Both are included in CI.

## Three states, not two

`is_resolved()` in `cards.py` is the tense signal, and is deliberately **not**
the same as `POST_LAUNCH` mode, which flips at liftoff:

- pre-launch -> future tense
- In Flight / awaiting confirmation -> present tense, outcome unknown
- `Success` / `Failure` / `Partial Failure` -> past tense

A failure also pins an outcome card to slot A for the whole result window.

## Copy conventions

- **American English.** One exception: the `"Indian Space Research Organisation"`
  key in `normalize_org_name` keeps the British spelling because it matches
  what the API sends.
- Short sentences, closer to NASA internal comms than to marketing.
- **Agency names**: header chips use the short forms from `normalize_org_name`;
  cards use `card_org_name` in `cards.py`, which gives country-plus-acronym
  ("China's CASC", "Europe's ESA") and leaves famous or self-describing names
  alone. `org_possessive` exists because "China's CASC's" reads badly.
- **Drone ships** are named in full and called drone ships - `landing_place`
  in `cards.py`. Never surface bare `OCISLY` / `JRTI` / `ASOG` to a reader.
- Never truncate with a bare slice. Use `clip()` in `cards.py`: it prefers a
  sentence boundary and falls back to a word boundary plus an ellipsis.

## Tests - run these

    python3 tests/test_cards.py           # the checks
    python3 tests/test_cards.py --show    # print every distinct card
    python3 tests/test_display.py         # X destination panel, footer, writes

Stdlib only, no network, no framework: it walks a corpus of ~90 real API
payloads in `tests/fixtures/` plus hand-written degenerate cases. **Run it
before pushing anything under `scripts/`.** CI runs it too
(`.github/workflows/test-cards.yml`), on changes to `scripts/` or `tests/`
only, and prints the whole corpus into the job summary so a reviewer can judge
wording from the pull request.

The checks assert *properties* - punctuation, length, tense, self-consistency -
not exact strings, so rewording a card does not break them. What they cannot
judge is whether the prose reads well; that is what `--show` is for.

If you add a check, **first confirm it fails** by breaking the code in the way
it is meant to catch. A check that cannot fail is worse than no check.

## Working here

- Push directly to `main`. **Always `git fetch` and rebase first** - the
  workflow pushes to `main` every ~15 minutes and a stale push is rejected.
- **Other agents work in this repo concurrently.** Re-read a file before
  editing if the session has been long, and never assume your last-known state
  of `main` is current.
- Verify changes against live API data or the fixture corpus, never against
  payloads you invent. Fabricated input produced at least one false bug report
  in this repo's history.
- Restore `launch.json` with `git checkout launch.json` after any local test
  run; it belongs to the workflow.
- `upcoming.json` and `previous.json` are fetched inputs and are gitignored.

## TRMNL X layout (full view)

The X gets its own arrangement through `lg:` classes; the OG now has a
compact version of its footer, described below. Markup in `markup/full.liquid` targets Framework **3.4.4** (confirmed
as the current release, 2026-10-24), and every class it adds was checked
against the 3.4.4 stylesheet.

- **Info row** (BY / FOR / ON / FROM): values are `lg:description--large`,
  one step up. `xlarge` is two steps and too heavy for four fields. On the X
  BY and ON keep their width; FOR and FROM shrink in proportion to their
  length and wrap, and labels align at the top (`mc-info` in shared.liquid,
  scoped to `.screen--lg`).
- **Destination panel**: DESTINATION, `destination` (the station for an
  ISS-bound flight, else the orbit; `orbit` itself is unchanged), then
  `destination_explanation` (generic context, never mission-specific; empty
  means the block is dropped), then the rocket, then ROCKET USED. The notes
  are `PANEL_NOTES` / `ISS_NOTES` in `cards.py`, several variants per
  destination (six for LEO), at most `PANEL_NOTE_MAX` (160) characters, never opening by repeating the destination heading, shuffled
  per launch and stepped every `PANEL_ROTATE_HOURS`. Keep them clear of what
  the fact pool already says.
- **X slots**: `build_slots(..., lg=True)` gives `lg_slot_a_*` / `_b_*` /
  `_c_*`, without the cards the panel and footer already show (`dest`, and
  `docking` when the footer is a docking). The X's brief may run to
  `LG_BRIEF_BUDGET`. Slot C comes from the stage's `C` pool, mostly the
  booster card crew pushed out of slot B, then stats and trivia, so most
  launches fill three slots; slot B never sits empty above slot C.
  `slot_a_*` / `slot_b_*` keep their field names for mashups; the OG full
  view uses `og_full_slot_a_*` / `og_full_slot_b_*`, excluding a docking
  already in its footer. `tests/test_display.py` checks every rule on both
  devices.
- **Footer**: `footer_*` fields, post-launch only, chosen by `choose_footer()`
  in `update_launch.py`: a scheduled docking still ahead for this ISS-bound
  spacecraft, else the next launch with real timing (`net_precision` of
  SEC/MIN/HR, status Go/TBC/TBD), else nothing and the row is removed. A past
  docking time is not proof of docking (LL2 has no docking status), so it
  never holds the footer. This does not change `choose_target()`.
- **Writes**: `needs_write()` writes whenever a countdown that is on screen
  moved, which post-launch now includes the footer's. Expect a commit every
  run while a footer is shown.
- Docking events are matched by `launch_id` in `history.match_docking()`.

## OG full view

The OG keeps two cards and the same 500-character brief budget as the X.
Its footer shows
the next event's label, title, and countdown; the X alone shows the extra
provider/location or docking-port row. Both follow the same post-liftoff
selection, including in-flight and confirming states. A missing event gives
the row's height back. Portrait divides the remaining row between text and
rocket art. Shared styles scope these adjustments to the OG full view.

`brief_budget` in `build_slots()` controls brief length independently of
`lg=True` (three cards and X selection rules). The OG full pair passes
`LG_BRIEF_BUDGET` explicitly, keeping two cards and its existing selection
rules. There is no OG third-card variant. Briefs above 400 characters use
base description text; existing line clamps still apply. See
`markup/README.md` for the editor publishing steps.

## Quarter view

`markup/quadrant.liquid` uses native flex rows for the mission header and
next-event row in both orientations. Countdown and status badges always
use `label--outline`. The center card reads `og_full_slot_a_*` (500-character
brief budget), with a fallback to `slot_a_*` for older payloads, and shows
the card label above its text. Responsive line clamps budget the available
space. Styles are scoped under `.mc-quarter` in shared.liquid.

The rocket name is the same base size as a short mission title. A confirmed
result plus an eligible footer event replaces the rocket block with the
next-event row; in-flight and confirming states keep the rocket. Dates and
operator labels are omitted. The quarter view does not change which launch
owns the screen. Half views use the same 500-character card pair, as
described below.

## Half views

Both half views use `og_full_slot_a_*` / `og_full_slot_b_*` (500-character
brief budget), falling back to `slot_a_*` / `slot_b_*` for older payloads.
MISSION and its title share a native flex header with an outlined countdown
or status badge at the top right. Titles above 22 characters use a smaller
type tier; responsive clamps limit them to two lines in landscape, four on
OG portrait, and three on X portrait.

The horizontal half puts two labeled context cards beside a divided rocket
column. The rocket uses the top row's full height, with ROCKET USED and its
name below the image; portrait stacks the context cards. The vertical half
stacks context and art, showing one card on OG landscape and two on X or
portrait. An intentionally empty rocket image gives its space to context
and enables the second card on OG landscape too. Art uses contain sizing,
bottom alignment, and automatic image rendering to retain fine strokes.

Both keep the rocket caption when a next-event footer appears. As in the
quarter view, this requires a confirmed result and an eligible event. The
footer spans the full width with the full view's heavier divider, event
title at left, and COUNTDOWN plus an outlined timer at right. Launch events
are labeled NEXT MISSION across all views; docking retains its own label.
Shared styles are scoped under `.mc-halfh-panel` and `.mc-halfv`.

## Design work queued - TRMNL X

Observed on a real TRMNL X (2026-10-17), not in preview: **the top is cramped
and there is a lot of empty space below it.** The X is 1040x780 against the
OG's 800x480, so its columns are proportionally much taller. Anything sized by
width - which is most of this layout, built for the OG - keeps its original
proportions and leaves vertical slack underneath. Same root cause as the
rocket-art problem in the `trmnl-framework` skill; fixing one may inform the
other.

- **Rework the BY / ON / FROM line further.** On the X the text is one step
  bigger and long FOR / FROM values now share the width instead of one
  squeezing the other, but it is still the OG's single row; the OG row
  still has the squeeze. Long agency names could also use LL2's agency
  abbreviation (not in the fixtures yet). The data side is here: `provider` (short form from
  `normalize_org_name`) and `location_str`, assembled at
  `update_launch.py:401` as `"{pad} @ {location}, {country}"` - e.g.
  `SLC-40 @ Cape Canaveral SFS, USA`. The arrangement is in
  `markup/full.liquid`. Worth deciding whether the X should stack or re-flow
  these rather than reuse the OG's single row.
- **Rethink the top bar and the left-side text fields** (exploratory, not
  decided). The whole upper-left block was composed for the OG's 800x480 and
  may want a different arrangement at `lg:` rather than a scaled one.

- **Half and quadrant views: usage data, not a verdict.** The author shared
  the ISS Tracker Map recipe's view counts (224 installs, November 2026):
  Full 201, Half Vertical 12, Half Horizontal 8, Quadrant 8. That is usage,
  not demand: people may pick the full view because the smaller views are
  weak, not because they do not want a mashup. Do not read it as "the small
  views do not matter". Better evidence before deciding how much effort they
  get: this recipe's own view counts, the split on other recipes whose small
  views are known to be good, and a look at how bad the current half and
  quadrant layouts actually are. Until then, the full view goes first only
  because it is where the X work already is.

For both, read `markup/full.liquid` and `markup/shared.liquid` before proposing
changes. The framework's responsive prefixes
(`sm:` / `lg:` / `portrait:`) allow a genuinely different arrangement per
device, not just a rescaled one; see the `trmnl-framework` skill.

## Upper-stage returns - to design (found 2026-11-14)

Starship Flight 15 (Nov 13): Booster 22 aborted before its landing burn and
splashed down in the Gulf, but Ship 42 flew 22.5 hours and returned to the
pad at Starbase on Nov 14 ~21:20 UTC. The display never showed it. Gaps:

- **Data is there, unused.** LL2 records the upper stage's own landing at
  `rocket.spacecraft_stage.landing` (attempt, success, description, location,
  type RTLS) plus `spacecraft_stage.mission_end`. `cards.py` and the art
  logic read only `launcher_stage` (the booster).
- **No art for it.** `get_rocket_image_url` picks `_landed` or the empty pad
  from the booster's landing. There is no drawing of a returned ship, and a
  failed booster plus a returned ship currently shows an empty pad.
- **Timing.** The return can come hours or days after liftoff (SpaceX plans
  may stretch it). By then `previous.json` (limit 1) has moved on to newer
  launches, so `choose_target()` never revisits the flight. Needs a rule for
  bringing a launch back when its return lands; do not invent hold times
  without the author.
- **Stale prose.** LL2's mission description is written before flight
  ("first ever to attempt returning...") and not updated after.

Decide the design with the author before building: card wording, art, and
whether and how long a return reclaims the screen.

## Failure screens - to design (found 2026-11-16)

The first failure seen on the display (Vulcan VC6L, Amazon Leo LV-01,
2026-11-15) did not convey its impact. Full design review, with findings for
every view, device and orientation and ranked ideas:
`docs/failure-screen-review.md`. The main causes, all verified in the code:

- **Status styling is upside down.** `full.liquid` gives `Success` the solid
  `label--inverted` chip and `Failure` the weaker `label--outline`; the half
  and quarter views outline every status, so failure looks like success.
- **Trivia beside a failure.** `OG_B_FALLBACK["fail"]` in `cards.py` includes
  `fact`, so DID YOU KNOW? sits next to the failure on the OG and every half
  view. The X shows the future-tense pre-flight recap instead.
- **Blank art.** `rockets/empty.png` is fully transparent, so the "empty pad"
  is an empty column that reads as a broken image.
- **The footer outweighs the failure.** Its countdown chip is as large as
  the FAILURE chip, under the heaviest rule on screen.
- **The outcome sentence has no subject** ("The launch failed."): it does
  not say which vehicle or what payload.
- **It holds the screen like a success:** `FRESH_HOURS` / `STALE_HOURS`.

Cheap first steps proposed: invert the failure chip in every view, drop
trivia on failure, name the vehicle and payload in the outcome sentence, and
treat `empty.png` as no art. Open questions for the author are listed at the
end of the review (how loud, how long, footer, payload wording, art,
partial and crewed failures); decide those before building.

## Known open items

- Rotation is keyed to `hours_until`, so a launch that slips jumps backward
  through the tiers.
