import os
import time
import xml.etree.ElementTree as ET
import xml.dom.minidom as minidom
from database import get_conn, get_setting, set_setting
import scoring
import importer
import results
import money
import library
import custom_fields

# Placeholder swapped for the literal "&#13;" (carriage return) character
# reference right before writing to disk. A raw CR character in .text would
# get end-of-line-normalized away (by our own minidom re-parse, and again by
# any XML parser that reads the file later), so the only reliable way to
# make a real line break survive inside a single text field is the numeric
# character reference -- entity references are exempt from that
# normalization per the XML spec. This is also the documented workaround
# broadcast/graphics text engines (vMix titles, Adobe/XPression-style data
# bindings) expect for embedding line breaks in XML-sourced text.
CR_PLACEHOLDER = "@@CRBREAK@@"


def join_with_cr(items):
    """Join a list of strings with a literal-carriage-return marker that
    survives to the final XML file as the &#13; entity."""
    return CR_PLACEHOLDER.join(items)


def _limited_rows(rows):
    """Trim to the configurable Settings limit ("" or non-numeric means no
    limit) -- shared by all_names/all_ranks/all_scores so they always stay
    the same length and line up row-for-row."""
    limit_raw = get_setting("names_field_limit", "10")
    if limit_raw.isdigit() and int(limit_raw) > 0:
        rows = rows[: int(limit_raw)]
    return rows


def _team_names(name, partner_name, label=""):
    """For team roping (or any partnered entry): 'Header Name/Heeler Name'
    and 'Header Last/Heeler Last'. Falls back to just the solo competitor's
    name/last name when there's no partner, so these fields are always
    populated and safe to bind regardless of event type. `label` is a
    double entry's "(2)" (leaderboards only), added after both forms:
    "JOHN SMITH (2)" / "SMITH (2)"."""
    if not partner_name:
        return results.with_label(name, label), results.with_label(importer.last_name(name), label)
    full = f"{name}/{partner_name}"
    last = f"{importer.last_name(name)}/{importer.last_name(partner_name)}"
    return full, last


def _add_all_fields(root, rows, score_for):
    """Adds all_ranks / all_names / all_lastnames / all_scores as four
    parallel CR-joined fields (same length, same order) so line N of each
    lines up with the same competitor -- for a leaderboard graphic built
    from text boxes instead of a repeating-row binding. score_for(row) -> str.
    all_names/all_lastnames use the same "Header/Heeler" formatting as
    team_full_names/team_last_names (falls back to just the solo name when
    there's no partner)."""
    limited = _limited_rows(rows)
    team_names = [_team_names(r["name"], r["partner"], r.get("entry_label", "")) for r in limited]
    # Tie-aware: tied competitors share a placing ("1", "T2", "T2", "4").
    _sub(root, "all_ranks", join_with_cr([results.place_label(r) for r in limited]))
    _sub(root, "all_names", join_with_cr([n[0] for n in team_names]))
    _sub(root, "all_lastnames", join_with_cr([n[1] for n in team_names]))
    _sub(root, "all_scores", join_with_cr([score_for(r) for r in limited]))


def _add_custom_fields(root, event_row, rows, score_for, total_for=None):
    """custom_a / custom_b (see custom_fields.py): all_custom_a and
    all_custom_b (CR-joined, lined up with all_names etc.), custom_a_N /
    custom_b_N per slot, and each row's own values in r["_custom"] for its
    <entry>. Always present; blank with no template. Never raises."""
    texts = {}
    try:
        conn = get_conn()
        templates = custom_fields.templates_for(conn, event_row) if event_row is not None else ("", "")
        conn.close()
        lib = None
        if any(templates):
            try:
                lib = library.get_conn()
            except Exception:
                lib = None
        for r in rows:
            r["_custom"] = ("", "")
            if any(templates):
                values = custom_fields.row_values(r, score_for(r), total_for(r) if total_for else "", lib)
                r["_custom"] = tuple(custom_fields.render(t, values) if t else "" for t in templates)
        if lib is not None:
            lib.close()
    except Exception as e:  # a bad template must never stop the leaderboard writing
        print(f"[Rodeo Control] custom fields skipped: {e}")
        for r in rows:
            r["_custom"] = ("", "")
    limited = _limited_rows(rows)
    _sub(root, "all_custom_a", join_with_cr([r["_custom"][0] for r in limited]))
    _sub(root, "all_custom_b", join_with_cr([r["_custom"][1] for r in limited]))
    count = _fixed_slot_count()
    for i in range(1, count + 1):
        r = rows[i - 1] if i <= len(rows) else None
        _sub(root, f"custom_a_{i}", r["_custom"][0] if r else "")
        _sub(root, f"custom_b_{i}", r["_custom"][1] if r else "")


FIXED_SLOT_FALLBACK = 20


