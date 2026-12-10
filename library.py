"""The library: contestants and bucking stock kept from one rodeo to the
next, in library.db next to the app. Every rodeo database draws from it.

Nothing is written to the library automatically. A rodeo's contestants
are compared against it on Manage -> Library ("Library updates"): new
names, and hometowns / sponsors that differ, wait there until the
operator approves them, so a typo in one draw can't overwrite or clutter
the library. People are matched by name (there are no member numbers);
a new name that closely matches a library name is flagged as a likely
typo, with the option to fix the rodeo's spelling instead.

Bucking stock: draw text is "CONTRACTOR BRAND NAME" (e.g. "C5S 840 WILD
MOON"). An animal is contractor + brand (contractor + name if there's no
brand), so a renamed horse keeps its record. Each time an animal is
bucked is an "out"; its stats (buck-off %, average stock score) are
worked out from the outs on record, career and season. Only judged
(roughstock) events count. Every record has a permanent uid for the
planned shared-library sync.
"""
import datetime
import difflib
import os
import re
import sqlite3
import uuid

import scoring

LIBRARY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "library.db")

PERSON_FIELDS = ("hometown", "sponsor")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    hometown TEXT NOT NULL DEFAULT '',
    sponsor TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS contractors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS stock (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    contractor TEXT NOT NULL DEFAULT '',
    brand TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    updated_at TEXT DEFAULT (datetime('now'))
);
-- One row per time an animal was bucked. source_key ("rodeo uid:entry
-- id" for rides scored here) stops the same ride being counted twice.
CREATE TABLE IF NOT EXISTS outs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    stock_id INTEGER NOT NULL,
    out_date TEXT NOT NULL DEFAULT '',
    rodeo TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL DEFAULT '',
    rider TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    stock_mark REAL,
    ride_score REAL,
    source_key TEXT UNIQUE,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS outs_stock ON outs (stock_id);
-- A contestant's ride or run (see person_stats). source_key = rodeo uid
-- : entry id : person uid, so it's never recorded twice.
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    person_id INTEGER NOT NULL,
    stock_id INTEGER,
    out_date TEXT NOT NULL DEFAULT '',
    rodeo TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    score REAL,
    stock_text TEXT NOT NULL DEFAULT '',
    source_key TEXT UNIQUE,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS runs_person ON runs (person_id);
-- Money won at one rodeo in one event (rounds + average, no starting
-- earnings). source_key = rodeo uid : event id : person uid.
CREATE TABLE IF NOT EXISTS earnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT,
    person_id INTEGER NOT NULL,
    out_date TEXT NOT NULL DEFAULT '',
    rodeo TEXT NOT NULL DEFAULT '',
    event TEXT NOT NULL DEFAULT '',
    amount REAL NOT NULL DEFAULT 0,
    source_key TEXT UNIQUE,
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS earnings_person ON earnings (person_id);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


def _migrate(conn):
    cols = {r[1] for r in conn.execute("PRAGMA table_info(people)")}
    if "uid" not in cols:
        conn.execute("ALTER TABLE people ADD COLUMN uid TEXT")
    for table in ("people", "contractors", "stock", "outs", "runs", "earnings"):
        for (rid,) in conn.execute(f"SELECT id FROM {table} WHERE uid IS NULL").fetchall():
            conn.execute(f"UPDATE {table} SET uid = ? WHERE id = ?", (new_uid(), rid))


def new_uid():
    return uuid.uuid4().hex


_ready = set()


def get_conn():
    """Opens the library, creating it (or any missing tables) the first
    time in this process."""
    conn = sqlite3.connect(LIBRARY_PATH)
    conn.row_factory = sqlite3.Row
    if LIBRARY_PATH not in _ready:
        conn.executescript(_SCHEMA)
        _migrate(conn)
        conn.commit()
        _ready.add(LIBRARY_PATH)
    return conn


def norm(text):
    """Comparison form: upper case, single spaces."""
    return re.sub(r"\s+", " ", (text or "").strip()).upper()


# ---------------------------------------------------------------- people

def people(conn):
    return conn.execute("SELECT * FROM people ORDER BY name").fetchall()


def person_by_name(conn, name):
    return conn.execute("SELECT * FROM people WHERE name = ? COLLATE NOCASE", (norm(name),)).fetchone()


def add_person(conn, name, hometown="", sponsor=""):
    """Adds someone; returns their id, or None if the name is blank or
    already there."""
    name = norm(name)
    if not name or person_by_name(conn, name):
        return None
    return conn.execute("INSERT INTO people (uid, name, hometown, sponsor) VALUES (?, ?, ?, ?)",
                        (new_uid(), name, (hometown or "").strip(), (sponsor or "").strip())).lastrowid


def update_person(conn, person_id, name=None, hometown=None, sponsor=None):
    """Edits a library entry. Returns an error message, or None when saved."""
    row = conn.execute("SELECT * FROM people WHERE id = ?", (person_id,)).fetchone()
    if not row:
        return "That person isn't in the library any more."
    new_name = norm(name) if name is not None else row["name"]
    if not new_name:
        return "The name can't be blank."
    clash = person_by_name(conn, new_name)
    if clash and clash["id"] != person_id:
        return f"{new_name} is already in the library."
    conn.execute(
        "UPDATE people SET name = ?, hometown = ?, sponsor = ?, updated_at = datetime('now') WHERE id = ?",
        (new_name,
         (hometown if hometown is not None else row["hometown"]).strip(),
         (sponsor if sponsor is not None else row["sponsor"]).strip(),
         person_id))
    return None


def delete_person(conn, person_id):
    conn.execute("DELETE FROM runs WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM earnings WHERE person_id = ?", (person_id,))
    conn.execute("DELETE FROM people WHERE id = ?", (person_id,))


def merge_person(conn, keep_id, gone_id):
    """Two records that are the same person: runs and earnings move to
    keep_id (blank hometown / sponsor filled in) and gone_id is removed."""
    if keep_id == gone_id:
        return
    keep = conn.execute("SELECT * FROM people WHERE id = ?", (keep_id,)).fetchone()
    gone = conn.execute("SELECT * FROM people WHERE id = ?", (gone_id,)).fetchone()
    if not keep or not gone:
        return
    for field in PERSON_FIELDS:
        if not (keep[field] or "").strip() and (gone[field] or "").strip():
            conn.execute(f"UPDATE people SET {field} = ? WHERE id = ?", (gone[field], keep_id))
    conn.execute("UPDATE runs SET person_id = ? WHERE person_id = ?", (keep_id, gone_id))
    conn.execute("UPDATE earnings SET person_id = ? WHERE person_id = ?", (keep_id, gone_id))
    conn.execute("DELETE FROM people WHERE id = ?", (gone_id,))


# ---------------------------------------------------------------- updates from a rodeo

def _dismissed(rodeo_conn):
    try:
        return {r[0] for r in rodeo_conn.execute("SELECT key FROM library_dismissed")}
    except sqlite3.OperationalError:
        return set()


def dismiss(rodeo_conn, key):
    rodeo_conn.execute("INSERT OR IGNORE INTO library_dismissed (key) VALUES (?)", (key,))


def new_key(name):
    return "new:" + norm(name)


def change_key(name, field, value):
    return f"chg:{norm(name)}:{field}:{norm(value)}"


def pending_updates(rodeo_conn, lib_conn):
    """What this rodeo's contestants would add to or change in the library:
    {"new": [{competitor_id, name, hometown, sponsor, key, close}],
     "changes": [{competitor_id, person_id, name, field, rodeo_value,
                  library_value, key}]}
    `close` is the library person whose name is a near miss (a likely
    typo), or None; `close_new` is another new name from this rodeo that
    nearly matches. Items the operator chose to skip don't come back."""
    skipped = _dismissed(rodeo_conn)
    lib = {norm(p["name"]): p for p in people(lib_conn)}
    lib_names = list(lib)
    out = {"new": [], "changes": []}
    seen = set()
    for c in rodeo_conn.execute(
            "SELECT id, name, hometown, sponsor FROM competitors WHERE TRIM(COALESCE(name, '')) != '' ORDER BY name"):
        name = norm(c["name"])
        if name in seen:
            continue
        seen.add(name)
        person = lib.get(name)
        if not person:
            key = new_key(name)
            if key in skipped:
                continue
            close = difflib.get_close_matches(name, lib_names, n=1, cutoff=0.85)
            out["new"].append({"competitor_id": c["id"], "name": name, "hometown": (c["hometown"] or "").strip(),
                               "sponsor": (c["sponsor"] or "").strip(), "key": key,
                               "close": lib[close[0]] if close else None, "close_new": None})
            continue
        for field in PERSON_FIELDS:
            mine = (c[field] or "").strip()
            theirs = (person[field] or "").strip()
            if not mine or norm(mine) == norm(theirs):
                continue
            key = change_key(name, field, mine)
            if key in skipped:
                continue
            out["changes"].append({"competitor_id": c["id"], "person_id": person["id"], "name": name,
                                   "field": field, "rodeo_value": mine, "library_value": theirs, "key": key})
    # Two new names that nearly match each other (e.g. JHON / JOHN SMITH in
    # the same draw): one is probably a typo, so neither is added in bulk.
    new_names = [n["name"] for n in out["new"]]
    for n in out["new"]:
        others = [x for x in new_names if x != n["name"]]
        near = difflib.get_close_matches(n["name"], others, n=1, cutoff=0.85)
        if near and not n["close"]:
            n["close_new"] = near[0]
    return out


# ---------------------------------------------------------------- settings kept in the library

def meta(conn, key, default=""):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                 (key, value))


