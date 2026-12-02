# Job Agent v2: Plan

A free daily pipeline that finds remote software jobs open to candidates in Pakistan,
scores them against my resume with a free LLM, drafts short application notes, logs
everything to a Google Sheet and sends one digest a day. I review and apply myself.

Status: **built and running** (all milestones done, 2026-11-25). This is the design document
and build log; the [README](README.md) is the short overview. It was written as a plan before
any code, so it speaks in the future tense in places.

Decided with you (2026-11-25): digest goes to **Slack**, score threshold **70**, **Senior**
roles are kept and left to the LLM, and **automation gigs** appear in the digest and the Sheet.

---

## 0. What exists today and what to do with it

### What the repo has (about 2,300 lines of Python)

| Area | Files | State | Keep? |
|---|---|---|---|
| Entry point | `main.py` | Top-level script: fetch, then `INSERT OR IGNORE` into SQLite. No CLI, no config. | No |
| Sources | `scrapers/remoteok.py` | Works. But: no timeout, spoofs a `Mozilla/5.0` UA, ignores `location`, salary and date, and doesn't credit RemoteOK as its API terms require. | Idea only |
| | `scrapers/yc.py` | Scrapes `ycombinator.com/jobs` HTML and fetches every job page. Fragile, and scraping is out of scope for this project. | No |
| | `greenhouse/*` | Uses Greenhouse's public boards API (legitimate), but for 15 US-centric companies whose jobs are almost never open to Pakistan. | Later, maybe |
| Storage | `database/*` | SQLite file. Fine locally, but GitHub Actions has no persistent disk, so it can't be the source of truth there. | No |
| Filtering/ranking | `utils.py`, `config/keywords.py`, `ranking/*` | Keyword lists tuned for automation and VA/ops roles (`"make"`, `"ai"`, `"support"`), with substring matching (`"ai"` matches "maintain"). No location logic at all. | No |
| LLM | `experiments/assessment_utils.py`, `prompts/v3` | Ollama + qwen2.5:7b, with JSON validation and repair. The v3 prompt's "no unsupported claims" rules are good. | Prompt rules only |
| Eval | `experiments/eval/*` | Drift, consistency and hallucination audits for the Ollama runs. Thoughtful, but it serves a different design. | No (stays in git history) |
| Reports | `reports/*` | Ad-hoc SQL print scripts. | No |
| Tests | none | No tests, no dry-run, no CI, no `.env.example`. | |

### A privacy problem to fix before the repo goes public

An old experiment branch committed a sample resume with personal contact details. `main`
never contained it, and the repo was private at the time. Before making the repo public:
1. Build v2 on a fresh branch cut from `main`, so the resume never enters its history. (Done.)
2. Delete that experiment branch from the remote. (Done in session 5.)
3. Ask GitHub Support to purge the now-unreferenced commits. (Owner to-do: see session 5.)

From v2 on, the resume and every personal detail stay out of git. The resume is loaded at
runtime from a gitignored path locally, and from a secret in CI.

### Recommendation: rewrite inside the same repo

Start over in this repo, on a new branch cut from `main`. Reasons:
- Almost nothing matches the new goal. Sources, filters, scoring and storage all need
  different behaviour: location eligibility, cross-run dedupe without a local database,
  a hosted LLM, a Sheet and a digest. Patching would cost more than rewriting the ~600
  lines that matter.
- The code is script-shaped (work happens at import time, no functions to test), so it
  can't be tested without restructuring it anyway.
- Keeping the repo keeps the history and the name, and the rewrite is a clear "v2" story
  in the README for employers.
- What carries over: the RemoteOK fetch, the HTML-to-text cleanup, and the v3 prompt's
  anti-hallucination rules, reshaped for scoring and drafting.

---

## 1. Architecture

### Options

| | (a) Python on GitHub Actions cron | (b) Self-hosted n8n on my Mac |
|---|---|---|
| Runs when Mac is off/asleep | **Yes** | No. Misses days whenever the Mac sleeps. |
| Cost | Free (unlimited minutes for public repos) | Free |
| Secrets | GitHub Actions encrypted secrets | n8n credential store, local |
| Tests / dry-run | Native (pytest, CLI flags) | Hard. Workflows are JSON and need manual testing. |
| Version control | Plain code, reviewable diffs | Exported JSON blobs, noisy diffs |
| Portfolio value | Shows Python, testing, CI, API integration | Shows n8n (already on my resume) |
| Speed to build | Medium | Fast for me |

**Recommendation: (a) GitHub Actions.** "Runs every day on its own" is the core
requirement, and only (a) meets it without a machine staying on. It also gives tests and
a public, readable codebase, which is half the point of the repo.

Two gotchas to design around:
- **Public Actions logs.** Anyone can read the logs of a public repo. The pipeline will
  never print resume text, drafts or the Sheet ID. Logs show counts only. Secrets are
  masked automatically, but we won't rely on that alone.
- **Cron auto-disable.** GitHub disables scheduled workflows in public repos after 60
  days without repo activity. A small keepalive workflow re-enables the scheduled
  workflows through the API twice a month, with no dummy commits.

### Flow

```
GitHub Actions cron (02:17 UTC = 07:17 PKT, backup 04:47 UTC)  +  manual "Run workflow" button
        │
        ▼
 fetch ── RemoteOK, Remotive, We Work Remotely, Himalayas, HN Who is hiring
        │  normalize to one Job model (id, source, company, title, url, location,
        │  salary, posted_at, description, tags)
        ▼
 filter ── tech-role rules → category: stack | automation | tech-entry | (drop non-tech)
        │  location rule → worldwide | asia | emea | pakistan | (drop)
        │  seniority rule → drop staff/principal/director/manager titles
        ▼
 dedupe ── in-run (same job on 2 boards) + cross-run (already in the Sheet)
        ▼
 score ── LLM, batched: fit 0-100 + one-line reason   (only new, filtered jobs)
        ▼
 draft ── LLM, per job above threshold: 80-120 word tailored note
        ▼
 sheet ── append rows (never touches rows I've edited)
        ▼
 digest ── top N new jobs from today → Slack incoming webhook
```

### Code layout

```
jobagent/
  models.py          Job dataclass, stable id
  sources/           remoteok.py remotive.py wwr.py himalayas.py hn.py  (fetch + parse)
  filters.py         keyword, category, location, seniority rules
  dedupe.py          URL canonicalization + company/title fingerprint
  llm.py             Gemini client, fallback client, JSON validation
  prompts/           score.txt  draft.txt
  sheet.py           Google Sheets read (seen ids) + append
  digest.py          message formatting + Slack webhook send
  config.py          env vars + local config, all in one place
  cli.py             `python -m jobagent run [--dry-run] [--no-llm] [--limit N] [--sources ...]`
tests/
  fixtures/          trimmed real responses from each source
  test_parsers.py  test_filters.py  test_dedupe.py  test_digest.py  test_llm_parse.py
.github/workflows/daily.yml   tests.yml
```

Dependencies stay small: `requests`, `beautifulsoup4`, `gspread` + `google-auth`, `pypdf`
(local resume extraction), `pytest`. I'll call Gemini over plain HTTPS, with no SDK, so
model and provider swaps stay trivial.

---

## 2. Sources

> **Update, 2026-12-02 (v3 session 1.5a):** Remote OK, We Work Remotely and Remotive were
> removed because their Apply buttons need a paid plan or a job-board account. Only Himalayas
> and HN remain until session 1.5b adds direct company sources. See section 11.
>
> **Update, 2026-12-02 (v3 session 1.5b):** Greenhouse, Lever and Ashby company boards were
> added, reading the companies in `jobagent/sources/companies.toml`, and registered ahead of
> HN and Himalayas. See section 11.

I verified each one **live on 2026-11-25**: all returned HTTP 200 with parseable data.

