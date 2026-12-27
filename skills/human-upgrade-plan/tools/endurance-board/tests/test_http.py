import http.client
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path

from endurance.service import EnduranceService
from server import APP_ID, create_server


class BoardHTTP:
    def __init__(self, port):
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"

    def request(self, method, path, *, json_body=None, raw_body=None, headers=None):
        body = raw_body
        if json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        final_headers = {"Host": f"127.0.0.1:{self.port}"}
        if json_body is not None or raw_body is not None:
            final_headers["Content-Type"] = "application/json"
        final_headers.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        try:
            conn.request(method, path, body=body, headers=final_headers)
            response = conn.getresponse()
            payload = response.read()
            response_headers = {key.lower(): value for key, value in response.getheaders()}
            return response.status, response_headers, payload
        finally:
            conn.close()

    def session(self, *, host=None):
        headers = {}
        if host:
            headers["Host"] = host
        status, response_headers, payload = self.request("GET", "/api/session", headers=headers)
        if status != 200:
            raise AssertionError((status, payload))
        cookie = response_headers["set-cookie"].split(";", 1)[0]
        return cookie, json.loads(payload)["csrf_token"], response_headers

    def write(self, path, payload, *, cookie, csrf, origin=None, headers=None):
        values = {
            "Origin": origin if origin is not None else self.origin,
            "Cookie": cookie,
            "X-CSRF-Token": csrf,
        }
        values.update(headers or {})
        return self.request("POST", path, json_body=payload, headers=values)


class EnduranceHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="endurance-http-"))
        self.service = EnduranceService(self.tmp)
        self.httpd = create_server(self.service, port=0, verbose=False)
        self.thread = threading.Thread(target=self.httpd.serve_forever,
                                       kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        self.port = self.httpd.server_address[1]
        self.client = BoardHTTP(self.port)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_binds_loopback_only_and_serves_static_with_lockdown_headers(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")
        status, headers, body = self.client.request("GET", "/")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn('<script src="/app.js" defer></script>', html)
        self.assertNotIn("https://", html)
        self.assertNotIn("http://", html)
        self.assertIn("default-src 'self'", headers["content-security-policy"])
        self.assertIn("script-src 'self'", headers["content-security-policy"])
        self.assertIn("frame-ancestors 'none'", headers["content-security-policy"])
        self.assertNotIn("unsafe-eval", headers["content-security-policy"])
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["x-frame-options"], "DENY")
        self.assertEqual(headers["referrer-policy"], "no-referrer")
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["cross-origin-resource-policy"], "same-origin")

        for path in ("/styles.css", "/app.js", "/favicon.svg"):
            status, asset_headers, body = self.client.request("GET", path)
            self.assertEqual(status, 200, path)
            self.assertGreater(len(body), 100, path)
            self.assertEqual(asset_headers["cache-control"], "no-store")
        status, _, _ = self.client.request("GET", "/app.js")
        self.assertEqual(status, 200)
        status, _, body = self.client.request("GET", "/server.py")
        self.assertEqual(status, 404)
        status, _, _ = self.client.request("GET", "/../server.py")
        self.assertEqual(status, 404)
        status, _, body = self.client.request("GET", "/api/health")
        self.assertEqual(status, 200)
        health = json.loads(body)
        self.assertEqual(health["app"], APP_ID)
        self.assertTrue(health["ok"])

    def test_host_header_must_be_loopback(self):
        status, _, body = self.client.request(
            "GET", "/api/health", headers={"Host": "evil.example"})
        self.assertEqual(status, 400)
        error = json.loads(body)
        self.assertEqual(error["code"], "bad_host")
        self.assertIn("127.0.0.1", error["error"])
        status, _, _ = self.client.request(
            "GET", "/api/health", headers={"Host": f"127.0.0.1:{self.port + 1}"})
        self.assertEqual(status, 400)
        status, _, _ = self.client.request(
            "GET", "/api/health", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(status, 200)
        # IPv4 and localhost are both valid loopback names; neither needs the LAN.
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")

    def test_session_cookie_and_csrf_are_stable_and_unguessable(self):
        cookie, csrf, headers = self.client.session()
        set_cookie = headers["set-cookie"]
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        self.assertIn("Path=/", set_cookie)
        self.assertGreaterEqual(len(csrf), 32)
        cookie2, csrf2, headers2 = self.client.session()
        self.assertNotEqual(cookie, cookie2)
        self.assertNotEqual(csrf, csrf2)
        status, response_headers, body = self.client.request(
            "GET", "/api/session", headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["csrf_token"], csrf)
        self.assertNotIn("set-cookie", response_headers)

    def test_writes_require_same_origin_cookie_and_token(self):
        today = self.service.get_state("personal")["today"]
        cookie, csrf, _ = self.client.session()
        payload = {"mode": "personal", "date": today, "energy": "ok", "discomfort": "none"}

        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie=cookie, csrf=csrf,
            headers={"Origin": ""})
        # An explicitly empty Origin is not a valid same-origin write.
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["code"], "bad_origin")

        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie=cookie, csrf=csrf,
            headers={"Origin": "http://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["code"], "bad_origin")

        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie=cookie, csrf=csrf,
            headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["code"], "bad_fetch_site")

        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie=cookie, csrf="wrong-token")
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["code"], "bad_csrf")

        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie="endurance_sid=not-a-session", csrf=csrf)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(body)["code"], "bad_csrf")

        self.assertEqual(self.service.get_state("personal")["checkins"], [])

        # A browser same-origin POST uses Origin and the per-session header.
        status, _, body = self.client.write(
            "/api/checkins/save", payload, cookie=cookie, csrf=csrf,
            headers={"Sec-Fetch-Site": "same-origin"})
        self.assertEqual(status, 200, body.decode("utf-8"))
        saved = self.service.get_state("personal")["checkins"]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["date"], today)

        # A localhost page can talk to itself, using the Host header it was served from.
        cookie_local, token_local, _ = self.client.session(host=f"localhost:{self.port}")
        status, _, body = self.client.write(
            "/api/profile", {"mode": "personal", "goal": "localhost 来源测试", "phase": "测试"},
            cookie=cookie_local, csrf=token_local,
            origin=f"http://localhost:{self.port}", headers={"Host": f"localhost:{self.port}"})
        self.assertEqual(status, 200, body.decode("utf-8"))
        self.assertEqual(self.service.get_state("personal")["profile"]["goal"], "localhost 来源测试")

    def test_http_content_type_json_size_and_method_checks(self):
        cookie, csrf, _ = self.client.session()
        today = self.service.get_state("personal")["today"]
        auth = {"Origin": self.client.origin, "Cookie": cookie, "X-CSRF-Token": csrf}
        status, _, body = self.client.request(
            "POST", "/api/checkins/save", raw_body=b"{}",
            headers={**auth, "Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        self.assertEqual(json.loads(body)["code"], "unsupported_media_type")
        status, _, body = self.client.request(
            "POST", "/api/checkins/save", raw_body=b"{not json",
            headers={**auth, "Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["code"], "invalid_json")
        status, _, body = self.client.request(
            "PUT", "/api/checkins/save",
            json_body={"mode": "personal", "date": today, "energy": "ok", "discomfort": "none"},
            headers={**auth, "Content-Type": "application/json"})
        self.assertEqual(status, 405)
        self.assertEqual(json.loads(body)["code"], "method_not_allowed")
        status, _, body = self.client.request(
            "POST", "/api/checkins/save",
            headers={**auth, "Content-Type": "application/json",
                     "Content-Length": str(8 * 1024 * 1024 + 1)})
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(body)["code"], "payload_too_large")
        status, _, body = self.client.request("GET", "/api/nope")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["code"], "not_found")

        # Server validates even when the browser UI is bypassed.
        status, _, body = self.client.write(
            "/api/checkins/save",
            {"mode": "personal", "date": today, "energy": "superhuman", "discomfort": "none"},
            cookie=cookie, csrf=csrf)
        self.assertEqual(status, 422)
        error = json.loads(body)
        self.assertEqual(error["code"], "validation_error")
        self.assertIn("energy", error["error"])
        self.assertEqual(self.service.get_state("personal")["checkins"], [])

    def test_write_api_flow_and_export_download_name(self):
        cookie, csrf, _ = self.client.session()
        # Demo uses the fixed acceptance day, so this flow is deterministic.
        status, _, body = self.client.write(
            "/api/checkins/save",
            {"mode": "demo", "date": "2026-10-16", "energy": "low", "discomfort": "none",
             "available_minutes": 40, "fatigue_note": "测试时间不足"},
            cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200, body.decode("utf-8"))
        status, _, body = self.client.request("GET", "/api/state?mode=demo&date=2026-10-16")
        self.assertEqual(status, 200)
        state = json.loads(body)
        friday = next(p for p in state["plans"] if p["date"] == "2026-10-16" and p["type"] == "strength")
        self.assertEqual(state["advice_by_plan"][friday["id"]]["title"], "考虑缩短训练")
        self.assertEqual(state["week"]["actual_minutes"], 115)

        status, _, body = self.client.write(
            "/api/activities/save",
            {"mode": "demo", "plan_id": friday["id"], "date": "2026-10-16",
             "status": "completed", "minutes": 42, "rpe": 6, "exercises": []},
            cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200, body.decode("utf-8"))
        status, _, body = self.client.request("GET", "/api/state?mode=demo&date=2026-10-16")
        week = json.loads(body)["week"]
        self.assertEqual((week["completed_count"], week["planned_count"]), (3, 5))
        self.assertEqual((week["due_completed"], week["due_total"]), (3, 4))
        self.assertEqual(week["actual_minutes"], 157)

        status, headers, body = self.client.write(
            "/api/export", {"mode": "demo"}, cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200)
        self.assertIn('attachment; filename="endurance-demo-2026-10-16.json"',
                      headers["content-disposition"])
        bundle = json.loads(body)
        self.assertEqual(bundle["schema_version"], 1)
        self.assertEqual(bundle["kind"], "endurance-board-backup")
        self.assertEqual(bundle["profile"]["goal"], "增肌为主，保持跑步能力")
        self.assertEqual(len([a for a in bundle["activities"] if a["plan_id"] == friday["id"]]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
