# Rodeo Control v2026.12.10a

The biggest update since v2026.09.06d: **money won**, CPRA payout rules, tie-aware placings, double entries, and a faster way to enter judge scores. Everything new around money is **off until you turn it on** in Settings, so existing rodeos run as they did.

## New address: port 8150 (was 5000)

Rodeo Control now runs on **port 8150**: this computer is `http://127.0.0.1:8150/`, judges' devices use `http://<this computer>:8150/…`. Port 5000 clashes with AirPlay Receiver on recent Macs. If 8150 is ever taken, Rodeo Control moves to the next free port and says so in its window; every address it shows (Settings, start screen, QR codes) follows. Update any bookmarks or printed QR codes that use `:5000`.

## ⚠️ Before you update

- **Back up your rodeo.** Your database (`rodeo_data.db`) upgrades itself the first time this version starts. The upgrade only adds things, but a copy costs nothing.
- **If you have graphics bound to the XML**, read *XML changes* below. Rank fields now show ties (`T2`), and new tags were added. No existing tags were removed or renamed.
- **Mac/Linux, updating from inside the app:** v2026.09.06d's updater can drop the "executable" permission on `run.sh`. If `./run.sh` says *permission denied* after updating, run this once in the Rodeo Control folder:
  ```
  chmod +x run.sh install.sh
  ```
  (or start it with `bash run.sh`). From this version on, the updater keeps the permission.

## Money won (new, optional)

Turn it on in **Settings → Money**.

- **Paytables** (Manage → Paytables): fixed dollar amounts per place, or percentages of a purse. **+ Add standard CPRA splits** adds the rulebook's percentage tables in one click (4 and 6 places; riding 8 and 10; timed 8, 10 and 12, also used for breakaway; barrel racing 8, 10, 12 and 15).
- **Each event's Money page** sets a paytable for every round (a short go can pay differently) and for the average, chooses when the average pays (after a chosen round, or live), and takes starting earnings for finals.
- **Round money shows once a round is complete**: nobody still to go, nothing held for video review, and every re-ride granted has been ridden.
- **Ties split evenly** across the paid places they cover. **Team roping pays per man.**
- **Total money won** = starting earnings + round money + average money, per person, per event.
- Money appears on the Leaderboards page (plus a Money Won board), the Announcer Screen, Who's Up ("WON") and the scoring report.

### CPRA rulebook rules

- **Unclaimed places** (IV.I.j, IV.F.1.d–f): if fewer contestants place than a paytable pays, the leftover money goes to those who placed. It's split evenly, or 60/40 when only two placed, or all of it to one. You can switch this off in Settings.
- **Turnouts and the average** (IV.F.1.c, II.B.3.a): a No Show in any round the average covers means no average money.
- **Short go** (optional, per event): mark which round is the short go. You can then move unearned average places to the short go payoff (IV.I.k).
- **One winning purse** (optional, per event): enter the secretary's winning purse once. The short go's money comes off the top, team roping is halved, and the rest splits between the go-rounds and the average by IV.I (e.g. two go-rounds and an average: ÷ 7, each go-round 2 parts, average 3). You still choose how many places pay.
- **All-around** (Events → All-Around): most money won at the rodeo by contestants who competed in two or more counting events (III.A.20). Saddle bronc, bareback, bull riding, tie-down roping, steer wrestling and team roping count by default; change it on any event's Money page.

### PRCA payout rules (optional)

Settings → Money → **Payout rules** can switch the rodeo from CPRA (the default) to the PRCA rule book. With PRCA on:

- Unclaimed places are always split evenly. There's no 60/40.
- An event with fewer than four entered pays 50/30/20, 60/40 or 100% in each go-round and the average.
- If nobody scores or makes a time, the money is split evenly among everyone who competed. Bull riding is the exception and pays nothing.
- A winning purse split differs in two cases. Two go-rounds split ÷ 3, all equal (team roping, tie-down, steer wrestling and steer roping stay ÷ 7). One go-round with a short go in those four events splits ÷ 5.
- Anyone who turned out in a counting event can't win the all-around.
- **+ Add standard PRCA splits** adds the PRCA riding 6 and 8-place splits and the one-head timed 10, 12 and 15-place splits.

## New look

Rodeo Control now matches JudgeDesk: a black page, dark panels and JudgeDesk's condensed font for headings, tabs, scores and table headers. The font now comes with the app, so the app no longer loads anything from the internet for its look.

