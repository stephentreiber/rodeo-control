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
               e.draw_number, COALESCE(e.draw_animal, '') as draw_animal,
               c.name, c.hometown, c.sponsor,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown
        FROM entries e
        JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON c.partner_id = pc.id
        WHERE e.round_id IN ({placeholders}) AND e.status = 'scored'
        """,
        list(round_ids),
    ).fetchall()
    rows = [dict(r) for r in rows]
    rows.sort(key=lambda r: (_sort_key_score(r["score_value"], scoring_type), r["entry_id"]))
    return _assign_places(
        rows, lambda a, b: abs(a["score_value"] - b["score_value"]) < _EPSILON
    )


def round_results(conn, event_id, round_number, scoring_type):
    """Ranked scored entries for one round number of one event."""
    if round_number is None or round_number == "":
        return []
    return round_results_for_ids(conn, _event_round_ids(conn, event_id, round_number), scoring_type)


def aggregate_results_for_ids(conn, round_ids, scoring_type):
    """Per-competitor totals across an explicit set of round ids, ranked by
    head count first, then total. Each row has competitor details, total,
    head, and position / place / tied."""
    if not round_ids:
        return []
    placeholders = ",".join("?" * len(round_ids))
    rows = conn.execute(
        f"""
        SELECT c.id as competitor_id, c.name, c.hometown, c.sponsor,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown,
               SUM(e.score_value) as total, COUNT(e.id) as head
        FROM entries e
        JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON c.partner_id = pc.id
        WHERE e.round_id IN ({placeholders}) AND e.status = 'scored'
        GROUP BY c.id
        """,
        list(round_ids),
    ).fetchall()
    rows = [dict(r) for r in rows]
    rows.sort(key=lambda r: (-r["head"], _sort_key_score(r["total"], scoring_type), r["competitor_id"]))
    return _assign_places(
        rows,
        lambda a, b: a["head"] == b["head"] and abs(a["total"] - b["total"]) < _EPSILON,
    )


def aggregate_results(conn, event_id, scoring_type):
    """Aggregate standings for an event (every round combined)."""
    return aggregate_results_for_ids(conn, _event_round_ids(conn, event_id), scoring_type)


def find(rows, competitor_id):
    """The row for one competitor in round or aggregate results, or None."""
    return next((r for r in rows if r["competitor_id"] == competitor_id), None)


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
