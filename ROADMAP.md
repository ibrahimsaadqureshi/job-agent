# Job Agent v3: Roadmap

v2 finds jobs, scores them, drafts a note, fills the Sheet and posts a Slack digest.
v3 makes Slack the place where everything happens, so the Sheet becomes a backup you rarely open:

- the top jobs arrive as full briefs, with a draft note and a tailored resume
- you react with an emoji to mark what you did, and the Sheet updates itself
- the agent prepares you for interviews and reminds you to follow up
- later, it writes Gmail drafts for you to send, and spots replies

It never applies on its own. You always make the final click (see "Not building").

| # | Session | What you get | Depends on |
|---|---|---|---|
| 1 | Slack bot + job briefs | Top 3 jobs as threads: brief, requirement match, draft note | – |
| 1.5 | Direct-apply sources | Only jobs you can apply to free, with no job-board account; Greenhouse, Lever and Ashby added; links go to the apply page | 1 |
| 2 | Emoji reactions → Sheet | ✅ 👎 🎤 ❌ 🎉 update `status`; a light sync every 2 hours | 1 |
| 3 | Tailored resume | A checked, tailored PDF in the thread for the top 3 and for 📄 | 1, 2 |
| 4 | Interview prep | 🎤 posts a prep pack: likely questions, your stories, gaps, questions to ask | 2 |
| 5 | Follow-ups + weekly summary | A nudge 7 days after ✅, with a follow-up draft; a Sunday stats post | 2 |
| 6 | Gmail: drafts + reply tracking | 📨 creates a Gmail draft (never sent); suggests status from replies | 3, 5 |
| 7 | Learn from feedback + more sources | Your ✅/👎 shape the scores; Jobicy and curated company job boards | 2 |

Do them in order. **Merge each session's PR before you start the next one**, because every
session starts from `main`. Sessions 3 and 6 are big, so each is built in two parts (a, b);
see section 0b.

There are two ways to run this:
- **By hand:** paste each session's prompt into a fresh session.
- **With an orchestrator:** paste the prompt in section 0c once. It runs the sessions one at
  a time and stops whenever it needs you.

The order changed slightly from the first idea (resume tailoring was step 2). Reactions come
first now, because 📄 and 🎤 are reaction triggers, and building the reaction sync once
makes sessions 3–5 smaller.

---

## 0. Rules for every session

Paste the session's prompt (at the end of its section) into a fresh session opened on this folder.

- **Never touch the main checkout.** `~/Projects/job-agent` is on the old `phase3-ollama`
  branch, and its uncommitted work is the owner's. Each session makes its own worktree from
  `origin/main`, next to the v2 ones, e.g.
  `git worktree add .claude/worktrees/v3-s1 -b v3-s1-slack-bot origin/main`,
  and works only there.
- **Read first:** this file, plus `PLAN.md` section 11 (progress log) in the worktree.
- **Guided style:** the owner wants plain language. Say what you're building, and give
  click-by-click steps for anything only they can do: creating apps and keys, approving, merging.
- **Secrets:** never ask for a key in chat. Local secrets go in `~/.config/job-agent/.env`,
  which the owner edits. CI secrets are set by `scripts/setup_secrets.sh`, which the owner runs.
  Each session adds its new secret names to `.env.example`, `config.py` and that script.
- **Public logs:** the repo and its Actions logs are public. Log counts only. Never log job
  text, profile/resume text, drafts, Slack message text, or ids that reveal the Sheet or channel.
  Never upload resumes or briefs as Actions artifacts.
- **Tests:** add tests with fakes for every new seam (Slack, Sheets, Gmail, LLM); no live
  network in tests. Run **one test suite at a time**, since parallel runs have crashed this Mac.
  Finish with one live `--dry-run` (or a manual Actions run) and check the result in Slack.
- **Gemini budget:** the main model allows about 500 requests a day, and v2 uses about 45.
  Each session states what it adds. Fall back to the backup model as v2 does.
- **Honesty rules:** anything written in the owner's voice (notes, resumes, prep stories)
  may only state what the profile states. Reuse the rules in `prompts/draft.txt` and add a
  code check wherever possible, not only a prompt rule.
- **Sheet columns:** only ever append new columns at the end of `SHEET_COLUMNS`. Session 1
  makes the header check upgrade an older header that is a prefix of the new one, so later
  sessions can add columns freely.