def _fixed_slot_count():
    """How many individual numbered tags (rank_1, name_1, ...) to write.
    Reuses the Settings "Number of Competitors on Leaderboard" limit --
    but unlike the CR-joined all_* fields, a fixed set of individual tags
    can't be "unlimited" (the whole point is a document that never changes
    shape), so "All" falls back to a fixed default here specifically."""
    limit_raw = get_setting("names_field_limit", "10")
    if limit_raw.isdigit() and int(limit_raw) > 0:
        return int(limit_raw)
    return FIXED_SLOT_FALLBACK


def _add_numbered_fields(root, rows, score_for):
    """Adds rank_1/name_1/lastname_1/score_1, rank_2/name_2/..., always for
    the same fixed number of slots (blank past however many are actually
    on the board) -- for graphics software that can't parse the CR-joined
    all_* fields or bind to a repeating <entry> list at all. Slot count
    matches the Settings leaderboard-size limit."""
    count = _fixed_slot_count()
    limited = rows[:count]
    for i in range(1, count + 1):
        if i <= len(limited):
            r = limited[i - 1]
            full_name, last_name = _team_names(r["name"], r["partner"], r.get("entry_label", ""))
            _sub(root, f"rank_{i}", results.place_label(r))  # tie-aware: "T2"
            _sub(root, f"name_{i}", full_name)
            _sub(root, f"lastname_{i}", last_name)
            _sub(root, f"score_{i}", score_for(r))
        else:
            _sub(root, f"rank_{i}", "")
            _sub(root, f"name_{i}", "")
            _sub(root, f"lastname_{i}", "")
            _sub(root, f"score_{i}", "")


def _write_xml(root, filename):
    """Writes one export file, atomically (write to a .tmp then rename, so
    a reader never sees a half-written file). Deliberately swallows any
    write failure rather than letting it crash whatever scoring action
    triggered it -- the database write that matters has already
    succeeded by the time export_all() runs, and export_folder can be a
    network path (a UNC share, a mapped drive) rather than a local
    folder, which can drop out from under a live show for all kinds of
    ordinary reasons: a WiFi blip, the other machine asleep, the share
    disconnected. A scoring action failing outright over a transient
    graphics-export hiccup would be a much worse live-show problem than
    the export itself being briefly stale. The failure (and eventual
    recovery) is still recorded via set_setting so it can surface as a
    banner instead of silently going stale forever -- see
    xml_export_status() and the banner in base.html."""
    folder = get_setting("export_folder")
    path = os.path.join(folder, filename)
    try:
        os.makedirs(folder, exist_ok=True)
        rough = ET.tostring(root, encoding="utf-8")
        pretty = minidom.parseString(rough).toprettyxml(indent="  ", encoding="UTF-8")
        pretty = pretty.replace(CR_PLACEHOLDER.encode("utf-8"), b"&#13;")
        tmp_path = path + ".tmp"
        with open(tmp_path, "wb") as f:
            f.write(pretty)
        os.replace(tmp_path, path)  # atomic write so readers never see a half-written file
    except OSError as e:
        set_setting("xml_export_last_error", f"{filename}: {e}")
        set_setting("xml_export_last_error_at", str(int(time.time())))
        print(f"[Rodeo Control] XML export to {path} failed: {e}")
        return None
    set_setting("xml_export_last_error", "")
    set_setting("xml_export_last_success_at", str(int(time.time())))
    return path


def xml_export_status():
    """Whether the last export attempt succeeded, for the site-wide
    warning banner (see base.html) -- checked once per page load, not
    polled live, since this is meant to catch "the export path has been
    broken for a while," not track it second-by-second."""
    error = get_setting("xml_export_last_error", "")
    if not error:
        return None
    success_at = get_setting("xml_export_last_success_at", "")
    return {
        "error": error,
        "error_at": _format_epoch(get_setting("xml_export_last_error_at", "")),
        "success_at": _format_epoch(success_at) if success_at else "never this session",
    }


def _format_epoch(raw):
    # %I (not %-I/%#I) deliberately -- the no-leading-zero flag isn't
    # portable between Windows (%#I) and Mac/Linux (%-I), and this
    # runs on Windows.
    try:
        return time.strftime("%I:%M %p", time.localtime(int(raw)))
    except (ValueError, TypeError):
        return ""


def _sub(parent, tag, value):
    el = ET.SubElement(parent, tag)
    el.text = "" if value is None else str(value)
    return el


def _format_number(value, scoring_type):
    return scoring.format_number(value, scoring_type)


def _format_score(value, scoring_type):
    return _format_number(value, scoring_type)


def _compute_ranks(conn, event_id, round_number, line, scoring_type):
    """Returns (round_rank, aggregate_rank) as tie-aware ordinals ("2nd",
    or "T2nd" when tied), or "" if the competitor doesn't have a scored
    entry to rank yet. Both come from results.py, so they always agree
    with the leaderboards -- including the aggregate rule that more
    completed head ranks above fewer. `line` is the entry line (see
    results.line_key), so a double-entered contestant's ranks are for
    this entry."""
    round_rank = ""
    if round_number is not None:
        mine = results.find(results.round_results(conn, event_id, round_number, scoring_type), line)
        if mine:
            round_rank = results.place_ordinal(mine)

    agg_rank = ""
    mine = results.find(results.aggregate_results(conn, event_id, scoring_type), line)
    if mine:
        agg_rank = results.place_ordinal(mine)
    return round_rank, agg_rank


