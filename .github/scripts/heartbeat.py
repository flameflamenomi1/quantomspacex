import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

BUCKET = "heartbeat"
TABLE = "investment_plans"
FILE_RE = re.compile(r"^heartbeat-\d{8}T\d{6}Z-[A-Za-z0-9_-]+\.txt$")
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
MAX_ATTEMPTS = 4
# The scale is 0 only in unit tests, so retries do not sleep there.
BACKOFF_SECONDS = [s * float(os.environ.get("HEARTBEAT_BACKOFF_SCALE", "1")) for s in (5, 10, 20)]

base_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")
secret_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
run_id = re.sub(r"[^A-Za-z0-9_-]", "", os.environ.get("GITHUB_RUN_ID", "manual")) or "manual"

if not base_url:
    print("::error::SUPABASE_URL secret is missing or empty.")
    sys.exit(1)
if not secret_key:
    print("::error::SUPABASE_SERVICE_ROLE_KEY secret is missing or empty.")
    sys.exit(1)

is_jwt = bool(JWT_RE.match(secret_key))
key_style = "legacy-jwt" if is_jwt else "sb-secret"
print(f"Heartbeat starting (key_style={key_style}, url_configured=true, run_id={run_id})")

def auth_headers(extra=None):
    h = {
        "apikey": secret_key,
        "User-Agent": "quantomspacex-supabase-heartbeat/1.0",
    }
    # Legacy service_role JWTs expect Authorization: Bearer; new sb_secret_ keys
    # are sent via the apikey header only.
    if is_jwt:
        h["Authorization"] = f"Bearer {secret_key}"
    if extra:
        h.update(extra)
    return h

def safe_error_summary(raw_bytes):
    if not raw_bytes:
        return "<empty>"
    text = raw_bytes.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            parts = []
            for k in ("statusCode", "code", "error", "message", "hint"):
                if k in data and data[k] not in (None, ""):
                    val = str(data[k]).replace(secret_key, "[REDACTED]").replace(base_url, "[URL]")
                    parts.append(f"{k}={val[:160]}")
            if parts:
                return ", ".join(parts)
    except Exception:
        pass
    sanitized = text.replace(secret_key, "[REDACTED]").replace(base_url, "[URL]")
    return sanitized[:200].replace("\n", " ")

def request_with_retry(method, path, body=None, content_type=None, extra_headers=None, accept_statuses=None):
    url = f"{base_url}{path}"
    data = None
    headers = auth_headers(extra_headers)
    if body is not None:
        if isinstance(body, (dict, list)):
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = content_type or "application/json"
        elif isinstance(body, bytes):
            data = body
            if content_type:
                headers["Content-Type"] = content_type
        else:
            data = str(body).encode("utf-8")
            headers["Content-Type"] = content_type or "text/plain"

    last_status = None
    last_summary = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read()
            status = e.code
            summary = safe_error_summary(raw)
            last_status, last_summary = status, summary
            if accept_statuses and status in accept_statuses:
                return status, raw
            retryable = status in (408, 429) or status >= 500
            if retryable and attempt < MAX_ATTEMPTS:
                wait = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                print(f"WARN {method} {path} returned HTTP {status} ({summary}); retrying in {wait}s (attempt {attempt}/{MAX_ATTEMPTS})")
                time.sleep(wait)
                continue
            return status, raw
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_status = 0
            reason = str(getattr(e, "reason", e)).replace(secret_key, "[REDACTED]").replace(base_url, "[URL]")[:160]
            last_summary = reason
            if attempt < MAX_ATTEMPTS:
                wait = BACKOFF_SECONDS[min(attempt - 1, len(BACKOFF_SECONDS) - 1)]
                print(f"WARN {method} {path} network error ({reason}); retrying in {wait}s (attempt {attempt}/{MAX_ATTEMPTS})")
                time.sleep(wait)
                continue
            print(f"::error::{method} {path} failed after {MAX_ATTEMPTS} attempts: {reason}")
            sys.exit(1)

    print(f"::error::{method} {path} failed (HTTP {last_status}): {last_summary}")
    sys.exit(1)

def fail(msg):
    print(f"::error::{msg}")
    sys.exit(1)

def parse_json(raw, context):
    try:
        return json.loads(raw.decode("utf-8"))
    except Exception as e:
        fail(f"{context}: invalid JSON response ({e})")

# 1. Ensure private Storage bucket `heartbeat` exists
print(f"[1/4] Checking private Storage bucket '{BUCKET}'...")
status, raw = request_with_retry("GET", f"/storage/v1/bucket/{BUCKET}", accept_statuses={400, 404})
bucket_missing = False
if status == 404:
    bucket_missing = True
elif status == 400:
    summary = safe_error_summary(raw).lower()
    if "not found" in summary or "does not exist" in summary:
        bucket_missing = True
    else:
        fail(f"Storage API error checking bucket '{BUCKET}' (HTTP {status}): {safe_error_summary(raw)}")
elif status != 200:
    fail(f"Storage API unavailable or rejected request checking bucket '{BUCKET}' (HTTP {status}): {safe_error_summary(raw)}")