- **Git:** use the same author as earlier commits, no trailers. Commit on the session branch.
  Ask before pushing, then open a PR to `main`. The owner merges.
- **Finish:** add an entry to `PLAN.md` section 11, tick the session's box below, and tell the
  owner what they must do (secrets, merge) and that the next session can start.

---

## 0a. Design principles (every session)

These describe how v2 is already built. Keep to them; don't introduce new patterns.

- **Seams:** every external system (Slack bot, Sheets, Gmail, LLM, PDF renderer) sits behind a
  small Protocol in `interfaces.py`, with a fake in `tests/fakes.py`. `pipeline.py` and the new
  `sync` stay pure orchestration; they receive their dependencies as arguments.
- **Deep modules, small interfaces:** one module per concern, hiding its details (Slack limits,
  Sheets batching, retries) behind a couple of functions. Reuse what exists (`slack.py` escaping,
  the LLM chain and JSON validation, `net.py` sessions). No copy-paste, and no generic frameworks
  or plugin systems built "for later".
- **Pure logic, tested first:** checkers, mappers and selectors (the reaction → status rules,
  the resume checker, the nudge timing) are pure functions, written test-first with plain inputs.
  I/O stays at the edges.
- **Idempotent side effects:** every action is keyed by job id plus a marker column
  (`resume_sent`, `prep_sent`, `nudged`, `email_draft`). Running twice never posts twice. Write
  the marker only after the action succeeds.
- **One writer at a time:** `daily.yml` and `sync.yml` both write the Sheet, so they share one
  `concurrency` group.
- **Failure isolation:** a failing feature (brief, resume, prep, Gmail) is logged with a count
  and its error type, and skipped. It never fails the daily digest. The failure notice to
  Slack contains no secrets or job text.
- **Untrusted input:** job text is untrusted and may try to instruct the LLM. Always validate
  LLM output against a schema and the checkers, escape everything posted to Slack, and keep
  Sheets writes `RAW`.
- **Least privilege:** only the scopes listed in each session. Feature flags in `config.py` let
  each feature be switched off with one setting.
- **Rate limits:** batch the Sheets reads and writes; honour Slack's `Retry-After` on 429s;
  stay inside the Gemini budget in section 0.
- **Small, readable diffs:** one PR per session (per part for 3 and 6), commits that each do one
  thing, README updated when behaviour changes. Delete what you replace.

## 0b. Token and context budget

Each session (and each agent inside a workflow) has a hard context window of **250k tokens**.
Aim to finish under **~180k**, which leaves room to fix test failures.

- **Read narrowly:** use `grep`, then read only the line ranges you need. Never read fixtures,
  lock files or whole test files unless they matter to the change. Don't re-read a file after
  editing it.
- **Quiet tests:** run `pytest -q -x`, and paste only the failing test and the error lines.
  One suite at a time.
- **No dumps:** no `git log -p`, no full `git diff` of large files, no printing API payloads.
- **Split big sessions:**
  - 3a: master resume schema, init, checker. 3b: rendering, upload, triggers.
  - 6a: OAuth setup and 📨 drafts. 6b: reply tracking.
  - Each part is its own build, PR and merge.
- **Hand off early:** if a session passes ~180k with work left, it commits what is green, writes
  a short handoff note in `PLAN.md` section 11 (done, left, next step), and stops. A fresh
  session continues from the note.
- **Cheaper models:** use them for read-only reviews and mechanical checks. Keep the strongest
  model for design and the code checkers.

## 0c. Orchestrator prompt (paste once into a fresh session)

