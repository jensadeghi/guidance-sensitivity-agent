"""Thin, cached client for SEC EDGAR (submissions, filing indexes, exhibits, XBRL company facts).

SEC asks automated clients to send a descriptive User-Agent with a contact address and to stay
under 10 requests/second. Set SEC_USER_AGENT, e.g. "Your Name you@example.com".
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import requests

UA = os.environ.get("SEC_USER_AGENT", "guidance-sensitivity-agent/0.1 research-tool admin@example.com")
CACHE = Path(os.environ.get("GUIDANCE_CACHE", Path.home() / ".cache" / "guidance-sensitivity-agent"))
_MIN_INTERVAL = 0.15
_last = [0.0]


def _get(url: str, binary: bool = False, cache: bool = True):
    key = CACHE / re.sub(r"[^A-Za-z0-9._-]+", "_", url.split("://", 1)[-1])
    if cache and key.exists():
        return key.read_bytes() if binary else key.read_text(errors="replace")
    wait = _MIN_INTERVAL - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    for attempt in range(4):
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip, deflate"}, timeout=60)
        _last[0] = time.time()
        if r.status_code in (429, 503):
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        break
    else:
        r.raise_for_status()
    if cache:
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_bytes(r.content)
    return r.content if binary else r.text


def get_json(url: str, cache: bool = True):
    return json.loads(_get(url, cache=cache))


def ticker_to_cik(ticker: str) -> tuple[int, str]:
    data = get_json("https://www.sec.gov/files/company_tickers.json")
    for row in data.values():
        if row["ticker"].upper() == ticker.upper():
            return int(row["cik_str"]), row["title"]
    raise SystemExit(f"Ticker {ticker} not found in SEC company_tickers.json")


@dataclass
class Filing:
    form: str
    accession: str
    filed: str  # YYYY-MM-DD
    report_date: str
    items: str
    primary_doc: str
    cik: int

    @property
    def folder(self) -> str:
        return f"https://www.sec.gov/Archives/edgar/data/{self.cik}/{self.accession.replace('-', '')}"

    @property
    def url(self) -> str:
        return f"{self.folder}/{self.primary_doc}"


def submissions(cik: int) -> dict:
    # Refresh daily: the submissions file changes whenever the company files.
    return get_json(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", cache=False)


def list_filings(cik: int, forms=("8-K",), since: str = "1900-01-01") -> list[Filing]:
    sub = submissions(cik)
    blocks = [sub["filings"]["recent"]]
    for f in sub["filings"].get("files", []):
        blocks.append(get_json(f"https://data.sec.gov/submissions/{f['name']}"))
    out = []
    for b in blocks:
        for i, form in enumerate(b["form"]):
            if form not in forms or b["filingDate"][i] < since:
                continue
            out.append(Filing(form, b["accessionNumber"][i], b["filingDate"][i], b.get("reportDate", [""] * len(b["form"]))[i],
                              b.get("items", [""] * len(b["form"]))[i], b["primaryDocument"][i], cik))
    out.sort(key=lambda f: f.filed)
    return out


def filing_documents(f: Filing) -> list[dict]:
    idx = get_json(f"{f.folder}/index.json")
    return idx["directory"]["item"]


def exhibit_types(f: Filing) -> list[tuple[str, str]]:
    """(document name, type) pairs from the filing's -index.htm page, e.g. ('pr.htm', 'EX-99.1')."""
    html = _get(f"{f.folder}/{f.accession}-index.htm")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S | re.I):
        href = re.search(r'href="[^"]*/([^/"]+\.html?)"', row, re.I)
        cells = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        typ = next((c for c in cells if re.fullmatch(r"(EX-\d+(\.\d+)?|8-K(/A)?)", c)), None)
        if href and typ:
            out.append((href.group(1), typ))
    return out


def earnings_release(f: Filing) -> tuple[str, str] | None:
    """Return (url, html) of the press-release exhibit (EX-99.x) of an Item 2.02 8-K.

    Prefers EX-99.1, then other EX-99.x, skipping slide decks (which repeat guidance in a looser form)."""
    try:
        docs = exhibit_types(f)
    except requests.HTTPError:
        return None
    ex = [(n, t) for n, t in docs if t.startswith("EX-99")]
    ex.sort(key=lambda x: (x[1] != "EX-99.1", bool(re.search(r"present|slide|deck", x[0], re.I)), x[1]))
    for name, _ in ex:
        url = f"{f.folder}/{name}"
        html = _get(url)
        if re.search(r"three months ended|quarter|outlook|guidance", html, re.I):
            return url, html
    return None


def company_facts(cik: int) -> dict:
    return get_json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json", cache=False)


def fetch_doc(url: str) -> str:
    return _get(url)
