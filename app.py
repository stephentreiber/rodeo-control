import webbrowser
import threading
import os
import re
import json
import uuid
import socket
import shutil
import sqlite3
import tempfile
import datetime
import xml.etree.ElementTree as ET
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file, after_this_request

import database
from database import get_conn, init_db, get_setting, set_setting, DEFAULT_SETTINGS
import xml_export
import results
import money
import importer
import scoring
import scoring_report
import updater
import library
import judgedesk_server
try:  # JudgeDesk's WebSocket needs flask-sock; an update can arrive before install has been rerun
    from flask_sock import Sock
except ImportError:
    Sock = None
import custom_fields

app = Flask(__name__)
app.secret_key = "rodeo-local-app-secret"

# The bundled fonts never change, so let the browser keep them for a year
# instead of re-checking on every page load. Without this, each new page
# (switching rounds, say) briefly drew headings in the fallback font while
# the font was re-checked. Everything else in /static keeps Flask's
# default, so CSS/JS changes from an update show up straight away.
_flask_max_age = app.get_send_file_max_age


def _static_max_age(filename):
    if filename and filename.replace("\\", "/").startswith("fonts/"):
        return 365 * 24 * 3600
    return _flask_max_age(filename)


app.get_send_file_max_age = _static_max_age

# JudgeDesk (see judgedesk_server.py): the judging app's browser screens at
# /judgedesk/ and its WebSocket at /ws.
# If flask-sock isn't installed yet, Rodeo Control still runs and
# /judgedesk explains how to install it.
if Sock is not None:
    judgedesk = judgedesk_server.register(
        app, Sock(app),
        lambda: (get_setting("judgedesk_admin_pin", "") or "").strip() or judgedesk_server.DEFAULT_ADMIN_PIN)
else:
    judgedesk = None

    @app.route("/judgedesk")
    @app.route("/judgedesk/")
    @app.route("/judgedesk/<path:path>")
    def judgedesk_missing(path=""):
        return ("<h1>JudgeDesk needs one more package</h1><p>Close Rodeo Control, run <b>install.bat</b> "
                "(Windows) or <b>./install.sh</b> (Mac/Linux) again, then start Rodeo Control. That installs "
                "flask-sock, which JudgeDesk uses to talk to judges' phones.</p>"), 503
app.jinja_env.globals["is_timed"] = scoring.is_timed
app.jinja_env.globals["scoring_short_label"] = scoring.short_label
app.jinja_env.globals["SCORING_TYPES"] = scoring.SCORING_TYPES

# ---------- Startup: new rodeo vs. continue a saved one ----------
# In-memory only, deliberately not a persisted setting -- this is meant
# to re-prompt every time the app process actually starts (run.bat /
# python app.py), matching "on app startup" literally, without needing
# any settings-table bookkeeping. A Flask dev server restart (the only
# time this process re-runs from scratch) is exactly when re-asking
# makes sense; nothing else should ever flip it back to False except
# the explicit "Switch Rodeo" action in Settings.
_startup_choice_made = False

SAVED_RODEOS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_rodeos")
os.makedirs(SAVED_RODEOS_DIR, exist_ok=True)

# Requests to these prefixes are never redirected to the startup prompt,
# even before a choice has been made -- judges' phones and the
# Announcer Screen are separate devices with no way to answer "new or
# continue", and blocking them would break live scoring the moment
# someone opens the judge link before the scorekeeper has picked.
_STARTUP_EXEMPT_PREFIXES = ("/judge", "/announcer", "/static", "/start", "/ws")  # /judge covers /judgedesk


@app.before_request
def _require_startup_choice():
    if _startup_choice_made:
        return None
    if request.path.startswith(_STARTUP_EXEMPT_PREFIXES):
        return None
    return redirect(url_for("start_page"))

STANDARD_EVENTS = [
    "Bareback Riding", "Saddle Bronc", "Bull Riding", "Barrel Racing",
    "Tie-Down Roping", "Team Roping", "Steer Wrestling", "Breakaway Roping",
]

# Curated theme presets for the main app (Settings > Appearance) -- a
# full raw color picker was tried once already and removed (see the
# dead-settings cleanup in database.init_db), so this is a deliberately
# small, capped set of pre-tested combinations instead of open-ended
# customization. Each was chosen for two things: staying legible against
# the app's fixed dark surfaces (--color-surface/-alt, --color-text),
# and staying clearly distinct in hue from the app's fixed semantic
# colors -- danger red (#e35c4e), success green (#3ecf7a), and
# warning/penalty gold (#e0b23f) -- so a branding choice can never be
# mistaken at a glance for an error, a save confirmation, or a penalty
# flag during live scoring. "primary"/"accent" replace --color-primary/
# --color-accent; "tint" replaces --color-tint (the very dark near-black
# shade used for subtle backgrounds like the topbar and table headers).
THEME_PRESETS = {
    "yellow": {"label": "JudgeDesk Yellow", "primary": "#ffcc00", "accent": "#ffcc00", "tint": "#000000"},
    "blue":   {"label": "Ocean Blue",   "primary": "#3b5fd9", "accent": "#4f7cff", "tint": "#0a0e1a"},
    "red":    {"label": "Burgundy Red", "primary": "#7a2b3d", "accent": "#a8455c", "tint": "#170a0d"},
    "green":  {"label": "Forest Green", "primary": "#2e6b45", "accent": "#47a06a", "tint": "#0a140d"},
    "orange": {"label": "Burnt Orange", "primary": "#b6531b", "accent": "#d97a3e", "tint": "#170f08"},
    "purple": {"label": "Royal Purple", "primary": "#6b46c1", "accent": "#8b6cf0", "tint": "#120a1a"},
    "teal":   {"label": "Deep Teal",    "primary": "#1f7a7a", "accent": "#2fb8b8", "tint": "#081414"},
    "pink":   {"label": "Rose Pink",    "primary": "#ab3568", "accent": "#d1608f", "tint": "#170a12"},
    "gray":   {"label": "Slate Gray",   "primary": "#4a5568", "accent": "#6b7a94", "tint": "#0d0f14"},
}
DEFAULT_THEME_PRESET = "yellow"

# Text that sits ON a theme colour (a filled button, the active tab): dark
# for light colours like yellow, white for dark ones. Uses WCAG relative
# luminance and picks whichever of the two contrasts more.
ON_LIGHT_TEXT = "#1a1a1a"
ON_DARK_TEXT = "#ffffff"


def _on_color(hex_color):
    h = (hex_color or "").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    except ValueError:
        return ON_DARK_TEXT
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    # contrast vs white = 1.05/(lum+.05); vs near-black (#1a1a1a, lum ~.010) = (lum+.05)/.06
    return ON_LIGHT_TEXT if (lum + 0.05) / 0.06 > 1.05 / (lum + 0.05) else ON_DARK_TEXT


def _current_theme():
    """The resolved (key, preset dict) for whatever's saved in Settings --
    always a valid entry, even if the stored key is stale (e.g. a
    preset removed in a future update) or missing entirely."""
    key = get_setting("color_preset", DEFAULT_THEME_PRESET)
    if key not in THEME_PRESETS:
        key = DEFAULT_THEME_PRESET
    return key, THEME_PRESETS[key]

STATUS_LABELS = scoring.STATUS_LABELS


def _judge_names():
    """Custom display names for judge seats 1-4, from Settings --
    defaults to "Judge N" for any seat that hasn't been given a name.
    Used everywhere a seat number would otherwise be shown alone: the
    seat picker, a judge's own scoring screen, the scorekeeper's Judges
    grid, and any disagreement messages -- so the scorekeeper can see
    exactly who's missing a score instead of just an anonymous number."""
    return {seat: (get_setting(f"judge_name_{seat}", "").strip() or f"Judge {seat}") for seat in range(1, 5)}


def _video_review_enabled():
    """Whether the VR (Video Review) quick-entry code is turned on for
    this rodeo -- off by default since not every rodeo has video review
    available (see the Settings page)."""
    return bool(get_setting("enable_video_review", DEFAULT_SETTINGS["enable_video_review"]))


def _judge_outcomes():
    """scoring.JUDGE_OUTCOMES, plus VR when this rodeo has video review
    turned on. VR is opt-in per rodeo, not a fixed part of the outcome
    vocabulary like BO/DG/MO/etc. -- computed per-request (rather than
    baked into the module-level dict in scoring.py) since the setting
    can be flipped anytime, and every place that shows or accepts a
    judge outcome needs to agree on whether VR currently counts."""
    outcomes = dict(scoring.JUDGE_OUTCOMES)
    if _video_review_enabled():
        outcomes["VR"] = "Video Review"
    return outcomes


def _judge_outcomes_no_rider_score():
    """scoring.JUDGE_OUTCOMES_NO_RIDER_SCORE, unchanged -- VR deliberately
    does NOT belong in this list. A video review often confirms the
    score as given rather than negating it, so unlike BO/DG/MO/SLAP
    (which always mean there's no score at all), a judge flagging VR
    still needs to give their normal rider score alongside it -- that's
    what ends up held pending review (see finalize_judge_score)."""
    return list(scoring.JUDGE_OUTCOMES_NO_RIDER_SCORE)


@app.context_processor
def inject_globals():
    conn = get_conn()
    nav_events = conn.execute("SELECT id, name FROM events ORDER BY position, created_at").fetchall()
    live_event_id = get_setting("live_event_id")
    live_event_name = None
    live_round_numbers = []
    if live_event_id:
        row = conn.execute("SELECT name FROM events WHERE id = ?", (live_event_id,)).fetchone()
        if row:
            live_event_name = row["name"]
            nums = conn.execute(
                "SELECT DISTINCT round_number FROM rounds WHERE event_id = ? ORDER BY round_number",
                (live_event_id,),
            ).fetchall()
            live_round_numbers = [n["round_number"] for n in nums]
    conn.close()
    rodeo_name = get_setting("rodeo_name", "My Rodeo")
    theme_key, theme = _current_theme()
    return {
        "rodeo_name": rodeo_name,
        "xml_export_status": xml_export.xml_export_status(),
        "nav_events": nav_events,
        "nav_live_event_id": live_event_id,
        "nav_live_event_name": live_event_name,
        "nav_live_round_numbers": live_round_numbers,
        "nav_active_round_number": get_setting("active_round_number"),
        "judge_names": _judge_names(),
        "enable_video_review": _video_review_enabled(),
        "money_enabled": money.enabled(),
        "money_split_unclaimed": money.split_unclaimed(),
        "money_rulebook": money.rulebook(),
        "money_rulebook_label": money.rulebook_label(),
        "theme_preset_key": theme_key,
        "theme_primary": theme["primary"],
        "theme_accent": theme["accent"],
        "theme_tint": theme["tint"],
        "theme_on_primary": _on_color(theme["primary"]),
        "theme_on_accent": _on_color(theme["accent"]),
    }


@app.route("/live/event", methods=["POST"])
def set_live_event():
    eid = request.form.get("event_id", "").strip()
    if eid:
        set_setting("live_event_id", eid)
        set_setting("active_round_number", "")  # reset round choice on event switch
        xml_export.export_all()
    return redirect(request.referrer or url_for("index"))


@app.route("/live/round", methods=["POST"])
def set_live_round():
    num = request.form.get("round_number", "").strip()
    if num:
        set_setting("active_round_number", num)
        xml_export.export_all()
    return redirect(request.referrer or url_for("index"))


# ---------- Dashboard ----------
@app.route("/")
def index():
    conn = get_conn()
    events = conn.execute("SELECT * FROM events ORDER BY position, created_at").fetchall()
    counts = conn.execute("SELECT COUNT(*) as n FROM competitors").fetchone()
    conn.close()
    return render_template("index.html", events=events, competitor_count=counts["n"])


# ---------- Competitors ----------
def _try_link_partner(conn, competitor_id):
    """Best-effort partner_id linking for a single competitor -- repairs
    a one-directional link (this competitor already points at a partner
    by id, but that partner doesn't point back -- e.g. from data that
    only ever got linked in one direction, see the startup backfill in
    database.py), and otherwise tries a fresh match by name against the
    free-text `partner` field, in EITHER direction.

    The original one-shot check (both here and in database.py's startup
    migration) only ever set ONE side of the relationship, and excluded
    any candidate that already had a partner_id set at all -- which
    meant a partner who was already correctly linked TO this competitor
    still couldn't get linked back FROM this competitor, since having
    any partner_id looked identical to "already paired with someone
    else." This version treats "already points back to me" as an
    always-safe case to complete, and only ever refuses to touch a
    side that's linked to some genuinely different competitor."""
    row = conn.execute("SELECT * FROM competitors WHERE id = ?", (competitor_id,)).fetchone()
    if not row:
        return

    # This competitor already has an id-based link -- the highest-
    # confidence case, since it's an explicit reference, not a text
    # guess. Make sure the other side points back, unless it's already
    # linked to someone else entirely (never overwrite that).
    if row["partner_id"]:
        target = conn.execute(
            "SELECT id, partner_id FROM competitors WHERE id = ?", (row["partner_id"],)
        ).fetchone()
        if target and not target["partner_id"]:
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (competitor_id, target["id"]))
        return

    # No id-based link on this side yet -- but someone else might
    # already point at THIS competitor by id (the reverse of the case
    # above, just discovered from the other end). This is the pure
    # one-directional id-link case with no free text at all to match
    # against, which the text fallback below can't see.
    reverse = conn.execute(
        "SELECT id FROM competitors WHERE partner_id = ? LIMIT 1", (competitor_id,)
    ).fetchone()
    if reverse:
        conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (reverse["id"], competitor_id))
        return

    # No id-based link either way -- fall back to matching by
    # name text, in either direction. A candidate that already points
    # back to this competitor counts as a match too (that's the
    # one-directional-repair case); a candidate linked to someone else
    # entirely is left alone.
    if row["partner"]:
        match = conn.execute(
            "SELECT id, partner_id FROM competitors WHERE UPPER(name) = UPPER(?) AND id != ?",
            (row["partner"], competitor_id),
        ).fetchone()
        if match and (not match["partner_id"] or match["partner_id"] == competitor_id):
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (match["id"], competitor_id))
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (competitor_id, match["id"]))
            return

    match = conn.execute(
        "SELECT id, partner_id FROM competitors WHERE UPPER(partner) = UPPER(?) AND id != ?",
        (row["name"], competitor_id),
    ).fetchone()
    if match and (not match["partner_id"] or match["partner_id"] == competitor_id):
        conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (match["id"], competitor_id))
        conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (competitor_id, match["id"]))


# ---------------------------------------------------------------- library

@app.route("/custom-fields", methods=["GET", "POST"])
def custom_fields_page():
    """Manage -> Custom Fields: the custom_a / custom_b leaderboard
    templates (see custom_fields.py), rodeo-wide and per event."""
    conn = get_conn()
    if request.method == "POST":
        for key in ("custom_a", "custom_b"):
            set_setting(key, request.form.get(key, "").strip())
        for ev in conn.execute("SELECT id FROM events").fetchall():
            for key in ("custom_a", "custom_b"):
                own = request.form.get(f"own_{key}__{ev['id']}")
                value = request.form.get(f"{key}__{ev['id']}", "").strip() if own else None
                conn.execute(f"UPDATE events SET {key} = ? WHERE id = ?", (value, ev["id"]))
        conn.commit()
        conn.close()
        xml_export.export_all()
        flash("Custom fields saved.", "success")
        return redirect(url_for("custom_fields_page"))
    events = conn.execute("SELECT * FROM events ORDER BY position, created_at").fetchall()
    conn.close()
    live = get_setting("live_event_id")
    chips = [{"key": k, "label": lab, "title": t} for k, (lab, t) in custom_fields.CHIPS.items()]
    return render_template("custom_fields.html", events=events, chips=chips,
                           custom_a=get_setting("custom_a", ""), custom_b=get_setting("custom_b", ""),
                           preview_event=int(live) if str(live).isdigit() else (events[0]["id"] if events else None))


@app.route("/custom-fields/preview", methods=["POST"])
def custom_fields_preview():
    data = request.get_json(silent=True) or {}
    try:
        return jsonify(xml_export.preview_custom(data.get("event_id"), data.get("template", "")))
    except Exception as e:
        return jsonify({"round": [], "aggregate": [], "round_label": "", "error": str(e)})


@app.route("/library")
def library_page():
    """Manage -> Library: updates waiting from this rodeo, plus the
    library itself (search, edit, delete, add)."""
    rodeo = get_conn()
    lib = library.get_conn()
    pending = library.pending_updates(rodeo, lib)
    stock_pending = library.pending_stock(rodeo, lib)
    results_pending = library.pending_results(rodeo, lib)
    people = library.people(lib)
    rodeo.close()
    lib.close()
    return render_template("library.html", pending=pending, people=people, stock_pending=stock_pending,
                           results_pending=results_pending,
                           safe_to_add=sum(1 for n in pending["new"] if not n["close"] and not n["close_new"]),
                           safe_stock=sum(1 for n in stock_pending["new"] if not n["close"]))


@app.route("/library/apply", methods=["POST"])
def library_apply():
    """One approval from the Library updates list (see library.py)."""
    action = request.form.get("action", "")
    cid = request.form.get("competitor_id", type=int)
    pid = request.form.get("person_id", type=int)
    field = request.form.get("field", "")
    rodeo = get_conn()
    lib = library.get_conn()
    pending = library.pending_updates(rodeo, lib)
    rodeo_changed = False
    msg = None
    if action == "add_all":
        added = 0
        for n in pending["new"]:
            if not n["close"] and not n["close_new"] and library.add_person(lib, n["name"], n["hometown"], n["sponsor"]):
                added += 1
        msg = f"Added {added} to the library."
    elif action == "add":
        n = next((n for n in pending["new"] if n["competitor_id"] == cid), None)
        if n and library.add_person(lib, n["name"], n["hometown"], n["sponsor"]):
            msg = f"Added {n['name']} to the library."
    elif action == "link":
        # A likely typo: give this rodeo's contestant the library's spelling
        # (and any hometown / sponsor they're missing).
        person = lib.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
        comp = rodeo.execute("SELECT * FROM competitors WHERE id = ?", (cid,)).fetchone()
        if person and comp:
            clash = rodeo.execute("SELECT id FROM competitors WHERE UPPER(name) = ? AND id != ?",
                                  (library.norm(person["name"]), cid)).fetchone()
            if clash:
                msg = (f"{person['name']} is already in this rodeo as well as {comp['name']}. If they're the same "
                       f"person, rename {comp['name']} to {person['name']} on the draw sheet: that merges the two.")
            else:
                rodeo.execute(
                    "UPDATE competitors SET name = ?, hometown = CASE WHEN TRIM(COALESCE(hometown, '')) = '' "
                    "THEN ? ELSE hometown END, sponsor = CASE WHEN TRIM(COALESCE(sponsor, '')) = '' THEN ? "
                    "ELSE sponsor END WHERE id = ?",
                    (person["name"], person["hometown"], person["sponsor"], cid))
                rodeo_changed = True
                msg = f"Changed {comp['name']} to {person['name']} in this rodeo."
    elif action in ("update_library", "use_library") and field in library.PERSON_FIELDS:
        ch = next((c for c in pending["changes"] if c["competitor_id"] == cid and c["field"] == field), None)
        if ch and action == "update_library":
            library.update_person(lib, ch["person_id"], **{field: ch["rodeo_value"]})
            msg = f"Updated {ch['name']}'s {field} in the library."
        elif ch:
            rodeo.execute(f"UPDATE competitors SET {field} = ? WHERE id = ?", (ch["library_value"], cid))
            rodeo_changed = True
            msg = f"Changed {ch['name']}'s {field} in this rodeo to the library's."
    elif action == "add_contractor":
        code = library.norm(request.form.get("code", ""))
        if library.add_contractor(lib, code, request.form.get("contractor_name", "")):
            msg = f"Added contractor {code}."
    elif action in ("add_stock", "add_all_stock"):
        stock = library.pending_stock(rodeo, lib)
        key = request.form.get("key", "")
        added = 0
        for n in stock["new"]:
            if (action == "add_stock" and n["key"] == key) or (action == "add_all_stock" and not n["close"]):
                if library.add_stock(lib, n["contractor"], n["brand"], n["name"]):
                    added += 1
        msg = f"Added {added} animal{'s' if added != 1 else ''} to the library." if added else None
    elif action == "rename_stock":
        stock = library.pending_stock(rodeo, lib)
        item = next((r for r in stock["renamed"] if r["key"] == request.form.get("key", "")), None)
        if item:
            a = item["stock"]
            library.update_stock(lib, a["id"], a["contractor"], a["brand"], item["name"])
            msg = f"Renamed {library.stock_label(a)} to {item['name']} in the library."
    elif action == "record_outs":
        stock = library.pending_stock(rodeo, lib)
        n = library.record_outs(rodeo, lib, stock["outs"], stock["changed_outs"])
        msg = f"Recorded {n} out{'s' if n != 1 else ''} in the library."
    elif action == "record_results":
        runs, won = library.record_results(rodeo, lib, library.pending_results(rodeo, lib))
        msg = f"Recorded {runs} ride{'s' if runs != 1 else ''}/run{'s' if runs != 1 else ''}" + (
            f" and {won} earnings" if won else "") + " in the library."
    elif action == "skip":
        key = request.form.get("key", "")
        if key:
            library.dismiss(rodeo, key)
    lib.commit()
    rodeo.commit()
    lib.close()
    rodeo.close()
    if rodeo_changed:
        xml_export.export_all()
    if msg:
        flash(msg, "success")
    return redirect(url_for("library_page") + "#updates")


@app.route("/library/stock")
def library_stock_page():
    """Manage -> Library -> Stock: bucking stock with their stats,
    contractors, and the season start date."""
    lib = library.get_conn()
    animals = []
    names = {c["code"]: c["name"] for c in library.contractors(lib)}
    for a in library.stock_list(lib):
        st = library.stock_stats(lib, a["id"])
        animals.append({"row": a, "label": library.stock_label(a), "stats": st,
                        "contractor_name": names.get(a["contractor"], "")})
    data = dict(animals=animals, contractors=library.contractors(lib), season=library.season_start(lib))
    lib.close()
    return render_template("library_stock.html", **data)


@app.route("/library/stock/<int:sid>")
def library_stock_detail(sid):
    lib = library.get_conn()
    a = lib.execute("SELECT * FROM stock WHERE id = ?", (sid,)).fetchone()
    if not a:
        lib.close()
        flash("That animal isn't in the library any more.")
        return redirect(url_for("library_stock_page"))
    data = dict(animal=a, label=library.stock_label(a), stats=library.stock_stats(lib, sid),
                outs=library.outs_for(lib, sid), outcomes=library.OUTCOMES, season=library.season_start(lib),
                contractor_name=library.contractor_name(lib, a["contractor"]),
                others=[(o["id"], library.stock_label(o)) for o in library.stock_list(lib) if o["id"] != sid])
    lib.close()
    return render_template("library_stock_detail.html", **data)


@app.route("/library/stock/<int:sid>/edit", methods=["POST"])
def library_stock_edit(sid):
    lib = library.get_conn()
    if request.form.get("delete"):
        library.delete_stock(lib, sid)
        lib.commit()
        lib.close()
        flash("Removed from the library, with its outs.", "success")
        return redirect(url_for("library_stock_page"))
    if request.form.get("merge_into"):
        keep = request.form.get("merge_into", type=int)
        if keep and lib.execute("SELECT 1 FROM stock WHERE id = ?", (keep,)).fetchone():
            library.merge_stock(lib, keep, sid)
            lib.commit()
            lib.close()
            flash("Merged. Their outs are combined.", "success")
            return redirect(url_for("library_stock_detail", sid=keep))
    error = library.update_stock(lib, sid, request.form.get("contractor", ""), request.form.get("brand", ""),
                                 request.form.get("name", ""))
    lib.commit()
    lib.close()
    if error:
        flash(error)
    else:
        flash("Saved.", "success")
    return redirect(url_for("library_stock_detail", sid=sid))


@app.route("/library/stock/add", methods=["POST"])
def library_stock_add():
    lib = library.get_conn()
    sid = library.add_stock(lib, request.form.get("contractor", ""), request.form.get("brand", ""),
                            request.form.get("name", ""))
    lib.commit()
    lib.close()
    if sid:
        flash("Added to the library.", "success")
    else:
        flash("That animal is already in the library (or needs a brand or a name).")
    return redirect(url_for("library_stock_page") + "#stock")


@app.route("/library/contractors/<int:cid>", methods=["POST"])
def library_contractor_edit(cid):
    lib = library.get_conn()
    if request.form.get("delete"):
        lib.execute("DELETE FROM contractors WHERE id = ?", (cid,))
        flash("Contractor removed. Their stock stays in the library.", "success")
    else:
        error = library.update_contractor(lib, cid, request.form.get("code", ""), request.form.get("name", ""))
        if error:
            flash(error)
        else:
            flash("Saved.", "success")
    lib.commit()
    lib.close()
    xml_export.export_all()
    return redirect(url_for("library_stock_page") + "#contractors")


@app.route("/library/contractors/add", methods=["POST"])
def library_contractor_add():
    lib = library.get_conn()
    code = library.norm(request.form.get("code", ""))
    if library.add_contractor(lib, code, request.form.get("name", "")):
        flash(f"Added contractor {code}.", "success")
    elif code:
        flash(f"{code} is already in the library.")
    lib.commit()
    lib.close()
    return redirect(url_for("library_stock_page") + "#contractors")


@app.route("/library/people/add", methods=["POST"])
def library_add_person():
    lib = library.get_conn()
    name = importer.format_name(request.form.get("name", ""))
    if library.add_person(lib, name, importer.fix_hometown(request.form.get("hometown", "").strip()),
                          request.form.get("sponsor", "")):
        flash(f"Added {library.norm(name)} to the library.", "success")
    elif name:
        flash(f"{library.norm(name)} is already in the library.")
    lib.commit()
    lib.close()
    return redirect(url_for("library_page", added=1))  # the Name box gets the cursor (and scrolls into view)


