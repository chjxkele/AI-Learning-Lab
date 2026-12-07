"""AI Learning Lab 主应用（Streamlit）。

V0.5 预实验流程：
    知情同意 → 基础信息 → 前测(4min/4题) → 学习任务(10min/5题)
    → 独立后测(7min/6题) → 实验反馈(6题) → 实验结束。

异步实验、参与者独立计时；计时以服务器时间为准，刷新/退出不会重置；
支持恢复凭证与答题草稿恢复。
"""

import json
from datetime import datetime, timezone

import streamlit as st
import streamlit.components.v1 as components

import database as db
import experiment as exp
from ai_service import get_ai_reply, MAX_TURNS

st.set_page_config(
    page_title="AI Learning Lab",
    page_icon="🧠",
    layout="centered",
)

db.init_db()
exp.init_experiment()

# ---------------------------------------------------------------- 工具函数


def _iso_to_epoch_ms(iso: str) -> int:
    dt = datetime.fromisoformat(iso)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def render_countdown(deadline_iso: str) -> None:
    """实时倒计时（客户端 JS，截止时间由服务器计算并嵌入）。"""
    if not deadline_iso:
        return
    epoch_ms = _iso_to_epoch_ms(deadline_iso)
    html = f"""
    <div style="display:flex;align-items:center;gap:10px;font-family:-apple-system,Segoe UI,sans-serif;">
      <span style="font-size:15px;color:#555;">剩余时间</span>
      <span id="cd" style="font-size:30px;font-weight:700;font-family:ui-monospace,Menlo,monospace;"></span>
    </div>
    <script>
      (function(){{
        var deadline = {epoch_ms};
        var el = document.getElementById('cd');
        function fmt(s){{
          if (s < 0) s = 0;
          var m = Math.floor(s / 60);
          var ss = Math.floor(s % 60);
          return (m < 10 ? '0' : '') + m + ':' + (ss < 10 ? '0' : '') + ss;
        }}
        function tick(){{
          var left = Math.floor((deadline - Date.now()) / 1000);
          if (left <= 0){{
            el.textContent = '00:00';
            el.style.color = '#d32f2f';
            setTimeout(function(){{ window.parent.location.reload(); }}, 1200);
          }} else {{
            el.textContent = fmt(left);
            el.style.color = left <= 60 ? '#e65100' : '#1a1a1a';
            setTimeout(tick, 500);
          }}
        }}
        tick();
      }})();
    </script>
    """
    components.html(html, height=52)


def _widget_key(pid: str, qid: str) -> str:
    return f"ans_{pid}_{qid}"


def render_question_form(pid: str, stage: int, questions: list):
    """渲染题目表单，返回 (answers, all_answered, missing_ids)。

    首次进入从数据库草稿恢复默认值；每次渲染后自动把当前作答保存为草稿。
    """
    draft = exp.get_draft(pid, stage)
    answers = {}

    for q in questions:
        qid = q["id"]
        key = _widget_key(pid, qid)
        qtype = q.get("type", "number")

        if qtype == "number":
            val = st.text_input(
                q["question"],
                key=key,
                value=str(draft.get(qid, "")),
                placeholder="请输入数字",
            )
        elif qtype == "choice":
            options = list(q.get("options", []))
            draft_val = draft.get(qid)
            idx = options.index(draft_val) if draft_val in options else None
            val = st.radio(
                q["question"],
                options=options,
                key=key,
                index=idx,
            )
        else:  # short
            val = st.text_area(
                q["question"],
                key=key,
                value=str(draft.get(qid, "")),
                height=110,
                placeholder="请简要作答",
            )

        answers[qid] = val

    # 自动保存草稿（支持刷新/退出后恢复）
    exp.save_draft(pid, stage, answers)

    missing = []
    for q in questions:
        qid = q["id"]
        val = answers.get(qid)
        qtype = q.get("type", "number")
        if qtype == "number":
            try:
                float(str(val).strip())
            except (TypeError, ValueError):
                missing.append(qid)
        elif qtype == "choice":
            if val is None or str(val).strip() == "":
                missing.append(qid)
        else:
            if not str(val).strip():
                missing.append(qid)

    return answers, (len(missing) == 0), missing


def render_submit_controls(pid: str, stage: int, questions: list,
                           answers: dict, all_answered: bool, missing: list,
                           submit_label: str) -> None:
    """保存草稿 + 提交按钮 + 未完成提示（计时阶段与学习阶段共用）。"""
    col1, col2 = st.columns([1, 3])
    with col1:
        if st.button("保存草稿", use_container_width=True):
            exp.save_draft(pid, stage, answers)
            st.success("草稿已保存。")
    with col2:
        if st.button(
            submit_label,
            type="primary",
            disabled=not all_answered,
            use_container_width=True,
        ):
            ok = exp.submit_stage(
                pid, stage, answers, questions,
                exp.time_limit_for_stage(stage),
            )
            if ok:
                st.rerun()
            else:
                st.error("提交失败，请刷新页面。")

    if missing:
        st.warning(f"还有 {len(missing)} 题未完成。")


