"""SQLite schema, connection helpers and the deterministic demo dataset."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from .validation import SCHEMA_VERSION, local_date, now_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    local_uid TEXT NOT NULL,
    goal TEXT NOT NULL,
    phase TEXT NOT NULL,
    timezone TEXT NOT NULL,
    venues TEXT NOT NULL DEFAULT '',
    equipment TEXT NOT NULL DEFAULT '',
    availability TEXT NOT NULL DEFAULT '',
    limitations TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id TEXT NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    date TEXT NOT NULL,
    time TEXT,
    type TEXT NOT NULL CHECK (type IN ('strength', 'run', 'cross', 'rest')),
    title TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    minutes INTEGER NOT NULL DEFAULT 0 CHECK (minutes >= 0),
    change_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (id, revision)
);
CREATE INDEX IF NOT EXISTS idx_plans_date ON plans(date);

CREATE TABLE IF NOT EXISTS plan_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    plan_revision INTEGER NOT NULL,
    part TEXT NOT NULL CHECK (part IN ('warmup', 'main', 'cooldown')),
    minutes INTEGER CHECK (minutes IS NULL OR minutes >= 0),
    notes TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (plan_id, plan_revision) REFERENCES plans(id, revision) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_blocks_plan ON plan_blocks(plan_id, plan_revision);

CREATE TABLE IF NOT EXISTS plan_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    block_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    sets INTEGER CHECK (sets IS NULL OR sets >= 1),
    reps INTEGER CHECK (reps IS NULL OR reps >= 1),
    kg REAL CHECK (kg IS NULL OR kg >= 0),
    load_mode TEXT NOT NULL DEFAULT 'total' CHECK (load_mode IN ('total', 'per_side')),
    rir INTEGER CHECK (rir IS NULL OR (rir >= 0 AND rir <= 10)),
    rest_sec INTEGER CHECK (rest_sec IS NULL OR rest_sec >= 0),
    notes TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (block_id) REFERENCES plan_blocks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_exercises_block ON plan_exercises(block_id);

CREATE TABLE IF NOT EXISTS activities (
    id TEXT PRIMARY KEY,
    plan_id TEXT,
    plan_revision INTEGER,
    date TEXT NOT NULL,
    started_at TEXT,
    status TEXT NOT NULL CHECK (status IN ('completed', 'partial', 'cancelled')),
    minutes INTEGER CHECK (minutes IS NULL OR minutes >= 0),
    source TEXT NOT NULL DEFAULT 'manual',
    external_id TEXT,
    training_type TEXT CHECK (training_type IS NULL OR training_type IN ('strength', 'run', 'cross')),
    distance_km REAL CHECK (distance_km IS NULL OR distance_km >= 0),
    rpe REAL CHECK (rpe IS NULL OR (rpe >= 0 AND rpe <= 10)),
    warm_feedback TEXT CHECK (warm_feedback IS NULL OR warm_feedback IN ('just_right', 'too_breathless', 'still_cold', 'pain')),
    reason TEXT CHECK (reason IS NULL OR reason IN ('time', 'body', 'venue', 'schedule', 'other')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_activities_date ON activities(date);
CREATE INDEX IF NOT EXISTS idx_activities_plan ON activities(plan_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_activities_external
    ON activities(source, external_id) WHERE external_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS activity_exercises (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    activity_id TEXT NOT NULL,
    name TEXT NOT NULL,
    planned_sets INTEGER,
    actual_sets INTEGER,
    planned_reps INTEGER,
    actual_reps INTEGER,
    planned_kg REAL,
    actual_kg REAL,
    load_mode TEXT NOT NULL DEFAULT 'total' CHECK (load_mode IN ('total', 'per_side')),
    rir INTEGER,
    rest_sec INTEGER,
    notes TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (activity_id) REFERENCES activities(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_activity_exercises ON activity_exercises(activity_id);

CREATE TABLE IF NOT EXISTS checkins (
    date TEXT PRIMARY KEY,
    sleep_hours REAL CHECK (sleep_hours IS NULL OR (sleep_hours >= 0 AND sleep_hours <= 24)),
    energy TEXT NOT NULL CHECK (energy IN ('high', 'ok', 'low')),
    stress TEXT CHECK (stress IS NULL OR stress IN ('low', 'medium', 'high')),
    discomfort TEXT NOT NULL CHECK (discomfort IN ('none', 'present')),
    discomfort_parts TEXT NOT NULL DEFAULT '',
    fatigue_note TEXT NOT NULL DEFAULT '',
    available_minutes INTEGER CHECK (available_minutes IS NULL OR (available_minutes >= 0 AND available_minutes <= 1440)),
    resting_hr INTEGER,
    hrv_ms REAL,
    hrv_note TEXT NOT NULL DEFAULT '',
    hr_source TEXT,
    hrv_source TEXT,
    resting_hr_sampled_on TEXT,
    hrv_sampled_on TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('manual', 'device', 'import', 'legacy')),
    label TEXT NOT NULL,
    last_success_at TEXT,
    covers_through TEXT,
    missing_fields TEXT NOT NULL DEFAULT '',
    conflict_status TEXT NOT NULL DEFAULT 'ok' CHECK (conflict_status IN ('ok', 'needs_review', 'conflict')),
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS import_previews (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL CHECK (mode IN ('personal', 'demo')),
    payload TEXT NOT NULL,
    source_hint TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL DEFAULT '',
    entity_id TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT ''
);
"""


