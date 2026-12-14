"""
Parses RodeoCanada-style draw sheet HTML (a single <table> of rows shaped like:

    EVENT       :SADDLE BRONC
    PERFORMANCE:  #1 6:30PM | THU JUN 25 2026
    1 KYLE WANCHUK | STETTLER AB | C5S 3371 DEVILS SON
    ...
    RR | | C5S 557 ROBINS MESS          <- reserve/re-ride stock, no competitor
                                          <- blank separator row
    PERFORMANCE:  #2 1PM FRI | JUN 26 2026
    ...

Team roping (and any other two-person event) lists the header/roper on one
row with a leading draw number, and the partner on the very next row with
no leading number:

    1 CYLE DENISON | LOGANSPORT LA |
    BRAYLON TRYAN  | LIPAN, TX     |

into a structured, de-duplicated list of events -> rounds -> entries.
"""
import html
import io
import re
from bs4 import BeautifulSoup

PROV_STATE_CODES = {
    # Canadian provinces/territories
    "AB", "BC", "SK", "MB", "ON", "QC", "NS", "NB", "PE", "NL", "YT", "NT", "NU",
    # US states
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT",
    "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI",
    "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
    "MX",
}

# Known scoring type for common CPRA-style events; anything not listed here
# defaults to "judged" and can be changed by the user after import.
TIMED_EVENT_KEYWORDS = [
    "barrel racing", "tie-down roping", "tie down roping", "team roping",
    "steer wrestling", "breakaway roping",
]

NUMBERED_ROW = re.compile(r"^(\d+)\s+(.+)$")


