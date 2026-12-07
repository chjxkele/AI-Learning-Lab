"""实验流程层：题目、阶段计时、作答评分、草稿恢复、事件记录、AI 交互持久化。

阶段约定（与 database.participants.stage 对齐）：
    0 基础信息
    1 前测     (计时 240s)
    2 学习任务 (计时 600s，B/C 组允许 AI)
    3 独立后测 (计时 420s)
    4 实验反馈
    5 实验结束

所有计时均以服务器时间（UTC）计算截止时间，刷新页面不会重置计时。
"""

import json
from pathlib import Path
from datetime import datetime, timezone, timedelta

from database import get_conn

QUESTION_PATH = Path(__file__).parent / "questions.json"

# 阶段常量
STAGES = ["基础信息", "前测", "学习任务", "独立后测", "实验反馈", "实验结束"]

STAGE_BASIC = 0
STAGE_PRETEST = 1
STAGE_LEARNING = 2
STAGE_POSTTEST = 3
STAGE_FEEDBACK = 4
STAGE_DONE = 5

TIMED_STAGES = {STAGE_PRETEST, STAGE_LEARNING, STAGE_POSTTEST}

# 阶段 -> questions.json 中的 section 键
STAGE_SECTION = {
    STAGE_PRETEST: "pretest",
    STAGE_LEARNING: "learning",
    STAGE_POSTTEST: "posttest",
}

# 阶段 -> questions.json time_limits 中的键
STAGE_TIME_KEY = {
    STAGE_PRETEST: "pretest",
    STAGE_LEARNING: "learning",
    STAGE_POSTTEST: "posttest",
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------- 题目加载

def load_questions() -> dict:
    with open(QUESTION_PATH, encoding="utf-8") as f:
        return json.load(f)


def get_material() -> str:
    return load_questions().get("material", "")


def get_time_limits() -> dict:
    return load_questions().get("time_limits", {})


def questions_for_stage(stage: int) -> list:
    key = STAGE_SECTION.get(stage)
    if not key:
        return []
    return list(load_questions().get(key, []))


def time_limit_for_stage(stage: int) -> float | None:
    key = STAGE_TIME_KEY.get(stage)
    if not key:
        return None
    value = get_time_limits().get(key)
    if value is None:
        return None
    return float(value)


def is_formal_ready() -> bool:
    return bool(load_questions().get("formal_ready", False))


# ---------------------------------------------------------------- 建表

def init_experiment() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stage_records (
                participant_id TEXT NOT NULL,
                stage INTEGER NOT NULL,
                started_at TEXT NOT NULL,
                deadline_at TEXT,
                submitted_at TEXT,
                duration_seconds REAL,
                answers_json TEXT,
                score REAL,
                time_limit_seconds REAL,
                timed_out INTEGER DEFAULT 0,
                PRIMARY KEY (participant_id, stage)
            );

            CREATE TABLE IF NOT EXISTS drafts (
                participant_id TEXT NOT NULL,
                stage INTEGER NOT NULL,
                answers_json TEXT NOT NULL,
                saved_at TEXT NOT NULL,
                PRIMARY KEY (participant_id, stage)
            );

            CREATE TABLE IF NOT EXISTS stage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_id TEXT NOT NULL,
                stage INTEGER NOT NULL,
                event_type TEXT NOT NULL,
                occurred_at TEXT NOT NULL,
                detail TEXT
            );

            CREATE TABLE IF NOT EXISTS ai_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_id TEXT NOT NULL,
                stage INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                model TEXT,
                response_time REAL,
                input_tokens INTEGER,
                output_tokens INTEGER,
                error TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS feedback (
                participant_id TEXT PRIMARY KEY,
                answers_json TEXT NOT NULL,
                submitted_at TEXT NOT NULL
            );
            """
        )

        # 为可能已存在的旧 stage_records 表补充列
        cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(stage_records)")
        }
        if "deadline_at" not in cols:
            conn.execute("ALTER TABLE stage_records ADD COLUMN deadline_at TEXT")
        if "time_limit_seconds" not in cols:
            conn.execute(
                "ALTER TABLE stage_records ADD COLUMN time_limit_seconds REAL"
            )
        if "timed_out" not in cols:
            conn.execute(
                "ALTER TABLE stage_records ADD COLUMN timed_out INTEGER DEFAULT 0"
            )


# ---------------------------------------------------------------- 事件记录

def _record_event(conn, participant_id: str, stage: int, event_type: str,
                  detail: str | None = None) -> None:
    conn.execute(
        """
        INSERT INTO stage_events
        (participant_id, stage, event_type, occurred_at, detail)
        VALUES (?, ?, ?, ?, ?)
        """,
        (participant_id, stage, event_type, utc_now().isoformat(), detail),
    )


def record_event(participant_id: str, stage: int, event_type: str,
                 detail: str | None = None) -> None:
    with get_conn() as conn:
        _record_event(conn, participant_id, stage, event_type, detail)


# ---------------------------------------------------------------- 阶段计时

def start_stage(participant_id: str, stage: int,
                time_limit: float | None = None) -> None:
    """标记阶段开始。首次进入写入 started_at 与 deadline_at，重复调用不会重置。"""
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")

        participant = conn.execute(
            "SELECT stage FROM participants WHERE id = ?",
            (participant_id,),
        ).fetchone()

        if not participant or participant["stage"] != stage:
            raise ValueError("当前实验阶段不正确")

        started = utc_now()
        deadline = (
            (started + timedelta(seconds=time_limit)).isoformat()
            if time_limit is not None
            else None
        )

        conn.execute(
            """
            INSERT OR IGNORE INTO stage_records
            (participant_id, stage, started_at, deadline_at, time_limit_seconds)
            VALUES (?, ?, ?, ?, ?)
            """,
            (participant_id, stage, started.isoformat(), deadline, time_limit),
        )

        # 若记录已存在但缺少 deadline（历史数据），补写
        conn.execute(
            """
            UPDATE stage_records
            SET deadline_at = COALESCE(deadline_at, ?),
                time_limit_seconds = COALESCE(time_limit_seconds, ?)
            WHERE participant_id = ? AND stage = ?
            """,
            (deadline, time_limit, participant_id, stage),
        )

        _record_event(conn, participant_id, stage, "start")


def get_stage_record(participant_id: str, stage: int):
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM stage_records
            WHERE participant_id = ? AND stage = ?
            """,
            (participant_id, stage),
        ).fetchone()

        return dict(row) if row else None


