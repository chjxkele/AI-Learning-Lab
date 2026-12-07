"""实验平台单元测试。

使用独立的临时数据库（不触碰开发数据库），通过 database.set_db_path 注入。
运行：python -m unittest discover -s tests -v
"""

import os
import tempfile
import threading
import unittest
from pathlib import Path

import database as db
import experiment as exp

# 标准答案（全部客观数字题，每题 10 分）
PRETEST_ANSWERS = {"P01": "7", "P02": "3", "P03": "1", "P04": "4"}
LEARNING_ANSWERS = {"L01": "6", "L02": "12", "L03": "3", "L04": "5", "L05": "12"}
POSTTEST_ANSWERS = {"T01": "5", "T02": "4", "T03": "2",
                    "T04": "6", "T05": "12", "T06": "9"}


class ExperimentTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        db.set_db_path(Path(self._tmp.name) / "test.db")
        db.init_db()
        exp.init_experiment()

    def tearDown(self):
        db.set_db_path(None)
        self._tmp.cleanup()

    # ---- 辅助 ----
    def _new_participant(self):
        pid, token, group = db.create_participant()
        return pid, token, group

    def _to_pretest(self):
        """创建参与者并推进到前测阶段（stage 1）。"""
        pid, token, group = self._new_participant()
        ok = db.save_basic_info(pid, {"age": "18-25岁"})
        self.assertTrue(ok)
        return pid, token, group

    def _submit_stage(self, pid, stage, answers):
        exp.start_stage(pid, stage, exp.time_limit_for_stage(stage))
        questions = exp.questions_for_stage(stage)
        ok = exp.submit_stage(pid, stage, answers, questions,
                              exp.time_limit_for_stage(stage))
        self.assertTrue(ok)
        return questions

    def _run_full_flow(self, pid, group):
        """跑完整流程，返回分组。用于测试三组完整流程。"""
        self.assertTrue(db.save_basic_info(pid, {"age": "18-25岁"}))
        self._submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS)
        self._submit_stage(pid, exp.STAGE_LEARNING, LEARNING_ANSWERS)
        self._submit_stage(pid, exp.STAGE_POSTTEST, POSTTEST_ANSWERS)
        ok = exp.submit_feedback(pid, {
            "difficulty": 3, "mastery": 4, "confidence": 4,
            "external_tools": "没有", "interrupted": "没有", "comment": "",
        })
        self.assertTrue(ok)
        return group


class TestRandomization(ExperimentTestCase):
    def test_groups_are_balanced_and_valid(self):
        groups = [self._new_participant()[2] for _ in range(30)]
        self.assertTrue(set(groups).issubset({"A", "B", "C"}))
        self.assertEqual(groups.count("A"), 10)
        self.assertEqual(groups.count("B"), 10)
        self.assertEqual(groups.count("C"), 10)

    def test_group_is_fixed_after_assignment(self):
        pid, token, group = self._new_participant()
        p = db.get_participant(pid)
        self.assertEqual(p["group_name"], group)
        db.save_basic_info(pid, {"age": "x"})
        p2 = db.get_participant(pid)
        self.assertEqual(p2["group_name"], group)


class TestRestore(ExperimentTestCase):
    def test_restore_returns_same_stage(self):
        pid, token, group = self._to_pretest()
        restored = db.restore_participant(token)
        self.assertEqual(restored["id"], pid)
        self.assertEqual(restored["stage"], exp.STAGE_PRETEST)
        self.assertEqual(restored["group_name"], group)

    def test_restore_invalid_token(self):
        self.assertIsNone(db.restore_participant("not-a-real-token"))


class TestMetadata(ExperimentTestCase):
    def test_metadata_recorded(self):
        pid, token, group = self._new_participant()
        p = db.get_participant(pid)
        self.assertEqual(p["experiment_version"], "0.5")
        self.assertEqual(p["question_version"], "v0.5")
        self.assertIn(p["model"], ("deepseek-chat", os.getenv("DEEPSEEK_MODEL", ""),))