def connect(path):
    conn = sqlite3.connect(str(path), timeout=15, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 15000")
    return conn


def initialize(path, *, demo=False):
    """Create the schema and seed a brand-new database if necessary."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        initialized = conn.execute("SELECT value FROM meta WHERE key = 'initialized'").fetchone()
        if demo:
            if initialized is None:
                _seed_demo(conn)
        else:
            if initialized is None:
                _seed_personal(conn)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)",
                     (str(SCHEMA_VERSION),))
    finally:
        conn.close()


def insert_audit(conn, action, entity_type="", entity_id="", detail=""):
    conn.execute(
        "INSERT INTO audit_log(at, action, entity_type, entity_id, detail) VALUES(?, ?, ?, ?, ?)",
        (now_iso(), action, entity_type, entity_id, detail),
    )


def _seed_personal(conn):
    stamp = now_iso()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO profile(id, local_uid, goal, phase, timezone, venues, equipment,
                                   availability, limitations, created_at, updated_at)
               VALUES(1, ?, ?, ?, ?, '', '', '', '', ?, ?)""",
            ("local-" + __import__("uuid").uuid4().hex[:12], "设置你的训练目标", "阶段待确认",
             "Asia/Shanghai", stamp, stamp),
        )
        conn.execute(
            """INSERT INTO sources(id, kind, label, last_success_at, covers_through, missing_fields,
                                   conflict_status, notes, updated_at)
               VALUES('manual', 'manual', '手动填写', ?, NULL, '未连接手表；心率与 HRV 为空时保持未知。',
                      'ok', '看板直接保存的本地记录。', ?)""",
            (stamp, stamp),
        )
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('initialized', '1')")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def _ex(name, sets, reps, kg=None, rir=2, rest=90, mode="total", notes=""):
    return {"name": name, "sets": sets, "reps": reps, "kg": kg, "load_mode": mode,
            "rir": rir, "rest_sec": rest, "notes": notes}