@app.route("/library/people/<int:pid>", methods=["GET", "POST"])
def library_edit_person(pid):
    """GET: one contestant's page (stats per event, earnings, results,
    edit, merge). POST: save an edit, delete, or merge."""
    lib = library.get_conn()
    if request.method == "GET":
        person = lib.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
        if not person:
            lib.close()
            flash("That person isn't in the library any more.")
            return redirect(url_for("library_page") + "#people")
        data = dict(person=person, stats=library.person_stats(lib, pid), runs=library.runs_for(lib, pid),
                    earnings=library.earnings_for(lib, pid), season=library.season_start(lib),
                    outcomes={**library.RIDE_OUTCOMES, **library.RUN_OUTCOMES},
                    others=[(o["id"], o["name"]) for o in library.people(lib) if o["id"] != pid])
        lib.close()
        return render_template("library_person.html", **data)
    back = request.form.get("back") == "detail"
    if request.form.get("merge_into"):
        keep = request.form.get("merge_into", type=int)
        if keep and lib.execute("SELECT 1 FROM people WHERE id = ?", (keep,)).fetchone():
            library.merge_person(lib, keep, pid)
            lib.commit()
            lib.close()
            flash("Merged. Their results and earnings are combined.", "success")
            return redirect(url_for("library_edit_person", pid=keep))
    if request.form.get("delete"):
        library.delete_person(lib, pid)
        error = None
        back = False
        flash("Removed from the library.", "success")
    else:
        error = library.update_person(
            lib, pid, name=importer.format_name(request.form.get("name", "")),
            hometown=importer.fix_hometown(request.form.get("hometown", "").strip()),
            sponsor=request.form.get("sponsor", ""))
        if error:
            flash(error)
        else:
            flash("Saved.", "success")
    lib.commit()
    lib.close()
    if back:
        return redirect(url_for("library_edit_person", pid=pid))
    return redirect(url_for("library_page") + "#people")



@app.route("/competitors", methods=["GET", "POST"])
def competitors():
    conn = get_conn()
    if request.method == "POST":
        partner_name = importer.format_name(request.form.get("partner", "").strip())
        cur = conn.execute(
            "INSERT INTO competitors (name, hometown, sponsor, partner, draw_animal, notes) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                importer.format_name(request.form["name"].strip()),
                importer.fix_hometown(request.form.get("hometown", "").strip()),
                request.form.get("sponsor", "").strip(),
                partner_name,
                importer.format_draw_animal(request.form.get("draw_animal", "").strip()),
                request.form.get("notes", "").strip(),
            ),
        )
        new_id = cur.lastrowid
        _try_link_partner(conn, new_id)
        conn.commit()
        conn.close()
        return redirect(url_for("competitors", added=1))  # cursor back in Name for the next one
    people = conn.execute(
        """
        SELECT c.id, c.name, c.hometown, c.sponsor, c.partner_id, c.draw_animal,
               c.notes, c.created_at, COALESCE(pc.name, c.partner) as partner
        FROM competitors c
        LEFT JOIN competitors pc ON c.partner_id = pc.id
        ORDER BY c.name
        """
    ).fetchall()
    conn.close()
    return render_template("competitors.html", people=people)


def _delete_entries(conn, where, params=()):
    """Deletes entries (WHERE clause on entries) and everything pointing at
    them: their judge scores, and Who's Up if it's showing one of them.
    Deleting the entries first fails the database's foreign-key check."""
    ids = [r[0] for r in conn.execute(f"SELECT id FROM entries WHERE {where}", params)]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        conn.execute(f"UPDATE whos_up SET entry_id = NULL WHERE entry_id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM judge_scores WHERE entry_id IN ({marks})", chunk)
        conn.execute(f"DELETE FROM entries WHERE id IN ({marks})", chunk)
    return len(ids)


@app.route("/competitors/<int:cid>/delete", methods=["POST"])
def delete_competitor(cid):
    conn = get_conn()
    _delete_entries(conn, "competitor_id = ?", (cid,))
    conn.execute("DELETE FROM starting_earnings WHERE competitor_id = ?", (cid,))
    # Nobody keeps pointing at them as a team partner.
    conn.execute("UPDATE entries SET partner_id = NULL WHERE partner_id = ?", (cid,))
    conn.execute("UPDATE competitors SET partner_id = NULL WHERE partner_id = ?", (cid,))
    conn.execute("DELETE FROM competitors WHERE id = ?", (cid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("competitors"))


# ---------- Events & Rounds ----------
@app.route("/events", methods=["GET", "POST"])
def events():
    conn = get_conn()
    if request.method == "POST":
        next_pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 as n FROM events").fetchone()["n"]
        name = request.form["name"].strip()
        is_team = 1 if (request.form.get("is_team") == "on" or importer.guess_is_team_event(name)) else 0
        conn.execute(
            "INSERT INTO events (name, scoring_type, is_team, position) VALUES (?, ?, ?, ?)",
            (name, request.form["scoring_type"], is_team, next_pos),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("events"))
    evts = conn.execute("SELECT * FROM events ORDER BY position, created_at").fetchall()
    conn.close()
    return render_template("events.html", events=evts, standard_events=STANDARD_EVENTS)


@app.route("/events/<int:eid>/move/<direction>", methods=["POST"])
def move_event(eid, direction):
    conn = get_conn()
    all_ev = conn.execute("SELECT id, position FROM events ORDER BY position, created_at").fetchall()
    idx = next((i for i, e in enumerate(all_ev) if e["id"] == eid), None)
    if idx is not None:
        swap_idx = idx - 1 if direction == "up" else idx + 1
        if 0 <= swap_idx < len(all_ev):
            other = all_ev[swap_idx]
            conn.execute("UPDATE events SET position = ? WHERE id = ?", (other["position"], eid))
            conn.execute("UPDATE events SET position = ? WHERE id = ?", (all_ev[idx]["position"], other["id"]))
            conn.commit()
    conn.close()
    return redirect(request.referrer or url_for("index"))


@app.route("/events/<int:eid>/delete", methods=["POST"])
def delete_event(eid):
    conn = get_conn()
    round_ids = [r["id"] for r in conn.execute("SELECT id FROM rounds WHERE event_id = ?", (eid,))]
    for rid in round_ids:
        _delete_entries(conn, "round_id = ?", (rid,))
    conn.execute("DELETE FROM rounds WHERE event_id = ?", (eid,))
    conn.execute("DELETE FROM event_payouts WHERE event_id = ?", (eid,))
    conn.execute("DELETE FROM starting_earnings WHERE event_id = ?", (eid,))
    conn.execute("DELETE FROM events WHERE id = ?", (eid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("events"))


@app.route("/events/<int:eid>/scoring_type", methods=["POST"])
def update_scoring_type(eid):
    """Auto-detected on import, but the guess isn't always right -- editable
    from the Dashboard so it's easy to fix without re-importing."""
    new_type = request.form.get("scoring_type", "")
    if new_type in scoring.SCORING_TYPES:
        conn = get_conn()
        conn.execute("UPDATE events SET scoring_type = ? WHERE id = ?", (new_type, eid))
        conn.commit()
        conn.close()
        xml_export.export_all()
    return redirect(request.referrer or url_for("index"))


@app.route("/events/<int:eid>/update_name", methods=["POST"])
def update_event_name(eid):
    name = request.form.get("name", "").strip()
    if name:
        conn = get_conn()
        conn.execute("UPDATE events SET name = ? WHERE id = ?", (name, eid))
        conn.commit()
        conn.close()
        xml_export.export_all()
    return redirect(request.referrer or url_for("events"))


@app.route("/events/<int:eid>/toggle_team", methods=["POST"])
def toggle_is_team(eid):
    """Whether this event shows a Heeler column and uses header/heeler
    pairing -- an explicit per-event setting rather than something
    inferred from any competitor's cross-event partner link, since a team
    roper can also be entered solo in an unrelated event."""
    conn = get_conn()
    row = conn.execute("SELECT is_team FROM events WHERE id = ?", (eid,)).fetchone()
    if row:
        conn.execute("UPDATE events SET is_team = ? WHERE id = ?", (0 if row["is_team"] else 1, eid))
        conn.commit()
    conn.close()
    return redirect(request.referrer or url_for("events"))


def _get_live_panel_context(conn):
    """Everything the Current Contestant panel needs to render, based
    purely on whoever is genuinely live (Who's Up) right now --
    entirely independent of which round or event page happens to be
    open. This is what makes the panel decoupled from navigation: a
    scorekeeper can browse to a totally different round (or event) to
    make an edit, and the panel keeps showing the actual live
    contestant -- including its own event's scoring type, so the
    penalty buttons / Judges section reflect the LIVE entry, not
    whatever page happens to be open. Returns None if nobody's live."""
    whos_up_entry_id = conn.execute("SELECT entry_id FROM whos_up WHERE id = 1").fetchone()["entry_id"]
    if not whos_up_entry_id:
        return None

    live = conn.execute(
        """
        SELECT e.round_id, r.event_id, r.locked as round_locked
        FROM entries e JOIN rounds r ON e.round_id = r.id
        WHERE e.id = ?
        """,
        (whos_up_entry_id,),
    ).fetchone()
    if not live:
        return None

    live_event = conn.execute("SELECT * FROM events WHERE id = ?", (live["event_id"],)).fetchone()
    if not live_event:
        return None

    raw_entries = conn.execute(
        """
        SELECT e.id, e.competitor_id, e.entry_no, e.draw_number, e.score_value, e.status, e.re_ride_taken,
               e.penalty_note, e.pending_penalty, e.pending_penalty_note, e.pending_score,
               c.name, c.hometown,
               COALESCE(pc.name, c.partner) as partner,
               pc.hometown as partner_hometown,
               COALESCE(e.draw_animal, '') as draw_animal,
               EXISTS(SELECT 1 FROM judge_scores js WHERE js.entry_id = e.id AND js.outcome = 'RR') as has_rr_flag
        FROM entries e
        JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
        WHERE e.round_id = ?
        ORDER BY e.draw_order
        """,
        (live["round_id"],),
    ).fetchall()

    # Computed once per round (not once per entry) -- see _aggregate_standings --
    # so browsing every contestant in a big round doesn't re-run the same
    # standings query over and over. Judged events only; timed events get a
    # blank to_lead for every entry without needing this at all.
    agg_rows, agg_leader = (
        _aggregate_standings(conn, live_event["id"]) if live_event["scoring_type"] == "judged" else ([], None)
    )
    judge_count = _judge_count() if live_event["scoring_type"] == "judged" else 0
    lines = results.entry_lines(conn, live_event["id"])
    doubled = results.double_entered(conn, live_event["id"])

    panel_entries = []
    current_index = 0
    for i, e in enumerate(raw_entries):
        panel_entries.append(
            {
                "id": e["id"],
                "draw_number": e["draw_number"],
                # The scorekeeper sees which entry this is ("NAME (2)").
                "name": results.with_label(
                    e["name"], results.entry_label(e["entry_no"], e["competitor_id"] in doubled)),
                "hometown": e["hometown"],
                "partner": e["partner"],
                "partner_hometown": e["partner_hometown"],
                "draw_animal": e["draw_animal"],
                "display": scoring.display_for(e["status"], e["score_value"], live_event["scoring_type"]),
                "status": e["status"],
                "round_locked": live["round_locked"],
                "re_ride_taken": bool(e["re_ride_taken"]),
                "has_rr_flag": bool(e["has_rr_flag"]),
                "penalty_note": e["penalty_note"] or "",
                # A judge-flagged Barrier/One Heel penalty called on the
                # live run before a time exists yet -- see judge_timed_penalty.
                # Only ever non-zero for whichever entry is genuinely live.
                "pending_penalty": e["pending_penalty"] or 0,
                "pending_penalty_note": e["pending_penalty_note"] or "",
                # A judged entry a judge flagged for Video Review -- the
                # computed score sits here, not yet counted, until the
                # scorekeeper resolves it (see resolve_video_review).
                "pending_score": e["pending_score"],
                # What this contestant needs to post on THIS ride to take
                # over 1st in the aggregate standings -- see _to_lead_for.
                # Blank for timed events, already-scored entries, and any
                # entry where taking the lead doesn't hinge on a specific
                # number (see the docstring on _announcer_to_lead).
                "to_lead": _to_lead_for(
                    agg_rows, agg_leader, live_event["scoring_type"], lines.get(e["id"]), e["status"], judge_count
                ),
            }
        )
        if e["id"] == whos_up_entry_id:
            current_index = i

    return {
        "panel_entries": panel_entries,
        "current_index": current_index,
        "is_team_event": bool(live_event["is_team"]),
        "scoring_type": live_event["scoring_type"],
        "whos_up_entry_id": whos_up_entry_id,
        "event_id": live_event["id"],
        "event_name": live_event["name"],
    }


@app.route("/whos-up/panel-context")
def whos_up_panel_context():
    """JSON version of _get_live_panel_context, for the panel to refresh
    itself after Who's Up changes to an entry that isn't in whatever
    round list it currently has cached client-side (e.g. the
    scorekeeper clicked "Set Who's Up" on a row from a completely
    different round than the one the panel was showing)."""
    conn = get_conn()
    ctx = _get_live_panel_context(conn)
    conn.close()
    if not ctx:
        return jsonify(ok=True, live=False)
    return jsonify(ok=True, live=True, **ctx)


@app.route("/events/<int:eid>")
def event_detail(eid):
    conn = get_conn()
    event = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not event:
        conn.close()
        return redirect(url_for("events"))

    all_events = conn.execute("SELECT id, name FROM events ORDER BY position, created_at").fetchall()
    rounds = conn.execute(
        "SELECT * FROM rounds WHERE event_id = ? ORDER BY round_number", (eid,)
    ).fetchall()

    requested = request.args.get("round", "")
    if requested == "all" or (not requested and not rounds):
        current_round_key = "all"
    elif requested and any(str(r["id"]) == requested for r in rounds):
        current_round_key = requested
    else:
        current_round_key = str(rounds[0]["id"]) if rounds else "all"

    if current_round_key == "all":
        entries = conn.execute(
            """
            SELECT e.id, e.round_id, e.competitor_id, e.draw_order, e.draw_number,
                   e.score_value, e.status, e.updated_at, e.re_ride_taken, e.is_reserve, e.penalty_note, e.pending_score,
                   c.name, c.hometown, COALESCE(e.partner_id, c.partner_id) as partner_id, e.entry_no,
                   COALESCE(pc.name, c.partner) as partner,
                   pc.hometown as partner_hometown,
                   COALESCE(e.draw_animal, '') as draw_animal,
                   r.name as round_name, r.locked as round_locked,
                   EXISTS(SELECT 1 FROM judge_scores js WHERE js.entry_id = e.id AND js.outcome = 'RR') as has_rr_flag
            FROM entries e
            JOIN competitors c ON e.competitor_id = c.id
            LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
            JOIN rounds r ON e.round_id = r.id
            WHERE r.event_id = ?
            ORDER BY r.round_number, e.draw_order
            """,
            (eid,),
        ).fetchall()
        current_round_row = None
    else:
        entries = conn.execute(
            """
            SELECT e.id, e.round_id, e.competitor_id, e.draw_order, e.draw_number,
                   e.score_value, e.status, e.updated_at, e.re_ride_taken, e.is_reserve, e.penalty_note, e.pending_score,
                   c.name, c.hometown, COALESCE(e.partner_id, c.partner_id) as partner_id, e.entry_no,
                   COALESCE(pc.name, c.partner) as partner,
                   pc.hometown as partner_hometown,
                   COALESCE(e.draw_animal, '') as draw_animal,
                   EXISTS(SELECT 1 FROM judge_scores js WHERE js.entry_id = e.id AND js.outcome = 'RR') as has_rr_flag
            FROM entries e
            JOIN competitors c ON e.competitor_id = c.id
            LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
            WHERE e.round_id = ? ORDER BY e.draw_order
            """,
            (current_round_key,),
        ).fetchall()
        current_round_row = next((r for r in rounds if str(r["id"]) == current_round_key), None)

    # Team roping (or any partnered event) doesn't track a stock animal, so
    # that column gets repurposed to show the heeler instead. This is an
    # explicit per-event flag, not inferred from whether any competitor in
    # this event happens to have a partner link -- a team roper who's also
    # entered solo in tie-down or steer wrestling still carries that
    # partner_id on their competitor record, but it has nothing to do with
    # this event.
    is_team_event = bool(event["is_team"])

    entries = [dict(e) for e in entries]
    judge_count = _judge_count()
    judge_names = _judge_names()
    is_judged_event = event["scoring_type"] == "judged"
    for e in entries:
        e["display"] = scoring.display_for(e["status"], e["score_value"], event["scoring_type"])
        if current_round_key != "all":
            e["round_locked"] = current_round_row["locked"] if current_round_row else 0
        if is_judged_event:
            # Per-judge rider/stock, for the draw sheet's own compact
            # manual-entry columns (see judge_score_manual_set) -- lets
            # the scorekeeper type these in directly, right on the draw
            # sheet, for when a judge's phone/tablet isn't being used at
            # all. This is what feeds the Stock leaderboard in that
            # case -- it reads judge_scores the same way regardless of
            # whether a judge's own device or the scorekeeper typed it.
            js_rows = conn.execute(
                "SELECT judge_seat, rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ?", (e["id"],)
            ).fetchall()
            by_seat = {r["judge_seat"]: r for r in js_rows}
            e["judge_seats"] = [
                {
                    "seat": seat,
                    "rider_score": by_seat[seat]["rider_score"] if seat in by_seat else None,
                    "stock_score": by_seat[seat]["stock_score"] if seat in by_seat else None,
                    "outcome": by_seat[seat]["outcome"] if seat in by_seat else "",
                }
                for seat in range(1, judge_count + 1)
            ]
            e["judges_overridden"] = _judges_overridden(conn, e["id"], judge_count)
            e["judges_display"] = _judges_display(conn, e["id"], judge_count)

    entered_ids = {e["competitor_id"] for e in entries} if current_round_key != "all" else set()
    entered_keys = ({(e["competitor_id"], e["entry_no"], e["partner_id"]) for e in entries}
                    if current_round_key != "all" else set())
    # Everything the "Add contestant" search box can add (see
    # _add_contestant_options).
    add_options = (_add_contestant_options(conn, event, int(current_round_key))
                   if current_round_key != "all" else [])
    # Draw-sheet entry number control: shown for anyone entered more than
    # once in this event (double entries, and re-ride pairs).
    doubled = results.double_entered(conn, eid)
    multi = {r[0] for r in conn.execute(
        """SELECT e.competitor_id FROM entries e JOIN rounds r ON r.id = e.round_id
           WHERE r.event_id = ? GROUP BY e.competitor_id, r.round_number HAVING COUNT(*) > 1""", (eid,))}
    for e in entries:
        e["entry_label"] = results.entry_label(e["entry_no"], e["competitor_id"] in doubled)
        e["show_entry_no"] = (not event["is_team"]) and (e["competitor_id"] in doubled or e["competitor_id"] in multi)

    # "Copy from another round" -- e.g. pulling round 1's qualifiers into
    # a short-go round 2, which typically has different stock than round
    # 1 (so this deliberately does NOT bring the stock along -- see
    # copy_competitors_to_round). Much faster than the one-at-a-time
    # "Add to Draw" dropdown above for this specific, common workflow,
    # since it's scoped to just this event's other rounds instead of
    # every competitor in the database.
    other_rounds = [r for r in rounds if str(r["id"]) != current_round_key] if current_round_key != "all" else []
    copy_source_id = request.args.get("copy_source", "").strip()
    copy_source_entries = []
    if copy_source_id and any(str(r["id"]) == copy_source_id for r in other_rounds):
        copy_source_entries = conn.execute(
            """
            SELECT e.id as entry_id, c.id as competitor_id, e.entry_no, e.partner_id, c.name, c.hometown,
                   pc.name as partner_name
            FROM entries e
            JOIN competitors c ON e.competitor_id = c.id
            LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
            WHERE e.round_id = ? AND c.name != ''
            ORDER BY e.draw_order
            """,
            (copy_source_id,),
        ).fetchall()
        # Don't re-offer anyone already entered in the round being built --
        # they'd just show up as an accidental duplicate entry if checked.
        copy_source_entries = [
            dict(c, entry_label=results.entry_label(c["entry_no"], c["competitor_id"] in doubled))
            for c in copy_source_entries
            if (c["competitor_id"], c["entry_no"], c["partner_id"]) not in entered_keys
        ]
    else:
        copy_source_id = ""

    whos_up_entry_id = conn.execute("SELECT entry_id FROM whos_up WHERE id = 1").fetchone()["entry_id"]

    # The Current Contestant panel is deliberately independent of
    # whichever round/event this page happens to be showing -- it
    # always reflects whoever is genuinely live, so a scorekeeper can
    # browse elsewhere to make an edit and keep watching scores come in
    # for the actual live contestant the whole time.
    live_panel = _get_live_panel_context(conn)
    conn.close()

    panel_entries = live_panel["panel_entries"] if live_panel else []
    current_index = live_panel["current_index"] if live_panel else 0
    panel_is_team_event = live_panel["is_team_event"] if live_panel else False
    panel_scoring_type = live_panel["scoring_type"] if live_panel else ""
    panel_event_id = live_panel["event_id"] if live_panel else None
    panel_event_name = live_panel["event_name"] if live_panel else ""

    return render_template(
        "event_detail.html",
        event=event,
        all_events=all_events,
        rounds=rounds,
        current_round_key=current_round_key,
        current_round=current_round_row,
        entries=entries,
        add_options=add_options,
        other_rounds=other_rounds,
        copy_source_id=copy_source_id,
        copy_source_entries=copy_source_entries,
        whos_up_entry_id=whos_up_entry_id,
        is_team_event=is_team_event,
        panel_entries=panel_entries,
        current_index=current_index,
        panel_is_team_event=panel_is_team_event,
        panel_scoring_type=panel_scoring_type,
        panel_event_id=panel_event_id,
        panel_event_name=panel_event_name,
        hide_contestant_panel=(get_setting("hide_contestant_panel") == "1"),
        judge_outcomes=_judge_outcomes(),
        no_rider_score_outcomes=_judge_outcomes_no_rider_score(),
        judge_count=judge_count,
        judge_names=judge_names,
        is_judged_event=is_judged_event,
    )


@app.route("/entries/<int:eid>/judge_scores")
def entry_judge_scores(eid):
    """Every judge's individual submission for one entry -- shown to the
    scorekeeper as-is, never merged or averaged here. Different judges
    can and do call the same ride differently (one says Buck Off,
    another gives it a real score), so the scorekeeper needs to see each
    judge's own mark to make sense of what's coming in, not a single
    blended number."""
    judge_count = _judge_count()
    conn = get_conn()
    rows = conn.execute(
        "SELECT judge_seat, rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ?",
        (eid,),
    ).fetchall()
    overridden = _judges_overridden(conn, eid, judge_count)
    judges_display = _judges_display(conn, eid, judge_count)
    conn.close()
    by_seat = {r["judge_seat"]: r for r in rows}
    judges = []
    for seat in range(1, judge_count + 1):
        r = by_seat.get(seat)
        judges.append(
            {
                "seat": seat,
                "submitted": r is not None,
                "rider_score": r["rider_score"] if r else None,
                "stock_score": r["stock_score"] if r else None,
                "outcome": r["outcome"] if r else None,
            }
        )
    return jsonify(ok=True, judge_count=judge_count, judges=judges, judges_overridden=overridden,
                   judges_display=judges_display)


@app.route("/entries/<int:eid>/judge_scores/<int:seat>/manual_set", methods=["POST"])
def judge_score_manual_set(eid, seat):
    """Lets the scorekeeper enter or correct one judge's score directly
    -- for when a judge's phone/tablet isn't available, or to fix a
    mistaken submission after the fact. Same validation as a judge's
    own submission (judge_submit), but deliberately skips that route's
    "is this entry still the live one" check -- the whole point here is
    being able to fix ANY entry's scores, not just whoever's currently
    up."""
    judge_count = _judge_count()
    if seat < 1 or seat > judge_count:
        return jsonify(ok=False, error="Invalid judge seat."), 400

    conn = get_conn()
    entry = conn.execute("SELECT id FROM entries WHERE id = ?", (eid,)).fetchone()
    if not entry:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404

    try:
        stock_score = float(request.form.get("stock_score", ""))
    except (TypeError, ValueError):
        conn.close()
        return jsonify(ok=False, error="Missing or invalid stock score."), 400
    if not scoring.valid_judge_score(stock_score):
        conn.close()
        return jsonify(ok=False, error="Stock score must be 1-25 in half points."), 400

    outcome = request.form.get("outcome", "").strip().upper()
    if outcome and outcome not in _judge_outcomes():
        conn.close()
        return jsonify(ok=False, error="Unrecognized outcome."), 400

    # The rider score can be left blank: stock can be marked on its own
    # (it still counts on the Stock leaderboard), and the final score just
    # waits until every judge has a rider score or a penalty call too.
    rider_score = None
    raw_rider = request.form.get("rider_score", "").strip()
    if raw_rider and (not outcome or outcome not in _judge_outcomes_no_rider_score()):
        try:
            rider_score = float(raw_rider)
        except (TypeError, ValueError):
            conn.close()
            return jsonify(ok=False, error="Invalid rider score."), 400
        if not scoring.valid_judge_score(rider_score):
            conn.close()
            return jsonify(ok=False, error="Rider score must be 1-25 in half points."), 400

    conn.execute(
        """
        INSERT INTO judge_scores (entry_id, judge_seat, rider_score, stock_score, outcome, submitted_at)
        VALUES (?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(entry_id, judge_seat) DO UPDATE SET
            rider_score = excluded.rider_score,
            stock_score = excluded.stock_score,
            outcome = excluded.outcome,
            submitted_at = excluded.submitted_at
        """,
        (eid, seat, rider_score, stock_score, outcome or None),
    )
    conn.commit()

    combined_rider, combined_stock = _combined_preview(conn, eid, judge_count)
    final = _final_score_preview(conn, eid, judge_count)
    overridden = _judges_overridden(conn, eid, judge_count)
    judges_display = _judges_display(conn, eid, judge_count)
    conn.close()
    return jsonify(ok=True, combined_rider=combined_rider, combined_stock=combined_stock, final=final,
                   judges_overridden=overridden, judges_display=judges_display)


@app.route("/entries/<int:eid>/judge_scores/<int:seat>/clear", methods=["POST"])
def judge_score_clear(eid, seat):
    """Wipes one judge's submission for one entry back to blank/not-yet-
    submitted -- for a scratch reset (bad manual entry, or a judge's
    device sent something garbled) rather than overwriting it with a
    corrected value."""
    judge_count = _judge_count()
    conn = get_conn()
    conn.execute("DELETE FROM judge_scores WHERE entry_id = ? AND judge_seat = ?", (eid, seat))
    conn.commit()
    combined_rider, combined_stock = _combined_preview(conn, eid, judge_count)
    final = _final_score_preview(conn, eid, judge_count)
    overridden = _judges_overridden(conn, eid, judge_count)
    judges_display = _judges_display(conn, eid, judge_count)
    conn.close()
    return jsonify(ok=True, combined_rider=combined_rider, combined_stock=combined_stock, final=final,
                   judges_overridden=overridden, judges_display=judges_display)


def _final_score_preview(conn, eid, judge_count):
    """What the entry's final score WOULD be from the judge scores entered
    so far, for the draw sheet to fill into the final score box -- shown
    as unsaved until the scorekeeper presses Enter (which then saves it
    through finalize_judge_score). Nothing is written here.
    ready=False with conflict=True means the judges called different
    penalties, which needs a typed score instead."""
    resolved = _resolve_judge_scores(conn, eid, judge_count)
    if not resolved["ok"]:
        return {"ready": False, "conflict": resolved["code"] == 409, "error": resolved["error"]}
    pending = resolved["pending_score"]
    return {
        "ready": True,
        "display": resolved["display"],
        "status": resolved["status"],
        "outcome": resolved["outcome"] or "",
        "pending_display": scoring.format_number(pending, "judged") if pending is not None else "",
    }


def _judges_overridden(conn, eid, judge_count):
    """True when this entry has judge scores on file but its saved final
    score isn't what those judge scores work out to -- i.e. the
    scorekeeper typed their own final score over them. The draw sheet
    shows those judge scores in red (values kept) as a reminder that
    they're being ignored and may need correcting, e.g. for the Stock
    leaderboard, which still reads them.

    Not counted as overridden: an entry with no final score yet (still
    pending), a re-ride taken on a ride a judge flagged RR, or a
    video-review score that was confirmed after review."""
    entry = conn.execute(
        "SELECT status, score_value, pending_score FROM entries WHERE id = ?", (eid,)
    ).fetchone()
    if not entry or entry["status"] in (None, "pending"):
        return False
    if not conn.execute("SELECT 1 FROM judge_scores WHERE entry_id = ? LIMIT 1", (eid,)).fetchone():
        return False
    resolved = _resolve_judge_scores(conn, eid, judge_count)
    if not resolved["ok"]:
        # Judges incomplete or calling different penalties, yet a final
        # score was saved anyway -- it can only have been typed by hand.
        return True

    def same(a, b):
        return a is not None and b is not None and abs(a - b) < 1e-9

    status = entry["status"]
    if resolved["status"] == "scored":
        if resolved["outcome"] == "RR" and status == "re_ride":
            return False
        return not (status == "scored" and same(entry["score_value"], resolved["score_value"]))
    if resolved["status"] == "video_review":
        held = resolved["pending_score"]
        if status == "video_review" and same(entry["pending_score"], held):
            return False
        if status == "scored" and same(entry["score_value"], held):
            return False  # review confirmed the judges' score
        return True
    # A penalty code (BO, DG, MO, SLAP) from the judges.
    return status != resolved["status"]


def _judges_display(conn, eid, judge_count):
    """The judges' own total for this entry as it would display (e.g.
    "76.00", "BO", "VR 84.50"), or "" when the judge scores can't be
    resolved yet (a seat missing, conflicting penalty calls). Labels the
    "Use Judges" button that appears while a typed final score is
    overriding the judges."""
    resolved = _resolve_judge_scores(conn, eid, judge_count)
    if not resolved["ok"]:
        return ""
    if resolved["status"] == "video_review":
        return "VR " + scoring.format_number(resolved["pending_score"], "judged")
    return resolved["display"]


def _combined_preview(conn, eid, judge_count):
    """The rider/stock totals this entry's judge_scores rows would
    combine to right now (or None for either side if not every judge
    has a value yet) -- used so the manual-entry table can show a live
    preview of the combined score without needing Finalize Score or a
    page reload."""
    rows = conn.execute(
        "SELECT judge_seat, rider_score, stock_score FROM judge_scores WHERE entry_id = ?", (eid,)
    ).fetchall()
    rider_by_seat = {r["judge_seat"]: r["rider_score"] for r in rows if r["rider_score"] is not None}
    stock_by_seat = {r["judge_seat"]: r["stock_score"] for r in rows if r["stock_score"] is not None}
    return (
        scoring.combine_scores_by_seat(rider_by_seat, judge_count),
        scoring.combine_scores_by_seat(stock_by_seat, judge_count),
    )


@app.route("/events/<int:eid>/draw_judge_scores")
def draw_judge_scores(eid):
    """Bulk rider/stock/outcome for every entry currently visible on the
    draw sheet, in one query -- powers that page's own live polling
    (see pollDrawJudgeScores) so a judge submitting from their own
    device shows up there too, not just in the Current Contestant panel
    above it. Deliberately one request for the whole round (or whole
    event, on the All Rounds view) rather than one per entry per poll
    cycle -- keeps this cheap regardless of how many competitors are on
    the sheet."""
    conn = get_conn()
    event = conn.execute("SELECT scoring_type FROM events WHERE id = ?", (eid,)).fetchone()
    if not event or event["scoring_type"] != "judged":
        conn.close()
        return jsonify(ok=False, error="Not a judged event."), 400

    round_key = request.args.get("round", "")
    if round_key == "all":
        entry_ids = [r["id"] for r in conn.execute(
            "SELECT e.id FROM entries e JOIN rounds r ON e.round_id = r.id WHERE r.event_id = ?", (eid,)
        )]
    else:
        entry_ids = [r["id"] for r in conn.execute("SELECT id FROM entries WHERE round_id = ?", (round_key,))]

    if not entry_ids:
        conn.close()
        return jsonify(ok=True, entries={})

    judge_count = _judge_count()
    placeholders = ",".join("?" * len(entry_ids))
    rows = conn.execute(
        f"SELECT entry_id, judge_seat, rider_score, stock_score, outcome "
        f"FROM judge_scores WHERE entry_id IN ({placeholders})",
        entry_ids,
    ).fetchall()
    entry_meta_rows = conn.execute(
        f"SELECT id, status, re_ride_taken FROM entries WHERE id IN ({placeholders})", entry_ids
    ).fetchall()
    overridden = {entry_id: _judges_overridden(conn, entry_id, judge_count) for entry_id in entry_ids}
    judges_display = {entry_id: _judges_display(conn, entry_id, judge_count) for entry_id in entry_ids}
    conn.close()

    entry_meta = {r["id"]: r for r in entry_meta_rows}
    by_entry = {}
    for r in rows:
        by_entry.setdefault(r["entry_id"], {})[r["judge_seat"]] = r

    entries = {}
    for entry_id in entry_ids:
        seats_by_seat = by_entry.get(entry_id, {})
        seats = [
            {
                "seat": seat,
                "rider_score": seats_by_seat[seat]["rider_score"] if seat in seats_by_seat else None,
                "stock_score": seats_by_seat[seat]["stock_score"] if seat in seats_by_seat else None,
                "outcome": seats_by_seat[seat]["outcome"] if seat in seats_by_seat else "",
            }
            for seat in range(1, judge_count + 1)
        ]
        meta = entry_meta.get(entry_id)
        entries[entry_id] = {
            "seats": seats,
            "status": meta["status"] if meta else None,
            "re_ride_taken": bool(meta["re_ride_taken"]) if meta else False,
            "has_rr_flag": any(s["outcome"] == "RR" for s in seats),
            "judges_overridden": overridden[entry_id],
            "judges_display": judges_display[entry_id],
        }
    return jsonify(ok=True, entries=entries)


@app.route("/events/<int:eid>/judge-scores")
def judge_scores_table(eid):
    """A dense grid, one row per entry and one column-group per judge
    seat (rider score / stock score / outcome), for two things at once:
    reviewing every score a judge has given across a round at a glance,
    and typing scores in directly when a judge's phone/tablet isn't
    available -- both need the same "see and edit every seat" view, so
    one page covers both rather than building two separate UIs."""
    conn = get_conn()
    event = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not event:
        conn.close()
        return redirect(url_for("events"))
    if scoring.is_timed(event["scoring_type"]):
        conn.close()
        flash("Judge Scores only applies to judged (roughstock) events.")
        return redirect(url_for("event_detail", eid=eid))

    rounds = conn.execute(
        "SELECT * FROM rounds WHERE event_id = ? ORDER BY round_number", (eid,)
    ).fetchall()
    requested = request.args.get("round", "")
    if requested == "all" or (not requested and not rounds):
        current_round_key = "all"
    elif requested and any(str(r["id"]) == requested for r in rounds):
        current_round_key = requested
    else:
        current_round_key = str(rounds[0]["id"]) if rounds else "all"

    if current_round_key == "all":
        entry_rows = conn.execute(
            """
            SELECT e.id, e.draw_number, e.status, e.score_value,
                   c.name, c.hometown, COALESCE(e.draw_animal, '') as draw_animal,
                   r.name as round_name
            FROM entries e
            JOIN competitors c ON e.competitor_id = c.id
            JOIN rounds r ON e.round_id = r.id
            WHERE r.event_id = ?
            ORDER BY r.round_number, e.draw_order
            """,
            (eid,),
        ).fetchall()
    else:
        entry_rows = conn.execute(
            """
            SELECT e.id, e.draw_number, e.status, e.score_value,
                   c.name, c.hometown, COALESCE(e.draw_animal, '') as draw_animal
            FROM entries e
            JOIN competitors c ON e.competitor_id = c.id
            WHERE e.round_id = ? ORDER BY e.draw_order
            """,
            (current_round_key,),
        ).fetchall()

    judge_count = _judge_count()
    names = _judge_names()
    entries = []
    for e in entry_rows:
        js_rows = conn.execute(
            "SELECT judge_seat, rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ?",
            (e["id"],),
        ).fetchall()
        by_seat = {jr["judge_seat"]: jr for jr in js_rows}
        seats = []
        for seat in range(1, judge_count + 1):
            jr = by_seat.get(seat)
            seats.append({
                "seat": seat,
                "rider_score": jr["rider_score"] if jr else None,
                "stock_score": jr["stock_score"] if jr else None,
                "outcome": jr["outcome"] if jr else "",
            })
        combined_rider, combined_stock = _combined_preview(conn, e["id"], judge_count)
        entries.append({
            "id": e["id"],
            "draw_number": e["draw_number"],
            "name": e["name"],
            "hometown": e["hometown"],
            "draw_animal": e["draw_animal"],
            "round_name": e["round_name"] if current_round_key == "all" else None,
            "seats": seats,
            "combined_rider": combined_rider,
            "combined_stock": combined_stock,
            "display": scoring.display_for(e["status"], e["score_value"], event["scoring_type"]),
            "status": e["status"],
            "judges_overridden": _judges_overridden(conn, e["id"], judge_count),
            "judges_display": _judges_display(conn, e["id"], judge_count),
        })
    conn.close()

    return render_template(
        "judge_scores_table.html",
        event=event,
        rounds=rounds,
        current_round_key=current_round_key,
        entries=entries,
        judge_count=judge_count,
        judge_names=names,
        judge_outcomes=_judge_outcomes(),
        judge_outcomes_no_rider=_judge_outcomes_no_rider_score(),
    )


def _resolve_judge_scores(conn, eid, judge_count):
    """What this entry's judge submissions work out to under the judging
    rules, WITHOUT writing anything -- the one place those rules live, so
    Finalize (which saves the result) and the draw sheet's manual-entry
    auto-fill (which only previews it until Enter is pressed) can never
    work out different totals. See finalize_judge_score for the rules.

    Returns {"ok": False, "error": ..., "code": http_status} when the
    scores can't be resolved yet (a seat missing, conflicting penalty
    calls), else {"ok": True, "status", "score_value", "pending_score",
    "display", "outcome"}."""
    judge_rows = conn.execute(
        "SELECT judge_seat, rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ?", (eid,)
    ).fetchall()
    by_seat = {r["judge_seat"]: r for r in judge_rows}

    missing = [s for s in range(1, judge_count + 1) if s not in by_seat]
    if missing:
        got = judge_count - len(missing)
        return {"ok": False, "code": 400, "error": f"Not all judges have submitted yet ({got} of {judge_count})."}

    # Only look at judges who actually called a penalty -- a judge who
    # simply gave a numeric score isn't "disagreeing," they just didn't
    # see anything worth flagging.
    distinct_outcomes = {by_seat[s]["outcome"] for s in range(1, judge_count + 1) if by_seat[s]["outcome"]}
    if len(distinct_outcomes) > 1:
        names = _judge_names()
        parts = [f"{names[s]}: {by_seat[s]['outcome']}" for s in range(1, judge_count + 1) if by_seat[s]["outcome"]]
        return {
            "ok": False, "code": 409,
            "error": "Judges called different penalties (" + "; ".join(parts) + ") -- enter the score manually.",
        }

    outcome = next(iter(distinct_outcomes), None)
    if outcome and outcome in _judge_outcomes_no_rider_score():
        # This penalty overrules -- any numeric scores other judges gave
        # for this ride are set aside in favor of the penalty call.
        status = scoring.TOKEN_MAP[outcome][0]
        return {
            "ok": True, "status": status, "score_value": None, "pending_score": None,
            "display": scoring.display_for(status, None, "judged"), "outcome": outcome,
        }

    # No penalty call at all, or every flagged judge only flagged
    # Re-Ride or VR (both still carry a real score) -- combine
    # rider+stock normally. Each judge's rider+stock are added
    # together first, then those per-judge totals are summed (2
    # judges) or summed-then-halved (4) -- exactly how a directly-
    # typed judged score already works.
    totals_by_seat = {}
    for s in range(1, judge_count + 1):
        jr = by_seat[s]
        if jr["rider_score"] is None or jr["stock_score"] is None:
            return {"ok": False, "code": 400, "error": "Missing a rider or stock score."}
        totals_by_seat[s] = jr["rider_score"] + jr["stock_score"]
    combined = scoring.combine_scores_by_seat(totals_by_seat, judge_count)
    if combined is None:
        return {"ok": False, "code": 400, "error": "Could not compute a combined score."}

    if outcome == "VR":
        # Unlike RR (fully scored immediately, with an OPTIONAL
        # later "give it up"), VR defaults to NOT counting yet --
        # the computed score sits in pending_score, held back from
        # score_value/the leaderboard, until the scorekeeper
        # confirms the review didn't change anything (see
        # resolve_video_review). A review often does confirm the
        # score as given, but sometimes doesn't, and nobody should
        # have to remember to walk back a number that's already
        # gone out on the leaderboard or broadcast.
        return {
            "ok": True, "status": "video_review", "score_value": None, "pending_score": combined,
            "display": scoring.display_for("video_review", None, "judged"), "outcome": outcome,
        }
    return {
        "ok": True, "status": "scored", "score_value": combined, "pending_score": None,
        "display": scoring.format_number(combined, "judged"), "outcome": outcome,
    }


@app.route("/entries/<int:eid>/finalize_judge_score", methods=["POST"])
def finalize_judge_score(eid):
    """Turns judge submissions into the entry's official score.

    A penalty (BO/DG/MO/SLAP) called by even one judge overrules any
    numeric rider scores the other judges gave -- a penalty is
    typically an objective call (an infraction that judge saw), not a
    quality opinion that should get averaged away by judges who scored
    it normally. RR doesn't override anything since it still carries a
    real score; it just gets tagged onto whatever the numeric
    combination works out to. The only thing this still refuses to
    resolve on its own is two judges calling two DIFFERENT penalties
    (e.g. one says Buck Off, another says Slapped Animal) -- that's a
    genuine conflict between two judgment calls, and the scorekeeper
    sorts it out by typing the score or code in directly.

    The official score is rider+stock together, same as every other
    judged score in this app (Who's Up, round/aggregate leaderboards,
    XML exports) -- the independent stock-only tracking is purely for
    the Stock tab, it doesn't change what counts here."""
    judge_count = _judge_count()
    conn = get_conn()
    entry = conn.execute("SELECT id FROM entries WHERE id = ?", (eid,)).fetchone()
    if not entry:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404

    resolved = _resolve_judge_scores(conn, eid, judge_count)
    if not resolved["ok"]:
        conn.close()
        return jsonify(ok=False, error=resolved["error"]), resolved["code"]

    # re_ride_taken resets to 0 on every finalize -- (re-)finalizing
    # establishes the current official score, which supersedes any
    # earlier "took the re-ride" decision (this is also how a mistaken
    # "Take Re-Ride" click gets undone: just finalize again).
    conn.execute(
        """UPDATE entries SET status = ?, score_value = ?, pending_score = ?, penalty = 0,
           re_ride_taken = 0, updated_at = datetime('now') WHERE id = ?""",
        (resolved["status"], resolved["score_value"], resolved["pending_score"], eid),
    )
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=resolved["display"], status=resolved["status"], outcome=resolved["outcome"])


@app.route("/entries/<int:eid>/resolve_video_review", methods=["POST"])
def resolve_video_review(eid):
    """Confirms a pending Video Review score as final -- the scorekeeper's
    call once the actual review is done and the score stands as given.
    If the review instead changes something, there's no separate
    "reject" action needed: just type the corrected score or code
    directly into the field like any other correction, which already
    overwrites status/score_value (and, via the UPDATEs above, always
    clears pending_score too)."""
    conn = get_conn()
    entry = conn.execute("SELECT status, pending_score FROM entries WHERE id = ?", (eid,)).fetchone()
    if not entry:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404
    if entry["status"] != "video_review" or entry["pending_score"] is None:
        conn.close()
        return jsonify(ok=False, error="This entry isn't waiting on a video review right now."), 400

    combined = entry["pending_score"]
    conn.execute(
        "UPDATE entries SET status = 'scored', score_value = ?, pending_score = NULL, "
        "updated_at = datetime('now') WHERE id = ?",
        (combined, eid),
    )
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=scoring.format_number(combined, "judged"), status="scored")