class TestScoring(ExperimentTestCase):
    def test_scoring_number_questions(self):
        pretest = exp.questions_for_stage(exp.STAGE_PRETEST)
        self.assertEqual(exp.calculate_score(pretest, PRETEST_ANSWERS), 40)

    def test_scoring_partial_and_wrong(self):
        pretest = exp.questions_for_stage(exp.STAGE_PRETEST)
        answers = {"P01": "7", "P02": "0", "P03": "0", "P04": "0"}
        self.assertEqual(exp.calculate_score(pretest, answers), 10)

    def test_transfer_score(self):
        posttest = exp.questions_for_stage(exp.STAGE_POSTTEST)
        self.assertEqual(exp.calculate_transfer_score(posttest, POSTTEST_ANSWERS), 30)
        # 只做对迁移题的一部分
        answers = {"T04": "6", "T05": "0", "T06": "9"}
        self.assertEqual(exp.calculate_transfer_score(posttest, answers), 20)

    def test_short_answer_keywords(self):
        short_q = {"id": "X", "type": "short",
                   "answer": ["Q", "F", "E"], "points": 10}
        self.assertEqual(exp.score_question(short_q, "用 Q 乘以 F 得到 E"), 10)
        self.assertEqual(exp.score_question(short_q, "把两个数加起来"), 0)


class TestSubmitAndDraft(ExperimentTestCase):
    def test_submit_saves_and_scores(self):
        pid, token, group = self._to_pretest()
        questions = self._submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertIsNotNone(rec["submitted_at"])
        self.assertEqual(rec["score"], 40)
        self.assertEqual(rec["raw_score"], 40)
        self.assertEqual(rec["missing_count"], 0)
        self.assertIn("P01", rec["answers_json"])
        self.assertEqual(db.get_participant(pid)["stage"], exp.STAGE_LEARNING)

    def test_question_responses_recorded(self):
        pid, token, group = self._to_pretest()
        self._submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS)
        rows = exp.get_question_responses(pid)
        self.assertEqual(len(rows), 4)
        by_id = {r["question_id"]: r for r in rows}
        self.assertEqual(by_id["P01"]["answer"], "7")
        self.assertEqual(by_id["P01"]["score"], 10)
        self.assertEqual(by_id["P01"]["expected"], "7")

    def test_missing_marked_and_raw_score_kept(self):
        pid, token, group = self._to_pretest()
        answers = {"P01": "7", "P02": "3", "P03": "", "P04": "4"}
        self._submit_stage(pid, exp.STAGE_PRETEST, answers)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertEqual(rec["missing_count"], 1)
        self.assertEqual(rec["raw_score"], 30)  # P03 未作答
        self.assertEqual(rec["score"], 30)

    def test_duplicate_submit_rejected(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST,
                        exp.time_limit_for_stage(exp.STAGE_PRETEST))
        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        self.assertTrue(exp.submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS,
                                         questions, 240))
        self.assertFalse(exp.submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS,
                                          questions, 240))

    def test_draft_roundtrip(self):
        pid, token, group = self._to_pretest()
        exp.save_draft(pid, exp.STAGE_PRETEST, {"P01": "7"})
        self.assertEqual(exp.get_draft(pid, exp.STAGE_PRETEST), {"P01": "7"})
        exp.clear_draft(pid, exp.STAGE_PRETEST)
        self.assertEqual(exp.get_draft(pid, exp.STAGE_PRETEST), {})


class TestTimeout(ExperimentTestCase):
    def _force_expired(self, pid, stage):
        from datetime import timedelta
        with db.get_conn() as conn:
            conn.execute(
                "UPDATE stage_records SET started_at = ?, deadline_at = ? "
                "WHERE participant_id = ? AND stage = ?",
                (
                    (exp.utc_now() - timedelta(seconds=1000)).isoformat(),
                    (exp.utc_now() - timedelta(seconds=500)).isoformat(),
                    pid,
                    stage,
                ),
            )

    def test_timeout_detected_and_finalized(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST,
                        exp.time_limit_for_stage(exp.STAGE_PRETEST))
        self._force_expired(pid, exp.STAGE_PRETEST)
        self.assertLessEqual(exp.get_remaining_seconds(pid, exp.STAGE_PRETEST), 0)

        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        ok = exp.finalize_timeout(pid, exp.STAGE_PRETEST, questions, 240)
        self.assertTrue(ok)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertEqual(rec["timed_out"], 1)
        self.assertIsNone(rec["score"])
        self.assertEqual(db.get_participant(pid)["stage"], exp.STAGE_LEARNING)

    def test_submit_after_limit_marks_timed_out(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST, 240)
        self._force_expired(pid, exp.STAGE_PRETEST)
        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        ok = exp.submit_stage(pid, exp.STAGE_PRETEST, PRETEST_ANSWERS,
                              questions, 240)
        self.assertTrue(ok)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertEqual(rec["timed_out"], 1)
        self.assertIsNone(rec["score"])
        self.assertEqual(rec["raw_score"], 40)  # 原始分值仍保留


