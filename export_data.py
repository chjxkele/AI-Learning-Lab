"""数据导出（研究者专用，仅服务端执行）。

将实验数据导出为 CSV 文件，便于研究者自行分析。本模块不进行任何统计分析、
不生成课程报告、不虚构数据。

用法：
    python export_data.py --out data/export

导出的 CSV：
    participants.csv       参与者 + 元数据（实验版本/题库版本/模型/AI 累计等待时间）
    stage_records.csv      阶段作答（含迁移题成绩、原始分值、缺失标记、阶段间隔）
    question_responses.csv 逐题作答记录（含标准答案，仅研究者可见）
    ai_messages.csv        AI 对话与调用元数据
    feedback.csv           实验反馈（6 题）
    stage_events.csv       阶段事件（start/submit/timeout/interrupt）
"""

import argparse
import csv
import json
from pathlib import Path

import database as db
import experiment as exp


def _dicts(sql: str, params=()):
    with db.get_conn() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def participants_rows() -> list[dict]:
    rows = _dicts("SELECT * FROM participants ORDER BY start_time ASC")
    for r in rows:
        r["ai_cumulative_wait_seconds"] = exp.get_ai_total_wait_seconds(r["id"])
    return rows


def stage_record_rows() -> list[dict]:
    return _dicts(
        "SELECT * FROM stage_records ORDER BY participant_id ASC, stage ASC"
    )


def question_response_rows() -> list[dict]:
    return _dicts(
        "SELECT * FROM question_responses "
        "ORDER BY participant_id ASC, stage ASC, question_id ASC"
    )


def ai_message_rows() -> list[dict]:
    return _dicts(
        "SELECT * FROM ai_messages ORDER BY participant_id ASC, stage ASC, id ASC"
    )


def feedback_rows() -> list[dict]:
    rows = _dicts("SELECT * FROM feedback ORDER BY submitted_at ASC")
    out = []
    for r in rows:
        d = dict(r)
        try:
            ans = json.loads(d.get("answers_json") or "{}")
        except (ValueError, TypeError):
            ans = {}
        if isinstance(ans, dict):
            for k, v in ans.items():
                d[f"ans_{k}"] = v
        out.append(d)
    return out


def stage_event_rows() -> list[dict]:
    return _dicts(
        "SELECT * FROM stage_events ORDER BY participant_id ASC, id ASC"
    )


_TABLES = [
    ("participants", participants_rows),
    ("stage_records", stage_record_rows),
    ("question_responses", question_response_rows),
    ("ai_messages", ai_message_rows),
    ("feedback", feedback_rows),
    ("stage_events", stage_event_rows),
]


def _write_csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    fieldnames = list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k) for k in fieldnames})


def export_csv(output_dir) -> dict[str, Path]:
    """导出全部数据到 output_dir，返回 {表名: 文件路径}。"""
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    written = {}
    for name, loader in _TABLES:
        path = out / f"{name}.csv"
        _write_csv(path, loader())
        written[name] = path

    return written


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="导出实验数据为 CSV")
    parser.add_argument("--out", default="data/export",
                        help="输出目录（默认 data/export）")
    args = parser.parse_args()

    db.init_db()
    exp.init_experiment()

    files = export_csv(args.out)
    for name, path in files.items():
        print(f"{name}: {path}")
