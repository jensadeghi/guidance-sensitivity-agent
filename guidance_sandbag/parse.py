"""Turn earnings-release HTML into (a) guidance statements and (b) reported actuals.

Everything here is heuristic. Each extracted row carries the source snippet so it can be audited,
and data/<TICKER>/guidance_overrides.csv / actuals_overrides.csv win over anything parsed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict, field
from datetime import date

import warnings

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from .metrics import METRICS

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"], 1)}

NUM = r"\(?-?\$?\s?\(?\d[\d,]*(?:\.\d+)?\)?"
SCALE = r"(?:\s?(billion|million|thousand|bn|mm|m|b|k)\b)?"
PCT = r"(?:\s?(%|percent|bps|basis points))?"
ONE = rf"({NUM}){SCALE}{PCT}"
RANGE_RE = re.compile(
    rf"(?:between\s+)?{ONE}\s*(?:to|and|-|–|—|through)\s*{ONE}", re.I)
POINT_RE = re.compile(
    rf"(approximately|about|roughly|around|at least|more than|greater than|over|in excess of|up to|at most|less than|of|to be|=)\s+{ONE}", re.I)

GUIDE_CUE = re.compile(
    r"\b(expects?|expected|expecting|outlook|guidance|guiding|anticipates?|projects?|projected|forecasts?|"
    r"reaffirm\w*|reiterat\w*|rais\w+|increas\w+ (its|our|the) (full[- ]year )?(guidance|outlook)|now sees|targets?)\b", re.I)


@dataclass
class Guide:
    filed: str
    source: str
    metric: str
    fiscal_year: int
    period: str  # FY or Q1..Q4
    low: float | None
    high: float | None
    qualifier: str = ""
    snippet: str = ""
    method: str = ""

    @property
    def mid(self):
        vals = [v for v in (self.low, self.high) if v is not None]
        return sum(vals) / len(vals) if vals else None

    def row(self):
        d = asdict(self)
        d["mid"] = self.mid
        return d


@dataclass
class Actual:
    metric: str
    fiscal_year: int
    period: str  # Q1..Q4 or FY
    value: float
    source: str
    method: str = ""


# ---------------------------------------------------------------- number helpers

def to_number(tok: str) -> float | None:
    t = tok.strip()
    neg = "(" in t and ")" in t or t.startswith("-") or "$-" in t.replace(" ", "")
    t = re.sub(r"[^\d.]", "", t)
    if not t or t == ".":
        return None
    try:
        v = float(t)
    except ValueError:
        return None
    return -v if neg else v


def scale_factor(word: str | None, default_scale: float) -> float:
    """Return multiplier to $ millions."""
    if not word:
        return default_scale
    w = word.lower()
    return {"billion": 1000, "bn": 1000, "b": 1000, "million": 1, "mm": 1, "m": 1, "thousand": 0.001, "k": 0.001}.get(w, default_scale)


def normalise(metric: str, raw: float, scale_word: str | None, pct_word: str | None, default_scale: float, ctx: str) -> float | None:
    kind = METRICS[metric]["kind"]
    if kind == "pct":
        if pct_word and pct_word.lower() in ("bps", "basis points"):
            return None  # a change in bps, not a level
        return raw if 0 < abs(raw) < 250 else None
    if pct_word and pct_word.lower() in ("%", "percent"):
        return None  # a growth rate, not a level
    if kind == "eps":
        return raw if abs(raw) < 100 else None
    if kind == "count":
        m = {"billion": 1e9, "million": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}.get((scale_word or "").lower(), 1)
        return raw * m
    # usd
    if scale_word is None and default_scale == 1 and re.search(r"\bbillions?\b", ctx, re.I) and abs(raw) < 200:
        return raw * 1000
    return raw * scale_factor(scale_word, default_scale)


def table_scale(text: str) -> float:
    t = text.lower()
    if re.search(r"in thousands|\(\$?000s?\)|\$ in 000", t):
        return 0.001
    if re.search(r"in billions", t):
        return 1000
    return 1.0


# ---------------------------------------------------------------- html → structures

def html_to_tables_and_text(html: str):
    soup = BeautifulSoup(html, "lxml")
    for s in soup(["script", "style"]):
        s.decompose()
    tables = []
    for t in soup.find_all("table"):
        rows = []
        for tr in t.find_all("tr"):
            raw = [c.get_text(" ", strip=True).replace("\xa0", " ") for c in tr.find_all(["td", "th"])]
            cells = []
            pending = ""
            for c in raw:
                if c in ("", "$"):
                    continue
                if c in ("(", "($", "$(", "$ ("):
                    pending = "("
                    continue
                if c in (")", ")%", "%)", "%") and cells:
                    cells[-1] += c
                    continue
                cells.append(pending + c)
                pending = ""
            if cells:
                rows.append(cells)
        # context: text immediately before the table
        prev = []
        for sib in t.find_all_previous(string=True, limit=40):
            s = sib.strip()
            if s:
                prev.append(s)
            if sum(len(p) for p in prev) > 500:
                break
        tables.append(dict(rows=rows, before=" ".join(reversed(prev)), el=t))
    full = re.sub(r"\s+", " ", soup.get_text(" ")).replace("\xa0", " ")
    for t in soup.find_all("table"):
        t.replace_with(soup.new_string(" [TABLE] "))
    text = re.sub(r"\s+", " ", soup.get_text(" ")).replace("\xa0", " ")
    for t in tables:
        t["all"] = " ".join(" ".join(r) for r in t["rows"])
    return tables, text, full


def sentences(text: str):
    return [s.strip() for s in re.split(r"(?<=[.;])\s+(?=[A-Z•●◦\-“\"])|\s[•●▪◦]\s|”\s", text) if len(s.strip()) > 20]


def label_metric(label: str):
    low = label.lower()
    for m, cfg in METRICS.items():
        for pat in cfg["label"]:
            if re.search(pat, label, re.I):
                if cfg.get("exclude") and re.search(cfg["exclude"], low, re.I):
                    break
                return m
    return None


def find_year(ctx: str, fallback: int) -> int:
    m = re.search(r"(?:full[- ]year|fiscal(?: year)?|FY|year)\s*'?(20\d\d)\b", ctx, re.I) or \
        re.search(r"\b(20\d\d)\s+(?:full[- ]year\s+)?(?:outlook|guidance|financial outlook)", ctx, re.I) or \
        re.search(r"\bFY'?(\d\d)\b", ctx)
    if m:
        y = int(m.group(1))
        return y + 2000 if y < 100 else y
    return fallback


def find_period(ctx: str) -> str:
    m = re.search(r"\b(first|second|third|fourth)[- ]quarter(?: of)? (?:20\d\d|fiscal)", ctx, re.I) or \
        re.search(r"\b(Q[1-4])\s?'?(?:20)?\d\d\b", ctx)
    if m and not re.search(r"full[- ]year|fiscal year|for the year", ctx, re.I):
        g = m.group(1).lower()
        return {"first": "Q1", "second": "Q2", "third": "Q3", "fourth": "Q4"}.get(g, g.upper())
    return "FY"


# ---------------------------------------------------------------- guidance

def _vals_from_cells(metric, cells, scale, ctx, keep_positions=False):
    """Return list of normalised numbers from table cells after the label.

    keep_positions=True puts NaN where a cell could not be read so column order is preserved."""
    vals = []
    for c in cells:
        for mm in re.finditer(ONE, c, re.I):
            raw = to_number(mm.group(1))
            if raw is None:
                continue
            v = normalise(metric, raw, mm.group(2), mm.group(3), scale, ctx + " " + c)
            if v is not None:
                vals.append(v)
            elif keep_positions:
                vals.append(float("nan"))
            if keep_positions:
                break  # one number per cell keeps columns aligned
    return vals


ALL_LABELS = re.compile("|".join(p for c in METRICS.values() for p in c["label"]), re.I)
RELATIVE = re.compile(r"^\s*(range\s*,?\s*)?(less|more|higher|lower|greater|fewer|above|below|better|worse)\b|^\s*(year[- ]over[- ]year|yoy|increase|decrease|improvement)", re.I)
ACTUAL_CUE = re.compile(r"for the (quarter|three months|year|nine months|six months) ended|in the quarter|year[- ]over[- ]year|\bYoY\b|compared (to|with) the prior", re.I)
STRONG_CUE = re.compile(r"\b(expects?|outlook|guidance|projects?|anticipat\w+|forecast\w*|now sees|reaffirm\w*|reiterat\w*)\b", re.I)
HALF = re.compile(r"(high|upper|low|lower|bottom|top)[- ]end\b|\b(mid-?point|middle)\b", re.I)
BULLET_BLOCK = re.compile(r"((?:Full[- ]Year|FY|Fiscal(?: Year)?)\s*'?(20\d\d)\s+(?:Financial\s+)?(?:Outlook|Guidance)[^•●▪◦]{0,80})((?:\s*[•●▪◦][^•●▪◦]{5,400})+)", re.I)


def _expand_bullets(text: str) -> str:
    """'Full Year 2022 Outlook • MLR near the midpoint of 84%-86% • ...' → one sentence per bullet,
    each restating the header so the guidance cue and the year travel with it."""
    def rep(m):
        head = m.group(1).strip()
        bullets = [b.strip() for b in re.split(r"[•●▪◦]", m.group(3)) if b.strip()]
        return " " + " ".join(f"{head}: expects {b.rstrip('.')}." for b in bullets) + " "
    return BULLET_BLOCK.sub(rep, text)


def extract_guidance(html: str, filed: str, source: str) -> list[Guide]:
    tables, text, _ = html_to_tables_and_text(html)
    fy_fallback = int(filed[:4])
    out: list[Guide] = []

    # (a) outlook tables
    for t in tables:
        flat = " ".join(" ".join(r) for r in t["rows"][:5])
        ctx = t["before"][-300:] + " " + flat
        own = re.search(r"outlook|guidance|forecast|\blow\b[^|]{0,40}\bhigh\b", flat, re.I)
        near = re.search(r"outlook|guidance|forecast", t["before"][-150:], re.I)
        if not (own or near) or re.search(r"three months ended|six months ended|nine months ended", flat, re.I):
            continue
        if not own and re.search(r"\bQ[1-4]\b|quarter|\bactual\b|year ended", flat, re.I):
            continue
        year = find_year(ctx, fy_fallback)
        period = find_period(ctx)
        scale = table_scale(ctx + " " + t["all"])
        n_low = len(re.findall(r"\blow\b", flat, re.I))
        for r in t["rows"]:
            m = label_metric(r[0])
            if not m:
                continue
            vals = _vals_from_cells(m, r[1:], scale * (0.001 if re.search(r"in thousands", r[0], re.I) and scale == 1 else 1), ctx)
            if not vals:
                continue
            prior = ""
            cells_txt = " ".join(r[1:])
            if re.search(r"(^|\s)(>|≥|at least|greater than)\s*\$?", cells_txt, re.I) and len(vals) <= 2:
                out.append(Guide(filed, source, m, year, period, vals[-1], None, "floor", " | ".join(r)[:300], "table"))
                continue
            if len(vals) >= 2:
                # Low/High pairs: when a table shows prior-year actuals and/or prior guidance next to the
                # current range, the current range is the right-most pair.
                lo, hi = vals[-2], vals[-1]
                if len(vals) >= 4 and (n_low >= 2 or len(vals) % 2 == 0):
                    prior = f"prior range {vals[-4]}-{vals[-3]}"
            else:
                lo = hi = vals[0]
            if lo > hi:
                lo, hi = hi, lo
            out.append(Guide(filed, source, m, year, period, lo, hi, prior, " | ".join(r)[:300], "table"))

    # (b) sentences
    for s in sentences(_expand_bullets(text)):
        if not GUIDE_CUE.search(s) or "[TABLE]" in s:
            continue
        if ACTUAL_CUE.search(s) and not STRONG_CUE.search(s):
            continue
        year = find_year(s, fy_fallback)
        period = find_period(s)
        for m, cfg in METRICS.items():
            for pat in cfg["label"]:
                km = re.search(pat, s, re.I)
                if not km:
                    continue
                if cfg.get("exclude") and re.search(cfg["exclude"], s[max(0, km.start() - 15): km.end() + 15], re.I):
                    break
                # cue must be close to the metric mention
                window = s[max(0, km.start() - 160): km.end() + 60]
                if not (GUIDE_CUE.search(window) and STRONG_CUE.search(s)):
                    break
                tail = s[km.end(): km.end() + 160]
                nxt = ALL_LABELS.search(tail, 3)
                if nxt:
                    tail = tail[: nxt.start()]
                if ACTUAL_CUE.search(tail):
                    break
                rm = RANGE_RE.search(tail)
                pm = POINT_RE.search(tail)
                lo = hi = None
                qual = ""
                if rm and (not pm or rm.start() <= pm.start() + 25):
                    a, b = to_number(rm.group(1)), to_number(rm.group(4))
                    sa = rm.group(2) or rm.group(5)
                    sb = rm.group(5) or rm.group(2)
                    pa = rm.group(3) or rm.group(6)
                    pb = rm.group(6) or rm.group(3)
                    if a is None or b is None:
                        break
                    if re.search(r"loss", tail[: rm.start()] + km.group(0), re.I) and cfg["kind"] in ("usd", "eps"):
                        a, b = -abs(a), -abs(b)
                    dsc = 0.001 if re.search(r"in thousands", tail[: rm.start()], re.I) else 1.0
                    lo = normalise(m, a, sa, pa, dsc, s)
                    hi = normalise(m, b, sb, pb, dsc, s)
                    if lo is not None and hi is not None and lo > hi:
                        lo, hi = hi, lo
                    hm = HALF.search(tail[: rm.start()])
                    if hm and lo is not None and hi is not None:
                        mid = (lo + hi) / 2
                        if hm.group(2):
                            lo = hi = mid
                            qual = "midpoint of range"
                        elif hm.group(1).lower() in ("high", "upper", "top"):
                            lo, qual = mid, "high half of range"
                        else:
                            hi, qual = mid, "low half of range"
                elif pm:
                    if RELATIVE.search(tail[pm.end():]):
                        break
                    a = to_number(pm.group(2))
                    if a is None:
                        break
                    if re.search(r"loss", tail[: pm.start()] + km.group(0), re.I) and cfg["kind"] in ("usd", "eps"):
                        a = -abs(a)
                    q = pm.group(1).lower()
                    dsc = 0.001 if re.search(r"in thousands", tail[: pm.start()], re.I) else 1.0
                    v = normalise(m, a, pm.group(3), pm.group(4), dsc, s)
                    if v is None:
                        break
                    if q in ("at least", "more than", "greater than", "over", "in excess of"):
                        lo, hi, qual = v, None, "floor"
                    elif q in ("up to", "at most", "less than"):
                        lo, hi, qual = None, v, "ceiling"
                    else:
                        lo = hi = v
                        qual = "point"
                if lo is None and hi is None:
                    break
                if cfg["kind"] == "count" and any(v is not None and (1990 <= v <= 2100 or v < 1000) for v in (lo, hi)):
                    break
                out.append(Guide(filed, source, m, year, period, lo, hi, qual, s[:400], "sentence"))
                break
    return dedupe_guides(out)


REAFFIRM = re.compile(r"(reaffirm\w*|reiterat\w*|maintain\w*|confirm\w*|unchanged)\W+(?:\w+\W+){0,6}(guidance|outlook)|(guidance|outlook)\W+(?:\w+\W+){0,4}(reaffirmed|reiterated|unchanged|maintained)", re.I)


def reaffirms(html: str) -> bool:
    _, text, _ = html_to_tables_and_text(html)
    return bool(REAFFIRM.search(text))


def dedupe_guides(gs: list[Guide]) -> list[Guide]:
    """Prefer table rows over sentences; keep one row per (metric, year, period)."""
    def rank(g):
        if g.method == "table":
            return 3
        return 2 if re.search(r"guidance|outlook|forecast", g.snippet, re.I) else 1
    best: dict = {}
    for g in gs:
        k = (g.metric, g.fiscal_year, g.period)
        cur = best.get(k)
        if cur is None or rank(g) > rank(cur):
            best[k] = g
    return list(best.values())


# ---------------------------------------------------------------- reported period

ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}


def reported_period(text: str, fy_end_month: int = 12):
    """Map the release to the fiscal (year, quarter) it reports.

    Looks first at the headline ("Fourth Quarter and Full Year 2025 Results"), then at
    'three months ended <Month> <d>, <yyyy>' anywhere in the release (tables included)."""
    head = text[:1500]
    m = re.search(r"\b(first|second|third|fourth)[- ]quarter(?: and (?:full[- ]year|fiscal(?: year)?))?(?: fiscal)?(?: year)? (20\d\d)", head, re.I) or \
        re.search(r"\bQ([1-4])\s?(?:FY)?'?(20\d\d)\b", head)
    if m:
        q = ORD.get(m.group(1).lower(), None) or int(m.group(1))
        fy = int(m.group(2))
        return fy, f"Q{q}", None
    m = re.search(r"(?:three months|quarter) ended\s+([A-Z][a-z]+)\s+\d{1,2},?\s+(20\d\d)", text, re.I)
    if not m:
        return None
    mon = MONTHS.get(m.group(1).lower())
    if not mon:
        return None
    yr = int(m.group(2))
    shift = (mon - fy_end_month) % 12
    q = (shift - 1) // 3 + 1 if shift else 4
    fy = yr if mon <= fy_end_month else yr + 1
    return fy, f"Q{q}", date(yr, mon, 28)


def extract_actuals(html: str, source: str, fy_end_month: int = 12) -> list[Actual]:
    tables, text, full = html_to_tables_and_text(html)
    per = reported_period(full, fy_end_month)
    if not per:
        return []
    fy, q, _ = per
    out: dict = {}
    for t in tables:
        head = " ".join(" ".join(r) for r in t["rows"][:4])
        ctx = t["before"][-300:] + " " + head
        if re.search(r"outlook|guidance", head, re.I) or (re.search(r"\blow\b", head, re.I) and re.search(r"\bhigh\b", head, re.I)):
            continue
        has_q = re.search(r"three months|quarter", head, re.I)
        has_y = re.search(r"year ended|twelve months|full year|nine months|six months", head, re.I)
        scale = table_scale(ctx + " " + t["all"])
        for r in t["rows"]:
            m = label_metric(r[0])
            if not m or (m, q) in out:
                continue
            vals = _vals_from_cells(m, r[1:], scale, ctx, keep_positions=True)
            if not vals or vals[0] != vals[0]:
                continue
            if METRICS[m]["kind"] == "count" and (vals[0] < 10000 or 1990 <= vals[0] <= 2100):
                continue
            if has_q or not has_y:
                out[(m, q)] = Actual(m, fy, q, vals[0], source, "release-table:" + r[0][:60])
                if q == "Q4" and has_q and has_y and len(vals) >= 3 and vals[2] == vals[2] and (m, "FY") not in out:
                    out[(m, "FY")] = Actual(m, fy, "FY", vals[2], source, "release-table:" + r[0][:60])
    return list(out.values())
