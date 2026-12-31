import json, os, pathlib, subprocess, sys, threading, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "heartbeat.py"
KEY = "sb_secret_unit_test_value"
OLD = "heartbeat-20200101T000000Z-1.txt"


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_one(self):
        s, p, m = self.server.state, self.path, self.command
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        s["calls"].append((m, p, dict(self.headers), body))
        if m == "GET" and p == "/storage/v1/bucket/heartbeat":
            if not s["bucket"]:
                return self.reply(404, {"message": "Bucket not found"})
            return self.reply(200, {"public": s["public"]})
        if m == "POST" and p == "/storage/v1/bucket":
            s["bucket"] = True
            return self.reply(200, {"name": "heartbeat"})
        if m == "POST" and p.startswith("/storage/v1/object/list/"):
            return self.reply(200, [{"name": n} for n in s["files"]])
        if m == "POST" and p.startswith("/storage/v1/object/heartbeat/"):
            if s["upload_fails"]:
                s["upload_fails"] -= 1
                return self.reply(500, {"message": "boom " + KEY})
            name = p.rsplit("/", 1)[1]
            if s["store"]:
                s["files"].append(name)
            return self.reply(200, {"Key": "heartbeat/" + name, "Id": "x"})
        if m == "DELETE":
            names = json.loads(body)["prefixes"] if s["deletes"] else []
            s["files"] = [f for f in s["files"] if f not in names]
            return self.reply(200, [{"name": n} for n in names])
        if m == "GET" and p.startswith("/rest/v1/investment_plans"):
            return self.reply(s["rest"], [{"id": 1}] if s["rest"] == 200 else {"message": "no"})
        self.reply(418, {})

    do_GET = do_POST = do_DELETE = handle_one


class HeartbeatTest(unittest.TestCase):
    def run_script(self, **over):
        state = dict(bucket=True, public=False, files=[OLD, "keep.me"], store=True,
                     deletes=True, upload_fails=0, rest=200, calls=[])
        state.update(over)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        srv.state = state
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        env = dict(os.environ, SUPABASE_URL=f"http://127.0.0.1:{srv.server_port}",
                   SUPABASE_SERVICE_ROLE_KEY=KEY, HEARTBEAT_BACKOFF_SCALE="0")
        try:
            r = subprocess.run([sys.executable, str(SCRIPT)], env=env, capture_output=True,
                               text=True, timeout=60)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertNotIn(KEY, r.stdout + r.stderr)
        return r.returncode, r.stdout, state

    def test_success_prunes_only_heartbeat_files(self):
        code, out, s = self.run_script()
        self.assertEqual(code, 0, out)
        self.assertNotIn(OLD, s["files"])
        self.assertIn("keep.me", s["files"])

    def test_secret_key_sent_in_apikey_only(self):
        _, _, s = self.run_script()
        for _, _, headers, _ in s["calls"]:
            h = {k.lower(): v for k, v in headers.items()}
            self.assertEqual(h["apikey"], KEY)
            self.assertNotIn("authorization", h)

    def test_writes_only_to_heartbeat_bucket(self):
        _, _, s = self.run_script()
        for method, path, _, _ in s["calls"]:
            if method != "GET":
                self.assertTrue(path.startswith("/storage/"), path)
                self.assertIn("heartbeat", path)

    def test_creates_missing_private_bucket(self):
        code, out, s = self.run_script(bucket=False)
        self.assertEqual(code, 0, out)
        created = [b for m, p, _, b in s["calls"] if p == "/storage/v1/bucket"]
        self.assertIs(json.loads(created[0])["public"], False)

    def test_transient_error_is_retried(self):
        code, out, _ = self.run_script(upload_fails=2)
        self.assertEqual(code, 0, out)

    def test_failures_exit_nonzero(self):
        for over in (dict(upload_fails=99), dict(public=True), dict(store=False),
                     dict(deletes=False), dict(rest=401), dict(rest=404)):
            with self.subTest(**over):
                code, out, _ = self.run_script(**over)
                self.assertEqual(code, 1, out)


if __name__ == "__main__":
    unittest.main()
