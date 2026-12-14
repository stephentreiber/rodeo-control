"""Money won: the one place payouts are worked out.

Every screen and export that shows money -- the Leaderboards page, the
Announcer Screen, Who's Up, the money XML files and the final scoring
report -- gets it from here.

Rules (decided with the operator, see Phase1_Money_Design.md):
  * Paytables are reusable named lists of places: fixed dollar amounts, or
    percentages of a purse entered wherever the paytable is used.
  * Each event sets its own money: a paytable (and purse, if percent) per
    round number, so a short go can pay differently, plus one for the
    average (stored as round_number 0 in event_payouts).
  * Round money only exists once that round is complete: every entry with
    that round number has a final result -- nothing pending, nothing held
    for video review, and every re-ride granted has been ridden (the same
    rider has another finished entry with that round number).
  * Average money pays either after a chosen round (default: the event's
    last round) once every round up to it is complete, covering those
    rounds; or live, from all rounds as they stand.
  * Placings come from results.py. Tied contestants pool every paid place
    they cover and split it evenly; if a tie runs past the last paid
    place, only the paid places are pooled.
  * Team roping pays per man: header and heeler are each credited with
    the listed amount.
  * Total money won = starting earnings + every round's money + average.
"""
import database
import results

AVERAGE = 0  # round_number used for the average in event_payouts

# A round isn't finished while any entry is still waiting on a result.
_WAITING = ("pending", "video_review")


def enabled():
    return database.get_setting("money_enabled") == "1"


# Standard CPRA percentage splits (2027 rulebook IV.F.4, IV.G, IV.H).
# Timed events and breakaway share the timed splits; barrel racing's
# 8-money split is the same as timed. Which one a round uses depends on
# its purse (IV.F.4 b-t) -- the operator picks.
STANDARD_PAYTABLES = [
    ("CPRA 4 places", [40, 30, 20, 10]),
    ("CPRA 6 places", [29, 24, 19, 14, 9, 5]),
    ("CPRA Riding 8 places", [28, 23, 18, 13, 8, 5, 3, 2]),
    ("CPRA Riding 10 places", [24, 19, 16, 13, 8, 6, 5, 4, 3, 2]),
    ("CPRA Timed / Barrels 8 places", [23, 20, 17, 14, 11, 8, 5, 2]),
    ("CPRA Timed 10 places", [18, 16.5, 14.5, 12.5, 10.5, 8.5, 6.5, 5.5, 4.5, 3]),
    ("CPRA Timed 12 places", [17, 15, 13, 11, 9, 8, 7, 6, 5, 4, 3, 2]),
    ("CPRA Barrels 10 places", [21, 18, 15, 13, 10, 8, 6, 4, 3, 2]),
    ("CPRA Barrels 12 places", [20, 17, 14, 12, 10, 7, 5, 4, 3.5, 3, 2.5, 2]),
    ("CPRA Barrels 15 places", [20, 16, 13, 10, 8, 6, 5, 4.5, 4, 3.5, 3, 2.5, 2, 1.5, 1]),
]


# Standard PRCA percentage splits (2025 rule book R5.4.1, R5.4.2). The
# timed 6 and 8 place splits are the same numbers as CPRA's; the riding
# ones differ, and one-head timed events (no average or finals) can pay
# 10, 12 or 15 places.
STANDARD_PAYTABLES_PRCA = [
    ("PRCA 4 places", [40, 30, 20, 10]),
    ("PRCA Riding 6 places", [33, 25, 18, 12, 7, 5]),
    ("PRCA Riding 8 places", [30, 23, 17, 11, 7, 5, 4, 3]),
    ("PRCA Timed 6 places", [29, 24, 19, 14, 9, 5]),
    ("PRCA Timed 8 places", [23, 20, 17, 14, 11, 8, 5, 2]),
    ("PRCA One-head Timed 10 places", [17, 15, 13, 11, 10, 9, 8, 7, 6, 4]),
    ("PRCA One-head Timed 12 places", [17, 15, 13, 11, 9, 8, 7, 6, 5, 4, 3, 2]),
    ("PRCA One-head Timed 15 places", [15, 13, 12, 10, 9, 8, 7, 6, 5, 4, 3.5, 3, 2, 1.5, 1]),
]

# Which association's payout rules apply (Settings > Money). CPRA is the
# default; PRCA changes a handful of rules -- see rulebook() callers.
RULEBOOKS = {"cpra": "CPRA", "prca": "PRCA"}


