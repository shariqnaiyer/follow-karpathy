"""Normalized job model shared across every source."""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def strip_html(text: Optional[str]) -> str:
    if not text:
        return ""
    # Unescape entities FIRST — ATS payloads (e.g. Greenhouse `content`) are
    # HTML-escaped, so tags arrive as &lt;b&gt;. Unescaping turns them back
    # into real tags that the tag regex can then remove.
    text = html.unescape(text)
    text = _TAG_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


@dataclass
class Job:
    company: str
    title: str
    url: str
    source: str                     # ats platform or board name
    location: str = ""
    remote: Optional[bool] = None
    department: str = ""
    posted_at: Optional[str] = None  # ISO-8601 date if known
    description: str = ""            # plain text, may be truncated
    job_id: str = ""

    # populated by the pipeline
    matched_keywords: list = field(default_factory=list)

    def __post_init__(self):
        # Sources are messy: a field can arrive as a list, None, or a number.
        # Coerce the text fields to str so nothing downstream can break.
        for f in ("company", "title", "location", "department", "description"):
            v = getattr(self, f)
            if v is None:
                setattr(self, f, "")
            elif isinstance(v, (list, tuple)):
                setattr(self, f, ", ".join(str(x) for x in v if x))
            elif not isinstance(v, str):
                setattr(self, f, str(v))

    @property
    def uid(self) -> str:
        """Stable id for dedup / change-tracking."""
        basis = self.url or f"{self.company}|{self.title}|{self.location}"
        return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]

    @property
    def age_days(self) -> Optional[int]:
        if not self.posted_at:
            return None
        try:
            dt = datetime.fromisoformat(self.posted_at.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return (datetime.now(timezone.utc) - dt).days
        except (ValueError, TypeError):
            return None

    def haystack(self) -> str:
        return " ".join([self.title, self.location, self.department,
                         self.description]).lower()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["uid"] = self.uid
        d["age_days"] = self.age_days
        return d


def parse_epoch(value) -> Optional[str]:
    """Lever/others give ms-epoch. Return ISO date or None."""
    if not value:
        return None
    try:
        secs = float(value)
        if secs > 1e12:        # milliseconds
            secs /= 1000.0
        return datetime.fromtimestamp(secs, tz=timezone.utc).date().isoformat()
    except (ValueError, TypeError, OSError):
        return None


def norm_date(value) -> Optional[str]:
    """Best-effort ISO date from arbitrary ATS date strings."""
    if not value:
        return None
    if isinstance(value, (int, float)):
        return parse_epoch(value)
    s = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f",
                "%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(s[:len(fmt) + 6], fmt).date().isoformat()
        except ValueError:
            continue
    # already ISO-ish?
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None