def season_start(conn):
    """The date (YYYY-MM-DD) the current season started -- set on the
    Library page once the CFR is over. Blank = no season set."""
    value = meta(conn, "season_start")
    try:
        datetime.date.fromisoformat(value)
        return value
    except ValueError:
        return ""


# ---------------------------------------------------------------- stock

# What counts for an animal (decided with the operator): an out is a
# scored ride, a buck-off, a double grab, a slap or a missed out; the
# animal "won" on a buck-off, double grab or slap. No score, DQ, No Show
# and re-rides (the animal didn't really get a fair out) don't count.
OUTCOMES = {"scored": "Scored", "bo": "BO", "dg": "DG", "slap": "SLAP", "mo": "MO"}
BUCKOFFS = ("bo", "dg", "slap")
_STATUS_OUTCOME = {"scored": "scored", "buck_off": "bo", "double_grab": "dg", "slapped": "slap", "missed_out": "mo"}

_CODE_RE = re.compile(r"^[A-Z0-9&'.-]{1,6}$")


def parse_stock(text, known_codes=()):
    """"C5S 840 WILD MOON" -> ("C5S", "840", "WILD MOON").
    The first word is the contractor when it's a known code, or a short
    code followed by a brand (a word with a digit in it). The brand is
    the next word with a digit in it. Anything left is the name."""
    words = norm(text).split(" ") if norm(text) else []
    known = {norm(k) for k in known_codes}
    contractor = brand = ""
    if words and (words[0] in known or (len(words) > 1 and _CODE_RE.match(words[0])
                                         and any(ch.isdigit() for ch in words[1])
                                         and not words[0].isdigit())):
        contractor = words.pop(0)
    if words and any(ch.isdigit() for ch in words[0]) and (len(words) > 1 or contractor):
        brand = words.pop(0)
    return contractor, brand, " ".join(words)


