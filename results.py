"""The one place rankings are worked out.

Every screen and export that shows a placing -- the Leaderboards page, the
Announcer Screen, Who's Up, the round/aggregate XML files, "To Lead", and
the final scoring report -- gets its order from here, so they can never
disagree with each other about who is where.

Rules (see the handoff's domain rules):
  * Only entries with status == 'scored' count toward a placing.
  * Round placings group by round NUMBER, not a single performance -- several
    performances (e.g. "Perf #1" and "Slack #7") can share round number 1
    and are ranked together.
  * Judged events: higher wins. Timed events: lower wins.
  * Aggregate: every round in the event is combined per competitor. More
    completed head always ranks above fewer head, whatever the totals; only
    within the same head count does the total decide.
  * Ties: rows with the same score (and, for the aggregate, the same head
    count) are still listed in a fixed, repeatable order -- entry id for
    rounds, competitor id for the aggregate -- and each row carries both a
    sequential `position` (1, 2, 3, ...) and a shared `place` (1, 2, 2, 4)
    with a `tied` flag. Every screen and XML rank shows the tie-aware
    place ("T2" / "T2nd", see place_label / place_ordinal); `place` and
    `tied` will also drive money splits.
  * Entry lines: what places and gets paid is an ENTRY LINE, not a person.
    Usually that's one per person, but a contestant can enter an event
    twice (common in roughstock) -- entry 1 and entry 2 place and get
    paid separately, while money totals still add up per person (see
    money.py). For team events a line is the header + heeler pair, so one
    header roping with two heelers is two lines. Every row carries
    `line` (its key), `entry_no`, `entry_label` ("(2)" when the person
    has more than one entry in the event, else ""), and `partner_id`
    (this entry's partner, falling back to the competitor's own link).
"""
import scoring

# Two scores closer together than this are treated as equal. Scores are
# stored as floats (e.g. 41.5 + 42.0), so exact == comparisons on sums
# could split a real tie over a rounding hair.
_EPSILON = 1e-9


def _sort_key_score(value, scoring_type):
    # Rounded so float noise on a sum (12.4 + 10.4 vs 11.6 + 11.2) can't
    # order two genuinely tied totals by a rounding hair instead of by id.
    value = round(value, 6)
    return value if scoring.is_timed(scoring_type) else -value


def _assign_places(rows, same):
    """Fills in position / place / tied on already-ordered rows.
    same(a, b) says whether two neighbouring rows are tied."""
    for i, r in enumerate(rows):
        r["position"] = i + 1
        if i > 0 and same(rows[i - 1], r):
            r["place"] = rows[i - 1]["place"]
        else:
            r["place"] = i + 1
    for i, r in enumerate(rows):
        r["tied"] = (
            (i > 0 and rows[i - 1]["place"] == r["place"])
            or (i + 1 < len(rows) and rows[i + 1]["place"] == r["place"])
        )
    return rows


def _event_for_round_ids(conn, round_ids):
    if not round_ids:
        return None
    return conn.execute(
        "SELECT ev.* FROM rounds r JOIN events ev ON ev.id = r.event_id WHERE r.id = ?", (list(round_ids)[0],)
    ).fetchone()


def line_key(competitor_id, entry_no, partner_id, is_team):
    """The key an entry places and gets paid under. Solo: person + entry
    number. Team: the header + heeler pair."""
    if is_team:
        return f"{competitor_id}/{partner_id or 0}"
    return f"{competitor_id}#{entry_no or 1}"


def double_entered(conn, event_id):
    """Competitor ids with more than one entry number in this event (solo
    events only -- team pairs already read differently by partner)."""
    ev = conn.execute("SELECT is_team FROM events WHERE id = ?", (event_id,)).fetchone()
    if not ev or ev["is_team"]:
        return set()
    return {r[0] for r in conn.execute(
        """SELECT e.competitor_id FROM entries e JOIN rounds r ON r.id = e.round_id
           WHERE r.event_id = ? GROUP BY e.competitor_id HAVING COUNT(DISTINCT e.entry_no) > 1""",
        (event_id,))}


def entry_label(entry_no, doubled):
    """ "(2)" for a double-entered contestant, else "". """
    return f"({entry_no or 1})" if doubled else ""


def with_label(name, label):
    return f"{name} {label}" if label else name


def entry_lines(conn, event_id):
    """{entry_id: line} for every entry in an event."""
    ev = conn.execute("SELECT is_team FROM events WHERE id = ?", (event_id,)).fetchone()
    is_team = bool(ev and ev["is_team"])
    return {r["id"]: line_key(r["competitor_id"], r["entry_no"], r["partner_id"], is_team) for r in conn.execute(
        """SELECT e.id, e.competitor_id, e.entry_no, COALESCE(e.partner_id, c.partner_id) as partner_id
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN competitors c ON c.id = e.competitor_id
           WHERE r.event_id = ?""", (event_id,))}


def entry_line(conn, entry_id):
    """The line key for one entry, or None."""
    row = conn.execute(
        """SELECT e.competitor_id, e.entry_no, COALESCE(e.partner_id, c.partner_id) as partner_id, ev.is_team
           FROM entries e JOIN competitors c ON c.id = e.competitor_id
           JOIN rounds r ON r.id = e.round_id JOIN events ev ON ev.id = r.event_id WHERE e.id = ?""",
        (entry_id,)).fetchone()
    return line_key(row["competitor_id"], row["entry_no"], row["partner_id"], row["is_team"]) if row else None