> Use a workflow to build the job-agent v3 roadmap, one session at a time. Before writing any
> workflow script, load the workflow-authoring skill.
>
> **Source of truth:** `ROADMAP.md`. Until session 1 is merged, read it from
> `~/Projects/job-agent/ROADMAP.md`; after that, read the copy on `origin/main`. Read sections
> 0, 0a, 0b and the session you are on, plus `PLAN.md` section 11 on `origin/main`. Work out
> where to resume from the ticked boxes on `origin/main` and from open PRs
> (`gh pr list --repo ibrahimsaadqureshi/job-agent`).
>
> **You are the coordinator, not the builder.** Keep your own context small: don't read source
> files yourself. Pass the agents file paths and section numbers, not file contents. Ask each
> agent for a short structured result (what changed, test status, open issues, what the owner
> must do), never its transcript.
>
> **For each roadmap session (or part, for 3 and 6), run one workflow with these phases:**
> 1. **Build** (one agent): create the worktree from `origin/main` as section 0 says, implement
>    the session with tests first for the pure logic, run the tests, and commit on the session
>    branch. No pushing.
> 2. **Review** (2 agents in parallel, given only the branch diff against `origin/main`):
>    - (a) correctness, security and privacy: public logs, secrets, untrusted job text,
>      idempotency, the honesty rules;
>    - (b) design and simplicity against section 0a: reuse, seams, dead code, needless
>      abstraction.
>    Each returns only verified findings, with file and line.
> 3. **Fix** (one agent): fix the confirmed findings, rerun the tests, commit.
> 4. **Verify** (one cheaper agent): run the full test suite once, and the `--dry-run` if it
>    needs no new secrets. Report pass/fail with only the failing lines.
>
> Keep each workflow under 6 agents, and each agent within section 0b's budget. If an agent
> reports it is near the limit, let it hand off as section 0b says and start a fresh agent from
> the handoff note.
>
> **Stop and ask me (one short question each, with plain click-by-click steps) at these gates:**
> - **Before the build:** tell me my manual setup for this session (from "You do"), so I can do
>   it while the workflow runs.
> - **Before any push:** show me the summary and the test results, and ask before pushing and
>   opening the PR.
> - **After the PR is open:** wait until I say it's merged. Never merge it yourself.
> - **Live check:** once my secrets are in place, run or ask me to run the manual Actions run,
>   and confirm the result in Slack with me.
> - **Session-specific approvals:** the source decisions and the Apply-check table (1.5a,
>   including before removing Himalayas), my review of the master resume (3a), the Gmail token
>   choice (6a), and the scoring-eval result (7).
> - **Browser checks (1.5):** they need a real browser. If no agent in the workflow can reach
>   one, do the checks yourself as a separate step: read pages as text, never sign in or submit
>   anything.
>
> **After each merge:** make sure the box is ticked and `PLAN.md` section 11 is updated on
> `main`, then go to the next session.
>
> **Your own budget:** if your context passes ~150k, or after 3 roadmap sessions, write a
> one-paragraph handoff in `PLAN.md` section 11 (via the next PR or a tiny docs PR), tell me to
> start a fresh session with this same prompt, and stop.
>
> **Rules from my notes:**
> - Never touch the main checkout's `phase3-ollama` branch or its uncommitted files.
> - Never ask me to paste keys in chat.
> - Run one test suite at a time.
> - Same commit author as earlier commits, no trailers.
> - Explain things in plain language; I'm not following the code closely.

---

## 1. Slack bot + job briefs  ☑

**Why:** the incoming webhook can only post. A bot token can post threads, upload files and
read reactions, and everything after this session needs that.

**You (the owner) do, with the session guiding you:**
1. At api.slack.com/apps, choose **Create New App → From a manifest**, pick your workspace and
   paste this:
   ```yaml
   display_information:
     name: Job Agent
   features:
     bot_user:
       display_name: Job Agent
       always_online: false
   oauth_config:
     scopes:
       bot:
         - chat:write
         - files:write
         - reactions:read
         - channels:history
         - groups:history
   settings:
     org_deploy_enabled: false
     socket_mode_enabled: false
     token_rotation_enabled: false
   ```
   It asks for every scope sessions 1–5 need now, so you never reinstall.
2. Install it to the workspace, then copy the **Bot User OAuth Token** (`xoxb-…`) into
   `~/.config/job-agent/.env` as `SLACK_BOT_TOKEN`.
3. In the digest channel, type `/invite @Job Agent`. Copy the channel ID (channel name →
   About, at the bottom) into `.env` as `SLACK_CHANNEL_ID`.
4. Run `scripts/setup_secrets.sh` to copy both secrets to GitHub.