def rulebook():
    """"cpra" (default) or "prca"."""
    value = (database.get_setting("money_rulebook") or "").strip().lower()
    return value if value in RULEBOOKS else "cpra"


def rulebook_label():
    return RULEBOOKS[rulebook()]


def is_prca():
    return rulebook() == "prca"


def standard_paytables():
    """The standard splits for the rulebook in use."""
    return STANDARD_PAYTABLES_PRCA if is_prca() else STANDARD_PAYTABLES


# PRCA R5.2.2.1 / R5.3.2.1.1 name these events for their own purse split.
_ROPING_WORDS = ("team roping", "tie-down", "tie down", "tiedown", "calf roping", "steer wrestling", "steer roping")


def roping_event(event):
    """Team roping, tie-down roping, steer wrestling or steer roping (by
    name) -- the events PRCA splits a purse differently for."""
    name = (event["name"] or "").lower()
    return any(w in name for w in _ROPING_WORDS) and "breakaway" not in name


def bull_riding_event(event):
    name = (event["name"] or "").lower()
    return "bull riding" in name and not any(w in name for w in ("junior", "jr.", "youth", "mini"))


def add_standard_paytables(conn):
    """Adds any of the rulebook's standard % paytables not already there
    (by name). Returns how many were added."""
    have = {r[0] for r in conn.execute("SELECT name FROM paytables")}
    added = 0
    for name, splits in standard_paytables():
        if name in have:
            continue
        pid = conn.execute("INSERT INTO paytables (name, kind) VALUES (?, 'percent')", (name,)).lastrowid
        for place, pct in enumerate(splits, 1):
            conn.execute("INSERT INTO paytable_places (paytable_id, place, value) VALUES (?, ?, ?)", (pid, place, pct))
        added += 1
    conn.commit()
    return added


def split_unclaimed():
    """CPRA rule IV.I.j (on unless turned off in Settings): when fewer
    contestants place than there are paid places, the leftover places are
    divided among those who did -- see split()."""
    return database.get_setting("money_split_unclaimed") != "0"


def format_money(amount):
    """$1,200 for whole dollars, $333.33 otherwise; "" for nothing."""
    if amount is None:
        return ""
    amount = round(amount + 0.0, 2)
    if abs(amount - round(amount)) < 0.005:
        return f"${int(round(amount)):,}"
    return f"${amount:,.2f}"


# ---------------------------------------------------------------- paytables

def paytable(conn, paytable_id):
    """{"id", "name", "kind", "values": [place 1 value, place 2 value, ...]}
    or None. Missing places inside the range count as 0."""
    row = conn.execute("SELECT id, name, kind FROM paytables WHERE id = ?", (paytable_id,)).fetchone()
    if not row:
        return None
    places = conn.execute(
        "SELECT place, value FROM paytable_places WHERE paytable_id = ? ORDER BY place", (paytable_id,)
    ).fetchall()
    count = max([p["place"] for p in places], default=0)
    values = [0.0] * count
    for p in places:
        values[p["place"] - 1] = p["value"]
    return {"id": row["id"], "name": row["name"], "kind": row["kind"], "values": values}


def amounts(table, purse=None):
    """Dollar amount per place for a paytable: fixed values as they are,
    percent values applied to the purse (rounded to the cent). A percent
    table with no purse pays nothing."""
    if not table:
        return []
    if table["kind"] == "percent":
        if not purse:
            return [0.0 for _ in table["values"]]
        return [round(purse * v / 100.0, 2) for v in table["values"]]
    return [round(v, 2) for v in table["values"]]


def _raw_setting(conn, event_id, round_number):
    """The paytable + purse saved for one round number (or AVERAGE), before
    any purse split: {"paytable", "purse", "amounts"} or None."""
    row = conn.execute(
        "SELECT paytable_id, purse FROM event_payouts WHERE event_id = ? AND round_number = ?",
        (event_id, round_number),
    ).fetchone()
    if not row:
        return None
    table = paytable(conn, row["paytable_id"])
    if not table:
        return None
    return {"paytable": table, "purse": row["purse"], "amounts": amounts(table, row["purse"]), "from_split": False}


def payout_setting(conn, event_id, round_number):
    """The paytable + purse assigned to one round number (or AVERAGE) of
    an event, with its dollar amounts: {"paytable", "purse", "amounts",
    "from_split"}, or None if nothing is assigned. When the event splits
    one winning purse (see purse_plan), a % paytable on a long go-round or
    the average uses its share of that purse instead of a typed purse."""
    setting = _raw_setting(conn, event_id, round_number)
    if not setting or setting["paytable"]["kind"] != "percent":
        return setting
    event = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
    if not event or not ("purse_split" in event.keys() and event["purse_split"]):
        return setting
    plan = purse_plan(conn, event)
    purse = plan["purses"].get(int(round_number)) if plan["on"] else None
    if purse is None:
        return setting
    return {"paytable": setting["paytable"], "purse": purse,
            "amounts": amounts(setting["paytable"], purse), "from_split": True}


