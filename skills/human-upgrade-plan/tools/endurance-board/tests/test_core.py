import copy
import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from endurance.errors import AppError, ConflictError, ValidationError
from endurance.service import EnduranceService
from endurance.validation import add_days, monday_of


def plan_payload(plan_id=None, *, title="测试训练", date="2026-10-16", ptype="strength",
                 minutes=30, time="18:00", exercises=None, purpose="测试目的"):
    if ptype == "rest":
        return {"type": "rest", "date": date, "title": "休息", "minutes": 0, "blocks": []}
    blocks = [
        {"part": "warmup", "minutes": 5, "notes": "热身说明", "exercises": []},
        {"part": "main", "minutes": 20, "notes": "主课说明", "exercises": exercises or []},
        {"part": "cooldown", "minutes": 5, "notes": "放松说明", "exercises": []},
    ]
    payload = {
        "title": title, "date": date, "time": time, "type": ptype, "minutes": minutes,
        "purpose": purpose, "blocks": blocks,
    }
    if plan_id:
        payload["id"] = plan_id
    return payload


def exercise(name="哑铃卧推", sets=3, reps=10, kg=None, rir=2, rest=90):
    return {"name": name, "sets": sets, "reps": reps, "kg": kg, "load_mode": "total",
            "rir": rir, "rest_sec": rest}


class EnduranceCoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="endurance-core-"))
        self.service = EnduranceService(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --------------------------------------------------------------- demo week
    def test_demo_acceptance_numbers_and_edit_do_not_duplicate(self):
        state = self.service.get_state("demo", "2026-10-16")
        week = state["week"]
        self.assertEqual(state["today"], "2026-10-16")
        self.assertEqual(week["planned_count"], 5)
        self.assertEqual(week["completed_count"], 2)
        self.assertEqual(week["partial_count"], 1)
        self.assertEqual(week["unconfirmed_count"], 0)
        self.assertEqual(week["pending_count"], 1)
        self.assertEqual(week["scheduled_count"], 1)
        self.assertEqual(week["due_total"], 3)
        self.assertEqual(week["due_completed"], 2)
        self.assertEqual(week["actual_minutes"], 115)
        self.assertEqual(week["target_minutes"], 220)
        self.assertEqual(week["actual_km"], 5.0)
        self.assertEqual(week["strength_sessions"], 2)
        self.assertEqual(week["actual_sessions"], 3)
        self.assertEqual(
            [(item["start"], item["actual_minutes"]) for item in state["four_weeks"]],
            [("2026-09-21", 190), ("2026-09-28", 230), ("2026-10-05", 205),
             ("2026-10-12", 115)],
        )
        friday = next(p for p in state["plans"]
                      if p["date"] == "2026-10-16" and p["type"] == "strength")
        self.assertEqual(len(friday["blocks"][1]["exercises"]), 3)
        self.assertEqual(state["advice_by_plan"][friday["id"]]["title"], "先看热身反馈")

        saved = self.service.save_activity("demo", {
            "plan_id": friday["id"], "date": "2026-10-16", "status": "completed", "minutes": 42,
            "rpe": 6, "warm_feedback": "just_right", "notes": "按计划完成",
            "exercises": [{"name": "上斜哑铃推举", "planned_sets": 3, "actual_sets": 3,
                           "planned_reps": 8, "actual_reps": 8, "load_mode": "total"}],
        })
        week = self.service.get_state("demo", "2026-10-16")["week"]
        self.assertEqual((week["completed_count"], week["planned_count"]), (3, 5))
        self.assertEqual((week["due_completed"], week["due_total"]), (3, 4))
        self.assertEqual(week["actual_minutes"], 157)
        self.assertEqual(week["completion_pct"], 60)
        self.assertEqual(week["unconfirmed_count"], 0)
        self.assertEqual(week["pending_count"], 0)

        # Re-submitting with the plan id edits the primary feedback, never adds a class.
        edited = self.service.save_activity("demo", {
            "id": saved["id"], "plan_id": friday["id"], "date": "2026-10-16",
            "status": "completed", "minutes": 44, "exercises": [],
        })
        self.assertEqual(edited["id"], saved["id"])
        week = self.service.get_state("demo", "2026-10-16")["week"]
        self.assertEqual(week["actual_minutes"], 159)
        self.assertEqual(week["completed_count"], 3)
        activities = self.service.get_state("demo")["activities"]
        self.assertEqual(sum(1 for a in activities if a["plan_id"] == friday["id"]), 1)

        with self.assertRaises(ConflictError):
            self.service.save_plan("demo", {"plan": plan_payload(friday["id"], title="改掉已反馈课表")})
        with self.assertRaises(ConflictError):
            self.service.move_plan("demo", {"plan_id": friday["id"], "new_date": "2026-10-19",
                                            "reason": "测试"})

    def test_empty_space_shows_no_false_zero_percent(self):
        state = self.service.get_state("personal")
        week = state["week"]
        self.assertEqual(week["planned_count"], 0)
        self.assertIsNone(week["completion_pct"])
        self.assertEqual(week["due_total"], 0)
        self.assertFalse(week["has_actual"])
        self.assertEqual(week["review"]["rule"], "no_plan")
        self.assertNotIn("0%", week["review"]["text"])
        self.assertEqual(state["advice_by_plan"], {})
        self.assertEqual(state["day_advice"]["title"], "需要补充状态")
        self.assertEqual(state["plans"], [])

    # ----------------------------------------------------------- multi session
    def test_two_sessions_same_day_are_independent_and_extra_does_not_change_denominator(self):
        today = self.service.get_state("personal")["today"]
        run = self.service.save_plan("personal", {"plan": plan_payload(
            title="早跑", date=today, ptype="run", minutes=30, time="07:00")})
        strength = self.service.save_plan("personal", {"plan": plan_payload(
            title="晚间力量", date=today, ptype="strength", minutes=40, time="18:30",
            exercises=[exercise(kg=20)])})
        rest = self.service.save_plan("personal", {"plan": plan_payload(
            date=today, ptype="rest")})
        self.assertNotEqual(run["id"], strength["id"])
        self.assertNotEqual(strength["id"], rest["id"])
        state = self.service.get_state("personal", today)
        self.assertEqual(len([p for p in state["plans"] if p["date"] == today]), 3)
        self.assertEqual(state["week"]["planned_count"], 2)
        self.assertEqual(state["week"]["planned_strength_sessions"], 1)

        self.service.save_activity("personal", {
            "plan_id": run["id"], "date": today, "status": "completed", "minutes": 31,
            "distance_km": 4.2, "rpe": 3,
        })
        self.service.save_activity("personal", {
            "plan_id": strength["id"], "date": today, "status": "partial", "minutes": 25,
            "reason": "time", "notes": "只完成了前两个动作",
            "exercises": [{"name": "哑铃卧推", "planned_sets": 3, "actual_sets": 2,
                           "planned_reps": 10, "actual_reps": 10, "planned_kg": 20,
                           "actual_kg": 20, "load_mode": "total", "rir": 2, "rest_sec": 90}],
        })
        # Plan-less make-up work counts toward actual load, not planned completion.
        extra = self.service.save_activity("personal", {
            "plan_id": None, "date": today, "training_type": "run", "status": "completed",
            "minutes": 20, "distance_km": 3.0, "rpe": 2,
        })
        state = self.service.get_state("personal", today)
        week = state["week"]
        self.assertEqual(week["planned_count"], 2)
        self.assertEqual(week["completed_count"], 1)
        self.assertEqual(week["partial_count"], 1)
        self.assertEqual(week["due_completed"], 1)
        self.assertEqual(week["due_total"], 2)
        self.assertEqual(week["actual_minutes"], 31 + 25 + 20)
        self.assertEqual(week["actual_km"], 7.2)
        self.assertEqual(week["strength_sessions"], 1)
        self.assertEqual(week["extra_count"], 1)
        self.assertEqual(week["actual_sessions"], 3)
        strength_activity = next(a for a in state["activities"] if a["plan_id"] == strength["id"])
        self.assertEqual(strength_activity["exercises"][0]["actual_sets"], 2)
        self.assertEqual(strength_activity["exercises"][0]["actual_kg"], 20)
        self.assertEqual(len(strength_activity["exercises"]), 1)
        self.assertEqual(extra["plan_id"], None)
        self.assertEqual(week["completion_pct"], 50)

        # A rest plan cannot receive training feedback or be moved.
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": rest["id"], "date": today, "status": "completed", "minutes": 10,
            })
        with self.assertRaises(ValidationError):
            self.service.move_plan("personal", {"plan_id": rest["id"], "new_date": add_days(today, 1),
                                                "reason": "休息日不调课"})

    def test_move_keeps_history_and_does_not_double_count_weeks(self):
        today = self.service.get_state("personal")["today"]
        source_day = add_days(today, 1)
        destination_day = add_days(today, 8)
        saved = self.service.save_plan("personal", {"plan": plan_payload(
            title="待调课", date=source_day, ptype="run", minutes=35, time="08:00")})
        old_state = self.service.get_state("personal", source_day)
        old_week = old_state["week"]
        self.assertEqual(old_week["planned_count"], 1)
        self.assertEqual(old_week["target_minutes"], 35)

        moved = self.service.move_plan("personal", {
            "plan_id": saved["id"], "new_date": destination_day, "new_time": "09:15",
            "reason": "周日临时有事，改到下周一同一周计划。",
        })
        self.assertEqual(moved["id"], saved["id"])
        self.assertEqual(moved["revision"], 2)
        self.assertEqual(moved["date"], destination_day)
        self.assertEqual(moved["time"], "09:15")
        self.assertEqual(moved["change_reason"], "周日临时有事，改到下周一同一周计划。")
        self.assertEqual(len(moved["history"]), 2)
        self.assertEqual(moved["history"][0]["date"], source_day)
        self.assertEqual(moved["history"][1]["date"], destination_day)

        old_week = self.service.get_state("personal", source_day)["week"]
        new_week = self.service.get_state("personal", destination_day)["week"]
        self.assertEqual(old_week["planned_count"], 0)
        self.assertEqual(old_week["target_minutes"], 0)
        self.assertEqual(new_week["planned_count"], 1)
        self.assertEqual(new_week["target_minutes"], 35)
        self.assertNotEqual(monday_of(source_day), monday_of(destination_day))
        current = self.service.get_state("personal", source_day)["plans"]
        self.assertEqual(len([p for p in current if p["id"] == saved["id"]]), 1)
        export = self.service.export_bundle("personal")
        self.assertEqual(len([p for p in export["plans"] if p["id"] == saved["id"]]), 2)

        # Moving without a reason, or moving a completed session, is rejected.
        with self.assertRaises(ValidationError):
            self.service.move_plan("personal", {"plan_id": saved["id"],
                                                "new_date": add_days(destination_day, 1),
                                                "reason": ""})
        done = self.service.save_plan("personal", {"plan": plan_payload(
            title="今日已练", date=today, ptype="run", minutes=30, time="20:00")})
        self.service.save_activity("personal", {
            "plan_id": done["id"], "date": today, "status": "completed", "minutes": 30,
        })
        with self.assertRaises(ConflictError):
            self.service.move_plan("personal", {"plan_id": done["id"],
                                                "new_date": add_days(today, 1),
                                                "reason": "不应允许"})

    # ---------------------------------------------------------- dates and limits
    def test_future_and_backdated_records_are_guarded(self):
        today = self.service.get_state("personal")["today"]
        future_plan = self.service.save_plan("personal", {"plan": plan_payload(
            title="未来课", date=add_days(today, 2), ptype="run", time="07:00")})
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": future_plan["id"], "date": add_days(today, 2),
                "status": "completed", "minutes": 30,
            })
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": None, "date": add_days(today, 1), "training_type": "run",
                "status": "completed", "minutes": 20,
            })
        with self.assertRaises(ValidationError):
            self.service.save_checkin("personal", {"date": add_days(today, 1), "energy": "ok",
                                                    "discomfort": "none"})
        with self.assertRaises(ValidationError):
            self.service.save_plan("personal", {"plan": plan_payload(
                title="过去不能新排", date=add_days(today, -1), time="08:00")})

        yesterday = add_days(today, -1)
        created = self.service.save_plan("personal", {"plan": plan_payload(
            title="昨日课", date=today, ptype="strength", minutes=30, time="18:00")})
        prior = self.service.move_plan("personal", {
            "plan_id": created["id"], "new_date": yesterday, "reason": "补排到昨日",
        })
        # Next-day backfill keeps the actual training date; it cannot be put into today.
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "id": "act-fake-today", "plan_id": prior["id"], "date": today,
                "status": "completed", "minutes": 30,
            })
        saved = self.service.save_activity("personal", {
            "plan_id": prior["id"], "date": yesterday, "status": "completed", "minutes": 30,
        })
        self.assertEqual(saved["date"], yesterday)
        state = self.service.get_state("personal", yesterday)
        self.assertEqual(state["week"]["unconfirmed_count"], 0)
        self.assertEqual(state["week"]["actual_minutes"], 30)
        # The past session can still be backfilled today without adding a duplicate.
        again = self.service.save_activity("personal", {
            "plan_id": prior["id"], "date": yesterday, "status": "partial", "minutes": 15,
            "reason": "time",
        })
        self.assertEqual(again["id"], saved["id"])
        self.assertEqual(self.service.get_state("personal", yesterday)["week"]["actual_minutes"], 15)
        # Plan-less make-up work is allowed on a past actual date, not a future one.
        extra = self.service.save_activity("personal", {
            "plan_id": None, "date": yesterday, "training_type": "strength", "status": "completed",
            "minutes": 10,
        })
        self.assertEqual(extra["plan_id"], None)

    # ---------------------------------------------------------- advice / checkin
    def test_advice_uses_self_report_and_time_without_recovery_scores(self):
        today = self.service.get_state("personal")["today"]
        plan = self.service.save_plan("personal", {"plan": plan_payload(
            title="下肢力量", date=today, ptype="strength", minutes=60, time="18:30")})
        with self.assertRaises(ValidationError):
            self.service.save_checkin("personal", {"date": today, "energy": "", "discomfort": "none"})
        self.service.save_checkin("personal", {
            "date": today, "sleep_hours": 6.0, "energy": "low", "stress": "high",
            "discomfort": "none", "available_minutes": 40, "fatigue_note": "工作较忙",
        })
        state = self.service.get_state("personal", today)
        advice = state["advice_by_plan"][plan["id"]]
        self.assertEqual(advice["title"], "考虑缩短训练")
        self.assertEqual(advice["tone"], "amber")
        self.assertEqual(advice["options"], ["keep", "shorten", "reschedule"])
        self.assertIn("精力偏低", advice["text"])
        self.assertIn("40 分钟", advice["text"])
        self.assertIn("60 分钟", advice["text"])
        self.assertIn("没有经确认的缩短版", advice["text"])
        self.assertTrue(any("今日可用：40 分钟" in item for item in advice["basis"]))
        self.assertFalse(any("恢复" in item and "分" in item for item in advice["basis"]))

        # Body discomfort always comes first and names no diagnosis.
        self.service.save_checkin("personal", {
            "date": today, "energy": "high", "discomfort": "present",
            "discomfort_parts": "右膝外侧", "available_minutes": 90,
        })
        advice = self.service.get_state("personal", today)["advice_by_plan"][plan["id"]]
        self.assertEqual(advice["title"], "先暂停，核对不适")
        self.assertEqual(advice["tone"], "danger")
        self.assertIn("右膝外侧", " ".join(advice["basis"]))
        self.assertIn("不判断病因", advice["text"])

        # A single low HRV value is shown as an observation; it never changes the advice.
        self.service.save_checkin("personal", {
            "date": today, "energy": "ok", "discomfort": "none", "available_minutes": 90,
        })
        conn = sqlite3.connect(self.service._path("personal"))
        try:
            conn.execute(
                "UPDATE checkins SET resting_hr=48, hrv_ms=22, hr_source='test-device', "
                "hrv_source='test-device', resting_hr_sampled_on=?, hrv_sampled_on=? WHERE date=?",
                (today, today, today),
            )
            conn.commit()
        finally:
            conn.close()
        state = self.service.get_state("personal", today)
        advice = state["advice_by_plan"][plan["id"]]
        self.assertEqual(advice["title"], "先看热身反馈")
        self.assertNotIn("HRV", " ".join(advice["basis"]))
        checkin = next(c for c in state["checkins"] if c["date"] == today)
        self.assertEqual(checkin["hrv_ms"], 22)
        self.assertEqual(checkin["hrv_source"], "test-device")
        self.assertEqual(checkin["hrv_sampled_on"], today)
        # Updating only self-report must preserve the device columns.
        saved = self.service.save_checkin("personal", {
            "date": today, "energy": "high", "discomfort": "none",
        })
        self.assertEqual(saved["hrv_ms"], 22)
        self.assertEqual(saved["resting_hr"], 48)
        self.assertEqual(saved["hrv_source"], "test-device")

    def test_review_example_appears_only_with_two_supported_evening_time_records(self):
        today = self.service.get_state("personal")["today"]
        day1 = self.service.save_plan("personal", {"plan": plan_payload(
            title="晚课一", date=today, ptype="strength", minutes=50, time="18:30")})
        day2 = self.service.save_plan("personal", {"plan": plan_payload(
            title="晚课二", date=today, ptype="run", minutes=40, time="19:00")})
        self.service.save_activity("personal", {
            "plan_id": day1["id"], "date": today, "status": "partial", "minutes": 30,
            "reason": "time", "notes": "临时加班",
        })
        week = self.service.get_state("personal", today)["week"]
        self.assertEqual(week["review"]["rule"], "mixed_reasons")
        self.assertNotIn("移到周末", week["review"]["title"])
        self.service.save_activity("personal", {
            "plan_id": day2["id"], "date": today, "status": "cancelled", "minutes": 0,
            "reason": "time", "notes": "临时加班",
        })
        week = self.service.get_state("personal", today)["week"]
        review = week["review"]
        self.assertEqual(review["rule"], "move_suggestion")
        self.assertIn("2 堂晚课", review["text"])
        self.assertIn("移到周末", review["title"])
        self.assertEqual(len(review["evidence"]), 2)
        # A suggestion is not an automatic schedule change.
        self.assertEqual([p["date"] for p in self.service.get_state("personal")["plans"]],
                         [today, today])

    # ------------------------------------------------------------- validation
    def test_structured_plan_and_activity_validation(self):
        today = self.service.get_state("personal")["today"]
        invalid = plan_payload(title="错误", date=today)
        invalid["blocks"][0]["minutes"] = 30
        invalid["blocks"][1]["minutes"] = 30
        with self.assertRaises(ValidationError):
            self.service.save_plan("personal", {"plan": invalid})
        bad_exercise = plan_payload(title="错误动作", date=today, exercises=[{
            "name": "深蹲", "sets": True, "reps": 10, "kg": None, "rir": 2, "rest_sec": 90,
        }])
        with self.assertRaises(ValidationError):
            self.service.save_plan("personal", {"plan": bad_exercise})
        plan = self.service.save_plan("personal", {"plan": plan_payload(
            title="轻重训练", date=today, ptype="strength", minutes=30,
            exercises=[exercise(kg=None)])})
        self.assertEqual(plan["blocks"][1]["exercises"][0]["kg"], None)
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": plan["id"], "date": today, "status": "completed", "minutes": 30,
                "rpe": 5.3,
            })
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": plan["id"], "date": today, "status": "partial", "minutes": 0,
            })
        with self.assertRaises(ValidationError):
            self.service.save_activity("personal", {
                "plan_id": None, "date": today, "status": "completed", "minutes": 15,
            })
        # Unknown weight is preserved as null in the exported plan; nothing is inferred.
        exported = self.service.export_bundle("personal")
        saved_plan = next(p for p in exported["plans"] if p["id"] == plan["id"])
        self.assertIsNone(saved_plan["blocks"][1]["exercises"][0]["kg"])

    # ------------------------------------------------------------ import/export
    def _seed_personal(self):
        today = self.service.get_state("personal")["today"]
        self.service.save_profile("personal", {"goal": "恢复与力量", "phase": "基础期 · 第 1 周",
                                               "venues": "社区健身房", "equipment": "哑铃"})
        plan = self.service.save_plan("personal", {"plan": plan_payload(
            title="结构化力量", date=today, ptype="strength", minutes=30, time="18:30",
            exercises=[exercise("哑铃卧推", 3, 10, None, 2, 90),
                       exercise("单臂划船", 3, 8, 12.0, 1, 60)])})
        self.service.save_plan("personal", {"plan": plan_payload(
            title="提前排的未来课", date=add_days(today, 2), ptype="run", minutes=35, time="07:20")})
        self.service.move_plan("personal", {"plan_id": plan["id"], "new_date": today,
                                            "new_time": "19:00", "reason": "工作日改到晚上"})
        self.service.save_activity("personal", {
            "plan_id": plan["id"], "date": today, "status": "partial", "minutes": 22,
            "rpe": 6, "warm_feedback": "just_right", "reason": "time", "notes": "只练了推",
            "exercises": [{"name": "哑铃卧推", "planned_sets": 3, "actual_sets": 2,
                           "planned_reps": 10, "actual_reps": 10, "planned_kg": None,
                           "actual_kg": None, "load_mode": "total", "rir": 2, "rest_sec": 90}],
        })
        self.service.save_checkin("personal", {
            "date": today, "sleep_hours": 6.5, "energy": "low", "stress": "medium",
            "discomfort": "none", "available_minutes": 25, "fatigue_note": "加班",
        })
        return today, plan

    def test_export_restore_blank_duplicate_and_conflict(self):
        today, plan = self._seed_personal()
        expected_week = self.service.get_state("personal", today)["week"]
        exported = self.service.export_bundle("personal")
        self.assertEqual(exported["schema_version"], 1)
        self.assertEqual(exported["kind"], "endurance-board-backup")
        self.assertEqual(len(exported["plans"]), 3)  # two plan ids, plus the moved revision
        self.assertEqual(len(exported["activities"]), 1)
        self.assertEqual(len(exported["checkins"]), 1)
        self.assertEqual(exported["plans"][1]["blocks"][1]["exercises"][0]["kg"], None)
        serialized = json.dumps(exported, ensure_ascii=False)
        self.assertNotIn(str(self.tmp), serialized)
        self.assertNotIn("duration_ms", serialized)

        blank_dir = self.tmp / "restored"
        restored = EnduranceService(blank_dir)
        preview = restored.preview_import("personal", copy.deepcopy(exported), "backup.json")
        self.assertEqual(preview["summary"]["conflict"], 0)
        self.assertTrue(preview["can_confirm"])
        self.assertGreaterEqual(preview["summary"]["new"], 5)
        result = restored.confirm_import("personal", preview["preview_id"])
        self.assertGreater(result["applied"], 0)
        self.assertTrue((blank_dir / "backups" / result["snapshot"]).exists())
        self.assertEqual(restored.diagnostic_counts("personal"),
                         self.service.diagnostic_counts("personal"))
        restored_export = restored.export_bundle("personal")
        a = copy.deepcopy(exported)
        b = copy.deepcopy(restored_export)
        a.pop("exported_at")
        b.pop("exported_at")
        self.assertEqual(a, b)
        week = restored.get_state("personal", today)["week"]
        self.assertEqual(week, expected_week)

        before = restored.diagnostic_counts("personal")
        duplicate = restored.preview_import("personal", copy.deepcopy(exported), "backup.json")
        self.assertEqual(duplicate["summary"]["new"], 0)
        self.assertEqual(duplicate["summary"]["modified"], 0)
        self.assertEqual(duplicate["summary"]["conflict"], 0)
        self.assertFalse(duplicate["can_confirm"])
        again = restored.confirm_import("personal", duplicate["preview_id"])
        self.assertEqual(again["applied"], 0)
        self.assertEqual(restored.diagnostic_counts("personal"), before)

        conflicted = copy.deepcopy(exported)
        conflicted["plans"][0]["title"] = "被偷偷改掉的同名版本"
        conflict_preview = restored.preview_import("personal", conflicted, "conflict.json")
        self.assertGreaterEqual(conflict_preview["summary"]["conflict"], 1)
        self.assertFalse(conflict_preview["can_confirm"])
        with self.assertRaises(ConflictError) as caught:
            restored.confirm_import("personal", conflict_preview["preview_id"])
        self.assertEqual(caught.exception.code, "import_conflicts")
        self.assertEqual(restored.diagnostic_counts("personal"), before)

    def test_import_transaction_rolls_back_and_leaves_a_snapshot(self):
        self._seed_personal()
        exported = self.service.export_bundle("personal")
        today = self.service.get_state("personal")["today"]
        exported["plans"].append({
            "id": "plan-boom", "revision": 1, "date": today, "time": "20:00", "type": "run",
            "title": "将触发回滚的课", "purpose": "", "minutes": 20, "change_reason": "rollback test",
            "blocks": [],
        })
        exported["activities"].append({
            "id": "boom-activity", "plan_id": "plan-boom", "plan_revision": 1, "date": today,
            "started_at": None, "status": "completed", "minutes": 20, "source": "manual",
            "external_id": None, "training_type": "run", "distance_km": 2.0, "rpe": 4,
            "warm_feedback": None, "reason": None, "notes": "must roll back", "exercises": [],
        })
        before = self.service.diagnostic_counts("personal")
        exported_before = self.service.export_bundle("personal")
        conn = sqlite3.connect(self.service._path("personal"))
        try:
            conn.execute(
                "CREATE TRIGGER fail_import_boom BEFORE INSERT ON activities "
                "WHEN NEW.id = 'boom-activity' BEGIN SELECT RAISE(ABORT, 'forced rollback'); END"
            )
            conn.commit()
        finally:
            conn.close()
        preview = self.service.preview_import("personal", exported, "rollback.json")
        self.assertEqual(preview["summary"]["conflict"], 0)
        self.assertTrue(preview["can_confirm"])
        with self.assertRaises(sqlite3.DatabaseError):
            self.service.confirm_import("personal", preview["preview_id"])
        self.assertEqual(self.service.diagnostic_counts("personal"), before)
        after_export = self.service.export_bundle("personal")
        self.assertNotIn("plan-boom", [p["id"] for p in after_export["plans"]])
        self.assertNotIn("boom-activity", [a["id"] for a in after_export["activities"]])
        logs = self.service.list_snapshots("personal")
        self.assertTrue(any(item["reason"] == "pre-import" for item in logs))
        # The earlier state is intact apart from the auto snapshot's existence.
        self.assertEqual(after_export["plans"], exported_before["plans"])
        self.assertEqual(after_export["activities"], exported_before["activities"])

    def test_reset_requires_phrase_keeps_snapshot_and_restores_from_export(self):
        exported_backup = self.service.export_bundle("personal")
        self._seed_personal()
        self.service.save_profile("demo", {"goal": "演示改动", "phase": "演示阶段"})
        exported = self.service.export_bundle("personal")
        old_ids = {p["id"] for p in exported["plans"]}
        with self.assertRaises(ValidationError):
            self.service.reset_mode("personal", "删除")
        self.assertEqual(self.service.diagnostic_counts("personal")["plans"], 3)
        result = self.service.reset_mode("personal", "删除个人记录")
        self.assertTrue((self.tmp / "backups" / result["snapshot"]).exists())
        state = self.service.get_state("personal")
        self.assertEqual(state["plans"], [])
        self.assertEqual(state["activities"], [])
        self.assertEqual(state["checkins"], [])
        self.assertEqual(state["profile"]["goal"], "设置你的训练目标")
        self.assertEqual(self.service.get_state("demo")["profile"]["goal"], "演示改动")

        preview = self.service.preview_import("personal", exported, "before-delete.json")
        self.assertEqual(preview["summary"]["conflict"], 0)
        self.service.confirm_import("personal", preview["preview_id"])
        state = self.service.get_state("personal")
        self.assertEqual({p["id"] for p in state["plans"]}, old_ids)
        self.assertEqual(len(state["plans"]), 2)
        self.assertEqual(len(state["activities"]), 1)
        self.assertEqual(state["profile"]["goal"], "恢复与力量")

        # Demo reset returns the deterministic five-session sample without touching personal.
        before_personal = self.service.export_bundle("personal")
        demo_reset = self.service.reset_mode("demo", "重置演示")
        self.assertTrue((self.tmp / "backups" / demo_reset["snapshot"]).exists())
        self.assertEqual(self.service.get_state("demo")["profile"]["goal"], "增肌为主，保持跑步能力")
        after_personal = self.service.export_bundle("personal")
        # Export time is intentionally regenerated; compare record content only.
        for bundle in (after_personal, before_personal):
            bundle.pop("exported_at")
        self.assertEqual(after_personal, before_personal)
        with self.assertRaises(ValidationError):
            self.service.reset_mode("demo", "删除个人记录")

    def test_legacy_migration_preserves_text_and_respects_its_original_space(self):
        legacy = {
            "version": 1, "mode": "demo", "goal": "旧版增肌目标", "phase": "旧版基础期",
            "p": {
                "2026-10-12": {
                    "name": "旧版上肢", "type": "力量", "min": 50, "time": "18:30",
                    "aim": "保留原始训练目的", "prep": "肩背活动 5 分钟。",
                    "work": "哑铃卧推 3 组 × 10 次，重量以保留 2 次余力为准。",
                    "end": "慢走放松。",
                },
                "2026-10-13": {"name": "休息", "type": "休息", "min": 0, "time": "",
                               "aim": "", "prep": "", "work": "", "end": ""},
            },
            "log": {
                "2026-10-12": {"state": "部分完成", "min": 32, "rpe": 6, "warm": "刚好",
                               "note": "临时加班，臀桥只做了 1 组。", "km": None},
            },
            "well": {
                "2026-10-12": {"hours": 7, "energy": "一般", "pain": "无不适",
                               "hrv": "接近平时", "fatigue": "腿部略酸"},
            },
        }
        with self.assertRaises(AppError) as caught:
            self.service.preview_import("personal", legacy, "prototype-demo.json")
        self.assertEqual(caught.exception.code, "legacy_mode_mismatch")

        preview = self.service.preview_import("demo", legacy, "prototype-demo.json")
        self.assertEqual(preview["kind"], "legacy")
        self.assertEqual(preview["summary"]["conflict"], 0)
        self.assertGreater(preview["summary"]["new"] + preview["summary"]["modified"], 0)
        result = self.service.confirm_import("demo", preview["preview_id"])
        self.assertGreater(result["applied"], 0)
        state = self.service.get_state("demo", "2026-10-16")
        migrated = next(p for p in state["plans"] if p["id"] == "legacy-2026-10-12")
        self.assertEqual(migrated["title"], "旧版上肢")
        self.assertEqual(migrated["purpose"], "保留原始训练目的")
        self.assertEqual(migrated["minutes"], 50)
        main = next(b for b in migrated["blocks"] if b["part"] == "main")
        self.assertIn("哑铃卧推 3 组 × 10 次", main["notes"])
        self.assertEqual(main["exercises"], [])
        self.assertTrue(all(block["minutes"] is None for block in migrated["blocks"]))
        self.assertTrue(any("肩背活动" in b["notes"] for b in migrated["blocks"]))

        activity = next(a for a in state["activities"] if a["id"] == "legacy-2026-10-12-log")
        self.assertEqual(activity["status"], "partial")
        self.assertEqual(activity["minutes"], 32)
        self.assertEqual(activity["source"], "legacy")
        self.assertEqual(activity["notes"], "临时加班，臀桥只做了 1 组。")
        self.assertEqual(activity["exercises"], [])
        checkin = next(c for c in state["checkins"] if c["date"] == "2026-10-12")
        self.assertEqual(checkin["sleep_hours"], 7)
        self.assertEqual(checkin["hrv_ms"], None)
        self.assertEqual(checkin["hrv_note"], "接近平时")
        self.assertEqual(checkin["hrv_source"], "legacy-self-report")
        self.assertEqual(checkin["hrv_sampled_on"], "2026-10-12")
        self.assertEqual(state["profile"]["goal"], "旧版增肌目标")
        self.assertEqual(state["profile"]["phase"], "旧版基础期")
        # The migrated rest day is still rest and contributes no plan denominator.
        rest = next(p for p in state["plans"] if p["id"] == "legacy-2026-10-13")
        self.assertEqual(rest["type"], "rest")
        self.assertIn("legacy-prototype", [s["id"] for s in state["sources"]])

        legacy_mine = dict(legacy, mode="mine")
        personal_preview = self.service.preview_import("personal", legacy_mine, "prototype-mine.json")
        self.assertEqual(personal_preview["kind"], "legacy")
        self.service.confirm_import("personal", personal_preview["preview_id"])
        personal = self.service.get_state("personal", "2026-10-12")
        self.assertTrue(any(p["id"] == "legacy-2026-10-12" for p in personal["plans"]))
        self.assertTrue(any(a["id"] == "legacy-2026-10-12-log" for a in personal["activities"]))

    def test_records_survive_service_restart(self):
        today = self.service.get_state("personal")["today"]
        plan = self.service.save_plan("personal", {"plan": plan_payload(
            title="重启后仍在", date=today, ptype="run", time="06:30")})
        self.service.save_activity("personal", {
            "plan_id": plan["id"], "date": today, "status": "completed", "minutes": 28,
        })
        self.service.save_checkin("personal", {"date": today, "energy": "ok",
                                                "discomfort": "none", "sleep_hours": 8})
        restarted = EnduranceService(self.tmp)
        state = restarted.get_state("personal", today)
        self.assertEqual([p["title"] for p in state["plans"]], ["重启后仍在"])
        self.assertEqual(state["week"]["actual_minutes"], 28)
        self.assertEqual(state["week"]["completed_count"], 1)
        self.assertEqual(state["checkins"][0]["sleep_hours"], 8)
        self.assertEqual(restarted.get_state("demo", "2026-10-16")["week"]["planned_count"], 5)

    def test_real_prototype_demo_export_migrates_into_demo_only(self):
        sample_path = Path(__file__).resolve().parents[1] / "samples" / "prototype-demo-legacy.json"
        legacy = json.loads(sample_path.read_text(encoding="utf-8"))
        self.assertEqual(legacy["version"], 1)
        self.assertEqual(legacy["mode"], "demo")
        self.assertEqual(len(legacy["p"]), 28)
        self.assertEqual(len(legacy["log"]), 18)
        with self.assertRaises(AppError) as caught:
            self.service.preview_import("personal", legacy, sample_path.name)
        self.assertEqual(caught.exception.code, "legacy_mode_mismatch")
        preview = self.service.preview_import("demo", legacy, sample_path.name)
        self.assertEqual(preview["kind"], "legacy")
        self.assertEqual(preview["summary"]["conflict"], 0)
        self.assertTrue(preview["can_confirm"])
        result = self.service.confirm_import("demo", preview["preview_id"])
        self.assertGreater(result["applied"], 40)
        state = self.service.get_state("demo", "2026-10-16")
        self.assertEqual(sum(1 for p in state["plans"] if p["id"].startswith("legacy-")), 28)
        legacy_activities = [a for a in state["activities"] if a["source"] == "legacy"]
        self.assertEqual(len(legacy_activities), 18)
        # Old prototype text is kept verbatim; no structured exercise was guessed.
        original = next(iter(legacy["p"].values()))
        migrated = next(p for p in state["plans"] if p["id"].startswith("legacy-"))
        self.assertTrue(all(ex == [] for block in migrated["blocks"] for ex in block["exercises"]))
        self.assertTrue(any("肩背活动" in block["notes"] or "热身" in block["notes"]
                            for block in migrated["blocks"]))
        # The demo today's self-report in the old prototype did not include stress/available minutes.
        migrated_checkin = next(c for c in state["checkins"] if c["date"] == "2026-10-16")
        self.assertIn(migrated_checkin["hrv_source"], (None, "legacy-self-report"))
        self.assertEqual(migrated_checkin["energy"], "ok")


if __name__ == "__main__":
    unittest.main(verbosity=2)