class TestAiPermissions(ExperimentTestCase):
    def test_group_a_not_allowed(self):
        p = {"group_name": "A"}
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 100, 0, max_turns=15)
        self.assertFalse(ok)

    def test_learning_stage_only(self):
        p = {"group_name": "B"}
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_PRETEST, 100, 0, 15)
        self.assertFalse(ok)
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_POSTTEST, 100, 0, 15)
        self.assertFalse(ok)
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 100, 0, 15)
        self.assertTrue(ok)

    def test_time_and_turn_limits(self):
        p = {"group_name": "C"}
        ok, _ = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 0, 0, 15)
        self.assertFalse(ok)
        ok, _ = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 50, 15, 15)
        self.assertFalse(ok)
        ok, _ = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 50, 14, 15)
        self.assertTrue(ok)

    def test_ai_persistence_and_wait_time(self):
        pid, token, group = self._new_participant()
        with db.get_conn() as conn:
            conn.execute("UPDATE participants SET stage = ? WHERE id = ?",
                         (exp.STAGE_LEARNING, pid))
        exp.log_ai_turn(pid, exp.STAGE_LEARNING, "你好",
                        {"answer": "你好", "model": "test-model",
                         "response_time": 1.5, "input_tokens": 5,
                         "output_tokens": 6})
        exp.log_ai_turn(pid, exp.STAGE_LEARNING, "再问",
                        {"answer": "好", "model": "test-model",
                         "response_time": 2.5, "input_tokens": 3,
                         "output_tokens": 2})
        self.assertEqual(exp.count_ai_turns(pid, exp.STAGE_LEARNING), 2)
        self.assertEqual(exp.get_ai_total_wait_seconds(pid), 4.0)
        history = exp.get_ai_history(pid, exp.STAGE_LEARNING)
        self.assertEqual(len(history), 4)


class TestAiServiceGuards(unittest.TestCase):
    """不触达真实 API 的前置校验。"""

    def test_group_a_rejected(self):
        from ai_service import get_ai_reply
        with self.assertRaises(PermissionError):
            get_ai_reply("A", [], "问题", "材料")

    def test_empty_question_rejected(self):
        from ai_service import get_ai_reply
        with self.assertRaises(ValueError):
            get_ai_reply("B", [], "   ", "材料")


class TestFullFlow(ExperimentTestCase):
    def test_three_groups_full_flow(self):
        """三组完整流程：阶段推进、评分、迁移题、逐题记录、阶段间隔。"""
        # 一个区组 = A/B/C 各一
        participants = [self._new_participant() for _ in range(3)]
        groups = sorted(p[2] for p in participants)
        self.assertEqual(groups, ["A", "B", "C"])

        for pid, token, group in participants:
            self._run_full_flow(pid, group)

            self.assertEqual(db.get_participant(pid)["stage"], exp.STAGE_DONE)

            # 逐题作答记录：4 + 5 + 6
            rows = exp.get_question_responses(pid)
            self.assertEqual(len(rows), 15)

            # 后测成绩与迁移题
            post = exp.get_stage_record(pid, exp.STAGE_POSTTEST)
            self.assertEqual(post["score"], 60)
            self.assertEqual(post["transfer_score"], 30)
            self.assertEqual(post["raw_score"], 60)

            # 学习结束 → 后测开始的间隔已记录
            self.assertIsNotNone(post["gap_seconds"])
            self.assertGreaterEqual(post["gap_seconds"], 0)

            # AI 权限按分组区分
            p = db.get_participant(pid)
            if group == "A":
                ok, _ = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 100, 0, 15)
                self.assertFalse(ok)
            else:
                ok, _ = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 100, 0, 15)
                self.assertTrue(ok)
                ok, _ = exp.check_ai_allowed(p, exp.STAGE_POSTTEST, 100, 0, 15)
                self.assertFalse(ok)

    def test_posttest_hides_transfer_from_material(self):
        """后测不含迁移标记缺失：后 3 题应为 transfer。"""
        posttest = exp.questions_for_stage(exp.STAGE_POSTTEST)
        transfer_ids = {q["id"] for q in exp.transfer_questions(posttest)}
        self.assertEqual(transfer_ids, {"T04", "T05", "T06"})