@app.route("/entries/<int:eid>/take_re_ride", methods=["POST"])
def take_re_ride(eid):
    """The rider's own call, relayed by the scorekeeper: give up the score
    that was just finalized in favor of coming back later on different
    stock. Clears the rider's score value entirely (so it no longer
    counts on the leaderboard, and the field shows "RR" same as if the
    scorekeeper had typed that code directly) -- but never touches
    anything stock-related, since stock is tracked independently via
    judge_scores and the Stock tab regardless of what happens with the
    rider. Reversible: re-clicking Finalize Score recomputes and
    reapplies the combined score, which also resets this flag."""
    conn = get_conn()
    entry = conn.execute("SELECT status FROM entries WHERE id = ?", (eid,)).fetchone()
    if not entry:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404
    if entry["status"] != "scored":
        conn.close()
        return jsonify(ok=False, error="This entry doesn't have a score to give up right now."), 400

    has_rr = conn.execute(
        "SELECT 1 FROM judge_scores WHERE entry_id = ? AND outcome = 'RR' LIMIT 1", (eid,)
    ).fetchone()
    if not has_rr:
        conn.close()
        return jsonify(ok=False, error="No judge flagged this as a re-ride."), 400

    conn.execute(
        """UPDATE entries SET status = 're_ride', score_value = NULL, penalty = 0, re_ride_taken = 1,
           updated_at = datetime('now') WHERE id = ?""",
        (eid,),
    )
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=scoring.display_for("re_ride", None, "judged"), status="re_ride")


@app.route("/settings/toggle_contestant_panel", methods=["POST"])
def toggle_contestant_panel():
    """Show/hide the Current Contestant panel on the round scoring page --
    a whole-operator preference (not per-event), for anyone who'd rather
    enter everything from the draw table instead."""
    current = get_setting("hide_contestant_panel", "")
    set_setting("hide_contestant_panel", "" if current == "1" else "1")
    return redirect(request.referrer or url_for("index"))


@app.route("/events/<int:eid>/rounds", methods=["POST"])
def add_round(eid):
    conn = get_conn()
    next_num = conn.execute(
        "SELECT COALESCE(MAX(round_number), 0) + 1 as n FROM rounds WHERE event_id = ?", (eid,)
    ).fetchone()["n"]
    round_number_raw = request.form.get("round_number", "").strip()
    round_number = int(round_number_raw) if round_number_raw.isdigit() else next_num
    name = request.form.get("name", "").strip() or f"Round {round_number}"
    cur = conn.execute(
        "INSERT INTO rounds (event_id, name, round_number) VALUES (?, ?, ?)",
        (eid, name, round_number),
    )
    new_round_id = cur.lastrowid
    conn.commit()
    conn.close()
    return redirect(url_for("event_detail", eid=eid, round=new_round_id))


@app.route("/rounds/<int:rid>/delete", methods=["POST"])
def delete_round(rid):
    conn = get_conn()
    row = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()
    eid = row["event_id"] if row else None
    _delete_entries(conn, "round_id = ?", (rid,))
    conn.execute("DELETE FROM rounds WHERE id = ?", (rid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=eid)) if eid else redirect(url_for("events"))


