"""jobhunt command-line entry point.

Usage:
  python -m jobhunt.cli run      [options]   # fetch, filter, report jobs
  python -m jobhunt.cli doctor   [options]   # verify every ATS token is live
  python -m jobhunt.cli list                 # print the company registry

Run `... run -h` for the full option list.
"""
from __future__ import annotations

import argparse
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import yaml

from . import ats, output, sources
from .filters import LocationFilter, RoleFilter, apply_filters, dedup
from .store import JobStore

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_yaml(path):
    with open(path, "r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def load_configs(companies_path, keywords_path):
    reg = load_yaml(companies_path)
    kw = load_yaml(keywords_path)
    return reg, kw


def _fetchable(companies):
    return [c for c in companies if (c.get("ats") or "").lower() in ats.FETCHERS]


def fetch_all_companies(companies, workers=8, verbose=True):
    """Concurrently pull every company with a supported ATS. Returns (jobs, errors)."""
    session = ats.make_session()
    jobs, errors = [], []
    targets = _fetchable(companies)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(ats.fetch_company, session, c): c for c in targets}
        for fut in as_completed(futs):
            c = futs[fut]
            try:
                got = fut.result()
                jobs.extend(got)
                if verbose:
                    print(f"  [ok]   {c['name']:<28} {len(got):>4} postings",
                          file=sys.stderr)
            except Exception as e:
                errors.append((c["name"], str(e)))
                if verbose:
                    print(f"  [FAIL] {c['name']:<28} {type(e).__name__}: {e}",
                          file=sys.stderr)
    return jobs, errors


def build_role_filter(kw, require_in_title=False):
    return RoleFilter(
        include=kw.get("include", []),
        title_boost=kw.get("title_boost", []),
        exclude=kw.get("exclude", []),
        require_in_title=require_in_title,
    )


def cmd_run(args):
    reg, kw = load_configs(args.companies, args.keywords)
    companies = reg.get("companies", [])
    if args.tier:
        companies = [c for c in companies if c.get("tier") in args.tier]
    if args.region:
        companies = [c for c in companies
                     if c.get("region") in args.region]

    print(f"Fetching {len(_fetchable(companies))} companies via ATS APIs...",
          file=sys.stderr)
    raw, errors = fetch_all_companies(companies, workers=args.workers)

    if not args.no_boards:
        board_cfg = reg.get("boards", {})
        enabled = board_cfg.get("enabled", [])
        queries = board_cfg.get("queries", [])
        print(f"Querying aggregator boards {enabled}...", file=sys.stderr)
        session = ats.make_session()
        raw.extend(sources.fetch_boards(session, queries, enabled))

    role = build_role_filter(kw, require_in_title=args.title_only)
    loc = LocationFilter(allow=args.location, remote_ok=not args.no_remote)
    matched = apply_filters(raw, role, loc, max_age_days=args.max_age)
    matched = dedup(matched)

    new_jobs = matched
    if args.db:
        store = JobStore(args.db)
        new = store.sync(matched)
        store.close()
        if args.new_only:
            new_jobs = new
        print(f"{len(new)} new since last run.", file=sys.stderr)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    if args.out:
        paths = output.write_all(new_jobs, args.out, stamp)
        print(f"Wrote: {', '.join(paths.values())}", file=sys.stderr)

    fmt = args.format
    if fmt == "console":
        print(output.to_console(new_jobs, limit=args.limit))
    elif fmt == "json":
        print(output.to_json(new_jobs))
    elif fmt == "csv":
        print(output.to_csv(new_jobs))
    elif fmt == "md":
        print(output.to_markdown(new_jobs))

    if errors:
        print(f"\n{len(errors)} companies failed to fetch "
              f"(run `doctor` to diagnose): "
              f"{', '.join(n for n, _ in errors)}", file=sys.stderr)
    return 0


