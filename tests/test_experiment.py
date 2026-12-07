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
        # 推进阶段后分组不变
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


class TestScoring(ExperimentTestCase):
    def test_scoring_number_questions(self):
        pretest = exp.questions_for_stage(exp.STAGE_PRETEST)
        answers = {"P01": "120", "P02": "90", "P03": "34"}
        self.assertEqual(exp.calculate_score(pretest, answers), 30)

    def test_scoring_partial_and_wrong(self):
        pretest = exp.questions_for_stage(exp.STAGE_PRETEST)
        answers = {"P01": "120", "P02": "0", "P03": "0"}
        self.assertEqual(exp.calculate_score(pretest, answers), 10)

    def test_short_answer_keywords(self):
        short_q = {"id": "X", "type": "short",
                   "answer": ["Q", "F", "E"], "points": 10}
        self.assertEqual(exp.score_question(short_q, "用 Q 乘以 F 得到 E"), 10)
        self.assertEqual(exp.score_question(short_q, "把两个数加起来"), 0)


class TestSubmitAndDraft(ExperimentTestCase):
    def test_submit_saves_and_scores(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST,
                        exp.time_limit_for_stage(exp.STAGE_PRETEST))
        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        ok = exp.submit_stage(pid, exp.STAGE_PRETEST,
                              {"P01": "120", "P02": "90", "P03": "34"},
                              questions, exp.time_limit_for_stage(exp.STAGE_PRETEST))
        self.assertTrue(ok)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertIsNotNone(rec["submitted_at"])
        self.assertEqual(rec["score"], 30)
        self.assertIn("P01", rec["answers_json"])
        self.assertEqual(db.get_participant(pid)["stage"], exp.STAGE_LEARNING)

    def test_duplicate_submit_rejected(self):
        pid, token, group = self._to_pretest()
        exp.start_stage(pid, exp.STAGE_PRETEST,
                        exp.time_limit_for_stage(exp.STAGE_PRETEST))
        questions = exp.questions_for_stage(exp.STAGE_PRETEST)
        self.assertTrue(exp.submit_stage(pid, exp.STAGE_PRETEST,
                                         {"P01": "18", "P02": "62", "P03": "25"},
                                         questions, 240))
        # 第二次提交应被拒绝
        self.assertFalse(exp.submit_stage(pid, exp.STAGE_PRETEST,
                                          {"P01": "18", "P02": "62", "P03": "25"},
                                          questions, 240))

    def test_draft_roundtrip(self):
        pid, token, group = self._to_pretest()
        exp.save_draft(pid, exp.STAGE_PRETEST, {"P01": "18"})
        self.assertEqual(exp.get_draft(pid, exp.STAGE_PRETEST), {"P01": "18"})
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
        ok = exp.submit_stage(pid, exp.STAGE_PRETEST,
                              {"P01": "18", "P02": "62", "P03": "25"},
                              questions, 240)
        self.assertTrue(ok)
        rec = exp.get_stage_record(pid, exp.STAGE_PRETEST)
        self.assertEqual(rec["timed_out"], 1)
        self.assertIsNone(rec["score"])


class TestAiPermissions(ExperimentTestCase):
    def test_group_a_not_allowed(self):
        p = {"group_name": "A"}
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_LEARNING, 100, 0, max_turns=15)
        self.assertFalse(ok)

    def test_learning_stage_only(self):
        p = {"group_name": "B"}
        ok, reason = exp.check_ai_allowed(p, exp.STAGE_PRETEST, 100, 0, 15)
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

    def test_ai_persistence(self):
        pid, token, group = self._new_participant()
        # 手动将参与者置于学习阶段
        with db.get_conn() as conn:
            conn.execute("UPDATE participants SET stage = ? WHERE id = ?",
                         (exp.STAGE_LEARNING, pid))
        exp.log_ai_turn(pid, exp.STAGE_LEARNING, "你好",
                        {"answer": "你好", "model": "test-model",
                         "response_time": 0.1, "input_tokens": 5,
                         "output_tokens": 6})
        self.assertEqual(exp.count_ai_turns(pid, exp.STAGE_LEARNING), 1)
        history = exp.get_ai_history(pid, exp.STAGE_LEARNING)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["role"], "user")
        self.assertEqual(history[1]["role"], "assistant")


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
        answers = {"P01": "18", "P02": "62", "P03": "25"}
        winners = []

        def worker():
            winners.append(exp.submit_stage(pid, exp.STAGE_PRETEST,
                                            answers, questions, 240))

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(sum(winners), 1, "并发提交应只有一个成功")


class TestQuestions(unittest.TestCase):
    def test_questions_load_and_cover_types(self):
        q = exp.load_questions()
        self.assertFalse(q["formal_ready"])
        self.assertEqual(q["time_limits"]["pretest"], 240)
        self.assertEqual(q["time_limits"]["learning"], 600)
        self.assertEqual(q["time_limits"]["posttest"], 420)
        all_q = q["pretest"] + q["learning"] + q["posttest"]
        types = {item["type"] for item in all_q}
        self.assertTrue({"number", "choice"}.issubset(types))
        self.assertTrue(types.issubset({"number", "choice", "short"}))


if __name__ == "__main__":
    unittest.main()
