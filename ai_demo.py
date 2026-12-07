
import streamlit as st
from ai_service import get_ai_reply, MAX_TURNS

st.set_page_config(
    page_title="AI教学模式测试",
    page_icon="🧠",
    layout="wide"
)

st.title("AI Learning Lab")
st.caption("V0.4 | DeepSeek 教学模式调试工具")

st.warning("仅用于开发测试，不读写实验数据库。")

# 临时测试材料
MATERIAL = """
定义一种新运算：

a ★ b = 2a + 3b

例如：
2 ★ 3 = 2×2 + 3×3 = 13

练习：
计算 4 ★ 5。
"""

group = st.sidebar.radio(
    "选择测试分组",
    ["A", "B", "C"],
    format_func=lambda x: {
        "A": "A组：传统学习",
        "B": "B组：直接答疑",
        "C": "C组：引导学习"
    }[x]
)

if "histories" not in st.session_state:
    st.session_state.histories = {
        "B": [],
        "C": []
    }

if st.sidebar.button("清空测试对话"):
    st.session_state.histories = {
        "B": [],
        "C": []
    }
    st.rerun()

left, right = st.columns([1, 1])

with left:
    st.subheader("统一学习材料")
    st.markdown(MATERIAL)

    st.divider()

    st.subheader("练习任务")

    answer = st.text_input("请输入计算结果")

    if st.button("提交答案"):
        st.info("答案已提交（仅演示）")

with right:

    if group == "A":
        st.subheader("自主学习")
        st.info("当前实验条件不提供AI助手。")

    else:
        st.subheader("AI学习助手")

        history = st.session_state.histories[group]

        turns = sum(
            m["role"] == "user"
            for m in history
        )

        st.caption(
            f"已使用交互次数：{turns}/{MAX_TURNS}"
        )

        for message in history:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])

        question = st.chat_input(
            "请输入你的问题",
            disabled=turns >= MAX_TURNS
        )

        if question:
            try:
                with st.spinner("DeepSeek正在回答..."):
                    result = get_ai_reply(
                        group,
                        history,
                        question,
                        MATERIAL
                    )

                history.extend([
                    {
                        "role": "user",
                        "content": question
                    },
                    {
                        "role": "assistant",
                        "content": result["answer"]
                    }
                ])

                st.session_state.last_result = result
                st.rerun()

            except Exception as e:
                st.error(f"调用失败：{e}")

        if "last_result" in st.session_state:
            result = st.session_state.last_result

            with st.expander("API调试信息"):
                st.write("模型：", result["model"])
                st.write(
                    "响应时间：",
                    result["response_time"],
                    "秒"
                )
                st.write(
                    "输入Token：",
                    result["input_tokens"]
                )
                st.write(
                    "输出Token：",
                    result["output_tokens"]
                )