# ---------------------------------------------------------------- purse split

def split_shares(long_rounds, has_short_go, prca=False, roping=False):
    """CPRA IV.I / IV.F.3: how one purse divides between the long
    go-rounds and the average, as (shares per go-round, shares for the
    average, total shares). With a short go, its money comes off the top
    first. One go-round with no short go has no average (IV.F.1.b).

    PRCA (R5.2, R5.3) is the same except: two go-rounds and no finals pay
    the average the same as a go-round (divide by 3) unless it's team
    roping, tie-down, steer wrestling or steer roping (`roping`); and one
    go-round with a finals pays those four events' average 1 1/2 times
    the go-round (divide by 5)."""
    n = long_rounds
    if n < 1:
        return None
    if prca and not has_short_go and n == 2 and not roping:
        return 1, 1, 3              # PRCA R5.2.2
    if prca and has_short_go and n == 1 and roping:
        return 2, 3, 5              # PRCA R5.3.2.1.1
    if has_short_go:
        if n == 1:
            return 1, 1, 2          # IV.I.f: go-round and average the same
        if n == 2:
            return 2, 3, 7          # IV.I.g: average 1 1/2 x
        if n == 3:
            return 1, 2, 5          # IV.I.h: average 2 x
        return 1, 3, n + 3          # IV.I.i: average 3 x
    if n == 1:
        return 1, 0, 1
    if n == 2:
        return 2, 3, 7              # IV.I.a
    if n == 3:
        return 2, 3, 9              # IV.I.b
    if n == 4:
        return 1, 2, 6              # IV.I.c
    if n == 5:
        return 1, 3, 8              # IV.I.d
    return 1, 3, n + 3              # IV.I.e: never more than 3 x


def purse_plan(conn, event):
    """How an event's winning purse splits (switched on per event on its
    Money page). The secretary's winning purse is entered once; the short
    go's money (what its own paytable pays) comes off the top; team roping
    is halved first, since money here is per man; the rest divides between
    the long go-rounds and the average by split_shares.

    Returns {"on", "total", "per_man", "short_go_round", "short_go_money",
    "remaining", "shares": (go, avg, total), "unit", "purses": {round
    number or AVERAGE: purse}, "problems": [text]}."""
    keys = event.keys()
    on = bool(event["purse_split"]) if "purse_split" in keys else False
    total = event["winning_purse"] if "winning_purse" in keys else None
    out = {"on": False, "total": total or 0, "per_man": False, "short_go_round": None, "short_go_money": 0.0,
           "remaining": 0.0, "shares": None, "unit": 0.0, "purses": {}, "problems": []}
    if not on:
        return out
    numbers = round_numbers(conn, event["id"])
    sg = event["short_go_round"] if "short_go_round" in keys else None
    sg = sg if sg in numbers else None
    out["short_go_round"] = sg
    long_rounds = [n for n in numbers if n != sg]
    if not total or total <= 0:
        out["problems"].append("Enter the winning purse.")
        return out
    base = float(total)
    if event["is_team"]:
        base = base / 2
        out["per_man"] = True
    if sg:
        short = _raw_setting(conn, event["id"], sg)
        sg_money = round(sum(short["amounts"]), 2) if short else 0.0
        if not short:
            out["problems"].append("The short go has no paytable, so no short go money comes off the top.")
        elif not sg_money:
            out["problems"].append("The short go's paytable pays nothing yet -- enter its money (its purse).")
        out["short_go_money"] = sg_money
        base -= sg_money
    if base < 0:
        out["problems"].append("The short go money is more than the winning purse.")
        return out
    shares = split_shares(len(long_rounds), sg is not None, prca=is_prca(), roping=roping_event(event))
    if not shares:
        out["problems"].append("This event needs at least one go-round besides the short go.")
        return out
    go_share, avg_share, div = shares
    unit = base / div
    out.update(on=True, remaining=round(base, 2), shares=shares, unit=round(unit, 2))
    for n in long_rounds:
        out["purses"][n] = round(unit * go_share, 2)
    if avg_share:
        out["purses"][AVERAGE] = round(unit * avg_share, 2)
    for n in long_rounds + ([AVERAGE] if avg_share else []):
        raw = _raw_setting(conn, event["id"], n)
        label = "The average" if n == AVERAGE else f"Round {n}"
        if not raw:
            out["problems"].append(f"{label} has no paytable, so its share ({format_money(out['purses'][n])}) "
                                   "isn't paid. Pick a % paytable.")
        elif raw["paytable"]["kind"] != "percent":
            out["problems"].append(f"{label} uses a fixed $ paytable, so its share "
                                   f"({format_money(out['purses'][n])}) isn't used. Pick a % paytable.")
    if not avg_share and _raw_setting(conn, event["id"], AVERAGE):
        out["problems"].append("With one go-round and no short go there's no average (CPRA IV.F.1.b, PRCA R5.2.1), "
                               "so the whole purse goes to the go-round.")
    return out