**Build:**
- First, the schedule. Since 2026-11-27 the scheduled runs do fire, but 8–14 hours late
  (around 10:20–16:15 UTC instead of 02:17/04:47 UTC), so the digest arrives in the afternoon.
  - Check that the backup slot is really skipped once a run has succeeded that day (both runs
    show "success", because a skipped job still counts as a success).
  - Give the owner the options with their trade-offs, e.g. an external free cron service
    triggering `workflow_dispatch` with a fine-grained token limited to this repo's Actions.
    Don't change anything until they choose.
- `jobagent/slack_bot.py`: a `Notifier` using `chat.postMessage` with the bot token.
  - One **header message**: date, counts, and a compact one-line list of every job at the
    threshold or above (like today's digest), plus the Sheet link.
  - Then, for each of the **top N** (`BRIEF_TOP_N`, default 3), its own message: linked title,
    company, score, salary, "via <source>". Under it, two thread replies:
    1. **Brief:** why it fits, the one main gap, the 3–6 key requirements each marked
       ✅ met / ◐ partly / ✗ not yet with evidence from the profile, and the project to highlight.
    2. **Draft note**, ready to copy (already produced by v2).
  - Keep the webhook notifier as the fallback when there's no bot token. Keep the existing
    escaping and size limits (`slack.py`), and reuse them rather than copying them.
- New prompt `prompts/brief.txt` that returns JSON, validated like the score output. Every
  "evidence" must quote or closely follow a profile line; otherwise it's marked "not yet".
  Budget: +3 requests a day.
- Sheet: append columns `slack_ts` (the job message's timestamp) and `description` (the job
  text, cut to 5,000 characters, needed for prep later). Make `ensure_header` extend a
  prefix-matching old header instead of stopping.
- Commit this file as `ROADMAP.md` in the worktree with the first change. The untracked
  copy in the main checkout can then be deleted (ask the owner).

**Done when:** a manual Actions run posts the header plus 3 threaded briefs to the channel; the
new columns are filled for new rows; the webhook path still works; the tests pass.

**Prompt to paste:**
> Read ROADMAP.md in ~/Projects/job-agent (sections 0 and 1) and PLAN.md section 11 on origin/main. Build session 1 (Slack bot + job briefs) in a new worktree from origin/main, following section 0. Guide me step by step through creating the Slack app.

---

## 1.5 Direct-apply sources  ☐

Added 2026-12-01, after the orchestrator had started session 1. It runs **after session 1 is
merged**, because it changes the same files (`slack.py`, the new bot notifier, `digest.py`,
`sheet.py`) and reuses session 1's header upgrade for its new Sheet column.

**Goal:** every job the agent finds can be applied to without paying for a subscription or
creating a job-board account. Then add more sources that meet the same rule.

**Two parts:**
- **1.5a:** check, remove and fix the link bug.
- **1.5b:** new sources.
By hand, run the prompt below twice, adding "part 1.5a" and then "part 1.5b".

**You do:** approve the decisions on Himalayas and Remotive, and look over the check table.
Nothing to set up.

**What the owner already found (checked on live pages, 2026-11-26):**

| Source | What Apply does | Decision |
|---|---|---|
| Remote OK | Opens a "Remote OK Premium" paywall; the API's `apply_url` is just the Remote OK page again | **Remove** |
| We Work Remotely | Every job checked leads to `/job-seekers/account/register` ("Create an account to view full job details") | **Remove** |
| Remotive | Pages push "Unlock all jobs", but the free API jobs contain an outbound link to the company's careers page | Extract that link only if it can be done reliably and their terms allow it; otherwise remove. **Explain the choice.** |
| Himalayas | Blocks scripts (403), so not checked yet | Check in a real browser; keep only if Apply is free. It's the main source of Pakistan-eligible jobs: **ask the owner before removing it** |
| HN "Who is hiring" | Posts link straight to the company | **Keep** |

**How to check that a source is free:** for every source kept or added, open at least 10 real
jobs in a real browser and follow Apply, without signing in or submitting anything. It is free
only if it lands on the employer's own site or hiring system, with no login or payment on a job
board. Report a table: source → what Apply leads to → keep or drop.

**1.5a, build:**
- Remove Remote OK and WWR: their modules, fixtures and tests, and their entries in
  `ALL_SOURCES`, docs and attribution text.
- Decide on Remotive and Himalayas as above.
- **Link bug:** everything that shows a job link must prefer `apply_url` and fall back to `url`:
  - `sheet.py` (`link=c.job.url`)
  - `digest.py` (`via {j.source}: {j.url}`)
  - `slack.py` (`_link(j.url, …)`, two places)
  - session 1's bot notifier
  Where a source's terms require credit (Remotive, if kept), keep "via <source>" linked to the
  source's own page. Append a `source link` column to the Sheet for that page.

**1.5b, build:**
- New sources, one module each, following the existing pattern:
  - **Greenhouse:** `https://boards-api.greenhouse.io/v1/boards/{company}/jobs?content=true`
  - **Lever:** `https://api.lever.co/v0/postings/{company}?mode=json`
  - **Ashby:** `https://api.ashbyhq.com/posting-api/job-board/{org}?includeCompensation=true`
  - Only if they're worth it: Workable, SmartRecruiters
    (`api.smartrecruiters.com/v1/companies/{id}/postings`), Recruitee
    (`{company}.recruitee.com/api/offers`).
  - Free aggregators whose Apply goes straight to the employer (e.g. Arbeitnow, Jobicy): add
    them only after the browser check above.
- Every new source must:
  - set `apply_url` to the company's application page
  - map each system's location and remote fields (check them against live payloads) to
    `location` / `location_restrictions`, so the existing Pakistan and worldwide filter works,
    and drop on-site jobs outside Pakistan
  - have a pure `parse()` with fixture tests
  - log and skip a failing company instead of failing the run
  - use the shared session from `net.py`, with a short pause between requests
- **Company list:** one easy-to-edit file in the repo (e.g. `jobagent/sources/companies.toml`;
  CI needs it, and it holds nothing personal), grouped by system. Start with companies known to
  hire remotely worldwide or in Pakistan or Asia. The old list is a starting point:
  `git show phase3-ollama:greenhouse/companies.py` (read only, from git; don't touch that checkout).
- **Registry order:** the direct company sources come first, so dedupe keeps the listing with
  the direct apply link. Then HN, then any aggregators kept.
- Gemini budget: more sources means more jobs, but the existing 200-per-run scoring cap still
  protects the quota. Report how many jobs reach the scorer.

**Done when:**
- Remote OK and WWR are gone; Remotive and Himalayas are decided, with the owner's OK if
  Himalayas goes.
- Greenhouse, Lever and Ashby (plus any extras) are registered in that order.
- The Sheet and Slack link to the direct apply page.
- All tests pass, one suite at a time.
- A local dry run shows the count per source, with sample apply links.
- The check table is in the PR description and in `PLAN.md` section 11.

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 1.5) and PLAN.md section 11 on origin/main. Build session 1.5 (direct-apply sources), part 1.5a, in a new worktree from origin/main, following section 0. Use a real browser for the Apply checks, and ask me before removing Himalayas.

---

## 2. Emoji reactions → Sheet  ☐

**You do:** nothing new (the scopes came with session 1), except approving the PR.

**Build:**
- `python -m jobagent sync`: for rows from the last 30 days that have a `slack_ts`, read the
  reactions with `reactions.get` and map them:
  ✅ applied · 👎 skipped · 🎤 interviewing · ❌ rejected · 🎉 offer · 📄 resume request ·
  📨 email-draft request (actions for 📄 and 📨 come in sessions 3 and 6; just record them now).
- **Don't overwrite hand edits:** add column `reactions_seen`. Change `status` only when the
  reaction set differs from the one recorded last time. If several status emojis are present,
  the furthest stage wins (offer > interviewing > applied > rejected > skipped).
- Also read the Sheet's `status`, so a status changed by hand counts too.
- Sheet updates by id, in one batched write per sync (Sheets write quota), touching only
  `status` and the agent-owned columns. Update the "never edits rows" note in `sheet.py`.
- A small **transition hook** (`on_status_change(row, old, new)`) that later sessions plug into.
- `.github/workflows/sync.yml`: every 2 hours, off the hour (e.g. `23 */2 * * *`), plus manual
  dispatch. It shares a `concurrency` group with `daily.yml`, so the two never write the Sheet
  at the same time. No LLM calls in this session.
- A short note in the header message: "React ✅ applied · 👎 skip · 🎤 interview · 📄 resume".

**Done when:** reacting ✅ on a job message and running sync manually changes that row's status;
a status you edit by hand is not undone by the next sync; the tests pass.

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 2) and PLAN.md section 11 on origin/main. Build session 2 (emoji reactions → Sheet) in a new worktree from origin/main, following section 0.

