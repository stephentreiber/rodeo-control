import sqlite3
import os

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rodeo_data.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS competitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    hometown TEXT DEFAULT '',
    sponsor TEXT DEFAULT '',
    partner TEXT DEFAULT '',
    partner_id INTEGER,
    draw_animal TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY(partner_id) REFERENCES competitors(id)
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    scoring_type TEXT NOT NULL DEFAULT 'judged',
    is_team INTEGER NOT NULL DEFAULT 0,
    position INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS rounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY(event_id) REFERENCES events(id)
);

CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id INTEGER NOT NULL,
    competitor_id INTEGER NOT NULL,
    draw_order INTEGER NOT NULL DEFAULT 0,
    draw_number INTEGER,
    draw_animal TEXT,
    score_value REAL,
    penalty REAL NOT NULL DEFAULT 0,
    penalty_note TEXT NOT NULL DEFAULT '',
    pending_penalty REAL NOT NULL DEFAULT 0,
    pending_penalty_note TEXT NOT NULL DEFAULT '',
    pending_score REAL,
    status TEXT NOT NULL DEFAULT 'pending',
    re_ride_taken INTEGER NOT NULL DEFAULT 0,
    is_reserve INTEGER NOT NULL DEFAULT 0,
    entry_no INTEGER NOT NULL DEFAULT 1,
    partner_id INTEGER,
    updated_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY(round_id) REFERENCES rounds(id),
    FOREIGN KEY(competitor_id) REFERENCES competitors(id)
);

CREATE TABLE IF NOT EXISTS whos_up (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    entry_id INTEGER,
    guest_id INTEGER,
    FOREIGN KEY(entry_id) REFERENCES entries(id),
    FOREIGN KEY(guest_id) REFERENCES guests(id)
);

CREATE TABLE IF NOT EXISTS guests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    hometown TEXT DEFAULT '',
    sponsor TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    position INTEGER DEFAULT 0,
    created_at TEXT DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS fifty_fifty (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    total TEXT DEFAULT '',
    winning_number TEXT DEFAULT '',
    updated_at TEXT DEFAULT (datetime('now'))
);

