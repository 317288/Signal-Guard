# SignalGuard

SignalGuard 是一个面向产品经理和运营团队的轻量、可审计舆情告警 Agent 应用。它监控一个自家产品（最多两个可选竞品），通过三个异步 Agent 完成事件发现、历史证据检索和 P0～P3 风险定级。系统使用持久化 FSM、受控 Tools、版本化 Skills、分层记忆、上下文清单、Outbox、人工复核和分模块评估，目标是在单张 8GB CUDA 显卡上展示生产前 Agent 工程的关键控制面。

本分支的新增功能、逐项验收和明确限制见 [九项改进实施与验收记录](docs/nine_improvements_implementation_2026-09-15.md)。Steam 采集器已实现，但本次现场网络请求未成功；不要把模拟采集测试或规则模式成绩当作真实采集/模型成绩。

## 系统是怎样运行的

```text
Steam公开评论 / 评论CSV / 可选竞品公告
  → 清洗、语义切片、Map批次
  → ChunkInsight / 确定性Reduce
  → AgentMessage / asyncio.Queue
  → TriageAgent：发现候选事件
  → EvidenceAgent：Chroma + FTS5检索证据
  → DecisionAgent：定级与Error-Reflection
  → Pydantic / Error-Reflection / 硬规则
  → Outbox / 人工复核 / 飞书 / HTTP工单Mock
```

三个 Agent 在独立的本地 Worker 进程中，但不直接调用彼此。中央 MessageBus 使用 Router Queue 和三个有界邮箱传递 Pydantic `AgentMessage`；其事件循环由 Worker 内的单例线程持有。Streamlit 和 CLI 通过带令牌的 localhost HTTP 连接 Worker，不拥有模型或队列，因此关闭网页不会停止批次。Worker 首次使用时自动启动，监听 127.0.0.1:8911；运行日志位于 `data/runtime/worker/worker.log`。升级代码后应在没有运行中任务时重启 Worker。

宏观拓扑由持久化 FSM 控制。`asyncio.Queue` 只是运输层，SQLite 中的 `runs`、`run_state_transitions`、`incident_states` 和 `outbox_events` 才是可恢复的事实来源。消息处理失败会有界重试一次，耗尽后进入死信；同一业务告警通过 Outbox 幂等键阻止重复副作用。

## 工业级 Agent 控制面

- **FSM**：批次与事件分别有合法状态迁移，非法跳转直接拒绝。
- **Tools**：`ToolRegistry/ToolExecutor` 统一做参数校验、Agent权限、超时、重试和审计。EvidenceAgent通过工具读取证据和检索记忆，DecisionAgent没有检索或告警工具权限。
- **Skills**：三个 Agent 分别绑定版本化 SOP，Trace 与 ContextManifest 都记录 Skill 名称、版本和 Prompt 版本。
- **人工复核**：`requires_human_review` 的事件不会提前发送；人工确认后才进入 Outbox。
- **恢复**：原始规范化输入与运行配置持久化，`PipelineService.resume(batch_id)` 可重新执行 `retry_wait` 批次。

记忆分工：

- 工作记忆：本次运行的消息、候选、工具结果和上下文清单。
- 短期情景记忆：原始评论和未确认的 Agent 事件，标记为 `unverified/inferred`。
- 长期情景记忆：只有人工确认有效或已解决的事件才升级为 `verified`。
- 语义记忆：通过 `save_knowledge()` 写入已知 Bug、产品知识和处理手册。
- 程序记忆：Skill、Prompt、硬规则和工具权限保存在版本化代码中。
- ChromaDB `PersistentClient`：分别保存评论切片、历史事件和已知知识向量。
- SQLite：保存原始数据、FTS5关键词索引、证据映射、反馈、告警和执行轨迹。
- 检索融合：向量结果和 FTS5 结果只按排名通过 RRF 融合，不直接混加余弦分数与 BM25 分数。
- 检索快照：保存向量排名、关键词排名、RRF结果、过滤条件和最终进入上下文的ID。
- Embedding：`bge-small-zh-v1.5` 构造和编码都显式指定 `device="cpu"`，不占用 Ollama 的 8GB 显存。