def _compute_aggregate_display(conn, event_id, line, scoring_type):
    """Returns 'total/head' (e.g. '186/2') for this competitor across every
    scored entry in the event, or "" if they haven't scored yet."""
    mine = results.find(results.aggregate_results(conn, event_id, scoring_type), line)
    if not mine or not mine["head"] or mine["total"] is None:
        return ""
    total_str = scoring.format_number(mine["total"], scoring_type)
    return f"{total_str}/{mine['head']}"


def _time_plus_penalty(status, score_value, penalty, scoring_type, fallback_display):
    """'4.5+10' style breakdown of raw run time and penalty, kept separate
    from the combined final time (round_score / leaderboards use the
    combined total, unaffected by this). No penalty on record just shows
    the plain time, same as round_score. Non-numeric statuses (NT/BO/etc.)
    fall back to whatever round_score already shows for them."""
    if status != "scored" or score_value is None:
        return fallback_display
    penalty = penalty or 0
    if penalty <= 0:
        return scoring.format_number(score_value, scoring_type)
    raw = score_value - penalty
    raw_str = scoring.format_number(raw, scoring_type)
    penalty_str = scoring.format_number(penalty, "judged")
    return f"{raw_str}+{penalty_str}"


def _money_texts(event_row, rows, won_by_line, ev_money):
    """Sets r["money_text"] / r["total_text"] on each leaderboard row --
    money won on this board (round or average) and total money won in
    the event -- or "" for both when money is off. Team roping is per man:
    the board's money is each roper's amount, and the total shows as
    "header/heeler" if their totals differ (e.g. different starting
    earnings), matching the Header/Heeler name format."""
    for r in rows:
        if not ev_money:
            r["money_text"], r["total_text"] = "", ""
            continue
        won = won_by_line.get(r["line"])
        r["money_text"] = money.format_money(won) if won else ""
        # Total money won is per PERSON: a double-entered contestant's two
        # lines both show their combined total.
        header_total = money.person_total(ev_money, r["competitor_id"])
        heeler = r.get("partner_id") if event_row["is_team"] else None
        if heeler:
            heeler_total = money.person_total(ev_money, heeler)
            if abs(header_total - heeler_total) >= 0.005:
                r["total_text"] = f"{money.format_money(header_total) or '$0'}/{money.format_money(heeler_total) or '$0'}"
                continue
        r["total_text"] = money.format_money(header_total) if header_total else ""
    return rows


def _add_money_fields(root, rows):
    """all_money / all_total_money (line-break fields, same length and order
    as all_names) and money_N / total_money_N (same fixed slot count as
    rank_N), so a graphic bound to this one file gets money too. Always
    present; blank when money is off or nothing has paid."""
    limited = _limited_rows(rows)
    for tag, key in (("all_money", "money_text"), ("all_total_money", "total_text")):
        values = [r[key] for r in limited]
        # Blank lines keep the money lined up with all_names, but if nobody
        # has any, the field is simply empty rather than a run of line breaks.
        _sub(root, tag, join_with_cr(values) if any(values) else "")
    count = _fixed_slot_count()
    for i in range(1, count + 1):
        r = rows[i - 1] if i <= len(rows[:count]) else None
        _sub(root, f"money_{i}", r["money_text"] if r else "")
        _sub(root, f"total_money_{i}", r["total_text"] if r else "")


# Who's Up stock tags (see library.py). The stats come only from outs
# recorded in the library, so they're incomplete -- stock_rodeos says how
# many rodeos they're drawn from.
STOCK_TAGS = ["stock_contractor", "stock_contractor_code", "stock_brand", "stock_name",
              "stock_outs", "stock_buckoff_pct", "stock_avg_score", "stock_rodeos",
              "stock_season_outs", "stock_season_buckoff_pct", "stock_season_avg_score", "stock_season_rodeos"]


def _stock_values(draw_animal, judged):
    """{tag: text} for the animal in draw_animal; every tag blank when
    there's no stock, it's not a roughstock event, or the library can't
    be read."""
    values = {t: "" for t in STOCK_TAGS}
    if not judged or not (draw_animal or "").strip():
        return values
    try:
        lib = library.get_conn()
        try:
            contractor, brand, name, animal = library.stock_for_text(lib, draw_animal)
            values.update(stock_contractor=library.contractor_name(lib, contractor) or contractor,
                          stock_contractor_code=contractor, stock_brand=brand, stock_name=name)
            if animal:
                st = library.stock_stats(lib, animal["id"])
                for prefix, block in (("stock_", st["career"]), ("stock_season_", st["season"])):
                    if block and block["outs"]:
                        values[prefix + "outs"] = str(block["outs"])
                        values[prefix + "buckoff_pct"] = library.format_pct(block["buckoff_pct"])
                        values[prefix + "avg_score"] = library.format_mark(block["avg_mark"])
                        values[prefix + "rodeos"] = str(block["rodeos"])
        finally:
            lib.close()
    except Exception as e:  # the library must never stop Who's Up from writing
        print(f"[Rodeo Control] stock stats unavailable: {e}")
    return values


