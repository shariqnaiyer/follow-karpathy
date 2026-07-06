"""Clients for the public JSON APIs of common Applicant Tracking Systems.

Each client takes a company config dict and yields normalized Job objects.
All network access goes through a shared requests.Session with retries.
None of these APIs require authentication.
"""
from __future__ import annotations

import time
from typing import Iterable, List

import requests

from .models import Job, norm_date, parse_epoch, strip_html

USER_AGENT = "jobhunt/0.1 (+personal job search; contact: you@example.com)"
TIMEOUT = 25


def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json"})
    return s


def _get(session, url, **kw):
    for attempt in range(4):
        try:
            r = session.get(url, timeout=TIMEOUT, **kw)
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return None


def _post(session, url, json_body, **kw):
    for attempt in range(4):
        try:
            r = session.post(url, json=json_body, timeout=TIMEOUT, **kw)
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r
        except requests.RequestException:
            if attempt == 3:
                raise
            time.sleep(1.5 * (attempt + 1))
    return None


# --------------------------------------------------------------------------- #
# Greenhouse
# --------------------------------------------------------------------------- #
def fetch_greenhouse(session, company) -> List[Job]:
    token = company["token"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    r = _get(session, url)
    data = r.json()
    jobs = []
    for j in data.get("jobs", []):
        loc = (j.get("location") or {}).get("name", "")
        depts = ", ".join(d.get("name", "") for d in j.get("departments", []))
        jobs.append(Job(
            company=company["name"],
            title=j.get("title", ""),
            url=j.get("absolute_url", ""),
            source="greenhouse",
            location=loc,
            department=depts,
            posted_at=norm_date(j.get("updated_at") or j.get("first_published")),
            description=strip_html(j.get("content", "")),
            job_id=str(j.get("id", "")),
        ))
    return jobs


# --------------------------------------------------------------------------- #
# Lever
# --------------------------------------------------------------------------- #
def fetch_lever(session, company) -> List[Job]:
    token = company["token"]
    url = f"https://api.lever.co/v0/postings/{token}?mode=json"
    r = _get(session, url)
    data = r.json()
    jobs = []
    for j in data:
        cats = j.get("categories", {}) or {}
        jobs.append(Job(
            company=company["name"],
            title=j.get("text", ""),
            url=j.get("hostedUrl", ""),
            source="lever",
            location=cats.get("location", ""),
            department=cats.get("team", "") or cats.get("department", ""),
            remote=("remote" in (cats.get("location", "") or "").lower()) or None,
            posted_at=parse_epoch(j.get("createdAt")),
            description=strip_html(j.get("descriptionPlain") or j.get("description", "")),
            job_id=str(j.get("id", "")),
        ))
    return jobs


# --------------------------------------------------------------------------- #
# Ashby
# --------------------------------------------------------------------------- #
def fetch_ashby(session, company) -> List[Job]:
    token = company["token"]
    url = (f"https://api.ashbyhq.com/posting-api/job-board/{token}"
           "?includeCompensation=true")
    r = _get(session, url)
    data = r.json()
    jobs = []
    for j in data.get("jobs", []):
        loc = j.get("location", "") or j.get("locationName", "")
        secondary = j.get("secondaryLocations") or []
        if secondary:
            extra = ", ".join(s.get("location", "") for s in secondary if s.get("location"))
            if extra:
                loc = f"{loc}; {extra}" if loc else extra
        jobs.append(Job(
            company=company["name"],
            title=j.get("title", ""),
            url=j.get("jobUrl") or j.get("applyUrl", ""),
            source="ashby",
            location=loc,
            department=j.get("department", "") or j.get("team", ""),
            remote=j.get("isRemote"),
            posted_at=norm_date(j.get("publishedDate") or j.get("publishedAt")),
            description=strip_html(j.get("descriptionPlain")
                                   or j.get("descriptionHtml", "")),
            job_id=str(j.get("id", "")),
        ))
    return jobs


# --------------------------------------------------------------------------- #
# SmartRecruiters
# --------------------------------------------------------------------------- #
def fetch_smartrecruiters(session, company) -> List[Job]:
    token = company["token"]
    jobs = []
    offset = 0
    while True:
        url = (f"https://api.smartrecruiters.com/v1/companies/{token}/postings"
               f"?limit=100&offset={offset}")
        r = _get(session, url)
        data = r.json()
        content = data.get("content", [])
        for j in content:
            loc = j.get("location", {}) or {}
            loc_str = ", ".join(x for x in (loc.get("city"), loc.get("region"),
                                            loc.get("country")) if x)
            jid = j.get("id", "")
            jobs.append(Job(
                company=company["name"],
                title=j.get("name", ""),
                url=f"https://jobs.smartrecruiters.com/{token}/{jid}",
                source="smartrecruiters",
                location=loc_str,
                department=(j.get("department", {}) or {}).get("label", ""),
                remote=loc.get("remote"),
                posted_at=norm_date(j.get("releasedDate") or j.get("createdOn")),
                job_id=str(jid),
            ))
        if offset + 100 >= data.get("totalFound", 0) or not content:
            break
        offset += 100
    return jobs


# --------------------------------------------------------------------------- #
# Workday  (POST, paginated). token format: "tenant.wdN.myworkdayjobs.com/SITE"
# --------------------------------------------------------------------------- #
def fetch_workday(session, company) -> List[Job]:
    token = company["token"]
    host, _, site = token.partition("/")
    if not site:
        raise ValueError(f"workday token needs host/site, got {token!r}")
    base = f"https://{host}"
    tenant = host.split(".")[0]
    api = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    # Big Workday tenants have thousands of reqs; use server-side searches to
    # bound the crawl. `searches` (list) preferred; falls back to single/none.
    searches = company.get("searches") or [company.get("search", "")]
    jobs, seen = [], set()
    for search_text in searches:
        offset = 0
        while True:
            body = {"appliedFacets": {}, "limit": 20, "offset": offset,
                    "searchText": search_text}
            r = _post(session, api, body,
                      headers={"Content-Type": "application/json"})
            data = r.json()
            postings = data.get("jobPostings", [])
            for j in postings:
                path = j.get("externalPath", "")
                url = f"{base}/en-US/{site}{path}"
                if url in seen:
                    continue
                seen.add(url)
                jobs.append(Job(
                    company=company["name"],
                    title=j.get("title", ""),
                    url=url,
                    source="workday",
                    location=j.get("locationsText", ""),
                    posted_at=_workday_posted(j.get("postedOn", "")),
                    job_id=str(j.get("bulletFields", [""])[0]
                               if j.get("bulletFields") else ""),
                ))
            total = data.get("total", 0)
            offset += 20
            if offset >= total or not postings or offset > 600:
                break
    return jobs


def _workday_posted(text: str):
    """Workday gives 'Posted 3 Days Ago' style strings — approximate a date."""
    if not text:
        return None
    import re
    from datetime import datetime, timedelta, timezone
    m = re.search(r"(\d+)\+?\s*(day|days|week|weeks|month|months)", text.lower())
    if not m:
        if "today" in text.lower():
            return datetime.now(timezone.utc).date().isoformat()
        return None
    n = int(m.group(1))
    unit = m.group(2)
    mult = {"day": 1, "days": 1, "week": 7, "weeks": 7, "month": 30, "months": 30}[unit]
    return (datetime.now(timezone.utc) - timedelta(days=n * mult)).date().isoformat()


# --------------------------------------------------------------------------- #
# Workable   (public account jobs API)
# --------------------------------------------------------------------------- #
def _workable_job(company, token, j) -> Job:
    # v3 items keep location fields either nested under "location" or flat.
    loc = j.get("location") if isinstance(j.get("location"), dict) else {}
    loc_str = ", ".join(x for x in (
        j.get("city") or loc.get("city"),
        j.get("region") or j.get("state") or loc.get("region"),
        j.get("country") or loc.get("country")) if x)
    shortcode = j.get("shortcode") or j.get("code", "")
    workplace = (j.get("workplace") or loc.get("workplace") or "").lower()
    return Job(
        company=company["name"],
        title=j.get("title", ""),
        url=j.get("url") or j.get("application_url")
            or f"https://apply.workable.com/{token}/j/{shortcode}/",
        source="workable",
        location=loc_str,
        department=j.get("department", ""),
        remote=(workplace == "remote") or bool(j.get("remote")) or None,
        posted_at=norm_date(j.get("published_on") or j.get("created_at")),
        job_id=str(shortcode),
    )


def fetch_workable(session, company) -> List[Job]:
    token = company["token"]
    url = f"https://apply.workable.com/api/v3/accounts/{token}/jobs"
    jobs = []
    # v3 board API: POST with a token cursor (NOT a limit field — that 400s).
    try:
        body = {}
        for _ in range(50):  # hard page cap
            r = _post(session, url, body, headers={"Content-Type": "application/json"})
            data = r.json()
            for j in data.get("results", []):
                jobs.append(_workable_job(company, token, j))
            nxt = data.get("nextPage") or data.get("token")
            if not nxt:
                break
            body = {"token": nxt}
        return jobs
    except requests.HTTPError:
        # Fallback: some accounts answer a plain GET instead.
        r = _get(session, url)
        for j in r.json().get("results", []):
            jobs.append(_workable_job(company, token, j))
        return jobs


# --------------------------------------------------------------------------- #
# Recruitee   (public offers API)
# --------------------------------------------------------------------------- #
def fetch_recruitee(session, company) -> List[Job]:
    token = company["token"]
    url = f"https://{token}.recruitee.com/api/offers/"
    r = _get(session, url)
    data = r.json()
    jobs = []
    for j in data.get("offers", []):
        loc = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
        jobs.append(Job(
            company=company["name"],
            title=j.get("title", ""),
            url=j.get("careers_url") or j.get("careers_apply_url", ""),
            source="recruitee",
            location=loc or j.get("location", ""),
            department=j.get("department", ""),
            remote=(j.get("remote") if "remote" in j else None),
            posted_at=norm_date(j.get("published_at")),
            description=strip_html(j.get("description", "")),
            job_id=str(j.get("id", "")),
        ))
    return jobs


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workday": fetch_workday,
    "workable": fetch_workable,
    "recruitee": fetch_recruitee,
}


def fetch_company(session, company) -> List[Job]:
    ats = (company.get("ats") or "").lower()
    fetcher = FETCHERS.get(ats)
    if not fetcher:
        return []
    return fetcher(session, company)