def paytable_usage(conn):
    """{paytable_id: [(event_id, event_name, round_number), ...]} -- where
    each paytable is used, for the "Used by" labels."""
    rows = conn.execute(
        """SELECT ep.paytable_id, ep.round_number, e.id as event_id, e.name as event_name
           FROM event_payouts ep JOIN events e ON e.id = ep.event_id
           ORDER BY e.position, e.created_at, ep.round_number = 0, ep.round_number"""
    ).fetchall()
    usage = {}
    for r in rows:
        usage.setdefault(r["paytable_id"], []).append((r["event_id"], r["event_name"], r["round_number"]))
    return usage


# ---------------------------------------------------------------- completeness

def round_status(conn, event_id, round_number):
    """Whether every entry with this round number has a final result.
    Returns {"complete": bool, "waiting": n} -- waiting counts entries
    still to go (including re-rides not yet ridden)."""
    rows = conn.execute(
        """SELECT e.id, COALESCE(e.status, 'pending') as status
           FROM entries e JOIN rounds r ON e.round_id = r.id
           JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ? AND r.round_number = ?
             -- Re-ride stock nobody has been put on yet: not a ride, so it
             -- never holds the round up. Once a rider's name is on it, it
             -- counts like any other row.
             AND NOT (COALESCE(e.is_reserve, 0) = 1 AND TRIM(COALESCE(c.name, '')) = ''
                      AND COALESCE(e.status, 'pending') = 'pending')""",
        (event_id, round_number),
    ).fetchall()
    if not rows:
        return {"complete": False, "waiting": 0}
    # A re-ride is matched to the same entry line (the same entry of a
    # double-entered contestant, or the same team), not just the person.
    lines = results.entry_lines(conn, event_id)
    finished_by_line = {}
    for r in rows:
        if r["status"] not in _WAITING and r["status"] != "re_ride":
            finished_by_line[lines[r["id"]]] = True
    waiting = 0
    for r in rows:
        if r["status"] in _WAITING:
            waiting += 1
        elif r["status"] == "re_ride" and not finished_by_line.get(lines[r["id"]]):
            # Re-ride granted but not ridden yet.
            waiting += 1
    return {"complete": waiting == 0, "waiting": waiting}


def round_numbers(conn, event_id):
    return [r[0] for r in conn.execute(
        "SELECT DISTINCT round_number FROM rounds WHERE event_id = ? ORDER BY round_number", (event_id,))]


def _round_ids(conn, event_id, numbers):
    if not numbers:
        return []
    ph = ",".join("?" * len(numbers))
    return [r[0] for r in conn.execute(
        f"SELECT id FROM rounds WHERE event_id = ? AND round_number IN ({ph})", [event_id, *numbers])]


# ---------------------------------------------------------------- splitting

def split(rows, place_amounts, share_unclaimed=None, prca=None):
    """Money per entry line for ranked rows (from results.py, carrying
    `place` and `line`): tied contestants pool every paid place they cover
    and split it evenly. Returns {line: amount} for every line that wins
    something.

    Unclaimed places (fewer placed than paid places), when share_unclaimed
    is on (default: the Settings switch), follow CPRA rules IV.I.j and
    IV.F.1.d-f: the leftover money is divided evenly among everyone who
    placed; if only two placed it goes 60% to 1st and 40% to 2nd; if only
    one, they get it all. Ties pool their share of the leftover too.
    Under PRCA (R5.5.3, R5.6.5) the leftover is always divided evenly --
    no 60/40."""
    if share_unclaimed is None:
        share_unclaimed = split_unclaimed()
    if prca is None:
        prca = is_prca()
    out = {}
    groups = {}
    for r in rows:
        groups.setdefault(r["place"], []).append(r)
    leftover = sum(place_amounts[len(rows):]) if share_unclaimed and rows else 0
    if len(rows) == 2 and not prca:
        weights = [0.6, 0.4]
    else:
        weights = [1 / len(rows)] * len(rows) if rows else []
    for place, members in groups.items():
        start = place - 1
        pool = sum(place_amounts[start:start + len(members)])
        pool += leftover * sum(weights[start:start + len(members)])
        if pool <= 0.004:
            continue
        each = round(pool / len(members), 2)
        for m in members:
            out[m["line"]] = each
    return out