# Who's Up contestant tags (see library.py person_stats): the current
# contestant's record in this event, from results recorded in the
# library (incomplete -- contestant_rodeos says from how many rodeos).
# Riding events fill outs/rides/ride %/buck-offs/high/average score;
# timed events fill runs/times/no times/fastest/average time.
_RIDE_KEYS = ["outs", "rides", "ride_pct", "buckoffs", "high_score", "avg_score"]
_RUN_KEYS = ["runs", "times", "no_times", "fastest", "avg_time"]
CONTESTANT_TAGS = (["contestant_" + k for k in _RIDE_KEYS + _RUN_KEYS + ["earnings", "total_earnings", "rodeos"]]
                   + ["contestant_season_" + k for k in _RIDE_KEYS + _RUN_KEYS + ["earnings", "total_earnings", "rodeos"]])


def _fmt_stat(key, value):
    if value is None:
        return ""
    if key == "ride_pct":
        return f"{value}%"
    if key in ("high_score", "avg_score", "fastest", "avg_time"):
        return f"{value:.2f}"
    return str(value)


def _contestant_values(name, event_name, role=""):
    values = {t: "" for t in CONTESTANT_TAGS}
    if not (name or "").strip():
        return values
    try:
        lib = library.get_conn()
        try:
            person = library.person_by_name(lib, name)
            if not person:
                return values
            st = library.person_stats(lib, person["id"])
            label = library.event_label(event_name, role)
            ev = next((e for e in st["events"] if e["event"] == label), None)
            for prefix, part in (("contestant_", "career"), ("contestant_season_", "season")):
                block = ev[part] if ev else None
                if block:
                    for k in (_RIDE_KEYS if block["kind"] == "ride" else _RUN_KEYS):
                        values[prefix + k] = _fmt_stat(k, block[k])
                won = ev["earnings"][part] if ev else None
                values[prefix + "earnings"] = money.format_money(won) if won else ""
                total = st["earnings"][part]
                values[prefix + "total_earnings"] = money.format_money(total) if total else ""
                rodeos = st["rodeos"][part]
                values[prefix + "rodeos"] = str(rodeos) if rodeos else ""
        finally:
            lib.close()
    except Exception as e:  # the library must never stop Who's Up from writing
        print(f"[Rodeo Control] contestant stats unavailable: {e}")
    return values