def _parse_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def get_remaining_seconds(participant_id: str, stage: int) -> float | None:
    """根据服务器时间计算剩余秒数。已提交返回 0；无记录返回 None。"""
    record = get_stage_record(participant_id, stage)
    if not record:
        return None

    if record["submitted_at"]:
        return 0.0

    deadline = record.get("deadline_at")
    if not deadline:
        return None

    remaining = (_parse_dt(deadline) - utc_now()).total_seconds()
    return max(0.0, remaining)


def get_elapsed_seconds(participant_id: str, stage: int) -> float:
    record = get_stage_record(participant_id, stage)
    if not record:
        return 0.0
    if record["submitted_at"]:
        return float(record["duration_seconds"] or 0.0)
    return max(0.0, (utc_now() - _parse_dt(record["started_at"])).total_seconds())


# ---------------------------------------------------------------- 草稿

def save_draft(participant_id: str, stage: int, answers: dict) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO drafts (participant_id, stage, answers_json, saved_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(participant_id, stage) DO UPDATE SET
                answers_json = excluded.answers_json,
                saved_at = excluded.saved_at
            """,
            (
                participant_id,
                stage,
                json.dumps(answers, ensure_ascii=False),
                utc_now().isoformat(),
            ),
        )


def get_draft(participant_id: str, stage: int) -> dict:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT answers_json FROM drafts
            WHERE participant_id = ? AND stage = ?
            """,
            (participant_id, stage),
        ).fetchone()

        if not row:
            return {}
        try:
            data = json.loads(row["answers_json"])
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}


def clear_draft(participant_id: str, stage: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM drafts WHERE participant_id = ? AND stage = ?",
            (participant_id, stage),
        )


# ---------------------------------------------------------------- 评分

def _norm(value) -> str:
    return str(value).strip()