# ---------------------------------------------------------------- per round / average

def round_money(conn, event, round_number):
    """{line: amount} for one round number -- empty until the round
    is complete or if it has no paytable."""
    setting = payout_setting(conn, event["id"], round_number)
    if not setting or not round_status(conn, event["id"], round_number)["complete"]:
        return {}
    rows = results.round_results(conn, event["id"], round_number, event["scoring_type"])
    move = short_go_transfer(conn, event)
    if move and move["active"] and move["round"] == int(round_number):
        place_amounts = move["short_go_amounts"]
    else:
        place_amounts = setting["amounts"]
    place_amounts = small_field_amounts(conn, event, place_amounts)
    if not rows:
        return ground_money(conn, event, _round_ids(conn, event["id"], [round_number]), place_amounts)
    return split(rows, place_amounts)


# PRCA R5.4.3.1: fewer than four entered in an event pays fewer places.
SMALL_FIELD_SPLITS = {1: [100], 2: [60, 40], 3: [50, 30, 20]}


def entered_count(conn, event):
    """How many entry lines (contestants, or teams) are entered in the
    event, across all its rounds."""
    return sum(1 for people in line_people(conn, event, named_only=True).values() if people)


def small_field(conn, event):
    """PRCA R5.4.3.1: the split used when fewer than four are entered in
    the event, or None (CPRA, or four or more entered)."""
    if not is_prca():
        return None
    return SMALL_FIELD_SPLITS.get(entered_count(conn, event))


def small_field_amounts(conn, event, place_amounts):
    """The same money re-divided by the small-field split when it
    applies; otherwise place_amounts unchanged."""
    splits = small_field(conn, event)
    total = round(sum(place_amounts or []), 2)
    if not splits or total <= 0:
        return place_amounts
    out = [round(total * p / 100.0, 2) for p in splits]
    out[0] = round(out[0] + total - sum(out), 2)  # keep the pennies exact
    return out


def competed_lines(conn, event, round_ids):
    """Entry lines that made a run / got on in these rounds (any final
    result except a No Show)."""
    if not round_ids:
        return set()
    lines = results.entry_lines(conn, event["id"])
    marks = ",".join("?" * len(round_ids))
    return {lines[r[0]] for r in conn.execute(
        f"""SELECT e.id FROM entries e JOIN competitors c ON c.id = e.competitor_id
            WHERE e.round_id IN ({marks}) AND TRIM(COALESCE(c.name, '')) != ''
              AND COALESCE(e.status, 'pending') NOT IN ('pending', 'video_review', 'no_show', 're_ride')""",
        list(round_ids))}


def ground_money(conn, event, round_ids, place_amounts, exclude=()):
    """PRCA R5.5.3 / R5.6.4: when nobody gets a score or time, the money
    is divided evenly among everyone who competed -- except bull riding
    (R5.5.3.1), where it's held over. CPRA holds it (IV.I.j.i): {}."""
    if not is_prca() or bull_riding_event(event):
        return {}
    total = round(sum(place_amounts or []), 2)
    lines = sorted(competed_lines(conn, event, round_ids) - set(exclude))
    if total <= 0 or not lines:
        return {}
    each = round(total / len(lines), 2)
    return {line: each for line in lines}