def _demo_week_specs():
    return [
        {
            "slug": "upper", "title": "上肢力量", "type": "strength", "minutes": 50, "time": "18:30",
            "purpose": "记录上肢推、拉动作的完成情况。",
            "blocks": [
                {"part": "warmup", "minutes": 8, "notes": "肩背活动 5 分钟，轻重量试做。", "exercises": []},
                {"part": "main", "minutes": 37,
                 "notes": "哑铃卧推、坐姿划船各 3 组 × 10 次，组间休息 90 秒，保留 2 次余力。",
                 "exercises": [_ex("哑铃卧推", 3, 10), _ex("坐姿划船", 3, 10)]},
                {"part": "cooldown", "minutes": 5, "notes": "放松 5 分钟。", "exercises": []},
            ],
        },
        {
            "slug": "easy-run-1", "title": "轻松跑", "type": "run", "minutes": 35, "time": "07:20",
            "purpose": "用能轻松说话的节奏跑。",
            "blocks": [
                {"part": "warmup", "minutes": 5, "notes": "走跑交替 5 分钟。", "exercises": []},
                {"part": "main", "minutes": 25, "notes": "轻松跑 25 分钟，能完整交谈。", "exercises": []},
                {"part": "cooldown", "minutes": 5, "notes": "步行 5 分钟。", "exercises": []},
            ],
        },
        {
            "slug": "lower", "title": "下肢力量", "type": "strength", "minutes": 50, "time": "18:30",
            "purpose": "稳定完成基本动作。",
            "blocks": [
                {"part": "warmup", "minutes": 8, "notes": "动态活动 8 分钟。", "exercises": []},
                {"part": "main", "minutes": 37,
                 "notes": "杯式深蹲、臀桥各 3 组 × 10 次，组间休息 90 秒。",
                 "exercises": [_ex("杯式深蹲", 3, 10), _ex("臀桥", 3, 10)]},
                {"part": "cooldown", "minutes": 5, "notes": "慢走放松。", "exercises": []},
            ],
        },
        {"slug": "rest-1", "title": "休息", "type": "rest", "minutes": 0, "time": None,
         "purpose": "", "blocks": []},
        {
            "slug": "push-pull", "title": "上肢推拉", "type": "strength", "minutes": 45, "time": "18:30",
            "purpose": "以动作质量为主，记录最后一组还剩几次余力。",
            "blocks": [
                {"part": "warmup", "minutes": 8,
                 "notes": "快走 3 分钟，肩背活动 3 分钟，空手试做 2 分钟。", "exercises": []},
                {"part": "main", "minutes": 32,
                 "notes": "上斜哑铃推举 3 × 8，坐姿划船 3 × 10，绳索下压 2 × 12。组间休息 90 秒，重量以保留 2 次余力为准。",
                 "exercises": [_ex("上斜哑铃推举", 3, 8), _ex("坐姿划船", 3, 10), _ex("绳索下压", 2, 12)]},
                {"part": "cooldown", "minutes": 5, "notes": "轻松走，记录实际重量、组数和体感。", "exercises": []},
            ],
        },
        {
            "slug": "easy-run-2", "title": "轻松跑", "type": "run", "minutes": 40, "time": "08:00",
            "purpose": "保持有氧习惯。",
            "blocks": [
                {"part": "warmup", "minutes": 5, "notes": "快走 5 分钟。", "exercises": []},
                {"part": "main", "minutes": 30, "notes": "连续轻松跑 30 分钟，能说完整句子。", "exercises": []},
                {"part": "cooldown", "minutes": 5, "notes": "步行 5 分钟。", "exercises": []},
            ],
        },
        {"slug": "rest-2", "title": "休息", "type": "rest", "minutes": 0, "time": None,
         "purpose": "", "blocks": []},
    ]


def _insert_seed_plan(conn, plan_id, revision, day, spec, stamp, reason="演示样例"):
    conn.execute(
        """INSERT INTO plans(id, revision, date, time, type, title, purpose, minutes, change_reason,
                             created_at, updated_at)
           VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (plan_id, revision, day, spec["time"], spec["type"], spec["title"], spec["purpose"],
         spec["minutes"], reason, stamp, stamp),
    )
    for block_order, block in enumerate(spec["blocks"]):
        cur = conn.execute(
            """INSERT INTO plan_blocks(plan_id, plan_revision, part, minutes, notes, sort_order)
               VALUES(?, ?, ?, ?, ?, ?)""",
            (plan_id, revision, block["part"], block["minutes"], block["notes"], block_order),
        )
        block_id = cur.lastrowid
        for ex_order, ex in enumerate(block.get("exercises", [])):
            conn.execute(
                """INSERT INTO plan_exercises(block_id, name, sets, reps, kg, load_mode, rir, rest_sec,
                                              notes, sort_order)
                   VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (block_id, ex["name"], ex["sets"], ex["reps"], ex["kg"], ex["load_mode"],
                 ex["rir"], ex["rest_sec"], ex.get("notes", ""), ex_order),
            )