def export_whos_up():
    conn = get_conn()
    row = conn.execute(
        """
        SELECT e.id as entry_id, e.score_value, e.status, e.draw_number, e.penalty,
               e.competitor_id, e.round_id,
               c.name, c.hometown, c.sponsor, c.notes,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown,
               COALESCE(e.draw_animal, '') as draw_animal,
               ev.id as event_id, ev.name as event_name, ev.scoring_type, ev.is_team,
               r.name as round_name, r.round_number,
               w.guest_id,
               g.name as g_name, g.hometown as g_hometown,
               g.sponsor as g_sponsor, g.notes as g_notes
        FROM whos_up w
        LEFT JOIN entries e ON w.entry_id = e.id
        LEFT JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
        LEFT JOIN rounds r ON e.round_id = r.id
        LEFT JOIN events ev ON r.event_id = ev.id
        LEFT JOIN guests g ON w.guest_id = g.id
        WHERE w.id = 1
        """
    ).fetchone()

    root = ET.Element("whos_up")
    if row and row["guest_id"]:
        # Guests (royalty, sponsors, committee members, the anthem singer,
        # anyone else who needs a lower third but isn't a competitor)
        # share this exact same feed and tag set as the current
        # contestant, rather than a separate export -- smaller rodeos
        # running this app without a dedicated graphics operator get one
        # lower third that already works for all of it, with nothing new
        # to bind in the graphics software. Fields with no guest
        # equivalent (draw info, scores, ranks, event/round) are simply
        # left blank, not omitted -- same present-but-empty rule as the
        # rest of this export.
        _sub(root, "draw_number", "")
        _sub(root, "name", row["g_name"])
        _sub(root, "hometown", row["g_hometown"])
        _sub(root, "sponsor", row["g_sponsor"])
        _sub(root, "heeler_name", "")
        _sub(root, "heeler_hometown", "")
        _sub(root, "draw_animal", "")
        _sub(root, "notes", row["g_notes"])
        _sub(root, "event", "")
        _sub(root, "round", "")
        _sub(root, "round_score", "")
        _sub(root, "time_plus_penalty", "")
        _sub(root, "round_rank", "")
        _sub(root, "aggregate_rank", "")
        _sub(root, "aggregate_score", "")
        _sub(root, "round_money", "")
        _sub(root, "total_money", "")
        for tag in STOCK_TAGS + CONTESTANT_TAGS:
            _sub(root, tag, "")
    elif row and row["entry_id"]:
        # Show the penalty code (NT, BO, MO, DQ, etc.) once one's been
        # entered, not just a numeric score -- important for the audience
        # to see what happened on a ride/run, not just a blank field.
        score_display = scoring.display_for(row["status"], row["score_value"], row["scoring_type"])
        line = results.entry_line(conn, row["entry_id"])
        round_rank, agg_rank = _compute_ranks(
            conn, row["event_id"], row["round_number"], line, row["scoring_type"]
        )
        agg_display = _compute_aggregate_display(
            conn, row["event_id"], line, row["scoring_type"]
        )
        _sub(root, "draw_number", row["draw_number"])
        _sub(root, "name", row["name"])
        _sub(root, "hometown", row["hometown"])
        _sub(root, "sponsor", row["sponsor"])
        _sub(root, "heeler_name", row["partner"] if row["is_team"] else "")
        _sub(root, "heeler_hometown", row["partner_hometown"] if row["is_team"] else "")
        _sub(root, "draw_animal", row["draw_animal"])
        _sub(root, "notes", row["notes"])
        _sub(root, "event", row["event_name"])
        _sub(root, "round", row["round_name"])
        _sub(root, "round_score", score_display)
        _sub(root, "time_plus_penalty", _time_plus_penalty(
            row["status"], row["score_value"], row["penalty"], row["scoring_type"], score_display
        ))
        _sub(root, "round_rank", round_rank)
        _sub(root, "aggregate_rank", agg_rank)
        _sub(root, "aggregate_score", agg_display)
        # Money (see money.py): round_money once this round is complete;
        # total_money = starting earnings + every round's money + average
        # money for this contestant in this event. Blank when money is off.
        round_money_text, total_money_text = "", ""
        if money.enabled():
            ev = conn.execute("SELECT * FROM events WHERE id = ?", (row["event_id"],)).fetchone()
            ev_money = money.event_money(conn, ev)
            won = ev_money["rounds"].get(row["round_number"], {}).get(line)
            round_money_text = money.format_money(won) if won else ""
            total = money.person_total(ev_money, row["competitor_id"])
            total_money_text = money.format_money(total) if total else ""
        _sub(root, "round_money", round_money_text)
        _sub(root, "total_money", total_money_text)
        for tag, value in _stock_values(row["draw_animal"], row["scoring_type"] == "judged").items():
            _sub(root, tag, value)
        for tag, value in _contestant_values(row["name"], row["event_name"], "Header" if row["is_team"] else "").items():
            _sub(root, tag, value)
    else:
        for tag in ["draw_number", "name", "hometown", "sponsor", "heeler_name", "heeler_hometown",
                    "draw_animal", "notes", "event", "round", "round_score", "time_plus_penalty",
                    "round_rank", "aggregate_rank", "aggregate_score", "round_money", "total_money"] + STOCK_TAGS + CONTESTANT_TAGS:
            _sub(root, tag, "")
    conn.close()
    return _write_xml(root, "whos_up.xml")


def export_round_leaderboard():
    """Round leaderboard: groups by round NUMBER, not a single performance --
    several performances (e.g. "Perf #1" and "Slack #7") can share round
    number 1 and are combined here."""
    event_id = get_setting("live_event_id")
    round_number = get_setting("active_round_number")
    conn = get_conn()

    root = ET.Element("leaderboard")
    event_row = None
    rows = []
    scoring_type = "judged"

    if event_id and round_number != "":
        event_row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()

    if event_row:
        scoring_type = event_row["scoring_type"]
        rows = [dict(r) for r in results.round_results(conn, event_id, round_number, scoring_type)]
        # Round money (once the round is complete) and total money won,
        # from the same pass as the placings so they can't drift apart.
        ev_money = money.event_money(conn, event_row) if money.enabled() else None
        won = ev_money["rounds"].get(int(round_number), {}) if (ev_money and str(round_number).isdigit()) else {}
        _money_texts(event_row, rows, won, ev_money)

    conn.close()

    # A competitor's partner_id is a property of them as a person, not of
    # this specific event -- someone who ropes team and also runs tie-down
    # still carries their team partner link on their competitor record.
    # Only apply the header/heeler pairing when this event is actually
    # marked as a team event; otherwise blank it so team_full_names /
    # all_names never show a partner that has nothing to do with this
    # leaderboard.
    if not (event_row and event_row["is_team"]):
        rows = [dict(r) for r in rows]
        for r in rows:
            r["partner"] = ""

    # Root attributes and the all_* summary fields are always present, even
    # with nothing configured yet or nobody scored -- just empty -- rather
    # than the element being missing outright. Broadcast graphics data
    # bindings generally expect a stable, predictable document shape; a
    # tag that sometimes isn't there at all is far more likely to cause a
    # data-source error or a stale/frozen field than a tag that's simply
    # empty. The <entry> list itself is inherently variable-length by
    # nature (a leaderboard has as many rows as there are scores), so that
    # part legitimately does grow and shrink.
    root.set("event", event_row["name"] if event_row else "")
    root.set("round", f"Round {round_number}" if (event_row and round_number != "") else "")

    _add_all_fields(root, rows, lambda r: _format_score(r["score_value"], scoring_type))
    _add_numbered_fields(root, rows, lambda r: _format_score(r["score_value"], scoring_type))
    _add_money_fields(root, rows)
    _add_custom_fields(root, event_row, rows, lambda r: _format_score(r["score_value"], scoring_type))

    for r in rows:
        full_names, last_names = _team_names(r["name"], r["partner"], r.get("entry_label", ""))
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))  # tie-aware: "T2"
        _sub(entry_el, "name", results.with_label(r["name"], r.get("entry_label", "")))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "sponsor", r["sponsor"])
        _sub(entry_el, "draw_animal", r["draw_animal"])
        _sub(entry_el, "score", _format_score(r["score_value"], scoring_type))
        _sub(entry_el, "team_full_names", full_names)
        _sub(entry_el, "team_last_names", last_names)
        _sub(entry_el, "money", r["money_text"])
        _sub(entry_el, "total_money", r["total_text"])
        _sub(entry_el, "custom_a", r["_custom"][0])
        _sub(entry_el, "custom_b", r["_custom"][1])

    return _write_xml(root, "round_leaderboard.xml")


