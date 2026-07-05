"""Render results to console / JSON / CSV / Markdown."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from typing import List

from .models import Job


def sort_key(j: Job):
    # newest first (unknown dates last), then company
    age = j.age_days if j.age_days is not None else 10_000
    return (age, j.company.lower(), j.title.lower())


def to_json(jobs: List[Job]) -> str:
    return json.dumps([j.to_dict() for j in jobs], indent=2, ensure_ascii=False)


def to_csv(jobs: List[Job]) -> str:
    buf = io.StringIO()
    cols = ["company", "title", "location", "remote", "department",
            "posted_at", "age_days", "source", "matched_keywords", "url"]
    w = csv.writer(buf)
    w.writerow(cols)
    for j in sorted(jobs, key=sort_key):
        d = j.to_dict()
        w.writerow([d["company"], d["title"], d["location"], d["remote"],
                    d["department"], d["posted_at"], d["age_days"], d["source"],
                    " ".join(d["matched_keywords"]), d["url"]])
    return buf.getvalue()


def to_markdown(jobs: List[Job], title="ML-Performance / GPU-Kernel job scan") -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"# {title}", "", f"_Generated {now} — {len(jobs)} roles_", ""]
    by_company = {}
    for j in sorted(jobs, key=sort_key):
        by_company.setdefault(j.company, []).append(j)
    # companies with most-recent role first
    order = sorted(by_company,
                   key=lambda c: min((x.age_days if x.age_days is not None else 1e4)
                                     for x in by_company[c]))
    for company in order:
        lines.append(f"## {company}")
        lines.append("")
        for j in by_company[company]:
            age = f"{j.age_days}d ago" if j.age_days is not None else "date n/a"
            loc = j.location or ("Remote" if j.remote else "—")
            kw = f" · `{' '.join(j.matched_keywords)}`" if j.matched_keywords else ""
            lines.append(f"- **[{j.title}]({j.url})** — {loc} · {age} · _{j.source}_{kw}")
        lines.append("")
    return "\n".join(lines)


def to_console(jobs: List[Job], limit=None) -> str:
    rows = sorted(jobs, key=sort_key)
    if limit:
        rows = rows[:limit]
    if not rows:
        return "No matching roles found."
    cw = {"company": 18, "title": 46, "loc": 22, "age": 8}
    out = []
    header = (f"{'COMPANY':<{cw['company']}} {'TITLE':<{cw['title']}} "
              f"{'LOCATION':<{cw['loc']}} {'AGE':<{cw['age']}} SOURCE")
    out.append(header)
    out.append("-" * len(header))
    for j in rows:
        age = f"{j.age_days}d" if j.age_days is not None else "?"
        loc = (j.location or ("Remote" if j.remote else "—"))[:cw["loc"]]
        title = j.title[:cw["title"]]
        company = j.company[:cw["company"]]
        out.append(f"{company:<{cw['company']}} {title:<{cw['title']}} "
                   f"{loc:<{cw['loc']}} {age:<{cw['age']}} {j.source}")
    out.append("")
    out.append(f"{len(jobs)} roles total"
               + (f" (showing {len(rows)})" if limit and len(jobs) > limit else ""))
    return "\n".join(out)


def write_all(jobs: List[Job], outdir, stamp):
    import os
    os.makedirs(outdir, exist_ok=True)
    paths = {}
    for ext, fn in (("json", to_json), ("csv", to_csv), ("md", to_markdown)):
        p = os.path.join(outdir, f"jobs-{stamp}.{ext}")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(fn(jobs))
        paths[ext] = p
    return paths