class TestExport(ExperimentTestCase):
    def test_export_csv_writes_all_tables(self):
        import export_data
        pid, token, group = self._new_participant()
        self._run_full_flow(pid, group)
        exp.log_ai_turn(pid, exp.STAGE_LEARNING, "你好",
                        {"answer": "好", "model": "m", "response_time": 1.0,
                         "input_tokens": 1, "output_tokens": 1})

        out_dir = Path(self._tmp.name) / "export"
        files = export_data.export_csv(out_dir)

        for name in ("participants", "stage_records", "question_responses",
                     "ai_messages", "feedback", "stage_events"):
            self.assertTrue((out_dir / f"{name}.csv").exists(), name)

        # participants.csv 应包含版本元数据与 AI 累计等待时间
        participants = export_data.participants_rows()
        self.assertEqual(len(participants), 1)
        self.assertEqual(participants[0]["experiment_version"], "0.5")
        self.assertEqual(participants[0]["question_version"], "v0.5")
        self.assertEqual(participants[0]["ai_cumulative_wait_seconds"], 1.0)

        # question_responses.csv 逐题记录
        qr = export_data.question_response_rows()
        self.assertEqual(len(qr), 15)

        # stage_records 含迁移题成绩与阶段间隔
        sr = {r["stage"]: r for r in export_data.stage_record_rows()}
        self.assertEqual(sr[exp.STAGE_POSTTEST]["transfer_score"], 30)
        self.assertIsNotNone(sr[exp.STAGE_POSTTEST]["gap_seconds"])


class TestConcurrency(ExperimentTestCase):
    def test_concurrent_create_no_duplicate_slot(self):
        results = []
        errors = []

        def worker():
            try:
                results.append(self._new_participant())
            except Exception as e:  # noqa: BLE001
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(len(errors), 0)
        ids = [r[0] for r in results]
        self.assertEqual(len(ids), len(set(ids)), "参与者 ID 不应重复")

    def test_concurrent_submit_single_winner(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST, 240)
        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        winners = []

        def worker():
            winners.append(exp.submit_stage(pid, exp.STAGE_PRETEST,
                                            PRETEST_ANSWERS, questions, 240))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(sum(winners), 1, "并发提交应只有一个成功")


class TestQuestions(unittest.TestCase):
    def test_questions_load_and_config(self):
        q = exp.load_questions()
        self.assertFalse(q["formal_ready"])
        self.assertEqual(q["version"], "v0.5")
        self.assertEqual(q["time_limits"]["pretest"], 240)
        self.assertEqual(q["time_limits"]["learning"], 600)
        self.assertEqual(q["time_limits"]["posttest"], 420)

        self.assertEqual(len(q["pretest"]), 4)
        self.assertEqual(len(q["learning"]), 5)
        self.assertEqual(len(q["posttest"]), 6)

        all_q = q["pretest"] + q["learning"] + q["posttest"]
        self.assertTrue(all(t["type"] == "number" for t in all_q))
        # 每题 10 分
        self.assertTrue(all(t["points"] == 10 for t in all_q))

    def test_transfer_flags(self):
        q = exp.load_questions()
        posttest = q["posttest"]
        transfer_ids = {t["id"] for t in posttest if t.get("transfer")}
        self.assertEqual(transfer_ids, {"T04", "T05", "T06"})


if __name__ == "__main__":
    unittest.main()