@app.route("/rounds/<int:rid>/update", methods=["POST"])
def update_round(rid):
    """Edit a round's name and/or round number after the fact -- useful for
    fixing an import (e.g. it was assigned the wrong round number for
    leaderboard grouping) without having to delete and redo it."""
    conn = get_conn()
    row = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()
    if not row:
        conn.close()
        return redirect(url_for("events"))
    eid = row["event_id"]

    name = request.form.get("name", "").strip()
    round_number_raw = request.form.get("round_number", "").strip()

    updates, params = [], []
    if name:
        updates.append("name = ?")
        params.append(name)
    if round_number_raw.isdigit():
        updates.append("round_number = ?")
        params.append(int(round_number_raw))

    if updates:
        params.append(rid)
        conn.execute(f"UPDATE rounds SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=eid, round=rid))


@app.route("/rounds/<int:rid>/toggle_lock", methods=["POST"])
def toggle_round_lock(rid):
    """Locking a round disables editing name/hometown/stock for that
    round's entries -- a safeguard against accidental changes once the
    draw is finalized. Scoring is never locked."""
    conn = get_conn()
    row = conn.execute("SELECT event_id, locked FROM rounds WHERE id = ?", (rid,)).fetchone()
    if not row:
        conn.close()
        return redirect(url_for("events"))
    conn.execute("UPDATE rounds SET locked = ? WHERE id = ?", (0 if row["locked"] else 1, rid))
    conn.commit()
    conn.close()
    return redirect(url_for("event_detail", eid=row["event_id"], round=rid))


# ---------- Draw / Scoring ----------
@app.route("/rounds/<int:rid>")
def round_scoring(rid):
    """Old direct round URL -- redirect into the tabbed event hub."""
    conn = get_conn()
    row = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()
    conn.close()
    if not row:
        return redirect(url_for("events"))
    return redirect(url_for("event_detail", eid=row["event_id"], round=rid))


# ---------- Double entries (see results.py "Entry lines") ----------
def _round_number_entries(conn, round_id, competitor_id, exclude_entry_id=None):
    """This competitor's entries across every performance sharing this
    round's round number in the same event (id, entry_no, status)."""
    return conn.execute(
        """SELECT e.id, e.entry_no, COALESCE(e.status, 'pending') as status
           FROM entries e JOIN rounds r ON r.id = e.round_id
           JOIN rounds me ON me.id = ? AND me.event_id = r.event_id AND me.round_number = r.round_number
           WHERE e.competitor_id = ? AND e.id != ?""",
        (round_id, competitor_id, exclude_entry_id or 0),
    ).fetchall()


def _free_entry_no(conn, round_id, competitor_id, exclude_entry_id=None):
    """The lowest entry number this competitor isn't already using in this
    round number -- 1 normally, 2 for a second entry."""
    used = {r["entry_no"] for r in _round_number_entries(conn, round_id, competitor_id, exclude_entry_id)}
    n = 1
    while n in used:
        n += 1
    return n


def _entry_no_for_new_entry(conn, entry_id):
    """Entry number for an entry that has just been given a competitor who
    may already be in this round number (a late entry or re-ride reserve
    row typed in as an existing contestant). If they have a re-ride
    granted and not yet ridden, this is that re-ride -- same entry number;
    otherwise it's a further entry (a double entry)."""
    me = conn.execute("SELECT round_id, competitor_id FROM entries WHERE id = ?", (entry_id,)).fetchone()
    others = _round_number_entries(conn, me["round_id"], me["competitor_id"], entry_id)
    by_no = {}
    for r in others:
        by_no.setdefault(r["entry_no"], []).append(r["status"])
    for n in sorted(by_no):
        if all(st == "re_ride" for st in by_no[n]):
            return n
    return _free_entry_no(conn, me["round_id"], me["competitor_id"], entry_id)


def _line_summaries(conn, event):
    """{line key: {"competitor_id", "entry_no", "partner_id", "name",
    "partner", "hometown", "runs": [(entry_id, round_id, round_number, text)],
    "statuses": {round_id: [status]}}} for every named entry line in an
    event, with each run as "Round 1: 82.00 on SLIP UP" (or "to go")."""
    rows = conn.execute(
        """SELECT e.id, e.round_id, e.entry_no, COALESCE(e.status, 'pending') as status, e.score_value,
                  COALESCE(e.draw_animal, '') as draw_animal, e.competitor_id,
                  COALESCE(e.partner_id, c.partner_id) as partner_id,
                  c.name, c.hometown, pc.name as partner_name,
                  r.round_number, r.name as round_name
           FROM entries e JOIN rounds r ON r.id = e.round_id
           JOIN competitors c ON c.id = e.competitor_id
           LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
           WHERE r.event_id = ? AND TRIM(COALESCE(c.name, '')) != ''
           ORDER BY r.round_number, r.id, e.draw_order""", (event["id"],)).fetchall()
    lines = {}
    for r in rows:
        key = results.line_key(r["competitor_id"], r["entry_no"], r["partner_id"], event["is_team"])
        line = lines.setdefault(key, {
            "competitor_id": r["competitor_id"], "entry_no": r["entry_no"] or 1,
            "partner_id": r["partner_id"] if event["is_team"] else None,
            "name": r["name"], "partner": (r["partner_name"] or "") if event["is_team"] else "",
            "hometown": r["hometown"] or "", "runs": [], "statuses": {},
        })
        shown = scoring.display_for(r["status"], r["score_value"], event["scoring_type"])
        text = f"{r['round_name'] or 'Round ' + str(r['round_number'])}: {shown or 'to go'}"
        if r["draw_animal"]:
            text += f" on {r['draw_animal']}"
        line["runs"].append((r["id"], r["round_id"], r["round_number"], text))
        line["statuses"].setdefault(r["round_id"], []).append(r["status"])
    return lines


def _add_contestant_options(conn, event, round_id):
    """Everything the draw sheet's "Add contestant" search box can add to
    this round, as plain dicts for the page's script:
      - kind "line": an entry this event already has (a double-entered
        contestant's (1) and (2) are separate choices, a team is its
        header/heeler pair), with how it's done so far, and greyed out if
        it's already in this round (unless a re-ride is waiting for it);
      - kind "another": a further entry for a solo contestant already in
        the event (shown once you type their name);
      - kind "person": anyone else in the system.
    "New contestant" / a blank row are added by the script itself."""
    lines = _line_summaries(conn, event)
    doubled = results.double_entered(conn, event["id"])
    options, owners = [], {}
    for key, line in lines.items():
        here = line["statuses"].get(round_id, [])
        waiting_re_ride = bool(here) and all(st == "re_ride" for st in here)
        label = line["name"]
        if event["is_team"]:
            label += "/" + (line["partner"] or "?")
        elif line["competitor_id"] in doubled:
            label += f" ({line['entry_no']})"
        options.append({
            "kind": "line", "label": label, "search": (line["name"] + " " + line["partner"]).lower(),
            "detail": " · ".join(t for _, _, _, t in line["runs"]) or line["hometown"],
            "competitor_id": line["competitor_id"], "entry_no": line["entry_no"],
            "partner_id": line["partner_id"] or "",
            "taken": bool(here) and not waiting_re_ride,
            "note": "re-ride" if waiting_re_ride else ("already in this round" if here else ""),
        })
        owners.setdefault(line["competitor_id"], {"name": line["name"], "max": 0})
        owners[line["competitor_id"]]["max"] = max(owners[line["competitor_id"]]["max"], line["entry_no"])
    if not event["is_team"]:
        for cid, o in owners.items():
            n = o["max"] + 1
            options.append({"kind": "another", "label": f"{o['name']} ({n})", "search": o["name"].lower(),
                            "detail": f"a new entry: their entry {n} in this event", "competitor_id": cid,
                            "entry_no": n, "partner_id": "", "taken": False, "note": ""})
    here_names = set()
    for c in conn.execute("SELECT id, name, hometown FROM competitors WHERE TRIM(COALESCE(name, '')) != '' ORDER BY name"):
        here_names.add(library.norm(c["name"]))
        if c["id"] in owners:
            continue
        options.append({"kind": "person", "label": c["name"], "search": c["name"].lower(),
                        "detail": c["hometown"] or "", "competitor_id": c["id"], "entry_no": "",
                        "partner_id": "", "taken": False, "note": ""})
    # Library people not in this rodeo yet (see library.py).
    try:
        lib = library.get_conn()
        for p in library.people(lib):
            if library.norm(p["name"]) in here_names:
                continue
            options.append({"kind": "library", "label": p["name"], "search": p["name"].lower(),
                            "detail": p["hometown"] or "", "library_id": p["id"], "competitor_id": "",
                            "entry_no": "", "partner_id": "", "taken": False, "note": "library"})
        lib.close()
    except sqlite3.Error as e:  # never let the library break the draw sheet
        print(f"[Rodeo Control] library unavailable: {e}")
    return options


@app.route("/rounds/<int:rid>/add_entry", methods=["POST"])
def add_entry(rid):
    """The draw sheet's "Add contestant" box: adds one row at the bottom
    of the draw (next draw number), then jumps to it.
      kind=line     -- an entry this event already has: same entry number
                       (and, for teams, the same heeler)
      kind=another  -- a further entry for a solo contestant
      kind=person   -- someone in the system, new to this event
      kind=library  -- someone from the library, copied into this rodeo
      kind=new      -- a new contestant with the typed name, or a blank
                       row if no name (a team gets a blank heeler too)"""
    conn = get_conn()
    rnd = conn.execute("SELECT r.event_id, r.locked, ev.is_team FROM rounds r JOIN events ev ON ev.id = r.event_id "
                       "WHERE r.id = ?", (rid,)).fetchone()
    if not rnd:
        conn.close()
        return redirect(url_for("events"))
    eid, is_team = rnd["event_id"], bool(rnd["is_team"])
    if rnd["locked"]:
        conn.close()
        flash("This round is locked — unlock it to add a contestant.")
        return redirect(url_for("event_detail", eid=eid, round=rid))
    kind = request.form.get("kind", "new")
    cid = request.form.get("competitor_id", type=int)
    entry_no = request.form.get("entry_no", type=int)
    partner_id = request.form.get("partner_id", type=int)
    focus = "animal"

    if kind == "new":
        name = importer.format_name(request.form.get("name", ""))
        existing = conn.execute("SELECT id FROM competitors WHERE UPPER(name) = ? AND name != ''", (name,)).fetchone() \
            if name else None
        if existing:
            kind, cid = "person", existing["id"]
        else:
            cid = conn.execute("INSERT INTO competitors (name, hometown) VALUES (?, '')", (name,)).lastrowid
            focus = "name" if not name else "hometown"
            kind = "person"
    elif kind == "library":
        # From the library: copied into this rodeo (or matched by name if
        # they're somehow here already).
        lib = library.get_conn()
        person = lib.execute("SELECT * FROM people WHERE id = ?", (request.form.get("library_id", type=int),)).fetchone()
        lib.close()
        cid = None
        if person:
            existing = conn.execute("SELECT id FROM competitors WHERE UPPER(name) = ?", (library.norm(person["name"]),)).fetchone()
            cid = existing["id"] if existing else conn.execute(
                "INSERT INTO competitors (name, hometown, sponsor) VALUES (?, ?, ?)",
                (person["name"], person["hometown"], person["sponsor"])).lastrowid
        kind = "person"
    if not cid or not conn.execute("SELECT 1 FROM competitors WHERE id = ?", (cid,)).fetchone():
        conn.close()
        flash("That contestant couldn't be found.")
        return redirect(url_for("event_detail", eid=eid, round=rid))

    if kind == "line":
        here = [r[0] for r in conn.execute(
            "SELECT COALESCE(status, 'pending') FROM entries WHERE round_id = ? AND competitor_id = ? AND entry_no = ?"
            + (" AND partner_id IS ?" if is_team else ""),
            (rid, cid, entry_no or 1, *( [partner_id] if is_team else [] )))]
        if here and not all(st == "re_ride" for st in here):
            conn.close()
            flash("That entry is already in this round.")
            return redirect(url_for("event_detail", eid=eid, round=rid))
        entry_no = entry_no or 1
    elif kind == "another":
        entry_no = (conn.execute(
            """SELECT COALESCE(MAX(e.entry_no), 0) + 1 FROM entries e JOIN rounds r ON r.id = e.round_id
               WHERE r.event_id = ? AND e.competitor_id = ?""", (eid, cid)).fetchone()[0])
        partner_id = None
    else:  # person
        entry_no = _free_entry_no(conn, rid, cid)
        partner_id = None

    if is_team and not partner_id:
        # A new team: the heeler starts blank, ready to type in, as before.
        partner_id = conn.execute("INSERT INTO competitors (name, hometown) VALUES ('', '')").lastrowid
        conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (cid, partner_id))
        if not conn.execute("SELECT partner_id FROM competitors WHERE id = ?", (cid,)).fetchone()[0]:
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (partner_id, cid))
        focus = "partner" if focus == "animal" else focus

    next_order = conn.execute("SELECT COALESCE(MAX(draw_order), 0) + 1 FROM entries WHERE round_id = ?", (rid,)).fetchone()[0]
    next_draw = conn.execute("SELECT COALESCE(MAX(draw_number), 0) + 1 FROM entries WHERE round_id = ?", (rid,)).fetchone()[0]
    new_id = conn.execute(
        "INSERT INTO entries (round_id, competitor_id, draw_order, draw_number, status, entry_no, partner_id) "
        "VALUES (?, ?, ?, ?, 'pending', ?, ?)",
        (rid, cid, next_order, next_draw, entry_no, partner_id if is_team else None)).lastrowid
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=eid, round=rid, added=new_id, focus=focus))


def _entry_choice_for(conn, entry_id):
    """After a row is renamed into a contestant who already has two or more
    entries in this event (solo events), the choices for which entry this
    row is -- unless it's clearly a waiting re-ride. None when there's
    nothing to ask."""
    row = conn.execute(
        """SELECT e.id, e.round_id, e.entry_no, e.competitor_id, r.event_id, r.round_number, ev.is_team
           FROM entries e JOIN rounds r ON r.id = e.round_id JOIN events ev ON ev.id = r.event_id
           WHERE e.id = ?""", (entry_id,)).fetchone()
    if not row or row["is_team"]:
        return None
    event = conn.execute("SELECT * FROM events WHERE id = ?", (row["event_id"],)).fetchone()
    lines = [l for l in _line_summaries(conn, event).values() if l["competitor_id"] == row["competitor_id"]]
    numbers = sorted({l["entry_no"] for l in lines})
    if len(numbers) < 2:
        return None
    # A re-ride waiting in this round number (the rename gave this row the
    # re-ride's entry number -- see _entry_no_for_new_entry) decides it.
    others = conn.execute(
        """SELECT COALESCE(e.status, 'pending') FROM entries e JOIN rounds r ON r.id = e.round_id
           WHERE r.event_id = ? AND r.round_number = ? AND e.competitor_id = ? AND e.entry_no = ? AND e.id != ?""",
        (row["event_id"], row["round_number"], row["competitor_id"], row["entry_no"], entry_id)).fetchall()
    if others and all(o[0] == "re_ride" for o in others):
        return None
    options = []
    for l in sorted(lines, key=lambda l: l["entry_no"]):
        runs = [t for e_id, _, _, t in l["runs"] if e_id != entry_id]
        options.append({"entry_no": l["entry_no"], "detail": " · ".join(runs) or "no runs yet"})
    options.append({"entry_no": numbers[-1] + 1, "detail": "a new entry"})
    return {"entry_id": entry_id, "name": lines[0]["name"], "current": row["entry_no"], "options": options}


@app.route("/entries/<int:eid>/entry_no", methods=["POST"])
def set_entry_no(eid):
    """Which of a double-entered contestant's entries this is: their
    "(2)" stays "(2)" in every round, so if a draw lists them in the other
    order the scorekeeper switches it here."""
    try:
        n = max(1, min(9, int(request.form.get("entry_no", "1"))))
    except ValueError:
        n = 1
    conn = get_conn()
    row = conn.execute(
        "SELECT e.round_id, r.event_id FROM entries e JOIN rounds r ON r.id = e.round_id WHERE e.id = ?", (eid,)
    ).fetchone()
    if row:
        conn.execute("UPDATE entries SET entry_no = ? WHERE id = ?", (n, eid))
        conn.commit()
    conn.close()
    xml_export.export_all()
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=bool(row))
    if not row:
        return redirect(url_for("events"))
    return redirect(request.referrer or url_for("event_detail", eid=row["event_id"], round=row["round_id"]))


@app.route("/rounds/<int:rid>/copy_competitors", methods=["POST"])
def copy_competitors_to_round(rid):
    """Bulk-add a checked set of competitors from another round of the
    SAME event into this one -- e.g. pulling round 1's qualifiers into a
    short-go round 2. Much faster than the one-at-a-time "Add to Draw"
    dropdown for this specific workflow, since the competitor list is
    scoped to just this event's other rounds (see the copy_source_entries
    query in event_detail) rather than every competitor in the database.

    Deliberately does NOT carry over draw_number or draw_animal from the
    source round -- both are per-round facts (an animal is drawn fresh
    each round, and a short-go's running order is typically set
    separately from round 1's), so each new entry starts blank and ready
    for the actual short-go draw to be typed in, rather than silently
    showing round 1's now-stale stock until someone happens to overwrite
    it.
    """
    source_entry_ids = request.form.getlist("entry_id")
    conn = get_conn()
    eid = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()["event_id"]

    # Copied per entry line, so a double-entered contestant's entry 2 (or a
    # header's second team) comes across as itself: same entry number and
    # same partner.
    existing = {
        (r["competitor_id"], r["entry_no"], r["partner_id"])
        for r in conn.execute("SELECT competitor_id, entry_no, partner_id FROM entries WHERE round_id = ?", (rid,))
    }
    next_order = conn.execute(
        "SELECT COALESCE(MAX(draw_order), 0) + 1 as n FROM entries WHERE round_id = ?", (rid,)
    ).fetchone()["n"]

    added = 0
    for src_id in source_entry_ids:
        src = conn.execute(
            """SELECT e.competitor_id, e.entry_no, e.partner_id FROM entries e JOIN rounds r ON r.id = e.round_id
               WHERE e.id = ? AND r.event_id = ?""", (int(src_id), eid)).fetchone()
        if not src:
            continue
        key = (src["competitor_id"], src["entry_no"], src["partner_id"])
        if key in existing:
            continue  # already in this round -- don't create a duplicate entry
        conn.execute(
            "INSERT INTO entries (round_id, competitor_id, draw_order, status, entry_no, partner_id) "
            "VALUES (?, ?, ?, 'pending', ?, ?)",
            (rid, src["competitor_id"], next_order, src["entry_no"], src["partner_id"]),
        )
        next_order += 1
        existing.add(key)
        added += 1

    conn.commit()
    conn.close()
    if added:
        xml_export.export_all()
        flash(f"Added {added} competitor{'s' if added != 1 else ''} to this round.")
    return redirect(url_for("event_detail", eid=eid, round=rid))


@app.route("/entries/<int:eid>/remove", methods=["POST"])
def remove_entry(eid):
    conn = get_conn()
    row = conn.execute(
        "SELECT e.round_id, r.event_id, r.locked FROM entries e JOIN rounds r ON e.round_id = r.id WHERE e.id = ?",
        (eid,),
    ).fetchone()
    rid = row["round_id"] if row else None
    event_id = row["event_id"] if row else None
    if row and row["locked"]:
        conn.close()
        flash("This round is locked — unlock it to remove an entry.")
        return redirect(url_for("event_detail", eid=event_id, round=rid))
    _delete_entries(conn, "id = ?", (eid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    if event_id:
        return redirect(url_for("event_detail", eid=event_id, round=rid))
    return redirect(url_for("index"))


@app.route("/entries/<int:eid>/reserve", methods=["POST"])
def toggle_reserve(eid):
    """Marks / unmarks a draw row as re-ride stock (the RR button on the
    draw sheet). An RR row with nobody on it doesn't hold up the round
    being complete, so round money can pay; see money.round_status."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.round_id, e.is_reserve, r.event_id, r.locked FROM entries e "
        "JOIN rounds r ON e.round_id = r.id WHERE e.id = ?",
        (eid,),
    ).fetchone()
    if not row:
        conn.close()
        return redirect(url_for("index"))
    if row["locked"]:
        conn.close()
        flash("This round is locked — unlock it to change a row.")
        return redirect(url_for("event_detail", eid=row["event_id"], round=row["round_id"]))
    conn.execute("UPDATE entries SET is_reserve = ? WHERE id = ?", (0 if row["is_reserve"] else 1, eid))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=row["event_id"], round=row["round_id"]) + f"#entry-{eid}")


@app.route("/entries/<int:eid>/move/<direction>", methods=["POST"])
def move_entry(eid, direction):
    conn = get_conn()
    entry = conn.execute("SELECT * FROM entries WHERE id = ?", (eid,)).fetchone()
    rid = entry["round_id"]
    event_id = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()["event_id"]
    neighbors = conn.execute(
        "SELECT * FROM entries WHERE round_id = ? ORDER BY draw_order", (rid,)
    ).fetchall()
    idx = next(i for i, e in enumerate(neighbors) if e["id"] == eid)
    swap_idx = idx - 1 if direction == "up" else idx + 1
    if 0 <= swap_idx < len(neighbors):
        other = neighbors[swap_idx]
        conn.execute("UPDATE entries SET draw_order = ? WHERE id = ?", (other["draw_order"], entry["id"]))
        conn.execute("UPDATE entries SET draw_order = ? WHERE id = ?", (entry["draw_order"], other["id"]))
        conn.commit()
    conn.close()
    return redirect(url_for("event_detail", eid=event_id, round=rid))


@app.route("/rounds/<int:rid>/reorder", methods=["POST"])
def reorder_entries(rid):
    """Drag-to-reorder: accepts the full ordered list of entry ids for
    this round, as the draw now reads top-to-bottom after a drag, and
    rewrites draw_order to match in one shot. Sits alongside the
    up/down arrows (move_entry) as an alternative way to do the same
    thing, rather than replacing them."""
    order_param = request.form.get("order", "")
    try:
        ordered_ids = [int(x) for x in order_param.split(",") if x.strip()]
    except ValueError:
        return jsonify(ok=False, error="Bad order list."), 400

    conn = get_conn()
    round_row = conn.execute("SELECT event_id FROM rounds WHERE id = ?", (rid,)).fetchone()
    if not round_row:
        conn.close()
        return jsonify(ok=False, error="Round not found."), 404

    # Only touch entries that actually belong to this round -- a stale
    # id list should never let one round's drag reorder reach into
    # another round's draw_order values.
    valid_ids = {r["id"] for r in conn.execute(
        "SELECT id FROM entries WHERE round_id = ?", (rid,)
    ).fetchall()}
    ordered_ids = [eid for eid in ordered_ids if eid in valid_ids]

    for position, eid in enumerate(ordered_ids, start=1):
        conn.execute("UPDATE entries SET draw_order = ? WHERE id = ?", (position, eid))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True)


@app.route("/entries/<int:eid>/update_draw_animal", methods=["POST"])
def update_draw_animal(eid):
    """Inline edit of the per-round stock/draw-animal (a horse can change
    between when the draw was printed and when the go actually runs)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.id, r.locked FROM entries e JOIN rounds r ON e.round_id = r.id WHERE e.id = ?", (eid,)
    ).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404
    if row["locked"]:
        conn.close()
        return jsonify(ok=False, error="This round is locked."), 403
    value = importer.format_draw_animal(request.form.get("value", "").strip())
    conn.execute("UPDATE entries SET draw_animal = ?, updated_at = datetime('now') WHERE id = ?", (value, eid))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=value)


def _partner_display_updates(conn, competitor_id):
    """For the Manage > Competitors page's inline editing: returns
    (this competitor's own current Partner column text, an update for
    the OTHER row if this competitor is linked to one -- since a name
    change here can change what that other row's Partner column should
    show, and a fresh link (see _try_link_partner) can mean neither
    row's Partner column has ever reflected the pairing yet). The Partner
    column is a plain server-rendered cell, not an editable field, so
    the click-to-edit JS has no other way to learn it needs patching."""
    row = conn.execute(
        """
        SELECT c.name, c.partner_id, COALESCE(pc.name, c.partner) as partner_display
        FROM competitors c LEFT JOIN competitors pc ON c.partner_id = pc.id
        WHERE c.id = ?
        """,
        (competitor_id,),
    ).fetchone()
    if not row:
        return None, None
    partner_row_update = None
    if row["partner_id"]:
        partner_row_update = {"competitor_id": row["partner_id"], "partner_display": row["name"]}
    return row["partner_display"], partner_row_update


@app.route("/competitors/<int:cid>/update_field", methods=["POST"])
def update_competitor_field(cid):
    """Inline edit of a competitor field -- name/hometown from the draw
    page (event_detail.html) and the Manage > Competitors page, plus
    sponsor/draw_animal/notes from the Manage > Competitors page. These
    are shared across every round/event the competitor is entered in, so
    a change applies everywhere at once.

    Renaming to match an EXISTING different competitor merges into that
    record instead of creating a second one with the same name -- the
    aggregate leaderboard groups by competitor id, not name text, so two
    same-named-but-different-id records would silently be treated as two
    different people. This is exactly what happens when a re-ride
    reserve row (imported with a blank name -- see importer.py) gets
    filled in with a rider who already has a competitor record from
    elsewhere in the event: without this, their re-ride score would
    never combine with their other round(s) on the aggregate board."""
    field = request.form.get("field", "")
    raw = request.form.get("value", "").strip()
    if field == "name":
        value = importer.format_name(raw)
    elif field == "hometown":
        value = importer.fix_hometown(raw)
    elif field == "draw_animal":
        value = importer.format_draw_animal(raw)
    elif field in ("sponsor", "notes"):
        value = raw
    else:
        return jsonify(ok=False, error="Unknown field."), 400

    conn = get_conn()
    this_row = conn.execute("SELECT * FROM competitors WHERE id = ?", (cid,)).fetchone()
    if not this_row:
        conn.close()
        return jsonify(ok=False, error="Competitor not found."), 404

    if field == "name" and value:
        existing = conn.execute(
            "SELECT * FROM competitors WHERE UPPER(name) = UPPER(?) AND id != ?", (value, cid)
        ).fetchone()
        if existing:
            target_id = existing["id"]
            # Carry over anything useful this record has that the
            # target doesn't -- same "fill in blanks, never overwrite"
            # rule the importer already uses when it reuses a
            # competitor.
            updates, params = [], []
            for f in ("hometown", "sponsor", "partner", "partner_id", "draw_animal", "notes"):
                if this_row[f] and not existing[f]:
                    updates.append(f"{f} = ?")
                    params.append(this_row[f])
            if updates:
                params.append(target_id)
                conn.execute(f"UPDATE competitors SET {', '.join(updates)} WHERE id = ?", params)
            moved = [r[0] for r in conn.execute("SELECT id FROM entries WHERE competitor_id = ?", (cid,))]
            conn.execute("UPDATE entries SET competitor_id = ? WHERE competitor_id = ?", (target_id, cid))
            # If the surviving record is already in that round number, the
            # moved entry is either their re-ride or a second (double) entry
            # -- see _entry_no_for_new_entry.
            for moved_id in moved:
                conn.execute("UPDATE entries SET entry_no = ? WHERE id = ?",
                             (_entry_no_for_new_entry(conn, moved_id), moved_id))
            conn.execute("UPDATE entries SET partner_id = ? WHERE partner_id = ?", (target_id, cid))
            # Nothing else should still reference the merged-away id, but
            # a team-roping partner link could -- repoint it rather than
            # leave a dangling foreign key.
            conn.execute("UPDATE competitors SET partner_id = ? WHERE partner_id = ?", (target_id, cid))
            # Carry starting earnings over too; if both records had an
            # amount for the same event, the surviving record's stands.
            conn.execute(
                "UPDATE OR IGNORE starting_earnings SET competitor_id = ? WHERE competitor_id = ?", (target_id, cid)
            )
            conn.execute("DELETE FROM starting_earnings WHERE competitor_id = ?", (cid,))
            conn.execute("DELETE FROM competitors WHERE id = ?", (cid,))
            # The merged-in record's name (now the surviving one) might
            # newly match some other unlinked competitor's partner text
            # -- see _try_link_partner.
            _try_link_partner(conn, target_id)
            conn.commit()
            conn.close()
            xml_export.export_all()
            # A contestant with two or more entries here: ask which one
            # this row is rather than picking silently.
            choice = None
            if field == "name":
                c2 = get_conn()
                for moved_id in moved:
                    choice = _entry_choice_for(c2, moved_id)
                    if choice:
                        break
                c2.close()
            return jsonify(ok=True, display=existing["name"], merged=True, competitor_id=target_id,
                           choose_entry=choice)

    conn.execute(f"UPDATE competitors SET {field} = ? WHERE id = ?", (value, cid))
    if field == "name":
        # A corrected/changed name might now match a partner that was
        # entered (by name only) before this one existed, or before its
        # name was fixed -- see _try_link_partner.
        _try_link_partner(conn, cid)
    conn.commit()
    partner_display, partner_row_update = _partner_display_updates(conn, cid)
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=value, partner_display=partner_display, partner_row_update=partner_row_update)