def short_go_transfer(conn, event):
    """CPRA IV.I.k / V.C.1.j, switched on per event (its Money page:
    which round is the short go, plus "move unearned average places"): if
    fewer contestants are scheduled in the short go than the average pays,
    the unearned average places move to the short go payoff -- e.g. the
    average pays 10, only 8 are in the short go: 9th and 10th money go to
    the short go. The moved money is added to the short go in proportion
    to its paytable (the same as adding it to a % paytable's purse).

    Returns None when the rule is off, else {"round", "scheduled",
    "average_places", "moved", "active", "average_amounts",
    "short_go_amounts", "reason"}. Only active when the short go has been
    drawn, both it and the average have a paytable, the average includes
    the short go, and the short go has fewer contestants than the average
    pays."""
    sg = event["short_go_round"] if "short_go_round" in event.keys() else None
    if not sg or not ("short_go_moves" in event.keys() and event["short_go_moves"]):
        return None
    out = {"round": sg, "scheduled": 0, "average_places": 0, "moved": 0.0, "active": False,
           "average_amounts": None, "short_go_amounts": None, "reason": ""}
    avg = payout_setting(conn, event["id"], AVERAGE)
    short = payout_setting(conn, event["id"], sg)
    lines = conn.execute(
        """SELECT DISTINCT e.competitor_id, e.entry_no, COALESCE(e.partner_id, c.partner_id) as partner_id
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ? AND r.round_number = ? AND TRIM(COALESCE(c.name, '')) != ''""",
        (event["id"], sg)).fetchall()
    out["scheduled"] = len({results.line_key(r["competitor_id"], r["entry_no"], r["partner_id"], event["is_team"])
                            for r in lines})
    avg_amounts = [a for a in (avg["amounts"] if avg else []) if a > 0]
    out["average_places"] = len(avg_amounts)
    live = bool(event["average_pays_live"]) if "average_pays_live" in event.keys() else False
    after = event["average_pays_after"] if "average_pays_after" in event.keys() else None
    if not avg:
        out["reason"] = "the average has no paytable"
    elif not short:
        out["reason"] = "the short go has no paytable"
    elif not live and after and after < sg:
        out["reason"] = "the average pays before the short go"
    elif not out["scheduled"]:
        out["reason"] = "the short go hasn't been drawn yet"
    elif out["scheduled"] >= out["average_places"]:
        out["reason"] = "the short go has as many contestants as the average pays"
    else:
        moved = round(sum(avg_amounts[out["scheduled"]:]), 2)
        base = short["amounts"]
        total = sum(base)
        if total > 0:
            scaled = [round(a * (total + moved) / total, 2) for a in base]
            scaled[0] = round(scaled[0] + (total + moved) - sum(scaled), 2)  # keep the pennies exact
            out.update(active=True, moved=moved, average_amounts=avg_amounts[:out["scheduled"]],
                       short_go_amounts=scaled)
        else:
            out["reason"] = "the short go's paytable pays nothing"
    return out


def average_plan(conn, event):
    """How the average pays for this event:
    {"setting", "live", "after", "covers": [round numbers], "paying": bool,
     "waiting_on": round number still to finish or None}."""
    setting = payout_setting(conn, event["id"], AVERAGE)
    numbers = round_numbers(conn, event["id"])
    live = bool(event["average_pays_live"]) if "average_pays_live" in event.keys() else False
    after = event["average_pays_after"] if "average_pays_after" in event.keys() else None
    if not numbers:
        return {"setting": setting, "live": live, "after": after, "covers": [], "paying": False, "waiting_on": None}
    if live:
        return {"setting": setting, "live": True, "after": None, "covers": numbers,
                "paying": setting is not None, "waiting_on": None}
    last = numbers[-1]
    after_n = after if (after and after in numbers) else last
    covers = [n for n in numbers if n <= after_n]
    waiting_on = next((n for n in covers if not round_status(conn, event["id"], n)["complete"]), None)
    return {"setting": setting, "live": False, "after": after_n, "covers": covers,
            "paying": setting is not None and waiting_on is None, "waiting_on": waiting_on}


def average_money(conn, event, plan=None):
    """{line: amount} for the average, or {} if it isn't paying yet."""
    plan = plan or average_plan(conn, event)
    if not plan["paying"]:
        return {}
    round_ids = _round_ids(conn, event["id"], plan["covers"])
    rows = results.aggregate_results_for_ids(conn, round_ids, event["scoring_type"])
    # CPRA IV.F.1.c / II.B.3.a: to place in the average a contestant must
    # compete on every head drawn for them -- an entry line with a No Show
    # (turned out) in any of these rounds can't place or be paid. Everyone
    # else is placed again among themselves for the money.
    out = turned_out_lines(conn, event["id"], round_ids)
    if out:
        rows = results.reassign_aggregate_places([dict(r) for r in rows if r["line"] not in out])
    move = short_go_transfer(conn, event)
    if move and move["active"]:
        place_amounts = move["average_amounts"]  # unearned places went to the short go
    else:
        place_amounts = plan["setting"]["amounts"]
    place_amounts = small_field_amounts(conn, event, place_amounts)
    if not rows:
        return ground_money(conn, event, round_ids, place_amounts, exclude=out)
    return split(rows, place_amounts)