def stock_label(animal):
    return " ".join(x for x in (animal["contractor"], animal["brand"], animal["name"]) if x)


def contractors(conn):
    return conn.execute("SELECT * FROM contractors ORDER BY code").fetchall()


def contractor_codes(conn):
    return [r["code"] for r in conn.execute("SELECT code FROM contractors")]


def contractor_name(conn, code):
    row = conn.execute("SELECT name FROM contractors WHERE code = ? COLLATE NOCASE", (code,)).fetchone()
    return (row["name"] if row else "") or ""


def add_contractor(conn, code, name=""):
    code = norm(code)
    if not code or conn.execute("SELECT 1 FROM contractors WHERE code = ? COLLATE NOCASE", (code,)).fetchone():
        return None
    return conn.execute("INSERT INTO contractors (uid, code, name) VALUES (?, ?, ?)",
                        (new_uid(), code, (name or "").strip())).lastrowid


def update_contractor(conn, cid, code, name):
    """Edits a contractor; renaming the code renames it on their stock too.
    Returns an error message, or None when saved."""
    row = conn.execute("SELECT * FROM contractors WHERE id = ?", (cid,)).fetchone()
    if not row:
        return "That contractor isn't in the library any more."
    code = norm(code)
    if not code:
        return "The code can't be blank."
    clash = conn.execute("SELECT id FROM contractors WHERE code = ? COLLATE NOCASE AND id != ?", (code, cid)).fetchone()
    if clash:
        return f"{code} is already in the library."
    conn.execute("UPDATE contractors SET code = ?, name = ?, updated_at = datetime('now') WHERE id = ?",
                 (code, (name or "").strip(), cid))
    if code != row["code"]:
        conn.execute("UPDATE stock SET contractor = ? WHERE contractor = ? COLLATE NOCASE", (code, row["code"]))
    return None


def stock_list(conn):
    return conn.execute("SELECT * FROM stock ORDER BY contractor, name, brand").fetchall()


