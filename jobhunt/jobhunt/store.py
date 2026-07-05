"""SQLite store so repeat runs can flag jobs first-seen since last time."""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import List

from .models import Job

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    uid         TEXT PRIMARY KEY,
    company     TEXT,
    title       TEXT,
    url         TEXT,
    source      TEXT,
    location    TEXT,
    department  TEXT,
    posted_at   TEXT,
    first_seen  TEXT,
    last_seen   TEXT,
    matched     TEXT
);
"""


class JobStore:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.execute(SCHEMA)
        self.conn.commit()

    def _now(self):
        return datetime.now(timezone.utc).isoformat(timespec="seconds")

    def sync(self, jobs: List[Job]) -> List[Job]:
        """Upsert jobs. Return the subset that are new (never seen before)."""
        now = self._now()
        new = []
        cur = self.conn.cursor()
        for j in jobs:
            row = cur.execute("SELECT uid FROM jobs WHERE uid=?", (j.uid,)).fetchone()
            if row is None:
                new.append(j)
                cur.execute(
                    "INSERT INTO jobs (uid,company,title,url,source,location,"
                    "department,posted_at,first_seen,last_seen,matched) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (j.uid, j.company, j.title, j.url, j.source, j.location,
                     j.department, j.posted_at, now, now,
                     ",".join(j.matched_keywords)))
            else:
                cur.execute("UPDATE jobs SET last_seen=? WHERE uid=?", (now, j.uid))
        self.conn.commit()
        return new

    def close(self):
        self.conn.close()