def turned_out_lines(conn, event_id, round_ids):
    """Entry lines with a No Show (turned out) in any of these rounds."""
    if not round_ids:
        return set()
    lines = results.entry_lines(conn, event_id)
    marks = ",".join("?" * len(round_ids))
    return {lines[r[0]] for r in conn.execute(
        f"SELECT id FROM entries WHERE round_id IN ({marks}) AND status = 'no_show'", list(round_ids))}


# ---------------------------------------------------------------- people / totals

def line_people(conn, event, named_only=False):
    """{line: [competitor ids who collect its money]} for every entry line
    in the event: the contestant, plus the partner on that entry for team
    events (per man: header and heeler each get the full amount).
    named_only skips blank rows."""
    rows = conn.execute(
        """SELECT e.competitor_id, e.entry_no, COALESCE(e.partner_id, c.partner_id) as partner_id
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ?""" + (" AND TRIM(COALESCE(c.name, '')) != ''" if named_only else ""),
        (event["id"],)).fetchall()
    out = {}
    for r in rows:
        line = results.line_key(r["competitor_id"], r["entry_no"], r["partner_id"], event["is_team"])
        people = [r["competitor_id"]]
        if event["is_team"] and r["partner_id"] and r["partner_id"] != r["competitor_id"]:
            people.append(r["partner_id"])
        out[line] = people
    return out


def per_person(by_line, people_of):
    """Adds up line money per person: {competitor_id: amount}. A double
    entry's two lines, or a roper on two teams, total together."""
    out = {}
    for line, amount in by_line.items():
        for cid in people_of.get(line, []):
            out[cid] = out.get(cid, 0) + amount
    return out


def starting(conn, event_id):
    return {r["competitor_id"]: r["amount"] for r in conn.execute(
        "SELECT competitor_id, amount FROM starting_earnings WHERE event_id = ?", (event_id,))}


def event_money(conn, event):
    """Everything money for one event:
    {"rounds": {round_number: {line: amount}} (by entry line, see results.py),
     "average": {line: amount}, "average_plan": {...}, "line_people": {...},
     "people": [ per-person standings rows, ranked by total ]}.
    Each people row: competitor_id, name, hometown, starting,
    rounds {n: amount}, average, total, position, place, tied."""
    numbers = round_numbers(conn, event["id"])
    by_round = {n: round_money(conn, event, n) for n in numbers}
    plan = average_plan(conn, event)
    avg = average_money(conn, event, plan)
    start = starting(conn, event["id"])

    people_of = line_people(conn, event)
    people_ids = set(start)
    for people in people_of.values():
        people_ids.update(people)

    round_pm = {n: per_person(m, people_of) for n, m in by_round.items()}
    avg_pm = per_person(avg, people_of)

    rows = []
    if people_ids:
        ph = ",".join("?" * len(people_ids))
        info = {r["id"]: r for r in conn.execute(
            f"SELECT id, name, hometown FROM competitors WHERE id IN ({ph})", list(people_ids))}
    else:
        info = {}
    for cid in people_ids:
        if cid not in info or not (info[cid]["name"] or "").strip():
            continue
        rounds_won = {n: round_pm[n].get(cid, 0.0) for n in numbers}
        a = avg_pm.get(cid, 0.0)
        s = start.get(cid, 0.0)
        rows.append({
            "competitor_id": cid, "name": info[cid]["name"], "hometown": info[cid]["hometown"] or "",
            "starting": s, "rounds": rounds_won, "average": a,
            "total": round(s + sum(rounds_won.values()) + a, 2),
        })
    rows.sort(key=lambda r: (-r["total"], r["name"]))
    for i, r in enumerate(rows):
        r["position"] = i + 1
        r["place"] = rows[i - 1]["place"] if i and abs(rows[i - 1]["total"] - r["total"]) < 0.005 else i + 1
    for i, r in enumerate(rows):
        r["tied"] = ((i > 0 and rows[i - 1]["place"] == r["place"])
                     or (i + 1 < len(rows) and rows[i + 1]["place"] == r["place"]))
    return {"rounds": by_round, "average": avg, "average_plan": plan, "people": rows, "round_numbers": numbers,
            "line_people": people_of}


# ---------------------------------------------------------------- all-around

# CPRA III.A.20: the rodeo all-around goes to the contestant winning the most
# money who entered and competed in two or more of saddle bronc, bareback,
# bull riding, tie-down roping, steer wrestling and team roping. Barrel
# racing, breakaway (VIII.F.3), novice and steer riding don't count. Each
# event can be switched in or out on its Money page; until then it's
# guessed from the event name.
_AA_WORDS = ("saddle bronc", "bareback", "bull riding", "tie-down", "tie down", "tiedown", "calf roping",
             "steer wrestling", "team roping", "steer roping")