def score_question(question: dict, answer) -> float:
    qtype = question.get("type", "number")
    points = float(question.get("points", 0))

    if qtype == "number":
        try:
            actual = float(answer)
            expected = float(question["answer"])
            tolerance = float(question.get("tolerance", 1e-6))
        except (TypeError, ValueError, KeyError):
            return 0.0
        return points if abs(actual - expected) <= tolerance else 0.0

    if qtype == "choice":
        options = list(question.get("options", []))
        try:
            idx = options.index(answer)
        except (ValueError, TypeError):
            return 0.0
        return points if idx == int(question["answer"]) else 0.0

    if qtype == "short":
        keywords = question.get("answer")
        if isinstance(keywords, str):
            keywords = [keywords]
        keywords = [k for k in keywords if k]
        text = _norm(answer).lower()
        if not text:
            return 0.0
        if all(_norm(k).lower() in text for k in keywords):
            return points
        return 0.0

    return 0.0


def calculate_score(questions: list, answers: dict) -> float:
    return round(
        sum(score_question(q, answers.get(q["id"], "")) for q in questions),
        4,
    )


# ---------------------------------------------------------------- 提交 / 超时

def submit_stage(participant_id: str, stage: int, answers: dict,
                 questions: list, time_limit: float | None = None) -> bool:
    """提交阶段作答。服务端评分并保存原始作答，防止重复提交。"""
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")

        participant = conn.execute(
            "SELECT stage FROM participants WHERE id = ?",
            (participant_id,),
        ).fetchone()

        if not participant or participant["stage"] != stage:
            return False

        record = conn.execute(
            """
            SELECT * FROM stage_records
            WHERE participant_id = ? AND stage = ?
            """,
            (participant_id, stage),
        ).fetchone()

        if not record or record["submitted_at"]:
            return False

        started = _parse_dt(record["started_at"])
        submitted = utc_now()
        duration = max(0.0, (submitted - started).total_seconds())

        timed_out = int(
            time_limit is not None and duration > time_limit
        )

        score = calculate_score(questions, answers)
        if timed_out:
            # 超时作答保留原始记录，但不计入正常得分
            score = None

        conn.execute(
            """
            UPDATE stage_records
            SET submitted_at = ?,
                duration_seconds = ?,
                answers_json = ?,
                score = ?,
                timed_out = ?
            WHERE participant_id = ? AND stage = ?
            """,
            (
                submitted.isoformat(),
                duration,
                json.dumps(answers, ensure_ascii=False),
                score,
                timed_out,
                participant_id,
                stage,
            ),
        )

        conn.execute(
            """
            UPDATE participants
            SET stage = stage + 1, update_time = ?
            WHERE id = ? AND stage = ?
            """,
            (submitted.isoformat(), participant_id, stage),
        )

        conn.execute(
            "DELETE FROM drafts WHERE participant_id = ? AND stage = ?",
            (participant_id, stage),
        )

        _record_event(conn, participant_id, stage, "submit")

        return True


def finalize_timeout(participant_id: str, stage: int,
                     questions: list, time_limit: float | None = None) -> bool:
    """超时处理：保留草稿作答作为原始记录，标记 timed_out，并推进阶段。"""
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")

        participant = conn.execute(
            "SELECT stage FROM participants WHERE id = ?",
            (participant_id,),
        ).fetchone()

        if not participant or participant["stage"] != stage:
            return False

        record = conn.execute(
            """
            SELECT * FROM stage_records
            WHERE participant_id = ? AND stage = ?
            """,
            (participant_id, stage),
        ).fetchone()

        if not record or record["submitted_at"]:
            return False

        draft_row = conn.execute(
            "SELECT answers_json FROM drafts "
            "WHERE participant_id = ? AND stage = ?",
            (participant_id, stage),
        ).fetchone()
        try:
            draft = json.loads(draft_row["answers_json"]) if draft_row else {}
        except (ValueError, TypeError):
            draft = {}
        if not isinstance(draft, dict):
            draft = {}

        deadline = record["deadline_at"]
        submitted_at = deadline or utc_now().isoformat()
        duration = (
            time_limit if time_limit is not None
            else (utc_now() - _parse_dt(record["started_at"])).total_seconds()
        )

        conn.execute(
            """
            UPDATE stage_records
            SET submitted_at = ?,
                duration_seconds = ?,
                answers_json = ?,
                score = NULL,
                timed_out = 1
            WHERE participant_id = ? AND stage = ?
            """,
            (
                submitted_at,
                duration,
                json.dumps(draft, ensure_ascii=False),
                participant_id,
                stage,
            ),
        )

        conn.execute(
            """
            UPDATE participants
            SET stage = stage + 1, update_time = ?
            WHERE id = ? AND stage = ?
            """,
            (utc_now().isoformat(), participant_id, stage),
        )

        conn.execute(
            "DELETE FROM drafts WHERE participant_id = ? AND stage = ?",
            (participant_id, stage),
        )

        _record_event(conn, participant_id, stage, "timeout")

        return True


