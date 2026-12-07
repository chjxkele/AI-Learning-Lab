# AI Learning Lab（V0.5 预实验版）

一个异步、匿名、区组随机化的 AI 辅助学习实验平台（Streamlit + SQLite + DeepSeek）。

> **状态：预实验开发版（`questions.json` 中 `formal_ready: false`）。**
> 题库与 AI 实验条件尚未通过真人预实验验收，**不用于正式招募与实验**。
> 本版本不生成统计分析结果与课程报告。

## 实验内容

采用**虚构生态资源转换系统**作为学习主题：

- 生产规则：消耗 2 单位 W 和 1 单位 E，产生 3 单位 B（`2W + E → 3B`）。
- 回收规则：消耗 3 单位 B，产生 1 单位 W 和 1 单位 E（`3B → W + E`）。
- 所有操作按整数次数进行，资源数量不得为负；部分题目具有最低 W 储备约束。

前测使用 X/Y/Z 规则（`3X + 2Y → 4Z`、`4Z → 2X + Y`），与学习阶段不同，作为初始能力控制变量。

## 实验流程

```
知情同意 → 基础信息 → 前测(4min/4题/40分) → 学习任务(10min/5题/50分)
→ 独立后测(7min/6题/60分，后3题为迁移题30分) → 实验反馈(6题) → 实验结束
```

- **异步实验**：参与者可自行选择时间参与，进度通过恢复凭证保存。
- **独立计时**：每名参与者各自计时，以**服务器时间**计算阶段截止时间；刷新或退出页面不会重置计时。
- **区组随机化**：每次生成一组 `[A, B, C]`（固定区组大小 3）并随机打乱，按顺序分配；分配后**实验组不可更改**。
- **AI 条件**：
  - A 组：不使用 AI；
  - B 组：DeepSeek 直接答疑；
  - C 组：DeepSeek 引导式学习。
  - B/C 组使用**相同模型与生成参数**（`temperature=0.3, max_tokens=800`），仅系统提示词不同。
  - **仅学习阶段**允许 B/C 组调用 AI。
- **材料可见性**：前测可查看前测规则（X/Y/Z）；学习阶段可查看正式学习材料（W/E/B）；**独立后测隐藏全部学习材料与平台内 AI 功能**，并要求不使用外部 AI 或辅助工具。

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
| `app.py` | 主应用：完整实验流程、计时倒计时、答题表单、AI 聊天、6 题反馈 |
| `database.py` | 参与者、区组随机化、阶段推进、版本元数据（可配置数据库路径） |
| `experiment.py` | 题目读取、阶段计时、评分、逐题记录、草稿、事件、AI 校验与持久化 |
| `ai_service.py` | DeepSeek 接入（B/C 组提示词、生成参数、错误处理） |
| `export_data.py` | 数据导出（研究者专用，仅服务端执行，不做统计分析） |
| `config.py` | 项目级常量（实验版本号） |
| `ai_demo.py` | 独立调试工具（不读写实验数据库，可随意切换分组） |
| `questions.json` | 学习材料、前测材料、时间限制与题库（全部客观数字题） |
| `data/experiment_dev.db` | 开发测试数据库（**不删除**） |
| `tests/test_experiment.py` | 单元测试（独立临时数据库） |

## 数据记录

- 参与者：实验组、阶段、基础信息、**实验版本 / 题库版本 / 模型**、时间戳。
- 阶段作答：原始作答（`answers_json`）、得分、**原始分值**（`raw_score`）、**迁移题成绩**（`transfer_score`）、**缺失标记**（`missing_count`）、**阶段间隔**（`gap_seconds`，含学习结束→后测开始）、超时标记（`timed_out`）。
- **逐题作答记录**（`question_responses`）：每题原始作答、客观得分、是否迁移题、标准答案（仅研究者可见）。
- AI 交互：对话、模型、响应时间、Token、错误；**AI 累计等待时间**可汇总。
- 反馈：主观难度、自评掌握程度、自信程度、外部工具使用情况、中断情况、建议。
- 事件：start / submit / timeout / interrupt。

## 数据导出

```bash
.venv/Scripts/python export_data.py --out data/export
```

导出 `participants.csv`、`stage_records.csv`、`question_responses.csv`、`ai_messages.csv`、`feedback.csv`、`stage_events.csv`。导出仅汇总原始数据，不进行统计分析。

## 数据与安全

- 参与者恢复凭证仅以 **SHA-256 哈希**存储，数据库中不保存原始凭证。
- API 密钥、参与者数据均被 `.gitignore` 忽略，禁止上传 GitHub。
- 服务端评分，参与者页面**不展示标准答案**；原始作答与原始分值始终保存，不生成虚拟数据。
- 未完成的答题以**草稿**形式持久化，恢复进度后自动回填。
- 仅向 DeepSeek 发送**学习材料**与学习阶段对话，**不发送后测题库、标准答案、前测材料或恢复凭证**。
- 预实验数据与未来正式实验数据隔离（当前为 `data/experiment_dev.db`，`formal_ready=false`）。

## 测试

```bash
.venv/Scripts/python -m unittest discover -s tests -v
```

覆盖：区组随机化与分组固定、版本元数据、进度恢复、作答保存与重复提交、草稿恢复、客观题评分、逐题作答记录、迁移题评分、缺失与原始分值、超时处理、AI 权限（分组/阶段/剩余时间/次数）、AI 累计等待时间、三组完整流程、数据导出、并发创建与并发提交、题库配置完整性。

**测试结果（2026-12-07）：29 个测试全部通过（OK）。**

## 未完成 / 已知限制

- 尚未调用真实 DeepSeek API 进行端到端测试（测试仅覆盖不触网的前置校验与数据持久化）。
- **手机与电脑布局**：应用使用 Streamlit 响应式布局（`layout="centered"`），已在无头模式确认可正常启动并返回 200，但尚未在真实浏览器中逐屏目检移动端/桌面端观感，建议预实验前人工目检。
- 实时倒计时由浏览器 JS 驱动，服务器端超时在「下次交互 / 自动刷新」时强制执行。
- 题目尚未经过真人预实验，存在满分率过高以及迁移题与练习题过于相似的风险。
- 按要求：不生成统计分析结果与课程报告；不进行正式招募；真实数据分析与报告由研究者独立完成。