def export_aggregate_leaderboard():
    """Aggregate leaderboard: automatically combines a competitor's scores
    across every round in the event -- no manual round selection needed.
    Displayed as e.g. "186/2" (186 points on 2 head)."""
    event_id = get_setting("live_event_id")

    root = ET.Element("aggregate_leaderboard")
    conn = get_conn()

    event_row = None
    rows = []
    scoring_type = "judged"

    if event_id:
        event_row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()

    if event_row:
        scoring_type = event_row["scoring_type"]
        rows = [dict(r) for r in results.aggregate_results(conn, event_id, scoring_type)]
        # Average money (once it pays) and total money won, from the same
        # pass as the placings so they can't drift apart.
        ev_money = money.event_money(conn, event_row) if money.enabled() else None
        _money_texts(event_row, rows, ev_money["average"] if ev_money else {}, ev_money)

    conn.close()

    # Same reasoning as round_leaderboard.xml: a partner_id can carry over
    # from a completely different event, so only apply header/heeler
    # pairing when this event is actually marked as a team event.
    if not (event_row and event_row["is_team"]):
        rows = [dict(r) for r in rows]
        for r in rows:
            r["partner"] = ""

    # Same principle as round_leaderboard.xml: root attributes and the
    # all_* fields are always present (empty if there's nothing to show)
    # rather than the element being missing outright, since a stable
    # document shape is safer for a broadcast graphics data binding than
    # one that sometimes drops elements. <entry> is naturally variable
    # length, since a leaderboard has as many rows as there are scores.
    root.set("event", event_row["name"] if event_row else "")

    # Already ordered by results.aggregate_results: more completed head
    # always ranks ahead of fewer head; the total only decides within the
    # same head count.
    _add_all_fields(
        root, rows,
        lambda r: f"{_format_number(r['total'], scoring_type)}/{r['head']}",
    )
    _add_numbered_fields(
        root, rows,
        lambda r: f"{_format_number(r['total'], scoring_type)}/{r['head']}",
    )
    _add_money_fields(root, rows)
    _add_custom_fields(root, event_row, rows,
                       lambda r: f"{_format_number(r['total'], scoring_type)}/{r['head']}",
                       lambda r: _format_number(r["total"], scoring_type))

    for r in rows:
        full_names, last_names = _team_names(r["name"], r["partner"], r.get("entry_label", ""))
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))  # tie-aware: "T2"
        _sub(entry_el, "name", results.with_label(r["name"], r.get("entry_label", "")))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "sponsor", r["sponsor"])
        _sub(entry_el, "aggregate_score", f"{_format_number(r['total'], scoring_type)}/{r['head']}")
        _sub(entry_el, "total", _format_number(r["total"], scoring_type))
        _sub(entry_el, "head", r["head"])
        _sub(entry_el, "team_full_names", full_names)
        _sub(entry_el, "team_last_names", last_names)
        _sub(entry_el, "money", r["money_text"])
        _sub(entry_el, "total_money", r["total_text"])
        _sub(entry_el, "custom_a", r["_custom"][0])
        _sub(entry_el, "custom_b", r["_custom"][1])

    return _write_xml(root, "aggregate_leaderboard.xml")