_AA_NOT = ("novice", "breakaway", "barrel", "steer riding", "junior", "jr.", "youth", "pony", "mini")
ALL_AROUND_MIN_EVENTS = 2


def all_around_default(event_name):
    name = (event_name or "").lower()
    return any(w in name for w in _AA_WORDS) and not any(w in name for w in _AA_NOT)


def counts_for_all_around(event):
    """True if this event's money counts toward the rodeo all-around."""
    flag = event["all_around"] if "all_around" in event.keys() else None
    return bool(flag) if flag is not None else all_around_default(event["name"])


def _competed(conn, event):
    """Competitor ids who competed in this event (got on / made a run at
    least once): any entry that's not still pending or a No Show. Team
    roping counts both header and heeler."""
    ids = set()
    for r in conn.execute(
        """SELECT e.competitor_id, COALESCE(e.partner_id, c.partner_id) as partner_id
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ? AND COALESCE(e.status, 'pending') NOT IN ('pending', 'no_show')""",
            (event["id"],)):
        ids.add(r["competitor_id"])
        if event["is_team"] and r["partner_id"]:
            ids.add(r["partner_id"])
    return ids


def _turned_out_people(conn, event):
    """Competitor ids with a No Show (turned out) anywhere in this event,
    header and heeler both for team roping."""
    ids = set()
    for r in conn.execute(
        """SELECT e.competitor_id, COALESCE(e.partner_id, c.partner_id) as partner_id
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ? AND e.status = 'no_show'""", (event["id"],)):
        ids.add(r["competitor_id"])
        if event["is_team"] and r["partner_id"]:
            ids.add(r["partner_id"])
    return ids


def all_around(conn):
    """The rodeo all-around: money won at this rodeo (round + average money,
    not starting earnings) across the events that count, for everyone who
    competed in at least two of them. Returns
    {"events": [counting event rows], "rows": [ranked people]}; each row:
    competitor_id, name, hometown, total, by_event [(event id, name, amount)],
    events_label ("SB / SW"), position, place, tied. Only people who have
    won something are listed."""
    events = [e for e in conn.execute("SELECT * FROM events ORDER BY id") if counts_for_all_around(e)]
    people = {}
    # PRCA R12.4.1 / B10.7.16: only those who compete on every head in
    # every event entered qualify -- a turn-out anywhere rules them out.
    ruled_out = set()
    if is_prca():
        for ev in events:
            ruled_out |= _turned_out_people(conn, ev)
    for ev in events:
        m = event_money(conn, ev)
        won = {p["competitor_id"]: round(p["total"] - p["starting"], 2) for p in m["people"]}
        for cid in _competed(conn, ev):
            p = people.setdefault(cid, {"events": [], "total": 0.0})
            p["events"].append((ev["id"], ev["name"], won.get(cid, 0.0)))
            p["total"] += won.get(cid, 0.0)
    eligible = {cid: p for cid, p in people.items()
                if len(p["events"]) >= ALL_AROUND_MIN_EVENTS and p["total"] > 0.004 and cid not in ruled_out}
    rows = []
    if eligible:
        ph = ",".join("?" * len(eligible))
        info = {r["id"]: r for r in conn.execute(
            f"SELECT id, name, hometown FROM competitors WHERE id IN ({ph})", list(eligible))}
        for cid, p in eligible.items():
            if cid not in info or not (info[cid]["name"] or "").strip():
                continue
            rows.append({
                "competitor_id": cid, "name": info[cid]["name"], "hometown": info[cid]["hometown"] or "",
                "total": round(p["total"], 2), "by_event": p["events"],
                "events_label": " / ".join(name for _, name, _ in p["events"]),
            })
    rows.sort(key=lambda r: (-r["total"], r["name"]))
    for i, r in enumerate(rows):
        r["position"] = i + 1
        r["place"] = rows[i - 1]["place"] if i and abs(rows[i - 1]["total"] - r["total"]) < 0.005 else i + 1
    for i, r in enumerate(rows):
        r["tied"] = ((i > 0 and rows[i - 1]["place"] == r["place"])
                     or (i + 1 < len(rows) and rows[i + 1]["place"] == r["place"]))
    return {"events": events, "rows": rows}


def person_total(money, competitor_id):
    row = next((r for r in money["people"] if r["competitor_id"] == competitor_id), None)
    return row["total"] if row else 0.0