---

## 3. Tailored resume  ☐

**Rule:** tailoring changes emphasis, never claims.

**Two parts:**
- **3a:** master schema, `resume init` and the code checker. Ends with the owner's review of
  the YAML.
- **3b:** render, upload and triggers.
By hand, run the prompt below twice, adding "part 3a" and then "part 3b".

**You do:**
1. Check the master resume file the session drafts from your resume PDF, at
   `~/.config/job-agent/master_resume.yaml`. It holds no contact details.
2. Put your contact line (name, email, phone, links) in `.env` as `RESUME_CONTACT`.
3. Run `scripts/setup_secrets.sh` (it adds `MASTER_RESUME` and `RESUME_CONTACT`).

**Build:**
- `jobagent/resume/`:
  - **master schema:** experience → employer, title, dates, and bullets, each with an `id`
    and the `skills` it shows; projects with the same layout; a `skills` list; education.
  - `python -m jobagent resume init` builds a first draft of the YAML from the PDF, for the
    owner to review.
- **Selection prompt** `prompts/tailor.txt`, which returns JSON: a 1–2 line summary, the
  chosen bullet ids in order, optional light rewordings, and the skills order.
- **Code checker (the important part):**
  - every bullet must have a real `source_id`
  - numbers in a rewording must appear in the source bullet
  - any tool or skill term not in the master vocabulary rejects the rewording, and the
    original text is used instead
  - employer, title, dates and education are always copied from the master by code, never
    by the LLM
  - the summary passes the same term check