def _event_round_ids(conn, event_id, round_number=None):
    if round_number is None:
        q = conn.execute("SELECT id FROM rounds WHERE event_id = ?", (event_id,))
    else:
        q = conn.execute(
            "SELECT id FROM rounds WHERE event_id = ? AND round_number = ?",
            (event_id, round_number),
        )
    return [r["id"] for r in q]


def round_results_for_ids(conn, round_ids, scoring_type):
    """Ranked scored entries for an explicit set of round ids (normally
    every performance sharing one round number). Each row is a dict with
    entry and competitor details plus position / place / tied."""
    if not round_ids:
        return []
    placeholders = ",".join("?" * len(round_ids))
    rows = conn.execute(
        f"""
        SELECT e.id as entry_id, e.competitor_id, e.round_id, e.score_value,
               e.draw_number, COALESCE(e.draw_animal, '') as draw_animal, e.entry_no,
               c.name, c.hometown, c.sponsor,
               COALESCE(e.partner_id, c.partner_id) as partner_id,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown
        FROM entries e
        JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
        WHERE e.round_id IN ({placeholders}) AND e.status = 'scored'
        """,
        list(round_ids),
    ).fetchall()
    rows = [dict(r) for r in rows]
    _add_line_fields(conn, round_ids, rows)
    rows.sort(key=lambda r: (_sort_key_score(r["score_value"], scoring_type), r["entry_id"]))
    return _assign_places(
        rows, lambda a, b: abs(a["score_value"] - b["score_value"]) < _EPSILON
    )


def round_results(conn, event_id, round_number, scoring_type):
    """Ranked scored entries for one round number of one event."""
    if round_number is None or round_number == "":
        return []
    return round_results_for_ids(conn, _event_round_ids(conn, event_id, round_number), scoring_type)


def _add_line_fields(conn, round_ids, rows):
    """Adds line / entry_label to result rows from one event."""
    ev = _event_for_round_ids(conn, round_ids)
    is_team = bool(ev and ev["is_team"])
    doubled = double_entered(conn, ev["id"]) if ev else set()
    for r in rows:
        r["line"] = line_key(r["competitor_id"], r["entry_no"], r["partner_id"], is_team)
        r["entry_label"] = entry_label(r["entry_no"], r["competitor_id"] in doubled)
    return rows


def aggregate_results_for_ids(conn, round_ids, scoring_type):
    """Per-line totals across an explicit set of round ids (normally one
    line per competitor -- see "Entry lines" above), ranked by head count
    first, then total. Each row has competitor details, total, head,
    line / entry_no / entry_label, and position / place / tied."""
    if not round_ids:
        return []
    placeholders = ",".join("?" * len(round_ids))
    runs = conn.execute(
        f"""
        SELECT e.id as entry_id, e.competitor_id, e.entry_no, e.score_value,
               c.name, c.hometown, c.sponsor,
               COALESCE(e.partner_id, c.partner_id) as partner_id,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown
        FROM entries e
        JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
        WHERE e.round_id IN ({placeholders}) AND e.status = 'scored'
        ORDER BY e.id
        """,
        list(round_ids),
    ).fetchall()
    runs = _add_line_fields(conn, round_ids, [dict(r) for r in runs])
    by_line = {}
    for r in runs:
        row = by_line.get(r["line"])
        if row is None:
            row = by_line[r["line"]] = {
                k: r[k] for k in ("competitor_id", "entry_no", "entry_label", "line", "name", "hometown",
                                  "sponsor", "partner_id", "partner", "partner_hometown")
            }
            row["total"], row["head"] = 0.0, 0
        row["total"] += r["score_value"]
        row["head"] += 1
    rows = list(by_line.values())
    rows.sort(key=lambda r: (-r["head"], _sort_key_score(r["total"], scoring_type), r["competitor_id"], r["line"]))
    return _assign_places(
        rows,
        lambda a, b: a["head"] == b["head"] and abs(a["total"] - b["total"]) < _EPSILON,
    )


def reassign_aggregate_places(rows):
    """Places a (filtered) list of aggregate rows again, same rules."""
    return _assign_places(
        rows,
        lambda a, b: a["head"] == b["head"] and abs(a["total"] - b["total"]) < _EPSILON,
    )


def aggregate_results(conn, event_id, scoring_type):
    """Aggregate standings for an event (every round combined)."""
    return aggregate_results_for_ids(conn, _event_round_ids(conn, event_id), scoring_type)


def find(rows, line):
    """The row for one entry line (see line_key) in round or aggregate
    results, or None."""
    return next((r for r in rows if r["line"] == line), None)


def leader(agg_rows):
    """Whoever currently leads the aggregate (first row), or None."""
    return agg_rows[0] if agg_rows else None


def ordinal(n):
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def place_label(row):
    """Tie-aware place for display: "T1" when tied, else "1"."""
    return f"T{row['place']}" if row.get("tied") else str(row["place"])


def place_ordinal(row):
    """Tie-aware ordinal place: "T1st" when tied, else "1st"."""
    return ("T" if row.get("tied") else "") + ordinal(row["place"])