def find_stock(conn, contractor, brand, name):
    """The library animal for this contractor + brand (or contractor +
    name when there's no brand), or None."""
    contractor, brand, name = norm(contractor), norm(brand), norm(name)
    if brand:
        return conn.execute("SELECT * FROM stock WHERE contractor = ? COLLATE NOCASE AND brand = ? COLLATE NOCASE",
                            (contractor, brand)).fetchone()
    if name:
        return conn.execute("SELECT * FROM stock WHERE contractor = ? COLLATE NOCASE AND brand = '' "
                            "AND name = ? COLLATE NOCASE", (contractor, name)).fetchone()
    return None


def add_stock(conn, contractor, brand, name):
    contractor, brand, name = norm(contractor), norm(brand), norm(name)
    if not (brand or name) or find_stock(conn, contractor, brand, name):
        return None
    return conn.execute("INSERT INTO stock (uid, contractor, brand, name) VALUES (?, ?, ?, ?)",
                        (new_uid(), contractor, brand, name)).lastrowid


def update_stock(conn, sid, contractor, brand, name):
    row = conn.execute("SELECT * FROM stock WHERE id = ?", (sid,)).fetchone()
    if not row:
        return "That animal isn't in the library any more."
    contractor, brand, name = norm(contractor), norm(brand), norm(name)
    if not (brand or name):
        return "An animal needs a brand or a name."
    clash = find_stock(conn, contractor, brand, name)
    if clash and clash["id"] != sid:
        return f"{stock_label(clash)} is already in the library. Use Merge to combine the two."
    conn.execute("UPDATE stock SET contractor = ?, brand = ?, name = ?, updated_at = datetime('now') WHERE id = ?",
                 (contractor, brand, name, sid))
    return None


def merge_stock(conn, keep_id, gone_id):
    """Two records that are the same animal: the outs move to keep_id and
    gone_id is removed."""
    if keep_id == gone_id:
        return
    conn.execute("UPDATE outs SET stock_id = ? WHERE stock_id = ?", (keep_id, gone_id))
    conn.execute("DELETE FROM stock WHERE id = ?", (gone_id,))


def delete_stock(conn, sid):
    conn.execute("DELETE FROM outs WHERE stock_id = ?", (sid,))
    conn.execute("DELETE FROM stock WHERE id = ?", (sid,))


def outs_for(conn, sid):
    return conn.execute("SELECT * FROM outs WHERE stock_id = ? ORDER BY out_date DESC, id DESC", (sid,)).fetchall()


