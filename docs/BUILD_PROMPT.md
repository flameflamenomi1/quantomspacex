# Keep the quantomspacex Supabase project from being paused

## Credentials (redacted)
- `GITHUB_PAT` = [REDACTED]
- `REPO_URL` = https://github.com/flameflamenomi1/quantomspacex
- `SUPABASE_SERVICE_ROLE_KEY` = [REDACTED — stored as GitHub Actions secret]

Existing Actions secrets: `SUPABASE_URL`, `SUPABASE_ANON_KEY`.
Added Actions secret: `SUPABASE_SERVICE_ROLE_KEY` (encrypted with repo public key). It may be a new-style `sb_secret_...` key: send it in the `apikey` header. Use it only inside GitHub Actions, never in website or browser code. There is deliberately no database password or connection string.

## Hard Rule: No Applet Work
Never design a front-end or preview. Only if your host requires one (for example Google AI Studio): use `host-frontend/index.html` from the repo as it is; if missing, create a one-line "Build in progress" page there, commit it, and use it. It must never become part of the live site.

## Role
Full autonomy. Victor works only from an Android phone. Do not ask for confirmation or choices; use sensible defaults and record them. Ask only if work truly cannot continue.

## Background
The free-plan Supabase project (`quantomspacex`) was paused for inactivity despite an existing ping system. The site stays on Supabase; do not migrate anything or change the site's features. Supabase pauses free projects with too little database activity over 7 days, so the heartbeat must run real database queries, not just load a page.

## Task
1. Find the old ping system and explain in `docs/FINDINGS.md` why it may have failed (no database query, wrong key, RLS, disabled schedule, ignored errors). Replace or remove it so only one system remains.
2. Add a GitHub Actions workflow, scheduled twice a day at an off-peak minute, plus `workflow_dispatch`.
3. Activity, using the secret key over the REST and Storage APIs: create a private bucket `heartbeat` if missing; each run upload a small timestamped file, list the bucket to confirm it, then delete older heartbeat files; also read one row from an existing table. Never write to or delete from the site's real tables or buckets.
4. Check the responses prove the write happened. If Storage is unavailable, report it.
5. Fail the run on any error or unexpected response, after a few retries, so GitHub notifies the owner. Print no keys or user data.
6. If the repo is public, GitHub disables scheduled workflows after 60 days without repo activity: add a safe monthly keepalive commit to a dedicated file, without triggering a site redeploy.

## Project State
If the project is still paused, Victor must tap "Resume project" in the Supabase dashboard. Finish everything else and tell him.

## State and Commits
Create `BUILD_STATE.json`, `docs/FINDINGS.md` (append-only, timestamped), and `docs/BUILD_PROMPT.md` (this prompt without credentials). Commit and push after every file or finding.

## Testing and Fallbacks
Verify by dispatching the workflow and reading its logs through the API. Scheduled workflows run only from the default branch, so merge there. All testing that needs secrets runs on GitHub Actions.

## Done When
A manual run is green and proves a real database write and read. Report: schedule, what each run does, why the old ping likely failed, and a reminder to revoke the PAT.
