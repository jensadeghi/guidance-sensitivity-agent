"""Management-change timeline: CEO, CFO and head of IR.

Sources, in order of trust:
 1. data/<TICKER>/management.csv (hand-checked; columns: date,role,person,event,source)
 2. 8-K Item 5.02 filings (officer appointments/departures), parsed for CEO/CFO sentences
 3. The "Investor Contact" block at the foot of each earnings release (proxy for who runs IR)
"""
from __future__ import annotations

import re

import pandas as pd
import warnings
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

from . import edgar

ROLE_PAT = {
    "CEO": r"chief executive officer|\bCEO\b",
    "CFO": r"chief financial officer|\bCFO\b|principal financial officer",
    "IR": r"investor relations",
}
EVENT_PAT = r"appoint\w*|named|promot\w*|resign\w*|depart\w*|step(ped|ping)? down|retire\w*|terminat\w*|succeed\w*|transition\w*|interim|will serve|hired|join\w*"


def from_502(filings, limit_chars=6000) -> pd.DataFrame:
    rows = []
    for f in filings:
        if "5.02" not in (f.items or ""):
            continue
        try:
            html = edgar.fetch_doc(f.url)
        except Exception:
            continue
        text = re.sub(r"\s+", " ", BeautifulSoup(html, "lxml").get_text(" "))  # noqa
        i = text.lower().find("item 5.02")
        body = text[i: i + limit_chars] if i >= 0 else text[:limit_chars]
        for s in re.split(r"(?<=\.)\s+(?=[A-Z])", body):
            for role in ("CEO", "CFO"):
                rm = re.search(ROLE_PAT[role], s, re.I)
                if not rm:
                    continue
                before = s[max(0, rm.start() - 45): rm.start()]
                if re.search(r"(served|serving|serves|previously|formerly|experience|employment|service|advisor to|adviser to|to the|reporting to)\b[^.]{0,30}$", before, re.I):
                    continue
                after = s[rm.end(): rm.end() + 80]
                # the role must be what someone is taking or leaving, not a passing mention
                if not (re.search(r"\b(as|become|becomes|serve as|named|appointed|promoted to|interim|join\w* the company as)\b[^.]{0,25}$", before, re.I)
                        or re.search(r"^[^.]{0,40}\b(resign\w*|depart\w*|step(s|ped)? down|retire\w*|conclude\w*|will remain)\b", after, re.I)
                        or re.search(r"(resign\w*|depart\w*|step(s|ped)? down|retire\w*|conclude\w*) (from )?(his|her|their) (role|position)s? as[^.]{0,30}$", before, re.I)):
                    continue
                nm = re.search(r"(?:Mr\.|Ms\.|Mrs\.|Dr\.)\s+([A-Z][a-zA-Z\-']+)|([A-Z]\.? ?[A-Z][a-z]+ (?:[A-Z]\. )?[A-Z][a-zA-Z\-']+)(?= (?:will|has|was|is|as|to|notified))", s)
                person = (nm.group(1) or nm.group(2)) if nm else ""
                rows.append(dict(date=f.filed, role=role, person=person, event=s[:350], source=f.url))
                break
    df = pd.DataFrame(rows)
    if len(df):
        df = df.drop_duplicates(["date", "role"])
    return df


def ir_contacts(releases: list[tuple[str, str, str]]) -> pd.DataFrame:
    """releases: (filed, url, html). Returns the IR contact named in each release, with changes flagged."""
    rows = []
    for filed, url, html in releases:
        text = re.sub(r"\s+", " ", BeautifulSoup(html, "lxml").get_text(" "))  # noqa
        m = re.search(r"investor (relations )?contacts?:?\s*(.{0,120})", text, re.I)
        if not m:
            continue
        chunk = m.group(2)
        nm = re.search(r"([A-Z][a-z]+(?: [A-Z]\.)? [A-Z][a-zA-Z'\-]+)", chunk)
        if nm and not re.search(r"Investor|Relations|Media|Contact|Health|Inc", nm.group(1)):
            rows.append(dict(date=filed, person=nm.group(1), source=url))
    df = pd.DataFrame(rows)
    if not len(df):
        return df
    df["changed"] = df["person"] != df["person"].shift()
    return df


def timeline(manual: pd.DataFrame | None, auto502: pd.DataFrame, ir: pd.DataFrame) -> pd.DataFrame:
    parts = []
    if manual is not None and len(manual):
        parts.append(manual.assign(origin="manual"))
    if len(auto502):
        a = auto502.copy()
        if manual is not None and len(manual):
            md = pd.to_datetime(manual.date)
            keep = []
            for _, r in a.iterrows():
                near = manual[(manual.role == r.role) & ((md - pd.Timestamp(r.date)).abs() <= pd.Timedelta(days=20))]
                keep.append(len(near) == 0)
            a = a[keep]
        parts.append(a.assign(origin="8-K 5.02"))
    if len(ir):
        ch = ir[ir["changed"]].copy()
        if manual is not None and len(manual):
            known = set(manual[manual.role == "IR"].person)
            ch = ch[~ch.person.isin(known)]
        ch["role"] = "IR"
        ch["event"] = "Investor contact on earnings release: " + ch["person"]
        parts.append(ch[["date", "role", "person", "event", "source"]].assign(origin="release IR contact"))
    if not parts:
        return pd.DataFrame(columns=["date", "role", "person", "event", "source", "origin"])
    df = pd.concat(parts, ignore_index=True).sort_values(["date", "role"]).reset_index(drop=True)
    return df


def in_seat(manual: pd.DataFrame | None, role: str, when: str) -> str:
    """Who held `role` on date `when`, according to the manual table (rows with event starting 'start')."""
    if manual is None or not len(manual):
        return ""
    m = manual[(manual.role == role) & (manual.event.str.lower().str.startswith("start")) & (manual.date <= when)]
    if not len(m):
        return ""
    return m.sort_values("date").iloc[-1]["person"]
