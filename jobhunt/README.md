# jobhunt

Pull ML-performance / GPU-kernel / inference job postings straight from company
**ATS APIs** (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, Workable,
Recruitee) plus keyword-searchable **aggregator boards** (Hacker News "Who is
hiring?", Remotive, RemoteOK) — then filter to the niche, dedup, and report.

Built for the 6–12 month ML-performance-engineer job hunt. It targets the exact
companies from the target list (Cohere, Cerebras, Groq, Tenstorrent, NVIDIA,
AMD, Together, Fireworks, Modal, Baseten, Prime Intellect, Hugging Face, …) and
the whole Canadian + remote-friendly landscape.

## Why ATS APIs instead of scraping LinkedIn/Indeed

Almost every company publishes jobs through an ATS that exposes an **unauthenticated
JSON endpoint** (that's what their own careers page calls). Hitting those directly is
faster, cleaner, and doesn't get you blocked — unlike scraping LinkedIn/Indeed, which
are aggressively anti-bot and against ToS. The registry in `companies.yaml` maps each
company to its ATS + token.

## Install

```bash
cd jobhunt
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Quickstart

```bash
# 1. Verify every token in the registry resolves to a live board (do this first!)
python -m jobhunt.cli doctor

# 2. Scan everything, print a table, newest first
python -m jobhunt.cli run

# 3. Canada + remote roles only, written to json/csv/markdown
python -m jobhunt.cli run --location canada --out out --format md

# 4. Daily digest: only roles you haven't seen before (uses jobs.db)
python -m jobhunt.cli run --new-only

# 5. Just the core kernel tier, keyword must be in the title (high precision)
python -m jobhunt.cli run --tier 1 --title-only
```

## Commands

| command  | what it does |
|----------|--------------|
| `run`    | fetch → filter → dedup → report (console/json/csv/md) |
| `doctor` | ping every ATS token, report which resolve (fix/delete the failures) |
| `list`   | print the company registry grouped by tier |

### Useful `run` flags

- `--location canada` (repeatable) — keep only matching locations; remote roles are auto-kept unless `--no-remote`.
- `--tier 1 --tier 2` — restrict to registry tiers (1 = core kernel, 2 = inference/labs, 3 = adjacent/edge).
- `--region canada` — restrict by region tag.
- `--title-only` — require a keyword in the **title** (fewer, higher-signal hits).
- `--max-age 30` — drop postings older than N days (where the ATS gives a date).
- `--new-only` — only roles not seen in a previous run (needs `--db`, on by default).
- `--no-boards` — ATS APIs only, skip the aggregators.
- `--format json|csv|md|console` and `--out DIR` to save all three at once.

## The two config files

**`companies.yaml`** — the target registry. Each entry has an `ats` + `token`.
Tokens were derived from public careers URLs but **not** all live-verified, so:

```bash
python -m jobhunt.cli doctor      # shows [OK]/[FAIL] per company
```

Fix or delete any `[FAIL]` rows. To add a company, find its careers page and note
the platform:

| careers URL looks like… | `ats:` | `token:` |
|---|---|---|
| `boards.greenhouse.io/X` or `job-boards.greenhouse.io/X` | `greenhouse` | `X` |
| `jobs.lever.co/X` | `lever` | `X` |
| `jobs.ashbyhq.com/X` | `ashby` | `X` |
| `X.recruitee.com` | `recruitee` | `X` |
| `apply.workable.com/X` | `workable` | `X` |
| `jobs.smartrecruiters.com/X` | `smartrecruiters` | `X` |
| `X.wdN.myworkdayjobs.com/en-US/SITE` | `workday` | `X.wdN.myworkdayjobs.com/SITE` |

Entries with `ats: manual` have no public API (Gem, iCIMS, Avature, or their own
site) — they're listed with a `url` so `list` reminds you to check them by hand.
Aggregator boards usually surface their roles anyway.

**`keywords.yaml`** — what counts as relevant:
- `title_boost` — any of these in the **title** ⇒ always keep (strongest signal).
- `include` — at least one must appear in title or description.
- `exclude` — any of these ⇒ drop (kills sales/recruiting/marketing noise).

Tune these to widen or tighten the net.

## Automate a daily digest

```bash
# cron: 8am daily, email yourself only the new roles
0 8 * * *  cd /path/to/jobhunt && ./.venv/bin/python -m jobhunt.cli run \
             --new-only --location canada --format md > /tmp/jobs.md && \
             mail -s "New kernel roles" you@example.com < /tmp/jobs.md
```

Because `run` records everything it sees in `jobs.db`, `--new-only` shows just
what appeared since yesterday.

## Notes / caveats

- **Verify tokens first.** The build environment blocked outbound ATS hosts, so
  tokens are URL-derived, not all API-verified. `doctor` confirms them in one pass.
- **Manual-ATS companies** (AMD via Phenom/iCIMS, Groq & Modular via Gem, Amazon's
  custom board, IBM/Avature): no clean public API. The aggregator boards + the
  `url` in the registry are your route in.
- Be polite: the tool retries with backoff and identifies itself in the
  User-Agent (edit it in `jobhunt/ats.py`). Don't hammer these endpoints.
- Respect each site's Terms of Service.

## Layout

```
jobhunt/
├── companies.yaml        # target registry (edit me)
├── keywords.yaml         # relevance filter (edit me)
├── requirements.txt
├── jobhunt/
│   ├── models.py         # normalized Job + date/html helpers
│   ├── ats.py            # Greenhouse/Lever/Ashby/Workday/SmartRecruiters/Workable/Recruitee
│   ├── sources.py        # HN "who is hiring", Remotive, RemoteOK
│   ├── filters.py        # role + location + recency filtering, dedup
│   ├── store.py          # sqlite: new-since-last-run tracking
│   ├── output.py         # console / json / csv / markdown
│   └── cli.py            # run / doctor / list
└── tests/test_pipeline.py
```

Run the tests with `python -m unittest discover tests`.
