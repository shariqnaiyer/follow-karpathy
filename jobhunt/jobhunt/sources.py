"""Aggregator job boards with public JSON APIs.

These are keyword-searched (not company-scoped), so they catch roles at
companies we don't have an ATS token for — including ones using Gem, iCIMS,
Avature, or their own site — plus brand-new startups. Each returns Jobs.
"""
from __future__ import annotations

import re
from typing import List
from urllib.parse import quote

from .ats import _get, _post
from .models import Job, norm_date, parse_epoch, strip_html


def fetch_remotive(session, query: str) -> List[Job]:
    """remotive.com public API — remote jobs, keyword search."""
    url = f"https://remotive.com/api/remote-jobs?search={quote(query)}&limit=100"
    try:
        r = _get(session, url)
        data = r.json()
    except Exception:
        return []
    jobs = []
    for j in data.get("jobs", []):
        jobs.append(Job(
            company=j.get("company_name", ""),
            title=j.get("title", ""),
            url=j.get("url", ""),
            source="remotive",
            location=j.get("candidate_required_location", "Remote"),
            remote=True,
            department=j.get("category", ""),
            posted_at=norm_date(j.get("publication_date")),
            description=strip_html(j.get("description", ""))[:4000],
            job_id=str(j.get("id", "")),
        ))
    return jobs


def fetch_remoteok(session, query: str) -> List[Job]:
    """remoteok.com public API — all remote jobs; filtered client-side."""
    url = "https://remoteok.com/api"
    try:
        r = _get(session, url)
        data = r.json()
    except Exception:
        return []
    q = query.lower()
    jobs = []
    for j in data:
        if not isinstance(j, dict) or "position" not in j:
            continue  # first element is legal notice
        blob = f"{j.get('position','')} {j.get('description','')} {' '.join(j.get('tags',[]))}".lower()
        if q and q not in blob:
            continue
        jobs.append(Job(
            company=j.get("company", ""),
            title=j.get("position", ""),
            url=j.get("url", ""),
            source="remoteok",
            location=j.get("location", "Remote"),
            remote=True,
            posted_at=norm_date(j.get("date")),
            description=strip_html(j.get("description", ""))[:4000],
            job_id=str(j.get("id", "")),
        ))
    return jobs


def fetch_hn_hiring(session, query: str, months_back: int = 2) -> List[Job]:
    """Hacker News 'Who is hiring?' via the Algolia HN Search API.

    Finds the recent monthly threads, then full-text searches their comments.
    Each matching comment becomes a pseudo-Job (company/title parsed best-effort).
    """
    # 1) find recent "Ask HN: Who is hiring?" story ids
    story_url = ("https://hn.algolia.com/api/v1/search_by_date"
                 "?query=%22Ask%20HN%3A%20Who%20is%20hiring%3F%22"
                 "&tags=story,author_whoishiring&hitsPerPage=6")
    try:
        r = _get(session, story_url)
        stories = r.json().get("hits", [])
    except Exception:
        return []
    story_ids = [s["objectID"] for s in stories][:months_back]
    jobs = []
    for sid in story_ids:
        q = quote(query)
        c_url = (f"https://hn.algolia.com/api/v1/search?query={q}"
                 f"&tags=comment,story_{sid}&hitsPerPage=100")
        try:
            cr = _get(session, c_url)
            hits = cr.json().get("hits", [])
        except Exception:
            continue
        for h in hits:
            text = strip_html(h.get("comment_text", ""))
            if not text:
                continue
            company, title = _parse_hn_comment(text)
            jobs.append(Job(
                company=company,
                title=title,
                url=f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                source="hn-hiring",
                location=_guess_location(text),
                remote=("remote" in text.lower()),
                posted_at=parse_epoch(h.get("created_at_i")),
                description=text[:4000],
                job_id=str(h.get("objectID", "")),
            ))
    return jobs


_HN_SPLIT = re.compile(r"\s+[|–—\-·]\s+")


def _parse_hn_comment(text: str):
    """HN hiring posts conventionally start 'Company | Role | Location | ...'."""
    head = text.split("\n", 1)[0]
    parts = [p.strip() for p in _HN_SPLIT.split(head) if p.strip()]
    if len(parts) >= 2:
        return parts[0][:80], parts[1][:120]
    return (head[:80], head[:120])


def _guess_location(text: str) -> str:
    low = text.lower()
    hits = []
    for city in ("remote", "toronto", "vancouver", "montreal", "canada",
                 "san francisco", "sf", "new york", "nyc", "onsite", "hybrid"):
        if city in low:
            hits.append(city)
    return ", ".join(dict.fromkeys(hits)) or ""


BOARD_FETCHERS = {
    "remotive": fetch_remotive,
    "remoteok": fetch_remoteok,
    "hn-hiring": fetch_hn_hiring,
}


def fetch_boards(session, queries, enabled) -> List[Job]:
    jobs = []
    for name in enabled:
        fn = BOARD_FETCHERS.get(name)
        if not fn:
            continue
        for q in queries:
            try:
                jobs.extend(fn(session, q))
            except Exception:
                continue
    return jobs
