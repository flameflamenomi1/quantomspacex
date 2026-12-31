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