def cmd_doctor(args):
    """Ping every ATS token and report which resolve to live boards."""
    reg, _ = load_configs(args.companies, args.keywords)
    companies = reg.get("companies", [])
    session = ats.make_session()
    ok, bad, skip = [], [], []
    for c in companies:
        atsname = (c.get("ats") or "").lower()
        if atsname not in ats.FETCHERS:
            skip.append((c["name"], atsname or "manual"))
            continue
        try:
            got = ats.fetch_company(session, c)
            status = f"{len(got):>4} postings"
            (ok if got or True else bad).append((c["name"], status))
            print(f"  [OK]   {c['name']:<30} {atsname:<14} {status}")
        except Exception as e:
            bad.append((c["name"], f"{type(e).__name__}: {e}"))
            print(f"  [FAIL] {c['name']:<30} {atsname:<14} "
                  f"{type(e).__name__}: {e}")
    print(f"\n{len(ok)} live · {len(bad)} failing · {len(skip)} manual/no-API")
    if bad:
        print("Failing tokens (fix or delete in companies.yaml):")
        for n, why in bad:
            print(f"  - {n}: {why}")
    if skip:
        print("Manual (check the careers URL by hand): "
              + ", ".join(n for n, _ in skip))
    return 0


def cmd_list(args):
    reg, _ = load_configs(args.companies, args.keywords)
    companies = reg.get("companies", [])
    by_tier = {}
    for c in companies:
        by_tier.setdefault(c.get("tier", "?"), []).append(c)
    for tier in sorted(by_tier, key=str):
        print(f"\n=== Tier {tier} ===")
        for c in sorted(by_tier[tier], key=lambda x: x["name"].lower()):
            api = "API" if (c.get("ats") or "").lower() in ats.FETCHERS else "manual"
            print(f"  {c['name']:<30} {c.get('ats',''):<14} "
                  f"{c.get('region',''):<16} [{api}] {c.get('confidence','')}")
    print(f"\n{len(companies)} companies. "
          f"{len(_fetchable(companies))} fetchable via API.")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="jobhunt", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--companies", default=os.path.join(HERE, "companies.yaml"))
    p.add_argument("--keywords", default=os.path.join(HERE, "keywords.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="fetch, filter and report jobs")
    r.add_argument("--format", choices=["console", "json", "csv", "md"],
                   default="console")
    r.add_argument("--out", metavar="DIR",
                   help="also write json+csv+md into DIR")
    r.add_argument("--db", metavar="FILE", default=os.path.join(HERE, "jobs.db"),
                   help="sqlite file for new-since-last-run tracking "
                        "(default jobs.db; pass '' to disable)")
    r.add_argument("--new-only", action="store_true",
                   help="only show roles not seen in a previous run")
    r.add_argument("--location", action="append", default=[],
                   help="allowed location substring (repeatable), e.g. canada")
    r.add_argument("--no-remote", action="store_true",
                   help="do NOT auto-keep remote roles")
    r.add_argument("--max-age", type=int, metavar="DAYS",
                   help="drop roles older than DAYS (where date known)")
    r.add_argument("--tier", action="append", type=int,
                   help="only these tiers (repeatable): 1 2 3")
    r.add_argument("--region", action="append",
                   help="only these regions (repeatable)")
    r.add_argument("--title-only", action="store_true",
                   help="require a keyword in the TITLE (higher precision)")
    r.add_argument("--no-boards", action="store_true",
                   help="skip aggregator boards; ATS APIs only")
    r.add_argument("--limit", type=int, help="max rows in console output")
    r.add_argument("--workers", type=int, default=8)
    r.set_defaults(func=cmd_run)

    d = sub.add_parser("doctor", help="verify every ATS token resolves")
    d.set_defaults(func=cmd_doctor)

    l = sub.add_parser("list", help="print the company registry")
    l.set_defaults(func=cmd_list)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if getattr(args, "db", None) == "":
        args.db = None
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
