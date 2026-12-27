"""Phase 2 acceptance; all records are synthetic and temporary."""
import copy
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from endurance.errors import AppError, ConflictError, ValidationError
from endurance.service import EnduranceService
from test_core import plan_payload, exercise
import test_http


def payload(pid="exchange-demo", revision=1, **kwargs):
    p = plan_payload(pid, **kwargs)
    p.update(id=pid, revision=revision)
    return {"kind": "endurance-board-plan", "schema_version": 1,
            "mode": "demo", "timezone": "Asia/Shanghai", "plans": [p]}


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="board-exchange-")
        self.addCleanup(self.temp.cleanup)
        self.service = EnduranceService(Path(self.temp.name))

    def preview(self, data):
        return self.service.preview_import("demo", data)

    def apply(self, data):
        return self.service.confirm_import("demo", self.preview(data)["preview_id"])

    def test_new_plan_preview_confirm_duplicate(self):
        before = self.service.diagnostic_counts("demo")
        data = payload(exercises=[exercise(kg=10)])
        view = self.preview(data)
        self.assertEqual(view["summary"], {"new": 1, "modified": 0, "duplicate": 0, "conflict": 0})
        self.assertIsNone(view["items"][0]["before"])
        self.assertEqual(view["items"][0]["after"]["title"], data["plans"][0]["title"])
        self.assertEqual(before, self.service.diagnostic_counts("demo"))
        self.assertEqual(self.service.diagnostic_counts("personal")["plans"], 0)
        self.assertEqual(self.service.confirm_import("demo", view["preview_id"])["applied"], 1)
        self.assertEqual(self.preview(data)["summary"]["duplicate"], 1)
        self.assertEqual(self.apply(data)["applied"], 0)
        self.assertEqual(self.service.diagnostic_counts("demo")["plans"], before["plans"] + 1)

    def test_modify_reason_latest_and_feedback_guard(self):
        data = payload()
        self.apply(data)
        changed = payload(revision=2, title="更新课表")
        self.assertEqual(self.preview(changed)["summary"]["conflict"], 1)
        changed["plans"][0]["change_reason"] = "测试调整"
        view = self.preview(changed)
        self.assertEqual(view["summary"]["modified"], 1)
        self.assertEqual(view["items"][0]["before"]["revision"], 1)
        self.assertEqual(view["items"][0]["after"]["revision"], 2)
        self.service.confirm_import("demo", view["preview_id"])
        self.assertEqual(self.preview(data)["summary"]["duplicate"], 1)
        self.service.save_activity("demo", {"plan_id":"exchange-demo","date":"2026-10-16",
                                            "status":"completed","minutes":25,"notes":"synthetic note"})
        third = payload(revision=3)
        third["plans"][0]["change_reason"] = "测试"
        self.assertEqual(self.preview(third)["summary"]["conflict"], 1)

    def test_invalid_and_mode_guards(self):
        data = payload()
        with self.assertRaises(AppError):
            self.service.preview_import("personal", data)
        for key, value in [("schema_version",2),("profile",{}),("timezone","UTC")]:
            bad = copy.deepcopy(data)
            bad[key] = value
            with self.assertRaises(ValidationError):
                self.preview(bad)
        bad = copy.deepcopy(data)
        bad["plans"][0]["blocks"][0]["actual_kg"] = 10
        with self.assertRaises(ValidationError):
            self.preview(bad)
        self.assertEqual(self.preview(payload(revision=2))["summary"]["conflict"], 1)
        self.assertEqual(self.preview(payload(date="2026-10-15"))["summary"]["conflict"], 1)

    def test_stale_discard_and_space_isolation(self):
        data = payload()
        view = self.preview(data)
        self.service.save_plan("demo", {"plan": plan_payload(title="同时修改")})
        with self.assertRaises(ConflictError) as caught:
            self.service.confirm_import("demo", view["preview_id"])
        self.assertEqual(caught.exception.code, "preview_stale")
        self.assertEqual(self.preview(data)["summary"]["new"], 1)
        view = self.preview(data)
        self.service.discard_preview("demo", view["preview_id"])
        with self.assertRaises(AppError):
            self.service.confirm_import("demo", view["preview_id"])

    def test_atomic_conflict_and_expiry(self):
        self.apply(payload())
        data = payload("new-test")
        data["plans"].append(payload(title="同版本内容变更")["plans"][0])
        view = self.preview(data)
        self.assertFalse(view["can_confirm"])
        with self.assertRaises(ConflictError):
            self.service.confirm_import("demo", view["preview_id"])
        self.assertEqual(self.preview(payload("new-test"))["summary"]["new"], 1)
        view = self.preview(payload("new-test"))
        self.service._previews[view["preview_id"]]["expires"] = 0
        with self.assertRaises(AppError):
            self.service.confirm_import("demo", view["preview_id"])

    def test_week_selection_fields_and_stats(self):
        view = self.service.export_week_summary("demo", {"date":"2026-10-16"})
        self.assertEqual(view["start"], "2026-10-12")
        self.assertEqual(view["end"], "2026-10-18")
        self.assertEqual(view["totals"]["completion_pct"], 40)
        self.assertEqual(view["totals"]["actual_minutes"], 115)
        self.assertNotIn("profile", view)
        self.assertNotIn("checkins", view)
        self.assertNotIn("sources", view)
        self.assertTrue(all("notes" not in a and "exercises" not in a for a in view["activities"]))
        self.assertNotIn("local_uid", json.dumps(view))
        details = self.service.export_week_summary("demo", {"date":"2026-10-16",
                  "fields":["training","strength","checkins","notes","sources"]})
        self.assertIn("checkins", details)
        self.assertIn("exercises", details["activities"][0])
        self.assertIn("notes", details["activities"][0])
        future = self.service.export_week_summary("demo", {"date":"2026-10-26","fields":[]})
        self.assertEqual(future["start"], "2026-10-26")
        self.assertIsNone(future["totals"]["completion_pct"])
        self.assertIsNone(future["totals"]["actual_minutes"])
        self.assertNotIn("sessions", future)
        self.assertNotIn("activities", future)

    def test_feedback_concurrency_one_primary_record(self):
        self.apply(payload())
        def record(minutes):
            return self.service.save_activity("demo", {"plan_id":"exchange-demo",
                "date":"2026-10-16","status":"completed","minutes":minutes})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(record, [20, 25]))
        self.assertEqual(results[0]["id"], results[1]["id"])
        matches = [a for a in self.service.get_state("demo")["activities"] if a["plan_id"]=="exchange-demo"]
        self.assertEqual(len(matches), 1)