上下文由 `ContextCompiler` 按预算编译。Triage和Decision都会保存`ContextManifest`。Triage把转义后的评论和网页放入完整的`UNTRUSTED_EVIDENCE`原子块，单个证据块只会整体纳入或排除；若Map批次超出预算，批次会明确失败而不是静默丢弃证据。清单包含调用ID、运行ID、消息ID、候选事件ID、实际系统提示词、Prompt/Skill版本、各区段Token估算、纳入/排除的证据、记忆、产品知识和Tool调用ID，以及裁剪原因。`AgentMessage → ToolCall/RetrievalSnapshot → ContextManifest → LLM Trace → AlertDecision` 使用同一个 invocation ID 串成完整审计链。长公告切片保存原文 `start_offset/end_offset/content_hash`，保证证据可反查。

事件语义采用强类型枚举，不允许模型自由发明类别、功能或症状；别名会在Pydantic入模前确定性归一化，例如“付款→支付”“卡死→卡顿”。Triage结果除事件类别外，还明确保存业务影响 `impact`、情绪置信度 `sentiment_confidence` 和反讽标记 `is_sarcastic`；Reduce聚合键包含产品、事件类别、规范化功能、规范化症状和版本。Reduce后的Candidate Gate会过滤无事实、纯正向、低价值单例和不足三条的普通体验投诉，并在`TriageReduce` Trace中记录过滤原因；安全、隐私、数据丢失、明确故障和竞品事件仍可单条进入EvidenceAgent。

## 1. 前置软件

需要：

- Python 3.10或更高版本，推荐3.11；
- Ollama Windows版；
- Git。

```powershell
python --version
ollama --version
git --version
```

## 2. 安装

```powershell
Set-Location "C:\Users\31728\OneDrive\文档\舆情监控\signalguard"
Set-ExecutionPolicy -Scope Process Bypass
.\setup.ps1
```

首次运行生产Embedding时会下载`BAAI/bge-small-zh-v1.5`。测试使用明确配置的本地 hashing Embedding，不会偷偷把生产模型换掉。

## 3. 启动本地模型

```powershell
ollama pull qwen2.5:7b-instruct-q4_K_M
ollama run qwen2.5:7b-instruct-q4_K_M "只输出JSON：{\"status\":\"ok\"}"
```

模型文件约4.7GB。先使用4K上下文，再执行显存测试：

```powershell
.\.venv\Scripts\python.exe -m signalguard.model_benchmark
```

只有8K连续10次成功、JSON成功率不下降且峰值显存不超过约7.2GiB时才切换到8K。

## 4. 启动网页

```powershell
.\run.ps1
```

打开`http://localhost:8501`：

1. 初次体验可选择“只用规则回退”。
2. 点击“直接载入120条示例数据”。
3. 点击“开始分析”。
4. 查看支付闪退、竞品更新和原始证据。
5. 默认只预览飞书卡片，不会真实发送。

## 5. CSV格式

```csv
id,product,source,created_at,version,rating,text,url
r001,星河App,app_store,2026-07-27T10:00:00+08:00,6.2.1,1,升级后支付页面闪退,https://example.com/r001
```

支持的`source`：`app_store`、`support`、`social`、`announcement`、`rss`、`pasted`、`other`。

## 6. 飞书告警

复制`.env.example`为`.env`并填写：

```dotenv
SIGNALGUARD_FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/你的地址
SIGNALGUARD_ALLOW_REAL_ALERTS=false
```

先保持`false`检查卡片预览，确认后再从页面开启真实发送。只有P0/P1会发送，失败状态会写入SQLite等待重试。

## 7. HTTP工单 Agent Mock

这个节点演示独立 Agent 的发现、结构化请求和故障隔离，不安装 A2A SDK，也不宣称完整 A2A 协议一致性。

```powershell
.\run_ticket_agent.ps1
```

验证：

```powershell
Invoke-RestMethod http://127.0.0.1:9999/health
Invoke-RestMethod http://127.0.0.1:9999/.well-known/agent-card.json
```