-- Money won (see money.py). A paytable is a named, reusable list of
-- places: fixed dollar amounts, or percentages of a purse that's entered
-- wherever the paytable is used.
CREATE TABLE IF NOT EXISTS paytables (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'fixed',   -- 'fixed' ($ per place) or 'percent' (% of purse)
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS paytable_places (
    paytable_id INTEGER NOT NULL,
    place INTEGER NOT NULL,
    value REAL NOT NULL,
    PRIMARY KEY (paytable_id, place),
    FOREIGN KEY(paytable_id) REFERENCES paytables(id)
);
-- What each event pays: one row per round number, plus round_number 0
-- for the average. purse is only used by percent paytables.
CREATE TABLE IF NOT EXISTS event_payouts (
    event_id INTEGER NOT NULL,
    round_number INTEGER NOT NULL,
    paytable_id INTEGER NOT NULL,
    purse REAL,
    PRIMARY KEY (event_id, round_number),
    FOREIGN KEY(event_id) REFERENCES events(id),
    FOREIGN KEY(paytable_id) REFERENCES paytables(id)
);
-- Earnings a contestant brings into this event (e.g. season earnings at
-- a finals), added on top of round and average money.
CREATE TABLE IF NOT EXISTS starting_earnings (
    event_id INTEGER NOT NULL,
    competitor_id INTEGER NOT NULL,
    amount REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (event_id, competitor_id),
    FOREIGN KEY(event_id) REFERENCES events(id),
    FOREIGN KEY(competitor_id) REFERENCES competitors(id)
);
-- Library updates (see library.py) the operator chose to skip for this
-- rodeo, so they don't keep coming back.
CREATE TABLE IF NOT EXISTS library_dismissed (
    key TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS judge_scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry_id INTEGER NOT NULL,
    judge_seat INTEGER NOT NULL,
    rider_score REAL,
    stock_score REAL,
    outcome TEXT,
    submitted_at TEXT DEFAULT (datetime('now')),
    FOREIGN KEY(entry_id) REFERENCES entries(id),
    UNIQUE(entry_id, judge_seat)
);
"""

DEFAULT_SETTINGS = {
    "rodeo_name": "My Rodeo",
    "export_folder": os.path.join(os.path.dirname(os.path.abspath(__file__)), "exports"),
    "live_event_id": "",
    "active_round_number": "",
    "names_field_limit": "10",
    "hide_contestant_panel": "",
    "judge_count": "2",
    # Blank by default for each -- falls back to "Judge N" wherever
    # shown (see _judge_names in app.py). Lets the scorekeeper see who
    # actually hasn't submitted at a glance instead of an anonymous
    # seat number, and lets judges confirm they picked the right seat.
    "judge_name_1": "",
    "judge_name_2": "",
    "judge_name_3": "",
    "judge_name_4": "",
    # Off by default -- video review isn't available at every rodeo, so
    # the VR code in the quick-entry score field only works once this is
    # explicitly turned on (see scoring.parse_score_input).
    "enable_video_review": "",
    # Which preset from THEME_PRESETS (see app.py) the main app's theme
    # uses -- a full raw color picker was tried and removed once
    # already (see the dead-settings cleanup below), so this reintroduces
    # customization as a small set of curated, pre-tested combinations
    # instead, each chosen to stay legible against the app's fixed dark
    # surfaces and to stay clearly distinct from the fixed semantic
    # colors (danger red, success green, warning/penalty gold) so a
    # theme choice can never be mistaken for one of those.
    "color_preset": "yellow",
    # Money won (paytables, round/average money, money leaderboards).
    # Off by default: with it off, no money shows anywhere and the money
    # XML files are written with every tag present but blank.
    "money_enabled": "",
    "money_split_unclaimed": "1",
    # Which association's payout rules apply: "cpra" or "prca" (see
    # money.rulebook).
    "money_rulebook": "cpra",
}


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_conn()

    # Rename the pre-generalization "royalty" table to "guests" if an
    # earlier build already created and populated it -- must happen
    # before the schema script below, since CREATE TABLE IF NOT EXISTS
    # "guests" would otherwise create an empty guests table first and
    # make this rename look already-done, silently losing that data.
    existing_tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "guests" not in existing_tables and "royalty" in existing_tables:
        conn.execute("ALTER TABLE royalty RENAME TO guests")

    conn.executescript(SCHEMA)
    conn.execute("INSERT OR IGNORE INTO whos_up (id, entry_id) VALUES (1, NULL)")
    conn.execute("INSERT OR IGNORE INTO fifty_fifty (id, total, winning_number) VALUES (1, '', '')")
    for k, v in DEFAULT_SETTINGS.items():
        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
    # Lightweight migration for databases created before draw_number existed.
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(entries)")]
    if "draw_number" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN draw_number INTEGER")
    if "draw_animal" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN draw_animal TEXT")
    if "penalty" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN penalty REAL NOT NULL DEFAULT 0")
    # Lightweight migration for databases created before judge-flagged timed-
    # event penalties existed (barrier, one heel, etc. -- see judge_score.html
    # and scoring.TIMED_PENALTY_BUTTONS). penalty_note is a human-readable
    # breakdown of what's already folded into `penalty` (e.g. "Barrier +10"),
    # kept separate from the numeric total so the scorekeeper can see WHY a
    # penalty exists, not just how big it is. pending_penalty/_note hold a
    # penalty a judge flagged on their own device before the scorekeeper has
    # typed a time for that run yet -- add_penalty (and the scorekeeper's own
    # same-device staging) both require an existing scored entry to add on
    # top of, but a judge's device has no way to know if a time is typed and
    # not yet saved, so this has to persist server-side instead. It gets
    # folded into score_value/penalty automatically the moment a real time is
    # saved for that entry (see quick_score/score_entry).
    if "penalty_note" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN penalty_note TEXT NOT NULL DEFAULT ''")
    if "pending_penalty" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN pending_penalty REAL NOT NULL DEFAULT 0")
    if "pending_penalty_note" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN pending_penalty_note TEXT NOT NULL DEFAULT ''")
    # A judged (roughstock) entry a judge flagged for Video Review (see
    # scoring.TOKEN_MAP's "VR" entry) holds its computed rider+stock
    # total here instead of in score_value while status='video_review'
    # -- unlike Re-Ride, VR defaults to NOT counting on the leaderboard
    # yet, since a review often confirms the score but sometimes
    # changes it. resolve_video_review moves this into score_value once
    # the scorekeeper confirms the review didn't change anything.
    if "pending_score" not in cols:
        conn.execute("ALTER TABLE entries ADD COLUMN pending_score REAL")

    # Cleanup for installs that ran the brief window where the main
    # app's colors were customizable (theme_color_primary/accent/tint).
    # That control was removed -- colors are just fixed in style.css's
    # :root now -- so these are dead settings; delete them if present
    # rather than leaving orphaned rows around.
    conn.execute("DELETE FROM settings WHERE key IN ('theme_color_primary', 'theme_color_accent', 'theme_color_tint')")

    # Same cleanup for the Announcer Screen's own three-color palette --
    # it now follows the main app's Theme Color preset for its accent
    # (outlines/headers) and has a fixed background/text (near-black and
    # white, for legibility from across a room), so these three are dead
    # settings too.
    conn.execute(
        "DELETE FROM settings WHERE key IN ('announcer_color_bg', 'announcer_color_accent', 'announcer_color_text')"
    )

    comp_cols = [r["name"] for r in conn.execute("PRAGMA table_info(competitors)")]
    if "partner_id" not in comp_cols:
        conn.execute("ALTER TABLE competitors ADD COLUMN partner_id INTEGER")

    round_cols = [r["name"] for r in conn.execute("PRAGMA table_info(rounds)")]
    if "locked" not in round_cols:
        conn.execute("ALTER TABLE rounds ADD COLUMN locked INTEGER NOT NULL DEFAULT 0")

    # Lightweight migration for databases created before Guests existed --
    # whos_up needs a second pointer alongside entry_id so it can point at
    # either a competitor's draw entry OR a guest roster record, never
    # both (whichever is set last wins; the other side is always cleared).
    whos_up_cols = [r["name"] for r in conn.execute("PRAGMA table_info(whos_up)")]
    if "guest_id" not in whos_up_cols:
        conn.execute("ALTER TABLE whos_up ADD COLUMN guest_id INTEGER")
        # Carry over the live pointer from the old column name, if any --
        # the column itself is left in place rather than dropped (simpler
        # and safer than DROP COLUMN across SQLite versions) but is dead
        # from here on; nothing else reads it.
        if "royalty_id" in whos_up_cols:
            conn.execute("UPDATE whos_up SET guest_id = royalty_id WHERE royalty_id IS NOT NULL")

    event_cols2 = [r["name"] for r in conn.execute("PRAGMA table_info(events)")]
    if "is_team" not in event_cols2:
        conn.execute("ALTER TABLE events ADD COLUMN is_team INTEGER NOT NULL DEFAULT 0")

    # Lightweight migration for databases created before judges could mark
    # a non-numeric outcome (Buck Off, No Score, DQ) instead of a rider/
    # stock score.
    judge_score_cols = [r["name"] for r in conn.execute("PRAGMA table_info(judge_scores)")]
    if "outcome" not in judge_score_cols:
        conn.execute("ALTER TABLE judge_scores ADD COLUMN outcome TEXT")

    # Groundwork for the scorekeeper's upcoming "take the re-ride" control:
    # a re-ride still carries a real rider score (judges submit one, and
    # the cowboy can choose to keep it), but if the re-ride is taken that
    # score needs to come off the leaderboard -- while the stock score
    # stays, since stock contractors are judged independently of the
    # rider. This flag is unused by anything yet; it's here so that
    # piece doesn't need its own migration later.
    entry_cols2 = [r["name"] for r in conn.execute("PRAGMA table_info(entries)")]
    # Re-ride stock rows ("RR" in a draw: an animal with nobody on it yet).
    # While nobody is put on it, the row doesn't hold up the round being
    # complete (round money). Set on import, or by the RR button on the
    # draw sheet. Older rodeos: a blank-name row with no draw number is
    # exactly what an imported RR row looks like, so mark those.
    if "is_reserve" not in entry_cols2:
        conn.execute("ALTER TABLE entries ADD COLUMN is_reserve INTEGER NOT NULL DEFAULT 0")
        conn.execute(
            """UPDATE entries SET is_reserve = 1
               WHERE draw_number IS NULL AND score_value IS NULL
                 AND competitor_id IN (SELECT id FROM competitors WHERE TRIM(COALESCE(name, '')) = '')"""
        )
        entry_cols2.append("is_reserve")
    if "re_ride_taken" not in entry_cols2:
        conn.execute("ALTER TABLE entries ADD COLUMN re_ride_taken INTEGER NOT NULL DEFAULT 0")
        # Backfill from the event NAME, not from any competitor's partner
        # link -- a competitor's partner_id is a property of that person
        # and can carry over from a totally different event (e.g. someone
        # who ropes team and also runs tie-down), so it's not a safe signal
        # for "is this event itself a team event."
        conn.execute("UPDATE events SET is_team = 1 WHERE UPPER(name) LIKE '%TEAM ROPING%'")

    # Double entries and per-entry team partners (see results.py):
    #   entry_no   -- which of a contestant's entries in the event this is
    #                 (1, 2), for events that allow entering twice. Their
    #                 "(2)" stays "(2)" through every round.
    #   partner_id -- the heeler (partner) on THIS entry, so one header can
    #                 rope with two heelers, or the reverse. NULL falls back
    #                 to the competitor's own partner link.
    entry_cols3 = [r["name"] for r in conn.execute("PRAGMA table_info(entries)")]
    if "entry_no" not in entry_cols3:
        conn.execute("ALTER TABLE entries ADD COLUMN entry_no INTEGER NOT NULL DEFAULT 1")
    if "partner_id" not in entry_cols3:
        conn.execute("ALTER TABLE entries ADD COLUMN partner_id INTEGER")
        # Existing team entries take their header's current partner.
        conn.execute(
            """UPDATE entries SET partner_id =
                   (SELECT c.partner_id FROM competitors c WHERE c.id = entries.competitor_id)
               WHERE round_id IN (SELECT r.id FROM rounds r JOIN events ev ON ev.id = r.event_id
                                  WHERE ev.is_team = 1)"""
        )

    # Rodeo all-around (see money.all_around): NULL = guess from the event
    # name, 1 = counts, 0 = doesn't.
    ev_cols_aa = [r["name"] for r in conn.execute("PRAGMA table_info(events)")]
    if "all_around" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN all_around INTEGER")
    # Short-go rule (see money.short_go_transfer): the round number that is
    # this event's short go, or NULL = rule off.
    if "short_go_round" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN short_go_round INTEGER")
    # short_go_round now just says which round is the short go;
    # short_go_moves switches on moving unearned average places to it.
    # Events that had the rule on keep it on.
    if "short_go_moves" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN short_go_moves INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE events SET short_go_moves = 1 WHERE short_go_round IS NOT NULL")
    # Purse split (see money.purse_plan): one winning purse for the event,
    # divided between the go-rounds and the average by CPRA rule IV.I.
    if "purse_split" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN purse_split INTEGER NOT NULL DEFAULT 0")
    if "winning_purse" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN winning_purse REAL")
    # Custom leaderboard fields (see custom_fields.py): an event's own
    # templates; NULL = use the rodeo's (settings custom_a / custom_b).
    if "custom_a" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN custom_a TEXT")
    if "custom_b" not in ev_cols_aa:
        conn.execute("ALTER TABLE events ADD COLUMN custom_b TEXT")

    # When average money pays (see money.py): NULL = after the event's last
    # round; a number = after that round; average_pays_live = 1 means it
    # pays live, updating as scores come in.
    event_cols3 = [r["name"] for r in conn.execute("PRAGMA table_info(events)")]
    if "average_pays_after" not in event_cols3:
        conn.execute("ALTER TABLE events ADD COLUMN average_pays_after INTEGER")
    if "average_pays_live" not in event_cols3:
        conn.execute("ALTER TABLE events ADD COLUMN average_pays_live INTEGER NOT NULL DEFAULT 0")

    # Lightweight migration for databases created before event ordering existed.
    event_cols = [r["name"] for r in conn.execute("PRAGMA table_info(events)")]
    if "position" not in event_cols:
        conn.execute("ALTER TABLE events ADD COLUMN position INTEGER DEFAULT 0")
        rows = conn.execute("SELECT id FROM events ORDER BY created_at").fetchall()
        for i, r in enumerate(rows):
            conn.execute("UPDATE events SET position = ? WHERE id = ?", (i, r["id"]))

    # Best-effort link any partner references that are still just free text
    # (manually-typed partner names, or data from before partner_id existed)
    # to an actual competitor record by exact name match, so hometown etc.
    # can be looked up for team roping exports. Cheap and idempotent, so it
    # just runs every startup rather than needing its own migration flag.
    #
    # Sets BOTH sides of the link -- a competitor whose partner_id already
    # correctly points here, but who was never pointed back to (e.g. from
    # an older version of this backfill that only set one direction), gets
    # repaired here too, not just brand-new unlinked text.
    unlinked = conn.execute(
        "SELECT id, partner FROM competitors WHERE partner_id IS NULL AND partner != ''"
    ).fetchall()
    for row in unlinked:
        match = conn.execute(
            "SELECT id, partner_id FROM competitors WHERE UPPER(name) = UPPER(?) AND id != ?",
            (row["partner"], row["id"]),
        ).fetchone()
        if match and (not match["partner_id"] or match["partner_id"] == row["id"]):
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (match["id"], row["id"]))
            conn.execute("UPDATE competitors SET partner_id = ? WHERE id = ?", (row["id"], match["id"]))

    conn.commit()
    conn.close()
    os.makedirs(DEFAULT_SETTINGS["export_folder"], exist_ok=True)


def get_setting(key, default=""):
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()
    conn.close()
