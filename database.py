"""核心数据库层：参与者、区组随机化、阶段推进。

- 数据库路径可通过环境变量 EXPERIMENT_DB_PATH 覆盖（用于测试）。
- 保留原有 participants / assignments 表结构，新增必要的字段迁移，
  不删除已有数据。
- 所有连接通过 get_conn() 上下文管理器管理，确保提交/回滚并关闭，
  避免 Windows 下文件锁泄漏。
"""

import os
import sqlite3
import secrets
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager

from config import EXPERIMENT_VERSION

# 开发数据库，与未来的正式实验数据隔离
DATA_DIR = Path(__file__).parent / "data"
DATA_DIR.mkdir(exist_ok=True)

_DEFAULT_DB_PATH = DATA_DIR / "experiment_dev.db"

# 允许测试注入独立的临时数据库路径
_db_path: Path | None = None


def set_db_path(path) -> None:
    """覆盖数据库路径（主要用于测试）。传 None 恢复默认路径。"""
    global _db_path
    _db_path = Path(path) if path is not None else None


def get_db_path() -> Path:
    if _db_path is not None:
        return _db_path
    env = os.getenv("EXPERIMENT_DB_PATH")
    if env:
        return Path(env)
    return _DEFAULT_DB_PATH


def now() -> str:
    """服务器当前时间（UTC ISO 字符串）。"""
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(get_db_path(), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def get_conn():
    """返回一个自动提交/回滚并关闭的连接。"""
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def question_version() -> str:
    """读取题库版本号（questions.json 的 version 字段）。读取失败返回空串。"""
    try:
        qpath = Path(__file__).parent / "questions.json"
        with open(qpath, encoding="utf-8") as f:
            return str(json.load(f).get("version", ""))
    except Exception:  # noqa: BLE001
        return ""


def model_name() -> str:
    """当前配置的 DeepSeek 模型名（仅记录，不修改 .env）。"""
    return os.getenv("DEEPSEEK_MODEL") or "deepseek-chat"


def _column_exists(conn, table: str, column: str) -> bool:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(r["name"] == column for r in rows)


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS participants (
                id TEXT PRIMARY KEY,
                token_hash TEXT UNIQUE NOT NULL,
                group_name TEXT NOT NULL,
                stage INTEGER NOT NULL DEFAULT 0,
                start_time TEXT NOT NULL,
                update_time TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS assignments (
                position INTEGER PRIMARY KEY AUTOINCREMENT,
                group_name TEXT NOT NULL,
                used INTEGER NOT NULL DEFAULT 0
            );
            """
        )

        # 为已有数据库补充新字段（不破坏旧数据）
        if not _column_exists(conn, "participants", "consented_at"):
            conn.execute("ALTER TABLE participants ADD COLUMN consented_at TEXT")
        if not _column_exists(conn, "participants", "basic_info_json"):
            conn.execute("ALTER TABLE participants ADD COLUMN basic_info_json TEXT")
        if not _column_exists(conn, "participants", "experiment_version"):
            conn.execute("ALTER TABLE participants ADD COLUMN experiment_version TEXT")
        if not _column_exists(conn, "participants", "question_version"):
            conn.execute("ALTER TABLE participants ADD COLUMN question_version TEXT")
        if not _column_exists(conn, "participants", "model"):
            conn.execute("ALTER TABLE participants ADD COLUMN model TEXT")


def _next_free_slot(conn):
    """返回下一个未分配的实验组槽位（无则返回 None）。"""
    return conn.execute(
        """
        SELECT position, group_name
        FROM assignments
        WHERE used = 0
        ORDER BY position LIMIT 1
        """
    ).fetchone()


def create_participant():
    """创建参与者，分配实验组（随机区组），返回 (id, token, group)。

    区组随机化：每次生成一组 [A, B, C]（固定区组大小 3）并随机打乱顺序，
    按顺序分配给新参与者。分配后分组不可更改。
    """
    conn = connect()

    try:
        conn.execute("BEGIN IMMEDIATE")

        slot = _next_free_slot(conn)

        if slot is None:
            groups = ["A", "B", "C"]
            secrets.SystemRandom().shuffle(groups)

            conn.executemany(
                "INSERT INTO assignments (group_name) VALUES (?)",
                [(g,) for g in groups],
            )

            slot = _next_free_slot(conn)

        participant_id = "P-" + secrets.token_hex(6).upper()
        token = secrets.token_urlsafe(24)
        group = slot["group_name"]

        conn.execute(
            """
            INSERT INTO participants
            (id, token_hash, group_name, stage,
             start_time, update_time, consented_at,
             experiment_version, question_version, model)
            VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?)
            """,
            (
                participant_id,
                hash_token(token),
                group,
                now(),
                now(),
                now(),
                EXPERIMENT_VERSION,
                question_version(),
                model_name(),
            ),
        )

        conn.execute(
            "UPDATE assignments SET used = 1 WHERE position = ?",
            (slot["position"],),
        )

        conn.commit()

        return participant_id, token, group

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def restore_participant(token: str):
    """根据恢复凭证找回参与者（返回 id, group_name, stage 等，不含原始 token）。"""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, group_name, stage, start_time,
                   consented_at, basic_info_json
            FROM participants
            WHERE token_hash = ?
            """,
            (hash_token(token.strip()),),
        ).fetchone()

        return dict(row) if row else None


def get_participant(participant_id: str):
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT id, group_name, stage, start_time,
                   consented_at, basic_info_json, update_time,
                   experiment_version, question_version, model
            FROM participants WHERE id = ?
            """,
            (participant_id,),
        ).fetchone()

        return dict(row) if row else None


def save_basic_info(participant_id: str, info: dict) -> bool:
    """保存基础信息，并将阶段从 0（基础信息）推进到 1（前测）。"""
    with get_conn() as conn:
        result = conn.execute(
            """
            UPDATE participants
            SET basic_info_json = ?, stage = 1, update_time = ?
            WHERE id = ? AND stage = 0
            """,
            (json.dumps(info, ensure_ascii=False), now(), participant_id),
        )
        return result.rowcount == 1


def advance_stage(participant_id: str, expected_stage: int) -> bool:
    """仅当当前阶段等于 expected_stage 时推进一个阶段。"""
    with get_conn() as conn:
        result = conn.execute(
            """
            UPDATE participants
            SET stage = stage + 1, update_time = ?
            WHERE id = ? AND stage = ?
            """,
            (now(), participant_id, expected_stage),
        )

        return result.rowcount == 1


def set_stage(participant_id: str, stage: int) -> bool:
    """直接设置阶段（用于超时等内部推进）。"""
    with get_conn() as conn:
        result = conn.execute(
            """
            UPDATE participants
            SET stage = ?, update_time = ?
            WHERE id = ?
            """,
            (stage, now(), participant_id),
        )
        return result.rowcount == 1
