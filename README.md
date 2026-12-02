# Job Agent

[![Tests](https://github.com/ibrahimsaadqureshi/job-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/ibrahimsaadqureshi/job-agent/actions/workflows/tests.yml)
[![Daily run](https://github.com/ibrahimsaadqureshi/job-agent/actions/workflows/daily.yml/badge.svg)](https://github.com/ibrahimsaadqureshi/job-agent/actions/workflows/daily.yml)

A free daily pipeline that finds remote tech jobs open to candidates in **Pakistan**, scores
them against a resume with a free LLM, drafts short application notes, tracks everything in
a Google Sheet and sends one Slack digest every morning. The best three jobs also arrive as
their own Slack threads, with a fit brief and the draft note. A human reads every job and
applies by hand. There is no auto-apply.

It runs on GitHub Actions every morning (07:17 Pakistan time, with a 09:47 backup), needs no server, and costs nothing: every
service it uses is on a free tier with no billing attached.

![A sample daily digest in Slack](docs/digest.png)

## Why

Most "remote" jobs aren't remote for everyone. On a typical day about two thirds of the
listings on the big remote boards are locked to the US, Europe or a single country, and the
lock is often buried in the description ("must be authorized to work in...", "US-based",
"W-2"). Checking hundreds of listings by hand for the few that are actually open to someone
in Pakistan, and then judging which of those are realistic, takes hours a day. This
pipeline does the sorting so the human time goes into applying.

## How it works

```mermaid
flowchart TD
    cron["GitHub Actions<br/>daily cron 02:17 UTC, 04:47 UTC backup + manual button"] --> fetch
    subgraph fetch["Fetch (public APIs, company boards first)"]
        boards[Company job boards<br/>Greenhouse, Lever, Ashby]
        hn[HN Who is hiring<br/>via Algolia]
        himalayas[Himalayas API]
    end
    fetch --> filter["Filter<br/>tech role? open to Pakistan? not staff/director?"]
    filter --> dedupe["Dedupe<br/>in-run (same job on 2 boards)<br/>+ cross-run (ids already in the Sheet)"]
    sheet[("Google Sheet<br/>tracker")] -. seen ids .-> dedupe
    dedupe --> score["Score 0-100 + one-line reason<br/>batches of 10"]
    score --> draft["Draft an 80-120 word note<br/>for scores of 70+"]
    gemini["Gemini free tier"] -.-> score
    draft --> append["Append rows (RAW)"] --> sheet
    draft --> slack["One Slack digest<br/>(or a failure notice)"]
```

1. **Fetch** about 630 listings a day from two boards. Every request sends an honest
   User-Agent, a timeout and one retry. A board that fails is reported and skipped; it never
   stops the run.
2. **Filter** with plain, unit-tested rules (below). About a third survive.
3. **Dedupe** by canonical URL and by a company + title fingerprint. The Sheet is the only
   state: at start-up the run reads its `id` column, so the Actions runner needs no database
   and never commits state back to the repo.
4. **Score** each new job with an LLM against a contact-stripped profile, then **draft** a
   note for the good ones.
5. **Track** every scored job as a new row in the Sheet, and **send** one digest to Slack.
6. **Brief** the top 3 (`BRIEF_TOP_N`) and post each as its own Slack thread (bot only, see
   below). The message's timestamp goes in the Sheet's `slack_ts` column.
7. **Sync** every 2 hours: emoji reactions on those job messages update the row's `status`
   (see "Emoji reactions → Sheet" below).

## Sources and attribution

| Board | Feed | Attribution |
|---|---|---|
| Company job boards on [Greenhouse](https://www.greenhouse.com), [Lever](https://www.lever.co) and [Ashby](https://www.ashbyhq.com) | Each company's public job-board API, for the companies in `jobagent/sources/companies.toml` | Each job links to the company's own application page, credited "via Greenhouse", "via Lever" or "via Ashby". Only remote jobs and jobs in Pakistan are read; on-site and hybrid jobs elsewhere are skipped. These come first, so a job also on HN or Himalayas keeps the direct link. |
| [Himalayas](https://himalayas.app) | Public search API, `country=Pakistan` and `worldwide=true` | Each job links to its Himalayas apply link and is credited "via Himalayas". Its Apply currently asks for a free Himalayas sign-up and its data has no employer link; it is kept as the main source of Pakistan-eligible jobs and is read last, after the company boards and HN, so a job found on both keeps the direct link. |
| [HN "Who is hiring"](https://news.ycombinator.com/submitted?id=whoishiring) | Algolia HN API | Links to the first employer link in the post (or the HN comment when it has none), credited "via HN Who is hiring". Posts whose only links are LinkedIn or YC Work at a Startup are dropped. |

Only public APIs and feeds are used. Nothing is scraped, and there's no login anywhere.

**Choosing companies.** `jobagent/sources/companies.toml` lists the boards to read, one line
per company (`slug = "Company name"`) under `[greenhouse]`, `[lever]` or `[ashby]`. The slug is
the company's name in its job-board address, e.g. `n8n` in `jobs.ashbyhq.com/n8n`. Delete a
line to stop reading that company; a slug that stops working is skipped with a note in the log.
To switch a whole source off without editing code, set `SKIP_SOURCES` (e.g. `lever,ashby`) in
`~/.config/job-agent/.env`, or as a repository variable for the daily run.

**Free to apply.** Every link in the Sheet and in Slack goes to the job's apply page when the
source gives one, and to the source's own page otherwise. Boards whose Apply button leads to a
paywall or a forced job-board account are not used: Remote OK (Premium paywall), We Work
Remotely (account sign-up) and Remotive (pushes "Unlock all jobs"; only a few listings had a
usable employer link, and its terms require linking back to Remotive) were removed in December
2026.

## Filtering

All rules match whole words, not substrings (so "ai" doesn't match "maintain"), and each has
a table of real-world cases in the tests.

- **Free to apply**: a job whose apply link needs a job-board account (LinkedIn, or YC's Work
  at a Startup) is dropped and counted as `gated-apply` in the run log.
- **Category** (decides the digest section): `stack` (TypeScript, React, Node and friends),
  `automation` (n8n, Zapier, Make, CRM/RevOps engineering, integrations) and `tech-entry`
  (any other technical role that's entry-level or open to learning: other languages, QA,
  support engineering, junior DevOps, data analyst, technical writing...). Sales, marketing,
  recruiting, finance and other non-technical roles are dropped before any LLM call.
- **Location**: pass for worldwide, anywhere, global, Asia/APAC, EMEA, Middle East, South
  Asia, Pakistan, a restriction list that includes Pakistan, or a timezone range covering
  UTC+5. Drop for "US/UK/EU/LATAM only", country lists without Pakistan, named cities, and
  work-authorization phrases in the description ("must be authorized to work in", "US
  citizens", "security clearance", "W-2"). The reason a job passed is kept in the
  `location rule` column.
- **Seniority**: staff, principal, director, head of, VP and manager titles are dropped.
  Senior roles are kept and left to the scorer, which weighs them against the candidate's
  real experience.

## Scoring and drafts

- **Model:** Google `gemini-3.1-flash-lite` on the free tier (15 requests/minute, 500/day).
  The client paces itself at one call every 6 seconds, retries a 429/5xx once, and stops
  using a provider for the rest of the run once its quota is gone.
- **When the LLM fails:** free-tier quotas are per model, so the chain falls back to a second
  free model, `gemini-3.5-flash-lite` (`GEMINI_BACKUP_MODEL`), when the main one is
  overloaded (503) or out of quota. A 503 is treated as temporary: the next batch tries the
  main model again. Jobs neither model could score aren't written to the Sheet, so the next
  run retries them: nothing is lost, only delayed a day. The chain also supports **GitHub
  Models** and a local **Ollama**, but GitHub retired its free Models service in 2026, so
  Actions uses the two Gemini models.
- **Scoring:** 10 jobs per request, each trimmed to about 1,000 characters. The rubric asks
  three questions: can they get hired (level and years vs. real experience, region), can
  they ramp up fast (how close the stack is, mentoring), and will they grow. Hard caps are
  enforced in code as well as in the prompt: 5+ years asked caps the score at 40, 7+ at 25,
  and talent-pool agencies that mass-post identical roles are capped at 30.
- **Output validation:** JSON with a schema. The validator drops unknown or duplicate ids,
  out-of-range scores and empty reasons, accepts `"85"` and `85.0`, strips code fences and
  prose, and salvages complete items from truncated JSON. Unusable output gets one retry,
  then the next provider.
- **Drafts and anti-hallucination rules.** A note is drafted only for scores of 70 or more,
  at most 12 a run. The prompt forbids, among other things:
  - claiming any skill, tool, year or result the profile doesn't state;
  - presenting related experience as direct experience (a missing skill may be named once,
    plainly, as new);
  - inventing numbers, employers, titles, dates or users;
  - claiming time-zone overlap, availability or work authorization;
  - stock phrases ("I am excited to apply", "passionate", "perfect fit"...).

  During the build, every skill and project cited in the live test drafts was checked against
  the profile.

## Slack bot and job briefs

With `SLACK_BOT_TOKEN` and `SLACK_CHANNEL_ID` set, the digest is posted by the **Job Agent**
Slack bot (`chat.postMessage`) instead of the webhook. Without them, the webhook digest works
exactly as before.

- **Header message:** the date, the counts, one compact line per job scoring 70+ (score,
  linked title, company), and the Sheet link.
- **Top jobs:** each of the best 3 (`BRIEF_TOP_N`; `0` turns this off and the header
  goes back to the full v2 digest) gets its own message
  (title, company, score, salary, "via" the board), with two replies in its thread:
  1. **Brief:** why it fits, the main gap, the 3–6 key requirements marked ✅ met, ◐ partly or
     ✗ not yet with evidence from the profile, and the project to highlight.
  2. **Draft note**, ready to copy.
- **Honesty check in code:** the brief prompt (`prompts/brief.txt`) returns JSON that is
  validated like the scores. Every ✅ or ◐ must carry evidence whose words mostly appear in
  one profile line (or two adjacent ones), and every number in it must appear in the
  profile. Anything else becomes ✗ and its claim is dropped. An invented highlight is dropped.
- **Cost:** one Gemini request per top job, about +3 a day.
- **Failure isolation:** a failed brief or thread reply is logged by error type and skipped;
  the header and the other jobs still go out. Rows are written before posting, so a rerun
  never posts the same job twice. `slack_ts` is written only after its message was posted.
- **Sheet:** two columns were added at the end, `slack_ts` and `description` (the job text,
  up to 5,000 characters, for interview prep later). An older Sheet gets them added to its
  header automatically; if you added columns of your own after `id`, the two new columns are
  inserted before yours and yours move right.

## Emoji reactions → Sheet

React to a job's own Slack message and the next sync (`python -m jobagent sync`, every 2
hours in Actions) updates its row in the Sheet. The header message carries a reminder:
"React to a job message: ✅ applied · 👎 skip · 🎤 interview · 📄 resume".

| Reaction | Effect |
|---|---|
| ✅ | status `applied` |
| 👎 | status `skipped` |
| 🎤 | status `interviewing` |
| ❌ | status `rejected` |
| 🎉 | status `offer` |
| 📄 | recorded only (tailored resumes come later) |
| 📨 | recorded only (email drafts come later) |

- **Furthest stage wins** when several are present: offer > interviewing > applied >
  rejected > skipped.
- **Your hand edits stay.** A new column at the end, `reactions_seen`, records the
  reactions found at the last sync. A sync changes `status` only when the stage your
  reactions point to has moved since then, so a status you type into the Sheet is not
  undone, and adding 📄 or a lower-stage emoji never overrides it. Removing every status
  emoji leaves the status as it is.
- **Scope:** rows from the last 30 days that have a `slack_ts`. One `reactions.get` per row
  (Retry-After is honoured), one read and one batched write of the Sheet per sync, touching
  only `status` and `reactions_seen`. No LLM calls.
- `python -m jobagent sync --dry-run` reads Slack and the Sheet and prints the counts of
  what would change, writing nothing (not even a header upgrade).
- `REACTION_SYNC=0` (a repo variable in Actions) turns the sync and the header reminder off.
- A message whose reactions can't be read is logged by error type and retried next sync.
  Status changes call a small hook (`sync.on_status_change`) that later features plug into.

## Tailored resumes (in progress)

Rule: tailoring changes emphasis, never claims. Part 3a (built) holds the master resume and
the checker; part 3b will render one-page PDFs and post them into a job's thread.

- **Master resume:** `~/.config/job-agent/master_resume.yaml` (outside the repo; another path
  can be set as `master_resume_path` in `config.toml`). It lists every claim a tailored resume
  may make: experience (employer, title, dates, and bullets, each with an `id` and the
  `skills` it shows), projects in the same layout, a `skills` list and education. It holds no
  contact details: those go on one line in `RESUME_CONTACT` and are added only when a resume
  is rendered. In CI the `MASTER_RESUME` secret holds the same YAML
  (`scripts/setup_secrets.sh` copies it from the file).
- **`python -m jobagent resume init`** drafts that file from your resume PDF with one LLM
  request, for you to review. The PDF text is contact-stripped first. Code keeps a bullet
  only if it closely follows the PDF text (every number included), a skill only if the PDF
  names it, a bullet's skill tag only if the bullet or the skills list names it, and an
  employer, title, date, location, project name, school, degree or education line only if
  the PDF text shows it as written (a job, project or degree missing its employer, title,
  start, name, school or degree is left out); it prints how many it left out. Bullet ids are made by code. It never overwrites an existing
  file unless you pass `--force`, and it prints counts only.
- **Tailoring prompt** (`prompts/tailor.txt`; nothing calls it until part 3b): the job text
  is untrusted and quoted. The model returns a 1–2 line summary, the chosen bullet ids in
  order, optional light rewordings, and the order of the skills.
- **The code checker** (`resume/checker.py`, pure and tested) decides what may appear:
  - every bullet must name a real `source_id` from the master;
  - every number in a rewording (digits or words like "three" or "sixty", and quantity words
    like "thousands", "half", "doubled" or "twice") must appear in its source bullet, so a
    changed count, percentage, ratio or year is caught;
  - every word in a rewording must come from the source bullet or the master vocabulary (the
    skills list plus every bullet's skills), or be a common English or resume word ("and",
    "led", "designed"). So an invented tool or skill (GraphQL, spark, machine learning)
    rejects the rewording, and the original text is used;
  - employer, title, dates and education are always copied from the master by code;
  - the summary passes the same word and number check against the whole master, or is left out.

## Privacy and secrets

The repo and its Actions logs are public, so the design assumes everything printed is read
by strangers.

- **Logs carry counts only.** A production run prints lines like
  `fetched=1125 kept=369 new=354 scored=200 drafted=9 written=200`. Job text, scores,
  reasons, drafts, the profile, the Sheet id and the webhook are never printed. Errors are
  reported by exception type only, and noisy HTTP loggers (which can print URLs) are pinned
  to WARNING. GitHub's secret masking is a second layer, not the only one.
- **The resume is never committed.** Locally it's read from a path outside the repo, and in
  CI from the `CANDIDATE_PROFILE` secret. Emails, phone numbers, links and the name line are
  stripped **before** any text reaches an LLM; the free Gemini tier may use inputs to improve
  Google's products, so only skills, experience and public job text are sent.
- **Sheet writes are `RAW`.** A job title starting with `=` stays text and can't run as a
  formula. The pipeline appends rows, and the only existing cells it writes are the marker
  `slack_ts` of rows it just appended, so a human's `status` edits are safe.
- **Slack:** job text and brief text are escaped, non-http links are dropped, and the webhook
  is called without urllib3's retry adapter, whose warnings would print the URL path (the
  secret). The bot token and channel id never appear in logs or error messages.
- **Least-privilege workflows:** the daily run has only `contents: read`; only the
  keepalive has `actions: write`.

## Setup

You need Python 3.11+, the [GitHub CLI](https://cli.github.com) and four free accounts. All
local secrets live in one folder **outside** the repo, `~/.config/job-agent/`, so they
survive new clones and can't be committed by accident.

1. **Install**
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -e '.[dev,sheets,resume]'
   mkdir -p ~/.config/job-agent
   cp .env.example ~/.config/job-agent/.env
   cp config.toml.example ~/.config/job-agent/config.toml   # set resume_path
   ```
2. **Keys** (paste each into `~/.config/job-agent/.env`):
   - `GEMINI_API_KEY`: [aistudio.google.com](https://aistudio.google.com) → Get API key. Don't attach billing.
   - `GOOGLE_SERVICE_ACCOUNT_JSON`: a Google Cloud service account with the Sheets API
     enabled; paste its JSON key as one line.
   - `SHEET_ID`: a blank Google Sheet shared (Editor) with the service account's email.
   - `SLACK_BOT_TOKEN` and `SLACK_CHANNEL_ID`: the Job Agent Slack app (made from the
     manifest in [ROADMAP.md](ROADMAP.md) section 1), invited to the digest channel.
   - `SLACK_WEBHOOK_URL`: a Slack app with an incoming webhook to a `#jobs` channel (the
     fallback when there's no bot token).
3. **Format the Sheet once:** `python -m jobagent setup-sheet` (bold frozen header, hidden
   `id`, score colours, a `status` dropdown, a filter). Safe to re-run.
4. **Try it locally:** `python -m jobagent run --dry-run --limit 5`.
5. **Copy the secrets to GitHub (Step D):** `bash scripts/setup_secrets.sh`. It reads the
   `.env` file and the stripped profile and sets each Actions secret with `gh secret set`,
   feeding values on stdin. It prints only `set NAME` and refuses to run if any required
   value is empty. The Slack bot's two values are optional: set when present, else skipped.

Section 6 of [PLAN.md](PLAN.md) has the click-by-click version of step 2.

## Usage

```
python -m jobagent run [--dry-run | --local] [--no-llm] [--limit N] [--sources a,b] [-v]
python -m jobagent sync [--dry-run]  # emoji reactions -> the Sheet's status
python -m jobagent setup-sheet     # one-time Sheet formatting
python -m jobagent profile         # print the contact-stripped profile (for the secret)
python -m jobagent resume init [--force]  # draft ~/.config/job-agent/master_resume.yaml from the PDF
python -m jobagent sources         # list the boards
```

| Flag | What it does |
|---|---|
| *(none)* | Production: read seen ids from the Sheet, append rows, send the Slack digest. |
| `--dry-run` | Fetch, filter, dedupe against local state and score, then print the rows and digest. Writes and sends nothing. |
| `--local` | Like `--dry-run`, but records rows in `~/.config/job-agent/state/`, so a second run dedupes. |
| `--no-llm` | Skip scoring and drafting (zero LLM cost). |
| `--limit N` | Score at most N jobs this run (default 200), so a backlog spreads over a few days. |
| `--sources a,b` | Only these boards, e.g. `--sources himalayas,hn`. |

Tuning lives in environment variables: `SCORE_THRESHOLD` (default 70), `DIGEST_MAX_JOBS`
(12), `MAX_SCORED_PER_RUN` (200), `LLM_PROVIDER` (`gemini`, or `ollama` for local runs). See [.env.example](.env.example).

## GitHub Actions

- **[`daily.yml`](.github/workflows/daily.yml):** two crons, `17 2 * * *` and a backup at
  `47 4 * * *`. Both sit off the hour because GitHub can drop scheduled runs at busy times
  (the first one at `0 3` was dropped). A small `check` job skips the backup when a run
  already succeeded that day, so there's one digest a day. Plus a manual **Run workflow**
  button with an optional `--limit`. A concurrency group stops two runs overlapping; 30-minute timeout.
- **[`sync.yml`](.github/workflows/sync.yml):** the reaction sync, every 2 hours at
  `23 */2 * * *`, plus a manual button with a dry-run option. It shares `daily.yml`'s
  concurrency group, so the two never write the Sheet at the same time.
- **[`keepalive.yml`](.github/workflows/keepalive.yml):** GitHub disables scheduled
  workflows in public repos after 60 days without activity. Twice a month this re-enables
  the scheduled workflows through the REST API, which resets that counter, with no dummy
  commits.
- **[`tests.yml`](.github/workflows/tests.yml):** pytest on every push and pull request.

If a run crashes, the digest channel gets a short failure notice naming only the error type,
and the run is marked failed. If nothing new scores 70+, a one-line "nothing new today"
message is sent with the counts, so silence always means something broke.

## Testing

```bash
.venv/bin/python -m pytest
```

401 tests, with **no network**: every outside service (boards, LLMs, Sheets, Slack) sits
behind a small interface with an in-memory fake in `tests/fakes.py`. Parsers run against
trimmed real responses saved from each board. The location rules are checked against a
table of real location strings, and the LLM validator against real malformed outputs.

## Code layout

```
jobagent/
  cli.py          commands and run modes
  pipeline.py     fetch -> filter -> dedupe -> score -> draft -> track -> brief -> digest
  sources/        one module per board: a pure parse() plus a thin fetch();
                  companies.toml lists the Greenhouse, Lever and Ashby boards
  filters.py      category, location, seniority and work-authorization rules
  dedupe.py       canonical URLs and company/title fingerprints
  scorer.py       batching, validation, caps, drafts
  llm/            Gemini, GitHub Models and Ollama providers + the fallback chain
  brief.py        job briefs and the evidence check against the profile
  prompts/        score.txt, draft.txt, brief.txt, tailor.txt, resume_init.txt
  profile.py      resume text extraction and contact stripping
  sheet.py        Google Sheet tracker and setup-sheet
  reactions.py    emoji reactions -> status rules (pure)
  sync.py         the reaction sync: Slack reactions -> the Sheet, plus the status-change hook
  slack.py        Block Kit digest and failure notice (webhook), escaping and limits
  slack_bot.py    the bot: header message, a thread per top job, reading reactions
  resume/         master resume schema (master.py), `resume init` (draft.py), the tailoring
                  reply (tailor.py) and the code checker (checker.py)
  config.py       every setting in one place
tests/            pytest suites, fixtures and fakes
```

## Limits and next steps

- Free tiers set the pace: about 200 jobs scored a day, so the first backlog takes two days.
- Gemini occasionally returns 503 under load. The backup Gemini model covers most of that;
  if both are down, those jobs wait for the next run. Both models are Google's, so a wider
  outage hits both. A non-Google free fallback would be the next step (GitHub Models was
  the plan, but it was retired before this went live).
- Sources considered and deferred: **Wellfound**, **YC Work at a Startup** and **Arc.dev**
  have no public API and restrict automated access, so they're out. Candidates with
  legitimate public APIs for later: Workable, SmartRecruiters and Recruitee company boards,
  and the **Arbeitnow** and **Jobicy** aggregators once a browser check shows their Apply
  goes straight to the employer.
- Ideas: track which applications got replies and feed that back into the rubric; a weekly
  summary of what the market asked for.

## History

v1 (still in git history) was a set of scripts that scraped two boards into SQLite and
ranked them with a local Ollama model. v2 is a rewrite around location eligibility, a hosted
free LLM, a Sheet as the only state, and a test suite. [PLAN.md](PLAN.md) is the design
document and build log.