if bucket_missing:
    print(f"Bucket '{BUCKET}' missing; creating as private bucket...")
    c_status, c_raw = request_with_retry(
        "POST",
        "/storage/v1/bucket",
        body={
            "id": BUCKET,
            "name": BUCKET,
            "public": False,
            "file_size_limit": 1024,
            "allowed_mime_types": ["text/plain", "application/json"],
        },
        accept_statuses={409},
    )
    if c_status not in (200, 201, 409):
        fail(f"Failed to create private bucket '{BUCKET}' (HTTP {c_status}): {safe_error_summary(c_raw)}")
    v_status, v_raw = request_with_retry("GET", f"/storage/v1/bucket/{BUCKET}")
    if v_status != 200:
        fail(f"Bucket '{BUCKET}' verification GET failed (HTTP {v_status}): {safe_error_summary(v_raw)}")
    bucket_meta = parse_json(v_raw, "verify created bucket")
else:
    bucket_meta = parse_json(raw, "get bucket")

if not isinstance(bucket_meta, dict) or bucket_meta.get("public") is not False:
    fail(f"Bucket '{BUCKET}' exists but is not verified private (public={bucket_meta.get('public') if isinstance(bucket_meta, dict) else 'unknown'}).")
print(f"PASS bucket '{BUCKET}' verified (private=true)")

# 2. Upload timestamped heartbeat file
now = datetime.datetime.now(datetime.timezone.utc)
ts_compact = now.strftime("%Y%m%dT%H%M%SZ")
ts_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
filename = f"heartbeat-{ts_compact}-{run_id}.txt"
payload = json.dumps({
    "ts": ts_iso,
    "run_id": run_id,
    "source": "github-actions-heartbeat",
}).encode("utf-8") + b"\n"

print(f"[2/4] Uploading heartbeat object '{filename}' ({len(payload)} bytes)...")
u_status, u_raw = request_with_retry(
    "POST",
    f"/storage/v1/object/{BUCKET}/{filename}",
    body=payload,
    content_type="text/plain",
    extra_headers={"x-upsert": "true"},
)
if u_status not in (200, 201):
    fail(f"Storage upload failed (HTTP {u_status}): {safe_error_summary(u_raw)}")
u_json = parse_json(u_raw, "upload object")
uploaded_key = u_json.get("Key", "") if isinstance(u_json, dict) else ""
uploaded_id = u_json.get("Id", "") if isinstance(u_json, dict) else ""
if not (uploaded_key.endswith(filename) or uploaded_id):
    fail(f"Storage upload response did not confirm write (missing Key/Id): {safe_error_summary(u_raw)}")
print(f"PASS upload confirmed (HTTP {u_status}, key_present={bool(uploaded_key)}, id_present={bool(uploaded_id)})")

# 3. List bucket to confirm uploaded file is stored, then delete older heartbeat files
print(f"[3/4] Listing bucket '{BUCKET}' to confirm write and prune older heartbeat files...")
l_status, l_raw = request_with_retry(
    "POST",
    f"/storage/v1/object/list/{BUCKET}",
    body={
        "prefix": "",
        "search": "heartbeat-",
        "limit": 100,
        "offset": 0,
        "sortBy": {"column": "created_at", "order": "desc"},
    },
)
if l_status != 200:
    fail(f"Storage list failed (HTTP {l_status}): {safe_error_summary(l_raw)}")
objects = parse_json(l_raw, "list objects")
if not isinstance(objects, list):
    fail("Storage list did not return a JSON array.")

found = next((o for o in objects if isinstance(o, dict) and o.get("name") == filename), None)
if not found:
    fail(f"Uploaded heartbeat file '{filename}' was not found in bucket listing (total_listed={len(objects)}).")
print(f"PASS list confirmed '{filename}' (total_listed={len(objects)}, created_at={found.get('created_at', 'n/a')})")

old_files = [
    o["name"]
    for o in objects
    if isinstance(o, dict)
    and isinstance(o.get("name"), str)
    and o["name"] != filename
    and FILE_RE.match(o["name"])
]
deleted_count = 0
if old_files:
    d_status, d_raw = request_with_retry(
        "DELETE",
        f"/storage/v1/object/{BUCKET}",
        body={"prefixes": old_files},
    )
    if d_status not in (200, 204):
        fail(f"Failed to delete older heartbeat files (HTTP {d_status}): {safe_error_summary(d_raw)}")
    del_data = parse_json(d_raw, "delete older objects") if d_raw else []
    deleted_count = len(del_data) if isinstance(del_data, list) else len(old_files)
    if deleted_count < len(old_files):
        fail(f"Cleanup incomplete: deleted {deleted_count} of {len(old_files)} older heartbeat file(s).")
    print(f"PASS deleted {deleted_count} older heartbeat file(s) (requested={len(old_files)})")
else:
    print("PASS no older heartbeat files to delete")

# 4. Read one row from an existing non-sensitive table via PostgREST
print(f"[4/4] Reading 1 row from public.{TABLE} via PostgREST...")
r_status, r_raw = request_with_retry(
    "GET",
    f"/rest/v1/{TABLE}?select=id&limit=1",
)
if r_status != 200:
    fail(f"PostgREST read from '{TABLE}' failed (HTTP {r_status}): {safe_error_summary(r_raw)}")
rows = parse_json(r_raw, f"read {TABLE}")
if not isinstance(rows, list):
    fail(f"PostgREST read from '{TABLE}' did not return a JSON array.")
print(f"PASS PostgREST read succeeded (HTTP {r_status}, table={TABLE}, rows_returned={len(rows)})")

print("---")
print(
    f"::notice title=Supabase Heartbeat::HEARTBEAT_OK ts={ts_iso} storage_bucket_private=true "
    f"storage_write_verified=true storage_cleanup_deleted={deleted_count} "
    f"rest_table={TABLE} rest_rows_returned={len(rows)}"
)