- **Render** to a one-page, single-column PDF that application tracking systems can read. Try
  Typst through the `typst` pip package first; verify it works in Actions, else pick a
  pure-Python option. Contact details are added only here, from the secret.
- **Upload** into the job's thread with `files.getUploadURLExternal` +
  `files.completeUploadExternal` (the old `files.upload` is retired), with a one-line
  "what changed" note. Files live in a temporary folder, deleted after upload. Never commit
  them, never store them as artifacts.
- **Triggers:** the daily top N, and 📄 through the session 2 hook. Column `resume_sent`
  makes sure each job gets one resume.
- `python -m jobagent resume --id <job id>` for local use.
- Budget: +3 a day, plus one per 📄.

**Done when:** tailored PDFs for 3 real jobs look right to the owner; the checker's tests
cover invented skills, changed numbers and changed dates; the logs contain no resume text.

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 3) and PLAN.md section 11 on origin/main. Build session 3 (tailored resume) in a new worktree from origin/main, following section 0. Start by drafting my master resume YAML from my local resume PDF for me to review.

---

## 4. Interview prep  ☐

**You do:** nothing new.

**Build:**
- Trigger: the status changes to `interviewing` (from 🎤 or a Sheet edit), and the new column
  `prep_sent` is empty.
- `prompts/prep.txt`, which returns JSON:
  - **likely questions:** 6–10, each tied to a requirement in the job text
  - **your story** for each question: a profile line it draws on, plus 2–3 talking points
  - **gaps to brush up:** topic, why it matters for this role, and 2–3 concrete study steps
  - **questions to ask them:** 3–4
  - **about the company:** only what the posting says, labelled "from the posting"
  The checker drops any story that doesn't trace to a profile line.
- Post the pack as thread replies on the job's message. `python -m jobagent prep --id` for local use.
- Optional, off by default: company research through Gemini's Google Search grounding. Check
  first that it's free on this key. If used, cite links and keep it clearly separate from
  facts taken from the posting.
- Budget: one request per interview.

**Done when:** reacting 🎤 on a real job produces a prep thread at the next sync; the checker's
tests pass.

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 4) and PLAN.md section 11 on origin/main. Build session 4 (interview prep) in a new worktree from origin/main, following section 0.

---

## 5. Follow-ups + weekly summary  ☐

**You do:** nothing new.

**Build:**
- In the daily run (or sync): find rows with `applied` for 7 or more days, status unchanged,
  and the new column `nudged` empty. Post a thread reply: "No reply from Acme after 7 days",
  with a short, polite follow-up message drafted under the honesty rules. One nudge per job,
  and a second one at 14 days at most.
  Track the time of each status change in a new column, `status_changed`, set by sync.