@app.route("/entries/<int:eid>/quick_score", methods=["POST"])
def quick_score(eid):
    """Fast keyboard-driven score entry. Accepts a plain number, or a typed
    code (NS, BO, MO, NT, DQ, DNS). Returns JSON so the page never reloads."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.*, ev.scoring_type FROM entries e "
        "JOIN rounds r ON e.round_id = r.id JOIN events ev ON r.event_id = ev.id "
        "WHERE e.id = ?", (eid,)
    ).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404

    raw = request.form.get("raw", "")
    try:
        parsed = scoring.parse_score_input(raw, row["scoring_type"], allow_video_review=_video_review_enabled())
    except ValueError as e:
        conn.close()
        return jsonify(ok=False, error=str(e))

    display = parsed["display"]
    if parsed["status"] == "scored" and parsed["score_value"] is not None and (row["pending_penalty"] or 0) > 0:
        # A judge flagged a penalty (Barrier/One Heel) on their own device
        # before this time was typed -- fold it in now, the same way a
        # same-device staged penalty auto-applies once Enter is hit (see
        # cpStagedPenalty in event_detail.html), just sourced from a judge's
        # device instead of this browser.
        pending = row["pending_penalty"] or 0
        final_score = parsed["score_value"] + pending
        penalty_note = row["pending_penalty_note"] or ""
        conn.execute(
            "UPDATE entries SET status = ?, score_value = ?, penalty = ?, penalty_note = ?, "
            "pending_penalty = 0, pending_penalty_note = '', pending_score = NULL, updated_at = datetime('now') WHERE id = ?",
            (parsed["status"], final_score, pending, penalty_note, eid),
        )
        display = scoring.format_number(final_score, row["scoring_type"])
    else:
        penalty_note = ""
        conn.execute(
            "UPDATE entries SET status = ?, score_value = ?, penalty = 0, penalty_note = '', "
            "pending_penalty = 0, pending_penalty_note = '', pending_score = NULL, updated_at = datetime('now') WHERE id = ?",
            (parsed["status"], parsed["score_value"], eid),
        )
    conn.commit()
    # Typing a final score by hand on a judged event can leave the judges'
    # own marks unused -- the draw sheet shows them in red when it does.
    judges_overridden = (
        _judges_overridden(conn, eid, _judge_count()) if row["scoring_type"] == "judged" else False
    )
    judges_display = _judges_display(conn, eid, _judge_count()) if row["scoring_type"] == "judged" else ""
    conn.close()
    xml_export.export_all()
    return jsonify(
        ok=True,
        status=parsed["status"],
        label=scoring.STATUS_LABELS.get(parsed["status"], parsed["status"]),
        display=display,
        penalty_note=penalty_note,
        judges_overridden=judges_overridden,
        judges_display=judges_display,
    )


@app.route("/entries/<int:eid>/live_penalty_state")
def entry_live_penalty_state(eid):
    """Lightweight poll target for the scorekeeper's page (Current
    Contestant panel + the matching draw-sheet row) to pick up a judge's
    own-device changes on a TIMED event -- Barrier/One Heel/Illegal Head
    Catch via judge_timed_penalty. Judged (roughstock) events already have
    their own live poll for this (entry_judge_scores/cpPollJudges in
    event_detail.html); this is the timed-event equivalent, and is what
    keeps the draw sheet in sync when a judge's tap lands on a different
    device than whichever one is showing the panel."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.status, e.score_value, e.penalty, e.penalty_note, e.pending_penalty, "
        "e.pending_penalty_note, ev.scoring_type FROM entries e "
        "JOIN rounds r ON e.round_id = r.id JOIN events ev ON r.event_id = ev.id "
        "WHERE e.id = ?",
        (eid,),
    ).fetchone()
    conn.close()
    if not row:
        return jsonify(ok=False, error="Entry not found."), 404
    return jsonify(
        ok=True,
        status=row["status"],
        display=scoring.display_for(row["status"], row["score_value"], row["scoring_type"]),
        penalty=row["penalty"] or 0,
        penalty_note=row["penalty_note"] or "",
        pending_penalty=row["pending_penalty"] or 0,
        pending_penalty_note=row["pending_penalty_note"] or "",
    )


