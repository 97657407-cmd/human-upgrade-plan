"""Business logic: local records, statistics, advice, import/export and backups."""

from __future__ import annotations

import json
import hashlib
import time
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import __version__
from .db import connect, initialize, insert_audit, _seed_demo, _seed_personal
from .errors import AppError, ConflictError, NotFoundError, ValidationError
from .validation import (
    ACTIVITY_STATUSES,
    CST,
    DISCOMFORT,
    ENERGY,
    EXPORT_KIND,
    SUMMARY_KIND,
    normalize_summary_request,
    PARTS,
    PLAN_TYPES,
    REASONS,
    SCHEMA_VERSION,
    SOURCE_CONFLICTS,
    SOURCE_KINDS,
    STRESS,
    add_days,
    canonical_activity,
    canonical_checkin,
    canonical_plan,
    canonical_source,
    detect_and_validate_import,
    local_date,
    local_started_at,
    monday_of,
    normalize_activity,
    normalize_checkin,
    normalize_exchange_bundle,
    normalize_plan,
    normalize_profile,
    normalize_source,
    now_iso,
    project_for_exchange,
)

DEMO_TODAY = "2026-10-16"
DEMO_STAMP = "2026-10-16T08:00:00+08:00"
STATUS_LABELS = {
    "completed": "已完成",
    "partial": "部分完成",
    "cancelled": "取消",
    "pending": "待训练",
    "scheduled": "计划中",
    "unconfirmed": "未确认",
    "rest": "休息日",
}
REVIEW_REASON_LABELS = {"time": "时间不够", "body": "身体不适", "venue": "场地受限",
                        "schedule": "计划调整", "other": "其他"}


class EnduranceService:
    MODES = ("personal", "demo")

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.personal_dir = self.data_dir / "personal"
        self.demo_dir = self.data_dir / "demo"
        self.backups_dir = self.data_dir / "backups"
        for directory in (self.personal_dir, self.demo_dir, self.backups_dir):
            directory.mkdir(parents=True, exist_ok=True)
        self._paths = {
            "personal": self.personal_dir / "endurance.db",
            "demo": self.demo_dir / "demo.db",
        }
        initialize(self._paths["personal"], demo=False)
        initialize(self._paths["demo"], demo=True)
        self._preview_lock = threading.Lock()
        self._previews = {}
        # Discard transient previews persisted by v1.0, never training records.
        for mode in self.MODES:
            with self._conn(mode) as conn:
                conn.execute("DELETE FROM import_previews")

    # ------------------------------------------------------------------ basic
    def _check_mode(self, mode):
        if mode not in self.MODES:
            raise ValidationError("mode 只能是 personal 或 demo")
        return mode

    def _path(self, mode):
        return self._paths[self._check_mode(mode)]

    @contextmanager
    def _conn(self, mode):
        conn = connect(self._path(mode))
        try:
            yield conn
        finally:
            conn.close()

    def _profile_row(self, conn):
        row = conn.execute("SELECT * FROM profile WHERE id = 1").fetchone()
        if row is None:
            raise AppError("本地个人设置缺失，请重置当前空间后重试。", status=500, code="profile_missing")
        return row

    def _timezone(self, conn):
        return self._profile_row(conn)["timezone"] or "Asia/Shanghai"

    def today(self, mode, conn=None):
        self._check_mode(mode)
        if mode == "demo":
            return DEMO_TODAY
        if conn is not None:
            return local_date(self._timezone(conn))
        with self._conn(mode) as own:
            return local_date(self._timezone(own))

    def _touch_manual(self, conn, mode, day=None):
        now = now_iso()
        row = conn.execute(
            """SELECT id, covers_through FROM sources WHERE kind = 'manual'
               ORDER BY CASE id WHEN 'manual' THEN 0 WHEN 'manual-demo' THEN 0 ELSE 1 END, id
               LIMIT 1"""
        ).fetchone()
        if row is not None:
            covers = row["covers_through"]
            if day and (not covers or day > covers):
                covers = day
            conn.execute(
                "UPDATE sources SET last_success_at = ?, covers_through = ?, updated_at = ? WHERE id = ?",
                (now, covers, now, row["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO sources(id, kind, label, last_success_at, covers_through, missing_fields,
                                       conflict_status, notes, updated_at)
                   VALUES(?, 'manual', '手动填写', ?, ?, '未连接手表；心率与 HRV 为空时保持未知。',
                          'ok', '看板直接保存的本地记录。', ?)""",
                ("manual-demo" if mode == "demo" else "manual", now, day, now),
            )

    # --------------------------------------------------------------- row -> DTO
    def _plan_blocks(self, conn, plan_id, revision):
        blocks = []
        block_rows = conn.execute(
            """SELECT id, part, minutes, notes, sort_order FROM plan_blocks
               WHERE plan_id = ? AND plan_revision = ? ORDER BY sort_order, id""",
            (plan_id, revision),
        ).fetchall()
        for block_row in block_rows:
            exercises = []
            for ex in conn.execute(
                """SELECT name, sets, reps, kg, load_mode, rir, rest_sec, notes, sort_order
                   FROM plan_exercises WHERE block_id = ? ORDER BY sort_order, id""",
                (block_row["id"],),
            ).fetchall():
                exercises.append({
                    "name": ex["name"], "sets": ex["sets"], "reps": ex["reps"], "kg": ex["kg"],
                    "load_mode": ex["load_mode"], "rir": ex["rir"], "rest_sec": ex["rest_sec"],
                    "notes": ex["notes"],
                })
            blocks.append({
                "part": block_row["part"], "minutes": block_row["minutes"],
                "notes": block_row["notes"], "sort_order": block_row["sort_order"],
                "exercises": exercises,
            })
        return blocks

    def _plan_dto(self, conn, row, *, include_history=False):
        plan = {
            "id": row["id"], "revision": row["revision"], "date": row["date"], "time": row["time"],
            "type": row["type"], "title": row["title"], "purpose": row["purpose"],
            "minutes": row["minutes"], "change_reason": row["change_reason"],
            "blocks": self._plan_blocks(conn, row["id"], row["revision"]),
        }
        if include_history:
            plan["history"] = [
                {"revision": item["revision"], "date": item["date"], "time": item["time"],
                 "change_reason": item["change_reason"], "updated_at": item["updated_at"]}
                for item in conn.execute(
                    """SELECT revision, date, time, change_reason, updated_at FROM plans
                       WHERE id = ? ORDER BY revision""",
                    (row["id"],),
                ).fetchall()
            ]
        return plan

    def _plans_from_conn(self, conn, *, current_only=True, start=None, end=None,
                         include_history=False):
        params = []
        if current_only:
            sql = """SELECT p.* FROM plans p
                     JOIN (SELECT id, MAX(revision) AS revision FROM plans GROUP BY id) latest
                       ON p.id = latest.id AND p.revision = latest.revision"""
        else:
            sql = "SELECT p.* FROM plans p"
        clauses = []
        if start is not None:
            clauses.append("p.date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("p.date <= ?")
            params.append(end)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY p.date, COALESCE(p.time, '99:99'), p.id, p.revision"
        return [self._plan_dto(conn, row, include_history=include_history)
                for row in conn.execute(sql, params).fetchall()]

    def _get_current_plan_row(self, conn, plan_id):
        return conn.execute(
            "SELECT * FROM plans WHERE id = ? ORDER BY revision DESC LIMIT 1", (plan_id,)
        ).fetchone()

    def _current_plan_dto(self, conn, plan_id, *, include_history=True):
        row = self._get_current_plan_row(conn, plan_id)
        if row is None:
            raise NotFoundError("没有找到这堂课")
        return self._plan_dto(conn, row, include_history=include_history)

    def _activity_dto(self, conn, row, *, with_exercises=True):
        activity = {
            "id": row["id"], "plan_id": row["plan_id"], "plan_revision": row["plan_revision"],
            "date": row["date"], "started_at": row["started_at"], "status": row["status"],
            "minutes": row["minutes"], "source": row["source"], "external_id": row["external_id"],
            "training_type": row["training_type"], "distance_km": row["distance_km"], "rpe": row["rpe"],
            "warm_feedback": row["warm_feedback"], "reason": row["reason"], "notes": row["notes"],
        }
        if with_exercises:
            activity["exercises"] = [
                {key: item[key] for key in
                 ("name", "planned_sets", "actual_sets", "planned_reps", "actual_reps", "planned_kg",
                  "actual_kg", "load_mode", "rir", "rest_sec", "notes")}
                for item in conn.execute(
                    """SELECT name, planned_sets, actual_sets, planned_reps, actual_reps, planned_kg,
                              actual_kg, load_mode, rir, rest_sec, notes
                       FROM activity_exercises WHERE activity_id = ? ORDER BY sort_order, id""",
                    (row["id"],),
                ).fetchall()
            ]
        return activity

    def _activities_from_conn(self, conn, *, with_exercises=True, start=None, end=None):
        params = []
        sql = "SELECT * FROM activities"
        clauses = []
        if start is not None:
            clauses.append("date >= ?")
            params.append(start)
        if end is not None:
            clauses.append("date <= ?")
            params.append(end)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY date, id"
        return [self._activity_dto(conn, row, with_exercises=with_exercises)
                for row in conn.execute(sql, params).fetchall()]

    def _primary_activity_ids(self, conn):
        """One activity is primary for a planned session; later edits win."""
        primary = {}
        for row in conn.execute(
            "SELECT id, plan_id FROM activities WHERE plan_id IS NOT NULL "
            "ORDER BY updated_at ASC, id ASC"
        ).fetchall():
            primary[row["plan_id"]] = row["id"]
        return primary

    def _checkin_dto(self, row):
        return {key: row[key] for key in
                ("date", "sleep_hours", "energy", "stress", "discomfort", "discomfort_parts",
                 "fatigue_note", "available_minutes", "resting_hr", "hrv_ms", "hrv_note",
                 "hr_source", "hrv_source", "resting_hr_sampled_on", "hrv_sampled_on")}

    def _checkins_from_conn(self, conn):
        return [self._checkin_dto(row) for row in
                conn.execute("SELECT * FROM checkins ORDER BY date").fetchall()]

    def _sources_from_conn(self, conn):
        return [canonical_source(dict(row)) for row in
                conn.execute("SELECT * FROM sources ORDER BY id").fetchall()]

    # --------------------------------------------------------------- statistics
    def _effective_type(self, activity, latest_types):
        if activity.get("training_type"):
            return activity["training_type"]
        if activity.get("plan_id"):
            return latest_types.get(activity["plan_id"])
        return None

    def _review(self, week):
        sessions = week["sessions"]
        unconfirmed = [s for s in sessions if s["status"] == "unconfirmed"]
        affected = [s for s in sessions if s["status"] in ("partial", "cancelled")]
        time_affected = [s for s in affected if s.get("reason") in ("time", "schedule")]
        body_affected = [s for s in affected if s.get("reason") == "body"]
        if unconfirmed:
            evidence = [
                f"{s['date'][5:].replace('-', '/')} {s['title']}（计划 {s['minutes']} 分钟）"
                for s in unconfirmed
            ]
            return {
                "tone": "amber", "rule": "unconfirmed",
                "title": f"先补齐 {len(unconfirmed)} 堂未确认训练",
                "text": "未确认的训练没有计入实际时长，也不推算实际完成。先补录或查看这些课次，再决定下周是否调整。",
                "evidence": evidence, "plan_ids": [s["plan_id"] for s in unconfirmed],
                "note": "未确认记录不计入整周完成数或实际时长。",
            }
        if len(time_affected) >= 2:
            all_evening = all(s.get("time") and s["time"] >= "17:00" for s in time_affected)
            when = "晚课" if all_evening else "训练"
            evidence = [
                f"{s['date'][5:].replace('-', '/')} {s.get('time') or '时间待定'} {s['title']}："
                f"{STATUS_LABELS[s['status']]}，实际 {s['actual_minutes'] or 0} / 计划 {s['minutes']} 分钟"
                f"，{REVIEW_REASON_LABELS.get(s.get('reason'), '原因未填')}"
                for s in time_affected
            ]
            return {
                "tone": "amber", "rule": "move_suggestion",
                "title": f"下周要不要把其中一堂{when}移到周末？",
                "text": f"本周有 {len(time_affected)} 堂{when}因时间安排未完整完成。这个建议只来自已记录的实际变化；在你确认前，看板不会改课。",
                "evidence": evidence, "plan_ids": [s["plan_id"] for s in time_affected],
                "note": "需要你确认后，再在训练日历里调整时间或日期。",
            }
        if body_affected:
            evidence = [
                f"{s['date'][5:].replace('-', '/')} {s['title']}：{STATUS_LABELS[s['status']]}"
                for s in body_affected
            ]
            return {
                "tone": "amber", "rule": "body_caution",
                "title": "下周先核对身体限制，不自动加量",
                "text": f"本周有 {len(body_affected)} 堂训练因身体不适未完整完成。先核对症状、持续时间和可用时间，再决定替代安排；看板不作诊断，也不自动改课。",
                "evidence": evidence, "plan_ids": [s["plan_id"] for s in body_affected],
                "note": "身体不适记录优先于完成率数字。",
            }
        if affected:
            evidence = [
                f"{s['date'][5:].replace('-', '/')} {s['title']}：{STATUS_LABELS[s['status']]}"
                f"（{REVIEW_REASON_LABELS.get(s.get('reason'), '原因未填')}）"
                for s in affected
            ]
            return {
                "tone": "neutral", "rule": "mixed_reasons",
                "title": "先看备注，再决定改哪一堂",
                "text": f"本周有 {len(affected)} 堂训练未完整完成，原因各不相同。请点开课次备注核对，记录不足时不生成单一结论，也不自动改课。",
                "evidence": evidence, "plan_ids": [s["plan_id"] for s in affected],
                "note": "暂不建议自动调整计划。",
            }
        if week["planned_count"] == 0:
            return {
                "tone": "neutral", "rule": "no_plan",
                "title": "本周还没有有效计划课",
                "text": "计划休息和计划外加练都不进入完成率分母。可以安排下一周课表，或记录一次加练。",
                "evidence": [], "plan_ids": [], "note": "没有计划时，完成率显示为暂无。",
            }
        return {
            "tone": "green", "rule": "no_pattern",
            "title": "本周暂未发现需要自动调整的模式",
            "text": "继续按当前节奏执行，并记录实际时长、RPE 和身体感受。只有出现可核对的记录模式时，才提出下周调整建议。",
            "evidence": [],
            "plan_ids": [], "note": "没有充分记录支持时不建议自动改课。",
        }

    def _week_summary(self, conn, start, today):
        end = add_days(start, 6)
        plans = self._plans_from_conn(conn, current_only=True, start=start, end=end)
        all_activities = self._activities_from_conn(conn, with_exercises=False)
        primary_ids = self._primary_activity_ids(conn)
        by_id = {a["id"]: a for a in all_activities}
        by_plan = {plan_id: by_id[activity_id] for plan_id, activity_id in primary_ids.items()
                   if activity_id in by_id}
        latest_types = {
            row["id"]: row["type"]
            for row in conn.execute(
                """SELECT p.id, p.type FROM plans p
                   JOIN (SELECT id, MAX(revision) AS revision FROM plans GROUP BY id) latest
                     ON p.id = latest.id AND p.revision = latest.revision"""
            ).fetchall()
        }
        sessions = []
        for plan in plans:
            activity = by_plan.get(plan["id"])
            if activity is not None:
                status = activity["status"]
            elif plan["type"] == "rest":
                status = "rest"
            elif plan["date"] < today:
                status = "unconfirmed"
            elif plan["date"] == today:
                status = "pending"
            else:
                status = "scheduled"
            sessions.append({
                "plan_id": plan["id"], "date": plan["date"], "time": plan["time"],
                "title": plan["title"], "type": plan["type"], "minutes": plan["minutes"],
                "purpose": plan.get("purpose", ""), "status": status,
                "status_label": STATUS_LABELS[status],
                "activity_id": activity["id"] if activity else None,
                "actual_minutes": activity["minutes"] if activity else None,
                "actual_km": activity["distance_km"] if activity else None,
                "reason": activity["reason"] if activity else None,
            })
        planned = [s for s in sessions if s["type"] != "rest"]
        completed = [s for s in planned if s["status"] == "completed"]
        partial = [s for s in planned if s["status"] == "partial"]
        cancelled = [s for s in planned if s["status"] == "cancelled"]
        unconfirmed = [s for s in planned if s["status"] == "unconfirmed"]
        pending = [s for s in planned if s["status"] == "pending"]
        scheduled = [s for s in planned if s["status"] == "scheduled"]
        due = [s for s in planned if s["date"] < today or
               (s["date"] == today and s["activity_id"] is not None)]
        due_completed = [s for s in due if s["status"] == "completed"]
        active_activities = [a for a in all_activities
                             if start <= a["date"] <= end and a["status"] in ("completed", "partial")]
        actual_minutes = sum((a["minutes"] or 0) for a in active_activities)
        actual_km = sum((a["distance_km"] or 0) for a in active_activities
                        if a["distance_km"] is not None)
        km_values = [a["distance_km"] for a in active_activities if a["distance_km"] is not None]
        planned_minutes = sum(s["minutes"] for s in planned)
        planned_count = len(planned)
        week = {
            "start": start, "end": end, "is_current": start == monday_of(today),
            "planned_count": planned_count, "completed_count": len(completed),
            "partial_count": len(partial), "cancelled_count": len(cancelled),
            "unconfirmed_count": len(unconfirmed), "pending_count": len(pending),
            "scheduled_count": len(scheduled),
            "completion_pct": round(100 * len(completed) / planned_count) if planned_count else None,
            "due_total": len(due), "due_completed": len(due_completed),
            "planned_minutes": planned_minutes, "target_minutes": planned_minutes,
            "actual_minutes": actual_minutes, "actual_sessions": len(active_activities),
            "actual_km": round(actual_km, 2) if km_values else None,
            "strength_sessions": sum(1 for a in active_activities
                                     if self._effective_type(a, latest_types) == "strength"),
            "planned_strength_sessions": sum(1 for s in planned if s["type"] == "strength"),
            "extra_count": sum(1 for a in active_activities if a["plan_id"] is None),
            "has_actual": bool(active_activities),
            "deviation_minutes": actual_minutes - planned_minutes,
            "planned_count_nonrest": planned_count,
            "sessions": sessions,
        }
        week["review"] = self._review(week)
        return week

    def _bar_from_week(self, week):
        return {
            "start": week["start"], "end": week["end"],
            "target_minutes": week["planned_minutes"], "actual_minutes": week["actual_minutes"],
            "planned_count": week["planned_count"], "actual_sessions": week["actual_sessions"],
            "has_plan": week["planned_count"] > 0, "has_actual": week["has_actual"],
            "is_current": week["is_current"],
        }

    # ------------------------------------------------------------------ advice
    def _advice(self, plan, checkin, activity, today, day):
        if day > today:
            return {
                "tone": "neutral", "title": "计划待确认",
                "text": "到训练当天再记录睡眠、精力和身体感受。未来日期不做恢复或强度推断。",
                "basis": [], "options": [],
            }
        pain_from_checkin = bool(checkin and checkin.get("discomfort") == "present")
        pain_from_warmup = bool(activity and activity.get("warm_feedback") == "pain")
        if pain_from_checkin or pain_from_warmup:
            basis = []
            if pain_from_checkin:
                parts = checkin.get("discomfort_parts") or "未填写部位"
                basis.append(f"身体感受：有不适（{parts}）")
            if pain_from_warmup:
                basis.append("热身反馈：痛")
            if plan:
                basis.append(f"原计划：{plan['title']} · {plan['minutes']} 分钟")
            return {
                "tone": "danger", "title": "先暂停，核对不适",
                "text": "先暂停相关动作，记录不适部位、出现时间和变化并复核；看板不判断病因，也不替代医学评估。",
                "basis": basis, "options": [],
            }
        if activity is not None:
            status = activity["status"]
            title = f"已记录 · {STATUS_LABELS[status]}"
            if status == "cancelled":
                text = "这堂课已记录为取消，不计入实际训练量。"
                if activity.get("reason"):
                    text += f" 原因：{REVIEW_REASON_LABELS.get(activity['reason'], activity['reason'])}。"
                tone = "neutral"
            elif status == "partial":
                text = f"实际完成 {activity.get('minutes') or 0} 分钟，记录为部分完成。"
                if activity.get("reason"):
                    text += f" 原因：{REVIEW_REASON_LABELS.get(activity['reason'], activity['reason'])}。"
                if activity.get("notes"):
                    text += f" 备注：{activity['notes']}"
                tone = "amber"
            else:
                text = f"实际完成 {activity.get('minutes') or 0} 分钟。"
                if activity.get("distance_km") is not None:
                    text += f" 已记距离 {activity['distance_km']} 公里。"
                if activity.get("notes"):
                    text += f" 备注：{activity['notes']}"
                tone = "green"
            basis = [f"反馈：{STATUS_LABELS[status]}"]
            if activity.get("minutes") is not None:
                basis.append(f"实际分钟：{activity['minutes']}")
            if activity.get("rpe") is not None:
                basis.append(f"主观强度 RPE：{activity['rpe']}")
            return {"tone": tone, "title": title, "text": text, "basis": basis, "options": []}
        if checkin is None:
            return {
                "tone": "neutral", "title": "需要补充状态",
                "text": "还没有当天的身体反馈。缺少记录时不会自动判断你是否恢复，也不会生成恢复分数。",
                "basis": [], "options": ["add_checkin"] if day == today else [],
            }
        if plan is None:
            if checkin.get("energy") == "low":
                text = "今天暂无训练安排；你反馈精力偏低，可以优先恢复、补充能量或安排轻松活动。"
                tone = "amber"
            else:
                text = "今天暂无训练安排。可以添加一堂训练，或把这一天留作恢复。"
                tone = "neutral"
            return {
                "tone": tone, "title": "今天没有安排训练", "text": text,
                "basis": [f"精力：{ENERGY.get(checkin['energy'])}",
                          f"身体感受：{DISCOMFORT.get(checkin['discomfort'])}"],
                "options": [],
            }
        if plan["type"] == "rest":
            return {
                "tone": "green", "title": "留出恢复时间",
                "text": "今天计划休息，不计入训练完成率。可以散步或做不引起不适的轻松活动。",
                "basis": ["安排：计划休息"], "options": [],
            }
        basis = [f"原计划：{plan['title']} · {plan['minutes']} 分钟"]
        if checkin.get("sleep_hours") is not None:
            basis.append(f"睡眠：{checkin['sleep_hours']:g} 小时（自评）")
        basis.append(f"精力：{ENERGY.get(checkin['energy'])}")
        if checkin.get("available_minutes") is not None:
            basis.append(f"今日可用：{checkin['available_minutes']} 分钟")
        if checkin.get("stress"):
            basis.append(f"压力：{STRESS.get(checkin['stress'])}")
        if checkin.get("fatigue_note"):
            basis.append(f"备注：{checkin['fatigue_note']}")
        available = checkin.get("available_minutes")
        time_short = available is not None and available < plan["minutes"]
        low_energy = checkin.get("energy") == "low"
        if low_energy:
            text = "你反馈精力偏低。"
            if time_short:
                text += f"今天可用约 {available} 分钟，少于原计划的 {plan['minutes']} 分钟。"
            text += (f" 原计划为「{plan['title']}」。可先看热身反馈，再选择保留原计划、改期；"
                     "当前没有经确认的缩短版课表，需要时请训练助手提供替代安排。看板不会自动改课。")
            return {"tone": "amber", "title": "考虑缩短训练", "text": text, "basis": basis,
                    "options": ["keep", "shorten", "reschedule"]}
        if time_short:
            return {
                "tone": "amber", "title": "训练时间可能不够",
                "text": (f"今天可用约 {available} 分钟，少于原计划的 {plan['minutes']} 分钟（{plan['title']}）。"
                         "当前没有经确认的缩短版课表，可先保留原计划、改期，或请训练助手提供替代安排。看板不会自动改课。"),
                "basis": basis, "options": ["keep", "shorten", "reschedule"],
            }
        if checkin.get("fatigue_note"):
            text = f"你的备注：{checkin['fatigue_note']} 热身后再确认是否按原计划进行，并记录这次体感。"
        else:
            text = "热身后再决定是否按原计划进行，记录这次体感。"
        return {"tone": "neutral", "title": "先看热身反馈", "text": text,
                "basis": basis, "options": []}

    def _advice_for_plan(self, conn, plan, checkins_by_date, primary_activities, today):
        checkin = checkins_by_date.get(plan["date"])
        activity = primary_activities.get(plan["id"])
        return self._advice(plan, checkin, activity, today, plan["date"])

    # -------------------------------------------------------------- read state
    def get_state(self, mode="personal", selected_date=None):
        mode = self._check_mode(mode)
        with self._conn(mode) as conn:
            conn.execute("BEGIN")
            today = self.today(mode, conn)
            if selected_date is None:
                selected_date = today
            else:
                if not isinstance(selected_date, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", selected_date):
                    raise ValidationError("日期格式应为 YYYY-MM-DD")
                try:
                    from datetime import date as date_cls

                    date_cls.fromisoformat(selected_date)
                except ValueError as exc:
                    raise ValidationError("日期无效") from exc
            profile = project_for_exchange(self._profile_row(conn))
            plans = self._plans_from_conn(conn, current_only=True, include_history=True)
            activities = self._activities_from_conn(conn, with_exercises=True)
            checkins = self._checkins_from_conn(conn)
            sources = self._sources_from_conn(conn)
            checkins_by_date = {c["date"]: c for c in checkins}
            primary_ids = self._primary_activity_ids(conn)
            by_id = {a["id"]: a for a in activities}
            primary = {plan_id: by_id[a_id] for plan_id, a_id in primary_ids.items() if a_id in by_id}
            monday = monday_of(selected_date)
            week = self._week_summary(conn, monday, today)
            four_weeks = [self._bar_from_week(self._week_summary(conn, add_days(monday, -7 * n), today))
                          for n in range(3, -1, -1)]
            advice_by_plan = {
                plan["id"]: self._advice_for_plan(conn, plan, checkins_by_date, primary, today)
                for plan in plans
            }
            day_plans = [p for p in plans if p["date"] == selected_date and p["type"] != "rest"]
            if day_plans:
                day_advice = advice_by_plan[day_plans[0]["id"]]
            else:
                day_advice = self._advice(None, checkins_by_date.get(selected_date),
                                          None, today, selected_date)
            return {
                "app_version": __version__, "mode": mode, "today": today,
                "selected_date": selected_date, "timezone": profile["timezone"],
                "profile": profile, "plans": plans, "activities": activities,
                "checkins": checkins, "sources": sources, "week": week, "four_weeks": four_weeks,
                "advice_by_plan": advice_by_plan, "day_advice": day_advice,
                "snapshots": self.list_snapshots(mode),
            }

    # ------------------------------------------------------------- write paths
    def save_profile(self, mode, payload):
        mode = self._check_mode(mode)
        if not isinstance(payload, dict):
            raise ValidationError("请求内容格式无效")
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = self._profile_row(conn)
            merged = project_for_exchange(existing)
            for key in ("goal", "phase", "venues", "equipment", "availability", "limitations"):
                if key in payload:
                    merged[key] = payload[key]
            profile = normalize_profile(merged, require_uid=True)
            stamp = now_iso()
            try:
                conn.execute(
                    """UPDATE profile SET goal=?, phase=?, timezone=?, venues=?, equipment=?,
                                          availability=?, limitations=?, updated_at=? WHERE id=1""",
                    (profile["goal"], profile["phase"], profile["timezone"], profile["venues"],
                     profile["equipment"], profile["availability"], profile["limitations"], stamp),
                )
                insert_audit(conn, "profile_saved", "profile", "1", "")
                self._touch_manual(conn, mode)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            return project_for_exchange(self._profile_row(conn))

    def _insert_plan(self, conn, plan, *, stamp=None):
        stamp = stamp or now_iso()
        conn.execute(
            """INSERT INTO plans(id, revision, date, time, type, title, purpose, minutes, change_reason,
                                 created_at, updated_at)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (plan["id"], plan["revision"], plan["date"], plan["time"], plan["type"], plan["title"],
             plan["purpose"], plan["minutes"], plan.get("change_reason", ""), stamp, stamp),
        )
        for block in plan.get("blocks", []):
            cur = conn.execute(
                """INSERT INTO plan_blocks(plan_id, plan_revision, part, minutes, notes, sort_order)
                   VALUES(?, ?, ?, ?, ?, ?)""",
                (plan["id"], plan["revision"], block["part"], block.get("minutes"),
                 block.get("notes", ""), block.get("sort_order", 0)),
            )
            for index, ex in enumerate(block.get("exercises", [])):
                conn.execute(
                    """INSERT INTO plan_exercises(block_id, name, sets, reps, kg, load_mode, rir,
                                                  rest_sec, notes, sort_order)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (cur.lastrowid, ex["name"], ex.get("sets"), ex.get("reps"), ex.get("kg"),
                     ex.get("load_mode", "total"), ex.get("rir"), ex.get("rest_sec"),
                     ex.get("notes", ""), index),
                )

    def save_plan(self, mode, payload):
        mode = self._check_mode(mode)
        if not isinstance(payload, dict):
            raise ValidationError("请求内容格式无效")
        raw = payload.get("plan") if isinstance(payload.get("plan"), dict) else payload
        raw = dict(raw)
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            today = self.today(mode, conn)
            supplied_id = raw.get("id") or None
            existing = None
            if supplied_id:
                existing = self._get_current_plan_row(conn, supplied_id)
                if existing is None:
                    raise NotFoundError("没有找到要编辑的课次")
                linked = conn.execute("SELECT id FROM activities WHERE plan_id = ? LIMIT 1",
                                      (supplied_id,)).fetchone()
                if linked is not None:
                    raise ConflictError("已记录反馈的课表保留原计划；可编辑反馈，或另建一堂新课。",
                                        code="plan_has_feedback")
                raw["id"] = supplied_id
                raw["revision"] = existing["revision"] + 1
                raw["change_reason"] = raw.get("change_reason") or "手动编辑课表"
            else:
                raw["id"] = "plan-" + uuid.uuid4().hex[:12]
                raw["revision"] = 1
                raw["change_reason"] = raw.get("change_reason") or "创建计划"
                # Creating a plan in the past would silently manufacture missed sessions.
                if isinstance(raw.get("date"), str) and raw["date"] < today:
                    raise ValidationError("过去的日期不能新建计划；请用『记录加练』补录实际训练。")
            plan = normalize_plan(raw, require_identity=True)
            stamp = now_iso()
            try:
                self._insert_plan(conn, plan, stamp=stamp)
                insert_audit(conn, "plan_saved", "plan", plan["id"],
                             f"revision={plan['revision']}; date={plan['date']}")
                self._touch_manual(conn, mode, plan["date"] if plan["date"] <= today else None)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            return self._current_plan_dto(conn, plan["id"])

    def move_plan(self, mode, payload):
        mode = self._check_mode(mode)
        if not isinstance(payload, dict):
            raise ValidationError("请求内容格式无效")
        plan_id = payload.get("plan_id")
        if not isinstance(plan_id, str) or not plan_id:
            raise ValidationError("缺少要调整的课次")
        new_date = payload.get("new_date")
        reason = payload.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValidationError("调课必须填写原因")
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = self._get_current_plan_row(conn, plan_id)
            if row is None:
                raise NotFoundError("没有找到要调整的课次")
            old = self._plan_dto(conn, row)
            if old["type"] == "rest":
                raise ValidationError("休息日不需要调课；可以编辑当天安排或另建训练。")
            linked = conn.execute("SELECT id FROM activities WHERE plan_id = ? LIMIT 1",
                                  (plan_id,)).fetchone()
            if linked is not None:
                raise ConflictError("已记录反馈的课次没有调课；请保留原计划，或另建一堂新课。",
                                    code="plan_has_feedback")
            new_time = payload["new_time"] if "new_time" in payload else old["time"]
            if new_time == "":
                new_time = None
            if new_date == old["date"] and new_time == old["time"]:
                raise ValidationError("日期和时间没有变化，无需调课。")
            raw = {
                "id": plan_id, "revision": row["revision"] + 1, "date": new_date, "time": new_time,
                "type": old["type"], "title": old["title"], "purpose": old["purpose"],
                "minutes": old["minutes"], "change_reason": reason.strip(), "blocks": old["blocks"],
            }
            plan = normalize_plan(raw, require_identity=True)
            stamp = now_iso()
            try:
                import copy

                old_blocks = copy.deepcopy(plan["blocks"])
                for index, block in enumerate(old_blocks):
                    block["sort_order"] = index
                    for ex in block.get("exercises", []):
                        ex.setdefault("notes", "")
                plan["blocks"] = old_blocks
                self._insert_plan(conn, plan, stamp=stamp)
                insert_audit(conn, "plan_moved", "plan", plan_id,
                             f"{old['date']} {old['time'] or ''} -> {plan['date']} {plan['time'] or ''}; {reason.strip()[:200]}")
                self._touch_manual(conn, mode)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            return self._current_plan_dto(conn, plan_id)

    def save_activity(self, mode, payload):
        mode = self._check_mode(mode)
        if not isinstance(payload, dict):
            raise ValidationError("请求内容格式无效")
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            today = self.today(mode, conn)
            tz = self._timezone(conn)
            plan_id = payload.get("plan_id") or None
            raw_id = payload.get("id") or None
            existing = None
            plan_row = None
            plan = None
            if plan_id:
                plan_row = self._get_current_plan_row(conn, str(plan_id))
                if plan_row is None:
                    raise NotFoundError("没有找到要反馈的计划课次")
                plan = self._plan_dto(conn, plan_row)
                if plan["type"] == "rest":
                    raise ValidationError("计划休息不需要填写训练反馈")
                if plan["date"] > today:
                    raise ValidationError("还不能为未来日期的计划填写反馈")
                existing_row = conn.execute(
                    "SELECT * FROM activities WHERE plan_id = ? ORDER BY updated_at DESC, id DESC LIMIT 1",
                    (plan["id"],),
                ).fetchone()
                if raw_id:
                    raw_row = conn.execute("SELECT * FROM activities WHERE id = ?", (str(raw_id),)).fetchone()
                    if raw_row is not None and raw_row["plan_id"] != plan_id:
                        raise ValidationError("这条活动不属于该计划课次")
                    if existing_row is not None and raw_id != existing_row["id"]:
                        raise ConflictError("该计划课次已经有一条反馈；请编辑原反馈，避免重复计数。",
                                            code="activity_exists")
                if existing_row is not None:
                    existing = existing_row
                    activity_id = existing_row["id"]
                else:
                    activity_id = str(raw_id) if raw_id else "act-" + uuid.uuid4().hex[:14]
                training_type = plan["type"]
            else:
                training_type = payload.get("training_type")
                if raw_id:
                    existing = conn.execute("SELECT * FROM activities WHERE id = ?", (str(raw_id),)).fetchone()
                    if existing is None:
                        raise NotFoundError("没有找到要编辑的训练记录")
                    if existing["plan_id"] is not None:
                        raise ValidationError("这条记录关联了计划，请从对应课次编辑")
                    activity_id = existing["id"]
                else:
                    activity_id = "act-" + uuid.uuid4().hex[:14]
                if training_type is None:
                    raise ValidationError("计划外加练必须填写课型")
            date_value = payload.get("date")
            if not isinstance(date_value, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", date_value):
                raise ValidationError("实际训练日期格式应为 YYYY-MM-DD")
            from datetime import date as date_cls

            try:
                date_cls.fromisoformat(date_value)
            except ValueError as exc:
                raise ValidationError("实际训练日期无效") from exc
            if date_value > today:
                raise ValidationError("不能把训练记录填到未来日期")
            if plan is not None and date_value != plan["date"]:
                # A past class backfilled the next day still belongs to its
                # actual training date.  Make-up sessions are recorded as
                # plan-less extra work, or the class is moved before feedback.
                raise ValidationError(
                    "计划课的反馈保留这堂课的实际训练日期；如训练已改期，请先调整课表，补做加练请用『记录加练』。"
                )
            source = existing["source"] if existing is not None else "manual"
            external_id = existing["external_id"] if existing is not None else None
            raw = {
                "id": activity_id, "plan_id": plan["id"] if plan else None,
                "plan_revision": plan["revision"] if plan else None,
                "date": date_value,
                "started_at": local_started_at(date_value, payload.get("start_time") or None, tz),
                "status": payload.get("status"), "minutes": payload.get("minutes"),
                "source": source, "external_id": external_id, "training_type": training_type,
                "distance_km": payload.get("distance_km"), "rpe": payload.get("rpe"),
                "warm_feedback": payload.get("warm_feedback") or None,
                "reason": payload.get("reason") or None, "notes": payload.get("notes", ""),
                "exercises": payload.get("exercises", []),
            }
            activity = normalize_activity(raw, require_identity=True)
            stamp = now_iso()
            try:
                if existing is not None:
                    conn.execute(
                        """UPDATE activities SET plan_id=?, plan_revision=?, date=?, started_at=?,
                               status=?, minutes=?, training_type=?, distance_km=?, rpe=?,
                               warm_feedback=?, reason=?, notes=?, updated_at=? WHERE id=?""",
                        (activity["plan_id"], activity["plan_revision"], activity["date"],
                         activity["started_at"], activity["status"], activity["minutes"],
                         activity["training_type"], activity["distance_km"], activity["rpe"],
                         activity["warm_feedback"], activity["reason"], activity["notes"], stamp,
                         activity["id"]),
                    )
                    conn.execute("DELETE FROM activity_exercises WHERE activity_id = ?",
                                 (activity["id"],))
                    audit_action = "activity_updated"
                else:
                    conn.execute(
                        """INSERT INTO activities(id, plan_id, plan_revision, date, started_at, status,
                               minutes, source, external_id, training_type, distance_km, rpe,
                               warm_feedback, reason, notes, created_at, updated_at)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (activity["id"], activity["plan_id"], activity["plan_revision"],
                         activity["date"], activity["started_at"], activity["status"],
                         activity["minutes"], activity["source"], activity["external_id"],
                         activity["training_type"], activity["distance_km"], activity["rpe"],
                         activity["warm_feedback"], activity["reason"], activity["notes"], stamp, stamp),
                    )
                    audit_action = "activity_created"
                for index, ex in enumerate(activity["exercises"]):
                    conn.execute(
                        """INSERT INTO activity_exercises(activity_id, name, planned_sets, actual_sets,
                               planned_reps, actual_reps, planned_kg, actual_kg, load_mode, rir,
                               rest_sec, notes, sort_order)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (activity["id"], ex["name"], ex["planned_sets"], ex["actual_sets"],
                         ex["planned_reps"], ex["actual_reps"], ex["planned_kg"], ex["actual_kg"],
                         ex["load_mode"], ex["rir"], ex["rest_sec"], ex["notes"], index),
                    )
                insert_audit(conn, audit_action, "activity", activity["id"],
                             f"plan_id={activity['plan_id']}; status={activity['status']}")
                self._touch_manual(conn, mode, activity["date"])
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            row = conn.execute("SELECT * FROM activities WHERE id = ?", (activity["id"],)).fetchone()
            return self._activity_dto(conn, row)

    def save_checkin(self, mode, payload):
        mode = self._check_mode(mode)
        if not isinstance(payload, dict):
            raise ValidationError("请求内容格式无效")
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            today = self.today(mode, conn)
            day = payload.get("date")
            if not isinstance(day, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
                raise ValidationError("身体自评日期格式应为 YYYY-MM-DD")
            from datetime import date as date_cls

            try:
                date_cls.fromisoformat(day)
            except ValueError as exc:
                raise ValidationError("身体自评日期无效") from exc
            if day > today:
                raise ValidationError("不能为未来日期填写身体自评")
            existing_row = conn.execute("SELECT * FROM checkins WHERE date = ?", (day,)).fetchone()
            existing = self._checkin_dto(existing_row) if existing_row is not None else {}
            raw = dict(payload)
            raw["date"] = day
            # Device observations are preserved when the user updates only the self-report.
            for key in ("resting_hr", "hrv_ms", "hrv_note", "hr_source", "hrv_source",
                        "resting_hr_sampled_on", "hrv_sampled_on"):
                raw[key] = existing.get(key)
            checkin = normalize_checkin(raw)
            stamp = now_iso()
            try:
                if existing_row is not None:
                    conn.execute(
                        """UPDATE checkins SET sleep_hours=?, energy=?, stress=?, discomfort=?,
                               discomfort_parts=?, fatigue_note=?, available_minutes=?, updated_at=?
                           WHERE date=?""",
                        (checkin["sleep_hours"], checkin["energy"], checkin["stress"],
                         checkin["discomfort"], checkin["discomfort_parts"], checkin["fatigue_note"],
                         checkin["available_minutes"], stamp, day),
                    )
                    audit_action = "checkin_updated"
                else:
                    conn.execute(
                        """INSERT INTO checkins(date, sleep_hours, energy, stress, discomfort,
                               discomfort_parts, fatigue_note, available_minutes, resting_hr, hrv_ms,
                               hrv_note, hr_source, hrv_source, resting_hr_sampled_on, hrv_sampled_on,
                               created_at, updated_at)
                           VALUES(?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, '', NULL, NULL, NULL, NULL, ?, ?)""",
                        (checkin["date"], checkin["sleep_hours"], checkin["energy"], checkin["stress"],
                         checkin["discomfort"], checkin["discomfort_parts"], checkin["fatigue_note"],
                         checkin["available_minutes"], stamp, stamp),
                    )
                    audit_action = "checkin_created"
                insert_audit(conn, audit_action, "checkin", day, "")
                self._touch_manual(conn, mode)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
            row = conn.execute("SELECT * FROM checkins WHERE date = ?", (day,)).fetchone()
            return self._checkin_dto(row)

    # ------------------------------------------------------------ import/export
    def list_snapshots(self, mode):
        mode = self._check_mode(mode)
        files = []
        prefix = mode + "-"
        if self.backups_dir.exists():
            for path in self.backups_dir.glob(prefix + "*.sqlite3"):
                try:
                    stat = path.stat()
                except OSError:
                    continue
                tail = path.stem[len(prefix):]
                match = re.match(r"^\d{8}-\d{6}-(.+)$", tail)
                files.append({
                    "filename": path.name, "size_bytes": stat.st_size,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, CST).isoformat(timespec="seconds"),
                    "reason": match.group(1) if match else "snapshot",
                })
        return sorted(files, key=lambda item: item["created_at"], reverse=True)[:30]

    def create_snapshot(self, mode, reason="manual"):
        mode = self._check_mode(mode)
        safe_reason = re.sub(r"[^a-z0-9]+", "-", str(reason).lower()).strip("-") or "snapshot"
        stamp = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
        base = f"{mode}-{stamp}-{safe_reason}"
        path = self.backups_dir / f"{base}.sqlite3"
        suffix = 1
        while path.exists():
            suffix += 1
            path = self.backups_dir / f"{base}-{suffix}.sqlite3"
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(str(self._path(mode)), timeout=15)
        dest = sqlite3.connect(str(path))
        try:
            src.backup(dest)
        finally:
            dest.close()
            src.close()
        return {"filename": path.name, "size_bytes": path.stat().st_size, "reason": safe_reason}

    def export_bundle(self, mode):
        mode = self._check_mode(mode)
        with self._conn(mode) as conn:
            conn.execute("BEGIN")
            profile = project_for_exchange(self._profile_row(conn))
            plans = [canonical_plan(plan) for plan in
                     self._plans_from_conn(conn, current_only=False)]
            activities = [canonical_activity(activity) for activity in
                          self._activities_from_conn(conn, with_exercises=True)]
            checkins = [canonical_checkin(c) for c in self._checkins_from_conn(conn)]
            sources = [canonical_source(s) for s in self._sources_from_conn(conn)]
        return {
            "schema_version": SCHEMA_VERSION, "kind": EXPORT_KIND, "app": "endurance-board",
            "app_version": __version__, "exported_at": now_iso(), "mode": mode, "profile": profile,
            "plans": plans, "activities": activities, "checkins": checkins, "sources": sources,
        }

    @staticmethod
    def _plan_label(plan):
        return f"{plan['date']} · {plan['title']}（v{plan['revision']}）"

    @staticmethod
    def _activity_label(activity):
        return f"{activity['date']} · {STATUS_LABELS.get(activity['status'], activity['status'])} · {activity['minutes']} 分钟"

    def _existing_state(self, conn, mode):
        profile_row = self._profile_row(conn)
        existing_profile = project_for_exchange(profile_row)
        plans = [canonical_plan(p) for p in self._plans_from_conn(conn, current_only=False)]
        activities = [canonical_activity(a) for a in self._activities_from_conn(conn, with_exercises=True)]
        checkins = [canonical_checkin(c) for c in self._checkins_from_conn(conn)]
        sources = [canonical_source(s) for s in self._sources_from_conn(conn)]
        return {"profile": existing_profile, "plans": plans, "activities": activities,
                "checkins": checkins, "sources": sources}

    def _classify_import(self, conn, mode, bundle):
        existing = self._existing_state(conn, mode)
        if bundle.get("kind") == "plan":
            return self._classify_plan_exchange(conn, mode, bundle, existing)
        incoming_profile = dict(bundle["profile"])
        if bundle.get("kind") == "legacy":
            merged = dict(existing["profile"])
            merged["goal"] = incoming_profile["goal"]
            merged["phase"] = incoming_profile["phase"]
            incoming_profile = merged
        else:
            incoming_profile = project_for_exchange(incoming_profile)
        changes = {"profile": None, "plans": [], "activities": [], "checkins": [], "sources": []}
        items = []

        def add(entity, change, key, label, note=""):
            items.append({"entity": entity, "change": change, "key": key, "label": label, "note": note})

        if incoming_profile != existing["profile"]:
            changes["profile"] = incoming_profile
            add("profile", "modified", "profile", "个人设置与训练目标", "将更新当前空间的设置")
        else:
            add("profile", "duplicate", "profile", "个人设置与训练目标")

        existing_plans = {(p["id"], p["revision"]): p for p in existing["plans"]}
        existing_feedback = {a["plan_id"]: a for a in existing["activities"] if a["plan_id"]}
        existing_latest = {}
        for p in existing["plans"]:
            existing_latest[p["id"]] = max(p["revision"], existing_latest.get(p["id"], 0))
        for plan in bundle["plans"]:
            key = (plan["id"], plan["revision"])
            if key not in existing_plans and plan["id"] in existing_feedback and plan["revision"] > existing_latest.get(plan["id"], 0):
                add("plan", "conflict", f"{plan['id']}#{plan['revision']}", self._plan_label(plan), "已有反馈，不能替换当前课表")
            elif key not in existing_plans:
                changes["plans"].append(plan)
                add("plan", "new", f"{plan['id']}#{plan['revision']}", self._plan_label(plan))
            elif existing_plans[key] == canonical_plan(plan):
                add("plan", "duplicate", f"{plan['id']}#{plan['revision']}", self._plan_label(plan))
            else:
                add("plan", "conflict", f"{plan['id']}#{plan['revision']}", self._plan_label(plan),
                    "同一计划 ID 与版本的内容不同；请核对后再导入")

        existing_act_by_id = {a["id"]: a for a in existing["activities"]}
        existing_act_by_ext = {(a["source"], a["external_id"]): a for a in existing["activities"]
                               if a["external_id"]}
        existing_plan_links = {a["plan_id"]: a["id"] for a in existing["activities"]
                               if a["plan_id"]}
        incoming_plan_links = {}
        available_plans = dict(existing_plans)
        available_plans.update({(p["id"], p["revision"]): canonical_plan(p) for p in changes["plans"]})
        current_versions = {}
        for pid, rev in available_plans:
            current_versions[pid] = max(rev, current_versions.get(pid, 0))
        incoming_ext_keys = set()
        for activity in bundle["activities"]:
            incoming = canonical_activity(activity)
            aid = incoming["id"]
            label = self._activity_label(incoming)
            if aid in existing_act_by_id:
                if existing_act_by_id[aid] == incoming:
                    add("activity", "duplicate", aid, label)
                else:
                    add("activity", "conflict", aid, label,
                        "同一活动 ID 的内容不同；已有记录不会被覆盖")
                continue
            ext_key = (incoming["source"], incoming["external_id"]) if incoming["external_id"] else None
            if ext_key and (ext_key in existing_act_by_ext or ext_key in incoming_ext_keys):
                add("activity", "conflict", aid, label,
                    "来源与外部 ID 已对应另一条活动，需人工确认是否重复")
                continue
            linked_plan = incoming.get("plan_id")
            if linked_plan:
                ref = available_plans.get((linked_plan, incoming["plan_revision"]))
                if (ref is None or ref["revision"] != current_versions[linked_plan]
                        or ref["date"] != incoming["date"] or ref["type"] == "rest"
                        or (incoming.get("training_type") and incoming["training_type"] != ref["type"])):
                    add("activity", "conflict", aid, label, "反馈的课表版本、日期或课型无效")
                    continue
            if linked_plan and (linked_plan in existing_plan_links or linked_plan in incoming_plan_links):
                add("activity", "conflict", aid, label,
                    "同一计划课次已有关联活动；请先确认如何合并，避免重复计数")
                continue
            changes["activities"].append(incoming)
            if ext_key:
                incoming_ext_keys.add(ext_key)
            if linked_plan:
                incoming_plan_links[linked_plan] = aid
            add("activity", "new", aid, label, f"来源：{incoming['source']}")

        existing_checkins = {c["date"]: c for c in existing["checkins"]}
        for checkin in bundle["checkins"]:
            incoming = canonical_checkin(checkin)
            day = incoming["date"]
            if day not in existing_checkins:
                changes["checkins"].append((incoming, "insert"))
                add("checkin", "new", day, f"{day} 身体自评")
            elif existing_checkins[day] == incoming:
                add("checkin", "duplicate", day, f"{day} 身体自评")
            else:
                changes["checkins"].append((incoming, "update"))
                add("checkin", "modified", day, f"{day} 身体自评", "将更新这一天的自评与设备观测")

        existing_sources = {s["id"]: s for s in existing["sources"]}
        for source in bundle["sources"]:
            incoming = canonical_source(source)
            sid = incoming["id"]
            if sid not in existing_sources:
                changes["sources"].append((incoming, "insert"))
                add("source", "new", sid, f"来源 · {incoming['label']}")
            elif existing_sources[sid] == incoming:
                add("source", "duplicate", sid, f"来源 · {incoming['label']}")
            else:
                changes["sources"].append((incoming, "update"))
                add("source", "modified", sid, f"来源 · {incoming['label']}", "将更新来源同步信息")
        summary = {"new": 0, "modified": 0, "duplicate": 0, "conflict": 0}
        for item in items:
            summary[item["change"]] += 1
        return changes, items, summary

    def _classify_plan_exchange(self, conn, mode, bundle, existing):
        if bundle["timezone"] != existing["profile"]["timezone"]:
            raise ValidationError("计划时区与当前档案不一致，请核对日期后重新生成")
        today = self.today(mode, conn)
        current = {}
        versions = {}
        for p in existing["plans"]:
            versions[(p["id"], p["revision"])] = p
            if p["revision"] > current.get(p["id"], {}).get("revision", 0):
                current[p["id"]] = p
        feedback = {a["plan_id"] for a in existing["activities"] if a["plan_id"]}
        changes = {"profile": None, "plans": [], "activities": [], "checkins": [], "sources": []}
        items = []
        for plan in bundle["plans"]:
            pid, revision = plan["id"], plan["revision"]
            old = current.get(pid)
            match = versions.get((pid, revision))
            note = ""
            if match is not None:
                change = "duplicate" if match == canonical_plan(plan) else "conflict"
                if change == "conflict":
                    note = "同 ID 同版本内容不同"
                elif old["revision"] != revision:
                    note = "历史版本已存在，当前版本保持不变"
            elif pid in feedback:
                change, note = "conflict", "已有反馈，不能修改课表"
            elif plan["date"] < today or (old and old["date"] < today):
                change, note = "conflict", "不能新建或修改过去日期的计划"
            elif not old and revision != 1:
                change, note = "conflict", "新课表从 revision 1 开始"
            elif old and (revision != old["revision"] + 1 or not plan["change_reason"]):
                change, note = "conflict", "修改必须使用下一版本并填写原因"
            else:
                change = "modified" if old else "new"
                changes["plans"].append(plan)
            item = {"entity": "plan", "change": change, "key": f"{pid}#{revision}",
                    "label": self._plan_label(plan), "note": note}
            if change in ("new", "modified", "conflict"):
                item["before"] = canonical_plan(old) if old else None
                item["after"] = canonical_plan(plan)
            items.append(item)
        summary = {k: sum(i["change"] == k for i in items)
                   for k in ("new", "modified", "duplicate", "conflict")}
        return changes, items, summary

    def _validate_import_mode(self, mode, bundle):
        expected = ("demo" if bundle["legacy_mode"] == "demo" else "personal") if bundle.get("kind") == "legacy" else bundle.get("mode")
        if expected and mode != expected:
            code = "legacy_mode_mismatch" if bundle.get("kind") == "legacy" else "import_mode_mismatch"
            raise AppError("文件仅能进入其标记的空间。请先切换个人区或演示区。", status=400, code=code)

    def _state_signature(self, conn, mode):
        # Bind the preview to the exact training state and effective local date.
        data = {"state": self._existing_state(conn, mode), "today": self.today(mode, conn)}
        return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False,
                                         separators=(",", ":")).encode("utf-8")).hexdigest()

    def _prune_previews(self):
        now = time.monotonic()
        for key in list(self._previews):
            if self._previews[key]["expires"] <= now:
                self._previews.pop(key, None)

    def preview_import(self, mode, payload, source_hint=""):
        mode = self._check_mode(mode)
        bundle = detect_and_validate_import(payload)
        self._validate_import_mode(mode, bundle)
        with self._conn(mode) as conn:
            conn.execute("BEGIN")
            _changes, items, summary = self._classify_import(conn, mode, bundle)
            signature = self._state_signature(conn, mode)
        preview_id = "preview-" + uuid.uuid4().hex
        hint = str(source_hint or "")[:160]
        with self._preview_lock:
            self._prune_previews()
            while len(self._previews) >= 8:
                self._previews.pop(next(iter(self._previews)))
            self._previews[preview_id] = {"mode": mode, "bundle": bundle, "signature": signature,
                                          "expires": time.monotonic() + 900}
        visible = items if bundle.get("kind") == "plan" else items[:200]
        conflicts = [item for item in items if item["change"] == "conflict"][:50]
        return {
            "preview_id": preview_id, "mode": mode, "kind": bundle.get("kind"),
            "source_hint": hint, "summary": summary, "items": visible,
            "items_truncated": len(items) > len(visible), "conflicts": conflicts,
            "can_confirm": summary["conflict"] == 0 and (summary["new"] + summary["modified"]) > 0,
            "is_all_duplicate": summary["new"] + summary["modified"] + summary["conflict"] == 0,
        }

    def _apply_import(self, conn, mode, bundle, changes):
        stamp = now_iso()
        if changes["profile"] is not None:
            profile = changes["profile"]
            conn.execute(
                """UPDATE profile SET local_uid=?, goal=?, phase=?, timezone=?, venues=?,
                       equipment=?, availability=?, limitations=?, updated_at=? WHERE id=1""",
                (profile["local_uid"], profile["goal"], profile["phase"], profile["timezone"],
                 profile["venues"], profile["equipment"], profile["availability"],
                 profile["limitations"], stamp),
            )
        for plan in changes["plans"]:
            self._insert_plan(conn, plan, stamp=stamp)
        plan_types = {
            row["id"]: row["type"]
            for row in conn.execute(
                """SELECT p.id, p.type FROM plans p
                   JOIN (SELECT id, MAX(revision) AS revision FROM plans GROUP BY id) latest
                     ON p.id = latest.id AND p.revision = latest.revision"""
            ).fetchall()
        }
        for activity in changes["activities"]:
            activity = dict(activity)
            if not activity.get("training_type") and activity.get("plan_id"):
                activity["training_type"] = plan_types.get(activity["plan_id"])
            conn.execute(
                """INSERT INTO activities(id, plan_id, plan_revision, date, started_at, status, minutes,
                       source, external_id, training_type, distance_km, rpe, warm_feedback, reason,
                       notes, created_at, updated_at)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (activity["id"], activity.get("plan_id"), activity.get("plan_revision"),
                 activity["date"], activity.get("started_at"), activity["status"],
                 activity.get("minutes"), activity["source"], activity.get("external_id"),
                 activity.get("training_type"), activity.get("distance_km"), activity.get("rpe"),
                 activity.get("warm_feedback"), activity.get("reason"), activity.get("notes", ""),
                 stamp, stamp),
            )
            for index, ex in enumerate(activity.get("exercises", [])):
                conn.execute(
                    """INSERT INTO activity_exercises(activity_id, name, planned_sets, actual_sets,
                           planned_reps, actual_reps, planned_kg, actual_kg, load_mode, rir, rest_sec,
                           notes, sort_order)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (activity["id"], ex["name"], ex.get("planned_sets"), ex.get("actual_sets"),
                     ex.get("planned_reps"), ex.get("actual_reps"), ex.get("planned_kg"),
                     ex.get("actual_kg"), ex.get("load_mode", "total"), ex.get("rir"),
                     ex.get("rest_sec"), ex.get("notes", ""), index),
                )
        for checkin, operation in changes["checkins"]:
            if operation == "insert":
                conn.execute(
                    """INSERT INTO checkins(date, sleep_hours, energy, stress, discomfort,
                           discomfort_parts, fatigue_note, available_minutes, resting_hr, hrv_ms,
                           hrv_note, hr_source, hrv_source, resting_hr_sampled_on, hrv_sampled_on,
                           created_at, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (checkin["date"], checkin["sleep_hours"], checkin["energy"], checkin["stress"],
                     checkin["discomfort"], checkin["discomfort_parts"], checkin["fatigue_note"],
                     checkin["available_minutes"], checkin["resting_hr"], checkin["hrv_ms"],
                     checkin["hrv_note"], checkin["hr_source"], checkin["hrv_source"],
                     checkin["resting_hr_sampled_on"], checkin["hrv_sampled_on"], stamp, stamp),
                )
            else:
                conn.execute(
                    """UPDATE checkins SET sleep_hours=?, energy=?, stress=?, discomfort=?,
                           discomfort_parts=?, fatigue_note=?, available_minutes=?, resting_hr=?,
                           hrv_ms=?, hrv_note=?, hr_source=?, hrv_source=?, resting_hr_sampled_on=?,
                           hrv_sampled_on=?, updated_at=? WHERE date=?""",
                    (checkin["sleep_hours"], checkin["energy"], checkin["stress"],
                     checkin["discomfort"], checkin["discomfort_parts"], checkin["fatigue_note"],
                     checkin["available_minutes"], checkin["resting_hr"], checkin["hrv_ms"],
                     checkin["hrv_note"], checkin["hr_source"], checkin["hrv_source"],
                     checkin["resting_hr_sampled_on"], checkin["hrv_sampled_on"], stamp,
                     checkin["date"]),
                )
        for source, operation in changes["sources"]:
            fields = (source["kind"], source["label"], source["last_success_at"],
                      source["covers_through"], source["missing_fields"], source["conflict_status"],
                      source["notes"])
            if operation == "insert":
                conn.execute(
                    """INSERT INTO sources(id, kind, label, last_success_at, covers_through,
                           missing_fields, conflict_status, notes, updated_at)
                       VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (source["id"], *fields, stamp),
                )
            else:
                conn.execute(
                    """UPDATE sources SET kind=?, label=?, last_success_at=?, covers_through=?,
                           missing_fields=?, conflict_status=?, notes=?, updated_at=? WHERE id=?""",
                    (*fields, stamp, source["id"]),
                )

    def confirm_import(self, mode, preview_id):
        mode = self._check_mode(mode)
        if not isinstance(preview_id, str) or not preview_id:
            raise ValidationError("缺少导入预览编号")
        with self._preview_lock:
            self._prune_previews()
            preview = self._previews.get(preview_id)
            if preview is None or preview["mode"] != mode:
                raise NotFoundError("导入预览已失效，请重新选择文件预览")
            bundle = preview["bundle"]
            with self._conn(mode) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    if self._state_signature(conn, mode) != preview["signature"]:
                        self._previews.pop(preview_id, None)
                        raise ConflictError("看板记录已变化，请重新预览后确认。", code="preview_stale")
                    changes, items, summary = self._classify_import(conn, mode, bundle)
                    if summary["conflict"]:
                        raise ConflictError("导入包含冲突，未写入任何记录。", code="import_conflicts",
                                            details=[i for i in items if i["change"] == "conflict"][:50])
                    if summary["new"] + summary["modified"] == 0:
                        conn.execute("ROLLBACK")
                        self._previews.pop(preview_id, None)
                        return {"applied": 0, "summary": summary, "items": items, "snapshot": None}
                    snapshot = self.create_snapshot(mode, "pre-import")
                    self._apply_import(conn, mode, bundle, changes)
                    insert_audit(conn, "import_applied", "import", preview_id,
                                 json.dumps(summary, ensure_ascii=False))
                    conn.execute("COMMIT")
                    self._previews.pop(preview_id, None)
                except Exception:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
        return {"applied": summary["new"] + summary["modified"], "summary": summary, "items": items,
                "snapshot": snapshot["filename"]}

    def discard_preview(self, mode, preview_id):
        mode = self._check_mode(mode)
        if not isinstance(preview_id, str):
            raise ValidationError("缺少预览编号")
        with self._preview_lock:
            item = self._previews.get(preview_id)
            if item and item["mode"] == mode:
                self._previews.pop(preview_id, None)
        return {"ok": True}

    def export_week_summary(self, mode, payload):
        mode = self._check_mode(mode)
        start, fields = normalize_summary_request(payload)
        end = add_days(start, 6)
        with self._conn(mode) as conn:
            conn.execute("BEGIN")
            today = self.today(mode, conn)
            week = self._week_summary(conn, start, today)
            plans = self._plans_from_conn(conn, current_only=True, start=start, end=end)
            revisions = {p["id"]: p["revision"] for p in plans}
            acts = self._activities_from_conn(conn, with_exercises=True, start=start, end=end)
            totals = {k: week[k] for k in ("planned_count", "completed_count", "partial_count",
                      "cancelled_count", "unconfirmed_count", "pending_count", "scheduled_count",
                      "completion_pct", "due_total", "due_completed", "planned_minutes", "actual_minutes",
                      "actual_sessions", "actual_km", "strength_sessions", "extra_count")}
            if not week["has_actual"]:
                totals["actual_minutes"] = None
            result = {"schema_version": 1, "kind": SUMMARY_KIND, "mode": mode,
                      "timezone": self._timezone(conn), "start": start, "end": end,
                      "as_of": today, "fields": fields, "totals": totals,
                      "data_quality": {"unconfirmed_count": week["unconfirmed_count"],
                                       "has_actual": week["has_actual"], "is_current_week": week["is_current"]}}
            if "training" in fields:
                keys = ("plan_id", "date", "time", "title", "type", "minutes", "status",
                        "actual_minutes", "actual_km", "reason")
                result["sessions"] = [{**{k: s[k] for k in keys}, "revision": revisions[s["plan_id"]]}
                                      for s in week["sessions"]]
            if "training" in fields or "strength" in fields or "notes" in fields:
                result["activities"] = []
                for a in acts:
                    out = {k: a[k] for k in ("plan_id", "plan_revision", "date", "status")}
                    if "training" in fields:
                        out.update({k: a[k] for k in ("training_type", "minutes", "distance_km",
                                                      "rpe", "warm_feedback", "reason")})
                    if "strength" in fields:
                        out["exercises"] = [{k: ex.get(k) for k in
                            ("name", "actual_sets", "actual_reps", "actual_kg", "load_mode", "rir", "rest_sec")}
                            for ex in a.get("exercises", [])]
                    if "notes" in fields:
                        out["notes"] = a["notes"]
                    result["activities"].append(out)
            if "checkins" in fields:
                result["checkins"] = []
                for c in self._checkins_from_conn(conn):
                    if start <= c["date"] <= end:
                        out = {k: c[k] for k in ("date", "sleep_hours", "energy", "stress", "discomfort", "available_minutes")}
                        if "notes" in fields:
                            out.update({k: c[k] for k in ("fatigue_note", "discomfort_parts")})
                        result["checkins"].append(out)
                result["data_quality"]["checkin_days"] = len(result["checkins"])
            if "sources" in fields:
                result["sources"] = [{k: s[k] for k in ("kind", "covers_through", "last_success_at", "conflict_status")}
                                     for s in self._sources_from_conn(conn)]
            return result

    def reset_mode(self, mode, confirmation):
        mode = self._check_mode(mode)
        expected = "删除个人记录" if mode == "personal" else "重置演示"
        if confirmation != expected:
            raise ValidationError(f"二次确认文字不匹配。请输入“{expected}”后再执行。")
        snapshot = self.create_snapshot(mode, "pre-reset")
        with self._conn(mode) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for table in ("activity_exercises", "activities", "plan_exercises", "plan_blocks",
                              "plans", "checkins", "sources", "profile", "import_previews",
                              "audit_log", "meta"):
                    conn.execute(f"DELETE FROM {table}")
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            if mode == "demo":
                _seed_demo(conn)
            else:
                _seed_personal(conn)
                insert_audit(conn, "records_deleted", "profile", "1", "二次确认后删除个人记录")
        return {"reset": mode, "snapshot": snapshot["filename"]}

    # ---------------------------------------------------------------- dev tests
    def diagnostic_counts(self, mode):
        """Used only by local acceptance tests to compare restored records."""
        mode = self._check_mode(mode)
        with self._conn(mode) as conn:
            tables = ("profile", "plans", "plan_blocks", "plan_exercises", "activities",
                      "activity_exercises", "checkins", "sources")
            return {table: conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
                    for table in tables}