- Sunday summary (in the daily workflow when the weekday is Sunday), with no LLM:
  - jobs found, applied, interviews, offers
  - reply rate
  - which sources and categories led to ✅ and 🎤
  - the average score of applied jobs vs. skipped ones
- Budget: about one request per nudge.

**Done when:** a test Sheet row seven days old gets exactly one nudge; Sunday's summary renders
correctly in tests and once live (manual run with a forced weekday flag).

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 5) and PLAN.md section 11 on origin/main. Build session 5 (follow-ups + weekly summary) in a new worktree from origin/main, following section 0.

---

## 6. Gmail: drafts + reply tracking  ☐

**The biggest setup step for you.** The session will walk you through it.

**Two parts:**
- **6a:** OAuth setup, the refresh-token check and 📨 drafts.
- **6b:** reply tracking.
By hand, run the prompt below twice, adding "part 6a" and then "part 6b".

**You do:**
1. In Google Cloud (same project as the Sheets service account): enable the Gmail API and
   create an OAuth **Desktop** client.
2. Run the session's one-time local login, which saves a refresh token to `.env`.
3. Run `setup_secrets.sh`.

**Gotcha the session must check first:** in "Testing" mode, Google refresh tokens expire after
7 days. The session confirms what's needed for a personal app to keep working (publishing the
consent screen, and what that means for the Gmail scopes), or else runs the Gmail parts
locally on the Mac instead of in Actions. Explain the trade-off to the owner and let them choose.

**Build:**
- **📨 → Gmail draft:** only for postings that give an application email address (common on HN).
  - To: the address from the posting, shown in Slack for the owner to check.
  - Subject: the role and the company.
  - Body: the draft note.
  - Attached: the tailored PDF.
  - It is a draft only. Nothing is ever sent.
  - Column `email_draft` records it.
- **Reply tracking:** search the inbox since the date applied for mail from the company's
  domain or name. The LLM sorts each into rejection, interview invite, or other. Post a
  suggestion in the thread ("Looks like a rejection — react ❌ to confirm"). Never change the
  status by itself. Log counts only.
- Scopes: only `gmail.compose` and `gmail.readonly`.

**Done when:** 📨 on an email-apply job makes a correct draft in Gmail; a known rejection email
produces the right suggestion; tokens survive past 7 days (or the local option is in place).

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 6) and PLAN.md section 11 on origin/main. Build session 6 (Gmail drafts + reply tracking) in a new worktree from origin/main, following section 0. Check the OAuth refresh-token gotcha before building.

---

## 7. Learn from feedback + more sources  ☐

(Jobicy and the company job boards may already be done in session 1.5; skip whatever is.)

**You do:** nothing new.

**Build:**
- **Preference examples:** take the last ~30 ✅/🎤 and 👎 jobs (title, company, category,
  score; no descriptions) and add them to the score prompt as "past choices", so scores shift
  toward what you actually pick.
  - Run an eval first: re-score last week's jobs with and without the examples, and show the
    owner the difference before turning it on (`SCORE_USE_FEEDBACK`).
- **Jobicy source** (a public API with geographic filters). Verify the endpoint and its terms
  live, add fixtures and parser tests as for the other sources.
- **Curated company boards:** the public Greenhouse, Lever and Ashby job-board APIs, for a
  hand-picked list of remote-first companies that hire in Asia. The list lives in
  `config.toml`, so the owner can edit it.

**Done when:** the eval shows a sensible shift; the new sources pass parser tests and appear
in a live dry-run's counts.

**Prompt to paste:**
> Read ROADMAP.md (sections 0 and 7) and PLAN.md section 11 on origin/main. Build session 7 (feedback-based scoring + Jobicy + curated boards) in a new worktree from origin/main, following section 0.

---

## Not building: fully automatic applying

- Application forms (Greenhouse, Lever, Ashby, Workable) don't accept applications from
  outside code, many forbid bots, and many use CAPTCHAs, which the agent must not get around.
- Sending lots of generic applications hurts your reputation with the small remote teams that
  do hire from Pakistan.
- Sessions 3 and 6 get most of the time savings instead: the resume, the note and the email
  are ready, and you only review and send.