def record_interrupt(participant_id: str, stage: int) -> None:
    """记录参与者中途退出（保存进度并退出）的中断事件。"""
    record_event(participant_id, stage, "interrupt")


# ---------------------------------------------------------------- 反馈

def submit_feedback(participant_id: str, answers: dict) -> bool:
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")

        participant = conn.execute(
            "SELECT stage FROM participants WHERE id = ?",
            (participant_id,),
        ).fetchone()

        if not participant or participant["stage"] != STAGE_FEEDBACK:
            return False

        conn.execute(
            """
            INSERT OR REPLACE INTO feedback
            (participant_id, answers_json, submitted_at)
            VALUES (?, ?, ?)
            """,
            (
                participant_id,
                json.dumps(answers, ensure_ascii=False),
                utc_now().isoformat(),
            ),
        )

        conn.execute(
            """
            UPDATE participants
            SET stage = stage + 1, update_time = ?
            WHERE id = ? AND stage = ?
            """,
            (utc_now().isoformat(), participant_id, STAGE_FEEDBACK),
        )

        return True


# ---------------------------------------------------------------- AI 交互

def check_ai_allowed(participant: dict, stage: int,
                     remaining_seconds: float | None,
                     turns: int, max_turns: int) -> tuple[bool, str]:
    """服务端校验：分组、阶段、剩余时间与调用次数。"""
    group = participant["group_name"]
    if group not in ("B", "C"):
        return False, "当前实验条件不允许使用AI。"
    if stage != STAGE_LEARNING:
        return False, "仅学习阶段允许使用AI。"
    if remaining_seconds is not None and remaining_seconds <= 0:
        return False, "学习阶段已结束，无法继续使用AI。"
    if turns >= max_turns:
        return False, "已达到AI交互次数上限。"
    return True, ""


def get_ai_history(participant_id: str, stage: int) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT role, content FROM ai_messages
            WHERE participant_id = ? AND stage = ?
            ORDER BY id ASC
            """,
            (participant_id, stage),
        ).fetchall()

        return [{"role": r["role"], "content": r["content"]} for r in rows]


def count_ai_turns(participant_id: str, stage: int) -> int:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS n FROM ai_messages
            WHERE participant_id = ? AND stage = ? AND role = 'user'
            """,
            (participant_id, stage),
        ).fetchone()
        return int(row["n"])


def log_ai_turn(participant_id: str, stage: int, question: str,
                result: dict) -> None:
    """持久化一轮成功的 AI 交互（用户消息 + 助手回复及调用元数据）。"""
    ts = utc_now().isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO ai_messages
            (participant_id, stage, role, content, created_at)
            VALUES (?, ?, 'user', ?, ?)
            """,
            (participant_id, stage, question, ts),
        )
        conn.execute(
            """
            INSERT INTO ai_messages
            (participant_id, stage, role, content, model, response_time,
             input_tokens, output_tokens, error, created_at)
            VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, NULL, ?)
            """,
            (
                participant_id,
                stage,
                result["answer"],
                result.get("model"),
                result.get("response_time"),
                result.get("input_tokens"),
                result.get("output_tokens"),
                ts,
            ),
        )


def log_ai_error(participant_id: str, stage: int, question: str,
                 error: str) -> None:
    """持久化一轮失败的 AI 交互（保留原始问题与错误信息）。"""
    ts = utc_now().isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO ai_messages
            (participant_id, stage, role, content, created_at)
            VALUES (?, ?, 'user', ?, ?)
            """,
            (participant_id, stage, question, ts),
        )
        conn.execute(
            """
            INSERT INTO ai_messages
            (participant_id, stage, role, content, error, created_at)
            VALUES (?, ?, 'assistant', ?, ?, ?)
            """,
            (participant_id, stage, "[AI调用失败]", error, ts),
        )