def add_out(conn, stock_id, outcome, out_date="", rodeo="", event="", rider="", stock_mark=None, ride_score=None,
            source_key=None):
    return conn.execute(
        """INSERT INTO outs (uid, stock_id, out_date, rodeo, event, rider, outcome, stock_mark, ride_score, source_key)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (new_uid(), stock_id, out_date or "", rodeo or "", event or "", norm(rider), outcome, stock_mark, ride_score,
         source_key)).lastrowid


def _rodeo_of(out):
    """Which rodeo an out came from: the rodeo database's id for rides
    scored here (so two rodeos both called "My Rodeo" stay apart), else
    the rodeo name and year."""
    key = out["source_key"] or ""
    return key.split(":", 1)[0] if ":" in key else (norm(out["rodeo"]), (out["out_date"] or "")[:4])


def _summary(rows):
    outs = len(rows)
    buckoffs = sum(1 for r in rows if r["outcome"] in BUCKOFFS)
    marks = [r["stock_mark"] for r in rows if r["stock_mark"] is not None]
    return {
        "outs": outs,
        "buckoffs": buckoffs,
        "buckoff_pct": round(100.0 * buckoffs / outs) if outs else None,
        "avg_mark": round(sum(marks) / len(marks), 2) if marks else None,
        "marked": len(marks),
        "rodeos": len({_rodeo_of(r) for r in rows}),
    }


def stock_stats(conn, sid, season=None):
    """{"career": {...}, "season": {...} or None}: outs, buckoffs,
    buckoff_pct (whole %), avg_mark (stock side of the judge cards,
    0-50), marked (outs with a mark), rodeos (rodeos on record)."""
    rows = conn.execute("SELECT outcome, stock_mark, rodeo, out_date, source_key FROM outs WHERE stock_id = ?",
                        (sid,)).fetchall()
    season = season_start(conn) if season is None else season
    return {"career": _summary(rows),
            "season": _summary([r for r in rows if r["out_date"] >= season]) if season else None}


def format_pct(value):
    return "" if value is None else f"{value}%"


def format_mark(value):
    return "" if value is None else f"{value:.2f}"


# ---------------------------------------------------------------- stock from a rodeo

def rodeo_uid(rodeo_conn):
    """A permanent id for this rodeo database, so its rides are only ever
    recorded once (saved and reloaded rodeos keep theirs)."""
    row = rodeo_conn.execute("SELECT value FROM settings WHERE key = 'rodeo_uid'").fetchone()
    if row and row["value"]:
        return row["value"]
    value = new_uid()
    rodeo_conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('rodeo_uid', ?)", (value,))
    rodeo_conn.commit()
    return value


def _rodeo_setting(rodeo_conn, key, default=""):
    row = rodeo_conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def rodeo_rides(rodeo_conn, lib_conn):
    """Every finished roughstock ride in this rodeo that counts as an out,
    with its stock parsed: [{entry_id, key, text, contractor, brand,
    name, outcome, stock_mark, ride_score, rider, event, out_date}]."""
    try:
        judges = int(_rodeo_setting(rodeo_conn, "judge_count", "2"))
    except ValueError:
        judges = 2
    if judges not in scoring.VALID_JUDGE_COUNTS:
        judges = 2
    codes = contractor_codes(lib_conn)
    uid = rodeo_uid(rodeo_conn)
    marks = {}
    for r in rodeo_conn.execute("SELECT entry_id, judge_seat, stock_score FROM judge_scores WHERE stock_score IS NOT NULL"):
        marks.setdefault(r["entry_id"], {})[r["judge_seat"]] = r["stock_score"]
    out = []
    for e in rodeo_conn.execute(
            """SELECT en.id, en.draw_animal, en.status, en.score_value, en.updated_at, c.name as rider,
                      ev.name as event
               FROM entries en JOIN rounds r ON r.id = en.round_id JOIN events ev ON ev.id = r.event_id
               JOIN competitors c ON c.id = en.competitor_id
               WHERE ev.scoring_type = 'judged' AND TRIM(COALESCE(en.draw_animal, '')) != ''
                 AND TRIM(COALESCE(c.name, '')) != '' AND COALESCE(en.re_ride_taken, 0) = 0"""):
        outcome = _STATUS_OUTCOME.get(e["status"] or "")
        if not outcome:
            continue
        contractor, brand, name = parse_stock(e["draw_animal"], codes)
        mark = scoring.combine_scores_by_seat(marks.get(e["id"], {}), judges)
        out.append({"entry_id": e["id"], "key": f"{uid}:{e['id']}", "text": norm(e["draw_animal"]),
                    "contractor": contractor, "brand": brand, "name": name, "outcome": outcome,
                    "stock_mark": mark, "ride_score": e["score_value"] if outcome == "scored" else None,
                    "rider": norm(e["rider"]), "event": e["event"],
                    "out_date": (e["updated_at"] or "")[:10] or datetime.date.today().isoformat()})
    return out


def pending_stock(rodeo_conn, lib_conn):
    """What this rodeo's roughstock would add to the library:
    {"contractors": [code...], "new": [{contractor, brand, name, text,
     close}], "renamed": [{stock, name, key}], "outs": [ride...],
     "changed_outs": [{ride, out}]}. Outs are only offered for animals
    already in the library, so approve new stock first."""
    skipped = _dismissed(rodeo_conn)
    rides = rodeo_rides(rodeo_conn, lib_conn)
    codes = {norm(c) for c in contractor_codes(lib_conn)}
    result = {"contractors": [], "new": [], "renamed": [], "outs": [], "changed_outs": []}
    seen_codes, seen_new, seen_renamed = set(), set(), set()
    recorded = {r["source_key"]: r for r in lib_conn.execute("SELECT * FROM outs WHERE source_key IS NOT NULL")}
    library_stock = stock_list(lib_conn)
    for ride in rides:
        c = ride["contractor"]
        if c and c not in codes and c not in seen_codes and ("con:" + c) not in skipped:
            seen_codes.add(c)
            result["contractors"].append(c)
        animal = find_stock(lib_conn, c, ride["brand"], ride["name"])
        if not animal:
            ident = (c, ride["brand"], ride["brand"] and "" or ride["name"])
            key = "stk:" + ":".join(ident)
            if ident in seen_new or key in skipped or not (ride["brand"] or ride["name"]):
                continue
            seen_new.add(ident)
            label = ride["text"]
            close = None
            same = [a for a in library_stock if norm(a["contractor"]) == c]
            near = difflib.get_close_matches(label, [stock_label(a) for a in same], n=1, cutoff=0.85)
            if near:
                close = next(a for a in same if stock_label(a) == near[0])
            result["new"].append({"contractor": c, "brand": ride["brand"], "name": ride["name"], "text": label,
                                  "key": key, "close": close})
            continue
        if ride["brand"] and ride["name"] and norm(animal["name"]) != ride["name"]:
            key = f"ren:{animal['id']}:{ride['name']}"
            if key not in skipped and key not in seen_renamed:
                seen_renamed.add(key)
                result["renamed"].append({"stock": animal, "name": ride["name"], "key": key})
        have = recorded.get(ride["key"])
        ride["stock_id"] = animal["id"]
        if not have:
            result["outs"].append(ride)
        elif (have["outcome"], have["stock_mark"], have["ride_score"], have["stock_id"]) != (
                ride["outcome"], ride["stock_mark"], ride["ride_score"], animal["id"]):
            result["changed_outs"].append({"ride": ride, "out": have})
    return result


def record_outs(rodeo_conn, lib_conn, rides, changed):
    """Records (or corrects) outs from this rodeo. Returns how many."""
    rodeo = _rodeo_setting(rodeo_conn, "rodeo_name", "")
    n = 0
    for ride in rides:
        add_out(lib_conn, ride["stock_id"], ride["outcome"], ride["out_date"], rodeo, ride["event"], ride["rider"],
                ride["stock_mark"], ride["ride_score"], ride["key"])
        n += 1
    for item in changed:
        ride = item["ride"]
        lib_conn.execute("UPDATE outs SET stock_id = ?, outcome = ?, stock_mark = ?, ride_score = ?, rider = ?, "
                         "event = ? WHERE id = ?",
                         (ride["stock_id"], ride["outcome"], ride["stock_mark"], ride["ride_score"], ride["rider"],
                          ride["event"], item["out"]["id"]))
        n += 1
    return n


def stock_text_id(lib_conn, text):
    animal = stock_for_text(lib_conn, text)[3]
    return animal["id"] if animal else None


def stock_for_text(lib_conn, text):
    """(contractor, brand, name, library animal or None) for draw text."""
    contractor, brand, name = parse_stock(text, contractor_codes(lib_conn))
    return contractor, brand, name, find_stock(lib_conn, contractor, brand, name)


# ---------------------------------------------------------------- contestant results

# Event names differ from rodeo to rodeo ("Saddle Bronc", "Saddle Bronc
# Riding", "SB"...); per-event stats use one name for each. Most specific
# first.
_EVENT_NAMES = [
    (("novice saddle bronc", "novice bronc"), "Novice Saddle Bronc"),
    (("novice bareback",), "Novice Bareback"),
    (("junior bull", "jr bull", "jr. bull"), "Junior Bull Riding"),
    (("steer riding",), "Steer Riding"),
    (("saddle bronc", "bronc"), "Saddle Bronc"),
    (("bareback",), "Bareback"),
    (("bull",), "Bull Riding"),
    (("tie-down", "tie down", "tiedown", "calf roping"), "Tie-Down Roping"),
    (("breakaway",), "Breakaway Roping"),
    (("steer wrestling",), "Steer Wrestling"),
    (("steer roping",), "Steer Roping"),
    (("team roping",), "Team Roping"),
    (("barrel",), "Barrel Racing"),
]

RIDE_OUTCOMES = {"ride": "Ride", "bo": "BO", "dg": "DG", "slap": "SLAP", "mo": "MO"}
RUN_OUTCOMES = {"time": "Time", "nt": "NT"}
_JUDGED_OUTCOME = {"scored": "ride", "buck_off": "bo", "double_grab": "dg", "slapped": "slap", "missed_out": "mo"}
_TIMED_OUTCOME = {"scored": "time", "no_time": "nt"}


def event_label(name, role=""):
    """One name per event for stats; team roping is split into header
    and heeler (they're separate standings)."""
    lower = (name or "").lower()
    label = next((lab for words, lab in _EVENT_NAMES if any(w in lower for w in words)), (name or "").strip().title())
    if label == "Team Roping" and role:
        label += f" ({role})"
    return label


def _rodeo_rows(rodeo_conn, lib_conn):
    """Every finished ride/run in this rodeo by someone in the library:
    [{key, person_id, name, stock_id, stock_text, event, outcome, score,
    out_date, entry_id}]. Team roping gives the header and the heeler a
    run each."""
    lib = {norm(p["name"]): p for p in people(lib_conn)}
    uid = rodeo_uid(rodeo_conn)
    out = []
    for e in rodeo_conn.execute(
            """SELECT en.id, en.draw_animal, en.status, en.score_value, en.updated_at, ev.name as event,
                      ev.scoring_type, ev.is_team, c.name, pc.name as partner
               FROM entries en JOIN rounds r ON r.id = en.round_id JOIN events ev ON ev.id = r.event_id
               JOIN competitors c ON c.id = en.competitor_id
               LEFT JOIN competitors pc ON pc.id = COALESCE(en.partner_id, c.partner_id)
               WHERE TRIM(COALESCE(c.name, '')) != '' AND COALESCE(en.re_ride_taken, 0) = 0"""):
        judged = e["scoring_type"] == "judged"
        outcome = (_JUDGED_OUTCOME if judged else _TIMED_OUTCOME).get(e["status"] or "")
        if not outcome:
            continue
        who = [(e["name"], "Header" if e["is_team"] else "")]
        if e["is_team"] and e["partner"]:
            who.append((e["partner"], "Heeler"))
        stock_text = norm(e["draw_animal"]) if judged else ""
        stock_id = stock_text_id(lib_conn, stock_text) if stock_text else None
        for name, role in who:
            person = lib.get(norm(name))
            if not person:
                continue
            out.append({"key": f"{uid}:{e['id']}:{person['uid']}", "person_id": person["id"], "name": person["name"],
                        "stock_id": stock_id, "stock_text": stock_text, "event": event_label(e["event"], role),
                        "outcome": outcome, "score": e["score_value"] if outcome in ("ride", "time") else None,
                        "out_date": (e["updated_at"] or "")[:10] or datetime.date.today().isoformat(),
                        "entry_id": e["id"]})
    return out


def _rodeo_earnings(rodeo_conn, lib_conn):
    """Money won at this rodeo by people in the library, per event (rounds
    + average; starting earnings aren't money won here). Empty when money
    is off."""
    import money  # here, not at the top: money imports database, which tests point elsewhere
    if not money.enabled():
        return []
    lib = {norm(p["name"]): p for p in people(lib_conn)}
    uid = rodeo_uid(rodeo_conn)
    today = datetime.date.today().isoformat()
    out = []
    for ev in rodeo_conn.execute("SELECT * FROM events").fetchall():
        data = money.event_money(rodeo_conn, ev)
        headers = {r[0] for r in rodeo_conn.execute(
            "SELECT DISTINCT en.competitor_id FROM entries en JOIN rounds r ON r.id = en.round_id WHERE r.event_id = ?",
            (ev["id"],))}
        last = rodeo_conn.execute(
            "SELECT MAX(en.updated_at) FROM entries en JOIN rounds r ON r.id = en.round_id WHERE r.event_id = ?",
            (ev["id"],)).fetchone()[0]
        for row in data["people"]:
            won = round(sum((row["rounds"] or {}).values()) + (row["average"] or 0), 2)
            person = lib.get(norm(row["name"]))
            if won <= 0 or not person:
                continue
            role = ("Header" if row["competitor_id"] in headers else "Heeler") if ev["is_team"] else ""
            out.append({"key": f"{uid}:ev{ev['id']}:{person['uid']}", "person_id": person["id"],
                        "name": person["name"], "event": event_label(ev["name"], role), "amount": won,
                        "out_date": (last or "")[:10] or today})
    return out


def pending_results(rodeo_conn, lib_conn):
    """Contestant results this rodeo would record: {"runs": [...],
    "changed_runs": [{row, have}], "earnings": [...],
    "changed_earnings": [{row, have}]}. Only people already in the
    library, so approve new contestants first."""
    runs_have = {r["source_key"]: r for r in lib_conn.execute("SELECT * FROM runs WHERE source_key IS NOT NULL")}
    money_have = {r["source_key"]: r for r in lib_conn.execute("SELECT * FROM earnings WHERE source_key IS NOT NULL")}
    result = {"runs": [], "changed_runs": [], "earnings": [], "changed_earnings": []}
    for row in _rodeo_rows(rodeo_conn, lib_conn):
        have = runs_have.get(row["key"])
        if not have:
            result["runs"].append(row)
        elif (have["outcome"], have["score"], have["stock_id"], have["person_id"], have["event"]) != (
                row["outcome"], row["score"], row["stock_id"], row["person_id"], row["event"]):
            result["changed_runs"].append({"row": row, "have": have})
    for row in _rodeo_earnings(rodeo_conn, lib_conn):
        have = money_have.get(row["key"])
        if not have:
            result["earnings"].append(row)
        elif abs((have["amount"] or 0) - row["amount"]) > 0.004 or have["event"] != row["event"]:
            result["changed_earnings"].append({"row": row, "have": have})
    return result


def record_results(rodeo_conn, lib_conn, pending):
    """Records everything in pending_results. Returns (runs, earnings)."""
    rodeo = _rodeo_setting(rodeo_conn, "rodeo_name", "")
    for row in pending["runs"]:
        lib_conn.execute(
            """INSERT INTO runs (uid, person_id, stock_id, out_date, rodeo, event, outcome, score, stock_text, source_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (new_uid(), row["person_id"], row["stock_id"], row["out_date"], rodeo, row["event"], row["outcome"],
             row["score"], row["stock_text"], row["key"]))
    for item in pending["changed_runs"]:
        row = item["row"]
        lib_conn.execute("UPDATE runs SET person_id = ?, stock_id = ?, event = ?, outcome = ?, score = ?, stock_text = ? "
                         "WHERE id = ?", (row["person_id"], row["stock_id"], row["event"], row["outcome"], row["score"],
                                          row["stock_text"], item["have"]["id"]))
    for row in pending["earnings"]:
        lib_conn.execute(
            "INSERT INTO earnings (uid, person_id, out_date, rodeo, event, amount, source_key) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (new_uid(), row["person_id"], row["out_date"], rodeo, row["event"], row["amount"], row["key"]))
    for item in pending["changed_earnings"]:
        row = item["row"]
        lib_conn.execute("UPDATE earnings SET amount = ?, event = ? WHERE id = ?",
                         (row["amount"], row["event"], item["have"]["id"]))
    return (len(pending["runs"]) + len(pending["changed_runs"]),
            len(pending["earnings"]) + len(pending["changed_earnings"]))


def _ride_summary(rows):
    outs = len(rows)
    rides = [r["score"] for r in rows if r["outcome"] == "ride"]
    scores = [s for s in rides if s is not None]
    return {"kind": "ride", "outs": outs, "rides": len(rides),
            "ride_pct": round(100.0 * len(rides) / outs) if outs else None,
            "buckoffs": sum(1 for r in rows if r["outcome"] in BUCKOFFS),
            "high_score": max(scores) if scores else None,
            "avg_score": round(sum(scores) / len(scores), 2) if scores else None}


def _run_summary(rows):
    times = [r["score"] for r in rows if r["outcome"] == "time" and r["score"] is not None]
    return {"kind": "run", "runs": len(rows), "times": len(times),
            "no_times": sum(1 for r in rows if r["outcome"] == "nt"),
            "fastest": min(times) if times else None,
            "avg_time": round(sum(times) / len(times), 2) if times else None}


def _results_summary(rows):
    if any(r["outcome"] in RIDE_OUTCOMES for r in rows):
        return _ride_summary([r for r in rows if r["outcome"] in RIDE_OUTCOMES])
    return _run_summary(rows)


def person_stats(conn, pid, season=None):
    """{"events": [{event, career, season, earnings: {career, season}}],
    "earnings": {career, season}, "rodeos": {career, season}}. Riding
    events: outs, rides, ride_pct, buckoffs, high_score, avg_score (ride
    scores). Timed events: runs, times, no_times, fastest, avg_time.
    Season blocks are None when no season start is set."""
    season = season_start(conn) if season is None else season
    runs = conn.execute("SELECT * FROM runs WHERE person_id = ?", (pid,)).fetchall()
    money_rows = conn.execute("SELECT * FROM earnings WHERE person_id = ?", (pid,)).fetchall()
    in_season = (lambda r: r["out_date"] >= season) if season else (lambda r: False)
    events = sorted({r["event"] for r in runs} | {r["event"] for r in money_rows})
    out = {"events": [], "earnings": {}, "rodeos": {}}
    for ev in events:
        ev_runs = [r for r in runs if r["event"] == ev]
        ev_money = [r for r in money_rows if r["event"] == ev]
        out["events"].append({
            "event": ev,
            "career": _results_summary(ev_runs) if ev_runs else None,
            "season": (_results_summary([r for r in ev_runs if in_season(r)]) if season and ev_runs else None),
            "earnings": {"career": round(sum(r["amount"] for r in ev_money), 2),
                         "season": round(sum(r["amount"] for r in ev_money if in_season(r)), 2) if season else None},
        })
    out["earnings"] = {"career": round(sum(r["amount"] for r in money_rows), 2),
                       "season": round(sum(r["amount"] for r in money_rows if in_season(r)), 2) if season else None}
    rodeo_of = lambda r: _rodeo_of(r)
    out["rodeos"] = {"career": len({rodeo_of(r) for r in list(runs) + list(money_rows)}),
                     "season": len({rodeo_of(r) for r in list(runs) + list(money_rows) if in_season(r)}) if season else None}
    return out


def runs_for(conn, pid):
    return conn.execute("SELECT * FROM runs WHERE person_id = ? ORDER BY out_date DESC, id DESC", (pid,)).fetchall()


def earnings_for(conn, pid):
    return conn.execute("SELECT * FROM earnings WHERE person_id = ? ORDER BY out_date DESC, id DESC", (pid,)).fetchall()