| Source | Endpoint | Format | What I saw | Notes |
|---|---|---|---|---|
| RemoteOK | `https://remoteok.com/api` | JSON | 100 latest jobs. `location` is a free string: 64 "US Only", 7 "Worldwide", 3 "EMEA", 2 "Asia". Has `salary_min/max`. | **Terms:** must link back to the RemoteOK URL and name RemoteOK as the source. The Sheet keeps their URL plus a `source` column, and the digest says "via RemoteOK". |
| Remotive | `https://remotive.com/api/remote-jobs` (all categories; the category filter adds nothing at 15 jobs) | JSON | Only **15 jobs**, the full public feed. `candidate_required_location` is a clean string ("Worldwide", "USA", ...). | **Terms:** link back + credit, jobs delayed 24h, don't republish to job boards. Low volume, cheap to include. |
| We Work Remotely | `https://weworkremotely.com/remote-jobs.rss` (all) plus the `categories/remote-{full-stack,front-end,back-end}-programming-jobs.rss` and DevOps feeds | RSS | 209 full-stack items. `<region>` field: 131 "Anywhere in the World", 35 "USA Only", 18 "Asia Only". | Title is "Company: Role", so I'll split it. Best source by volume of eligible jobs. |
| Himalayas | `https://himalayas.app/jobs/api/search?q=…&country=Pakistan` and `…&worldwide=true`, run for a short query list (developer, engineer, junior, automation, QA, support engineer, react, python) | JSON | `country=Pakistan&q=react` → 115 jobs whose `locationRestrictions` include Pakistan or are empty. Has salary, seniority, timezone. | Server-side Pakistan eligibility, the most precise source. 20 per page. The main feed has moved to cursor pagination. Their robots.txt only disallows `?page=` HTML pages, and the API is public. |
| HN Who is hiring | Algolia `search_by_date?tags=story,author_whoishiring` → `items/{id}` | JSON | Nov 2026 thread `50338728`: 238 top-level comments. | Free text. Parse the first `Company \| Role \| Location \| …` line, then keep only comments that say REMOTE plus worldwide/anywhere/global/Asia/EMEA. Each comment is deduped by id across the month. |

Every request sends an honest User-Agent (`job-agent/2.0 (+repo URL)`), a timeout and one
retry. A failing source is logged and skipped. It never fails the whole run.

### Deferred, and why

- **Wellfound**: no public API, its terms forbid scraping, and it sits behind bot protection.
- **YC Work at a Startup**: needs a login, with no public API. The old `yc.py` scraped
  ycombinator.com HTML instead, which I'm dropping for the same reason.
- **Arc.dev**: no public jobs API, and its terms restrict automated access.
- **Later candidates worth a look** (legitimate public APIs, not verified yet): Jobicy's
  remote jobs API, which has geo filters, and Greenhouse/Lever/Ashby public board APIs for a
  hand-picked list of remote-first companies known to hire in Asia (the old `greenhouse/`
  idea, aimed better).

---

## 3. Filtering

All rules are plain, unit-tested functions. Words match on word boundaries, not substrings,
so the old `"ai"` matching "maintain" can't happen.

**Category (title + tags, then description).** The net is wide on purpose: any tech role I
could start in and learn on counts, not only my current stack.
- `stack`: roles on my current stack: typescript, javascript, react, next.js, node, nestjs,
  full-stack/fullstack, frontend/front-end, mongodb, mern.
- `automation`: n8n, zapier, make.com, gohighlevel, workflow automation, RevOps/CRM
  engineering, integrations, automation engineer, AI automation, low-code. Freelance and
  contract gigs are included.
- `tech-entry`: any other technical role that is entry-level or open to learning:
  - **Software roles in any language:** Python, Go, PHP, Java, Ruby, .NET, mobile (React
    Native, Flutter), and so on.
  - **Other technical roles:** QA/test engineer, technical/product support engineer,
    implementation/solutions/integration engineer, junior DevOps/cloud, IT support, data
    analyst, developer relations, technical writer, AI/LLM engineer, prompt/AI trainer.
  - **Signal words:** junior, entry level, graduate, trainee, intern, apprentice, associate,
    early career, "0-2 years", "will train", "no experience required".
  - Software roles in another stack with no seniority marker are kept too. The LLM judges
    how far the gap is.
- Dropped before any LLM call: non-technical roles (sales, account executive, marketing,
  recruiting/HR, finance, legal, customer service without a technical side, content
  writing, pure visual design), and research roles needing a PhD.
- Category is a label, not a gate: it decides which digest section a job lands in.

**What "fit" means to the scorer.** A strong score doesn't require an exact stack match. The
rubric weighs:
- **Can I get hired:** level and years asked vs. mine, and region eligibility.
- **Can I ramp fast:** how close the stack is (TypeScript to Python is closer than to
  embedded C), and whether the posting mentions mentorship or training.
- **Will I grow:** whether the role builds real engineering skills.