def timed_stage_page(pid: str, stage: int, section_title: str) -> None:
    """计时阶段（前测/学习/后测）通用流程。"""
    questions = exp.questions_for_stage(stage)
    limit = exp.time_limit_for_stage(stage)

    try:
        exp.start_stage(pid, stage, limit)
    except ValueError:
        st.error("阶段状态异常，请刷新页面。")
        st.stop()

    remaining = exp.get_remaining_seconds(pid, stage)

    # 服务端超时判定
    if remaining is not None and remaining <= 0:
        exp.finalize_timeout(pid, stage, questions, limit)
        st.rerun()

    record = exp.get_stage_record(pid, stage)

    st.subheader(section_title)
    if limit:
        render_countdown(record["deadline_at"])

    st.divider()

    answers, all_answered, missing = render_question_form(pid, stage, questions)

    render_submit_controls(pid, stage, questions, answers,
                           all_answered, missing, "提交本阶段作答")


# ---------------------------------------------------------------- 退出处理


def handle_exit(pid: str) -> None:
    p = db.get_participant(pid)
    if p and p["stage"] in exp.TIMED_STAGES:
        rec = exp.get_stage_record(pid, p["stage"])
        if rec and not rec["submitted_at"]:
            exp.record_interrupt(pid, p["stage"])
    st.session_state.pop("participant_id", None)
    st.session_state.pop("new_token", None)
    st.rerun()


# ---------------------------------------------------------------- 页面


st.title("🧠 AI Learning Lab")

if not exp.is_formal_ready():
    st.warning("开发测试环境，请勿用于正式实验。")

# 已登录参与者
pid = st.session_state.get("participant_id")