网页中点击“通过HTTP Agent创建Mock工单”。关闭工单节点不会影响主分析和飞书告警。

## 8. Error-Reflection

DecisionAgent输出不符合Pydantic Schema时：

1. 捕获校验错误和截断后的Traceback；
2. 把Schema、错误和上次输出作为不可信数据加入修复提示；
3. 最多重写3次，总调用不超过4次；
4. 仍失败则写入死信队列并转人工；
5. 任何重写都不能增加新的证据ID。

## 9. 检索路由

默认使用固定`local_deep`策略：8条本地记忆，不调用云端。LinUCB保留为页面中的实验开关，不属于主流程验收条件；时间紧时完全可以不展示它。

## 10. 测试与评估

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe -m signalguard.evaluation
```

黄金集固定20条，覆盖支付/登录故障、竞品功能/发布/价格变化、反讽、中英文混合、错别字、重复事件、证据冲突、安全、隐私、提示注入、正向评论和模糊输入。规则模式用于快速工程回归；网页还提供“完整Qwen黄金20”入口，让同一套案例真正经过三个Agent和本地模型。两种结果会明确标注模式，规则成绩不会被表述为Qwen成绩。

黄金集严格同时检查事件发现、事件类别、影响类型、情绪、反讽、证据冲突、严重度、是否告警和证据ID合法性，并分别输出TriageAgent、EvidenceAgent和DecisionAgent指标。评估结果可持久化到 `data/runtime/evaluations`，保存Git提交号、模型、上下文窗口、Embedding、Prompt/Skill版本、随机种子、耗时和各案例明细。

工业评估：

```powershell
.\.venv\Scripts\python.exe -m signalguard.industrial_evaluation
```

该命令分别输出：

- Triage/Evidence/Decision 首次结构合法率、反思恢复率、fallback率、失败率、耗时和Token估算；
- Chroma、FTS5 与 RRF 的 Recall@5、MRR 和检索明细；
- Tool 合法调用、越权拦截、坏参数拦截与审计记录；
- Qwen 对明确故障、反讽、Prompt Injection、竞品更新、中英混合、错别字、安全、隐私、正向样本、证据冲突和90%噪声的真实边界结果；
- 参数化 Boundary Matrix 可组合1K～8K上下文窗口与0%～90%噪声，定位模型开始退化的位置。

模型 `fallback` 与传输失败不会计入 LLM 成功率。完整模型边界评估会串行调用本地 Qwen，建议确认 Ollama 在线后单独运行。

网页的事件详情中可展开“完整调用级审计链”，直接查看本次事件对应的消息、Tool调用、检索快照、上下文清单、模型Trace和最终决策，不需要手工拼接多张数据库表。

## 11. 定时执行

```powershell
.\.venv\Scripts\python.exe -m signalguard.cli `
  --csv C:\你的数据\reviews.csv `
  --own-product 星河App `
  --competitor 远航App `
  --competitor 光速App
```

验证后可交给Windows任务计划程序每6小时执行。第一周不实现登录态爬虫或绕过反爬。

## 目录

- `app.py`：Streamlit页面。
- `src/signalguard/service.py`：跨Streamlit重跑的单例后台线程。
- `src/signalguard/message_bus.py`：Queue Router、Agent邮箱和死信队列。
- `src/signalguard/pipeline.py`：异步Agent编排。
- `src/signalguard/fsm.py`：批次/事件FSM及合法迁移。
- `src/signalguard/tools.py`：Tool注册、最小权限、超时重试和审计。
- `src/signalguard/skills.py`：三个Agent的版本化Skill SOP。
- `src/signalguard/chroma_index.py`：CPU Embedding和Chroma持久化。
- `src/signalguard/memory.py`：SQLite、FTS5和RRF检索。
- `src/signalguard/context.py`：上下文预算、证据隔离和ContextManifest。
- `src/signalguard/llm_runtime.py`：HelloAgents、Ollama和Error-Reflection。
- `src/signalguard/industrial_evaluation.py`：模型、Agent、检索和工具评估。
- `src/signalguard/ticket_agent.py`：独立FastAPI工单Mock。
- `tests/`：单元与集成测试。