def export_fifty_fifty():
    """50/50 jackpot lower third: a running total (updated whenever the
    committee wants it shown) and a winning number (filled in once drawn).
    No history/reset logic here -- just the two current values, always
    present even when blank, same rule as every other export."""
    conn = get_conn()
    row = conn.execute("SELECT total, winning_number FROM fifty_fifty WHERE id = 1").fetchone()
    conn.close()
    root = ET.Element("fifty_fifty")
    _sub(root, "total", row["total"] if row else "")
    _sub(root, "winning_number", row["winning_number"] if row else "")
    return _write_xml(root, "fifty_fifty.xml")


def _live_event_money(conn):
    """(event_row, event_money) for the live event when money is on, else
    (event_row or None, None)."""
    event_id = get_setting("live_event_id")
    event_row = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone() if event_id else None
    if not event_row or not money.enabled():
        return event_row, None
    return event_row, money.event_money(conn, event_row)


def export_round_money_leaderboard():
    """The live round's money winners, in round-result order, with round
    money as the score. Empty (every tag still present) until the round is
    complete, when money is off, or when the round pays nothing."""
    round_number = get_setting("active_round_number")
    conn = get_conn()
    event_row, ev_money = _live_event_money(conn)
    rows = []
    if ev_money and round_number.isdigit():
        won = ev_money["rounds"].get(int(round_number), {})
        rows = [dict(r) for r in results.round_results(conn, event_row["id"], int(round_number), event_row["scoring_type"])
                if won.get(r["line"])]
        for r in rows:
            r["money"] = won[r["line"]]
    conn.close()
    if not (event_row and event_row["is_team"]):
        for r in rows:
            r["partner"] = ""
    root = ET.Element("round_money_leaderboard")
    root.set("event", event_row["name"] if event_row else "")
    root.set("round", f"Round {round_number}" if (event_row and round_number != "") else "")
    score_for = lambda r: money.format_money(r["money"])  # noqa: E731
    _add_all_fields(root, rows, score_for)
    _add_numbered_fields(root, rows, score_for)
    scoring_type = event_row["scoring_type"] if event_row else "judged"
    for r in rows:
        full_names, last_names = _team_names(r["name"], r["partner"], r.get("entry_label", ""))
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))
        _sub(entry_el, "name", results.with_label(r["name"], r.get("entry_label", "")))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "sponsor", r["sponsor"])
        _sub(entry_el, "score", _format_score(r["score_value"], scoring_type))
        _sub(entry_el, "money", score_for(r))
        _sub(entry_el, "team_full_names", full_names)
        _sub(entry_el, "team_last_names", last_names)
    return _write_xml(root, "round_money_leaderboard.xml")


def export_average_money_leaderboard():
    """The live event's average money winners, in average order, with
    average money as the score and each one's total money won. Empty
    (every tag still present) until the average pays, or when money is off."""
    conn = get_conn()
    event_row, ev_money = _live_event_money(conn)
    rows = []
    if ev_money and ev_money["average"]:
        plan = ev_money["average_plan"]
        ph_ids = [r[0] for r in conn.execute(
            f"SELECT id FROM rounds WHERE event_id = ? AND round_number IN ({','.join('?' * len(plan['covers']))})",
            [event_row["id"], *plan["covers"]])]
        won = ev_money["average"]
        rows = [dict(r) for r in results.aggregate_results_for_ids(conn, ph_ids, event_row["scoring_type"])
                if won.get(r["line"])]
        for r in rows:
            r["money"] = won[r["line"]]
            r["total_money"] = money.person_total(ev_money, r["competitor_id"])
    conn.close()
    if not (event_row and event_row["is_team"]):
        for r in rows:
            r["partner"] = ""
    root = ET.Element("average_money_leaderboard")
    root.set("event", event_row["name"] if event_row else "")
    score_for = lambda r: money.format_money(r["money"])  # noqa: E731
    _add_all_fields(root, rows, score_for)
    _add_numbered_fields(root, rows, score_for)
    scoring_type = event_row["scoring_type"] if event_row else "judged"
    for r in rows:
        full_names, last_names = _team_names(r["name"], r["partner"], r.get("entry_label", ""))
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))
        _sub(entry_el, "name", results.with_label(r["name"], r.get("entry_label", "")))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "sponsor", r["sponsor"])
        _sub(entry_el, "aggregate_score", f"{_format_number(r['total'], scoring_type)}/{r['head']}")
        _sub(entry_el, "money", score_for(r))
        _sub(entry_el, "total_money", money.format_money(r["total_money"]))
        _sub(entry_el, "team_full_names", full_names)
        _sub(entry_el, "team_last_names", last_names)
    return _write_xml(root, "average_money_leaderboard.xml")