So a junior Python backend role at a team that mentors can outscore a senior React role
asking for 6 years. The one-line reason says which gap matters ("Go is new to you, but the
role is junior and mentored").

**Location eligibility (the `location rule` column records why a job passed):**
- Pass: worldwide, anywhere (in the world), global, Asia/APAC, EMEA, Middle East, South Asia,
  Pakistan, a Himalayas restriction list containing Pakistan, or a timezone range covering UTC+5.
- Drop: US/USA/Canada/UK/Europe/LATAM "only", single-country lists without Pakistan, named
  cities, and description phrases like "must be authorized to work in", "US citizens",
  "security clearance", "W-2", "must reside in", "US-based".
- Blank or unclear location → kept, labeled `unspecified`. The LLM is told to cut the score
  if the text hints at a region lock. (RemoteOK blanks are rare: 1 in 100 today.)

**Seniority:** titles with staff, principal, director, head of, VP or manager are always
dropped. **Senior** roles are kept and go to the scorer. The scoring prompt has the model work out the candidate's
real experience from the profile's dates, so a role asking for 5+ years scores low on its
own merits. Any years-of-experience requirement found
in the text is passed to the LLM as a hint.

**Dedupe:**
- Job id = hash of the canonical URL (tracking params stripped, lowercased host).
- In-run duplicates (same job on WWR and RemoteOK, say): fingerprint = normalized company +
  normalized title. The first source wins and the others go into a `also on` note.
- Cross-run: at start-up, read the `id` column from the Sheet. Every job that passed the
  keyword filter gets a row (even if it scored low), so it's never re-scored or re-sent.
  The Sheet is the single source of truth, so the Actions runner needs no database and no
  state commits.
- In dry-run, a local `~/.config/job-agent/state/seen.json` stands in for the Sheet.

---

## 4. Scoring and drafting with a free LLM

- **Primary: Google Gemini API, free tier** (an AI Studio key, with no billing account
  attached, so it can't charge). I'll use the cheapest current Flash-class model and confirm
  the exact model name and free quota with `models.list` on your key in M3, before relying on it.
- **Fallback: GitHub Models** (update, session 5: GitHub retired this service in 2026, so CI
  no longer uses it; see the progress log) (free and rate-limited, using the workflow's built-in
  `GITHUB_TOKEN` with `models: read`, so there's no extra key). This replaces Ollama in CI,
  because a 7B model on a 2-core runner is too slow. I couldn't confirm its catalog without
  that permission, so I'll verify it in M3. If it doesn't work, the fallback is simply "leave
  unscored jobs for tomorrow". **Ollama** stays as an optional local provider
  (`LLM_PROVIDER=ollama`) for runs on the Mac.
- **Token budget:**
  - Only jobs that pass the category, location and seniority filters and are new are scored.
    With the wider categories, I expect about 20-60 a day. Rough volume from today's feeds:
    - We Work Remotely: about 100 jobs a month across all categories, nearly all open
      worldwide.
    - RemoteOK: about 25 a day, about 12% of them eligible.
    - Himalayas: the largest source.
    - HN: a monthly burst of about 240 posts.
  - **First run** is a backfill of everything currently listed, possibly a few hundred jobs.
    It's capped with `--limit` and spread over the first 2-3 days, so it stays inside the
    free quota.
  - **Scoring is batched:** about 10 jobs per request, each trimmed to title + company +
    location + about 1,000 characters of description, plus a condensed ~350-token profile.
    That's about 2-6 requests a day.
  - **Drafts run one per job, only for scores at or above the threshold.** Each is an
    80-120 word note, capped at about 10 a day.
  - Total: about 20 requests and roughly 60-100k tokens a day, still small for a free tier.
- **Profile:** locally, `pypdf` extracts the resume from the path in
  `~/.config/job-agent/config.toml` (outside the repo). Contact lines (phone, email, LinkedIn) are stripped **before** anything
  goes to an LLM. In Actions, that same stripped text lives in the `CANDIDATE_PROFILE` secret.
  A helper script prints it so you can paste it into the secret, and it's never committed.
- **Privacy note:** Google may use free-tier Gemini inputs to improve its products. So the
  only things sent are the stripped profile (skills and experience, no contact details) and
  public job text.
- **Output contract:** JSON `{id, score, reason}`, validated (integer 0-100, reason ≤ 140
  chars, ids match the input). On a bad response: retry once, then fall back to the next
  provider, then leave the job unscored (score blank, retried next run). Draft rules come from
  the old v3 prompt: never claim a skill the profile doesn't name. Tone is direct, no clichés,
  with one concrete matching project.

---

## 5. Output

### Google Sheet tracker

One tab, `Jobs`, with columns:

`date | source | company | title | link | location rule | salary | score | reason | draft note | status | category | id`

(`category` is `stack`, `automation` or `tech-entry`.)

That's your 11 columns plus `category` and a hidden `id` for dedupe.
- `status` starts as `new`. The daily pipeline only **appends**. Since v3 session 2 the
  reaction sync also writes `status` (and its own marker columns) from emoji reactions, but
  only when the reactions moved since the last sync, so your hand edits to status stay safe.
- Auth uses a **Google Cloud service account** with the Sheets API enabled. It's free and
  needs no billing. You share the Sheet with the service account's email.
- I'll add conditional formatting on score and a filter view once, by hand or with a setup
  script.

### Daily digest: Slack incoming webhook

Telegram needs a VPN in Pakistan, so the digest goes to a **Slack incoming webhook** in a free
Slack workspace that only you are in:
- The Slack phone app gives a push notification.
- Sending is a single HTTPS POST, and the webhook URL is the only secret.
- Block Kit formatting gives clickable titles and clean sections.
- The free plan's 90-day message history doesn't matter, because the Sheet is the
  permanent record.

There is **one message per day**:
- Top new jobs scoring **70 or more**, grouped **My stack**, **Automation** and **Starter tech roles**,
  about 12 at most.
- Each job shows title, company, score, reason, salary if listed, the source ("via RemoteOK")
  and the link.
- The message ends with a link to the Sheet, where the full drafts live.
- If nothing new clears 70, a one-line "nothing new today (X fetched, Y filtered, Z scored)"
  message is sent instead, so silence always means the pipeline broke.
- If a run fails, a short failure notice goes to the same channel, with no stack trace or data.

---

## 6. Secrets and keys you'll create

None of these get committed. Locally they live in `.env` (gitignored), with `.env.example`
committed showing the names only. In CI they are GitHub Actions secrets.

| Name | What | How to get it |
|---|---|---|
| `GEMINI_API_KEY` | LLM | aistudio.google.com → Get API key → create in a new project. Don't attach billing. |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Sheets write | console.cloud.google.com → new project → enable **Google Sheets API** → IAM → Service accounts → create → Keys → add JSON key. Paste the whole JSON as the secret. |
| `SHEET_ID` | Tracker | Create a blank Google Sheet, share it (Editor) with the service account email, and copy the id from its URL. |
| `SLACK_WEBHOOK_URL` | Digest | slack.com → create a free workspace (e.g. "job-agent") with a `#jobs` channel → api.slack.com/apps → **Create New App** → From scratch → **Incoming Webhooks** → On → **Add New Webhook to Workspace** → pick `#jobs` → copy the URL. Then install the Slack phone app and turn on notifications for `#jobs`. |
| `CANDIDATE_PROFILE` | Scoring input | `python -m jobagent profile` prints the stripped resume text. Paste it into the secret. |

`GITHUB_TOKEN` is built in, so there's nothing to create for it. I'll add a `scripts/setup_secrets.sh`
walkthrough that calls `gh secret set` for each secret, so the values never touch the repo or shell history.

---

## 7. Tests and dry-run

- `pytest` covers:
  - Parsers: each source against a trimmed real fixture, saved from today's responses.
  - Location rules: a table of about 40 real location strings, each with its expected
    pass or drop.
  - Category and seniority rules.
  - URL canonicalization and fingerprint dedupe.
  - The LLM JSON validator, including malformed outputs taken from the old
    `failed_response_*.json` files.
  - Digest formatting and the length cap.
- No network in tests. LLM, Sheet and Slack are behind small interfaces with fakes.
- `tests.yml` runs pytest on every push. Locally, one test run at a time.
- `--dry-run` fetches, filters, dedupes (against local state) and scores. It prints
  the would-be Sheet rows and the digest, but writes nothing and sends nothing.
- `--local` is a dry-run that also records rows and seen ids in `~/.config/job-agent/state/`, so
  cross-run dedupe can be checked before any Google account exists.
- `--no-llm` skips scoring, for zero-cost runs. `--limit N` caps how many jobs are sent to
  the LLM.

---

## 8. Milestones (each one runs end to end)

| # | Milestone | Proof it works |
|---|---|---|
| M0 | Fresh branch from `main`. Remove old modules. Scaffold the package, `pyproject.toml`, `.gitignore` (adds `.env`, `config.local.toml`, `.state/`, `*.pdf`, `failed_response*`), `.env.example`. Add the CLI skeleton and pytest. | `python -m jobagent run --dry-run --no-llm` prints "0 sources". Pytest is green. |
| M1 | Five source adapters + Job model + fixtures + parser tests | Dry-run prints per-source counts from live data. |
| M2 | Filters + dedupe + tests | Dry-run prints kept jobs with category and location rule, plus a "dropped because" summary. |
| M3 | Profile extraction + LLM scoring/drafting (Gemini, then fallback check) | `--dry-run --limit 5` prints scores, reasons and drafts for 5 real jobs. |
| M4 | Google Sheet writer + Sheet-based cross-run dedupe | A real run fills the Sheet. A second run adds 0 duplicate rows. |
| M5 | Slack digest | A real digest arrives in `#jobs` on your phone. |
| M6 | `daily.yml` (cron + manual trigger + keepalive) + `tests.yml` + secrets script | A manual Actions run fills the Sheet and sends the digest without your Mac. |
| M7 | Portfolio README (what, architecture diagram, setup, sample digest screenshot with personal bits blurred), cleanup | README reviewed. Then, with your go-ahead: delete the old experiment branch, push, make the repo public. |

Commits are small, with short imperative subjects. Nothing is pushed until the owner says so.

v2 is built in a separate git worktree cut from `main`, so the old experiment branch stays
untouched.

---

## 9. Choices (settled)

1. Digest channel: **Slack incoming webhook** (Telegram needs a VPN in Pakistan).
2. Threshold for drafts and the digest: **70**. It's a config value, so changing it later
   is one line.
3. Senior titles: **kept**, scored by the LLM against my actual experience.
4. Automation gigs: **in the digest**, as their own section, **and in the Sheet**.
5. Scope: **any tech role I could start in and learn on**, not only full-stack (added
   2026-11-25). Three categories: `stack`, `automation`, `tech-entry`.

---


## 10. Build order and sessions

One build lane, run in order. The work is split into **sessions** so that each one starts
with a small context. A new session reads this plan and the progress log below, and the
code itself is the rest of the hand-off.

| Session | Milestones | What the owner does before or during it | Ends when |
|---|---|---|---|
| 1 | Plan + M0 | Approve the plan | Contracts, dry-run CLI and tests are committed ✅ |
| 2 | M1 sources + M2 filters/dedupe | Nothing. Optionally create the Gemini key (step A below) | A dry-run prints real, filtered, deduped jobs from all five sources ✅ |
| 3 | M3 LLM scoring + drafts | **Step A done before starting** | `--dry-run --limit 5` shows real scores, reasons and drafts |
| 4 | M4 Sheet + M5 Slack | **Steps B and C done before starting** | Rows land in the real Sheet and a digest arrives in Slack ✅ |
| 5 | M6 GitHub Actions + M7 README, publish | Step D during the session, then approve the push and publishing | The daily run works with the Mac off, and the repo is public |

### Owner steps (each one is done in a browser; values go in `~/.config/job-agent/.env`)

Never paste a key into a chat. Open the file with
`open -e ~/.config/job-agent/.env`, paste the value after the `=`, and save.

- **A. Gemini key, about 5 minutes.**
  1. Go to aistudio.google.com and sign in.
  2. Click **Get API key** → **Create API key** and let it create a new project.
  3. Copy the key into `GEMINI_API_KEY=`.
  4. Don't add a billing account. Without one, it can't charge.
- **B. Google Sheet + service account, about 20 minutes.** Session 4 walks through it click
  by click. Outline:
  1. console.cloud.google.com → new project `job-agent`.
  2. Enable the **Google Sheets API**.
  3. IAM & Admin → Service accounts → Create, then Keys → Add key → JSON. Open the
     downloaded file in TextEdit, copy everything, and paste it into
     `GOOGLE_SERVICE_ACCOUNT_JSON=` as one line. Then delete the downloaded file.
  4. Create a blank Google Sheet named "Job tracker". Share it as Editor with the service
     account's email (it ends in `iam.gserviceaccount.com`).
  5. Copy the long id from the Sheet's URL (between `/d/` and `/edit`) into `SHEET_ID=`.
- **C. Slack webhook, about 10 minutes.**
  1. Create a free Slack workspace with a `#jobs` channel.
  2. api.slack.com/apps → Create New App → From scratch.
  3. Incoming Webhooks → On → Add New Webhook → `#jobs`.
  4. Copy the URL into `SLACK_WEBHOOK_URL=`.
  5. Install the Slack phone app and turn on notifications for `#jobs`.
- **D. GitHub secrets, about 5 minutes, in session 5.** Run one script that copies the
  values from `~/.config/job-agent/.env` into the repo's Actions secrets with
  `gh secret set`. The values are never printed.

### Rules every session follows

- Work on a branch cut from the previous session's branch. Never push without the owner's
  go-ahead.
- Run one test command at a time: parallel runs have crashed this Mac.
- Before finishing, commit, then update the progress log below: what's done, what's next,
  and any surprises.

## 11. Progress log

- **Session 1 (2026-11-25): Plan + M0 done.**
  - Branch `v2`: contracts (`models.py`, `interfaces.py`), pipeline, dry-run/`--local`
    CLI, local stand-ins and 31 tests.
  - All local secrets and settings live in `~/.config/job-agent/`, outside the repo.
    `config.toml` already points at the resume, and `.env` has empty slots for the keys.
  - `filters.py` and `dedupe.py` are deliberate stubs that keep everything.
  - Raw feeds saved on 2026-11-25 are in `/tmp/jobsrc/*.out`, useful for test fixtures,
    but `/tmp` may be cleared, so re-fetch them if they're gone.
  - **Next: session 2, M1 + M2.**
- **Session 2 (2026-11-25): M1 sources + M2 filters/dedupe done.**
  - Branch `claude/v2-session2-c0ec9f` (cut from `v2` at `8da75aa`). 238 tests pass.
  - **Sources** (`jobagent/sources/`): himalayas, wwr, remoteok, remotive, hn, registered in
    that priority order. Each has a pure `parse(payload)` tested against trimmed fixtures in
    `tests/fixtures/`, plus a thin `fetch`. Shared helpers are in `sources/_util.py`.
  - **Filters** (`filters.py`): `evaluate`, `location_rule`, `work_authorization_lock`,
    `required_years` (not used yet: session 3 passes it to the LLM as a hint). Drop labels are
    `DROP_LABELS` = non-tech, seniority, location, work-authorization.
  - **Dedupe** (`dedupe.py`): id or company+title fingerprint; first source wins, others go to
    `also_on`.
  - **Live dry-run, 2026-11-25:** fetched himalayas=391, wwr=381, remoteok=100, remotive=15,
    hn=238 (1,125 total, ~18 s). 368 passed the filters, 15 duplicates, 353 new. Kept per
    source: himalayas 246, wwr 87, hn 13, remotive 4, remoteok 3. Categories: tech-entry 216,
    stack 112, automation 25. Location rule: worldwide 217, pakistan 120, asia 12, emea 3,
    unspecified 1. Dropped: non-tech 346, location 292, seniority 110, work-authorization 9.
    A second `--local` run reported all 353 as already seen.
  - **Contract change:** `RunOptions.track_unscored` (default False) in `pipeline.py`. Unscored
    jobs are never tracked, so `--local --no-llm` could never show cross-run dedupe working.
    The CLI sets the flag only for `--local --no-llm`. Production behavior is unchanged.
  - **Surprises:**
    - WWR's `<country>` field is a real restriction: "Anywhere in the World" plus a country
      means "only these countries". Its board category is often wrong (statisticians filed under
      Full-Stack), so it's not used as a tag.
    - Source tags are too noisy to prove a role is technical: the title decides.
    - Remote OK and HN add little: 64 of 100 Remote OK jobs are US-only, and most HN posts are
      US-remote or onsite. A bare HN "REMOTE" is dropped, per section 2.
    - Same job on two boards is rare (1 today). Most duplicates are reposts within one board.
    - A few Himalayas "talent pool" companies (Hivex, micro1, Xperteez) post many near-identical
      jobs. The scorer should rank those low.
    - `test_cli_dry_run_with_no_sources` was hitting the live sites once sources existed. It now
      patches the registry empty.
  - **Next: session 3, M3.** Needs owner Step A (Gemini key) first, and must be cut from this
    branch.
- **Session 3 (2026-11-25): M3 LLM scoring + drafts done.**
  - Branch `claude/v2-session3-b32d99` (cut from `claude/v2-session2-c0ec9f` at `2c12084`). 306 tests pass.
  - **Profile** (`profile.py`): pypdf in layout mode (plain mode gave one word per line), then
    `strip_contacts` removes emails, phones, URLs, bare domains (LinkedIn, GitHub, the company
    site) and the name line, which becomes "The candidate". `CANDIDATE_PROFILE` wins when set.
    `python -m jobagent profile` prints the stripped text for the session 5 secret. Checked on the
    real resume with counts only: 0 emails, phones, links or name parts left, ~900 tokens.
  - **Model: `gemini-3.1-flash-lite`** (override with `GEMINI_MODEL`). `models.list` on the owner's
    key lists it, stable, 1,048,576 input / 65,536 output tokens. It is the cheapest current,
    stable Flash-class model that's open to new users (`gemini-2.5-flash-lite` is cheaper but
    limited to existing users, and `gemini-2.5-flash` is retired on 2026-12-01). Calls succeed
    with no billing on the key.
  - **Free-tier limits could not be confirmed:** the docs say per-model RPM/TPM/RPD are only shown
    in AI Studio (aistudio.google.com/rate-limit), and responses carry no limit headers. So the
    client paces at 6 s between calls (10 per minute), retries a 429/5xx once after a short wait
    (server delay, capped at 20 s), and gives up at once when Google asks for a longer wait (daily
    quota gone). Thinking is set to "minimal". This session used about 15 requests.
  - **Fallbacks:** chain = configured provider, then the other hosted one with credentials, then
    unscored. A provider that hits 429 after its retry, or a 4xx, is skipped for the rest of the
    run. **GitHub Models is implemented but not verified live:** from this Mac, `models.github.ai`
    answers every request (catalog and chat) with a bare `200 OK` text body, and the `gh` login
    token has no `models` scope anyway. Verify it in session 5 from Actions (`permissions: models:
    read`, `GITHUB_TOKEN`). **Ollama** is implemented (`LLM_PROVIDER=ollama`) but untested: not
    installed here.
  - **Scorer** (`scorer.py`, prompts in `prompts/`): batches of 10 with short ids (`j1`...) mapped
    back to real ids, JSON mode with a schema. The validator drops bad items (unknown or duplicate
    ids, scores out of 0-100, empty reasons), accepts `"85"` and `85.0`, strips fences and prose,
    and salvages complete items from truncated JSON. Unusable output: one retry, then the next
    provider. `category` and `location_rule` are recomputed with `filters.evaluate` inside the
    scorer, so the `Scorer` contract didn't change.
  - **Quality notes from the live runs** (`--limit 5`, `--limit 20`, and a hand-picked batch of 10):
    - Junior React/full-stack roles scored 75-85. The Customer.io senior backend role (7+ years)
      scored 25. All Hivex, micro1 and Xperteez posts scored 25-30. Philippines-only and US-locked
      jobs that slipped past the filters were caught at 30.
    - The model once ignored the 7+ years cap (it gave 40), so the 5+ (40) and 7+ (25) caps are
      now also enforced in code after scoring (`apply_caps`).
    - Drafts: every skill and project they cite was checked against the profile. Missing skills
      are framed as "new to me". Early drafts added a time-zone claim, generic padding ("managing
      state") and filler endings, so `draft.txt` now bans those. Notes land at 105-115 words.
  - **Settings added** (`config.py`, all optional): `GEMINI_MODEL`, `GITHUB_MODELS_TOKEN` (falls
    back to `GITHUB_TOKEN`), `GITHUB_MODELS_MODEL`, `OLLAMA_MODEL`, `OLLAMA_URL`,
    `SCORE_BATCH_SIZE`, `MAX_DRAFTS`, `DESCRIPTION_CHARS`, `MAX_SCORED_PER_RUN` (default 100,
    which is now the default `--limit` when the LLM is on, so the ~350-job backlog spreads over
    about 4 days).
  - The `llm.py` in section 1's layout became a package: `jobagent/llm/` (base, gemini,
    github_models, ollama).
  - **Next: session 4, M4 + M5.** Needs owner Steps B and C first, and must be cut from this
    branch.
- **Session 4 (2026-11-25): M4 Sheet tracker + M5 Slack digest done.**
  - Branch `claude/v2-session4-e7199c` (cut from `claude/v2-session3-b32d99` at `d9485c4`). 340 tests pass.
  - **Sheet** (`sheet.py`): auth from the JSON string (`Credentials.from_service_account_info`).
    One `Jobs` tab, created as the first tab if missing; the header is written when the tab is
    empty, and a header that doesn't match `SHEET_COLUMNS` stops the run before anything is written
    (extra owner columns to the right are allowed). `seen_ids` reads only the `id` column. `append`
    is one `append_rows` call with `value_input_option="RAW"` (a title starting with `=` stays text)
    and never edits existing rows. `python -m jobagent setup-sheet` freezes and bolds the header,
    sets widths, wraps `reason`/`draft note`, hides `id`, adds score colours (70+ green, 50-69
    yellow), a strict `status` dropdown (new, applied, skipped, interviewing, rejected, offer) and
    a filter row. It's idempotent: re-running replaces only its own score rules.
  - **Slack** (`slack.py`): Block Kit header with date and count, a stats line, one section per
    category, each job as linked title, company, score, salary, reason and "via <label>", then a
    footer with the Sheet link and any failed sources. Plain-text fallback is the escaped
    `render_text`. Empty days send "Nothing new at 70+ today (counts)". Job text is escaped
    (`& < >`, `|` in link text), non-http links are dropped, fields are cut to fit, blocks capped at 50.
    The webhook uses a plain `requests.Session` with no retry adapter, because urllib3's retry
    warnings print the URL path (the secret); network errors are re-raised without the URL.
  - **Production wiring** (`cli.py`): plain `run` checks `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`
    and `SLACK_WEBHOOK_URL` up front and names any that are missing. Setup errors after the notifier
    exists, and any crash during the run, post `send_failure(<exception type>)` and exit non-zero
    (2 for setup, 1 for a crash). Production prints counts only. urllib3/google/gspread loggers are
    pinned to WARNING.
  - **`MAX_SCORED_PER_RUN` raised from 100 to 200.** The owner confirmed the free-tier limits for
    gemini-3.1-flash-lite in AI Studio: 15 RPM, 250K TPM, 500 RPD. A 200-job run is about 20 scoring
    calls plus up to 12 drafts (~32 requests, ~5K tokens each), and pacing stays at 6 s per call
    (10 a minute, under 15). The ~350-job backlog clears in about 2 days.
  - **Real runs, 2026-11-25:**
    - `setup-sheet` twice: still exactly 2 score rules, frozen header, filter on, header correct.
    - `run --limit 20`: fetched 1,125, kept 369, 354 new, 20 scored, 3 drafted (75, 75, 80),
      **20 rows written**, all aligned, drafts exactly on the 70+ rows. Slack accepted the digest
      (11 blocks, HTTP 200).
    - Second `run --limit 20`: **20 already seen, 0 duplicate rows**. Gemini returned 503 on the
      second batch (retried once, then gave up), so 10 were scored, 1 drafted, **10 rows written**
      (30 in total). The 10 unscored jobs weren't tracked, so they're retried next run. Digest sent
      (7 blocks).
    - Controlled failure (pipeline patched to raise `ControlledTestFailure`): the real top-level
      handler posted the notice, which names only the type, and exited 1.
    - Repo and this session's history scanned for the Sheet id, webhook, Gemini key and
      service-account email/key id: none found.
  - **Surprises:**
    - Gemini 503 (overloaded) happened on a confirmed free-tier key. With no GitHub Models token
      locally there was no fallback. In Actions, `GITHUB_TOKEN` gives one, so verify it in session 5.
    - A new Google Sheet has an empty `Sheet1` tab. The code leaves it alone; the owner can delete it.
    - The Slack delivery check is HTTP 200 from the webhook. The owner checked `#jobs` and confirmed the digest looks right.
  - **Next: session 5, M6 + M7** (GitHub Actions daily run, Step D secrets script, README,
    publish). Must be cut from this branch.
- **Session 5 (2026-11-25): M6 GitHub Actions + M7 README done, repo published.**
  - Branch `claude/v2-session5-0d8778` (cut from `claude/v2-session4-e7199c` at `0bda440`),
    fast-forwarded onto `main`. 340 tests pass locally and in Actions.
  - **`daily.yml`:** cron `0 3 * * *` (08:00 PKT) + `workflow_dispatch` with an optional
    `limit` input (validated as a whole number, passed through env, never inlined into the
    script). `permissions: contents: read` only. Concurrency group `daily-run` (queues, never
    overlaps), `timeout-minutes: 30`, `actions/checkout@v7` (no persisted credentials),
    `actions/setup-python@v7` with Python 3.12 and pip caching, `pip install -e '.[sheets]'`
    (pypdf is imported lazily, so no resume extra: CI reads `CANDIDATE_PROFILE`).
    `PYTHONUNBUFFERED=1` keeps printed counts and warnings in order. Secrets:
    `GEMINI_API_KEY`, `GOOGLE_SERVICE_ACCOUNT_JSON`, `SHEET_ID`, `SLACK_WEBHOOK_URL`,
    `CANDIDATE_PROFILE`.
  - **`tests.yml`:** pytest on every push and pull request, `.[dev,sheets,resume]`.
  - **Keepalive decision:** a separate `keepalive.yml` runs on the 1st and 15th
    (`17 4 1,15 * *`, twice because scheduled runs are sometimes skipped) and calls
    `PUT /repos/{repo}/actions/workflows/{daily,keepalive}.yml/enable` with the built-in
    `GITHUB_TOKEN` and `permissions: actions: write`. No commits. GitHub doesn't document
    whether re-enabling resets the 60-day counter, but the established community tools rely
    on exactly that (keepalive-workflow v2's API mode, which replaced its dummy commits, and
    gh-workflow-immortality), and verified live: the manual run re-enabled both workflows.
    Safety net if it ever fails: the digest is sent every day (even "nothing new"), so a
    missing digest is the alarm, and GitHub emails the owner when it disables a workflow;
    re-enabling is one click in the Actions tab.
  - **`scripts/setup_secrets.sh` (Step D):** reads `~/.config/job-agent/.env` with
    python-dotenv and the profile from `python -m jobagent profile`, refuses if any value is
    empty (sets nothing), feeds each value to `gh secret set` on stdin, prints only `set NAME`.
    Written for macOS's bash 3.2 (no associative arrays). Tested with a stub `gh`. The owner
    ran it; `gh secret list` shows all five names.
  - **README** rewritten as a portfolio piece: what and why, a mermaid diagram, sources with
    attribution, filtering, scoring and the draft anti-hallucination rules, privacy, setup,
    CLI, Actions, testing, limits. `docs/digest.png` is a real digest screenshot from the owner,
    checked by eye (no Sheet link, webhook, name, email or phone) and stripped of its EXIF/XMP
    metadata. This file was made to read as a design doc (status line, no personal experience
    details).
  - **Live runs on GitHub (repo still private):**
    - Manual run 1 (default settings): success in 13 min. fetched=1126 kept=370
      already_seen=29 new=326 scored=200 drafted=11 written=200. The Sheet went from 30 to 230
      rows, 230 unique ids. One Gemini call timed out (ReadTimeout after one retry), so one
      draft was skipped. The owner confirmed the digest arrived in Slack.
    - Logs checked line by line: counts and the three warnings only. No key, Sheet id,
      webhook, service-account detail, profile line, job title, reason or draft.
  - **GitHub Models fallback: does not work, because GitHub retired the service** (retirement
    started June 2026 and was reported complete in August 2026). `models.github.ai` now answers
    every request, including the catalog and requests with a fake token, with `200 text/plain
    OK`. That is the "bare 200 OK" session 3 saw from the Mac. Verified live from Actions twice:
    run 1 logged `github: response was not JSON`, and a forced run (`LLM_PROVIDER=github`,
    `--limit 3`) tried GitHub first, skipped it, and Gemini scored all 3 (written=3, owner
    confirmed the digest). So `daily.yml` dropped `models: read`, the `GITHUB_TOKEN` env and
    the provider input. The provider code stays for anyone who still has access. In CI, Gemini
    is the only provider, and jobs it can't score wait for the next run.
  - **Publishing:** Gate 1, `main` fast-forwarded to v2 (`23f5800..df82c5f`, then the
    screenshot and the CI fix). Gate 2, the old experiment branch with the resume was deleted
    from the remote, and no remaining branch, tag or PR contains that commit or file. Gate 3,
    the repo is **public**; all three workflows are active. Every push was scanned first for the
    resume, phone, emails, keys, Sheet id, webhook and service-account details: none found.
  - **Surprise:** deleting the branch doesn't hide it fully. GitHub's repo Activity view still
    lists the deleted branch's pushes, and the old commits are still served by id. The owner
    was told and chose to publish now and ask GitHub Support for a purge.
  - **Owner to-dos:**
    - Ask GitHub Support (support.github.com → "Remove data from a repository") to purge the
      deleted experiment branch's unreferenced commits and cached views. The commit id is in
      the owner's local checkout and the session notes, not here.
    - The owner's local checkout still has that branch and uncommitted work. Keep the resume
      out of any future push.
    - Optional: delete the empty `Sheet1` tab in the Sheet.
  - **Next (ideas, not scheduled):** a second free Gemini model as the CI fallback (free-tier
    quotas are per model); the Jobicy source; reply tracking.
- **2026-11-26: the first scheduled run never fired.**
  - The workflow was active and the cron was valid, but GitHub started no run at 03:00 UTC.
    GitHub's docs warn that scheduled runs can be delayed or dropped under load, and that the
    top of the hour is the busiest time.
  - Fix:
    - The cron moved off the hour, to `17 2 * * *` (07:17 PKT).
    - A backup slot was added at `47 4 * * *` (09:47 PKT).
    - A `check` job (`actions: read`) skips a scheduled run when a run already succeeded that
      UTC day, so there's still one digest a day. Manual runs always go ahead.
  - That day's digest was sent by a manual run.
- **2026-11-26: backup Gemini model added.**
  - Gemini 3.1 Flash Lite returned 503 (overloaded) on 2 of the day's batches, and with GitHub
    Models retired there was no fallback.
  - The chain now puts a second free model right after the main one: `gemini-3.5-flash-lite`
    (`GEMINI_BACKUP_MODEL`; `none` turns it off). It has its own per-model quota: 15 RPM and
    250K TPM, confirmed in AI Studio.
  - It runs as a separate provider named `gemini-backup`, so a 429 disables only that model.
    A 503 doesn't disable anything: the main model is tried again on the next batch.
  - Live check: in a dry-run of 10 real jobs, the backup model scored all 10 sensibly and
    drafted one note. The note cited only resume facts; one mild stretch was "ship in
    TypeScript and Python".
  - 347 tests pass.
- **2026-12-01: v3 session 1, Slack bot + job briefs (branch `v3-s1-slack-bot`).**
  - **Built:**
    - `slack_bot.py`: with `SLACK_BOT_TOKEN` and `SLACK_CHANNEL_ID` set, the bot posts a
      header message (date, counts, one line per 70+ job, Sheet link), then each of the top
      `BRIEF_TOP_N` (default 3, `0` = off) as its own message with two thread replies: the
      brief and the draft note. Without the bot, the webhook digest is unchanged.
    - `brief.py` + `prompts/brief.txt`: JSON brief (why, main gap, 3–6 requirements marked
      met / partly / not yet, project to highlight), validated like the scores. Code check:
      evidence must mostly match one profile line (or two adjacent), and every number in it
      must be in the profile; otherwise the requirement becomes "not yet" and the claim is
      dropped. Budget: +3 Gemini requests a day.
    - Sheet: `slack_ts` and `description` (5,000 chars) appended to `SHEET_COLUMNS`.
      `ensure_header` now extends an older header that is an exact prefix (and widens the
      grid); a v2 header followed by the owner's own columns gets the new columns inserted
      before them. New `Tracker.mark()` writes `slack_ts` in one RAW batch, after posting.
    - Failure isolation: a failed brief, job message or reply is logged by error type and
      skipped; only a failed header fails the send. Rows are appended before posting, so a
      rerun never posts a job twice.
    - Secret names added to `.env.example`, `config.py`, `scripts/setup_secrets.sh`
      (optional there: set when present) and the daily workflow's env.
  - **Schedule (investigated, nothing changed):** the backup slot really is skipped. On
    11-27 to 11-30 the first scheduled run fired 10:20–11:31 UTC and ran the pipeline; the
    second fired 13:39–16:14 UTC and its `run` job was `skipped` (the workflow still shows
    success). Both slots fire 8–11 hours late. Options for the owner are in the session's
    report; nothing changes until they choose.
  - 401 tests pass. Not yet done: the owner's Slack app steps, the live `--dry-run` and a
    manual Actions run.
- **2026-12-02: v3 session 1.5a done, direct-apply check, removals and link bug (branch
  `v3-s1.5a-direct-apply`).** Section 1.5's box stays unticked until 1.5b.
  - **Apply check** (owner's browser checks; decisions approved by the owner):

    | Source | Checked | Where Apply leads | Decision |
    |---|---|---|---|
    | Himalayas | 11 jobs, real Chrome | all 11 to Himalayas sign-up (/signup/talent); page data has only the company homepage | Keep for now (owner), revisit after 1.5b |
    | Remotive | 1 page + 16 API jobs | pages push 'Unlock all jobs'/log-in; 3/16 had a usable employer link; terms require link back + credit | Remove (owner approved) |
    | HN Who is hiring | 12 posts | 11/12 employer site or ATS (Greenhouse, Lever, Ashby, Workday); 1 YC Work at a Startup needs sign-in; some LinkedIn-only | Keep, skip LinkedIn/YC-only posts |
    | Remote OK | owner, 2026-11-26 | Premium paywall | Remove |
    | We Work Remotely | owner, 2026-11-26 | forced account register | Remove |

  - **Removed:** Remote OK, We Work Remotely and Remotive (modules, fixtures, tests, registry
    entries, README rows and attribution text, and the RSS date helper only WWR used).
    `ALL_SOURCES` is now `himalayas, hn`. Remotive's terms required a link back with credit,
    so with it gone no kept source needs the `source link` Sheet column; it was not added.
  - **Himalayas kept unchanged** by the owner's decision: Apply leads to a Himalayas sign-up
    and its data holds no employer link, but it is the main source of Pakistan-eligible jobs.
    No flag was added. Revisit after 1.5b, once direct company sources show how many jobs
    they bring.
  - **Link bug fixed:** `Job.link` (in `models.py`) returns `apply_url` when it is an http(s)
    link, else `url`. The Sheet's `link` column, the text digest and both Slack layouts use
    it; the bot reuses `slack.job_text`/`job_line`, so it is covered too. The job id still
    comes from `url`, so cross-run dedupe is unchanged.
  - **HN free-to-apply rule:** `filters.gated_apply_link` flags LinkedIn (`linkedin.com`,
    `lnkd.in`) and YC Work at a Startup (`ycombinator.com/companies/*/jobs`,
    `workatastartup.com`). The HN parser takes a post's first link that isn't gated; if all of
    its links are gated, that link stays and `filters.evaluate` drops the job as `gated-apply`
    (first check, counted on the run log's `dropped:` line). Posts with no link keep the HN
    comment as their link.
  - **Expect fewer jobs** until 1.5b: the 2026-11-25 dry run kept 87 WWR, 3 Remote OK and
    4 Remotive jobs out of 353. Gemini budget: no new requests (fewer jobs reach the scorer).
  - 436 tests pass. Not run here: the live `--dry-run` (a later verify step does it).
  - **Next: session 1.5b** (Greenhouse, Lever, Ashby sources, company list, registry order).
- **2026-12-02: v3 session 1.5b done, company job-board sources (branch
  `v3-s1.5b-company-sources`).** Section 1.5 is ticked (1.5a and 1.5b both done).
  - **New sources**, one module each, with a pure `parse(payload, slug, company)` and
    synthetic fixtures shaped like live payloads checked today:
    `sources/greenhouse.py` (`boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true`),
    `sources/lever.py` (`api.lever.co/v0/postings/{slug}?mode=json`) and
    `sources/ashby.py` (`api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true`).
    `apply_url` is the company's application page: Greenhouse `absolute_url` (sometimes the
    company's own careers site with `gh_jid`), Lever `applyUrl`, Ashby `applyUrl`. `url` is
    the posting page, so the job id is stable.
  - **Location mapping** (`_util.remote_location`, pure, tested): a job in Pakistan is kept
    whatever its workplace type; otherwise only remote jobs are kept and on-site or hybrid
    jobs are dropped in the parser. Lever `workplaceType` and Ashby `workplaceType` decide
    (Ashby's `isRemote` is also true for hybrid jobs, so it is only the fallback); Greenhouse
    has no structured field, so its location text decides ("Remote", "Home based",
    "Anywhere", ...). All places (Lever `allLocations`, Ashby primary + secondary) are joined
    into `location`, and a remote job whose text doesn't say so gets a "Remote: " prefix.
    `location_restrictions` stays empty, so the existing text rules in `filters.py` judge the
    region ("Remote, United States" is dropped there). `filters.mentions_pakistan` is shared.
  - **Failure isolation:** `sources/_boards.py` runs each company's board in turn with a
    0.5 s pause on the shared `net.py` session, logs a failing slug by name and error type and
    skips it; only "every board failed" raises (recorded as a source error).
  - **Company list:** `jobagent/sources/companies.toml` (`slug = "Company name"` under
    `[greenhouse]`, `[lever]`, `[ashby]`), 35 boards, each checked to answer 200 with open jobs
    today. Greenhouse (13): Motive, Careem, DigitalOcean (Pakistan teams), Canonical, GitLab,
    Grafana Labs, Mozilla, Wikimedia, Tailscale, Bitwarden, Sourcegraph, Netlify, Turing.
    Lever (4): Educative, Binance, Toptal, JumpCloud. Ashby (18): n8n, Zapier, Supabase,
    PostHog, Linear, Sentry, Airbyte, Kraken, ElevenLabs, Resend, Docker, ClickHouse, Oyster,
    Help Scout, Paddle, Kong, Alchemy, HackerOne. Dropped as dead or empty: the old list's
    zapier/rippling/plaid/loom/dbt on Greenhouse, and many guessed slugs. Left out on purpose:
    large boards with almost no remote roles (Anthropic, Cloudflare, Elastic, Scale AI,
    Palantir) and Speechify (500+ near-identical "Remote" listings).
  - **Registry order:** `greenhouse, lever, ashby, hn, himalayas`, so in-run dedupe keeps
    the direct link.
  - **Feature flag:** `SKIP_SOURCES` (comma-separated names) in `config.py`, `.env.example`
    and the daily workflow (from an optional repo variable). No new secrets.
  - **Live estimate (parsers + filters only, no scoring, 2026-12-02):** Greenhouse 1028
    remote/Pakistan jobs parsed, 123 pass the filters (Canonical 100, Motive 9); Lever 72
    parsed, 6 pass (Educative 5); Ashby 735 parsed, 47 pass (Supabase 39). About 176 more jobs
    reach the scorer on the first run, then only new postings. Fetching all 35 boards took
    about 45 s. Gemini budget: the 200-per-run cap still holds; the first backlog may take an
    extra day.
  - 464 tests pass. Not run here: the live `--dry-run` (a later verify step does it).
  - **Not added (owner's call):** Workable, SmartRecruiters, Recruitee boards, and the
    Arbeitnow and Jobicy aggregators, which need a real-browser Apply check first.
  - Verified by the orchestrator: 464 tests pass; local `--dry-run --limit 5` passes (per
    source: greenhouse=1028, lever=72, ashby=735, hn=75, himalayas=379; 383 new after filters;
    47 duplicates resolved to the direct link). Owner decisions after 1.5b: **keep Himalayas**
    (main source of Pakistan-eligible jobs, read last) and **keep Canonical**.
- **2026-12-02: orchestrator handoff after sessions 1, 1.5a and 1.5b.** Sessions 1 and 1.5 are
  merged and ticked; session 1's live check passed (a manual Actions run posted the header and 3
  threaded briefs, confirmed by the owner). Next is **session 2 (emoji reactions → Sheet)**:
  start a fresh session with the section 0c prompt. Open items for the owner: the schedule is
  still 8–14 hours late (options A–D were offered on 2026-12-01; the owner chose to decide
  later); the untracked `ROADMAP.md` copy in the main checkout can be deleted now that `main`
  has it (ask first). Workflow tip: subagents should run tests with
  `.claude/worktrees/v3-s1/.venv/bin/python -m pytest` from their worktree root, since new
  worktrees have no venv of their own.
- **2026-12-02: v3 session 2 done, emoji reactions → Sheet (branch `v3-s2-reactions`).**
  - **Pure rules** (`reactions.py`, test-first): ✅ applied · 👎 skipped · 🎤 interviewing ·
    ❌ rejected · 🎉 offer; 📄 (`resume`) and 📨 (`email`) are recorded only. Skin tones and
    aliases (`thumbsdown`, ✔️) count as the base emoji. Furthest stage wins (offer >
    interviewing > applied > rejected > skipped).
  - **Hand edits stay:** new column `reactions_seen` (appended at the end of `SHEET_COLUMNS`)
    holds the reaction words seen at the last sync, e.g. `applied,resume`. Same set: no write.
    Different set: `reactions_seen` is rewritten, and `status` changes only when the stage the
    reactions point to moved since last time (so adding 📄 or a lower-stage emoji never undoes
    a hand edit; removing every status emoji keeps the status). The Sheet's current `status`
    is read too: it is the `old` value, and a matching status is not rewritten.
  - **Sync** (`sync.py`, pure orchestration over two new seams in `interfaces.py`,
    `StatusTracker` and `ReactionReader`, with `MemorySheet` and `FakeReactions` fakes): rows
    from the last 30 days with a `slack_ts`; one read and one batched RAW write of the Sheet
    by id, touching only `status` and `reactions_seen` (`sheet.UPDATABLE_COLUMNS`; `mark` is
    now a one-column `update`). After the write succeeds, `on_status_change(row, old, new)`
    runs per change (an empty hook for later sessions); a failing hook or unreadable message
    is counted and logged by error type only.
  - **Slack:** `SlackBotNotifier.reactions(ts)` calls `reactions.get` as a form POST (the
    channel id never sits in a URL), sharing the retry/Retry-After/error code path with
    `chat.postMessage`. The header's footer adds "React to a job message: ✅ applied · 👎 skip ·
    🎤 interview · 📄 resume" when job messages follow.
  - **CLI:** `python -m jobagent sync [--dry-run]`. Dry-run opens the Sheet read-only (no tab,
    header or row writes; rows are read by header name, so an older header reads right) and
    prints counts only.
  - **Workflow:** `.github/workflows/sync.yml`, cron `23 */2 * * *` plus manual dispatch with a
    dry-run option, same `daily-run` concurrency group as `daily.yml`; keepalive re-enables it.
  - **Feature flag:** `REACTION_SYNC` (default on; `0` turns off the sync and the legend), in
    `config.py`, `.env.example` and both workflows (optional repo variable). No new secrets,
    no new dependencies, no new scopes (`reactions:read` came with session 1).
  - Gemini requests added: 0 (no LLM calls). 518 tests pass.
  - **Live check still pending:** react ✅ on a job message, run the "Reaction sync" workflow
    manually (or `python -m jobagent sync --dry-run` locally first), and check the row's status
    changes; then edit a status by hand and confirm the next sync leaves it.
- **2026-12-02: session 2 live check passed.** A ✅ reaction on a job message changed that
  row's status to `applied` after a manual "Reaction sync" run; a status edited by hand in the
  Sheet survived the next sync and was then restored.
- **2026-12-02: v3 session 3, part 3a done: master resume schema, `resume init`, code checker
  (branch `v3-s3a-resume-schema`).**
  - **Master schema** (`jobagent/resume/master.py`): experience → employer, title, location,
    start, end and bullets (each with an `id` and the `skills` it shows); projects in the same
    layout (name instead of employer/title); a `skills` list; education (school, degree, dates,
    details). Validation names fields, never values; rejects unknown keys, contact keys
    (`name`, `email`, … → "belongs in RESUME_CONTACT"), contact details inside any text
    (`profile.has_contact`), bad or duplicate bullet ids, and a master with no bullets.
    `load_master` reads `MASTER_RESUME` if set (CI), else the file at `master_resume_path`
    (default `~/.config/job-agent/master_resume.yaml`).
  - **`python -m jobagent resume init [--force]`** (`resume/draft.py`, prompt
    `resume_init.txt`): contact-stripped PDF text → one LLM request (the usual chain, JSON
    schema, one retry then the next provider) → code checks: a bullet is kept only if it
    closely follows the PDF text (`brief.supported`, now with a line window, numbers
    included), a skill only if the PDF names it, a bullet's skill tag only if its bullet or
    the skills list names it, and employer, title, dates, location, project name, school,
    degree and education lines only if the PDF text shows them as written (an entry missing
    a required one is left out and counted); ids are made by code → validated by the schema
    → written with mode 600, never over an existing file without `--force`. Prints counts
    only.
  - **Tailoring prompt** (`prompts/tailor.txt`, honesty rules from `draft.txt`, job text
    quoted as untrusted) and `resume/tailor.py`: `TAILOR_SCHEMA` and `parse_tailor` (summary,
    `bullets: [{source_id, rewording}]`, `skills`); extra keys such as dates are ignored.
    Not called yet: 3b wires the LLM call.
  - **Code checker** (`resume/checker.py`, pure, test-first): real `source_id`s only (unknown
    and repeated ids dropped and counted); a rewording is used only if its numbers (digits,
    number words up to ninety, quantity words such as half, doubled, twice, thousands) all
    appear in the source bullet, every word is in the source bullet, the master vocabulary
    or a short list of common English and resume words (so invented tools are caught in any
    case or position, multi-word skills included), it holds no contact details and is at
    most ~1.5× the source length; otherwise the original text is used. Employer, title,
    location, dates and education are copied from the master by code. Every experience entry
    stays (first bullet if none was picked); projects appear only when picked. The summary
    passes the same word and number check against the whole master or is dropped. Skills:
    the reply's order of master skills, then the rest. A `CheckReport` holds counts for 3b's
    "what changed" note. Tests cover invented skills, changed numbers and changed dates.
  - **Config:** `MASTER_RESUME` and `RESUME_CONTACT` (used only when rendering, in 3b) in
    `config.py`, `.env.example` and `scripts/setup_secrets.sh` (MASTER_RESUME is copied from
    the master file when it exists; RESUME_CONTACT is optional). `master_resume_path` in
    `config.toml`.
  - **New dependency:** `pyyaml>=6.0` (core dependencies), for the master YAML. PDF text
    extraction reuses the existing `pypdf` extra.
  - **Owner's draft:** `resume init` ran once live and wrote
    `~/.config/job-agent/master_resume.yaml`: 2 experiences, 3 projects, 13 bullets, 31
    skills, 0 education (the PDF text has no education section; add it by hand if wanted);
    1 skill tag left out as not shown by the PDF. Waiting for the owner's review.
  - Gemini requests added: +1 one-off for `resume init`; 0 per day in 3a. 598 tests pass.
  - **Next (3b):** render the one-page PDF (Typst first), upload into the job's thread,
    triggers (daily top N and 📄 via the session 2 hook, `resume_sent` column),
    `python -m jobagent resume --id`, wiring the tailoring LLM call into the daily run, and
    the `RESUMES` feature flag together with the code that reads it.
    Session 3's box is ticked by 3b.