# Add only the new HTTP test, without inheriting and repeating the old tests.
class ExchangeHTTPTests(unittest.TestCase):
    setUp = test_http.EnduranceHTTPTests.setUp
    tearDown = test_http.EnduranceHTTPTests.tearDown

    def test_exchange_routes_require_csrf_and_download_summary(self):
        cookie, csrf, _ = self.client.session()
        request = {"mode":"demo","date":"2026-10-16","fields":["training"]}
        status, _, _ = self.client.request("POST", "/api/export/week-summary", json_body=request)
        self.assertEqual(status, 403)
        status, headers, raw = self.client.write("/api/export/week-summary", request, cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200)
        self.assertIn("endurance-week-demo-2026-10-12.json", headers["content-disposition"])
        self.assertEqual(json.loads(raw)["totals"]["actual_minutes"],115)
        status, _, raw = self.client.write("/api/import/preview", {"mode":"demo","payload":payload()},
                                           cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200)
        preview_id = json.loads(raw)["preview_id"]
        status, _, _ = self.client.write("/api/import/discard", {"mode":"demo","preview_id":preview_id},
                                          cookie=cookie, csrf=csrf)
        self.assertEqual(status, 200)
        status, _, _ = self.client.write("/api/import/confirm", {"mode":"demo","preview_id":preview_id},
                                          cookie=cookie, csrf=csrf)
        self.assertEqual(status, 404)