def export_money_leaderboard():
    """Everyone in the live event who has won money, ranked by total money
    won (starting earnings + round money + average money). Per man for
    team roping, so header and heeler each have their own row. Empty
    (every tag still present) when money is off or nobody has won yet."""
    conn = get_conn()
    event_row, ev_money = _live_event_money(conn)
    rows = []
    if ev_money:
        rows = [dict(p, partner="") for p in ev_money["people"] if p["total"] > 0]
    conn.close()
    root = ET.Element("money_leaderboard")
    root.set("event", event_row["name"] if event_row else "")
    score_for = lambda r: money.format_money(r["total"])  # noqa: E731
    _add_all_fields(root, rows, score_for)
    _add_numbered_fields(root, rows, score_for)
    for r in rows:
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))
        _sub(entry_el, "name", results.with_label(r["name"], r.get("entry_label", "")))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "starting_money", money.format_money(r["starting"]) if r["starting"] else "")
        rounds_total = sum(r["rounds"].values())
        _sub(entry_el, "round_money", money.format_money(rounds_total) if rounds_total else "")
        _sub(entry_el, "average_money", money.format_money(r["average"]) if r["average"] else "")
        _sub(entry_el, "total_money", score_for(r))
    return _write_xml(root, "money_leaderboard.xml")


def export_all_around_leaderboard():
    """The rodeo all-around (CPRA III.A.20, see money.all_around): most
    money won at this rodeo, across the events that count, by contestants
    who competed in two or more of them. Every tag always present; empty
    when money is off or nobody qualifies yet. Not tied to the live event."""
    rows = []
    if money.enabled():
        conn = get_conn()
        try:
            rows = [dict(r, partner="") for r in money.all_around(conn)["rows"]]
        except Exception as e:  # never let the all-around break a scoring action
            print(f"[Rodeo Control] all-around calculation failed: {e}")
            rows = []
        finally:
            conn.close()
    root = ET.Element("all_around_leaderboard")
    score_for = lambda r: money.format_money(r["total"])  # noqa: E731
    _add_all_fields(root, rows, score_for)
    limited = _limited_rows(rows)
    _sub(root, "all_hometowns", join_with_cr([r["hometown"] for r in limited]))
    _sub(root, "all_events", join_with_cr([r["events_label"] for r in limited]))
    _add_numbered_fields(root, rows, score_for)
    count = _fixed_slot_count()
    for i in range(1, count + 1):
        r = rows[i - 1] if i <= min(len(rows), count) else None
        _sub(root, f"hometown_{i}", r["hometown"] if r else "")
        _sub(root, f"events_{i}", r["events_label"] if r else "")
    for r in rows:
        entry_el = ET.SubElement(root, "entry")
        _sub(entry_el, "rank", results.place_label(r))
        _sub(entry_el, "name", r["name"])
        _sub(entry_el, "lastname", importer.last_name(r["name"]))
        _sub(entry_el, "hometown", r["hometown"])
        _sub(entry_el, "events", r["events_label"])
        _sub(entry_el, "total_money", score_for(r))
    return _write_xml(root, "all_around_leaderboard.xml")


def export_all():
    export_whos_up()
    export_round_leaderboard()
    export_aggregate_leaderboard()
    export_round_money_leaderboard()
    export_average_money_leaderboard()
    export_money_leaderboard()
    export_all_around_leaderboard()
    export_fifty_fifty()


def preview_custom(event_id, template, limit=5):
    """What a custom field template gives for an event's leaderboards right
    now: {"round": [...], "round_label": "Round 2", "aggregate": [...]}.
    Uses the live round if this is the live event, else the latest round
    with results. For the Custom Fields page."""
    conn = get_conn()
    out = {"round": [], "round_label": "", "aggregate": []}
    try:
        ev = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone() if event_id else None
        if not ev:
            return out
        st = ev["scoring_type"]
        numbers = [r[0] for r in conn.execute(
            "SELECT DISTINCT round_number FROM rounds WHERE event_id = ? ORDER BY round_number", (ev["id"],))]
        live = str(get_setting("live_event_id")) == str(ev["id"]) and get_setting("active_round_number")
        rows, chosen = [], None
        for n in ([int(live)] if live and str(live).isdigit() else []) + list(reversed(numbers)):
            rows = [dict(r) for r in results.round_results(conn, ev["id"], n, st)]
            if rows:
                chosen = n
                break
        ev_money = money.event_money(conn, ev) if money.enabled() else None
        if rows:
            won = ev_money["rounds"].get(int(chosen), {}) if ev_money else {}
            _money_texts(ev, rows, won, ev_money)
        agg = [dict(r) for r in results.aggregate_results(conn, ev["id"], st)]
        _money_texts(ev, agg, ev_money["average"] if ev_money else {}, ev_money)
        for group in (rows, agg):
            if not ev["is_team"]:
                for r in group:
                    r["partner"] = ""
        lib = library.get_conn()
        try:
            out["round"] = [custom_fields.render(template, custom_fields.row_values(
                r, _format_score(r["score_value"], st), "", lib)) for r in rows[:limit]]
            out["aggregate"] = [custom_fields.render(template, custom_fields.row_values(
                r, f"{_format_number(r['total'], st)}/{r['head']}", _format_number(r["total"], st), lib))
                for r in agg[:limit]]
        finally:
            lib.close()
        out["round_label"] = f"Round {chosen}" if chosen is not None else ""
    finally:
        conn.close()
    return out
