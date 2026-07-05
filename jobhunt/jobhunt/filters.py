"""Keyword / location / recency filtering over normalized Job objects."""
from __future__ import annotations

import re
from typing import Iterable, List

from .models import Job


def _compile(terms: Iterable[str]) -> List[re.Pattern]:
    pats = []
    for t in terms:
        t = t.strip()
        if not t:
            continue
        # word-boundary match; allow multi-word phrases and short tokens as-is
        if re.fullmatch(r"[a-z0-9]{2,4}", t.lower()):
            pats.append(re.compile(rf"(?<![a-z0-9]){re.escape(t.lower())}(?![a-z0-9])"))
        else:
            pats.append(re.compile(re.escape(t.lower())))
    return pats


class RoleFilter:
    """Decides whether a job is relevant and why.

    include:   at least one must appear (in title or body) -> keep
    title_boost: if any appears in the *title*, always keep (strong signal)
    exclude:   if any appears, drop (even if include matched)
    """

    def __init__(self, include, title_boost=None, exclude=None,
                 require_in_title=False):
        self.include = _compile(include)
        self.include_terms = list(include)
        self.title_boost = _compile(title_boost or [])
        self.title_boost_terms = list(title_boost or [])
        self.exclude = _compile(exclude or [])
        self.require_in_title = require_in_title

    def _matches(self, pats, terms, text):
        return [term for pat, term in zip(pats, terms) if pat.search(text)]

    def evaluate(self, job: Job):
        """Return (keep: bool, matched_terms: list[str])."""
        title = job.title.lower()
        body = job.haystack()

        if self._matches(self.exclude, self.exclude, body):
            # exclude patterns list has no separate term list; recompute
            pass
        if any(p.search(body) for p in self.exclude):
            return False, []

        title_hits = self._matches(self.title_boost, self.title_boost_terms, title)
        if title_hits:
            return True, title_hits

        if self.require_in_title:
            hits = self._matches(self.include, self.include_terms, title)
            return (bool(hits), hits)

        hits = self._matches(self.include, self.include_terms, body)
        return (bool(hits), hits)


class LocationFilter:
    """Keep jobs matching any allowed location term OR flagged remote.

    Empty allow list => keep everything (no location filtering).
    """

    def __init__(self, allow=None, remote_ok=True, remote_terms=None):
        self.allow = [a.lower() for a in (allow or [])]
        self.remote_ok = remote_ok
        self.remote_terms = [t.lower() for t in
                             (remote_terms or ["remote", "anywhere", "distributed"])]

    def matches(self, job: Job) -> bool:
        if not self.allow and not self.remote_ok:
            return True
        loc = (job.location or "").lower()
        text = f"{loc} {job.title.lower()}"

        if self.remote_ok:
            if job.remote is True:
                return True
            if any(t in text for t in self.remote_terms):
                return True
        if not self.allow:
            # remote_ok but no allow list -> only remote kept
            return job.remote is True or any(t in text for t in self.remote_terms) \
                if self.remote_ok else True
        return any(a in loc for a in self.allow)


def apply_filters(jobs: List[Job], role: RoleFilter, location: LocationFilter,
                  max_age_days=None) -> List[Job]:
    out = []
    for j in jobs:
        keep, matched = role.evaluate(j)
        if not keep:
            continue
        if not location.matches(j):
            continue
        if max_age_days is not None and j.age_days is not None \
                and j.age_days > max_age_days:
            continue
        j.matched_keywords = matched
        out.append(j)
    return out


def dedup(jobs: List[Job]) -> List[Job]:
    seen = {}
    for j in jobs:
        key = j.uid
        # also collapse same company+title+location seen from two sources
        alt = f"{j.company.lower()}|{j.title.lower()}|{j.location.lower()}"
        if key in seen or alt in seen:
            continue
        seen[key] = j
        seen[alt] = j
    # preserve first occurrence order, unique by uid
    out, done = [], set()
    for j in jobs:
        if j.uid in done:
            continue
        # skip if an earlier alt-duplicate already emitted
        alt = f"{j.company.lower()}|{j.title.lower()}|{j.location.lower()}"
        if alt in done:
            continue
        done.add(j.uid)
        done.add(alt)
        out.append(j)
    return out