if pid:
    participant = db.get_participant(pid)

    if participant is None:
        st.session_state.pop("participant_id", None)
        st.rerun()

    stage = participant["stage"]
    group = participant["group_name"]

    if not exp.is_formal_ready():
        # 仅开发环境展示；正式实验隐藏分组
        st.caption(f"开发环境：实验分组 {group}")

    if "new_token" in st.session_state:
        st.warning("请妥善保存下方恢复凭证，退出后可用它继续实验。")
        st.code(st.session_state.new_token)

    st.divider()

    st.progress(min(stage / len(exp.STAGES), 1.0))
    st.subheader(exp.STAGES[min(stage, len(exp.STAGES) - 1)])

    # ---- 0 基础信息 ----
    if stage == exp.STAGE_BASIC:
        st.markdown("请填写以下基础信息。")

        with st.form("basic_info_form"):
            age = st.selectbox("年龄范围", ["18岁以下", "18-25岁", "26-35岁", "36-45岁", "46岁以上"])
            education = st.selectbox("最高学历", ["高中及以下", "大专", "本科", "硕士", "博士及以上"])
            used_ai = st.selectbox("是否使用过 AI 学习工具", ["是", "否"])
            familiarity = st.slider("对本实验主题（生态资源转换）的熟悉程度", 1, 5, 3)
            submitted = st.form_submit_button("提交并进入前测", type="primary", use_container_width=True)

        if submitted:
            info = {
                "age": age,
                "education": education,
                "used_ai": used_ai,
                "familiarity": familiarity,
            }
            if db.save_basic_info(pid, info):
                st.rerun()
            else:
                st.error("提交失败，请刷新页面。")

    # ---- 1 前测 ----
    elif stage == exp.STAGE_PRETEST:
        st.info("请独立完成本阶段题目，不得使用 AI 或其他辅助工具。")

        try:
            exp.start_stage(pid, stage, exp.time_limit_for_stage(stage))
        except ValueError:
            st.error("阶段状态异常，请刷新页面。")
            st.stop()

        remaining = exp.get_remaining_seconds(pid, stage)
        if remaining is not None and remaining <= 0:
            exp.finalize_timeout(
                pid, stage,
                exp.questions_for_stage(stage),
                exp.time_limit_for_stage(stage),
            )
            st.rerun()

        record = exp.get_stage_record(pid, stage)

        st.subheader("前测（4 分钟）")
        render_countdown(record["deadline_at"])

        st.divider()
        st.markdown("### 前测材料")
        st.info(exp.get_pretest_material())
        st.divider()

        questions = exp.questions_for_stage(stage)
        answers, all_answered, missing = render_question_form(pid, stage, questions)
        render_submit_controls(pid, stage, questions, answers,
                               all_answered, missing, "提交本阶段作答")

    # ---- 2 学习任务 ----
    elif stage == exp.STAGE_LEARNING:
        material = exp.get_material()
        questions = exp.questions_for_stage(stage)
        limit = exp.time_limit_for_stage(stage)

        try:
            exp.start_stage(pid, stage, limit)
        except ValueError:
            st.error("阶段状态异常，请刷新页面。")
            st.stop()

        remaining = exp.get_remaining_seconds(pid, stage)
        if remaining is not None and remaining <= 0:
            exp.finalize_timeout(pid, stage, questions, limit)
            st.rerun()

        record = exp.get_stage_record(pid, stage)

        st.subheader("学习任务（10 分钟）")
        render_countdown(record["deadline_at"])

        st.divider()

        st.markdown("### 学习材料")
        st.info(material)

        st.divider()

        st.markdown("### 学习任务题目")
        answers, all_answered, missing = render_question_form(pid, stage, questions)

        render_submit_controls(pid, stage, questions, answers,
                               all_answered, missing, "提交学习任务")

        # ---- AI 学习助手（仅 B/C 组，仅学习阶段）----
        if group in ("B", "C"):
            st.divider()
            st.markdown("### AI 学习助手")

            turns = exp.count_ai_turns(pid, stage)
            allowed, reason = exp.check_ai_allowed(
                participant, stage, remaining, turns, MAX_TURNS
            )
            st.caption(f"已使用交互次数：{turns}/{MAX_TURNS}")

            history = exp.get_ai_history(pid, stage)
            for message in history:
                with st.chat_message(message["role"]):
                    st.markdown(message["content"])

            question = st.chat_input(
                "请输入你的问题",
                disabled=not allowed,
            )

            if question and allowed:
                try:
                    with st.spinner("AI 正在回答..."):
                        result = get_ai_reply(
                            group, history, question, material
                        )
                    exp.log_ai_turn(pid, stage, question, result)
                    st.rerun()
                except Exception as e:
                    exp.log_ai_error(pid, stage, question, str(e))
                    st.error("AI 服务暂时不可用，请稍后重试。")

            if not allowed:
                st.info(reason)
        else:
            st.info("请独立完成本阶段题目。")

    # ---- 3 独立后测 ----
    elif stage == exp.STAGE_POSTTEST:
        st.info("请独立完成本阶段题目，不得查看学习材料、使用模拟器、平台内或外部 AI 及其他辅助工具。")
        timed_stage_page(pid, stage, "独立后测（7 分钟）")

    # ---- 4 实验反馈 ----
    elif stage == exp.STAGE_FEEDBACK:
        st.markdown("感谢完成实验！请填写以下反馈（不计分）。")

        with st.form("feedback_form"):
            difficulty = st.slider(
                "1. 你认为本次学习任务的难度如何？（1=非常简单，5=非常困难）",
                1, 5, 3,
            )
            mastery = st.slider(
                "2. 你认为自己掌握实验规则的程度如何？（1=完全没有掌握，5=完全掌握）",
                1, 5, 3,
            )
            confidence = st.slider(
                "3. 你对自己独立完成测试的信心如何？（1=没有信心，5=非常有信心）",
                1, 5, 3,
            )
            external_tools = st.radio(
                "4. 是否使用了实验平台规定之外的 AI、资料或其他辅助工具？",
                ["没有", "有", "不确定或不愿回答"],
                index=None,
            )
            interrupted = st.radio(
                "5. 实验过程中是否受到外界干扰或中途离开？",
                ["没有", "有"],
                index=None,
            )
            comment = st.text_area("6. 对实验过程有什么建议？（选填）", height=120)
            submitted = st.form_submit_button("提交反馈并结束实验", type="primary", use_container_width=True)

        if submitted:
            feedback = {
                "difficulty": difficulty,
                "mastery": mastery,
                "confidence": confidence,
                "external_tools": external_tools,
                "interrupted": interrupted,
                "comment": comment,
            }
            if exp.submit_feedback(pid, feedback):
                st.rerun()
            else:
                st.error("提交失败，请刷新页面。")

    # ---- 5 实验结束 ----
    elif stage >= exp.STAGE_DONE:
        st.success("实验已全部完成，感谢您的参与！")
        st.write("您可以关闭本页面。")

    # 退出按钮（所有阶段可用）
    st.divider()
    if st.button("保存进度并退出"):
        handle_exit(pid)

# 未登录参与者
else:
    st.subheader("AI 辅助学习实验平台")

    st.write("您可以自行选择时间参与实验，进度将通过恢复凭证保存。")

    col1, col2, col3 = st.columns(3)
    col1.metric("实验时长", "约 25 分钟")
    col2.metric("开放周期", "7 天")
    col3.metric("参与方式", "匿名")

    st.divider()

    st.markdown("### 实验知情同意")
    st.markdown(
        """
        - 实验参与完全自愿。
        - 不收集姓名和学号。
        - 实验将记录答题、时间及 AI 交互信息。
        - 实验中的 AI 对话将发送给第三方模型服务（DeepSeek）。
        - 参与者可以随时退出。
        """
    )

    consent = st.checkbox("我已阅读并同意参与实验")

    if st.button(
        "首次参加实验",
        disabled=not consent,
        use_container_width=True,
    ):
        new_pid, token, group = db.create_participant()
        st.session_state.participant_id = new_pid
        st.session_state.new_token = token
        st.rerun()

    st.divider()

    st.markdown("### 恢复实验进度")

    token = st.text_input("请输入实验恢复凭证", type="password")

    if st.button("恢复实验", use_container_width=True):
        participant = db.restore_participant(token)

        if participant:
            st.session_state.participant_id = participant["id"]
            st.rerun()
        else:
            st.error("凭证无效，请检查后重新输入。")
