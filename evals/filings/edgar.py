"""Collect earnings press releases (8-K item 2.02, exhibit 99) from SEC EDGAR."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from .store import Store

UNIVERSE = Path(__file__).parent / "universe.txt"
# Never collected or traded. See the experiment spec.
EXCLUDED = {"AMZN"}
SECONDS_BETWEEN_REQUESTS = 0.25  # SEC allows at most 10 requests a second.


def load_universe(path: Path = UNIVERSE) -> list[str]:
    lines = (line.split("#")[0] for line in path.read_text(encoding="utf-8").splitlines())
    return [t for line in lines for t in line.upper().split() if t not in EXCLUDED]


def html_to_text(html: str) -> str:
    """Flatten a release to text, keeping each table row on one line."""
    # SEC wraps each document in a few lines of its own (type, file name).
    start = re.search(r"<html\b", html, re.IGNORECASE)
    soup = BeautifulSoup(html[start.start():] if start else html, "lxml")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    # A table that holds other tables is page layout: keep its cells as blocks.
    for table in [t for t in soup.find_all("table") if t.find("table")]:
        for cell in [c for c in table.find_all(["td", "th"]) if c.find_parent("table") is table]:
            cell.name = "div"
        table.name = "div"
    for table in soup.find_all("table"):
        rows = []
        for tr in table.find_all("tr"):
            cells = [" ".join(td.get_text(" ").split()) for td in tr.find_all(["td", "th"])]
            row = " | ".join(cell for cell in cells if cell)
            # Filings put "$", "(" and ")" or "%" in their own cells.
            row = re.sub(r"([$(])\s*\|\s*", r"\1", row)
            row = re.sub(r"\s*\|\s*([)%])", r"\1", row)
            if row:
                rows.append(row)
        table.replace_with(soup.new_string("\n" + "\n".join(rows) + "\n\n"))
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6"]):
        block.append("\n")
    lines = (" ".join(line.split()) for line in soup.get_text().splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def find_release(index_html: str, base_url: str) -> Optional[str]:
    """URL of the first HTML exhibit 99 in a filing index page."""
    for row in BeautifulSoup(index_html, "lxml").select("table.tableFile tr"):
        cells = [cell.get_text(" ", strip=True) for cell in row.find_all("td")]
        link = row.find("a", href=True)
        if link and any(re.fullmatch(r"EX-99(\.0?1)?", cell) for cell in cells):
            href = link["href"].replace("/ix?doc=", "")
            if href.lower().endswith((".htm", ".html")):
                return urljoin(base_url, href)
    return None


class Edgar:
    def __init__(self, contact: Optional[str] = None, session: Any = None, sleep: Callable = time.sleep):
        contact = contact or os.getenv("SEC_CONTACT")
        if not contact:
            raise SystemExit(
                "SEC refuses automated downloads without a contact. Set SEC_CONTACT to the email "
                "address you want to give SEC, then run this again."
            )
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = f"filing-eval-research {contact}"
        self.sleep = sleep

    def get(self, url: str) -> Any:
        self.sleep(SECONDS_BETWEEN_REQUESTS)
        response = self.session.get(url, timeout=30)
        response.raise_for_status()
        return response

    def collect(self, store: Store, tickers: list[str], since: str, per_company: int, log: Callable = print) -> int:
        tickers = [t for t in tickers if t not in EXCLUDED]
        listing = self.get("https://www.sec.gov/files/company_tickers.json").json().values()
        ciks = {row["ticker"]: int(row["cik_str"]) for row in listing}
        have = {doc["id"] for doc in store.iter_documents()}
        added = 0
        for ticker in tickers:
            cik = ciks.get(ticker)
            if cik is None:
                log(f"{ticker}: not found at SEC")
                continue
            try:
                added += self._collect_company(store, ticker, cik, since, per_company, have, log)
            except requests.RequestException as exc:
                log(f"{ticker}: {exc}")
        return added

    def _collect_company(self, store, ticker, cik, since, per_company, have, log) -> int:
        recent = self.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json").json()["filings"]["recent"]
        rows = [dict(zip(recent, values)) for values in zip(*recent.values())]
        rows = [
            r for r in rows
            if r["form"] == "8-K" and "2.02" in r["items"].split(",") and r["filingDate"] >= since
        ][:per_company]
        added = 0
        for row in rows:
            accession = row["accessionNumber"]
            doc_id = f"{ticker}-{accession}"
            if doc_id in have:
                continue
            folder = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
            url = find_release(self.get(f"{folder}{accession}-index.htm").text, folder)
            if not url:
                log(f"{doc_id}: no HTML exhibit 99.1, skipped")
                continue
            store.save_document(
                {
                    "id": doc_id,
                    "ticker": ticker,
                    "filed_date": row["filingDate"],
                    # When the text became public: the earliest time a signal could use it.
                    "accepted_at": row["acceptanceDateTime"],
                    "url": url,
                    "text": html_to_text(self.get(url).text),
                }
            )
            added += 1
            log(f"{doc_id}: saved")
        return added
