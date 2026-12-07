# AI Learning Lab（V0.4）

一个异步、匿名、区组随机化的 AI 辅助学习实验平台（Streamlit + SQLite + DeepSeek）。

> **状态：开发测试版（`questions.json` 中 `formal_ready: false`）。**
> 题库、AI 实验条件与流程尚未全部通过完整测试，**不用于正式招募与实验**。
> 本版本不生成统计分析结果与课程报告。

## 实验流程

```
知情同意 → 基础信息 → 前测(4min) → 学习任务(10min) → 独立后测(7min) → 实验反馈 → 实验结束
```

- **异步实验**：参与者可自行选择时间参与，进度通过恢复凭证保存。
- **独立计时**：每名参与者各自计时，以**服务器时间**计算阶段截止时间；刷新或退出页面不会重置计时。
- **区组随机化**：每次生成一组 `[A, B, C]`（每组 3 或 6 人）并随机打乱，按顺序分配；分配后**实验组不可更改**。
- **AI 条件**：
  - A 组：不使用 AI；
  - B 组：DeepSeek 直接答疑；
  - C 组：DeepSeek 引导式学习。
  - B/C 组使用**相同模型与生成参数**（`temperature=0.3, max_tokens=800`），仅系统提示词不同。
  - **仅学习阶段**允许调用 AI。

## 环境要求

- Python 3.14+
- 依赖：`streamlit`、`openai`、`python-dotenv`（见 `.venv`）

## 安装与配置

```bash
python -m venv .venv
.venv/Scripts/pip install streamlit openai python-dotenv
```

在项目根目录创建 `.env`（**不要提交到 Git**，已被 `.gitignore` 忽略）：

```ini
DEEPSEEK_API_KEY=你的密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

> 模型名可在 `DEEPSEEK_MODEL` 中配置；未配置时默认使用 `deepseek-chat`。
> 未配置 `DEEPSEEK_API_KEY` 时应用仍可启动，但 B/C 组的 AI 调用会报错。

## 启动方式

```bash
.venv/Scripts/streamlit run app.py
```

浏览器访问 `http://localhost:8501`。

## 文件结构

| 文件 | 说明 |
| --- | --- |
| `app.py` | 主应用：完整实验流程、计时倒计时、答题表单、AI 聊天 |
| `database.py` | 参与者、区组随机化、阶段推进（可配置数据库路径） |
| `experiment.py` | 题目读取、阶段计时、评分、草稿、事件记录、AI 校验与持久化 |
| `ai_service.py` | DeepSeek 接入（B/C 组提示词、生成参数、错误处理） |
| `ai_demo.py` | 独立调试工具（不读写实验数据库，可随意切换分组） |
| `questions.json` | 学习材料、时间限制与题库（数字/单选/简答） |
| `data/experiment_dev.db` | 开发测试数据库（**不删除**） |
| `tests/test_experiment.py` | 单元测试（独立临时数据库） |

## 数据与安全

- 参与者恢复凭证仅以 **SHA-256 哈希**存储，数据库中不保存原始凭证。
- API 密钥、参与者数据均被 `.gitignore` 忽略，禁止上传 GitHub。
- 服务端评分，参与者页面**不展示标准答案**；原始作答始终保存，不生成虚拟数据。
- 未完成的答题以**草稿**形式持久化，恢复进度后自动回填。
- AI 对话、调用次数、模型名、响应时间、Token 消耗、接口错误均持久化，刷新不重置。
- 仅向 DeepSeek 发送**学习材料**与学习阶段对话，**不发送后测题库、标准答案或恢复凭证**。

## 测试

```bash
.venv/Scripts/python -m unittest discover -s tests -v
```

覆盖：区组随机化与分组固定、进度恢复、作答保存与重复提交、草稿恢复、超时处理、AI 权限（分组/阶段/剩余时间/次数）、并发创建与并发提交、题库类型完整性。

**测试结果（2026-12-07）：21 个测试全部通过（OK）。**

## 未完成 / 已知限制

- 简答题服务端评分采用**关键词匹配**，属开发用粗略实现，正式实验前需人工校验或改用人工批改。
- 题库为开发用占位内容（`formal_ready: false`），正式题库尚未接入。
- 实时倒计时由浏览器 JS 驱动，服务器端超时在「下次交互 / 自动刷新」时强制执行。
- 未调用真实 DeepSeek API 进行测试（测试仅覆盖不触网的前置校验）。
- 按要求：不生成统计分析结果与课程报告；不进行正式招募。