def _clean(text):
    text = html.unescape(text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def fix_hometown(raw):
    """Forces ALL CAPS, while still fixing a missing comma before the
    province/state code (e.g. 'stettler ab' -> 'STETTLER, AB')."""
    raw = _clean(raw)
    if not raw:
        return ""
    if "," in raw:
        parts = [p.strip() for p in raw.split(",") if p.strip()]
        return ", ".join(p.upper() for p in parts)
    tokens = raw.split(" ")
    if len(tokens) >= 2 and tokens[-1].upper() in PROV_STATE_CODES:
        city = " ".join(tokens[:-1])
        code = tokens[-1].upper()
        return f"{city.upper()}, {code}"
    return raw.upper()


def format_name(raw):
    """Forces ALL CAPS for competitor/partner names."""
    return _clean(raw).upper()


def last_name(full_name):
    """Best-effort last name: the final whitespace-separated token. Good
    enough for typical Western names; multi-word surnames (e.g. "Van Der
    Berg") will only capture the final word."""
    full_name = (full_name or "").strip()
    if not full_name:
        return ""
    return full_name.split()[-1]


def format_draw_animal(raw):
    """Forces ALL CAPS for the draw-animal/stock field."""
    return _clean(raw).upper()


def _guess_scoring_type(event_name):
    lower = event_name.lower()
    for kw in TIMED_EVENT_KEYWORDS:
        if kw in lower:
            return "timed"
    return "judged"


def guess_is_team_event(event_name):
    """Whether this event should show a Heeler column and use the
    header/heeler pairing -- based on the event's own name, not on any
    individual competitor's partner link (which can carry over from a
    different event entirely)."""
    return "team roping" in event_name.lower()


def _clean_event_name(raw):
    # "EVENT       :SADDLE BRONC" / "EVENT: BARREL RACING" -> "Saddle Bronc"
    raw = _clean(raw)
    raw = re.sub(r"^EVENT\s*:?\s*", "", raw, flags=re.IGNORECASE)
    return raw.strip().title()


def _clean_round_name(perf_cell, date_cell):
    # "PERFORMANCE:  #1 6:30PM" -> "#1 6:30PM"
    # "SLACK PERF:  #7 SL 9:30AM THU" -> "Slack #7 SL 9:30AM THU"
    perf_cell = _clean(perf_cell)
    is_slack = perf_cell.upper().startswith("SLACK")
    label = re.sub(r"^(SLACK\s+PERF|PERFORMANCE)\s*:?\s*", "", perf_cell, flags=re.IGNORECASE)
    date_cell = _clean(date_cell).title()
    prefix = "Slack" if is_slack else "Perf"
    parts = [p for p in [f"{prefix} {label}".strip(), date_cell] if p]
    return " \u2014 ".join(parts) if parts else (perf_cell or "Round")


def _parse_draw_rows(rows):
    """Core row-classification engine shared by every draw-sheet import
    format (HTML table, Excel sheet, PDF text/OCR lines). Each source
    format only needs to reduce itself to the same shape -- an iterable of
    rows, each row a list of raw cell values left-to-right in source
    column order -- and this applies the same EVENT / PERFORMANCE /
    numbered-row / RR / partner-row rules to all of them, so the parsing
    logic (and any future fix to it) lives in exactly one place.

    Returns the same {"events": [...], "warnings": [...]} shape documented
    on parse_rodeocanada_html below.
    """
    warnings = []
    events_by_name = {}   # upper-name -> event dict (preserves merge across repeated EVENT blocks)
    event_order = []
    current_event = None
    current_round = None
    last_entry = None     # for attaching a team-roping-style partner row

    for row in rows:
        vals = [_clean("" if c is None else str(c)) for c in row]
        first = vals[0] if vals else ""

        if not first:
            # blank separator row
            last_entry = None
            continue

        if first.upper().startswith("EVENT"):
            name = _clean_event_name(first)
            key = name.upper()
            if key not in events_by_name:
                events_by_name[key] = {
                    "name": name,
                    "scoring_type": _guess_scoring_type(name),
                    "rounds": [],
                }
                event_order.append(key)
            current_event = events_by_name[key]
            current_round = None
            last_entry = None
            continue

        if first.upper().startswith("PERFORMANCE") or first.upper().startswith("SLACK PERF"):
            if current_event is None:
                warnings.append(f"Found a round header before any EVENT header: {first!r}")
                continue
            date_cell = vals[1] if len(vals) > 1 else ""
            round_name = _clean_round_name(first, date_cell)
            current_round = {"name": round_name, "entries": []}
            current_event["rounds"].append(current_round)
            last_entry = None
            continue

        if first.upper() == "RR":
            # Reserve / re-ride stock -- no competitor has drawn it yet.
            # Imported as its own entry with a blank name at the bottom
            # of the round (it's already at the bottom of the source
            # sheet, so appending here preserves that), so the
            # scorekeeper can just type the rider's name in once a
            # re-ride actually happens, instead of the stock silently
            # vanishing from the import or "RR" showing as if it were a
            # contestant's name.
            #
            # Cell count varies by source: HTML/xlsx keep a genuinely
            # blank middle (locale) cell, so the stock is always in
            # vals[2] ("RR", "", "stock") -- but a text/PDF line has
            # nothing to hold that blank column open, so the gap either
            # side of it merges into one and the stock lands in vals[1]
            # instead ("RR", "stock"). Prefer vals[2] when present, fall
            # back to vals[1] otherwise, so the stock isn't silently
            # dropped either way.
            if current_round is not None:
                if len(vals) > 2:
                    draw_animal = format_draw_animal(vals[2])
                elif len(vals) > 1:
                    draw_animal = format_draw_animal(vals[1])
                else:
                    draw_animal = ""
                current_round["entries"].append(
                    {
                        "draw_number": None,
                        "name": "",
                        "hometown": "",
                        "draw_animal": draw_animal,
                        "partner": "",
                        "reserve": True,
                    }
                )
            last_entry = None
            continue

        if current_round is None:
            warnings.append(f"Skipped a row with no active round: {vals!r}")
            continue

        hometown = fix_hometown(vals[1]) if len(vals) > 1 else ""
        draw_animal = format_draw_animal(vals[2]) if len(vals) > 2 else ""

        m = NUMBERED_ROW.match(first)
        if m:
            draw_number = int(m.group(1))
            name = format_name(m.group(2))
            entry = {
                "draw_number": draw_number,
                "name": name,
                "hometown": hometown,
                "draw_animal": draw_animal,
                "partner": "",
            }
            current_round["entries"].append(entry)
            last_entry = entry
        else:
            # No leading number -- this is a partner line (team roping etc.)
            # attached to the immediately preceding numbered entry.
            if last_entry is not None and not last_entry["partner"]:
                last_entry["partner"] = format_name(first)
                # A partner's hometown is informational only; competitor
                # roster entry for the partner is created separately at
                # import time so they also get their own competitor record.
                last_entry["partner_hometown"] = hometown
            else:
                warnings.append(f"Unrecognized row (no draw number, no prior entry to attach to): {vals!r}")
            last_entry = None

    events = [events_by_name[k] for k in event_order]
    return {"events": events, "warnings": warnings}


def parse_rodeocanada_html(html_text):
    """
    Returns a dict:
    {
      "events": [
        {
          "name": "Saddle Bronc",
          "scoring_type": "judged",
          "rounds": [
            {
              "name": "#1 6:30PM \u2014 Thu Jun 25 2026",
              "entries": [
                {"draw_number": 1, "name": "Kyle Wanchuk", "hometown": "Stettler, AB",
                 "draw_animal": "C5S 3371 Devils Son", "partner": ""},
                ...
              ]
            },
            ...
          ]
        },
        ...
      ],
      "warnings": [ ... ]  # rows we couldn't confidently classify
    }
    """
    soup = BeautifulSoup(html_text, "html.parser")
    tables = soup.find_all("table")
    if not tables:
        return {"events": [], "warnings": ["No <table> found in the uploaded file."]}

    # Use the largest table -- draw sheets are a single big table, but the
    # page may have small layout tables elsewhere.
    table = max(tables, key=lambda t: len(t.find_all("tr")))
    rows = [[td.get_text() for td in tr.find_all("td")] for tr in table.find_all("tr")]
    return _parse_draw_rows(rows)


def parse_xlsx_draw_sheet(file_bytes):
    """Same draw-sheet shape as the RodeoCanada HTML export, but as an
    Excel workbook -- one worksheet row per source row, one cell per
    column, laid out exactly like the HTML table's <td> cells (col 0:
    EVENT/PERFORMANCE marker or "draw# name", col 1: hometown, col 2:
    draw animal/stock). Uses whichever sheet has the most rows, in case
    the workbook has extra summary/instruction tabs alongside the draw.
    """
    import openpyxl

    try:
        wb = openpyxl.load_workbook(io.BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        return {"events": [], "warnings": [f"Could not read that Excel file: {exc}"]}

    sheet = max(wb.worksheets, key=lambda ws: ws.max_row)
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    # One row per entry with its own EVENT / PERF # / DRAW # columns
    # (the CPRA website's "Rodeo Draw" export).
    table = parse_draw_table(rows)
    if table is not None:
        return table
    result = _parse_draw_rows(rows)
    if result["events"]:
        return result
    # Not a RodeoCanada sheet -- try the simple "day sheet" layout.
    day = parse_day_sheet(wb)
    return day if day["events"] else result


def _draw_table_header(row):
    """Column positions if this row is a draw-table header (EVENT, PERF #,
    DRAW #, NAME, HOMETOWN, STOCK / HEELER NAME, HEELER HOMETOWN), else
    None. Needs at least EVENT, a perf column and NAME."""
    texts = [_cell_text(c).lower() for c in row]
    def find(test):
        return next((i for i, t in enumerate(texts) if t and test(t)), None)
    cols = {
        "event": find(lambda t: t == "event" or t.startswith("event ")),
        "perf": find(lambda t: t.startswith("perf") or t.startswith("performance")),
        "draw": find(lambda t: t.startswith("draw")),
        "name": find(lambda t: t == "name" or t in ("contestant", "contestant name", "rider", "rider name")),
        "hometown": find(lambda t: "hometown" in t and "heeler" not in t),
        "stock": find(lambda t: "stock" in t or ("heeler" in t and "name" in t)),
        "heeler_hometown": find(lambda t: "heeler" in t and "hometown" in t),
    }
    if cols["event"] is None or cols["perf"] is None or cols["name"] is None:
        return None
    return cols


def parse_draw_table(rows):
    """A draw as one flat table, one row per entry:
        EVENT | PERF # | DRAW # | NAME | HOMETOWN | STOCK / HEELER NAME | HEELER HOMETOWN
    Returns None if the rows don't start with that header (so the other
    layouts get a try), otherwise the usual {"events", "warnings"}.

    - Each event's performances become its rounds, named "Perf #N" in
      perf order, each defaulting to round number N (a skipped perf
      leaves a gap rather than renumbering the later ones).
    - In team events the stock column is the heeler's name, with their
      hometown in the last column.
    - "RR" rows (re-ride stock, no name) become blank-name reserve rows
      with their stock, at the bottom of their perf.
    """
    header_at = next((i for i, r in enumerate(rows[:10]) if _draw_table_header(r)), None)
    if header_at is None:
        return None
    cols = _draw_table_header(rows[header_at])
    def cell(vals, key):
        i = cols.get(key)
        return vals[i] if i is not None and i < len(vals) else ""
    events, order, warnings = {}, [], []
    for raw in rows[header_at + 1:]:
        vals = [_cell_text(c) for c in raw]
        if not any(vals):
            continue
        event_name = _clean(cell(vals, "event")).title()
        perf = cell(vals, "perf")
        if not event_name or not perf:
            warnings.append(f"Skipped a row with no event or performance: {vals!r}")
            continue
        key = event_name.upper()
        if key not in events:
            events[key] = {"name": event_name, "scoring_type": _guess_scoring_type(event_name), "rounds": [],
                           "_perfs": {}}
            order.append(key)
        ev = events[key]
        rnd = ev["_perfs"].get(perf.upper())
        if rnd is None:
            m = re.search(r"\d+", perf)
            label = f"#{perf}" if perf.isdigit() else perf.title()
            rnd = {"name": f"Perf {label}", "entries": []}
            if m:
                rnd["round_number"] = int(m.group(0))
            ev["_perfs"][perf.upper()] = rnd
            ev["rounds"].append(rnd)
        draw = cell(vals, "draw")
        name = cell(vals, "name")
        stock = cell(vals, "stock")
        team = guess_is_team_event(event_name)
        if draw.upper() == "RR" or (not name and stock):
            rnd["entries"].append({"draw_number": None, "name": "", "hometown": "",
                                   "draw_animal": "" if team else format_draw_animal(stock), "partner": "",
                                   "reserve": True})
            continue
        if not name:
            warnings.append(f"Skipped a row with no name: {vals!r}")
            continue
        entry = {"draw_number": int(draw) if draw.isdigit() else None, "name": format_name(name),
                 "hometown": fix_hometown(cell(vals, "hometown")), "draw_animal": "", "partner": ""}
        if team:
            entry["partner"] = format_name(stock) if stock else ""
            entry["partner_hometown"] = fix_hometown(cell(vals, "heeler_hometown"))
        else:
            entry["draw_animal"] = format_draw_animal(stock)
        rnd["entries"].append(entry)
    out = []
    for key in order:
        ev = events[key]
        del ev["_perfs"]
        ev["rounds"].sort(key=lambda r: (r.get("round_number") is None, r.get("round_number") or 0))
        for rnd in ev["rounds"]:   # reserve rows at the bottom of their perf
            rnd["entries"].sort(key=lambda e: e["draw_number"] is None)
        out.append(ev)
    if not out:
        return {"events": [], "warnings": warnings or ["No contestants were found in that file."]}
    return {"events": out, "warnings": warnings}


def _cell_text(value):
    return _clean("" if value is None else str(value))


def _day_sheet_header(row):
    """If this row is a day-sheet table header ('#', ..., 'Rider Name',
    'Rider Hometown', 'Bull Name'), returns its column positions:
    {"num", "name", "hometown", "animal"} (hometown/animal may be None).
    The contestant's name is the first column with "name" in it; the
    animal is a later "name" column or one mentioning bull/horse/stock/
    animal/steer/calf."""
    texts = [_cell_text(c).lower() for c in row]
    if "#" not in texts:
        return None
    names = [i for i, t in enumerate(texts) if "name" in t]
    if not names:
        return None
    cols = {"num": texts.index("#"), "name": names[0], "hometown": None, "animal": None}
    for i, t in enumerate(texts):
        if "hometown" in t and cols["hometown"] is None:
            cols["hometown"] = i
        elif i != names[0] and cols["animal"] is None and (
                ("name" in t and i > names[0]) or any(w in t for w in ("bull", "horse", "stock", "animal", "steer", "calf"))):
            cols["animal"] = i
    return cols


def parse_day_sheet(wb):
    """A simple single-event "day sheet" workbook: each round is a title row
    ("Round 1  (Long-Go)") followed by a table with a '#' column, a name
    column, and usually hometown and animal columns. Every tab is read.

    The sheet doesn't say which event it's for, so nothing is guessed: the
    one event comes back with no name and "ask_event": True, and the
    import screen asks the scorekeeper to pick or type it.

    - Rows with no name and no animal (unfilled short-go or re-ride slots)
      are skipped.
    - A "... Re-Rides" table is added to the bottom of its round as blank-
      name reserve rows with their stock, the same as RodeoCanada RR rows,
      so the rider's name is typed in when a re-ride happens.
    - Rounds with nobody drawn yet are left out, with a note.
    """
    notes = []
    rounds = []          # in order
    by_title = {}
    heading = ""
    for ws in wb.worksheets:
        title = None
        cols = None
        for row in ws.iter_rows(values_only=True):
            row = list(row)
            header = _day_sheet_header(row)
            if header:
                cols = header
                base = re.sub(r"\s*re-?rides?$", "", title or "Round", flags=re.IGNORECASE).strip()
                if base.lower() not in by_title:       # so an empty round still gets its note
                    by_title[base.lower()] = {"name": base, "entries": []}
                    rounds.append(by_title[base.lower()])
                continue
            texts = [_cell_text(c) for c in row]
            filled = [t for t in texts if t]
            if not filled:
                continue
            num = texts[cols["num"]] if cols and cols["num"] < len(texts) else ""
            if cols and re.fullmatch(r"\d+", num or ""):
                pick = lambda key: texts[cols[key]] if cols[key] is not None and cols[key] < len(texts) else ""  # noqa: E731
                name, home, animal = pick("name"), pick("hometown"), pick("animal")
                if not name and not animal:
                    continue
                is_rerides = bool(title and re.search(r"re-?rides?$", title, re.IGNORECASE))
                base = re.sub(r"\s*re-?rides?$", "", title or "Round", flags=re.IGNORECASE).strip()
                rnd = by_title.get(base.lower())
                if rnd is None:
                    rnd = by_title[base.lower()] = {"name": base, "entries": []}
                    rounds.append(rnd)
                if is_rerides:
                    rnd["entries"].append({"draw_number": None, "name": "", "hometown": "",
                                           "draw_animal": format_draw_animal(animal), "partner": "",
                                           "reserve": True})
                else:
                    rnd["entries"].append({"draw_number": int(num), "name": format_name(name),
                                           "hometown": fix_hometown(home), "draw_animal": format_draw_animal(animal),
                                           "partner": ""})
                continue
            if len(filled) == 1:
                # A one-cell row: a round title ("Round 1  (Long-Go)"),
                # or the sheet's own heading lines.
                text = re.sub(r"\s+", " ", filled[0])
                if re.match(r"^(round|go|perf|performance|slack|short|long|final)", text, re.IGNORECASE):
                    title, cols = text, None
                elif not heading and text.lower() != "day sheet":
                    heading = text
    for rnd in rounds:
        if not any(e["name"] for e in rnd["entries"]):
            notes.append(f"{rnd['name']} has no contestants drawn yet, so it was left out.")
    rounds = [r for r in rounds if any(e["name"] for e in r["entries"])]
    if not rounds:
        return {"events": [], "warnings": notes or ["No contestants were found in that file."]}
    return {
        "events": [{"name": "", "scoring_type": "", "rounds": rounds, "ask_event": True, "heading": heading}],
        "warnings": [],
        "notes": notes,
    }


_MULTISPACE = re.compile(r"\s{2,}")
_HEADER_LINE = re.compile(r"^(EVENT|PERFORMANCE|SLACK\s+PERF)\b", re.IGNORECASE)


def _split_text_line(line):
    """Turns one line of flat text into cell values. Last-resort fallback
    only: both real PDF text and OCR'd pages normally go through the
    coordinate-based path instead (see _rows_from_word_lines). This is
    reached only if pdfplumber can't produce a word list for a page that
    does have text. These
    source draw sheets use literal "|" column separators even in their
    plain-text renderings (matching the HTML version), so that's the
    primary split. Failing that, fixed-width sheets (e.g. the CPRA
    format) align columns with genuine runs of 2+ spaces -- but EVENT/
    PERFORMANCE/SLACK PERF header lines are deliberately kept as a single
    cell even when a wide gap happens to land right after the keyword
    (e.g. "EVENT     :SADDLE BRONC"), since those have their own
    dedicated regex-based cleanup (_clean_event_name/_clean_round_name)
    that expects the whole line, not just the word "EVENT" with the
    actual event name split off into a second cell."""
    line = line.strip()
    if not line:
        return []
    if "|" in line:
        return [cell.strip() for cell in line.split("|")]
    if _HEADER_LINE.match(line):
        return [line]
    return [cell.strip() for cell in _MULTISPACE.split(line)]


def _group_words_into_lines(words, y_tolerance=2.0):
    """Groups pdfplumber's extract_words() output into visual lines by
    vertical position ("top"), each already sorted left to right. Small
    y_tolerance absorbs the sub-point variation between words that are
    visually on the same line but not pixel-identical (mixed fonts,
    superscripts, rounding) -- without it, two words meant to be read as
    one line could get split into separate "lines" over a fraction of a
    point of difference."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w["top"], w["x0"]))
    lines = []
    current = [ordered[0]]
    current_top = ordered[0]["top"]
    for w in ordered[1:]:
        if abs(w["top"] - current_top) <= y_tolerance:
            current.append(w)
        else:
            lines.append(sorted(current, key=lambda w: w["x0"]))
            current = [w]
            current_top = w["top"]
    lines.append(sorted(current, key=lambda w: w["x0"]))
    return lines


def _typical_word_gap(word_lines):
    """The median horizontal gap between consecutive words across every
    multi-word line on the page -- a stand-in for "how wide is one
    ordinary space in this document," used as the baseline a real
    column gutter has to clearly exceed (see _gutter_threshold).
    Computed once for the whole page (not per line) since a single
    short line doesn't have enough gaps of its own to give a reliable
    estimate, and a genuine word-spacing rhythm is consistent across an
    entire fixed-width sheet regardless of any one row's content."""
    gaps = []
    for words in word_lines:
        for i in range(len(words) - 1):
            gaps.append(words[i + 1]["x0"] - words[i]["x1"])
    if not gaps:
        return 6.0  # sane fallback for a page with almost no multi-word lines
    gaps.sort()
    return gaps[len(gaps) // 2]


def _gutter_threshold(typical_gap):
    """A column gutter is any gap meaningfully wider than this page's
    typical word-to-word spacing (see _typical_word_gap) -- 2.2x (or at
    least 6 points more, for a very tight typical_gap) tolerates a
    slightly-wider-than-usual space without mistaking it for a gutter."""
    return max(typical_gap * 2.2, typical_gap + 6)


def _learn_column_anchors(word_lines, typical_gap):
    """Finds the x-position where each column after the first starts, by
    looking at where the numbered competitor rows break on a wide gap.

    Fixed-width draw sheets (e.g. the CPRA format) start every column at
    the same x on every row -- LOCALE and STOCK sit at identical
    positions down the whole page. Most rows have a clear wide gap
    before each column, so those rows reveal where the columns are; the
    anchors then let _split_words_into_cells split the few rows where a
    long name or hometown leaves almost no gap at all.

    A position only counts as a column if at least half the numbered
    rows (and at least 3) break there, so one odd row can't invent a
    column. Returns [] when there aren't enough numbered rows to learn
    from, in which case splitting falls back to gaps alone."""
    threshold = _gutter_threshold(typical_gap)
    merge_tol = max(typical_gap / 2, 2.0)
    counts = {}
    numbered_rows = 0
    for words in word_lines:
        if not words or not words[0]["text"].isdigit():
            continue
        numbered_rows += 1
        seen = set()
        for a, b in zip(words, words[1:]):
            if b["x0"] - a["x1"] > threshold:
                x = b["x0"]
                key = next((k for k in counts if abs(k - x) <= merge_tol), x)
                if key not in seen:
                    counts[key] = counts.get(key, 0) + 1
                    seen.add(key)
    if numbered_rows < 3:
        return []
    needed = max(3, numbered_rows * 0.5)
    return sorted(k for k, c in counts.items() if c >= needed)


def _split_words_into_cells(words, typical_gap, anchors=()):
    """Splits one line's words into cells using each word's actual
    x-coordinate rather than counting spaces in already-rendered text.
    extract_text()'s character-grid rendering can collapse a genuine
    column gutter to a single space once a long name or hometown eats
    most of it, but the words' real positions on the page never
    overlap, so working from the coordinates sidesteps that.

    A new cell starts before a word when either:
      - the gap before it is wider than a normal space (see
        _gutter_threshold), or
      - it is the first word at or past a learned column anchor (see
        _learn_column_anchors) -- this catches a column that starts
        only one ordinary space after the previous column's text.
    """
    if not words:
        return []
    if len(words) == 1:
        return [words[0]["text"]]
    threshold = _gutter_threshold(typical_gap)
    # Half a space of slack: a word starting a hair left of the anchor
    # (rounding, kerning) still counts as starting that column.
    tol = typical_gap / 2
    cells = []
    current = [words[0]["text"]]
    for a, b in zip(words, words[1:]):
        gap = b["x0"] - a["x1"]
        crosses_anchor = any(a["x0"] < anchor - tol <= b["x0"] for anchor in anchors)
        if gap > threshold or crosses_anchor:
            cells.append(" ".join(current))
            current = [b["text"]]
        else:
            current.append(b["text"])
    cells.append(" ".join(current))
    return cells


def _line_pitch(word_lines):
    """The usual vertical distance from one line to the next on this page
    (the median), used to spot blank separator rows: any step clearly
    bigger than this means one or more empty lines sat in between."""
    steps = [
        b[0]["top"] - a[0]["top"]
        for a, b in zip(word_lines, word_lines[1:])
        if b[0]["top"] - a[0]["top"] > 0
    ]
    if not steps:
        return None
    steps.sort()
    return steps[len(steps) // 2]


# Report furniture printed on every page of CPRA-style PDF listings. None
# of it is draw data, so it's dropped before row classification instead
# of piling up as "skipped row" warnings on the review screen.
_BOILERPLATE_LINES = [
    # Page header: "11:09:27 21 Jul 2025 ... PAGE 1". The page number is
    # not required to be digits because OCR often misreads it ("PAGE i").
    re.compile(r"^\d{1,2}:\d{2}:\d{2}\b.*\bPAGE\b", re.IGNORECASE),
    re.compile(r"^\(RM\d+\)", re.IGNORECASE),                               # report ID line
    re.compile(r"^CONTESTANT\b", re.IGNORECASE),                            # column header row
    re.compile(r"^\*+\s*END OF REPORT\s*\*+$", re.IGNORECASE),
]


def _is_boilerplate(line_text):
    line_text = _clean(line_text)
    return any(p.match(line_text) for p in _BOILERPLATE_LINES)


def _rows_from_word_lines(word_lines):
    """Turns one page's positioned words (already grouped into lines, each
    sorted left to right) into the row/cell shape _parse_draw_rows
    expects. Shared by real PDF text (pdfplumber word boxes) and scanned
    pages (Tesseract word boxes), so both get the same column logic.

    Blank separator rows are inferred from vertical spacing: a step
    clearly bigger than the page's usual line pitch means an empty line
    sat in between."""
    rows = []
    typical_gap = _typical_word_gap(word_lines)
    anchors = _learn_column_anchors(word_lines, typical_gap)
    pitch = _line_pitch(word_lines)
    prev_top = None
    for line_words in word_lines:
        top = line_words[0]["top"]
        if pitch and prev_top is not None and top - prev_top > pitch * 1.5:
            rows.append([])
        prev_top = top
        full_text = " ".join(w["text"] for w in line_words)
        if _is_boilerplate(full_text):
            continue
        if "|" in full_text:
            rows.append([c.strip() for c in full_text.split("|")])
        elif _HEADER_LINE.match(full_text):
            rows.append([full_text])
        else:
            rows.append(_split_words_into_cells(line_words, typical_gap, anchors))
    return rows


def parse_pdf_draw_sheet(file_bytes):
    """Same draw-sheet shape again, from a PDF. Tries normal text
    extraction first (fast, exact, no external binaries needed); any page
    that comes back with little or no text is assumed to be a scanned
    image and is rasterized + OCR'd instead. Returns the same
    {"events", "warnings"} shape, with an added note in "warnings" for any
    page that needed OCR (OCR is never as reliable as real text, so it's
    worth flagging which pages to double-check on the review screen).
    """
    import pdfplumber

    ocr_pages = []
    rows = []
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page_num, page in enumerate(pdf.pages, start=1):
                text = page.extract_text(layout=True) or ""
                if len(text.strip()) < 20:
                    # Little to no extractable text -- likely a scanned
                    # image page. Fall back to OCR for this page only.
                    ocr_lines = _ocr_pdf_page(file_bytes, page_num)
                    if ocr_lines is None:
                        return {
                            "events": [],
                            "warnings": [
                                f"Page {page_num} appears to be a scanned image and OCR is not "
                                "available on this machine (Tesseract OCR + Poppler must be "
                                "installed separately -- see README)."
                            ],
                        }
                    ocr_pages.append(page_num)
                    rows.extend(_rows_from_word_lines(ocr_lines))
                    rows.append([])
                    continue

                # Real (non-OCR) text: work entirely from pdfplumber's word
                # coordinates. Columns are split by each word's actual
                # x-position (see _split_words_into_cells), and blank
                # separator rows are found from the vertical spacing
                # between lines (see _line_pitch). The layout text is NOT
                # paired up line-by-line with the word lines: its blank
                # lines don't follow the spacing consistently, so pairing
                # by count could silently shift rows. Falls back to the
                # old space-counting split (_split_text_line) if
                # pdfplumber can't produce a usable word list, so a
                # coordinate-extraction hiccup never takes down the
                # whole page's import.
                try:
                    words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
                    word_lines = _group_words_into_lines(words)
                except Exception:
                    word_lines = None

                if not word_lines:
                    for line in text.splitlines():
                        if _is_boilerplate(line):
                            continue
                        rows.append(_split_text_line(line))
                else:
                    rows.extend(_rows_from_word_lines(word_lines))
                rows.append([])  # blank separator between pages, mirrors blank rows in the source
    except Exception as exc:
        return {"events": [], "warnings": [f"Could not read that PDF: {exc}"]}

    result = _parse_draw_rows(rows)
    if ocr_pages:
        pages_str = ", ".join(str(p) for p in ocr_pages)
        result["warnings"].insert(
            0,
            f"Page(s) {pages_str} had no extractable text and were read using OCR instead -- "
            "double-check names, hometowns, and stock on the review screen before importing, "
            "since OCR is never as reliable as the original text.",
        )
    return result


def _ocr_pdf_page(file_bytes, page_num):
    """Rasterizes a single PDF page and runs Tesseract OCR on it, returning
    positioned words grouped into lines (the same shape
    _group_words_into_lines produces for real PDF text) so scanned pages
    go through the same coordinate-based column splitting.

    Uses --psm 6 ("one uniform block of text"): Tesseract's default page
    segmentation treats each column of a draw sheet as its own block and
    reads them one after another (all names, then all hometowns, then
    all stock), which destroys the rows. Lines come from Tesseract's own
    block/paragraph/line numbering.

    Returns None (rather than raising) if either Poppler (needed to
    rasterize the page) or the Tesseract binary itself isn't installed on
    this machine, so the caller can give a clear one-time-setup message
    instead of a crash."""
    try:
        import pytesseract
        from pdf2image import convert_from_bytes
        from pdf2image.exceptions import PDFInfoNotInstalledError
    except ImportError:
        return None
    try:
        images = convert_from_bytes(file_bytes, first_page=page_num, last_page=page_num, dpi=300)
    except PDFInfoNotInstalledError:
        return None
    if not images:
        return None
    try:
        data = pytesseract.image_to_data(
            images[0], config="--psm 6", output_type=pytesseract.Output.DICT
        )
    except pytesseract.TesseractNotFoundError:
        return None

    lines = {}
    for i, text in enumerate(data["text"]):
        text = (text or "").strip()
        if not text:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(
            {
                "text": text,
                "x0": data["left"][i],
                "x1": data["left"][i] + data["width"][i],
                "top": data["top"][i],
            }
        )
    word_lines = [sorted(ws, key=lambda w: w["x0"]) for ws in lines.values()]
    word_lines.sort(key=lambda ws: min(w["top"] for w in ws))
    return word_lines
