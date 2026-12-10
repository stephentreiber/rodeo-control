"""Custom leaderboard fields: custom_a and custom_b.

The operator builds each one from chips (Manage -> Custom Fields), e.g.
"CONTESTANT on STOCK - SCORE". A template is stored as text:

    {name} on {stock_name:title} - {score}

- {key} is a chip; {key:title} outputs it in Title Case (stored data stays
  in capitals).
- The text in front of a chip belongs to that chip and is left out when
  the chip is empty, so "{name} on {stock} - {score}" gives "JOHN SMITH -
  8.45" for a timed event (no stock) and just "JOHN SMITH" before a score.
  Text after the last chip shows only if something before it did.
- One pair of templates serves the round and the aggregate leaderboards;
  chips a board doesn't have (stock on the aggregate, total/heads on a
  round) are simply empty there.

The rodeo-wide templates are settings custom_a / custom_b; an event can
override either (events.custom_a / custom_b; NULL = use the rodeo's).
"""
import re

import importer
import library
import results

# key: (label, title-case allowed)
CHIPS = {
    "name": ("Name", True),
    "lastname": ("Last name", True),
    "hometown": ("Hometown", True),
    "sponsor": ("Sponsor", True),
    "heeler": ("Heeler", True),
    "heeler_hometown": ("Heeler hometown", True),
    "draw": ("Draw #", False),
    "stock": ("Stock (full)", False),
    "stock_name": ("Stock name", True),
    "brand": ("Brand", False),
    "contractor": ("Contractor", True),
    "contractor_code": ("Contractor code", False),
    "rank": ("Rank", False),
    "score": ("Score / time", False),
    "total": ("Aggregate total", False),
    "heads": ("Heads", False),
    "money": ("Money", False),
    "total_money": ("Total money", False),
}

_TOKEN = re.compile(r"\{([a-z_]+)(?::(title))?\}")


_CLOSERS = ")]}>\"'”"


def parse(template):
    """[(before, key, title, after)]. Text between two chips belongs to the
    chip after it, except closing brackets/quotes at its start, which
    close the chip before it; text after the last chip belongs to that
    chip. So "{name} ({hometown}) - {score}" drops "(" and ")" with an
    empty hometown and " - " with no score. Unknown keys are kept as plain
    text so a typo shows in the preview instead of vanishing."""
    tokens, pos, pending = [], 0, ""
    for m in _TOKEN.finditer(template or ""):
        text = pending + template[pos:m.start()]
        pending = ""
        if m.group(1) in CHIPS:
            tokens.append([text, m.group(1), bool(m.group(2)), ""])
        else:
            pending = text + m.group(0)
        pos = m.end()
    trailing = pending + (template or "")[pos:]
    if not tokens:
        return []
    for prev, cur in zip(tokens, tokens[1:]):
        text = cur[0]
        n = len(text) - len(text.lstrip(_CLOSERS))
        prev[3], cur[0] = text[:n], text[n:]
    tokens[-1][3] += trailing
    return [tuple(t) for t in tokens]


def render(template, values):
    out = []
    for before, key, title, after in parse(template):
        value = (values.get(key) or "").strip()
        if not value:
            continue
        if title and CHIPS[key][1]:
            value = title_case(value, hometown=key in ("hometown", "heeler_hometown"))
        out.append((before if out else before.lstrip()) + value + after)
    return "".join(out).strip()


# ---------------------------------------------------------------- Title Case

_KEEP_UPPER = {"II", "III", "IV"}


def _title_word(word):
    if not word or any(ch.isdigit() for ch in word):
        return word                                   # brands, codes, "(2)"
    if word.upper() in _KEEP_UPPER:
        return word.upper()
    if "-" in word:
        return "-".join(_title_word(w) for w in word.split("-"))
    for sep in ("'", "’"):
        if sep in word:
            head, _, tail = word.partition(sep)
            if len(head) == 1:                        # O'BRIEN -> O'Brien
                return head.upper() + sep + _title_word(tail)
            return _title_word(head) + sep + tail.lower()   # NOLAN'S -> Nolan's
    if "." in word.strip("."):                        # J.R. -> J.R.
        return ".".join(w.capitalize() for w in word.split("."))
    low = word.lower()
    if low.startswith("mc") and len(low) > 2:         # MCKENZIE -> McKenzie
        return "Mc" + low[2:].capitalize()
    return low.capitalize()


def title_case(text, hometown=False):
    """"JOHN MCKENZIE" -> "John McKenzie". In a hometown, a short last part
    after a comma (the province / state) stays in capitals: "Ponoka, AB"."""
    if hometown and "," in text:
        place, _, region = text.rpartition(",")
        region = region.strip()
        keep = region if len(region) <= 3 else title_case(region)
        return f"{title_case(place)}, {keep}"
    return " ".join(_title_word(w) for w in text.split(" "))


# ---------------------------------------------------------------- values for a row

def row_values(r, score_text, total_text="", lib_conn=None):
    """{chip key: text} for one round or aggregate leaderboard row (the
    dicts xml_export builds: results rows plus money_text / total_text).
    score_text is what the board shows as the score; total_text the
    aggregate total (blank on a round board)."""
    label = r.get("entry_label", "")
    partner = r.get("partner") or ""
    if partner:
        name = f"{r['name']}/{partner}"
        lastname = f"{importer.last_name(r['name'])}/{importer.last_name(partner)}"
    else:
        name = results.with_label(r["name"], label)
        lastname = results.with_label(importer.last_name(r["name"]), label)
    v = {
        "name": name, "lastname": lastname,
        "hometown": r.get("hometown") or "", "sponsor": r.get("sponsor") or "",
        "heeler": partner, "heeler_hometown": (r.get("partner_hometown") or "") if partner else "",
        "draw": str(r["draw_number"]) if r.get("draw_number") not in (None, "") else "",
        "stock": r.get("draw_animal") or "",
        "rank": results.place_label(r),
        "score": score_text or "",
        "total": total_text or "",
        "heads": str(r["head"]) if r.get("head") not in (None, "") else "",
        "money": r.get("money_text") or "",
        "total_money": r.get("total_text") or "",
    }
    contractor = brand = stock_name = ""
    if v["stock"]:
        codes = library.contractor_codes(lib_conn) if lib_conn else []
        contractor, brand, stock_name = library.parse_stock(v["stock"], codes)
    v.update(contractor_code=contractor, brand=brand, stock_name=stock_name,
             contractor=(library.contractor_name(lib_conn, contractor) if (lib_conn and contractor) else "") or contractor)
    return v


# ---------------------------------------------------------------- which template

def templates_for(conn, event_row):
    """(template_a, template_b) for an event: its own override, else the
    rodeo's."""
    def setting(key):
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return (row["value"] if row else "") or ""
    out = []
    for key in ("custom_a", "custom_b"):
        own = event_row[key] if (event_row is not None and key in event_row.keys()) else None
        out.append(own if own is not None else setting(key))
    return tuple(out)