def _insert_seed_activity(conn, activity, exercises, exercises_plan, stamp):
    conn.execute(
        """INSERT INTO activities(id, plan_id, plan_revision, date, started_at, status, minutes, source,
                                  external_id, training_type, distance_km, rpe, warm_feedback, reason,
                                  notes, created_at, updated_at)
           VALUES(?, ?, ?, ?, ?, ?, ?, 'manual', NULL, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (activity["id"], activity.get("plan_id"), activity.get("plan_revision"), activity["date"],
         activity.get("started_at"), activity["status"], activity["minutes"], activity.get("training_type"),
         activity.get("distance_km"), activity.get("rpe"), activity.get("warm_feedback"),
         activity.get("reason"), activity.get("notes", ""), stamp, stamp),
    )
    if exercises is None and exercises_plan:
        exercises = []
        for ex in exercises_plan:
            actual_sets = ex["sets"]
            if activity.get("partial_actual_sets"):
                actual_sets = activity["partial_actual_sets"].get(ex["name"], actual_sets)
            exercises.append({
                "name": ex["name"], "planned_sets": ex["sets"], "actual_sets": actual_sets,
                "planned_reps": ex["reps"], "actual_reps": ex["reps"], "planned_kg": ex["kg"],
                "actual_kg": ex["kg"], "load_mode": ex["load_mode"], "rir": ex["rir"],
                "rest_sec": ex["rest_sec"], "notes": "",
            })
    for order, ex in enumerate(exercises or []):
        conn.execute(
            """INSERT INTO activity_exercises(activity_id, name, planned_sets, actual_sets, planned_reps,
                                               actual_reps, planned_kg, actual_kg, load_mode, rir,
                                               rest_sec, notes, sort_order)
               VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (activity["id"], ex["name"], ex.get("planned_sets"), ex.get("actual_sets"),
             ex.get("planned_reps"), ex.get("actual_reps"), ex.get("planned_kg"), ex.get("actual_kg"),
             ex.get("load_mode", "total"), ex.get("rir"), ex.get("rest_sec"), ex.get("notes", ""),
             order),
        )