@app.route("/entries/<int:eid>/add_penalty", methods=["POST"])
def add_penalty(eid):
    """Adds a time penalty (+5/+10 buttons) on top of whatever's already
    scored, tracking the penalty amount separately from the raw run time
    -- not just folding it into the total and losing the breakdown -- so
    who's_up.xml can show both "raw+penalty" and the combined final time."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.*, ev.scoring_type FROM entries e "
        "JOIN rounds r ON e.round_id = r.id JOIN events ev ON r.event_id = ev.id "
        "WHERE e.id = ?", (eid,)
    ).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404
    if row["status"] != "scored" or row["score_value"] is None:
        conn.close()
        return jsonify(ok=False, error="Enter a time first before adding a penalty."), 400

    try:
        amount = float(request.form.get("amount", "0"))
    except ValueError:
        conn.close()
        return jsonify(ok=False, error="Invalid penalty amount."), 400

    new_score = row["score_value"] + amount
    new_penalty = (row["penalty"] or 0) + amount
    # No named infraction here (that's Barrier/One Heel/etc., which only a
    # judge's own device can flag) -- just "+5" or "+10" on its own, so the
    # scorekeeper's own penalty clicks show up the same way a judge's does
    # (see the row-penalty-note under the score), instead of leaving no
    # trace of where a penalty came from.
    new_note = scoring.append_penalty_note(row["penalty_note"], "", amount)
    conn.execute(
        "UPDATE entries SET score_value = ?, penalty = ?, penalty_note = ?, updated_at = datetime('now') "
        "WHERE id = ?",
        (new_score, new_penalty, new_note, eid),
    )
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=scoring.format_number(new_score, row["scoring_type"]), penalty_note=new_note)


@app.route("/entries/<int:eid>/score", methods=["POST"])
def score_entry(eid):
    """Non-JS fallback: same parsing, full page reload."""
    conn = get_conn()
    row = conn.execute(
        "SELECT e.*, ev.scoring_type, r.event_id FROM entries e "
        "JOIN rounds r ON e.round_id = r.id JOIN events ev ON r.event_id = ev.id "
        "WHERE e.id = ?", (eid,)
    ).fetchone()
    rid = row["round_id"] if row else None
    event_id = row["event_id"] if row else None
    raw = request.form.get("raw", "")
    try:
        parsed = scoring.parse_score_input(
            raw, row["scoring_type"] if row else "judged", allow_video_review=_video_review_enabled()
        )
    except ValueError as e:
        conn.close()
        flash(str(e))
        if event_id:
            return redirect(url_for("event_detail", eid=event_id, round=rid))
        return redirect(url_for("index"))

    if parsed["status"] == "scored" and parsed["score_value"] is not None and row and (row["pending_penalty"] or 0) > 0:
        # Same judge-flagged-penalty fold-in as quick_score, above.
        pending = row["pending_penalty"] or 0
        conn.execute(
            "UPDATE entries SET status = ?, score_value = ?, penalty = ?, penalty_note = ?, "
            "pending_penalty = 0, pending_penalty_note = '', pending_score = NULL, updated_at = datetime('now') WHERE id = ?",
            (parsed["status"], parsed["score_value"] + pending, pending, row["pending_penalty_note"] or "", eid),
        )
    else:
        conn.execute(
            "UPDATE entries SET status = ?, score_value = ?, penalty = 0, penalty_note = '', "
            "pending_penalty = 0, pending_penalty_note = '', pending_score = NULL, updated_at = datetime('now') WHERE id = ?",
            (parsed["status"], parsed["score_value"], eid),
        )
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=event_id, round=rid))


@app.route("/entries/<int:eid>/set_whos_up", methods=["POST"])
def set_whos_up(eid):
    conn = get_conn()
    row = conn.execute(
        "SELECT e.round_id, r.event_id FROM entries e JOIN rounds r ON e.round_id = r.id WHERE e.id = ?",
        (eid,),
    ).fetchone()
    rid = row["round_id"]
    event_id = row["event_id"]
    # Who's Up has one pointer at a time -- setting a contestant live
    # always clears any guest that was showing, and vice versa.
    conn.execute("UPDATE whos_up SET entry_id = ?, guest_id = NULL WHERE id = 1", (eid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("event_detail", eid=event_id, round=rid))


@app.route("/entries/<int:eid>/set_whos_up_ajax", methods=["POST"])
def set_whos_up_ajax(eid):
    """Same as set_whos_up but returns JSON so the page can update in place
    without a full reload -- keeps the operator's scroll position."""
    conn = get_conn()
    row = conn.execute("SELECT id FROM entries WHERE id = ?", (eid,)).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Entry not found."), 404
    conn.execute("UPDATE whos_up SET entry_id = ?, guest_id = NULL WHERE id = 1", (eid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, entry_id=eid)


@app.route("/whos-up")
def whos_up_page():
    conn = get_conn()
    row = conn.execute(
        """
        SELECT c.name as c_name, c.hometown as c_hometown, c.sponsor as c_sponsor,
               COALESCE(pc.name, c.partner) as c_partner, pc.hometown as c_partner_hometown,
               c.notes as c_notes,
               COALESCE(e.draw_animal, '') as e_draw_animal,
               ev.name as event_name, r.name as round_name,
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
    conn.close()

    current = None
    if row and row["guest_id"]:
        # Guests share this same "Who's Up" feed and preview page as the
        # current contestant -- see xml_export.export_whos_up() for why.
        current = {
            "name": row["g_name"], "hometown": row["g_hometown"], "sponsor": row["g_sponsor"],
            "partner": "", "partner_hometown": "", "draw_animal": "", "notes": row["g_notes"],
            "event_name": "", "round_name": "",
        }
    elif row and row["c_name"]:
        current = {
            "name": row["c_name"], "hometown": row["c_hometown"], "sponsor": row["c_sponsor"],
            "partner": row["c_partner"], "partner_hometown": row["c_partner_hometown"] or "",
            "draw_animal": row["e_draw_animal"], "notes": row["c_notes"],
            "event_name": row["event_name"], "round_name": row["round_name"],
        }

    # Score and rank fields are already computed for the XML export, so
    # read them back from there instead of duplicating the ranking logic.
    extra = {"round_score": "", "round_rank": "", "aggregate_rank": "", "aggregate_score": "",
             "round_money": "", "total_money": ""}
    try:
        xml_path = os.path.join(get_setting("export_folder"), "whos_up.xml")
        tree = ET.parse(xml_path)
        for tag in extra:
            el = tree.find(tag)
            if el is not None and el.text:
                extra[tag] = el.text
    except (OSError, ET.ParseError):
        pass
    return render_template("whos_up.html", current=current, extra=extra)


@app.route("/whos-up/clear", methods=["POST"])
def clear_whos_up():
    conn = get_conn()
    conn.execute("UPDATE whos_up SET entry_id = NULL, guest_id = NULL WHERE id = 1")
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("whos_up_page"))


# ---------- Guests ----------
# A generic roster for anyone else who needs a lower third during the
# show but isn't a competitor -- royalty, sponsors, committee members,
# the anthem singer, whoever. Shares the Who's Up feed with contestants
# (see xml_export.export_whos_up()) rather than a roster-specific export,
# so one lower-third template in the graphics software covers all of it.
@app.route("/guests", methods=["GET", "POST"])
def guests_page():
    conn = get_conn()
    if request.method == "POST":
        next_pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 as n FROM guests").fetchone()["n"]
        conn.execute(
            "INSERT INTO guests (name, hometown, sponsor, notes, position) VALUES (?, ?, ?, ?, ?)",
            (
                importer.format_name(request.form.get("name", "").strip()),
                importer.fix_hometown(request.form.get("hometown", "").strip()),
                request.form.get("sponsor", "").strip(),
                request.form.get("notes", "").strip(),
                next_pos,
            ),
        )
        conn.commit()
        conn.close()
        return redirect(url_for("guests_page"))
    people = conn.execute("SELECT * FROM guests ORDER BY position, created_at").fetchall()
    live_id = conn.execute("SELECT guest_id FROM whos_up WHERE id = 1").fetchone()["guest_id"]
    conn.close()
    return render_template("guests.html", people=people, live_guest_id=live_id)


@app.route("/guests/<int:gid>/update_field", methods=["POST"])
def update_guest_field(gid):
    """Inline edit of a guest roster field, same click-to-edit pattern as
    the draw table's name/hometown/stock fields."""
    field = request.form.get("field", "")
    raw = request.form.get("value", "").strip()
    if field == "name":
        value = importer.format_name(raw)
    elif field == "hometown":
        value = importer.fix_hometown(raw)
    elif field in ("sponsor", "notes"):
        value = raw
    else:
        return jsonify(ok=False, error="Unknown field."), 400

    conn = get_conn()
    row = conn.execute("SELECT id FROM guests WHERE id = ?", (gid,)).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Not found."), 404
    conn.execute(f"UPDATE guests SET {field} = ? WHERE id = ?", (value, gid))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, display=value)


@app.route("/guests/<int:gid>/move/<direction>", methods=["POST"])
def move_guest(gid, direction):
    conn = get_conn()
    people = conn.execute("SELECT id, position FROM guests ORDER BY position, created_at").fetchall()
    ids = [p["id"] for p in people]
    if gid in ids:
        idx = ids.index(gid)
        swap_idx = idx - 1 if direction == "up" else idx + 1
        if 0 <= swap_idx < len(ids):
            other_id = ids[swap_idx]
            pos_a = people[idx]["position"]
            pos_b = people[swap_idx]["position"]
            conn.execute("UPDATE guests SET position = ? WHERE id = ?", (pos_b, gid))
            conn.execute("UPDATE guests SET position = ? WHERE id = ?", (pos_a, other_id))
            conn.commit()
    conn.close()
    return redirect(url_for("guests_page"))


@app.route("/guests/<int:gid>/delete", methods=["POST"])
def delete_guest(gid):
    conn = get_conn()
    conn.execute("UPDATE whos_up SET guest_id = NULL WHERE guest_id = ?", (gid,))
    conn.execute("DELETE FROM guests WHERE id = ?", (gid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return redirect(url_for("guests_page"))


@app.route("/guests/<int:gid>/set_whos_up_ajax", methods=["POST"])
def set_guest_whos_up_ajax(gid):
    conn = get_conn()
    row = conn.execute("SELECT id FROM guests WHERE id = ?", (gid,)).fetchone()
    if not row:
        conn.close()
        return jsonify(ok=False, error="Not found."), 404
    conn.execute("UPDATE whos_up SET guest_id = ?, entry_id = NULL WHERE id = 1", (gid,))
    conn.commit()
    conn.close()
    xml_export.export_all()
    return jsonify(ok=True, guest_id=gid)


# ---------- 50/50 ----------
def format_dollar_amount(raw):
    """Parses whatever's typed into the 50/50 total field and formats it
    as a dollar amount ("$1,245.00"). Accepts a plain number or one
    already dressed up with a $ prefix and/or thousands commas -- those
    get stripped and reapplied consistently rather than trusting
    whatever punctuation the operator happened to type. Returns "" for
    a blank input (clearing the total is valid). Raises ValueError with
    a human-readable message on anything that isn't a number."""
    raw = (raw or "").strip()
    if raw == "":
        return ""
    cleaned = raw.replace("$", "").replace(",", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        raise ValueError(f"\u201c{raw}\u201d isn't a valid dollar amount.")
    if value < 0:
        raise ValueError("Total can't be negative.")
    return f"${value:,.2f}"


@app.route("/fifty-fifty", methods=["GET", "POST"])
def fifty_fifty_page():
    conn = get_conn()
    if request.method == "POST":
        action = request.form.get("action", "")
        if action == "reset":
            conn.execute(
                "UPDATE fifty_fifty SET total = '', winning_number = '', updated_at = datetime('now') WHERE id = 1"
            )
        else:
            try:
                total = format_dollar_amount(request.form.get("total", ""))
            except ValueError as e:
                conn.close()
                flash(str(e))
                return redirect(url_for("fifty_fifty_page"))
            conn.execute(
                "UPDATE fifty_fifty SET total = ?, winning_number = ?, updated_at = datetime('now') WHERE id = 1",
                (total, request.form.get("winning_number", "").strip()),
            )
        conn.commit()
        conn.close()
        xml_export.export_all()
        return redirect(url_for("fifty_fifty_page"))
    row = conn.execute("SELECT * FROM fifty_fifty WHERE id = 1").fetchone()
    conn.close()
    return render_template("fifty_fifty.html", data=row)


# ---------- Judges ----------
# A separate, deliberately minimal mobile UI (its own HTML shell, not the
# admin base.html) for judges scoring roughstock events on their own
# phone/tablet. No login -- a judge just picks a seat (1..judge_count)
# each time, per the studio's call. The scorekeeper still controls
# advancement entirely through Who's Up; judges only ever see whichever
# entry is currently live and can only submit for it.
def _judge_count():
    try:
        n = int(get_setting("judge_count", "2"))
    except (TypeError, ValueError):
        n = 2
    return n if n in scoring.VALID_JUDGE_COUNTS else 2


@app.route("/judge")
def judge_login_page():
    return render_template("judge_login.html", seats=range(1, _judge_count() + 1))


@app.route("/judge/<int:seat>")
def judge_score_page(seat):
    judge_count = _judge_count()
    if seat < 1 or seat > judge_count:
        flash(f"Judge {seat} isn't active right now -- only {judge_count} judge seats are set up.")
        return redirect(url_for("judge_login_page"))
    return render_template(
        "judge_score.html",
        seat=seat,
        outcomes=_judge_outcomes(),
        no_rider_score_outcomes=_judge_outcomes_no_rider_score(),
        timed_penalty_buttons=scoring.TIMED_PENALTY_BUTTONS,
        head_catch_code=scoring.TIMED_HEAD_CATCH_CODE,
        head_catch_label=scoring.TIMED_HEAD_CATCH_LABEL,
    )


def _judge_live_entry(conn):
    """The entry currently live via Who's Up, if any, along with what a
    judge's screen needs to show for it. Returns None if nothing's live, or
    the live thing is a guest/royalty entry rather than a contestant.

    Used for BOTH judged (roughstock) and timed events -- judged events get
    the rider/stock scoring screen, timed events get the penalty-flag screen
    (see judge_score.html and scoring.TIMED_PENALTY_BUTTONS). Callers branch
    on row["scoring_type"] to decide which."""
    row = conn.execute(
        """
        SELECT e.id as entry_id, e.draw_number, e.status, e.score_value,
               e.penalty, e.penalty_note, e.pending_penalty, e.pending_penalty_note,
               c.name as rider_name, c.hometown as rider_hometown,
               COALESCE(e.draw_animal, '') as stock_name,
               COALESCE(pc.name, c.partner) as partner_name,
               pc.hometown as partner_hometown,
               ev.name as event_name, ev.scoring_type, ev.is_team,
               r.name as round_name
        FROM whos_up w
        LEFT JOIN entries e ON w.entry_id = e.id
        LEFT JOIN competitors c ON e.competitor_id = c.id
        LEFT JOIN competitors pc ON pc.id = COALESCE(e.partner_id, c.partner_id)
        LEFT JOIN rounds r ON e.round_id = r.id
        LEFT JOIN events ev ON r.event_id = ev.id
        WHERE w.id = 1
        """
    ).fetchone()
    if not row or not row["entry_id"]:
        return None
    return row


@app.route("/judge/<int:seat>/state")
def judge_state(seat):
    judge_count = _judge_count()
    if seat < 1 or seat > judge_count:
        return jsonify(ok=False, error="Invalid judge seat."), 400

    conn = get_conn()
    live = _judge_live_entry(conn)
    if not live:
        conn.close()
        return jsonify(ok=True, entry_id=None, judgeable=False)

    if scoring.is_timed(live["scoring_type"]):
        # Timed events don't have per-seat scores to combine -- any judge
        # seat can flag a penalty on the live run, and it applies once,
        # immediately (see judge_timed_penalty). "Rider" here is the header
        # on a team event, and the heeler is surfaced as its own field since
        # that's who "One Heel" concerns.
        conn.close()
        return jsonify(
            ok=True,
            entry_id=live["entry_id"],
            judgeable=True,
            mode="timed",
            rider_name=live["rider_name"] or "",
            rider_hometown=live["rider_hometown"] or "",
            is_team=bool(live["is_team"]),
            partner_name=live["partner_name"] or "",
            partner_hometown=live["partner_hometown"] or "",
            draw_number=live["draw_number"],
            event_name=live["event_name"] or "",
            round_name=live["round_name"] or "",
            scoring_type=live["scoring_type"],
            status=live["status"],
            display=scoring.display_for(live["status"], live["score_value"], live["scoring_type"]),
            penalty=live["penalty"] or 0,
            penalty_note=live["penalty_note"] or "",
            pending_penalty=live["pending_penalty"] or 0,
            pending_penalty_note=live["pending_penalty_note"] or "",
        )

    if live["scoring_type"] != "judged":
        conn.close()
        return jsonify(ok=True, entry_id=None, judgeable=False)

    mine = conn.execute(
        "SELECT rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ? AND judge_seat = ?",
        (live["entry_id"], seat),
    ).fetchone()
    conn.close()

    return jsonify(
        ok=True,
        entry_id=live["entry_id"],
        judgeable=True,
        mode="judged",
        rider_name=live["rider_name"] or "",
        rider_hometown=live["rider_hometown"] or "",
        stock_name=live["stock_name"] or "",
        draw_number=live["draw_number"],
        event_name=live["event_name"] or "",
        round_name=live["round_name"] or "",
        already_submitted=mine is not None,
        my_rider_score=mine["rider_score"] if mine else None,
        my_stock_score=mine["stock_score"] if mine else None,
        my_outcome=mine["outcome"] if mine else None,
    )


@app.route("/judge/<int:seat>/submit", methods=["POST"])
def judge_submit(seat):
    judge_count = _judge_count()
    if seat < 1 or seat > judge_count:
        return jsonify(ok=False, error="Invalid judge seat."), 400

    entry_id_raw = request.form.get("entry_id", "")
    try:
        entry_id = int(entry_id_raw)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Missing or invalid entry."), 400

    # Stock is scored independently of whatever happened with the rider --
    # a stock contractor cares how the animal performed regardless of a
    # buck off, no score, DQ, or re-ride, so it's always required here,
    # never skipped because of the rider outcome.
    try:
        stock_score = float(request.form.get("stock_score", ""))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Missing or invalid stock score."), 400
    if not scoring.valid_judge_score(stock_score):
        return jsonify(ok=False, error="Stock score must be 1-25 in half points."), 400

    # The rider side is either a plain numeric score, or one of the
    # outcome codes -- except RR, which still carries a real rider score
    # alongside the flag (the cowboy, not the judge, decides whether to
    # keep it or take the re-ride).
    outcome = request.form.get("outcome", "").strip().upper()
    if outcome and outcome not in _judge_outcomes():
        return jsonify(ok=False, error="Unrecognized outcome."), 400

    rider_score = None
    if not outcome or outcome not in _judge_outcomes_no_rider_score():
        try:
            rider_score = float(request.form.get("rider_score", ""))
        except (TypeError, ValueError):
            return jsonify(ok=False, error="Missing or invalid rider score."), 400
        if not scoring.valid_judge_score(rider_score):
            return jsonify(ok=False, error="Rider score must be 1-25 in half points."), 400

    conn = get_conn()
    # Re-check this entry is still the live, judgeable one -- a judge's
    # device can be a poll cycle behind if the scorekeeper just advanced.
    live = _judge_live_entry(conn)
    if not live or live["entry_id"] != entry_id:
        conn.close()
        return jsonify(ok=False, error="That contestant isn't up anymore -- refresh and try again."), 409

    conn.execute(
        """
        INSERT INTO judge_scores (entry_id, judge_seat, rider_score, stock_score, outcome, submitted_at)
        VALUES (?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(entry_id, judge_seat) DO UPDATE SET
            rider_score = excluded.rider_score,
            stock_score = excluded.stock_score,
            outcome = excluded.outcome,
            submitted_at = excluded.submitted_at
        """,
        (entry_id, seat, rider_score, stock_score, outcome or None),
    )
    conn.commit()
    conn.close()
    return jsonify(ok=True)


@app.route("/judge/<int:seat>/timed_penalty", methods=["POST"])
def judge_timed_penalty(seat):
    """A judge on a timed event flags Barrier, One Heel, or Illegal Head
    Catch from their own device. Unlike judged (roughstock) scoring, this
    applies immediately -- there's nothing to combine across seats, any
    judge watching the run can flag it, same as the scorekeeper's own
    +5/+10 buttons.

    Barrier/One Heel add a fixed amount on top of the run's time. If a time
    is already saved for this entry, that mirrors add_penalty exactly. If
    not (the infraction usually happens mid-run, before a time exists yet),
    it's held in pending_penalty/pending_penalty_note and folded in
    automatically the moment the scorekeeper saves a time (see quick_score).

    Illegal Head Catch isn't a numeric penalty -- it voids the run, so it
    sets the same no_time status the NT code already produces, overriding
    whatever else was there."""
    judge_count = _judge_count()
    if seat < 1 or seat > judge_count:
        return jsonify(ok=False, error="Invalid judge seat."), 400

    try:
        entry_id = int(request.form.get("entry_id", ""))
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Missing or invalid entry."), 400
    code = (request.form.get("code") or "").strip()

    conn = get_conn()
    # Re-check this entry is still the live, judgeable one -- a judge's
    # device can be a poll cycle behind if the scorekeeper just advanced.
    live = _judge_live_entry(conn)
    if not live or live["entry_id"] != entry_id or not scoring.is_timed(live["scoring_type"]):
        conn.close()
        return jsonify(ok=False, error="That contestant isn't up anymore -- refresh and try again."), 409

    if code == scoring.TIMED_HEAD_CATCH_CODE:
        # Tag the note "(Judge)" even though there's no numeric penalty --
        # otherwise an NT appearing on its own with no explanation looks
        # like the app glitched, not like a judge made a call.
        note = f"{scoring.TIMED_HEAD_CATCH_LABEL} (Judge)"
        conn.execute(
            "UPDATE entries SET status = 'no_time', score_value = NULL, penalty = 0, penalty_note = ?, "
            "pending_penalty = 0, pending_penalty_note = '', pending_score = NULL, updated_at = datetime('now') WHERE id = ?",
            (note, entry_id),
        )
        conn.commit()
        conn.close()
        xml_export.export_all()
        return jsonify(
            ok=True, status="no_time",
            display=scoring.display_for("no_time", None, live["scoring_type"]),
            penalty=0, penalty_note=note, pending_penalty=0, pending_penalty_note="",
        )

    amount = scoring.TIMED_PENALTY_AMOUNTS.get(code)
    label = scoring.TIMED_PENALTY_LABELS.get(code)
    if amount is None:
        conn.close()
        return jsonify(ok=False, error="Unrecognized penalty."), 400

    if live["status"] == "scored" and live["score_value"] is not None:
        new_score = live["score_value"] + amount
        new_penalty = (live["penalty"] or 0) + amount
        new_note = scoring.append_penalty_note(live["penalty_note"], label, amount, suffix="(Judge)")
        conn.execute(
            "UPDATE entries SET score_value = ?, penalty = ?, penalty_note = ?, updated_at = datetime('now') "
            "WHERE id = ?",
            (new_score, new_penalty, new_note, entry_id),
        )
        conn.commit()
        conn.close()
        xml_export.export_all()
        return jsonify(
            ok=True, status="scored",
            display=scoring.format_number(new_score, live["scoring_type"]),
            penalty=new_penalty, penalty_note=new_note,
            pending_penalty=0, pending_penalty_note=live["pending_penalty_note"] or "",
        )

    new_pending = (live["pending_penalty"] or 0) + amount
    new_pending_note = scoring.append_penalty_note(live["pending_penalty_note"], label, amount, suffix="(Judge)")
    conn.execute(
        "UPDATE entries SET pending_penalty = ?, pending_penalty_note = ?, updated_at = datetime('now') "
        "WHERE id = ?",
        (new_pending, new_pending_note, entry_id),
    )
    conn.commit()
    conn.close()
    return jsonify(
        ok=True, status=live["status"],
        display=scoring.display_for(live["status"], live["score_value"], live["scoring_type"]),
        penalty=live["penalty"] or 0, penalty_note=live["penalty_note"] or "",
        pending_penalty=new_pending, pending_penalty_note=new_pending_note,
    )


# ---------- Stock leaderboard ----------
# Ranks stock animals by the STOCK half of what judges submit, entirely
# independent of the rider's own score -- a buck off, no score, DQ, or
# re-ride on the rider side has no bearing on this at all. Computed
# from judge_scores rather than a separately-stored stock total, across
# every round of the chosen event, since a stock contractor cares how
# an animal did across the whole event, not one round at a time.
#
# An animal counts once EVERY judge has marked the stock, finalized or
# not: the stock half doesn't depend on the rider's score or any penalty
# call, so stock can be marked with no rider score at all and still
# show (decided 2026-12-10; it used to wait for Finalize). A finalized
# ride also shows with only some judges' stock marks in, as before,
# listed after the complete ones.
@app.route("/stock")
def stock_page():
    conn = get_conn()
    events = conn.execute(
        "SELECT id, name FROM events WHERE scoring_type = 'judged' ORDER BY position, created_at"
    ).fetchall()
    selected_event_id = request.args.get("event", "").strip()
    judge_count = _judge_count()
    rows = []

    if selected_event_id:
        entries = conn.execute(
            """
            SELECT e.id as entry_id, e.draw_number, e.status,
                   COALESCE(e.draw_animal, '') as stock_name,
                   c.name as rider_name,
                   r.name as round_name, r.round_number
            FROM entries e
            JOIN rounds r ON e.round_id = r.id
            JOIN competitors c ON e.competitor_id = c.id
            WHERE r.event_id = ?
            ORDER BY r.round_number, e.draw_order
            """,
            (selected_event_id,),
        ).fetchall()

        for e in entries:
            judge_rows = conn.execute(
                "SELECT judge_seat, stock_score FROM judge_scores WHERE entry_id = ?", (e["entry_id"],)
            ).fetchall()
            scores_by_seat = {jr["judge_seat"]: jr["stock_score"] for jr in judge_rows if jr["stock_score"] is not None}
            if not scores_by_seat:
                continue  # no judge has scored this animal at all yet -- nothing to show
            combined = scoring.combine_scores_by_seat(scores_by_seat, judge_count)
            if e["status"] == "pending" and combined is None:
                continue  # not finalized and not every judge has marked the stock yet
            rows.append(
                {
                    "entry_id": e["entry_id"],
                    "stock_name": e["stock_name"] or "",
                    "rider_name": e["rider_name"],
                    "round_name": e["round_name"],
                    "draw_number": e["draw_number"],
                    "stock_score": combined,
                    "submitted_count": len(scores_by_seat),
                    "judge_count": judge_count,
                }
            )

        # Fully scored animals first (highest stock score wins, same
        # convention as judged rider scoring), pending ones after --
        # same simple sequential ranking the other leaderboards use, no
        # shared ranks for ties.
        rows.sort(key=lambda r: (r["stock_score"] is None, -(r["stock_score"] or 0)))
        rank = 0
        for r in rows:
            if r["stock_score"] is not None:
                rank += 1
                r["rank"] = rank
            else:
                r["rank"] = None

    conn.close()
    selected_event = next((e for e in events if str(e["id"]) == selected_event_id), None)
    return render_template(
        "stock.html",
        events=events,
        selected_event_id=selected_event_id,
        selected_event=selected_event,
        rows=rows,
    )


# ---------- Leaderboards ----------
def _combine_team_hometowns(hometown, partner_hometown):
    """Same 'Header/Heeler' combining as xml_export._team_names, but for
    hometown -- showing only the header's hometown on a team roping row
    looked like it was the whole team's when it's really just half, so
    pair it with the partner's the same way the name column already is.
    Falls back to just the one hometown if the partner doesn't have one
    on file, so this never ends with a dangling "/"."""
    if not partner_hometown:
        return hometown
    return f"{hometown}/{partner_hometown}"


def _round_board_rows(conn, round_ids, scoring_type, is_team, limit=None, money_by_line=None):
    """Round-leaderboard rows for a specific set of round ids -- ranked,
    with team roping's header/heeler combined into one display name
    (see xml_export._team_names) and hometown (see
    _combine_team_hometowns above) rather than just the header's own.
    Shared by the Leaderboards page and the Announcer Screen so the two
    can't drift apart on this again."""
    rows = results.round_results_for_ids(conn, round_ids, scoring_type)
    if limit:
        rows = rows[:limit]
    result = []
    for r in rows:
        # Double entries read "NAME (2)" (see results.entry_label).
        display_name, _ = xml_export._team_names(r["name"], r["partner"] if is_team else "", r["entry_label"])
        display_hometown = _combine_team_hometowns(r["hometown"], r["partner_hometown"] if is_team else "")
        result.append({
            "name": display_name, "hometown": display_hometown,
            "display": scoring.format_number(r["score_value"], scoring_type),
            "rank": results.place_label(r),  # tie-aware: "T1", "T1", "3"
            # Round money (see money.py): blank until the round is complete.
            "money": money.format_money(money_by_line.get(r["line"])) if money_by_line else "",
        })
    return result


def _aggregate_board_rows(conn, round_ids, scoring_type, is_team, limit=None, money_by_line=None):
    """Aggregate-leaderboard rows (every round in the event combined) --
    same team-name/hometown combining as _round_board_rows above, and
    the same more-head-always-outranks-fewer-head ranking rule used
    everywhere else aggregate standings are computed (see
    xml_export.export_aggregate_leaderboard)."""
    rows = results.aggregate_results_for_ids(conn, round_ids, scoring_type)
    if limit:
        rows = rows[:limit]
    result = []
    for r in rows:
        # Double entries read "NAME (2)" (see results.entry_label).
        display_name, _ = xml_export._team_names(r["name"], r["partner"] if is_team else "", r["entry_label"])
        display_hometown = _combine_team_hometowns(r["hometown"], r["partner_hometown"] if is_team else "")
        total_str = scoring.format_number(r["total"], scoring_type)
        result.append({
            "name": display_name, "hometown": display_hometown, "display": f"{total_str}/{r['head']}",
            "rank": results.place_label(r),  # tie-aware: "T1", "T1", "3"
            # Average money (see money.py): blank until the average pays.
            "money": money.format_money(money_by_line.get(r["line"])) if money_by_line else "",
        })
    return result


@app.route("/events/<int:eid>/leaderboards", methods=["GET", "POST"])
def leaderboards(eid):
    conn = get_conn()
    event = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    all_events = conn.execute("SELECT id, name FROM events ORDER BY position, created_at").fetchall()
    rounds = conn.execute(
        "SELECT * FROM rounds WHERE event_id = ? ORDER BY round_number", (eid,)
    ).fetchall()

    # Distinct round numbers for this event, each with the list of original
    # performance names that share that number (for the hint text).
    round_number_groups = {}
    for r in rounds:
        round_number_groups.setdefault(r["round_number"], []).append(r["name"])

    if request.method == "POST":
        if request.form.get("action") == "set_round":
            set_setting("live_event_id", str(eid))
            set_setting("active_round_number", request.form["round_number"])
        elif request.form.get("action") == "set_aggregate":
            set_setting("live_event_id", str(eid))
        xml_export.export_all()
        return redirect(url_for("leaderboards", eid=eid))

    live_event_id = get_setting("live_event_id")
    is_live_event = (live_event_id == str(eid))
    active_round_number = get_setting("active_round_number") if is_live_event else None

    money_on = money.enabled()
    ev_money = money.event_money(conn, event) if money_on else None

    round_board = []
    round_money_note = ""
    if active_round_number and active_round_number in [str(n) for n in round_number_groups]:
        matching_round_ids = [r["id"] for r in rounds if str(r["round_number"]) == active_round_number]
        round_money = ev_money["rounds"].get(int(active_round_number)) if ev_money else None
        round_board = _round_board_rows(conn, matching_round_ids, event["scoring_type"], event["is_team"],
                                        money_by_line=round_money)
        if ev_money and money.payout_setting(conn, eid, int(active_round_number)):
            st = money.round_status(conn, eid, int(active_round_number))
            if not st["complete"]:
                round_money_note = f"Round money shows once everyone has competed ({st['waiting']} still to go)."

    # Aggregate always combines every round in this event -- no manual
    # round selection. Two people scoring in round 1 and round 2 of the
    # same event get their scores summed together automatically.
    all_round_ids = [r["id"] for r in rounds]
    agg_board = _aggregate_board_rows(conn, all_round_ids, event["scoring_type"], event["is_team"],
                                      money_by_line=ev_money["average"] if ev_money else None)
    avg_money_note = ""
    if ev_money and ev_money["average_plan"]["setting"]:
        plan = ev_money["average_plan"]
        if plan["live"]:
            avg_money_note = "Average money is paying live."
        elif plan["paying"]:
            covers = plan["covers"]
            avg_money_note = ("Average money paid on all rounds." if len(covers) == len(round_number_groups)
                              else f"Average money paid on Rounds {', '.join(map(str, covers))}.")
        else:
            avg_money_note = f"Average money pays after Round {plan['after']} (waiting on Round {plan['waiting_on']})."
    money_board = [p for p in ev_money["people"] if p["total"] > 0] if ev_money else []

    conn.close()
    return render_template(
        "leaderboards.html",
        event=event,
        all_events=all_events,
        rounds=rounds,
        round_number_groups=round_number_groups,
        round_board=round_board,
        agg_board=agg_board,
        active_round_number=active_round_number,
        agg_is_live=is_live_event,
        money_on=money_on,
        money_board=money_board,
        round_numbers=ev_money["round_numbers"] if ev_money else [],
        round_money_note=round_money_note,
        avg_money_note=avg_money_note,
        format_money=money.format_money,
        has_starting=any(p["starting"] for p in money_board),
    )


# ---------- Announcer screen ----------
# A single read-only monitor view meant to run full-screen on its own
# dedicated display throughout the show -- current contestant, the live
# round leaderboard, the live event's aggregate leaderboard, and the
# top stock scores so far for the live event. Everything here
# already exists elsewhere in the app (Who's Up, Leaderboards, Stock);
# this just pulls all four onto one screen so the announcer never has
# to flip tabs mid-broadcast. Own full-screen HTML shell (not
# base.html) for the same reason judge_score.html has one -- no admin
# nav or live-event controls cluttering a screen that's just for
# reading, and it auto-reloads every few seconds the same way
# leaderboards.html already does.
ANNOUNCER_ROUND_BOARD_LIMIT = 8
ANNOUNCER_AGG_BOARD_LIMIT = 8
ANNOUNCER_STOCK_TOP_N = 5


def _aggregate_standings(conn, event_id):
    """Current completed-head/score totals per competitor for this event,
    plus whichever row currently leads (most head, then best total) --
    straight from results.py, so "To Lead" always chases the same leader
    the aggregate leaderboard shows. Shared by every "what does this
    contestant need to take the lead" computation (Announcer Screen,
    Current Contestant panel) so scanning a whole round doesn't re-run
    this once per entry. Returns (rows, leader) -- leader is None if
    nobody's scored yet."""
    event = conn.execute("SELECT scoring_type FROM events WHERE id = ?", (event_id,)).fetchone()
    scoring_type = event["scoring_type"] if event else "judged"
    rows = results.aggregate_results(conn, event_id, scoring_type)
    return rows, results.leader(rows)


def _to_lead_for(rows, leader, scoring_type, line, entry_status, judge_count):
    """What this contestant needs to post on THIS ride to take over 1st
    in the aggregate standings, given already-fetched _aggregate_standings
    results -- see _announcer_to_lead below for the full reasoning.
    Judged events only; blank whenever taking the lead doesn't actually
    hinge on hitting a particular score."""
    if scoring_type != "judged" or entry_status == "scored" or leader is None:
        return ""
    own = results.find(rows, line)  # this entry line (see results.line_key)
    own_total = own["total"] if own else 0
    own_head = own["head"] if own else 0
    if own_head + 1 != leader["head"]:
        return ""
    increment = 0.5 if judge_count == 2 else 0.25
    needed_score = (leader["total"] + increment) - own_total
    return scoring.format_number(needed_score, "judged")


def _announcer_to_lead(conn, event_id, scoring_type, line, entry_status):
    """What this contestant needs to post on THIS ride to take over 1st in
    the aggregate standings -- takes over the same slot Agg Rank
    normally shows on the announcer screen, but only before a score
    exists (once scored, Agg Rank itself is the more meaningful thing
    to show). Judged (roughstock) events only: the 0.5/0.25 increment
    below is specifically the smallest possible gap between two judged
    totals under a 2-judge (summed) vs 4-judge (summed-then-halved)
    panel -- a timed event's "lead" is a faster time with no equivalent
    fixed increment, so this doesn't apply there.

    Deliberately blank (rather than a specific number) whenever taking
    the lead doesn't actually hinge on hitting a particular score: if
    this ride would leave the contestant on FEWER completed head than
    the current leader, no score changes that (more head always ranks
    above fewer, regardless of total -- see export_aggregate_leaderboard);
    if it would put them on MORE head than the leader, they move into
    1st automatically regardless of score. Only when this ride would
    leave them on the SAME head count as the leader is there an actual
    number to chase."""
    rows, leader = _aggregate_standings(conn, event_id)
    return _to_lead_for(rows, leader, scoring_type, line, entry_status, _judge_count())


def _announcer_current_contestant(conn):
    """Same shape as whos_up_page's `current` + `extra`, reusing the
    already-exported whos_up.xml for the rank/score fields rather than
    recomputing the ranking logic a third time."""
    row = conn.execute(
        """
        SELECT c.name as c_name, c.hometown as c_hometown, c.sponsor as c_sponsor,
               COALESCE(pc.name, c.partner) as c_partner, pc.hometown as c_partner_hometown,
               c.notes as c_notes,
               COALESCE(e.draw_animal, '') as e_draw_animal,
               ev.id as event_id, ev.name as event_name, ev.scoring_type,
               e.status as entry_status, e.competitor_id, e.id as entry_id, e.entry_no,
               r.name as round_name,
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

    current = None
    if row and row["guest_id"]:
        current = {
            "name": row["g_name"], "hometown": row["g_hometown"], "sponsor": row["g_sponsor"],
            "partner": "", "partner_hometown": "", "draw_animal": "", "notes": row["g_notes"],
            "event_name": "", "round_name": "",
        }
    elif row and row["c_name"]:
        # The announcer sees which entry of a double-entered contestant
        # this is ("NAME (2)"); the Who's Up lower third does not.
        label = results.entry_label(
            row["entry_no"], row["competitor_id"] in results.double_entered(conn, row["event_id"]))
        current = {
            "name": results.with_label(row["c_name"], label), "hometown": row["c_hometown"], "sponsor": row["c_sponsor"],
            "partner": row["c_partner"], "partner_hometown": row["c_partner_hometown"] or "",
            "draw_animal": row["e_draw_animal"], "notes": row["c_notes"],
            "event_name": row["event_name"], "round_name": row["round_name"],
        }

    extra = {"round_score": "", "round_rank": "", "aggregate_rank": "", "aggregate_score": "", "time_plus_penalty": "",
             "round_money": "", "total_money": ""}
    try:
        xml_path = os.path.join(get_setting("export_folder"), "whos_up.xml")
        tree = ET.parse(xml_path)
        for tag in extra:
            el = tree.find(tag)
            if el is not None and el.text:
                extra[tag] = el.text
    except (OSError, ET.ParseError):
        pass

    extra["to_lead"] = ""
    if row and row["event_id"] and current is not None and not row["guest_id"]:
        extra["to_lead"] = _announcer_to_lead(
            conn, row["event_id"], row["scoring_type"], results.entry_line(conn, row["entry_id"]), row["entry_status"]
        )
    return current, extra


def _announcer_judge_breakdown(conn):
    """Each judge's individual rider/stock marks (and any outcome flag)
    for whoever is currently up -- live, as they're submitted, exactly
    like the scorekeeper's own Current Contestant panel already shows
    via entry_judge_scores/cpPollJudges. This is a different trust
    context than the Stock/Round/Aggregate leaderboards: those are
    rankings the announcer might read out as official results, so they
    stay gated on Finalize Score (see stock_page and _announcer_stock_top).
    This is just "what's coming in right now" for a single contestant --
    the same thing the scorekeeper is already watching to decide when to
    finalize -- so the announcer sees it the instant a judge submits,
    with unsubmitted seats shown as still-waiting rather than hidden."""
    row = conn.execute(
        """
        SELECT e.id as entry_id, ev.scoring_type
        FROM whos_up w
        JOIN entries e ON w.entry_id = e.id
        JOIN rounds r ON e.round_id = r.id
        JOIN events ev ON r.event_id = ev.id
        WHERE w.id = 1
        """
    ).fetchone()
    if not row or row["scoring_type"] != "judged":
        return []

    judge_count = _judge_count()
    names = _judge_names()
    judge_rows = conn.execute(
        "SELECT judge_seat, rider_score, stock_score, outcome FROM judge_scores WHERE entry_id = ?",
        (row["entry_id"],),
    ).fetchall()
    by_seat = {jr["judge_seat"]: jr for jr in judge_rows}
    # Same red "being ignored" marking as the draw sheet: these marks
    # aren't what the official score came from (it was typed by hand).
    ignored = _judges_overridden(conn, row["entry_id"], judge_count)

    breakdown = []
    for seat in range(1, judge_count + 1):
        jr = by_seat.get(seat)
        breakdown.append({
            "judge_name": names.get(seat, f"Judge {seat}"),
            "submitted": jr is not None,
            "rider_display": scoring.format_number(jr["rider_score"], "judged") if jr and jr["rider_score"] is not None else "",
            "stock_display": scoring.format_number(jr["stock_score"], "judged") if jr and jr["stock_score"] is not None else "",
            "outcome": _judge_outcomes().get(jr["outcome"], "") if jr and jr["outcome"] else "",
            "ignored": ignored and jr is not None,
        })
    return breakdown


def _announcer_live_boards(conn):
    """The live round's leaderboard and the live event's aggregate
    leaderboard -- same queries and ranking rules as leaderboards()
    above, just capped to a top-N screen-sized slice and aware of the
    live event's name/round name for the header."""
    live_event_id = get_setting("live_event_id")
    round_board, agg_board = [], []
    live_event_name, live_round_name = "", ""

    if not live_event_id:
        return round_board, agg_board, live_event_name, live_round_name

    event = conn.execute("SELECT * FROM events WHERE id = ?", (live_event_id,)).fetchone()
    if not event:
        return round_board, agg_board, live_event_name, live_round_name
    live_event_name = event["name"]

    rounds = conn.execute(
        "SELECT * FROM rounds WHERE event_id = ? ORDER BY round_number", (live_event_id,)
    ).fetchall()
    active_round_number = get_setting("active_round_number")

    if active_round_number:
        matching_round_ids = [r["id"] for r in rounds if str(r["round_number"]) == str(active_round_number)]
        if matching_round_ids:
            live_round_name = next(
                (r["name"] for r in rounds if str(r["round_number"]) == str(active_round_number)), ""
            )
            round_board = _round_board_rows(
                conn, matching_round_ids, event["scoring_type"], event["is_team"],
                limit=ANNOUNCER_ROUND_BOARD_LIMIT,
                money_by_line=(money.round_money(conn, event, int(active_round_number))
                               if money.enabled() and str(active_round_number).isdigit() else None),
            )

    all_round_ids = [r["id"] for r in rounds]
    agg_board = _aggregate_board_rows(
        conn, all_round_ids, event["scoring_type"], event["is_team"], limit=ANNOUNCER_AGG_BOARD_LIMIT,
        money_by_line=money.average_money(conn, event) if money.enabled() else None,
    )

    return round_board, agg_board, live_event_name, live_round_name


def _announcer_stock_top(conn):
    """Top stock scores so far for the live event only (see the Live
    Event/Round controls in the topbar) -- mixing events together
    doesn't mean anything to a stock contractor or an announcer, since
    animals only ever compete against other animals within the same
    event (a bareback horse isn't ranked against a bull). Same rule as
    the Stock tab (see stock_page): an animal counts once every judge
    has marked the stock, finalized or not."""
    live_event_id = get_setting("live_event_id")
    if not live_event_id:
        return []
    event = conn.execute("SELECT scoring_type FROM events WHERE id = ?", (live_event_id,)).fetchone()
    if not event or event["scoring_type"] != "judged":
        return []  # stock scores don't apply to a timed live event

    judge_count = _judge_count()
    entries = conn.execute(
        """
        SELECT e.id as entry_id,
               COALESCE(e.draw_animal, '') as stock_name,
               c.name as rider_name, r.name as round_name
        FROM entries e
        JOIN rounds r ON e.round_id = r.id
        JOIN competitors c ON e.competitor_id = c.id
        WHERE r.event_id = ?
        """,
        (live_event_id,),
    ).fetchall()

    rows = []
    for e in entries:
        judge_rows = conn.execute(
            "SELECT judge_seat, stock_score FROM judge_scores WHERE entry_id = ?", (e["entry_id"],)
        ).fetchall()
        scores_by_seat = {jr["judge_seat"]: jr["stock_score"] for jr in judge_rows if jr["stock_score"] is not None}
        if not scores_by_seat:
            continue
        combined = scoring.combine_scores_by_seat(scores_by_seat, judge_count)
        if combined is None:
            continue  # not every judge has submitted the stock score yet
        rows.append({
            "stock_name": e["stock_name"] or "",
            "rider_name": e["rider_name"],
            "round_name": e["round_name"],
            "score": combined,
        })

    rows.sort(key=lambda r: -r["score"])
    for r in rows:
        r["display"] = scoring.format_number(r["score"])
    return rows[:ANNOUNCER_STOCK_TOP_N]


def _announcer_context():
    """Everything the announcer screen shows, in one JSON-able dict --
    the single source of truth for both the initial page render and the
    fast poll endpoint below, so the two can never drift out of sync
    with each other."""
    conn = get_conn()
    current, extra = _announcer_current_contestant(conn)
    judge_breakdown = _announcer_judge_breakdown(conn)
    round_board, agg_board, live_event_name, live_round_name = _announcer_live_boards(conn)
    stock_top = _announcer_stock_top(conn)
    conn.close()
    return {
        "current": current,
        "extra": extra,
        "judge_breakdown": judge_breakdown,
        "round_board": round_board,
        "agg_board": agg_board,
        "live_event_name": live_event_name,
        "live_round_name": live_round_name,
        "stock_top": stock_top,
    }


@app.route("/announcer")
def announcer_screen():
    return render_template(
        "announcer.html",
        data=_announcer_context(),
    )


@app.route("/announcer/data")
def announcer_data():
    """Polled by the announcer screen every ~1.5s (see announcer.html) so
    a just-entered score, a judge's mark landing, or Who's Up changing
    shows up almost immediately -- no full page reload, which is what
    made the old version feel laggy (up to 8s behind, and a visible
    flicker/scroll-reset on every refresh)."""
    return jsonify(_announcer_context())


# ---------- Import from RodeoCanada-style HTML ----------
IMPORT_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "import_cache")
os.makedirs(IMPORT_CACHE_DIR, exist_ok=True)


def _get_or_create_event(conn, name, scoring_type):
    row = conn.execute("SELECT * FROM events WHERE UPPER(name) = UPPER(?)", (name,)).fetchone()
    if row:
        return row["id"]
    next_pos = conn.execute("SELECT COALESCE(MAX(position), -1) + 1 as n FROM events").fetchone()["n"]
    is_team = 1 if importer.guess_is_team_event(name) else 0
    cur = conn.execute(
        "INSERT INTO events (name, scoring_type, is_team, position) VALUES (?, ?, ?, ?)",
        (name, scoring_type, is_team, next_pos),
    )
    return cur.lastrowid


def _get_or_create_round(conn, event_id, name, round_number=None):
    row = conn.execute(
        "SELECT * FROM rounds WHERE event_id = ? AND UPPER(name) = UPPER(?)", (event_id, name)
    ).fetchone()
    if row:
        if round_number is not None:
            conn.execute("UPDATE rounds SET round_number = ? WHERE id = ?", (round_number, row["id"]))
        return row["id"]
    if round_number is None:
        round_number = conn.execute(
            "SELECT COALESCE(MAX(round_number), 0) + 1 as n FROM rounds WHERE event_id = ?", (event_id,)
        ).fetchone()["n"]
    cur = conn.execute(
        "INSERT INTO rounds (event_id, name, round_number) VALUES (?, ?, ?)",
        (event_id, name, round_number),
    )
    return cur.lastrowid


def _get_or_create_competitor(conn, name, hometown="", partner="", draw_animal=""):
    # A blank name (a re-ride reserve stock row imported with nobody
    # drawn onto it yet -- see importer.py) must never be deduplicated
    # against another blank-name competitor. Each one is a genuinely
    # distinct placeholder slot that'll get its own rider's name filled
    # in later; matching them by name would collapse every one of them
    # into a single shared record, which would silently drop every RR
    # row after the first in the same round (it'd already read as
    # "already drawn into this round" below and get skipped).
    if name.strip():
        row = conn.execute("SELECT * FROM competitors WHERE UPPER(name) = UPPER(?)", (name,)).fetchone()
        if row:
            # Fill in any blank fields we now have better data for; never overwrite
            # something the user already has on file.
            updates, params = [], []
            if hometown and not row["hometown"]:
                updates.append("hometown = ?"); params.append(hometown)
            if partner and not row["partner"]:
                updates.append("partner = ?"); params.append(partner)
            if draw_animal and not row["draw_animal"]:
                updates.append("draw_animal = ?"); params.append(draw_animal)
            if updates:
                params.append(row["id"])
                conn.execute(f"UPDATE competitors SET {', '.join(updates)} WHERE id = ?", params)
            return row["id"]
    cur = conn.execute(
        "INSERT INTO competitors (name, hometown, partner, draw_animal) VALUES (?, ?, ?, ?)",
        (name, hometown, partner, draw_animal),
    )
    return cur.lastrowid


@app.route("/import", methods=["GET"])
def import_page():
    return render_template("import.html")


def _import_ext(filename):
    return os.path.splitext(filename or "")[1].lower()


@app.route("/import/preview", methods=["POST"])
def import_preview():
    uploaded = request.files.get("draw_file")
    pasted_html = request.form.get("html_paste", "").strip()

    if uploaded and uploaded.filename:
        ext = _import_ext(uploaded.filename)
        file_bytes = uploaded.read()
        if ext in (".xlsx", ".xls"):
            result = importer.parse_xlsx_draw_sheet(file_bytes)
        elif ext == ".pdf":
            result = importer.parse_pdf_draw_sheet(file_bytes)
        elif ext in (".html", ".htm"):
            result = importer.parse_rodeocanada_html(file_bytes.decode("utf-8", errors="replace"))
        else:
            flash("Unsupported file type. Please upload an HTML, Excel (.xlsx), or PDF draw sheet.")
            return redirect(url_for("import_page"))
    elif pasted_html:
        result = importer.parse_rodeocanada_html(pasted_html)
    else:
        flash("Please upload a draw sheet file (HTML, Excel, or PDF) or paste HTML content.")
        return redirect(url_for("import_page"))

    if not result["events"]:
        # A real reason (e.g. an unsupported format) beats the generic
        # message; "skipped a row" notes only mean nothing looked like a
        # draw, so they'd just be confusing on their own.
        reasons = [w for w in result["warnings"] if not w.startswith("Skipped a row")]
        if reasons:
            flash(reasons[0])
        else:
            flash("No events could be found in that file. It needs to be a draw: event and round headings "
                  "with contestants listed under them.")
        return redirect(url_for("import_page"))

    token = uuid.uuid4().hex
    with open(os.path.join(IMPORT_CACHE_DIR, f"{token}.json"), "w") as f:
        json.dump(result, f)

    # Preview what round number "auto" would pick for each round, assuming
    # every round is left on auto (sequential per event, continuing from
    # that event's existing highest round number if it already exists).
    conn = get_conn()
    auto_round_numbers = {}
    for ei, ev in enumerate(result["events"]):
        existing = conn.execute("SELECT id FROM events WHERE UPPER(name) = UPPER(?)", (ev["name"],)).fetchone()
        running_max = 0
        if existing:
            row = conn.execute(
                "SELECT COALESCE(MAX(round_number), 0) as n FROM rounds WHERE event_id = ?",
                (existing["id"],),
            ).fetchone()
            running_max = row["n"]
        for ri in range(len(ev["rounds"])):
            # A sheet that numbers its performances (see
            # importer.parse_draw_table) keeps those numbers, gaps and all.
            given = ev["rounds"][ri].get("round_number")
            running_max = given if given else running_max + 1
            auto_round_numbers[f"{ei}:{ri}"] = running_max
    conn.close()

    # Sensible per-position defaults for the "rename across all events"
    # bulk tool below -- most rodeos use the same round names everywhere
    # (Slack, Round 1, Round 2, Short Go, etc.), so pre-filling with
    # whichever event has the most rounds gives a name to suggest at
    # every position, ready to apply with one click if it's already
    # right, or tweak first if not.
    max_rounds = max((len(ev["rounds"]) for ev in result["events"]), default=0)
    bulk_round_defaults = []
    if result["events"]:
        fullest_event = max(result["events"], key=lambda ev: len(ev["rounds"]))
        bulk_round_defaults = [r["name"] for r in fullest_event["rounds"]]

    # For a draw that doesn't say which event it is (see
    # importer.parse_day_sheet): your events first, then the usual ones.
    conn = get_conn()
    existing_names = [r["name"] for r in conn.execute("SELECT name FROM events ORDER BY name")]
    conn.close()
    common = ["Bareback Riding", "Saddle Bronc Riding", "Bull Riding", "Tie-Down Roping", "Steer Wrestling",
              "Team Roping", "Barrel Racing", "Breakaway Roping"]
    event_name_choices = existing_names + [n for n in common if n.upper() not in {e.upper() for e in existing_names}]

    return render_template(
        "import_preview.html",
        event_name_choices=event_name_choices,
        token=token,
        result=result,
        auto_round_numbers=auto_round_numbers,
        max_rounds=max_rounds,
        bulk_round_defaults=bulk_round_defaults,
    )


@app.route("/import/review", methods=["POST"])
def import_review():
    """Second step: takes the round selection/renaming from the preview
    screen and flattens every entry in every selected round into one
    editable list, so the scorekeeper can correct anything the importer
    got wrong (a name OCR misread, a hometown missing its comma, etc.)
    before anything actually lands in the database. Stages the result
    under its own cache token -- separate from the raw-parse token --
    since this is now the "ready to write, pending edits" version."""
    token = request.form.get("token", "")
    cache_path = os.path.join(IMPORT_CACHE_DIR, f"{token}.json")
    if not os.path.exists(cache_path):
        flash("That import preview has expired. Please upload the file again.")
        return redirect(url_for("import_page"))

    with open(cache_path) as f:
        result = json.load(f)

    selected_round_keys = set(request.form.getlist("round_key"))  # "eventIdx:roundIdx"

    # A draw that doesn't name its event: use what the scorekeeper typed.
    for ei, ev in enumerate(result["events"]):
        if ev.get("ask_event"):
            typed = " ".join(request.form.get(f"event_name__{ei}", "").split())
            if not typed:
                flash("Pick or type which event this draw is for.")
                return redirect(url_for("import_page"))
            conn = get_conn()
            match = conn.execute("SELECT name, scoring_type FROM events WHERE UPPER(name) = UPPER(?)",
                                 (typed,)).fetchone()
            conn.close()
            if not match and typed == typed.lower():
                typed = typed.title()           # "bull riding" -> "Bull Riding"
            ev["name"] = match["name"] if match else typed
            ev["scoring_type"] = match["scoring_type"] if match else importer._guess_scoring_type(typed)

    staged_rounds = []
    for ei, ev in enumerate(result["events"]):
        for ri, rnd in enumerate(ev["rounds"]):
            key = f"{ei}:{ri}"
            if key not in selected_round_keys:
                continue
            override_name = request.form.get(f"round_name__{key}", "").strip() or rnd["name"]
            round_number_raw = request.form.get(f"round_number__{key}", "").strip()
            round_number = int(round_number_raw) if round_number_raw.isdigit() else rnd.get("round_number")
            staged_rounds.append({
                "event_name": ev["name"],
                "scoring_type": ev["scoring_type"],
                "is_team": importer.guess_is_team_event(ev["name"]),
                "round_name": override_name,
                "round_number": round_number,
                "entries": rnd["entries"],
            })

    if not staged_rounds:
        flash("No rounds were selected to import.")
        return redirect(url_for("import_page"))

    review_token = uuid.uuid4().hex
    review_cache_path = os.path.join(IMPORT_CACHE_DIR, f"{review_token}_review.json")
    with open(review_cache_path, "w") as f:
        json.dump({"rounds": staged_rounds}, f)
    os.remove(cache_path)

    return render_template("import_review.html", token=review_token, rounds=staged_rounds)


@app.route("/import/finalize", methods=["POST"])
def import_finalize():
    """Final step: writes the staged rounds/entries to the database,
    applying whatever corrections were made on the review screen (edited
    entry_* fields override the originally-parsed values)."""
    token = request.form.get("token", "")
    cache_path = os.path.join(IMPORT_CACHE_DIR, f"{token}_review.json")
    if not os.path.exists(cache_path):
        flash("That import review has expired. Please upload the file again.")
        return redirect(url_for("import_page"))

    with open(cache_path) as f:
        staged = json.load(f)

    conn = get_conn()
    competitors_created = 0
    entries_created = 0
    gi = 0  # global entry index, matches the numbering used to render import_review.html

    for rnd in staged["rounds"]:
        event_id = _get_or_create_event(conn, rnd["event_name"], rnd["scoring_type"])
        round_id = _get_or_create_round(conn, event_id, rnd["round_name"], rnd["round_number"])

        event_is_team = bool(conn.execute("SELECT is_team FROM events WHERE id = ?", (event_id,)).fetchone()["is_team"])
        # Double entries: the same contestant (or, for team events, the
        # same header/heeler pair) can appear more than once in a draw.
        # Count how many times each is already in this round, so importing
        # the same draw twice still doesn't duplicate anyone, while a
        # second appearance in the file becomes their second entry.
        already_in_round = {}
        for r in conn.execute("SELECT competitor_id, partner_id FROM entries WHERE round_id = ?", (round_id,)):
            k = (r["competitor_id"], r["partner_id"] if event_is_team else None)
            already_in_round[k] = already_in_round.get(k, 0) + 1
        seen_in_file = {}
        # Rounds can be merged (e.g. multiple source performances renamed
        # to the same "Round 1"), so draw_order must be a fresh running
        # sequence for this destination round, not just the original
        # per-performance draw number -- otherwise merged rounds would
        # collide on duplicate draw_order values and interleave oddly.
        next_draw_order = conn.execute(
            "SELECT COALESCE(MAX(draw_order), 0) + 1 as n FROM entries WHERE round_id = ?", (round_id,)
        ).fetchone()["n"]

        # First pass: resolve each row's corrected field values and
        # whether it was checked for removal on the review screen,
        # without touching the database yet. Draw numbers get
        # renumbered below based on the surviving (non-removed) rows
        # only, so removing one closes the gap instead of leaving it --
        # e.g. removing draw #5 shifts #6 down to #5, #7 to #6, and so
        # on, rather than importing 1,2,3,4,6,7,....
        resolved_entries = []
        for entry in rnd["entries"]:
            removed = bool(request.form.get(f"entry_delete__{gi}"))
            name = importer.format_name(request.form.get(f"entry_name__{gi}", entry["name"]))
            hometown = importer.fix_hometown(request.form.get(f"entry_hometown__{gi}", entry.get("hometown", "")))
            draw_animal = importer.format_draw_animal(
                request.form.get(f"entry_draw_animal__{gi}", entry.get("draw_animal", ""))
            )
            partner = importer.format_name(request.form.get(f"entry_partner__{gi}", entry.get("partner", "")))
            partner_hometown = importer.fix_hometown(
                request.form.get(f"entry_partner_hometown__{gi}", entry.get("partner_hometown", ""))
            )
            gi += 1
            if removed:
                continue
            resolved_entries.append({
                "name": name,
                "hometown": hometown,
                "draw_animal": draw_animal,
                "partner": partner,
                "partner_hometown": partner_hometown,
                # Whether this row was genuinely part of the numbered
                # draw to begin with -- RR/reserve rows (no draw number
                # in the source file) stay blank no matter how many
                # numbered rows around them get removed; they were never
                # part of that sequence.
                "had_draw_number": entry["draw_number"] is not None,
                # Re-ride stock ("RR" rows): flagged by the importer, or
                # any un-numbered row that came in with nobody on it.
                "reserve": bool(entry.get("reserve")) or (entry["draw_number"] is None and not name),
            })

        next_number = 1
        for e in resolved_entries:
            if e["had_draw_number"]:
                e["draw_number"] = next_number
                next_number += 1
            else:
                e["draw_number"] = None

        for e in resolved_entries:
            name = e["name"]
            hometown = e["hometown"]
            draw_animal = e["draw_animal"]
            partner = e["partner"]
            partner_id = None

            before = conn.execute("SELECT COUNT(*) as n FROM competitors").fetchone()["n"]
            competitor_id = _get_or_create_competitor(conn, name, hometown, partner, draw_animal)
            after = conn.execute("SELECT COUNT(*) as n FROM competitors").fetchone()["n"]
            competitors_created += (after - before)

            if partner:
                before = conn.execute("SELECT COUNT(*) as n FROM competitors").fetchone()["n"]
                partner_id = _get_or_create_competitor(
                    conn, partner, e["partner_hometown"], name,
                )
                after = conn.execute("SELECT COUNT(*) as n FROM competitors").fetchone()["n"]
                competitors_created += (after - before)
                # Link header <-> heeler by ID (not just by name text) so
                # hometown etc. can be looked up reliably for exports.
                conn.execute(
                    "UPDATE competitors SET partner_id = ? WHERE id = ? AND (partner_id IS NULL OR partner_id != ?)",
                    (partner_id, competitor_id, partner_id),
                )
                conn.execute(
                    "UPDATE competitors SET partner_id = ? WHERE id = ? AND (partner_id IS NULL OR partner_id != ?)",
                    (competitor_id, partner_id, competitor_id),
                )

            k = (competitor_id, partner_id if event_is_team else None)
            seen_in_file[k] = seen_in_file.get(k, 0) + 1
            if seen_in_file[k] <= already_in_round.get(k, 0):
                continue  # already drawn into this round, don't duplicate

            if event_is_team:
                # The same pair keeps its entry number from earlier rounds;
                # a header's other team gets the next one.
                prior = conn.execute(
                    """SELECT e.entry_no FROM entries e JOIN rounds r ON r.id = e.round_id
                       WHERE r.event_id = ? AND e.competitor_id = ? AND e.partner_id IS ? LIMIT 1""",
                    (event_id, competitor_id, partner_id)).fetchone()
                entry_no = prior["entry_no"] if prior else None
            else:
                entry_no = None
            if entry_no is None:
                entry_no = _free_entry_no(conn, round_id, competitor_id)
            conn.execute(
                "INSERT INTO entries (round_id, competitor_id, draw_order, draw_number, draw_animal, status, "
                "entry_no, partner_id, is_reserve) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                (round_id, competitor_id, next_draw_order, e["draw_number"], draw_animal, entry_no,
                 partner_id if event_is_team else None, 1 if e["reserve"] else 0),
            )
            next_draw_order += 1
            entries_created += 1

    conn.commit()
    conn.close()
    os.remove(cache_path)
    xml_export.export_all()

    flash(f"Imported {entries_created} draw entries ({competitors_created} new competitors added).")
    return redirect(url_for("index"))


# ---------- Money: paytables and each event's payouts ----------
# See money.py for how money is worked out and Phase1_Money_Design.md for
# the decisions behind it. A paytable is a named, reusable list of places
# (fixed dollars, or percentages of a purse); each event then picks a
# paytable per round number (so a short go can pay differently) and one
# for the average.

MAX_PAY_PLACES = 20


def _round_labels(conn, event_id):
    """[(round_number, "Round 1", "Perf #1, Slack #7")] for an event --
    the performances sharing each round number, for clear labels."""
    groups = {}
    for r in conn.execute(
        "SELECT round_number, name FROM rounds WHERE event_id = ? ORDER BY round_number, id", (event_id,)
    ):
        groups.setdefault(r["round_number"], []).append(r["name"])
    return [(n, f"Round {n}", ", ".join(names)) for n, names in sorted(groups.items())]


def _payout_label(round_number):
    return "Average" if round_number == money.AVERAGE else f"Round {round_number}"


def _paytable_summary(table, purse=None):
    """'4 places: $1,200 · $900 · $600 · $300' (fixed), or with a purse,
    the dollars; without one, the percentages."""
    if not table or not table["values"]:
        return ""
    n = len(table["values"])
    if table["kind"] == "percent" and not purse:
        parts = [f"{v:g}%" for v in table["values"]]
    else:
        parts = [money.format_money(a) for a in money.amounts(table, purse)]
    return f"{n} place{'s' if n != 1 else ''}: " + " · ".join(parts)


def _all_paytables(conn):
    usage = money.paytable_usage(conn)
    out = []
    for r in conn.execute("SELECT id FROM paytables ORDER BY name COLLATE NOCASE"):
        t = money.paytable(conn, r["id"])
        total = sum(t["values"])
        uses = usage.get(t["id"], [])
        by_event = {}
        for event_id, event_name, rn in uses:
            by_event.setdefault((event_id, event_name), []).append(_payout_label(rn))
        t.update({
            "summary": _paytable_summary(t),
            "total": total,
            "total_label": (f"{total:g}%" if t["kind"] == "percent" else money.format_money(total)),
            "percent_ok": t["kind"] != "percent" or abs(total - 100) < 0.001,
            "used_by": [{"event_id": e[0], "event_name": e[1], "where": ", ".join(w)} for e, w in by_event.items()],
        })
        out.append(t)
    return out


@app.route("/paytables")
def paytables_page():
    conn = get_conn()
    tables = _all_paytables(conn)
    edit_id = request.args.get("edit", type=int)
    editing = next((t for t in tables if t["id"] == edit_id), None)
    conn.close()
    return render_template(
        "paytables.html", tables=tables, editing=editing,
        creating=request.args.get("new") == "1", max_places=MAX_PAY_PLACES,
    )


@app.route("/paytables/add_standard", methods=["POST"])
def add_standard_paytables():
    """Adds the rulebook's standard % splits (see money.standard_paytables)."""
    conn = get_conn()
    added = money.add_standard_paytables(conn)
    conn.close()
    book = money.rulebook_label()
    if added:
        flash(f"Added {added} standard {book} paytable{'s' if added != 1 else ''}. Each one is a % of the purse you "
              "enter on the event's Money page.", "success")
    else:
        flash(f"The standard {book} paytables are already here.", "success")
    return redirect(url_for("paytables_page"))


@app.route("/paytables/save", methods=["POST"])
def save_paytable():
    pid = request.form.get("id", type=int)
    name = request.form.get("name", "").strip()
    kind = request.form.get("kind", "fixed")
    if kind not in ("fixed", "percent"):
        kind = "fixed"
    values = []
    for i in range(1, MAX_PAY_PLACES + 1):
        raw = request.form.get(f"place_{i}", "").strip().replace("$", "").replace(",", "").replace("%", "")
        if raw == "":
            values.append(None)
            continue
        try:
            values.append(float(raw))
        except ValueError:
            flash(f"Place {i}: \"{request.form.get(f'place_{i}')}\" isn't a number.")
            return redirect(url_for("paytables_page", edit=pid) if pid else url_for("paytables_page", new=1))
    while values and values[-1] is None:
        values.pop()
    values = [v or 0.0 for v in values]
    back = url_for("paytables_page", edit=pid) if pid else url_for("paytables_page", new=1)
    if not name:
        flash("Give the paytable a name, e.g. \"Bareback Round\" or \"Short Go 40/30/20/10\".")
        return redirect(back)
    if not values or not any(v > 0 for v in values):
        flash("Enter at least one paying place.")
        return redirect(back)
    conn = get_conn()
    clash = conn.execute(
        "SELECT id FROM paytables WHERE name = ? COLLATE NOCASE AND id != ?", (name, pid or 0)
    ).fetchone()
    if clash:
        conn.close()
        flash(f"There's already a paytable called \"{name}\". Pick a different name so they're easy to tell apart.")
        return redirect(back)
    if pid:
        conn.execute("UPDATE paytables SET name = ?, kind = ? WHERE id = ?", (name, kind, pid))
        conn.execute("DELETE FROM paytable_places WHERE paytable_id = ?", (pid,))
    else:
        pid = conn.execute("INSERT INTO paytables (name, kind) VALUES (?, ?)", (name, kind)).lastrowid
    for i, v in enumerate(values, start=1):
        conn.execute("INSERT INTO paytable_places (paytable_id, place, value) VALUES (?, ?, ?)", (pid, i, v))
    conn.commit()
    conn.close()
    xml_export.export_all()
    flash(f"Saved paytable \"{name}\".", "success")
    return redirect(url_for("paytables_page"))


@app.route("/paytables/<int:pid>/duplicate", methods=["POST"])
def duplicate_paytable(pid):
    conn = get_conn()
    t = money.paytable(conn, pid)
    if not t:
        conn.close()
        return redirect(url_for("paytables_page"))
    base = f"{t['name']} (copy)"
    name, n = base, 2
    while conn.execute("SELECT 1 FROM paytables WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
        name, n = f"{t['name']} (copy {n})", n + 1
    new_id = conn.execute("INSERT INTO paytables (name, kind) VALUES (?, ?)", (name, t["kind"])).lastrowid
    for i, v in enumerate(t["values"], start=1):
        conn.execute("INSERT INTO paytable_places VALUES (?, ?, ?)", (new_id, i, v))
    conn.commit()
    conn.close()
    flash(f"Made a copy called \"{name}\" -- rename it and adjust the places.", "success")
    return redirect(url_for("paytables_page", edit=new_id))


@app.route("/paytables/<int:pid>/delete", methods=["POST"])
def delete_paytable(pid):
    conn = get_conn()
    t = money.paytable(conn, pid)
    uses = money.paytable_usage(conn).get(pid, [])
    if t and uses:
        where = "; ".join(f"{e_name} {_payout_label(rn)}" for _, e_name, rn in uses)
        conn.close()
        flash(f"\"{t['name']}\" is still used by {where}. Choose a different paytable there first, then delete it.")
        return redirect(url_for("paytables_page"))
    conn.execute("DELETE FROM paytable_places WHERE paytable_id = ?", (pid,))
    conn.execute("DELETE FROM paytables WHERE id = ?", (pid,))
    conn.commit()
    conn.close()
    if t:
        flash(f"Deleted paytable \"{t['name']}\".", "success")
    return redirect(url_for("paytables_page"))


@app.template_filter("purse_value")
def _purse_value(v):
    """A purse for an input box: 12000, 4857.14 (never 1.2e+06)."""
    if v is None or v == "":
        return ""
    text = f"{float(v):.2f}"
    return text[:-3] if text.endswith(".00") else text


def _parse_money(raw):
    raw = (raw or "").strip().replace("$", "").replace(",", "")
    if raw == "":
        return None
    return float(raw)


@app.route("/events/<int:eid>/money", methods=["GET", "POST"])
def event_money_page(eid):
    conn = get_conn()
    event = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
    if not event:
        conn.close()
        return redirect(url_for("events"))
    labels = _round_labels(conn, eid)
    numbers = [n for n, _, _ in labels]

    if request.method == "POST" and request.form.get("action") == "payouts":
        try:
            for n in numbers + [money.AVERAGE]:
                pid = request.form.get(f"paytable_{n}", type=int)
                purse = _parse_money(request.form.get(f"purse_{n}"))
                conn.execute("DELETE FROM event_payouts WHERE event_id = ? AND round_number = ?", (eid, n))
                if pid:
                    conn.execute(
                        "INSERT INTO event_payouts (event_id, round_number, paytable_id, purse) VALUES (?, ?, ?, ?)",
                        (eid, n, pid, purse),
                    )
            winning = _parse_money(request.form.get("winning_purse"))
        except ValueError:
            conn.rollback()
            conn.close()
            flash("A purse has to be a dollar amount, e.g. 4000 or $4,000.")
            return redirect(url_for("event_money_page", eid=eid))
        conn.execute("UPDATE events SET purse_split = ?, winning_purse = ? WHERE id = ?",
                     (1 if request.form.get("purse_split") else 0, winning, eid))
        pays = request.form.get("average_pays", "")
        if pays == "live":
            conn.execute("UPDATE events SET average_pays_live = 1, average_pays_after = NULL WHERE id = ?", (eid,))
        elif pays.startswith("after_") and pays[6:].isdigit():
            conn.execute("UPDATE events SET average_pays_live = 0, average_pays_after = ? WHERE id = ?",
                         (int(pays[6:]), eid))
        else:
            conn.execute("UPDATE events SET average_pays_live = 0, average_pays_after = NULL WHERE id = ?", (eid,))
        conn.execute("UPDATE events SET all_around = ? WHERE id = ?", (1 if request.form.get("all_around") else 0, eid))
        sg = request.form.get("short_go_round", type=int)
        conn.execute("UPDATE events SET short_go_round = ?, short_go_moves = ? WHERE id = ?",
                     (sg if sg in numbers else None, 1 if request.form.get("short_go_moves") else 0, eid))
        conn.commit()
        conn.close()
        xml_export.export_all()
        flash("Saved what this event pays.", "success")
        return redirect(url_for("event_money_page", eid=eid))

    if request.method == "POST" and request.form.get("action") == "starting":
        try:
            for key, raw in request.form.items():
                if not key.startswith("start_"):
                    continue
                cid = int(key[6:])
                amount = _parse_money(raw)
                conn.execute("DELETE FROM starting_earnings WHERE event_id = ? AND competitor_id = ?", (eid, cid))
                if amount:
                    conn.execute(
                        "INSERT INTO starting_earnings (event_id, competitor_id, amount) VALUES (?, ?, ?)",
                        (eid, cid, amount),
                    )
        except ValueError:
            conn.rollback()
            conn.close()
            flash("Starting earnings have to be dollar amounts, e.g. 12500 or $12,500.")
            return redirect(url_for("event_money_page", eid=eid) + "#starting")
        conn.commit()
        conn.close()
        xml_export.export_all()
        flash("Saved starting earnings.", "success")
        return redirect(url_for("event_money_page", eid=eid) + "#starting")

    tables = _all_paytables(conn)
    tables_by_id = {t["id"]: t for t in tables}
    assigned = {r["round_number"]: r for r in conn.execute(
        "SELECT round_number, paytable_id, purse FROM event_payouts WHERE event_id = ?", (eid,))}
    rows = []
    for n, label, perfs in labels:
        st = money.round_status(conn, eid, n)
        a = assigned.get(n)
        rows.append({
            "number": n, "label": label, "perfs": perfs,
            "paytable_id": a["paytable_id"] if a else None,
            "purse": a["purse"] if a and a["purse"] is not None else "",
            "status": st,
        })
    a = assigned.get(money.AVERAGE)
    counts_all_around = money.counts_for_all_around(event)
    counts_all_around_guess = event["all_around"] is None
    plan = money.average_plan(conn, event)
    average = {
        "paytable_id": a["paytable_id"] if a else None,
        "purse": a["purse"] if a and a["purse"] is not None else "",
        "live": bool(event["average_pays_live"]),
        "after": event["average_pays_after"],
        "plan": plan,
        # Which "Average pays" option is selected: "live", "after_N", or
        # "" for after the last round (also the fallback if a chosen
        # round no longer exists).
        "choice": ("live" if event["average_pays_live"]
                   else f"after_{event['average_pays_after']}"
                   if event["average_pays_after"] in numbers[:-1] else ""),
    }
    m = money.event_money(conn, event)
    short_go = money.short_go_transfer(conn, event)
    split = money.purse_plan(conn, event)
    # Purses that come from the split (only % paytables use them).
    split_purses = {n: p for n, p in split["purses"].items()
                    if (assigned.get(n) and tables_by_id.get(assigned[n]["paytable_id"], {}).get("kind") == "percent")}
    small_field = money.small_field(conn, event)
    entered = money.entered_count(conn, event)
    all_events = conn.execute("SELECT id, name FROM events ORDER BY position, created_at").fetchall()
    conn.close()
    return render_template(
        "event_money.html", small_field=small_field, entered=entered, event=event, all_events=all_events, rows=rows, average=average,
        tables=tables, tables_json={t["id"]: {"name": t["name"], "kind": t["kind"], "values": t["values"]} for t in tables},
        people=m["people"], round_numbers=m["round_numbers"], money_on=money.enabled(),
        format_money=money.format_money, last_round=numbers[-1] if numbers else None,
        counts_all_around=counts_all_around, counts_all_around_guess=counts_all_around_guess,
        short_go=short_go, short_go_round=event["short_go_round"], short_go_moves=bool(event["short_go_moves"]),
        split=split, split_purses=split_purses, purse_split=bool(event["purse_split"]),
        winning_purse=event["winning_purse"],
        label_for={n: label for n, label, _ in labels},
    )


@app.route("/all-around")
def all_around_page():
    """The rodeo all-around (CPRA III.A.20): most money won at this rodeo by
    someone who competed in two or more counting events. See money.all_around."""
    conn = get_conn()
    aa = money.all_around(conn) if money.enabled() else {"events": [], "rows": []}
    all_events = conn.execute("SELECT * FROM events ORDER BY id").fetchall()
    conn.close()
    counting = [e for e in all_events if money.counts_for_all_around(e)]
    not_counting = [e for e in all_events if not money.counts_for_all_around(e)]
    for r in aa["rows"]:
        r["by_event_map"] = {eid: amt for eid, _, amt in r["by_event"]}
    return render_template(
        "all_around.html", rows=aa["rows"], counting=counting, not_counting=not_counting,
        money_on=money.enabled(), format_money=money.format_money, min_events=money.ALL_AROUND_MIN_EVENTS,
    )


# ---------- Settings ----------
@app.route("/settings", methods=["GET", "POST"])
def settings():
    if request.method == "POST":
        set_setting("rodeo_name", request.form["rodeo_name"].strip())
        set_setting("export_folder", request.form["export_folder"].strip())
        limit = request.form.get("names_field_limit", "10").strip()
        if limit == "" or limit.isdigit():
            set_setting("names_field_limit", limit)
        judge_count = request.form.get("judge_count", "2").strip()
        if judge_count in ("2", "4"):
            set_setting("judge_count", judge_count)
        for seat in range(1, 5):
            set_setting(f"judge_name_{seat}", request.form.get(f"judge_name_{seat}", "").strip())

        set_setting("enable_video_review", "1" if request.form.get("enable_video_review") else "")
        set_setting("money_enabled", "1" if request.form.get("money_enabled") else "")
        set_setting("money_split_unclaimed", "1" if request.form.get("money_split_unclaimed") else "0")
        if request.form.get("money_rulebook") in money.RULEBOOKS:
            set_setting("money_rulebook", request.form["money_rulebook"])

        color_preset = request.form.get("color_preset", "").strip()
        if color_preset in THEME_PRESETS:
            set_setting("color_preset", color_preset)

        pin = request.form.get("judgedesk_admin_pin", "").strip()
        if pin.isdigit() and len(pin) == 4:
            set_setting("judgedesk_admin_pin", pin)
        elif pin:
            flash("The JudgeDesk admin PIN needs to be 4 digits, so it wasn't changed.")

        # Kept in the library (it outlives this rodeo), see library.season_start.
        season = request.form.get("season_start")
        if season is not None:
            try:
                if season.strip():
                    datetime.date.fromisoformat(season.strip())
                lib = library.get_conn()
                library.set_meta(lib, "season_start", season.strip())
                lib.commit()
                lib.close()
            except ValueError:
                flash("The season start isn't a date, so it wasn't changed.")

        xml_export.export_all()
        return redirect(url_for("settings"))
    return render_template(
        "settings.html",
        rodeo_name=get_setting("rodeo_name"),
        export_folder=get_setting("export_folder"),
        names_field_limit=get_setting("names_field_limit", "10"),
        judge_count=get_setting("judge_count", "2"),
        judge_names_raw={seat: get_setting(f"judge_name_{seat}", "") for seat in range(1, 5)},
        judge_url=_judge_url(),
        judge_qr_svg=_judge_qr_svg(),
        theme_presets=THEME_PRESETS,
        current_version=updater.get_current_version(),
        season_start=_library_season(),
        judgedesk_admin_pin=(get_setting("judgedesk_admin_pin", "") or "").strip() or judgedesk_server.DEFAULT_ADMIN_PIN,
        judgedesk_url=_judgedesk_url(),
        app_port=APP_PORT,
    )


def _library_season():
    try:
        lib = library.get_conn()
        value = library.season_start(lib)
        lib.close()
        return value
    except sqlite3.Error:
        return ""


@app.route("/export-now", methods=["POST"])
def export_now():
    xml_export.export_all()
    return redirect(request.referrer or url_for("index"))


# ---------- New rodeo vs. continue a saved one ----------
def _saved_rodeo_files():
    """Every .db file in SAVED_RODEOS_DIR, newest first, with a
    human-readable label derived from the filename (which already
    encodes the rodeo name + timestamp -- see _backup_filename) and the
    file's actual last-modified time for a second point of reference."""
    files = []
    for fname in os.listdir(SAVED_RODEOS_DIR):
        if not fname.lower().endswith(".db"):
            continue
        full_path = os.path.join(SAVED_RODEOS_DIR, fname)
        label = re.sub(r"_backup_[\d-]+_\d+$", "", fname[:-3]).replace("_", " ").strip() or fname
        files.append({
            "filename": fname,
            "label": label,
            "modified": datetime.datetime.fromtimestamp(os.path.getmtime(full_path)).strftime("%b %d, %Y %I:%M %p"),
            "mtime": os.path.getmtime(full_path),
        })
    files.sort(key=lambda f: f["mtime"], reverse=True)
    return files


def _archive_current_rodeo_if_any():
    """Saves a copy of whatever's currently live into SAVED_RODEOS_DIR
    before it gets wiped or replaced, named from its OWN rodeo name (see
    _backup_filename) -- so starting a new rodeo, or switching to a
    different saved one, never silently loses whatever was live before,
    even if the scorekeeper never thought to export it manually. Skips
    archiving an install that's never actually been used yet (no events
    and no competitors at all), so a brand-new install doesn't leave a
    pointless empty placeholder cluttering the "Continue a Rodeo" list."""
    conn = get_conn()
    has_events = conn.execute("SELECT 1 FROM events LIMIT 1").fetchone() is not None
    has_competitors = conn.execute("SELECT 1 FROM competitors LIMIT 1").fetchone() is not None
    conn.close()
    if not has_events and not has_competitors:
        return None
    if not os.path.exists(database.DB_PATH):
        return None

    dest_path = os.path.join(SAVED_RODEOS_DIR, _backup_filename())
    try:
        src = sqlite3.connect(database.DB_PATH)
        dst = sqlite3.connect(dest_path)
        src.backup(dst)
        src.close()
        dst.close()
    except Exception:
        return None
    return dest_path


# Deleted saved rodeos go here first and are kept DELETED_KEEP_DAYS days
# (Recover puts one back); each is renamed "<deleted time>__<original
# name>" so the original name and the deletion time both survive.
DELETED_RODEOS_DIR = os.path.join(SAVED_RODEOS_DIR, "deleted")
DELETED_KEEP_DAYS = 30
_DELETED_STAMP = "%Y%m%d-%H%M%S"


def _deleted_rodeo_files(purge=True):
    """Deleted saved rodeos, newest first: [{filename, label, deleted,
    days_left}]. With purge, anything older than DELETED_KEEP_DAYS is
    removed for good first."""
    if not os.path.isdir(DELETED_RODEOS_DIR):
        return []
    now = datetime.datetime.now()
    out = []
    for fname in os.listdir(DELETED_RODEOS_DIR):
        stamp, sep, original = fname.partition("__")
        if not sep or not original.lower().endswith(".db"):
            continue
        try:
            when = datetime.datetime.strptime(stamp, _DELETED_STAMP)
        except ValueError:
            continue
        age = (now - when).days
        if purge and age >= DELETED_KEEP_DAYS:
            try:
                os.remove(os.path.join(DELETED_RODEOS_DIR, fname))
            except OSError:
                pass
            continue
        label = re.sub(r"_backup_[\d-]+_\d+$", "", original[:-3]).replace("_", " ").strip() or original
        out.append({"filename": fname, "label": label, "deleted": when.strftime("%b %d, %Y %I:%M %p"),
                    "days_left": max(DELETED_KEEP_DAYS - age, 1), "when": when})
    out.sort(key=lambda f: f["when"], reverse=True)
    return out


@app.route("/start")
def start_page():
    return render_template("start_rodeo.html", saved_rodeos=_saved_rodeo_files(),
                           deleted_rodeos=_deleted_rodeo_files(), keep_days=DELETED_KEEP_DAYS,
                           judgedesk_url=_judgedesk_url(), judgedesk_qr=_judge_qr_svg(_judgedesk_url()),
                           judgedesk_ready=judgedesk is not None)


@app.route("/start/delete", methods=["POST"])
def start_delete_rodeo():
    """Moves a saved rodeo into saved_rodeos/deleted (kept 30 days). Only
    files in the saved list -- never the rodeo that's open, or the library."""
    filename = os.path.basename(request.form.get("filename", ""))
    path = os.path.join(SAVED_RODEOS_DIR, filename)
    if not filename.lower().endswith(".db") or not os.path.isfile(path):
        flash("That saved rodeo couldn't be found. It may already have been deleted.")
        return redirect(url_for("start_page"))
    os.makedirs(DELETED_RODEOS_DIR, exist_ok=True)
    dest = os.path.join(DELETED_RODEOS_DIR, f"{datetime.datetime.now().strftime(_DELETED_STAMP)}__{filename}")
    try:
        shutil.move(path, dest)
    except OSError as e:
        flash(f"Couldn't delete it -- {e}")
        return redirect(url_for("start_page"))
    label = next((f["label"] for f in _deleted_rodeo_files(purge=False) if f["filename"] == os.path.basename(dest)), filename)
    flash(f"Deleted {label}. It can be recovered for {DELETED_KEEP_DAYS} days.", "success")
    return redirect(url_for("start_page"))


@app.route("/start/recover", methods=["POST"])
def start_recover_rodeo():
    filename = os.path.basename(request.form.get("filename", ""))
    path = os.path.join(DELETED_RODEOS_DIR, filename)
    stamp, sep, original = filename.partition("__")
    if not sep or not os.path.isfile(path):
        flash("That deleted rodeo couldn't be found. It may have passed its 30 days.")
        return redirect(url_for("start_page"))
    dest = os.path.join(SAVED_RODEOS_DIR, original)
    n = 2
    while os.path.exists(dest):   # a saved rodeo with the same name came back meanwhile
        dest = os.path.join(SAVED_RODEOS_DIR, f"{original[:-3]}_{n}.db")
        n += 1
    try:
        shutil.move(path, dest)
    except OSError as e:
        flash(f"Couldn't recover it -- {e}")
        return redirect(url_for("start_page"))
    flash("Recovered. It's back in the Continue list.", "success")
    return redirect(url_for("start_page"))


@app.route("/start/new", methods=["POST"])
def start_new_rodeo():
    global _startup_choice_made
    new_name = request.form.get("rodeo_name", "").strip()
    if not new_name:
        flash("Enter a name for the new rodeo.")
        return redirect(url_for("start_page"))

    archived_path = _archive_current_rodeo_if_any()

    # A clean slate is a genuinely fresh database, not just cleared
    # tables -- simplest and most reliable way to guarantee nothing
    # from the previous rodeo (including any judge seat assignments,
    # Who's Up state, or settings tweaks that don't make sense to carry
    # forward) lingers into the new one. init_db() below recreates the
    # schema from scratch immediately after.
    for suffix in ("", "-journal", "-wal", "-shm"):
        path = database.DB_PATH + suffix
        if os.path.exists(path):
            os.remove(path)
    init_db()
    set_setting("rodeo_name", new_name)
    xml_export.export_all()

    _startup_choice_made = True
    if archived_path:
        flash(f"Started '{new_name}'. The previous rodeo was saved as {os.path.basename(archived_path)}.")
    else:
        flash(f"Started '{new_name}'.")
    return redirect(url_for("index"))


@app.route("/start/continue", methods=["POST"])
def start_continue_rodeo():
    global _startup_choice_made
    filename = os.path.basename(request.form.get("filename", ""))
    chosen_path = os.path.join(SAVED_RODEOS_DIR, filename)
    # os.path.basename above already strips any path components, but
    # double-check the result is still genuinely inside SAVED_RODEOS_DIR
    # and really is one of the files just offered, rather than trusting
    # a filename that arrived via a form field at all.
    if not filename or not os.path.isfile(chosen_path):
        flash("That saved rodeo file couldn't be found. It may have been moved or deleted.")
        return redirect(url_for("start_page"))

    try:
        check_conn = sqlite3.connect(chosen_path)
        tables = {r[0] for r in check_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check_conn.close()
    except sqlite3.DatabaseError:
        flash("That file doesn't look like a valid Rodeo Control database.")
        return redirect(url_for("start_page"))
    if not BACKUP_REQUIRED_TABLES.issubset(tables):
        flash("That file doesn't look like a valid Rodeo Control database (missing expected tables).")
        return redirect(url_for("start_page"))

    _archive_current_rodeo_if_any()

    try:
        shutil.copy2(chosen_path, database.DB_PATH)
    except OSError as e:
        flash(f"Could not load that rodeo -- {e}")
        return redirect(url_for("start_page"))

    # The saved file might be from an older build -- run every pending
    # migration against it now, same as a normal startup would.
    init_db()
    xml_export.export_all()

    _startup_choice_made = True
    flash(f"Continuing '{get_setting('rodeo_name', 'this rodeo')}'.")
    return redirect(url_for("index"))


@app.route("/start/switch", methods=["POST"])
def switch_rodeo():
    """Lets the scorekeeper come back to the New/Continue choice at any
    point mid-session (e.g. Settings > Switch Rodeo), not just on the
    very first request of the process -- reuses the exact same /start
    flow either way."""
    global _startup_choice_made
    _startup_choice_made = False
    return redirect(url_for("start_page"))


# ---------- Full backup / restore ----------
# Everything (competitors, events, entries, scores, judge submissions,
# settings -- literally every table) lives in the one SQLite file this
# app already reads and writes, so the simplest, most complete, and
# most reliable "export" is just that file itself, rather than
# inventing a separate portable format that would need its own code
# path to build and to re-import, and could drift out of sync with the
# schema as it evolves. This is what SQLite backups are for.
BACKUP_REQUIRED_TABLES = {
    "settings", "competitors", "events", "rounds", "entries",
    "whos_up", "guests", "fifty_fifty", "judge_scores",
}


def _backup_filename():
    rodeo_name = get_setting("rodeo_name", "rodeo").strip() or "rodeo"
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "_", rodeo_name).strip("_") or "rodeo"
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M")
    return f"{safe_name}_backup_{stamp}.db"


@app.route("/settings/scoring_report")
def scoring_report_download():
    """Streams a single Excel workbook with the final (all-rounds-
    combined) standings for every event -- see scoring_report.py.
    Generated fresh on each request, in memory, same as the backup
    export just below -- nothing about a rodeo's final results sits on
    disk anywhere it wasn't already (the live database itself)."""
    buffer = scoring_report.generate_scoring_report()
    rodeo_name = get_setting("rodeo_name", "rodeo") or "rodeo"
    return send_file(
        buffer,
        as_attachment=True,
        download_name=scoring_report.report_filename(rodeo_name),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.route("/settings/backup/export")
def backup_export():
    """Streams a full, consistent snapshot of the live database as a
    single downloadable .db file. Uses sqlite3's own backup API rather
    than just copying the file's bytes -- that stays safe even if
    something else happened to have a write in flight at the exact
    moment of backup, which a raw file copy can't guarantee."""
    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(tmp_fd)
    try:
        src = sqlite3.connect(database.DB_PATH)
        dst = sqlite3.connect(tmp_path)
        src.backup(dst)
        src.close()
        dst.close()
    except Exception:
        os.remove(tmp_path)
        flash("Could not create the backup file -- check the app's console window for details.")
        return redirect(url_for("settings"))

    @after_this_request
    def _cleanup(response):
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return response

    return send_file(tmp_path, as_attachment=True, download_name=_backup_filename())


@app.route("/settings/backup/import", methods=["POST"])
def backup_import():
    """Restores from a previously exported .db file -- a full replace,
    not a merge (this is a backup/restore feature, not a way to combine
    two different rodeos' data). Always takes its own safety copy of
    whatever's currently live before overwriting it, in case the wrong
    file gets chosen by mistake -- this can't otherwise be undone."""
    uploaded = request.files.get("backup_file")
    if not uploaded or not uploaded.filename:
        flash("Choose a backup file to restore first.")
        return redirect(url_for("settings"))

    tmp_fd, tmp_path = tempfile.mkstemp(suffix=".db")
    os.close(tmp_fd)
    uploaded.save(tmp_path)

    # Validate before touching anything live -- a corrupt or unrelated
    # file should never get anywhere near overwriting the real database.
    try:
        check_conn = sqlite3.connect(tmp_path)
        tables = {r[0] for r in check_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        check_conn.close()
    except sqlite3.DatabaseError:
        os.remove(tmp_path)
        flash("That file doesn't look like a valid backup (not a SQLite database).")
        return redirect(url_for("settings"))

    if not BACKUP_REQUIRED_TABLES.issubset(tables):
        os.remove(tmp_path)
        flash("That file doesn't look like a valid Rodeo Control backup (missing expected tables).")
        return redirect(url_for("settings"))

    safety_dir = os.path.join(os.path.dirname(database.DB_PATH), "backups")
    os.makedirs(safety_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    safety_path = os.path.join(safety_dir, f"pre_import_safety_{stamp}.db")

    try:
        shutil.copy2(database.DB_PATH, safety_path)
        shutil.move(tmp_path, database.DB_PATH)
    except OSError as e:
        flash(f"Could not restore the backup -- {e}")
        return redirect(url_for("settings"))

    # The restored file might be from an older build -- run every
    # pending migration against it now, same as a normal startup would.
    init_db()
    xml_export.export_all()
    flash(
        "Backup restored. Whatever was live before is saved as a safety copy in the app's "
        f"backups folder ({os.path.basename(safety_path)}) in case this wasn't the file you meant to restore."
    )
    return redirect(url_for("settings"))


# ---------- Updates (GitHub Releases) ----------
# Deliberately click-to-check / click-to-apply only -- see updater.py
# for why this never runs on its own.
@app.route("/settings/check-update")
def check_update():
    return jsonify(updater.check_latest_release())


@app.route("/settings/apply-update", methods=["POST"])
def apply_update_route():
    download_url = (request.get_json(silent=True) or {}).get("download_url")
    return jsonify(updater.apply_update(download_url))


# The port Rodeo Control listens on. 8150 is clear of macOS AirPlay
# (5000/7000), the usual development ports (3000, 5173, 8000, 8080, 8888)
# and every operating system's automatic port ranges; if something else
# has it anyway, pick_port() moves to the next free one and every address
# the app shows follows APP_PORT.
DEFAULT_PORT = 8150
APP_PORT = DEFAULT_PORT


def pick_port(start=DEFAULT_PORT, tries=20):
    """The first port from `start` that this computer can listen on."""
    for port in range(start, start + tries):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            probe.bind(("0.0.0.0", port))
            return port
        except OSError:
            continue
        finally:
            probe.close()
    return start


def open_browser():
    # Always open the admin UI via localhost -- 0.0.0.0 below is what
    # lets *other* devices (judges' phones/tablets) reach the server,
    # but it isn't itself a valid address to browse to from this machine.
    webbrowser.open(f"http://127.0.0.1:{APP_PORT}/")


def local_lan_ip():
    """Best-effort guess at this machine's LAN IP, so the judge applet's
    address can be printed at startup instead of making the scorekeeper
    go dig it out of the OS's network settings. Doesn't actually send any
    traffic -- opening a UDP socket to an external address just makes the
    OS pick which local interface/IP it would use, without anything being
    transmitted."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def _judge_url():
    ip = local_lan_ip()
    if not ip:
        return None
    return f"http://{ip}:{APP_PORT}/judge"


def _judgedesk_url():
    ip = local_lan_ip()
    return f"http://{ip}:{APP_PORT}/judgedesk/" if ip else None


def _judge_qr_svg(url=None):
    """SVG QR code for the judge applet's URL (or the given one), embedded
    directly in a page so a judge can just scan it on their own
    phone/tablet instead of typing a LAN address by hand. Returns None if
    the LAN IP couldn't be detected, or if the optional qrcode package
    isn't installed (e.g. install.bat hasn't been rerun since this was
    added) -- either way the page always shows the URL as plain,
    selectable text too, so this is convenience on top of a working
    fallback, not something the app depends on."""
    url = url or _judge_url()
    if not url:
        return None
    try:
        import qrcode
        import qrcode.image.svg
        import io
    except ImportError:
        return None
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode("utf-8")
    # Strip the XML prolog (not valid/needed for inline SVG embedded
    # directly in an HTML page) and fix the size to clean pixels rather
    # than "mm", which renders inconsistently across devices/browsers.
    svg = re.sub(r"^<\?xml[^>]*\?>\s*", "", svg)
    svg = re.sub(r'width="[\d.]+mm"', 'width="220"', svg, count=1)
    svg = re.sub(r'height="[\d.]+mm"', 'height="220"', svg, count=1)
    # The generated path has no fill color and no background of its own
    # -- it's just a bare black shape on whatever's behind it. That's a
    # problem the moment this sits on anything but a plain white page
    # (e.g. the app's own dark theme, or a future color-preset choice
    # under Settings): a QR code needs solid black modules on a solid
    # light background to scan reliably, so bake a white background
    # rect (and an explicit black fill on the path) directly into the
    # SVG itself, rather than relying on whatever CSS happens to be
    # sitting around it -- that way it's still readable even if the SVG
    # is ever saved out or embedded somewhere else on its own.
    svg = re.sub(
        r"(<svg[^>]*>)",
        r'\1<rect width="100%" height="100%" fill="#ffffff"/>',
        svg, count=1,
    )
    svg = svg.replace("<path ", '<path fill="#000000" ', 1)
    return svg


if __name__ == "__main__":
    init_db()
    updater.ensure_scripts_executable()  # Mac/Linux: keep ./run.sh runnable
    xml_export.export_all()
    threading.Timer(1.0, open_browser).start()

    APP_PORT = pick_port()
    lan_ip = local_lan_ip()
    print("=" * 60)
    if APP_PORT != DEFAULT_PORT:
        print(f"Port {DEFAULT_PORT} is being used by another program, so Rodeo Control is on {APP_PORT}.")
    print(f"Rodeo Control is running. (version {updater.get_current_version()})")
    print(f"This computer:      http://127.0.0.1:{APP_PORT}/")
    if lan_ip:
        print(f"Judges on this WiFi: http://{lan_ip}:{APP_PORT}/judge")
        print(f"JudgeDesk:           http://{lan_ip}:{APP_PORT}/judgedesk/")
    else:
        print("Couldn't detect a LAN address -- judges' devices need this")
        print("computer's WiFi IP address (check your network settings)")
        print(f"followed by :{APP_PORT}/judge, e.g. http://192.168.1.42:{APP_PORT}/judge")
    print("If a phone/tablet can't connect, check this computer's firewall")
    print("hasn't blocked this app on your network (see the prompt on first run).")
    print("=" * 60)

    # 0.0.0.0 (not 127.0.0.1) is what makes the server reachable from
    # other devices on the network at all -- judges' phones/tablets need
    # this to load the judge applet.
    app.run(host="0.0.0.0", port=APP_PORT, debug=False)
