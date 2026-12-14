# Rodeo Control — Draws, Scoring & Broadcast Graphics Export

A local desktop app for running rodeo draws and scoring, with continuous XML
export for lower thirds and leaderboards (built for vMix and Ross XPression).

All data is stored permanently in a local SQLite database file
(`rodeo_data.db`) in this folder. Closing the app, restarting your computer,
or coming back on day 3 of a multi-day rodeo does **not** lose anything — the
data stays until you explicitly delete it.

## 1. First-time setup

1. Install Python 3.10+ from https://python.org.
   - **Windows:** check "Add Python to PATH" during install.
   - **macOS:** the installer from python.org is recommended over the
     system Python. If you use Homebrew instead, `brew install python`.
   - **Linux:** most distros already have Python 3; if not,
     `sudo apt install python3 python3-pip` (Debian/Ubuntu) or your
     distro's equivalent.
2. Get the code: clone this repo (`git clone <repo-url>`), or use GitHub's
   green **Code → Download ZIP** button, or grab the latest zip from the
   [Releases page](https://github.com/stephentreiber/rodeo-control/releases)
   (this one is named plainly `rodeo-control.zip`, with no version in the
   filename, so extracting it gives a permanently-named `rodeo-control`
   folder that later in-app updates won't make stale). Unzip it wherever
   you'd like.
3. **Windows:** double-click `install.bat` once.
   **macOS/Linux:** open a terminal in this folder and run:
   ```
   chmod +x install.sh run.sh
   ./install.sh
   ```
   (the `chmod` only needs to be done once, the first time)
4. **Windows:** double-click `run.bat` any time you want to start the app.
   **macOS/Linux:** run `./run.sh` any time you want to start it.
   Either way, your default browser opens to the control interface
   automatically.

To stop the app, close the console/terminal window it opened (or press
Ctrl+C).

**Updating to a new version:** open **Settings → Updates** in the app and
click **Check for Updates**. If a newer version is available, its release
notes are shown along with a **Download & Install Update** button — clicking
it downloads and installs the update automatically, without touching your
`rodeo_data.db` or anything in `exports/`. Fully close and restart the app
afterward (the app caches its pages in memory while running, so the update
won't actually take effect until you do). This requires an internet
connection; if the machine you're running on doesn't have one, grab the
latest release manually from the
[Releases page](https://github.com/stephentreiber/rodeo-control/releases)
and drop it in over the old folder instead.

## 2. How it works

- **Competitors** — add everyone competing once (name, hometown, sponsor,
  partner for team events, draw animal/stock, notes). These fields are
  reusable across every event/round they're entered in. Name, hometown,
  partner, and draw animal are automatically forced to ALL CAPS as you
  type them (e.g. `jake wright` → `JAKE WRIGHT`, `red deer ab` →
  `RED DEER, AB`) so typing quickly in any case is fine —
  sponsor and notes are left exactly as typed.
- **Events** — create an event, either picking a standard rodeo event from
  the suggestions or typing any custom name (for your agriculture events).
  Each event is **Judged** (0–100, highest wins), **Timed — seconds**
  (lowest wins), or **Timed — minutes:seconds** (lowest wins; enter times
  like `1:23.45`, plain seconds also work). Import auto-detects a scoring
  type, but it's just a guess — change it any time from the **Dashboard**
  with the dropdown next to each event; it re-formats existing scores
  immediately without touching the underlying data. Every event you create
  shows up as a tab; those tabs (and each event's round tabs) stay pinned
  to the top of the screen as you scroll, so switching between them never
  requires scrolling back up.
- **Rounds** — each event can have as many rounds (go-rounds) as you need —
  Round 1, Round 2, Short Go, Finals, whatever you want to call them. Rounds
  show up as sub-tabs under their event, plus an **All Rounds** tab that
  lists every competitor across every round of that event on one page (handy
  for a quick full-event overview — you can still score directly from it).
  On a longer round name, the tab truncates with an ellipsis (hover for the
  full name) while the round-number badge stays fully visible, so tabs
  don't wrap onto extra lines and eat vertical space on smaller screens.
  Each round has both a **name** (free text, shown on its tab — great for
  keeping performance-style labels like "Perf #1 6:30PM — Thu Jun 25") and a
  separate **round number** (1–10) used only for leaderboard grouping.
  Several differently-named rounds can share the same number — e.g. a slack
  performance and its matching regular performance can both be "Round 1" —
  and the Round Leaderboard will combine them automatically while each keeps
  its own tab for navigation.
- **Quick live switching** — a bar under the top nav has two dropdowns:
  **Live Event** (which event's Aggregate Leaderboard is live, and which
  event the second dropdown applies to) and **Live Round** (which round
  number of that event is live for the Round Leaderboard). Pick the event
  first, hit Go Live, then the Round dropdown updates to that event's round
  numbers — pick one and hit Go Live again. This bar, along with the event
  and round tabs, stays pinned to the top of the screen while you scroll, so
  you can switch what's live from anywhere on a long draw list without
  scrolling back up. A small arrow button in the bottom-right corner of
  every page jumps straight back to the top if you'd rather do that instead.
- **Dashboard** — a quick-navigation view of your events with just the
  shortcuts to jump into a round's scoring or an event's leaderboards. All
  the actual editing (renaming, reordering, changing scoring type, deleting)
  lives on the **Events** page instead, to keep the Dashboard uncluttered.
- **Managing events** — on the Events page, rename an event by editing its
  name box directly (saves when you click away), use the ↑/↓ arrows to
  reorder events, and change scoring type from the dropdown — each saves
  immediately, no separate Save button. Event order is used everywhere else
  events are listed, including the event tabs and the Live Event dropdown.
  Each event also has a **Team/Solo** toggle controlling whether its
  scoring table shows a Heeler column — auto-detected from the event name
  on import ("Team Roping" turns it on), and correctable here any time.
  This is deliberately a property of the event itself, not inferred from
  whether any of its competitors happen to have a team partner — a roper
  who competes in Team Roping and also runs Tie-Down Roping keeps those
  two entries, scores, and leaderboards completely separate no matter what.
- **Draw & Scoring** — open a round to add competitors to that round's draw,
  reorder them with the up/down arrows, and score them as they compete:
  click into the score box, type the number (or a code — see below), hit
  **Enter**. It saves instantly and jumps focus to the next competitor, so
  you never need the mouse once you're in the flow. Judged scores keep
  exact quarter-point precision (.25/.5/.75), not rounded — same for the
  round and aggregate leaderboards and every XML export. Recognized codes:
  `NS` No Score, `BO` Buck Off, `MO` Missed Out, `NT` No Time, `DQ`,
  `DNS` No Show. For Timed — minutes:seconds events, enter `1:23.45` or
  `2:05` (plain seconds like `45.5` also work as a shortcut). Clear a box
  and hit Enter to reset a competitor back to pending. Timed events (both
  seconds and minutes:seconds) also get **+5**/**+10** buttons next to the
  score box for common penalties — type the raw run time, click the
  penalty, and it adds to whatever's in the box and saves immediately, no
  mental math required. Click more than once to stack penalties.
- **Editing the draw** — the competitor's name, hometown, and draw
  animal/stock on the scoring page are all editable directly — click in,
  type the correction, click away (or hit Enter) and it saves. This is
  useful for last-minute stock swaps or a hometown that was wrong on the
  draw sheet. Name and hometown are shared across every round that
  competitor is entered in (editing either updates it everywhere at once),
  but the draw animal is specific to that one round — the same competitor
  can (and usually does) draw a different animal each round, and each
  round remembers its own. For team roping (or any partnered event), the
  scoring table automatically swaps the "Draw Animal" column for a
  "Heeler" column showing the partner's name and hometown — editable the
  same way — since team roping doesn't have a stock animal to track and
  header/heeler are what you actually need to see and fix.
- **Adding someone to a round** — under **Add competitor to draw** (visible
  when a specific round is open, not on the All Rounds tab), type part of a
  name in the search box and pick from the list. They're added at the
  bottom of the draw with the next draw number, their row flashes, and the
  cursor goes back to the search box so you can type the next name and
  press Enter again. Fill in stock afterwards in the draw. (A blank row
  puts the cursor in its name box instead.)
  - Anyone already in this event shows first, with how they've done so far
    (e.g. `Round 1: 82.00 on SLIP UP`). A contestant entered twice shows as
    two choices, (1) and (2), so you can pick the one riding now; team
    roping shows each team as HEADER/HEELER and keeps its heeler.
  - Entries already in this round are greyed out ("already in this
    round"), except one with a re-ride waiting, marked "re-ride".
  - Anyone else in the system shows next. A name that isn't found offers
    **+ New contestant**; with the box empty there's **+ Blank row** to type
    the name into the draw instead. A new team starts with a blank heeler,
    ready to type in.
  - Arrow keys move through the list and Enter picks; nothing is picked
    until you type or arrow to something.
- **Lock a round** — click the 🔓/🔒 button above the scoring table to lock name, hometown, and stock for every entry in
  that round, once the draw's finalized and you want to guard against
  accidental edits. Scores are never locked — you can always keep entering
  results, even on a locked round. Locking is per round, so you can lock
  Round 1 once it's set while still freely editing Round 2's draw. On the
  All Rounds tab, each row respects its own round's lock state.
- **Stock-only marks** — a judge's stock score can be entered with the
  rider score left blank. Once every judge has marked the stock, the animal
  shows on the **Stock** leaderboard (and the announcer's top stock),
  without finalizing and without a penalty call. The rider's final score
  fills in later, once every judge has a rider score (or a penalty call).
- **Who's Up** — click "Set Who's Up" next to whoever is currently
  competing; it updates instantly in place without reloading the page, so
  you don't lose your scroll position while running down a long draw list.
- **Leaderboards** — on an event's Leaderboards page, pick which round is
  the "live" Round Leaderboard for that specific round's standings. The
  Aggregate Leaderboard needs no round picking at all — it automatically
  combines a competitor's scores across every round in that event and
  displays as `total/head` (e.g. `186/2` for 186 points on 2 head). Click
  "Set as Live Aggregate Leaderboard" once per event; it stays live and
  updates itself as more scores come in. The page also auto-refreshes every
  few seconds so you can watch it update. Ranking always favors more head
  completed first — someone on 2 head ranks ahead of someone on 1 head
  regardless of raw total, since they've simply done more; the total only
  breaks ties between competitors on the same head count.

## 3. The exported XML files

Every time you save a score, change Who's Up, or change which leaderboard is
"live," these files are rewritten in your export folder (default:
`exports/` inside this app folder, changeable in **Settings**):

- `whos_up.xml` — the current competitor's fields, for your lower third
- `round_leaderboard.xml` — ranked standings for the currently selected round
- `aggregate_leaderboard.xml` — ranked standings summed across the rounds
  you selected
- `round_money_leaderboard.xml`, `average_money_leaderboard.xml` and
  `money_leaderboard.xml` — money won (see **Money won** below)
- `fifty_fifty.xml` — the 50/50 total and winning number

All of them are plain, flat XML with predictable, repeated field names —
no proprietary schema, so both vMix and Ross XPression can bind to them
directly.

### Example: `whos_up.xml`
```xml
<whos_up>
  <draw_number>4</draw_number>
  <name>Jane Doe</name>
  <hometown>Okotoks, AB</hometown>
  <sponsor>ABC Ranch</sponsor>
  <heeler_name>John Smith</heeler_name>
  <heeler_hometown>Red Deer, AB</heeler_hometown>
  <draw_animal>Firefly</draw_animal>
  <notes></notes>
  <event>Barrel Racing</event>
  <round>Round 1</round>
  <round_score>14.50</round_score>
  <time_plus_penalty>4.50+10</time_plus_penalty>
  <round_rank>2nd</round_rank>
  <aggregate_rank>4th</aggregate_rank>
  <aggregate_score>34.84/2</aggregate_score>
</whos_up>
```

`round_score` fills in the moment a score is entered for whoever's up
(blank before that), ready for a "just scored: 87.5" style lower third —
and it shows the short penalty code too (`NT`, `BO`, `MO`, `DQ`, `NS`,
`DNS`) if that's what got entered instead of a number, so the audience sees
what actually happened on a no-time or a buck-off, not just a blank field.
It's always the score for that one specific round/run only — never an
aggregate — since Who's Up always points at one specific entry.
`time_plus_penalty` breaks the same run down as "raw+penalty" (e.g.
`4.50+10` for a 4.5-second run with a 10-second penalty added via the
`+5`/`+10` buttons) — handy for a lower third that wants to show the
penalty explicitly rather than just the combined number. If there's no
penalty on record it just shows the plain time, same as `round_score`.
Either way, `round_score`, the round leaderboard, and the aggregate always
use the combined final time (including any penalty) for ranking — the
breakdown is purely a display option for Who's Up. `round_rank` and
`aggregate_rank` show where that score currently places them — "2nd" in the
live round, "4th" overall — as separate fields so you can bind them to
separate text objects (e.g. a template with static "RND:" and "AGG:" labels
next to each field, or however your graphics package wants it laid out).
`aggregate_score` is their running total across the event as `total/head`
(points on however many head they've been on so far). All four stay blank
until the competitor has an actual scored run. `heeler_name` and
`heeler_hometown` are for team roping (or any partnered event) — the
"who's up" competitor is always whoever's listed as the header/primary
draw (their info is just the regular `name`/`hometown` fields above), and
these two extra fields give you their heeler's name and hometown for the
same lower third. Both are blank for solo events.

**Stock tags** (roughstock events; blank otherwise). The draw's stock text
is split into `stock_contractor` (the contractor's full name from the
library, or the code if it hasn't got one), `stock_contractor_code`,
`stock_brand` and `stock_name`. When the animal is in the library (see
**The library**), its record fills `stock_outs`, `stock_buckoff_pct`
(e.g. `75%`), `stock_avg_score` (the stock side of the judges' cards,
0–50) and `stock_rodeos` for its career, and the same four `stock_season_…`
tags for this season. The stats only include outs recorded in the library,
so they're incomplete; `stock_rodeos` says how many rodeos they come from.

**Contestant tags** give the current contestant's record **in this
event** from the library (career, then the same set as
`contestant_season_…`): riding events fill `contestant_outs`,
`contestant_rides`, `contestant_ride_pct`, `contestant_buckoffs`,
`contestant_high_score` and `contestant_avg_score`; timed events fill
`contestant_runs`, `contestant_times`, `contestant_no_times`,
`contestant_fastest` and `contestant_avg_time`. `contestant_earnings` is
money on record in this event, `contestant_total_earnings` in all events,
and `contestant_rodeos` how many rodeos it all comes from.

### Custom fields: `custom_a` and `custom_b`

**Manage → Custom Fields** builds your own leaderboard text, like
`JOHN SMITH on Wild Moon - 86.50`, from chips: name, last name, hometown,
sponsor, heeler, draw #, stock (full, or contractor / brand / stock name),
rank, score or time, aggregate total and heads, money and total money.
Click a chip to add it, drag to reorder, and type whatever you like between
chips. **Aa** outputs a chip in Title Case ("John McKenzie", "Ponoka, AB");
the data itself stays in capitals.

- Text in front of a chip only shows when that chip has something in it,
  and a closing bracket stays with the chip before it. So
  `{name} on {stock} - {score}` gives `JOHN SMITH - 8.45` for a timed
  event (no stock) and `JOHN SMITH on WILD MOON` before a score is in.
- There are two fields, so you can keep the name and stock in `custom_a`
  and the score in `custom_b`, and line them up as separate columns.
- One pair for the whole rodeo, plus an optional override per event.
- Both go into `round_leaderboard.xml` and `aggregate_leaderboard.xml`:
  `custom_a` / `custom_b` on each `<entry>`, `all_custom_a` /
  `all_custom_b` (one line per row, like `all_names`), and
  `custom_a_1`, `custom_a_2`… per row. Stock chips are blank on the
  aggregate board, since it spans several rides.
- The page previews the result on the event's current leaderboards as you
  build it. The template is shown as text too (`{name} on
  {stock_name:title} - {score}`) and can be typed or pasted directly.

### Example: `round_leaderboard.xml`
```xml
<leaderboard event="Team Roping" round="Round 1">
  <all_ranks>1&#13;2</all_ranks>
  <all_names>Jane Doe/John Smith&#13;Bill Jones/Sam Lee</all_names>
  <all_lastnames>Doe/Smith&#13;Jones/Lee</all_lastnames>
  <all_scores>17.42&#13;18.05</all_scores>
  <all_money>$1,600&#13;$1,000</all_money>
  <all_total_money>$5,200&#13;$2,700</all_total_money>
  <entry>
    <rank>1</rank>
    <name>Jane Doe</name>
    <hometown>Okotoks, AB</hometown>
    <sponsor>ABC Ranch</sponsor>
    <draw_animal>Firefly</draw_animal>
    <score>17.42</score>
    <team_full_names>Jane Doe/John Smith</team_full_names>
    <team_last_names>Doe/Smith</team_last_names>
    <money>$1,600</money>
    <total_money>$5,200</total_money>
  </entry>
</leaderboard>
```

### Example: `aggregate_leaderboard.xml`
```xml
<aggregate_leaderboard event="Team Roping">
  <all_ranks>1&#13;2</all_ranks>
  <all_names>Jane Doe/John Smith&#13;Bill Jones/Sam Lee</all_names>
  <all_lastnames>Doe/Smith&#13;Jones/Lee</all_lastnames>
  <all_scores>17.42/1&#13;18.05/1</all_scores>
  <all_money>$2,400&#13;$1,500</all_money>
  <all_total_money>$5,200&#13;$2,700</all_total_money>
  <entry>
    <rank>1</rank>
    <name>Jane Doe</name>
    <hometown>Okotoks, AB</hometown>
    <aggregate_score>17.42</aggregate_score>
    <total>17.42</total>
    <head>1</head>
    <team_full_names>Jane Doe/John Smith</team_full_names>
    <team_last_names>Doe/Smith</team_last_names>
    <money>$2,400</money>
    <total_money>$5,200</total_money>
  </entry>
</aggregate_leaderboard>
```

`team_full_names` and `team_last_names` are built for team roping: "Header
Full Name/Heeler Full Name" and "Header Last/Heeler Last" (e.g. `Jane
Doe/John Smith` and `Doe/Smith`). These are on every leaderboard entry
regardless of event type — for a solo event they just show that one
competitor's name/last name with no slash, so it's safe to bind these
fields on every leaderboard graphic whether or not the event is partnered.
Header and heeler are linked as an actual pair behind the scenes (not just
matching text), so their hometowns resolve correctly even if one of them
gets edited later.

`all_ranks`, `all_names`, `all_lastnames`, and `all_scores` — in that
order, at the top of the file ahead of the per-entry `<entry>` blocks —
together form a complete leaderboard as four parallel fields. Line 1 of
each always refers to the same competitor, line 2 to the next, and so on —
handy for a one-box "who's on the board" graphic built from text boxes
instead of a repeating-row binding (`all_scores` uses `total/head` for the
aggregate board, matching `aggregate_score`). `all_names` and
`all_lastnames` use the same "Header/Heeler" formatting as `team_full_names`
and `team_last_names` for team roping, so a partnered board reads e.g.
`Jane Doe/John Smith`, `Bill Jones/Sam Lee` for `all_names` and
`Doe/Smith`, `Jones/Lee` for `all_lastnames` (handy if your graphic only
has room for last names) — solo events just show the one name per line, no
stray slash. Names are joined with the literal
`&#13;` (carriage return) character reference rather than a raw line break.
This matters: XML parsers normalize actual CR/LF bytes in a file during
parsing, so a literal line break wouldn't reliably survive — but a numeric
character reference like `&#13;` is exempt from that normalization and
resolves to a real line-break character once your graphics software parses
the file, which is the standard workaround for embedding line breaks in a
single XML-sourced text field (the same trick used for vMix titles and
similar data-bound text engines).

If your graphics software can't parse a line-broken field, or can't bind to
a repeating list at all, both leaderboard files also include the same data
as individual numbered fields: `rank_1`/`name_1`/`lastname_1`/`score_1`,
`rank_2`/`name_2`/`lastname_2`/`score_2`, and so on. These always exist at
a fixed count — blank past however many competitors are actually on the
board — so the document's structure never changes shape, which matters for
software that binds to a specific named field once at setup time and
expects it to always be there.

Both the CR-joined fields and the individual numbered fields are capped
together by the same **"Number of Competitors on Leaderboard"** setting on
the **Settings** page (default 10; pick any number 1–20 or "All") — most
boards only need the top handful shown at once, not every scored
competitor. The numbered fields specifically can't be truly unlimited
(a fixed set of tags needs an actual number to exist), so picking "All"
still caps them at 20 while leaving the CR-joined fields genuinely
unlimited.

### Ties

Competitors with exactly the same score (and, on the aggregate board, the
same number of head) share a placing, and every rank field shows it: `rank`,
`all_ranks` and `rank_1`, `rank_2`, ... on both leaderboards read `1`, `T2`,
`T2`, `4`, and Who's Up's `round_rank` / `aggregate_rank` read e.g. `T2nd`.
Rank fields are text, so a template shouldn't treat them as numbers. Tied
competitors are always listed in the same order, so a board never
reshuffles between refreshes. The Leaderboards page, Announcer Screen, Who's
Up page and the final scoring report all show ties the same way.

Files are written atomically (written to a temp file, then swapped in), so
your graphics software will never catch a half-written file. Every tag
described above is always present in the file, even before you've set
anything up (just empty) — the document structure never changes shape, only
the values inside it. The only thing that legitimately varies in length is
the list of `<entry>` blocks, since a leaderboard naturally has as many
rows as there are scores. This matters for broadcast graphics data
bindings, which generally expect a stable, predictable document shape — a
field that's sometimes missing outright is far more likely to show a data
error or freeze on a stale value than a field that's simply empty.

### Double entries and team partners

Some events (usually roughstock) let a contestant enter twice. Each entry
places and gets paid on its own: a contestant's entry 1 and entry 2 are two
separate rows on the round and average leaderboards, each with its own rank
and its own round and average money. **Total money won** is still per
person: both entries' money (plus any starting earnings) add up to one
total, which shows on both of their rows and as a single row on the Money
Won board and in `money_leaderboard.xml`.

- On the leaderboards (the app's Leaderboards page, the Announcer Screen and
  the round, aggregate and money leaderboard XML) a double-entered
  contestant reads `BOONE ROURKE (1)` / `BOONE ROURKE (2)`, including the
  last-name fields (`ROURKE (2)`). Who's Up and `whos_up.xml` (lower thirds)
  never show the number.
- A draw import that lists someone twice in a round creates both entries,
  numbered in draw order. The number sticks with the entry through every
  round, so their (2) in Round 1 is their (2) in the short go. If a later
  draw lists them the other way round, switch it with the **Entry** box
  under their name on the draw sheet.
- To add a double-entered contestant to a later round, search their name
  in **Add competitor to draw** and pick (1) or (2); a brand-new second
  entry is there too, as their next number. If you type their name into a
  blank row instead, the row asks which of their entries it is. A re-ride
  reserve row typed in as a rider who has a re-ride waiting stays that same
  entry without asking.
- **Copy from another round** copies each entry as itself (entry number and
  team partner included).

**Team roping:** the heeler belongs to each team entry, so one header can
rope with two different heelers (or the reverse). Each team places and gets
paid as its own pair; each roper's total money won adds up every team they
were on. Header and heeler earnings stay separate from their other events.

### Money won

Turn on **Show money won** in **Settings**, make your payouts under
**Manage → Paytables**, then pick what each round and the average pays on
each event's **Money** page (linked from the event's draw page). A
paytable is either fixed dollars per place or percentages of a purse; the
purse is entered on the event, one per round. Each round number can use its
own paytable, so a short go can pay differently. Tied contestants pool the
places they cover and split them evenly. Team roping pays per man (header
and heeler each get the listed amount). **Round money only appears once
everyone in that round has competed** — including any re-rides granted —
and the average pays either after a round you choose (counting the rounds up
to it) or live. Starting earnings (e.g. season money at a finals) can be
entered per contestant on the event's Money page and are included in their
total money won.

**Money is in the regular leaderboard files**, so a graphic only needs to
be tagged to one file and the money can never be out of step with the
standings — it's worked out in the same pass as the placings:

- `round_leaderboard.xml` — `money` is this round's money (once the round
  is complete); `total_money` is everything that contestant has won in the
  event so far, including starting earnings.
- `aggregate_leaderboard.xml` — `money` is average money (once the average
  pays); `total_money` is the same total money won.

Both files have `money` and `total_money` on each `<entry>`, `all_money` and
`all_total_money` (line-break fields, lined up with `all_names`), and
`money_N` / `total_money_N` (same slots as `rank_N`). For team roping the
money is per man; if the header's and heeler's totals differ (e.g.
different starting earnings), `total_money` shows both as
`$5,200/$4,700`, the same way names show as Header/Heeler. Every money tag
is always there, blank when money is off or nothing has paid.

Separate money-only files are also written, for graphics that list just the
money winners. All are for the live event, every tag always present (blank
when money is off, the round isn't complete, or nothing has paid yet):

- `round_money_leaderboard.xml` — the live round's money winners in
  placing order, money as the score: `all_ranks`, `all_names`,
  `all_lastnames`, `all_scores` (money), `rank_N` / `name_N` /
  `lastname_N` / `score_N`, and per `<entry>`: `rank`, `name`, `hometown`,
  `sponsor`, `score` (their round score), `money`, `team_full_names`,
  `team_last_names`.
- `average_money_leaderboard.xml` — the average's money winners in average
  order, average money as the score; each `<entry>` adds `aggregate_score`,
  `money` and `total_money` (total money won in the event).
- `money_leaderboard.xml` — everyone who has won money, ranked by total money
  won, one row per person (header and heeler separately for team roping);
  each `<entry>` has `rank`, `name`, `hometown`, `starting_money`,
  `round_money` (all rounds), `average_money` and `total_money`.
- `whos_up.xml` also has `round_money` (this round, once it's complete) and
  `total_money` (everything won in this event so far, including starting
  earnings).

Money is shown like `$1,200` (whole dollars) or `$333.33`.

### Payout rules (CPRA)

Money follows these rules from the CPRA rulebook:

- **Unclaimed places:** if fewer contestants place than a paytable pays, the
  leftover money is divided evenly among those who placed. If only two
  placed, it goes 60% to first and 40% to second; if only one, they get it
  all. Turn this off in Settings → Money to leave unclaimed places unpaid.
- **Turnouts and the average:** a contestant who turned out (No Show) in any
  round the average covers can't place in the average or win average money;
  everyone else is placed among themselves for the money. A buck-off or no
  time still counts as competing. The aggregate leaderboard's ranking itself
  doesn't change.
- **Short go (optional, per event):** on an event's Money page, choose
  **Which round is the short go**. Tick **Move unearned average places to
  the short go** to apply CPRA IV.I.k: if fewer contestants are drawn into
  the short go than the average pays, the average's unearned places move to
  the short go payoff (the average pays 10, 8 make the short go, so 9th and
  10th money are added to the short go, shared out in proportion to its
  paytable, and the average pays the top 8). The page shows what's moving
  right now. It only applies when the short go has been drawn, both the
  short go and the average have a paytable, and the average includes the
  short go.
- **One winning purse (optional, per event):** tick **Split one winning
  purse** on the Money page and enter the winning purse from the secretary.
  The short go's money (what its own paytable pays) comes off the top, team
  roping is halved (money here is per man), and the rest divides between
  the go-rounds and the average by CPRA IV.I:

  | Go-rounds | No short go | With a short go |
  |---|---|---|
  | 1 | all to the go-round (no average) | ÷ 2: go-round 1 part, average 1 |
  | 2 | ÷ 7: each go-round 2, average 3 | ÷ 7: each go-round 2, average 3 |
  | 3 | ÷ 9: each go-round 2, average 3 | ÷ 5: each go-round 1, average 2 |
  | 4 | ÷ 6: each go-round 1, average 2 | ÷ 7: each go-round 1, average 3 |
  | 5 or more | ÷ (rounds + 3): each go-round 1, average 3 | ÷ (rounds + 3): each go-round 1, average 3 |

  Each go-round's and the average's share becomes the purse for its %
  paytable (their purse boxes show "from the split"), so you still choose
  how many places pay. A round with a fixed $ paytable keeps its own
  amounts; the page warns about it.
- **Standard splits:** Manage → Paytables → **+ Add standard CPRA splits**
  adds the rulebook's percentage paytables (4 and 6 places; riding 8 and 10;
  timed 8, 10 and 12, also used for breakaway; barrel racing 8, 10, 12 and
  15). Pick the one that fits each round's purse on the event's Money page.

### PRCA payout rules

Settings → Money → **Payout rules** switches the whole rodeo from CPRA
(the default) to the PRCA rule book. Everything above still applies,
except:

- **Unclaimed places** are always divided evenly among those who placed
  (R5.5.3, R5.6.5) -- no 60/40.
- **Fewer than four entered** in an event (R5.4.3.1): each go-round and the
  average pay 50/30/20 with three entered, 60/40 with two, 100% with one, of
  the money their paytable pays. The Money page says when this applies.
- **Nobody scores or makes a time** in a go-round (R5.5.3) or the average
  (R5.6.4): the money is divided evenly among everyone who competed (not
  No Shows). Bull riding pays nothing (R5.5.3.1); CPRA holds it too.
- **One winning purse:** two go-rounds with no short go split ÷ 3, all
  equal (R5.2.2), except team roping, tie-down roping, steer wrestling and
  steer roping, which stay ÷ 7. One go-round with a short go in those four
  events splits ÷ 5: go-round 2 parts, average 3 (R5.3.2.1.1). The rest of
  the table is the same. The roping events are recognized by name.
- **All-around** (R12.4.1): anyone who turned out (No Show) in any counting
  event isn't eligible. Steer roping counts too.
- **Standard splits:** **+ Add standard PRCA splits** adds 4 places, riding
  6 and 8 (33/25/18/12/7/5 and 30/23/17/11/7/5/4/3), timed 6 and 8, and the
  one-head timed 10, 12 and 15-place splits.

Not built: the PRCA rules for a go-round everyone turns out of (its money
goes to the average, R5.5.4) and for an average where everyone turned out
at least once (split among those who competed the most, R5.6.3), plus day
money. The NFR ground rules pay fixed amounts per place over 10 go-rounds
and an average under these same PRCA rules, so a fixed $ paytable covers
them.

### All-around

Events → **All-Around** shows the rodeo all-around: the most money won at
this rodeo (round and average money, not starting earnings; per man in team
roping) by contestants who competed in two or more counting events. A
No Show doesn't count as competing. CPRA counts saddle bronc, bareback, bull
riding, tie-down roping, steer wrestling and team roping, so those are
ticked automatically from the event name; tick or untick **Counts toward
the all-around** on any event's Money page.

`all_around_leaderboard.xml` (always written, blank when money is off or
nobody qualifies): `all_ranks`, `all_names`, `all_lastnames`, `all_scores`
(total money), `all_hometowns`, `all_events`, the numbered `rank_N`,
`name_N`, `lastname_N`, `score_N`, `hometown_N`, `events_N`, and one
`<entry>` per contestant with `rank`, `name`, `lastname`, `hometown`,
`events` (e.g. `Tie-Down Roping / Team Roping`) and `total_money`.

## JudgeDesk

JudgeDesk is the judging app judges, viewers and admin use on their own
phones and tablets. It runs inside Rodeo Control: on the event Wi-Fi,
every device opens **http://<this computer's address>:8150/judgedesk/**
(shown on the start screen and in Settings → JudgeDesk), and picks a
seat:

- **Judge 1–4** (2- or 4-judge mode). Judges score blind: they only see
  that the others have submitted, never their marks. Scores can be edited
  after submitting.
- **Secretary, Production 1 and 2, Announcer 1 and 2, Timers**: viewer
  screens with every judge's marks live, the official total and the ride
  history.
- **Admin** (PIN, default 1234, set in Settings → JudgeDesk): sets up the
  event and starts each ride. Any other seat can also advance rides by
  entering the PIN.

In 2-judge mode the seat screen only offers Judge 1 and 2. **TEST NETWORK**
(Admin → Devices, available before and during an event) checks every connected device: each shows how long it
took to answer ("✔ 24 ms"), or "✗ no reply" for one that looks connected
but isn't answering; the devices themselves flash "NETWORK TEST ✔".

One device per seat: if a second device takes a seat, the first one says
"OPEN ON ANOTHER SCREEN — TAP TO USE HERE" instead of fighting over it.
Phones that drop off the Wi-Fi keep their scores and send them when they
reconnect.

**Start JudgeDesk** on the start screen runs it on its own, with no rodeo:
JudgeDesk's own setup (event, judges, full score or rider + stock score,
number of riders), rides numbered 1, 2, 3…, and its own ride history and
past events (kept in `judgedesk_data/`). Nothing goes into a rodeo.

JudgeDesk needs the `flask-sock` package: run `install.bat` /
`./install.sh` again after updating to this version.

## 4. Hooking up vMix

Note: vMix and Ross XPression are both Windows-only software, regardless of
what computer Rodeo Control itself is running on. If you're running Rodeo
Control on a Mac or Linux machine, point vMix/XPression (on their own
Windows machine) at a shared network folder instead of a local path — see
the Export Folder setting mentioned in step 2 below.

1. In vMix, add a **Data Source**: Settings → Data Sources → Add.
2. Choose **XML File**, point it at e.g. `C:\RodeoApp\exports\whos_up.xml`.
3. Set the refresh interval (1–2 seconds is plenty).
4. Map the XML fields (`name`, `hometown`, `sponsor`, etc.) to your title's
   text fields in the Data Source field mapping.
5. Repeat for `round_leaderboard.xml` (bind the repeating `<entry>` list to
   a multi-row title) and `aggregate_leaderboard.xml`.

## 5. Hooking up Ross XPression

1. In XPression's Data Center / Inventory, create an XML data connection
   pointed at the same three files (or copy the export folder to wherever
   your XPression machine reads from, e.g. a shared network folder — just
   change the Export Folder in **Settings** to that shared path).
2. Bind `whos_up.xml`'s fields directly to a Data Store/Scene for your lower
   third.
3. Bind the repeating `<entry>` elements in `round_leaderboard.xml` and
   `aggregate_leaderboard.xml` to a repeating grid/list scene for your
   leaderboard graphics.

If your XPression machine is a separate computer from the one running this
app, point **Export Folder** (in Settings) at a shared network drive both
machines can see, instead of the local `exports` folder.

## 6. Importing a draw from RodeoCanada

Instead of typing in every competitor by hand, go to **Import Draw** in the
nav bar and upload a saved draw sheet — **HTML**, **Excel (.xlsx)**, or
**PDF** — or paste HTML directly. It automatically:

- Splits the page into events, rounds (including slack performances), and
  competitors
- Strips the leading draw number into its own **Draw #** field, shown as its
  own column on the scoring page and included in the XML exports — handy for
  following along live
- Fixes hometowns that are missing the comma before the province/state
  (e.g. `STETTLER AB` → `STETTLER, AB`)
- Forces name, hometown, and draw-animal fields to ALL CAPS, so manually
  typed entries and edits always match the same style as an imported draw
  regardless of how they were typed
- Detects team roping's two-line format (header roper on one row, partner on
  the row below with no draw number) and attaches the partner automatically
- Recognizes existing competitors by name so the same person entered in
  multiple events (e.g. saddle bronc and team roping) doesn't get duplicated

**Single-event day sheets (Excel).** Some draws come as an Excel "day sheet"
for one event: each round is a title row (e.g. `Round 1 (Long-Go)`) followed
by a table with a `#` column, a name column and usually hometown and
stock columns, sometimes spread over several tabs. The file doesn't say
which event it is, so the import screen asks: pick one of your events or
type a new one. Unfilled rows (an undrawn short go, empty re-ride slots)
are skipped; a round's `… Re-Rides` table adds its stock to the bottom of
that round as blank reserve rows, ready for a rider's name when a re-ride
happens. A contestant listed twice becomes their entry (1) and (2).

**One-row-per-entry draws (Excel).** The CPRA website's "Rodeo Draw"
download is a single table: `EVENT`, `PERF #`, `DRAW #`, `NAME`,
`HOMETOWN`, `STOCK / HEELER NAME`, `HEELER HOMETOWN`. Each event's
performances become its rounds (`Perf #1`, `Perf #2`…), and each one's
round number defaults to its perf number, so a skipped perf leaves a gap
(Perf #5 stays round 5). Change them in the preview if your rodeo counts
rounds differently (e.g. **Apply Round #** to set every perf and slack of
a one-go rodeo to Round 1). In team roping the stock column is the
heeler. `RR` rows become blank reserve rows with their stock.

**Re-ride stock (RR rows).** Every imported reserve row comes in marked as
re-ride stock: its Draw # shows an orange **RR**, and so does the **RR**
button at the end of the row. While nobody is on it, an RR row doesn't hold
up the round, so round money pays once everyone else has a result. Type a
rider's name into it and it counts like any other row until it's ridden.
Click the **RR** button on any row to mark it as re-ride stock (or click a
lit one to make it a normal row again), for example a blank row you added
yourself or a draw whose re-ride stock didn't come in marked.

**PDF draw sheets**: text-based PDFs are read directly. A page that turns
out to be a scanned image (no text layer) is automatically read with OCR
instead — you'll see a warning flagging exactly which page(s) needed OCR, so
you know where to look closely on the review screen below. OCR requires
**Tesseract OCR** and **Poppler** to be installed on this machine separately
(they're not Python packages, so `pip install` alone won't get them):
- Windows: install [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki)
  and [Poppler for Windows](https://github.com/oschwartz10612/poppler-windows/releases),
  and make sure both are on your `PATH`.
- macOS: `brew install tesseract poppler`
- Linux: `sudo apt install tesseract-ocr poppler-utils` (Debian/Ubuntu) or
  your distro's equivalent packages
- If neither is installed, HTML/Excel import and text-based PDF import still
  work fine — only scanned/image PDFs need them, and you'll get a clear
  message instead of a crash if OCR is attempted without them.

After uploading, you'll see a preview broken down by event and round with
everything checked by default — click anywhere on a round's row (not just
the tiny checkbox) to toggle it — and hit **Continue to Review** (the
button appears both at the top and bottom of the page, so you never have to
scroll down to it after reviewing).

Each round keeps its original name from the page — no auto-renaming. There's
a separate **Round #** dropdown per row (1–10) purely for leaderboard
grouping: giving several performances the same round number combines them
for round-leaderboard purposes without touching their names or merging their
draw lists. Leaving it on "auto" shows exactly which number it'll pick in
brackets (e.g. "auto (3)"), accounting for any rounds that event already has
and for other rows above it also left on auto. There's also an "Apply Round # to all checked rows" control at
the top of the page — check the performances that belong together (e.g. all
the slack performances), pick the round number, hit **Apply to Selected**,
and repeat for the next group. Draw order is preserved within each import.

**Review screen**: before anything is written to the database, you'll see
every competitor about to be added — grouped by event/round, one dense
table per round — with editable Name / Hometown / Draw Animal (and Partner,
for team roping) fields pre-filled from the import. This is the place to
fix anything the importer (or OCR) got wrong; hit **Import These
Competitors** once everything looks right. You can still add competitors
manually or adjust anything afterward, too.

This is tuned to the RodeoCanada draw sheet layout specifically. If another
association's site or file is laid out differently and the import misses
things, open an issue with a sample file and the parser can be extended.

Made a mistake on a round number after importing? Open that round's tab and
use the **Edit this round** section — you can change its name and/or round
number any time, and everything downstream (leaderboard grouping, exports)
picks up the change immediately.

## 7. Clearing data between rodeos

Each time the app starts it asks whether this is a **new rodeo** or one
to **continue**. Starting a new rodeo, or continuing a different one,
saves whatever was open first, into the `saved_rodeos` folder, so nothing
is lost. Within a rodeo, competitors, events and rounds each have their
own Delete action; there's no single "delete everything" button, so an
active rodeo can't be wiped by accident.

The saved rodeos list scrolls once it's long, and a search box appears
above it when there are more than 5 (it matches the rodeo's name and the
date it was saved).

**Deleting saved rodeos:** each saved rodeo on the start screen has a
**Delete** button (it asks first). Deleted rodeos move to
`saved_rodeos/deleted` and stay under **Recently deleted** for 30 days,
where **Recover** puts one back in the list; after 30 days they're removed
for good. Delete only ever touches saved rodeos, never the rodeo that's
open or the library.

### The library

**Manage → Library** keeps contestants from one rodeo to the next. It's
stored in its own file, `library.db`, next to the app. Starting a new
rodeo, loading a saved one, or updating the app never touches it, so
back it up separately if you move to another computer.

- **Nothing goes in without your OK.** The top of the Library page lists
  what this rodeo would add or change: new names, and hometowns or
  sponsors that differ from the library. Approve each one (**Add**,
  **Update library**), fix the rodeo instead (**Use library's**), or
  **Skip** it (it won't be asked again for this rodeo). **Add all** adds
  every new name that isn't flagged. Every change asks you to confirm.
- **Likely typos are flagged:** a new name that nearly matches someone in
  the library ("JHON SMITH" vs "JOHN SMITH") can be switched to the
  library's spelling with **Use JOHN SMITH**. Two near-identical new names
  in the same rodeo are flagged too, and left out of **Add all**.
- **Editing:** change anyone's name, hometown or sponsor right in the list
  and press **Save** (or Enter), or **Delete** them. Editing the library
  doesn't change any rodeo.
- **Adding to a draw:** the draw sheet's **Add competitor to draw** box
  also finds library people (marked "library"). Picking one copies their
  name, hometown and sponsor into this rodeo.

**Bucking stock** (Library → Stock & contractors) works the same way.
Draw text like `C5S 840 WILD MOON` reads as contractor `C5S`, brand `840`,
name `WILD MOON`; an animal is its contractor + brand (contractor + name
if there's no brand), so a renamed horse keeps its record. Only roughstock
(judged) events are tracked.

- The Library page's updates list offers new **contractors** (add them
  first, with the full name lower thirds show; once a code is known its
  stock reads correctly), new **stock**, stock that's been **renamed**, and
  **outs to record**: finished rides on stock that's in the library.
  **Record N outs** adds them in one go; a ride is never recorded twice,
  and a score or call corrected afterwards shows up to record again.
- **Outs** are scored rides, BO, DG, SLAP and MO. **Buck-offs** are BO, DG
  and SLAP. No scores, DQs, No Shows and re-rides don't count.
- **Average score** is the stock side of the judges' cards (0–50), from
  rides where every judge marked the stock.
- **Season:** set the date the season started (when the CFR ends) in
  **Settings → Library**; season stats (stock and contestants) count from
  then, career counts everything. It's kept in the library, so it carries
  over to every new rodeo.
- Each animal's page lists its outs and lets you edit it, delete it, or
  **merge** it into another record that's the same animal (their outs are
  combined). Changing a contractor's code updates their stock too.
- Stock records only hold what's been recorded here, so every page and
  the XML say how many rodeos the numbers come from.

**Contestant results** work the same way. **Record contestant results**
on the Library page records every finished ride or run by people in the
library (add new contestants first), plus the money each won at this
rodeo per event (rounds + average, not starting earnings) when money is
on. A corrected score, or money that changed, shows up to record again.

- Stats are **per event**, so a bull rider who also rides broncs has a
  separate record for each. Team roping is split into **header** and
  **heeler**.
- **Riding events:** outs, rides, ride %, buck-offs (BO, DG, SLAP),
  highest score and average score (on qualified rides). MO counts as an
  out; no scores and re-rides don't count.
- **Timed events:** runs, times, no-times, fastest and average time.
- **Earnings** on record, career and this season, per event and in total.
- Each contestant's page (**View** in the list) shows all of that, their
  rides and runs (with links to the stock), and lets you edit, delete or
  **merge** them into another record of the same person.

## 8. Status & roadmap

This version covers competitors, events, rounds, draws, scoring, Who's Up,
round leaderboards, aggregate leaderboards and money won, all exporting to
XML. Ideas for what could come next: tie-break rules, photo/headshot
fields, exporting a full running order, or multi-rodeo history/archiving.
Issues and pull requests are welcome.