def _seed_demo(conn):
    """A fixed, fictional four-week sample matching the acceptance scenario."""
    stamp = "2026-10-16T08:00:00+08:00"
    specs = _demo_week_specs()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO profile(id, local_uid, goal, phase, timezone, venues, equipment,
                                   availability, limitations, created_at, updated_at)
               VALUES(1, 'demo-local-profile', '增肌为主，保持跑步能力', '基础期 · 第 4 周', 'Asia/Shanghai',
                      '操场、社区健身角', '哑铃、弹力带、单杠', '工作日 18:30 后 45–60 分钟；周末上午 60 分钟',
                      '无已知伤病限制；如出现疼痛先暂停相关动作。', ?, ?)""",
            (stamp, stamp),
        )
        conn.execute(
            """INSERT INTO sources(id, kind, label, last_success_at, covers_through, missing_fields,
                                   conflict_status, notes, updated_at)
               VALUES('manual-demo', 'manual', '手动记录（演示）', ?, '2026-10-16',
                      '未连接手表；心率与 HRV 保持未知。', 'ok', '虚构演示记录，与个人库隔离。', ?)""",
            (stamp, stamp),
        )
        # Three completed weeks before the scenario week.
        for weeks_back, offset in ((3, -6), (2, 2), (1, -3)):
            monday = (__import__("datetime").date(2026, 10, 12)
                      - __import__("datetime").timedelta(days=7 * weeks_back))
            for index, spec in enumerate(specs):
                day = (monday + __import__("datetime").timedelta(days=index)).isoformat()
                plan_id = f"demo-{day.replace('-', '')}-{spec['slug']}"
                _insert_seed_plan(conn, plan_id, 1, day, spec, stamp)
                if spec["type"] == "rest":
                    continue
                activity = {
                    "id": f"demo-act-{day.replace('-', '')}-{spec['slug']}", "plan_id": plan_id,
                    "plan_revision": 1, "date": day, "status": "completed",
                    "minutes": spec["minutes"] + offset,
                    "training_type": spec["type"],
                    "distance_km": 5.0 if index == 1 else (6.0 if index == 5 else None),
                    "rpe": 3 if spec["type"] == "run" else 6, "warm_feedback": "just_right",
                    "reason": None, "notes": "",
                }
                main = next((b for b in spec["blocks"] if b["part"] == "main"), None)
                exercises_plan = main["exercises"] if main else []
                _insert_seed_activity(conn, activity, None, exercises_plan, stamp)
        # Scenario week: 2026-10-12 (Mon) through 2026-10-18 (Sun).
        monday = __import__("datetime").date(2026, 10, 12)
        current_ids = []
        for index, spec in enumerate(specs):
            day = (monday + __import__("datetime").timedelta(days=index)).isoformat()
            plan_id = f"demo-{day.replace('-', '')}-{spec['slug']}"
            current_ids.append(plan_id)
            _insert_seed_plan(conn, plan_id, 1, day, spec, stamp)
        mon, tue, wed, _thu, fri, sat, _sun = current_ids
        # Monday completed in 48 min.
        _insert_seed_activity(conn, {
            "id": "demo-act-20261012-upper", "plan_id": mon, "plan_revision": 1,
            "date": "2026-10-12", "started_at": "2026-10-12T18:35:00+08:00", "status": "completed",
            "minutes": 48, "training_type": "strength", "distance_km": None, "rpe": 6,
            "warm_feedback": "just_right", "reason": None, "notes": "",
        }, None, specs[0]["blocks"][1]["exercises"], stamp)
        # Tuesday completed in 35 min and 5 km.
        _insert_seed_activity(conn, {
            "id": "demo-act-20261013-easy-run-1", "plan_id": tue, "plan_revision": 1,
            "date": "2026-10-13", "started_at": "2026-10-13T07:22:00+08:00", "status": "completed",
            "minutes": 35, "training_type": "run", "distance_km": 5.0, "rpe": 3,
            "warm_feedback": "just_right", "reason": None, "notes": "",
        }, [], None, stamp)
        # Wednesday partial: 32 min, time-limited, real sets differentiate the last exercise.
        _insert_seed_activity(conn, {
            "id": "demo-act-20261014-lower", "plan_id": wed, "plan_revision": 1,
            "date": "2026-10-14", "started_at": "2026-10-14T18:40:00+08:00", "status": "partial",
            "minutes": 32, "training_type": "strength", "distance_km": None, "rpe": 6,
            "warm_feedback": "just_right", "reason": "time",
            "notes": "临时加班，完成深蹲，臀桥只做了 1 组。",
            "partial_actual_sets": {"杯式深蹲": 3, "臀桥": 1},
        }, None, specs[2]["blocks"][1]["exercises"], stamp)
        # Friday body self-report on the fixed demo day.
        conn.execute(
            """INSERT INTO checkins(date, sleep_hours, energy, stress, discomfort, discomfort_parts,
                                    fatigue_note, available_minutes, resting_hr, hrv_ms, hrv_note,
                                    hr_source, hrv_source, resting_hr_sampled_on, hrv_sampled_on,
                                    created_at, updated_at)
               VALUES('2026-10-16', 7.5, 'ok', 'medium', 'none', '', '腿部略酸，今天只有 45 分钟。',
                      45, NULL, NULL, '', NULL, NULL, NULL, NULL, ?, ?)""",
            (stamp, stamp),
        )
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('initialized', '1')")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise

