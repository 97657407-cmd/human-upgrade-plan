"""Input validation and legacy prototype migration.

Only Python's standard library is used.  The functions here return plain
dictionaries ready to be stored in SQLite; they never mutate the caller's data.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import AppError, ValidationError

SCHEMA_VERSION = 1
EXPORT_KIND = "endurance-board-backup"
PLAN_KIND = "endurance-board-plan"
SUMMARY_KIND = "endurance-board-week-summary"
SUMMARY_FIELDS = ("training", "strength", "checkins", "notes", "sources")

PLAN_TYPES = {"strength": "力量", "run": "跑步", "cross": "交叉训练", "rest": "休息"}
ACTIVITY_STATUSES = {"completed": "已完成", "partial": "部分完成", "cancelled": "取消"}
PARTS = {"warmup": "准备", "main": "主课", "cooldown": "结束"}
WARM_FEEDBACK = {"just_right": "刚好", "too_breathless": "已喘", "still_cold": "仍冷", "pain": "痛"}
REASONS = {"time": "时间不够", "body": "身体不适", "venue": "场地受限", "schedule": "计划调整", "other": "其他"}
ENERGY = {"high": "充足", "ok": "一般", "low": "疲惫"}
STRESS = {"low": "低", "medium": "中", "high": "高"}
DISCOMFORT = {"none": "无不适", "present": "有不适"}
TRAINING_TYPES = {"strength", "run", "cross"}
LOAD_MODES = {"total", "per_side"}
SOURCE_KINDS = {"manual", "device", "import", "legacy"}
SOURCE_CONFLICTS = {"ok", "needs_review", "conflict"}
# Windows Python may have no IANA timezone data. Default Beijing time still works.
try:
    CST = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    CST = timezone(timedelta(hours=8), "Asia/Shanghai")


def resolve_zone(name):
    return CST if name == "Asia/Shanghai" else ZoneInfo(name)

ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


def now_iso():
    from datetime import timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_date(timezone_name="Asia/Shanghai"):
    try:
        zone = resolve_zone(timezone_name)
    except ZoneInfoNotFoundError:
        zone = CST
    return datetime.now(zone).date().isoformat()


def add_days(iso_date, count):
    from datetime import timedelta

    return (date.fromisoformat(iso_date) + timedelta(days=count)).isoformat()


def monday_of(iso_date):
    d = date.fromisoformat(iso_date)
    return add_days(iso_date, -d.weekday())


def _text(value, field, *, required=False, max_len=100, default=""):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    value = value.strip()
    if required and not value:
        raise ValidationError(f"{field} 不能为空")
    if len(value) > max_len:
        raise ValidationError(f"{field} 不能超过 {max_len} 个字符")
    if any(ord(ch) < 32 and ch not in "\n\t" for ch in value):
        raise ValidationError(f"{field} 含有无效控制字符")
    return value if value else default


def _optional_text(value, field, *, max_len=100):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    value = value.strip()
    if not value:
        return None
    return _text(value, field, max_len=max_len)


def _date(value, field):
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ValidationError(f"{field} 必须是 YYYY-MM-DD 日期")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(f"{field} 不是有效日期") from exc
    return value


def _optional_date(value, field):
    if value is None or value == "":
        return None
    return _date(value, field)


def _time(value, field):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not TIME_RE.match(value):
        raise ValidationError(f"{field} 必须是 HH:MM 时间")
    return value


def _int(value, field, *, minimum=None, maximum=None, required=False, default=None):
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} 不能为空")
        return default
    if isinstance(value, bool):
        raise ValidationError(f"{field} 必须是整数")
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int):
        raise ValidationError(f"{field} 必须是整数")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} 不能大于 {maximum}")
    return value


def _number(value, field, *, minimum=None, maximum=None, required=False, default=None):
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} 不能为空")
        return default
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{field} 必须是数字")
    value = float(value)
    if not math.isfinite(value):
        raise ValidationError(f"{field} 必须是有限数字")
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} 不能大于 {maximum}")
    return value


def _enum(value, field, options, *, required=True, default=None):
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} 不能为空")
        return default
    if value not in options:
        raise ValidationError(f"{field} 不在允许的取值范围内")
    return value


def _list(value, field, max_len=500):
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValidationError(f"{field} 必须是数组")
    if len(value) > max_len:
        raise ValidationError(f"{field} 条数过多")
    return value


def _bool(value):
    return bool(value)


def _id(value, field, *, required=True, default=None):
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} 不能为空")
        return default
    if not isinstance(value, str) or not ID_RE.match(value):
        raise ValidationError(f"{field} 只能包含字母、数字、点、下划线、冒号和连字符，且不超过 80 个字符")
    return value


def _external_id(value, field="external_id"):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是文本")
    value = value.strip()
    if len(value) > 160 or any(ord(ch) < 32 for ch in value):
        raise ValidationError(f"{field} 格式无效")
    return value


def _iso_datetime(value, field, *, required=False):
    if value is None or value == "":
        if required:
            raise ValidationError(f"{field} 不能为空")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} 必须是 ISO 日期时间")
    candidate = value.strip()
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise ValidationError(f"{field} 不是有效的 ISO 日期时间") from exc
    if parsed.tzinfo is None:
        raise ValidationError(f"{field} 必须包含时区信息")
    return parsed.isoformat(timespec="seconds")


def local_started_at(day, time_text, timezone_name):
    """Combine a local date and optional HH:MM into a timezone-aware timestamp."""
    if not time_text:
        return None
    try:
        zone = resolve_zone(timezone_name)
    except ZoneInfoNotFoundError:
        zone = CST
    naive = datetime.fromisoformat(f"{day}T{time_text}:00")
    return naive.replace(tzinfo=zone).isoformat(timespec="seconds")


def normalize_profile(raw, *, require_uid=True):
    if not isinstance(raw, dict):
        raise ValidationError("profile 必须是对象")
    raw = dict(raw)
    timezone_name = _text(raw.get("timezone") or "Asia/Shanghai", "timezone", required=True, max_len=64)
    try:
        resolve_zone(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError("timezone 不是有效的 IANA 时区") from exc
    uid = _text(raw.get("local_uid"), "local_uid", required=require_uid, max_len=80)
    return {
        "local_uid": uid if uid else None,
        "goal": _text(raw.get("goal"), "goal", required=True, max_len=160),
        "phase": _text(raw.get("phase"), "phase", required=True, max_len=120),
        "timezone": timezone_name,
        "venues": _text(raw.get("venues", ""), "venues", max_len=300),
        "equipment": _text(raw.get("equipment", ""), "equipment", max_len=300),
        "availability": _text(raw.get("availability", ""), "availability", max_len=300),
        "limitations": _text(raw.get("limitations", ""), "limitations", max_len=500),
    }


def normalize_plan(raw, *, require_identity=True):
    if not isinstance(raw, dict):
        raise ValidationError("plan 必须是对象")
    plan_id = _id(raw.get("id"), "plan.id", required=require_identity)
    revision = _int(raw.get("revision"), "plan.revision", minimum=1, maximum=1_000_000,
                    required=require_identity)
    plan_type = _enum(raw.get("type"), "plan.type", PLAN_TYPES)
    day = _date(raw.get("date"), "plan.date")
    title = _text(raw.get("title") or ("休息" if plan_type == "rest" else ""), "plan.title",
                  required=True, max_len=100)
    purpose = _text(raw.get("purpose", ""), "plan.purpose", max_len=1000)
    change_reason = _text(raw.get("change_reason", ""), "plan.change_reason", max_len=500)
    if plan_type == "rest":
        blocks = []
        minutes = 0
        time_text = None
        purpose = ""
    else:
        time_text = _time(raw.get("time"), "plan.time")
        minutes = _int(raw.get("minutes"), "plan.minutes", minimum=1, maximum=1440, required=True)
        raw_blocks = _list(raw.get("blocks", []), "plan.blocks", max_len=12)
        blocks = []
        total_block_minutes = 0
        for block_index, block in enumerate(raw_blocks):
            if not isinstance(block, dict):
                raise ValidationError("plan.blocks 的每一项必须是对象")
            part = _enum(block.get("part"), "block.part", PARTS)
            block_minutes = _int(block.get("minutes"), "block.minutes", minimum=0, maximum=1440)
            notes = _text(block.get("notes", ""), "block.notes", max_len=2000)
            raw_exercises = _list(block.get("exercises", []), "block.exercises", max_len=40)
            if raw_exercises and part != "main":
                raise ValidationError("动作只能填写在主课分段中")
            exercises = []
            for exercise_index, exercise in enumerate(raw_exercises):
                if not isinstance(exercise, dict):
                    raise ValidationError("exercise 必须是对象")
                exercises.append({
                    "name": _text(exercise.get("name"), "exercise.name", required=True, max_len=80),
                    "sets": _int(exercise.get("sets"), "exercise.sets", minimum=1, maximum=100),
                    "reps": _int(exercise.get("reps"), "exercise.reps", minimum=1, maximum=10000),
                    "kg": _number(exercise.get("kg"), "exercise.kg", minimum=0, maximum=2000),
                    "load_mode": _enum(exercise.get("load_mode", "total"), "exercise.load_mode",
                                       LOAD_MODES),
                    "rir": _int(exercise.get("rir"), "exercise.rir", minimum=0, maximum=10),
                    "rest_sec": _int(exercise.get("rest_sec"), "exercise.rest_sec", minimum=0,
                                     maximum=7200),
                    "notes": _text(exercise.get("notes", ""), "exercise.notes", max_len=300),
                })
            if block_minutes is not None:
                total_block_minutes += block_minutes
            blocks.append({
                "part": part,
                "minutes": block_minutes,
                "notes": notes,
                "sort_order": block_index,
                "exercises": exercises,
            })
        if total_block_minutes > minutes:
            raise ValidationError("各分段时长之和不能超过整堂计划时长")
    return {
        "id": plan_id,
        "revision": revision,
        "date": day,
        "time": time_text,
        "type": plan_type,
        "title": title,
        "purpose": purpose,
        "minutes": minutes,
        "change_reason": change_reason,
        "blocks": blocks,
    }


def normalize_activity_exercise(raw):
    if not isinstance(raw, dict):
        raise ValidationError("实际动作必须是对象")
    return {
        "name": _text(raw.get("name"), "exercise.name", required=True, max_len=80),
        "planned_sets": _int(raw.get("planned_sets"), "exercise.planned_sets", minimum=1,
                             maximum=100),
        "actual_sets": _int(raw.get("actual_sets"), "exercise.actual_sets", minimum=1,
                            maximum=100),
        "planned_reps": _int(raw.get("planned_reps"), "exercise.planned_reps", minimum=1,
                             maximum=10000),
        "actual_reps": _int(raw.get("actual_reps"), "exercise.actual_reps", minimum=1,
                            maximum=10000),
        "planned_kg": _number(raw.get("planned_kg"), "exercise.planned_kg", minimum=0,
                              maximum=2000),
        "actual_kg": _number(raw.get("actual_kg"), "exercise.actual_kg", minimum=0,
                             maximum=2000),
        "load_mode": _enum(raw.get("load_mode", "total"), "exercise.load_mode", LOAD_MODES),
        "rir": _int(raw.get("rir"), "exercise.rir", minimum=0, maximum=10),
        "rest_sec": _int(raw.get("rest_sec"), "exercise.rest_sec", minimum=0, maximum=7200),
        "notes": _text(raw.get("notes", ""), "exercise.notes", max_len=300),
    }


def normalize_activity(raw, *, require_identity=True):
    if not isinstance(raw, dict):
        raise ValidationError("activity 必须是对象")
    activity_id = _id(raw.get("id"), "activity.id", required=require_identity)
    plan_id = raw.get("plan_id")
    plan_id = _id(plan_id, "activity.plan_id", required=False) if plan_id else None
    plan_revision = _int(raw.get("plan_revision"), "activity.plan_revision", minimum=1,
                         maximum=1_000_000)
    status = _enum(raw.get("status"), "activity.status", ACTIVITY_STATUSES)
    day = _date(raw.get("date"), "activity.date")
    started_at = _iso_datetime(raw.get("started_at"), "activity.started_at")
    minutes = _int(raw.get("minutes"), "activity.minutes", minimum=0, maximum=1440)
    if status == "cancelled":
        minutes = 0
    elif minutes is None or minutes < 1:
        raise ValidationError("已完成或部分完成的训练必须填写大于 0 的实际分钟")
    training_type = _enum(raw.get("training_type"), "activity.training_type", TRAINING_TYPES,
                          required=False)
    source = _text(raw.get("source") or "manual", "activity.source", required=True, max_len=60)
    external_id = _external_id(raw.get("external_id"))
    distance_km = _number(raw.get("distance_km"), "activity.distance_km", minimum=0,
                          maximum=2000)
    rpe = _number(raw.get("rpe"), "activity.rpe", minimum=0, maximum=10)
    if rpe is not None and not float(rpe).is_integer() and abs(float(rpe) * 2 - round(float(rpe) * 2)) > 1e-9:
        # RPE in the UI is in 0.5 steps; accepting other decimals is unnecessary
        # and invites false precision.
        raise ValidationError("activity.rpe 只能按 0.5 为步进填写")
    warm = _enum(raw.get("warm_feedback"), "activity.warm_feedback", WARM_FEEDBACK,
                 required=False)
    reason = _enum(raw.get("reason"), "activity.reason", REASONS, required=False)
    notes = _text(raw.get("notes", ""), "activity.notes", max_len=2000)
    exercises = [normalize_activity_exercise(item)
                 for item in _list(raw.get("exercises", []), "activity.exercises", max_len=60)]
    if status == "cancelled":
        exercises = []
    return {
        "id": activity_id,
        "plan_id": plan_id,
        "plan_revision": plan_revision,
        "date": day,
        "started_at": started_at,
        "status": status,
        "minutes": minutes,
        "source": source,
        "external_id": external_id,
        "training_type": training_type,
        "distance_km": distance_km,
        "rpe": rpe,
        "warm_feedback": warm,
        "reason": reason,
        "notes": notes,
        "exercises": exercises,
    }


def normalize_checkin(raw):
    if not isinstance(raw, dict):
        raise ValidationError("checkin 必须是对象")
    return {
        "date": _date(raw.get("date"), "checkin.date"),
        "sleep_hours": _number(raw.get("sleep_hours"), "checkin.sleep_hours", minimum=0,
                               maximum=24),
        "energy": _enum(raw.get("energy"), "checkin.energy", ENERGY),
        "stress": _enum(raw.get("stress"), "checkin.stress", STRESS, required=False),
        "discomfort": _enum(raw.get("discomfort"), "checkin.discomfort", DISCOMFORT),
        "discomfort_parts": _text(raw.get("discomfort_parts", ""), "checkin.discomfort_parts",
                                  max_len=200),
        "fatigue_note": _text(raw.get("fatigue_note", ""), "checkin.fatigue_note", max_len=1000),
        "available_minutes": _int(raw.get("available_minutes"), "checkin.available_minutes",
                                  minimum=0, maximum=1440),
        "resting_hr": _int(raw.get("resting_hr"), "checkin.resting_hr", minimum=20,
                           maximum=260),
        "hrv_ms": _number(raw.get("hrv_ms"), "checkin.hrv_ms", minimum=0, maximum=1000),
        "hrv_note": _text(raw.get("hrv_note", ""), "checkin.hrv_note", max_len=120),
        "hr_source": _optional_text(raw.get("hr_source"), "checkin.hr_source", max_len=80),
        "hrv_source": _optional_text(raw.get("hrv_source"), "checkin.hrv_source", max_len=80),
        "resting_hr_sampled_on": _optional_date(raw.get("resting_hr_sampled_on"),
                                                "checkin.resting_hr_sampled_on"),
        "hrv_sampled_on": _optional_date(raw.get("hrv_sampled_on"), "checkin.hrv_sampled_on"),
    }


def normalize_source(raw):
    if not isinstance(raw, dict):
        raise ValidationError("source 必须是对象")
    return {
        "id": _id(raw.get("id"), "source.id"),
        "kind": _enum(raw.get("kind"), "source.kind", SOURCE_KINDS),
        "label": _text(raw.get("label"), "source.label", required=True, max_len=100),
        "last_success_at": _iso_datetime(raw.get("last_success_at"), "source.last_success_at"),
        "covers_through": _optional_date(raw.get("covers_through"), "source.covers_through"),
        "missing_fields": _text(raw.get("missing_fields", ""), "source.missing_fields",
                                max_len=500),
        "conflict_status": _enum(raw.get("conflict_status") or "ok", "source.conflict_status",
                                 SOURCE_CONFLICTS),
        "notes": _text(raw.get("notes", ""), "source.notes", max_len=500),
    }


def normalize_exchange_bundle(data):
    if not isinstance(data, dict):
        raise ValidationError("导入文件顶层必须是 JSON 对象")
    version = data.get("schema_version")
    if version != SCHEMA_VERSION or data.get("kind") != EXPORT_KIND:
        raise ValidationError("不是受支持的 endurance-board-backup v1 备份文件")
    profile = normalize_profile(data.get("profile"))
    plans = [normalize_plan(item) for item in _list(data.get("plans"), "plans", max_len=5000)]
    activities = [normalize_activity(item)
                  for item in _list(data.get("activities"), "activities", max_len=10000)]
    checkins = [normalize_checkin(item)
                for item in _list(data.get("checkins"), "checkins", max_len=10000)]
    sources = [normalize_source(item)
               for item in _list(data.get("sources"), "sources", max_len=1000)]
    _ensure_unique([(p["id"], p["revision"]) for p in plans], "备份中存在重复的计划 ID/版本")
    _ensure_unique([a["id"] for a in activities], "备份中存在重复的活动 ID")
    _ensure_unique([c["date"] for c in checkins], "备份中存在重复日期的身体自评")
    _ensure_unique([s["id"] for s in sources], "备份中存在重复的来源 ID")
    # Old v1 backups have no space marker. The seeded demo UID identifies them.
    mode = data.get("mode")
    if mode is None:
        mode = "demo" if profile["local_uid"] == "demo-local-profile" else "personal"
    mode = _enum(mode, "mode", ("demo", "personal"))
    if profile["local_uid"] == "demo-local-profile" and mode != "demo":
        raise ValidationError("演示备份不能导入个人区")
    return {
        "kind": "backup", "mode": mode,
        "profile": profile,
        "plans": plans,
        "activities": activities,
        "checkins": checkins,
        "sources": sources,
    }


def _ensure_unique(values, message):
    if len(set(values)) != len(values):
        raise ValidationError(message)


def _legacy_int(value, default=None):
    if value is None or value == "":
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"原型旧数据中的数值无法识别：{value!r}") from exc
    if not math.isfinite(number):
        raise ValidationError("原型旧数据中的数值无效")
    return int(number) if number.is_integer() else number


def convert_legacy(data):
    """Convert the prototype's browser-local export to exchange entities.

    Raw workout descriptions are preserved verbatim in block notes.  No weight,
    set or rep is guessed from free text.
    """
    if not isinstance(data, dict):
        raise ValidationError("迁移文件顶层必须是 JSON 对象")
    mode = data.get("mode")
    if mode not in ("demo", "mine"):
        raise ValidationError("旧版原型文件缺少可识别的 mode（demo 或 mine）")
    raw_plans = data.get("p")
    raw_logs = data.get("log")
    raw_well = data.get("well")
    if not isinstance(raw_plans, dict) or not isinstance(raw_logs, dict) or not isinstance(raw_well, dict):
        raise ValidationError("旧版原型文件缺少 p、log 或 well 数据")
    if len(raw_plans) > 5000 or len(raw_logs) > 10000 or len(raw_well) > 10000:
        raise ValidationError("旧版原型文件记录过多")
    goal = _text(data.get("goal") or "设置你的训练目标", "goal", required=True, max_len=160)
    phase = _text(data.get("phase") or "阶段待确认", "phase", required=True, max_len=120)
    profile = {
        "local_uid": None,
        "goal": goal,
        "phase": phase,
        "timezone": "Asia/Shanghai",
        "venues": "",
        "equipment": "",
        "availability": "",
        "limitations": "",
    }
    type_map = {"力量": "strength", "跑步": "run", "交叉训练": "cross", "休息": "rest"}
    state_map = {"已完成": "completed", "部分完成": "partial", "取消": "cancelled"}
    energy_map = {"充足": "high", "一般": "ok", "疲惫": "low"}
    pain_map = {"无不适": "none", "有不适": "present"}
    warm_map = {"刚好": "just_right", "已喘": "too_breathless", "仍冷": "still_cold",
                "痛": "pain"}
    plans = []
    plan_by_date = {}
    for raw_date, raw_plan in sorted(raw_plans.items()):
        day = _date(raw_date, "旧版日期")
        if not isinstance(raw_plan, dict):
            raise ValidationError(f"{day} 的旧版计划不是对象")
        plan_type = type_map.get(raw_plan.get("type"), "cross" if raw_plan.get("type") else None)
        if plan_type is None:
            raise ValidationError(f"{day} 的旧版课型无法识别：{raw_plan.get('type')!r}")
        plan_id = f"legacy-{day}"
        plan_by_date[day] = plan_id
        if plan_type == "rest":
            plans.append({
                "id": plan_id, "revision": 1, "date": day, "time": None, "type": "rest",
                "title": "休息", "purpose": "", "minutes": 0, "change_reason": "原型旧数据迁移",
                "blocks": [],
            })
            continue
        title = _text(raw_plan.get("name") or raw_plan.get("type"), "旧版课名", required=True,
                      max_len=100)
        minutes = _legacy_int(raw_plan.get("min"), None)
        if not isinstance(minutes, int) or minutes < 1 or minutes > 1440:
            raise ValidationError(f"{day} 的旧版计划分钟无效")
        time_text = _time(raw_plan.get("time"), "旧版时间")
        blocks = []
        for part, source_key, fallback_label in (("warmup", "prep", "01　准备"),
                                                  ("main", "work", "02　主课"),
                                                  ("cooldown", "end", "03　结束")):
            text = raw_plan.get(source_key)
            if text is None:
                continue
            notes = _text(text, f"旧版{fallback_label}内容", max_len=2000)
            if not notes:
                continue
            # minutes are intentionally unknown: prototype free text is not parsed.
            blocks.append({"part": part, "minutes": None,
                           "notes": f"{fallback_label}\n{notes}", "sort_order": len(blocks),
                           "exercises": []})
        plans.append({
            "id": plan_id, "revision": 1, "date": day, "time": time_text, "type": plan_type,
            "title": title, "purpose": _text(raw_plan.get("aim", ""), "旧版训练目的", max_len=1000),
            "minutes": minutes, "change_reason": "原型旧数据迁移", "blocks": blocks,
        })
    checkins = []
    for raw_date, raw in sorted(raw_well.items()):
        day = _date(raw_date, "旧版身体自评日期")
        if not isinstance(raw, dict):
            raise ValidationError(f"{day} 的旧版身体自评不是对象")
        energy = energy_map.get(raw.get("energy"))
        discomfort = pain_map.get(raw.get("pain"))
        if energy is None or discomfort is None:
            raise ValidationError(f"{day} 的旧版身体自评缺少可识别的精力或身体感受")
        hrv_note = _text(raw.get("hrv", ""), "旧版 HRV 备注", max_len=120)
        if hrv_note == "未知":
            hrv_note = ""
        checkins.append({
            "date": day,
            "sleep_hours": _number(_legacy_int(raw.get("hours")), "旧版睡眠", minimum=0,
                                   maximum=24),
            "energy": energy, "stress": None, "discomfort": discomfort,
            "discomfort_parts": "", "fatigue_note": _text(raw.get("fatigue", ""), "旧版疲劳备注",
                                                           max_len=1000),
            "available_minutes": None, "resting_hr": None, "hrv_ms": None, "hrv_note": hrv_note,
            "hr_source": None, "hrv_source": "legacy-self-report" if hrv_note else None,
            "resting_hr_sampled_on": None, "hrv_sampled_on": day if hrv_note else None,
        })
    activities = []
    for raw_date, raw in sorted(raw_logs.items()):
        day = _date(raw_date, "旧版反馈日期")
        if not isinstance(raw, dict):
            raise ValidationError(f"{day} 的旧版反馈不是对象")
        state = raw.get("state")
        if state == "未确认":
            continue
        status = state_map.get(state)
        if status is None:
            raise ValidationError(f"{day} 的旧版完成状态无法识别：{state!r}")
        plan_id = plan_by_date.get(day)
        linked_type = None
        if plan_id:
            candidate = next(p for p in plans if p["id"] == plan_id)
            if candidate["type"] == "rest":
                plan_id = None
            else:
                linked_type = candidate["type"]
        minutes = _legacy_int(raw.get("min"), None) if status != "cancelled" else 0
        if status != "cancelled" and (not isinstance(minutes, int) or minutes < 1):
            raise ValidationError(f"{day} 的旧版反馈缺少有效实际分钟")
        rpe_value = _number(_legacy_int(raw.get("rpe")), "旧版 RPE", minimum=0, maximum=10)
        km_value = _number(_legacy_int(raw.get("km")), "旧版公里", minimum=0, maximum=2000)
        activities.append({
            "id": f"legacy-{day}-log", "plan_id": plan_id, "plan_revision": 1 if plan_id else None,
            "date": day, "started_at": None, "status": status, "minutes": minutes or 0,
            "source": "legacy", "external_id": None,
            "training_type": linked_type,
            "distance_km": km_value, "rpe": rpe_value,
            "warm_feedback": warm_map.get(raw.get("warm")),
            "reason": None,
            "notes": _text(raw.get("note", ""), "旧版反馈备注", max_len=2000),
            "exercises": [],
        })
    sources = [{
        "id": "legacy-prototype", "kind": "legacy", "label": "原型浏览器导出", "last_success_at": None,
        "covers_through": None, "missing_fields": "所有旧版动作原文保留在课表说明中；未解析重量、组次和实际动作。",
        "conflict_status": "ok", "notes": "由旧版 Endurance-Board JSON 迁移，导入前已预览。",
    }]
    return {"kind": "legacy", "legacy_mode": mode, "profile": profile, "plans": plans,
            "activities": activities, "checkins": checkins, "sources": sources}


def normalize_plan_exchange(data):
    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("kind") != PLAN_KIND:
        raise ValidationError("需要 endurance-board-plan v1 训练计划")
    allowed = {"schema_version", "kind", "mode", "timezone", "plans"}
    if set(data) - allowed:
        raise ValidationError("训练计划只能包含计划字段，不能携带档案、反馈或其他数据")
    mode = _enum(data.get("mode"), "mode", ("personal", "demo"))
    tz = _text(data.get("timezone"), "timezone", required=True, max_len=64)
    try:
        resolve_zone(tz)
    except ZoneInfoNotFoundError as exc:
        raise ValidationError("timezone 无效或本机缺少该时区数据") from exc
    raw = _list(data.get("plans"), "plans", max_len=200)
    if not raw:
        raise ValidationError("训练计划至少包含一堂课")
    plans = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"id", "revision", "date", "time", "type", "title", "purpose", "minutes", "change_reason", "blocks"}:
            raise ValidationError("计划课字段不符合交换协议")
        for block in _list(item.get("blocks"), "blocks", max_len=12):
            if not isinstance(block, dict) or set(block) - {"part", "minutes", "notes", "exercises"}:
                raise ValidationError("分段字段不符合交换协议")
            for exercise in _list(block.get("exercises"), "exercises", max_len=40):
                if not isinstance(exercise, dict) or set(exercise) - {"name", "sets", "reps", "kg", "load_mode", "rir", "rest_sec", "notes"}:
                    raise ValidationError("动作字段不符合交换协议")
        if item.get("type") == "rest" and (item.get("blocks") or item.get("minutes", 0) != 0 or item.get("time")):
            raise ValidationError("休息日不能包含训练或开始时间")
        plan = normalize_plan(item)
        if plan["type"] != "rest" and not any(b["part"] == "main" for b in plan["blocks"]):
            raise ValidationError("训练课必须包含主课分段")
        plans.append(plan)
    _ensure_unique([p["id"] for p in plans], "同一计划文件每个 ID 只能出现一次")
    return {"kind": "plan", "mode": mode, "timezone": tz, "plans": plans}


def normalize_summary_request(raw):
    if not isinstance(raw, dict):
        raise ValidationError("周摘要参数无效")
    day = _date(raw.get("date"), "date")
    fields = _list(raw.get("fields", ["training"]), "fields", max_len=len(SUMMARY_FIELDS))
    if any(not isinstance(f, str) or f not in SUMMARY_FIELDS for f in fields):
        raise ValidationError("不支持的周摘要字段")
    return monday_of(day), list(dict.fromkeys(fields))


def detect_and_validate_import(data):
    if isinstance(data, dict) and data.get("kind") == PLAN_KIND:
        return normalize_plan_exchange(data)
    if isinstance(data, dict) and data.get("kind") == EXPORT_KIND:
        return normalize_exchange_bundle(data)
    if isinstance(data, dict) and any(key in data for key in ("p", "log", "well")):
        return convert_legacy(data)
    raise ValidationError("无法识别的 JSON：需要训练计划、完整备份或原型旧格式文件")


def project_for_exchange(profile):
    def read(key):
        if isinstance(profile, dict):
            return profile.get(key)
        try:
            return profile[key]
        except (KeyError, IndexError):
            return None

    return {key: read(key) for key in
            ("local_uid", "goal", "phase", "timezone", "venues", "equipment", "availability",
             "limitations")}


def canonical_activity(activity):
    """Return the comparable, exported activity shape (drop storage timestamps)."""
    keys = ("id", "plan_id", "plan_revision", "date", "started_at", "status", "minutes", "source",
            "external_id", "training_type", "distance_km", "rpe", "warm_feedback", "reason", "notes",
            "exercises")
    result = {key: activity.get(key) for key in keys}
    result["exercises"] = [{k: ex.get(k) for k in
                            ("name", "planned_sets", "actual_sets", "planned_reps", "actual_reps",
                             "planned_kg", "actual_kg", "load_mode", "rir", "rest_sec", "notes")}
                           for ex in (activity.get("exercises") or [])]
    return result


def canonical_plan(plan):
    return {
        "id": plan["id"], "revision": plan["revision"], "date": plan["date"], "time": plan["time"],
        "type": plan["type"], "title": plan["title"], "purpose": plan.get("purpose", ""),
        "minutes": plan["minutes"], "change_reason": plan.get("change_reason", ""),
        "blocks": [
            {"part": b["part"], "minutes": b.get("minutes"), "notes": b.get("notes", ""),
             "exercises": [
                 {k: ex.get(k) for k in ("name", "sets", "reps", "kg", "load_mode", "rir",
                                          "rest_sec", "notes")}
                 for ex in b.get("exercises", [])
             ]}
            for b in plan.get("blocks", [])
        ],
    }


def canonical_checkin(checkin):
    return {key: checkin.get(key) for key in
            ("date", "sleep_hours", "energy", "stress", "discomfort", "discomfort_parts",
             "fatigue_note", "available_minutes", "resting_hr", "hrv_ms", "hrv_note", "hr_source",
             "hrv_source", "resting_hr_sampled_on", "hrv_sampled_on")}


def canonical_source(source):
    return {key: source.get(key) for key in
            ("id", "kind", "label", "last_success_at", "covers_through", "missing_fields",
             "conflict_status", "notes")}
