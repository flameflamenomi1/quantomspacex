# Findings (append-only)

## 2026-12-31T13:45:00Z — Initial audit of repository, secrets, and old ping system

### Repository & Deployment Setup
- Repository: `flameflamenomi1/quantomspacex` (visibility: **public**, default branch: `main`).
- Last commit prior to this session: `a7961c6` on `2026-07-31T10:16:05Z` (~153 days ago).
- GitHub Pages deployment: `build_type: legacy`, `source.branch: gh-pages` serving `https://quantumspacex.com/`. There are **no webhooks** configured. Committing to `main` does **not** trigger a GitHub Pages site redeploy.
- Existing Actions workflow permissions default: `read` (`default_workflow_permissions: "read"`). The monthly repo-keepalive workflow therefore explicitly requests `permissions: contents: write`.

### Secrets Setup
- Pre-existing Actions secrets: `SUPABASE_URL`, `SUPABASE_ANON_KEY`.
- Added Actions secret: `SUPABASE_SERVICE_ROLE_KEY` (encrypted with repo public key `3380204578043523366`, HTTP 201). Value never printed or committed.

### Old Ping System Located
- Only one ping system existed in the repository: `.github/workflows/supabase-keepalive.yml` ("Supabase Keep-Alive", workflow ID `315745477`).
- No other ping/cron scripts or third-party scheduler configs were found in the codebase.

### Why the Old Ping System Likely Failed
1. **Disabled schedule due to 60-day inactivity (CONFIRMED):** Because the repo is public and had no commits after `2026-07-31T10:16:05Z`, GitHub automatically disabled `.github/workflows/supabase-keepalive.yml` on `2026-09-29T11:57:48Z` (`state: "disabled_inactivity"`). Zero pings ran between `2026-09-29` and `2026-12-31` (~93 days), which guaranteed Supabase's free tier paused after ~7 days.
2. **Errors were swallowed (CONFIRMED):** The old workflow ran `set +e` and unconditionally exited `0`, logging only `::warning::` on failure or missing secrets. All 100 most recent runs (`2026-09-04` to `2026-09-29`) reported green `success`, so GitHub never alerted the owner.
3. **False-positive fallback (CONFIRMED):** When `/rest/v1/investment_plans?select=id&limit=1` returned non-2xx, the fallback requested `/rest/v1/` and treated any HTTP code `< 500` (including `401 Unauthorized`, `403 Forbidden`, and `404 Not Found`) as reachable/success. Hitting the REST root also does not prove a database query executed.
4. **No database writes:** The old workflow only attempted a `GET` `SELECT` against `investment_plans` with `SUPABASE_ANON_KEY`. It performed no write/read/delete activity in Storage or Postgres.
5. **Key / RLS limitations:** It used `SUPABASE_ANON_KEY` (subject to RLS and unable to manage private buckets) rather than `SUPABASE_SERVICE_ROLE_KEY`.
6. **Peak-hour cron & no retries:** It used `cron: '0 */6 * * *'` (top of the hour, prone to GitHub Actions scheduling delays) and had no retry/backoff logic for transient failures.
7. **Expired historical logs:** Logs for the final September 2026 run (`36565007656`) returned HTTP 410 (exceeded GitHub's 90-day retention window), so we cannot inspect whether the September runs hit `investment_plans` or fell through to the false-positive fallback.

## 2026-12-31T13:45:30Z — Live GitHub Actions verification & Storage list API fix

### `sb_secret_...` Key Compatibility
- Confirmed via GitHub Actions that sending `SUPABASE_SERVICE_ROLE_KEY` (detected as `key_style=sb-secret`) in the `apikey` header **only** (without `Authorization: Bearer`) works across all Storage API endpoints (`/storage/v1/bucket`, `/storage/v1/object`, `/storage/v1/object/list`, `DELETE /storage/v1/object`) and PostgREST (`/rest/v1/investment_plans`).
- The Supabase project is currently **awake and reachable** (not paused).

### Storage List Bug Caught & Fixed During Verification
- First manual dispatch (run `52975321999`) successfully created the private `heartbeat` bucket and uploaded `heartbeat-20261231T134347Z-52975321999.txt` (HTTP 200), then correctly failed at step `[3/4]` because `/storage/v1/object/list/heartbeat` received `"prefix": "heartbeat-"` (which Supabase treats as a folder path, returning 0 objects).
- Fixed in commit `6b9804b` to send `"prefix": ""` with `"search": "heartbeat-"`, and also parsed the `DELETE` JSON response to confirm the exact number of deleted objects.

### Verified Passing Runs
- **Repo Activity Keep-Alive** (workflow `475696464`): manual dispatch passed, committed `2e9350e` to `.github/keepalive/last-keepalive.txt` with `[skip ci]`, proving `permissions: contents: write` works with the repository settings.
- **Supabase Heartbeat** (workflow `315745477`, run `52975418881`): **SUCCESS** (`conclusion: success`).
  - `[1/4]` Verified private bucket `heartbeat` (`private=true`).
  - `[2/4]` Uploaded `heartbeat-20261231T134429Z-52975418881.txt` (94 bytes, HTTP 200, `key_present=True`, `id_present=True`).
  - `[3/4]` Listed bucket root and confirmed object exists (`total_listed=2`, `created_at=2026-12-31T13:44:29.622Z`), then deleted `1` older heartbeat file (`requested=1`, removing the file from run `52975321999`).
  - `[4/4]` Read `public.investment_plans?select=id&limit=1` via PostgREST (HTTP 200, `rows_returned=1`).
  - Zero keys, URLs, or user data were printed.
  - Note: GitHub Pages deploys solely from `gh-pages` (`legacy`), so commits to `main` did not trigger a site redeploy.

## 2026-12-31T13:59:13Z — Review pass and hardening
- Re-checked the earlier work and moved the heartbeat into `.github/scripts/heartbeat.py` with unit tests (6 pass locally and in the `Heartbeat Tests` workflow).
- Fixed: an upload retried after a lost response could fail falsely (now `x-upsert: true` on its own unique file). Fixed: a partial cleanup passed (now fails).
- Heartbeat run `52977409910`: success; private bucket verified, write listed, 1 older file deleted, 1 row read.
- Decision: success summary is a run annotation, because it can be read through the API without downloading logs (the log host was blocked in the build sandbox).
- Decision: replaced the outdated section 6 of `SUPABASE_SETUP_GUIDE.md`.
- Not yet observed: a run started by the schedule itself.

## 2026-12-31T21:35:00Z — Independent re-verification
- Manual Supabase Heartbeat run `53041649025`: success. Annotation shows private bucket, write confirmed by listing, 1 older file deleted, 1 row read. All 6 unit tests pass locally.
- No credential used in this task appears in git history.
- No `schedule` run of the new workflow has appeared, although the 16:17 UTC slot passed over 5 hours ago. GitHub can delay or drop scheduled runs (old runs show irregular times, e.g. 22:51 and 11:57 for a 6-hourly cron). The workflow is on `main`. Decision: keep the cron unchanged, since there is no evidence it is wrong; the owner should check for a `schedule` run after 1 January.
- Decision: removed committed `__pycache__` and ignored it.