- **Theme colours:** JudgeDesk yellow is the default for new rodeos. Rodeos you already have keep their colour until you change it in **Settings → Appearance**. Any theme colour replaces the yellow everywhere. Buttons and tabs filled with the theme colour get dark text on light colours (like yellow) and white text on dark ones.
- **Green means up:** the rider who's up has a green row, a green LIVE badge and a green stripe on the Current Contestant panel. Penalty notes are orange.
- **Buttons** are dark grey unless they're the main action on a form. Delete buttons are red.
- **Who's Up panel stays on screen:** on the draw sheet, the Current Contestant panel now pins under the event and round tabs as you scroll down the draw. Once pinned, it shrinks to a short strip with the name, stock, score, judges, Finalize and Previous/Next. Scroll back to the top and it opens up again. Rows you move to with Enter never end up hidden under it.
- **Every page** follows the new look, including the Announcer Screen (black background, panels with grey outlines, the theme colour on headings and scores, a green stripe on the rider who's up) and the start screen.

## Contestant library (new)

**Manage → Library** keeps contestants from rodeo to rodeo in its own file (`library.db`), untouched by new rodeos and app updates. Nothing goes in automatically: the Library page lists what this rodeo would add or change (new names, different hometowns or sponsors) for you to approve, fix or skip, and flags likely typos ("JHON SMITH" vs "JOHN SMITH"). Every entry can be edited or deleted. The draw sheet's **Add competitor to draw** box finds library people too.

**Bucking stock** is in the library too (Library → Stock & contractors): contractors (with a full name for lower thirds), each animal by contractor + brand, and every out recorded from rides you score, once you approve them. Each animal shows its buck-off % (BO, DG and SLAP out of scored, BO, DG, SLAP and MO outs) and average stock score (the stock side of the judges' cards), career and this season, marked as incomplete with the number of rodeos on record. Animals can be edited, deleted or merged. `whos_up.xml` gains `stock_contractor`, `stock_contractor_code`, `stock_brand`, `stock_name`, `stock_outs`, `stock_buckoff_pct`, `stock_avg_score`, `stock_rodeos` and the same four `stock_season_…` tags.

**Contestant results** are recorded the same way (one approval per rodeo): every ride and run by library contestants, and the money they won at the rodeo per event. Each contestant has a page with stats per event (riding: outs, rides, ride %, buck-offs, high and average score; timed: runs, times, no-times, fastest and average time; team roping split into header and heeler), career and season earnings, their results, and edit / delete / merge. `whos_up.xml` gains matching `contestant_…` and `contestant_season_…` tags for the current event.

## Custom leaderboard fields (new)

**Manage → Custom Fields** builds leaderboard text from draggable chips with your own text between them, e.g. `JOHN SMITH on Wild Moon - 86.50`. Text next to an empty chip drops out (no stock on a timed event, no score yet), chips can be output in Title Case, and there's a rodeo-wide pair plus per-event overrides, with a live preview. New tags in `round_leaderboard.xml` and `aggregate_leaderboard.xml`: `custom_a` / `custom_b` per entry, `all_custom_a` / `all_custom_b`, and `custom_a_N` / `custom_b_N`.

## JudgeDesk (new)

> **Run `install.bat` (Windows) or `./install.sh` (Mac/Linux) again after updating.** JudgeDesk needs one new package (`flask-sock`). Rodeo Control still starts without it; JudgeDesk just explains what to run.

JudgeDesk, the judging app for judges' phones, now runs inside Rodeo Control at `http://<this computer>:5000/judgedesk/` (no separate program). Judge 1–4 seats with blind judging and editable scores; six viewer seats (secretary, production 1–2, announcer 1–2, timers) with every judge's marks live; an Admin seat behind a PIN (Settings → JudgeDesk); one device per seat with a "tap to use here" handover; scores that wait on a phone that's lost Wi-Fi and send when it's back. **TEST NETWORK** (Admin → Devices) now really tests: each connected device shows its round-trip time, or "no reply". In 2-judge mode the seat screen hides Judge 3 and 4. **Start JudgeDesk** on the start screen runs it on its own, without a rodeo. Linking it to a rodeo (riders' names and stock, scores going straight into Rodeo Control) is the next step.

## Stock-only judge marks

A judge's stock score can be entered on its own (rider score blank). Once every judge has marked the stock, the animal counts on the Stock leaderboard and the announcer's top stock right away; it no longer waits for Finalize or a penalty call. The final score still waits for every judge's rider score or a penalty call.

## Start screen

The saved rodeos list scrolls instead of growing the page, with a search box once there are more than 5. Saved rodeos can be **deleted** from the start screen. They go to **Recently deleted** (a collapsed list under the saved rodeos) for 30 days, where **Recover** puts them back, then they're removed for good.

## Ties

Tied contestants now share a placing: **1, T2, T2, 4**. This applies everywhere: the Leaderboards page, Announcer Screen, Who's Up ("T2nd"), the scoring report and the XML.

## Double entries and team partners

- **A contestant can enter an event twice** (common in roughstock). Each entry places and gets paid on its own, and their total money won adds both together. On leaderboards and leaderboard XML they read `NAME (1)` / `NAME (2)`. The number never appears on Who's Up or lower thirds.
- The draw importer creates both entries when a name appears twice. An **Entry** box on the draw sheet lets you swap which is (1) and (2) if a later round lists them the other way.
- **New "Add competitor to draw" search box** replaces the Add to Draw list and the + Add Late Entry button. Type a name and pick: someone entered twice shows as (1) and (2) with how each entry has done, entries already in the round are greyed out, and a name that isn't found can be added as a new contestant (or add a blank row). If you type a double-entered contestant's name into a blank row instead, it asks which entry it is.
- **Team roping:** the heeler now belongs to each team entry, so one header can rope with two heelers (or the reverse). Each team places and is paid as its own pair.

## Judge scoring

- **Auto-fill:** once every judge's score is entered on the draw sheet, the final score fills in using the judging rules. Press Enter to save it.
- **Judges ignored:** if you type your own final score instead, the judge scores turn red on every screen for that contestant (draw sheet, Current Contestant panel, Judge Scores page, Announcer Screen).
- **Finalize saves what's in the score box.** A typed score is finalized as typed. A **Use Judges: X** button switches back to the judges' total.
- Fixed: the green "saved" and red "error" colours on score boxes and name fields weren't showing.
- Fixed: the Current Contestant panel's Finalize label halved 4-judge totals incorrectly. This was display only; saved scores were always right.

## Draw import

- The PDF importer finds columns from the text's actual position on the page, so long names and hometowns that fill a column no longer break the row apart.
- **One-row-per-entry Excel draws** (the CPRA website's "Rodeo Draw" download: EVENT / PERF # / DRAW # / NAME / HOMETOWN / STOCK or HEELER) now import: perfs become rounds numbered by perf (a skipped perf leaves a gap), team roping heelers come from the stock column, and RR stock becomes reserve rows.
- **Single-event Excel day sheets** (round title rows with `#` / name / hometown / stock tables, over one or more tabs) now import. The file doesn't name its event, so the import screen asks which event it's for. Re-ride bulls come in as reserve rows; unfilled slots are skipped.

## Who's Up and leaderboards

- Fixed: Who's Up `aggregate_rank` ignored head count and could disagree with the aggregate leaderboard. It now always matches.
- Exactly tied aggregate rows are listed in a fixed order.

## XML changes

Nothing was removed or renamed. **Changed values:**

| File | Tags | Change |
|---|---|---|
| `round_leaderboard.xml`, `aggregate_leaderboard.xml` | `rank`, `all_ranks`, `rank_N` | Tie-aware text: `1`, `T2`, `T2`, `4` |
| `whos_up.xml` | `round_rank`, `aggregate_rank` | Tie-aware: `T2nd`; `aggregate_rank` now ranks by head count first |
| leaderboard files | names | A double-entered contestant reads `NAME (2)` (`lastname` fields: `SMITH (2)`) |

**New tags** (always present, blank when money is off):

| File | New tags |
|---|---|
| `round_leaderboard.xml` | `money`, `total_money` on each entry; `all_money`, `all_total_money`; `money_N`, `total_money_N` |
| `aggregate_leaderboard.xml` | same as above (average money) |
| `whos_up.xml` | `round_money`, `total_money` |

**New files:** `round_money_leaderboard.xml`, `average_money_leaderboard.xml`, `money_leaderboard.xml`, `all_around_leaderboard.xml`. See the README's *Money won* and *All-around* sections for their tags.

## Installing and updating

- Release zips now keep `run.sh` and `install.sh` executable for Mac/Linux, even when built on Windows, and the in-app updater keeps them that way.

## Known limitations

- Mac and Linux support hasn't been tested on real hardware yet.
- Money splits round to the cent (e.g. $1,000 three ways = $333.33 each).
- CPRA season standings, the season all-around and tie-breakers aren't built yet.
