# SignalGuard 九项改进：修改日志与验收记录

日期：2026-09-15。分支：`codex/durable-signalguard-v2`。这份记录描述实际代码和实际测试，不把设计目标写成实测成绩。

## 先看结论

九项要求均已落入代码。自动测试与本地 Qwen/BGE 的端到端调用已执行。**Steam 真实采集仍未通过现场验收**：本机对 Steam 的公开 API 请求出现断连/超时，不能以模拟分页测试代替真实抓取成功。尚未获得用户要监控的 Steam 产品名/App ID，所以没有擅自安装一个长期监控任意示例产品的计划任务。

测试环境为 Windows、Python **3.12.14**（本地已有虚拟环境），不是声称已在 Python 3.11 实机验证。完整回归最近已通过 **69 项，0 失败、0 错误、0 跳过**；其中保留原 48 项并新增 21 项专项验收。Windows 的计划触发器对象验证为 `PT12H`，没有注册真实任务。

| 项目 | 已执行验收 | 结论 |
|---|---|---|
| 1. 单平台真实采集 | 分页、增量、同一数据重取、页面失败后续采；真实 Steam HTTP 请求；PowerShell 脚本语法解析 | 代码测试通过；真实网络请求未通过；12 小时调度待绑定产品并现场观察 |
| 2. 去重、切片、溯源 | 不同 ID 同文保留；同 ID 去重；修订 ID 变化；长评论全字符覆盖；原文区间逐片校验 | 自动验收通过 |
| 3. chunk 归属和 metadata | 跨 chunk 引用拒绝；伪造产品/版本/时间不能污染候选；跨 Map 属性重算不依赖输入顺序 | 自动验收通过 |
| 4. 知识信任 | 未验证/拒绝/过期知识不进入可信区；伪造标签/证据 ID 不污染清单 | 自动验收通过 |
| 5. Evidence 上下文 | 编译、预算、manifest 持久化、可见证据引用 | 自动验收及真实模型调用通过 |
| 6. 上下文、调用、反思 | native 请求的 num_ctx/num_predict；逐次尝试日志；最多三次反思；长文本适配预算；无历史不得捏造高重复概率 | 自动验收通过；真实 Qwen 4K 主链路通过 |
| 7. 反馈和审批事务 | 审批异常整笔回滚；相同反馈幂等；修订替换；发送在提交后；HTTP 500 三次；不确定送达不盲重发 | 自动验收通过；未向真实飞书群发消息 |
| 8. FSM 和恢复 | Evidence 失败后 Map 不重跑；重启自动恢复；版本栅栏；OS 单一所有者锁；独立 Worker 跨进程调用 | 自动验收与独立进程冒烟通过 |
| 9. deadline、取消、审计、监控 | 过期消息不执行；异步 HTTP 被取消；卡住的工具进程被终止；候选审计隔离；真实 queue wait 与 P95/显存采样 | 应用侧验收通过；不声称可强杀共享 Ollama 的 GPU 任务 |

## 1. Steam 公开评论采集

修改文件：`src/signalguard/steam_collector.py`、`worker.py`、`worker_client.py`、`app.py`、`scripts/install_steam_schedule.ps1`。

- 使用 Steam 官方公开评论端点，不需要账号、Cookie、API Key，不执行登录态爬虫。接口依据：[Steamworks Get Reviews](https://partner.steamgames.com/doc/store/getreviews)。
- 一个产品即可运行，竞品现在是可选项。网页新增 Steam App ID 和采集按钮；来源数据直接进入流水线，无需手工加工 CSV。
- 首次是最多 100 条的有界启动样本，**不是历史全量抓取**；之后按更新时间排序，游标分页，保留五分钟重叠，使用来源时间水位。
- 每页的 inbox 写入和游标推进在同一事务中。下一页失败时不把水位推进到“抓完”，下次从保留的游标继续。单次最多 20 页，尚未遍历完成标为 backlog。
- `recommendationid` 是来源记录 ID，SteamID 是来源作者标识；更新后生成新修订。原接口只有推荐/不推荐，保存在 `recommended`，**不伪造星级和 App 版本**。
- 定时任务命令与网页共用独立 Worker。inbox 先关联确定的 batch ID，分析提交成功后才标记已分析；崩溃重试复用该 batch 的检查点。
- 任务脚本使用当前用户交互登录权限、每 12 小时、错过后补跑、同名任务避免重复实例；没有自动写入账户密码或管理员任务。

自动测试：`test_01_collector_incremental_pagination_and_failure`。真实请求分别遇到连接权限限制、远端断连与超时；已在允许联网的执行环境重试，不能标记真实抓取成功。

### 启用步骤

先填写自己的产品，而不是把默认 `431960` 当成自己的产品。`431960` 仅是 Wallpaper Engine 的示例 ID。

```powershell
# 在项目目录、已安装依赖的虚拟环境下运行；替换下面两个值。
.\.venv\Scripts\python.exe -m signalguard.steam_collector --app-id 你的数字ID --product "你的产品名称" --collect-only
# 上一步能成功后，执行一次采集+分析：
.\.venv\Scripts\python.exe -m signalguard.steam_collector --app-id 你的数字ID --product "你的产品名称"
# 最后注册每12小时运行；没有用户确认的产品时不要注册。
.\scripts\install_steam_schedule.ps1 -AppId 你的数字ID -Product "你的产品名称"
Get-ScheduledTaskInfo -TaskName "SignalGuard-Steam-你的数字ID"
```

外部请求允许使用用户明确配置的 `HTTPS_PROXY`；本地 Ollama 请求继续禁用代理，避免之前的 localhost 代理问题。系统休眠、网络中断和平台自身的访问限制不会被代码“保证消失”。

## 2. 去重、原始数据修订和精确切片

修改文件：`models.py`、`ingestion.py`、`memory.py`、`durable_pipeline.py`。

- 去重键是平台、来源产品 ID、来源类型、来源记录 ID。两位用户说相同的话仍是两条记录；重复抓取同一条记录不会重复计数。
- 原始文本不再合并空白字符。每条记录生成 `rev-...` 内容修订 ID，模型证据引用的是修订，不是可能被覆盖的外部 ID。
- SQLite 中已经存在的同一修订 ID 禁止被不同文本/产品/版本/时间覆盖；运行输入另有不可变快照。
- 评论和公告都可以处理超长输入。短评论保持完整，超长输入按原文区间切片，记录起止位置、内容 hash、原始 ID。相同段落出现多次也不会因 `find()` 找错位置。
- 全量切片的字符区间覆盖原文；重叠不增加 occurrence_count，计数以原始证据 ID 去重。

验收：原文区间逐片相等、原文全部字符被覆盖、每片不超过切片估算上限；不同作者同文保留、同记录重取去重、修改文本生成新修订。

## 3. Map 证据边界与跨 Map 聚合

修改文件：`models.py`、`agents.py`、`_pipeline_base.py`、`durable_pipeline.py`。

- 新增 `ChunkInsightDraft`，模型不再负责输出产品、版本和创建时间。这些字段由程序从绑定的 `SemanticChunk` 填回。
- 一个 insight 引用的 evidence IDs 必须属于它声明的 chunk，不能仅仅“属于当前批次”。
- 保留原先枚举/别名归一化、证据支撑检查和 Candidate Gate。
- 候选保留有效 insights；跨 Map 合并后重新计算去重证据数、时间范围、置信度、情感分布、反讽证据 ID 和全部 impacts，不直接复制某个 Map 的属性。
- 排序后再聚合，结果不受 Map 完成顺序影响。每个批次有独立 candidate ID；业务指纹负责跨批次的重复告警识别，避免候选 FSM 状态串批次。

验收：错误 chunk 引用被拒绝；模型伪造 metadata 无效；反转 insights 顺序得到同样聚合结果；不同版本不被无条件合并。

## 4. 知识信任状态

修改文件：`compiled_context.py`、`models.py`。

- 只有 `document_type=knowledge` 且 `verification_state=verified` 的内容才能使用 `VERIFIED_PRODUCT_KNOWLEDGE`。
- 未验证知识不送入可信知识区；拒绝、过期知识不作为有效依据。普通历史事件也不会因为已确认就被错误标成“产品知识”。
- ContextManifest 记录知识状态及排除原因、内容修订 hash。预算排除与信任排除可区分。
- 标签和正文进行转义。manifest 的证据 ID 来自实际选中的对象，而不是用正则在模型提示词中抓取字符串，所以原文伪造 `evidence_id="fake"` 不会污染审计单。

验收：四类验证状态和伪造标签测试通过。注意：标签隔离和门禁降低风险，不等于数学证明大模型绝不受提示词注入影响。

## 5. EvidenceAgent 的 ContextCompiler / ContextManifest

修改文件：`agents.py`、`compiled_context.py`、`models.py`。

- 检索得到原始证据和历史后，统一经过编译器组装上下文，不再把全部检索结果直接拼进 Prompt。
- 多条原始证据交错放入，避免一条超长文本占满预算；原子片段整片放入或排除，不切断 ID/标签。
- 每次 Evidence 调用记录 invocation ID、候选 ID、预算、选入/排除的证据与历史、工具调用关联。
- EvidenceAssessment 输出使用的 evidence IDs / memory IDs，必须在这次模型可见范围内；证据被裁掉时不能继续无条件声称信息充分。
- 固定策略直接执行一次深度检索，不再先浅检索、再重复深检索。

验收：Evidence 的清单已落库；三个 Agent 的真实调用轨迹均能关联其上下文；固定路径检查点只有 `evidence-local_deep`。

## 6. 模型调用与上下文/反思闭环

修改文件：`runtime_v2.py`、`compiled_context.py`、`durable_pipeline.py`、`industrial_evaluation.py`。

- 主流水线改用 Ollama 原生 `/api/chat` 的结构化输出，在实际 HTTP body 中设置 `options.num_ctx` 和 `options.num_predict`，而不只是界面上显示“4K”。
- 保留原 HelloAgents 适配器用于兼容和对照；正式流水线、Evidence、Decision 和能力边界评估使用可控的新调用层。
- 本地有 Qwen tokenizer 时按消息模板估算；没有缓存时使用保守 UTF-8 字节上界。字段清楚标识估算方法，不冒充真实 token 数；Ollama 返回的实际输入/输出 token 数另外记录。
- 所有消息都纳入预算；必要规则不粗暴截断；证据以完整片段加入。单个长片仍超预算时继续按原文位置切小。Map 输出过长或结构反复失败时，批次可按有界分治树拆小重试。
- Decision 最多初始一次加三次反思；每次保留原任务，加入转义和限长的错误/非法输出，再次计算完整预算，分别保存请求、输出、异常和状态。
- 无效/不可见证据引用也属于反思触发条件。没有引用历史事件时，Evidence 不得输出有依据的高重复概率。
- 严格 Ollama 模式失败不会静默伪装成模型成功。Decision 重写仍失败转人工，工作单元、调用日志和上下文清单保留。

真实验收：Qwen2.5-7B-Instruct-Q4_K_M、4K、BGE CPU、Chroma；6 条支付故障评论首次约 58.16 秒得到 P1 预览，第二次约 54.30 秒识别同类事件并通过指纹拦截重复发送。两次共 8 次模型调用记录为 completed，没有 deterministic-rules 回退。两次运行期间观察到的整张 GPU 峰值 5870 MiB，约 5.73 GiB；不是进程独占显存或完整压力测试峰值。

最后又用收紧了反思预算的版本重跑了一次，耗时 **50.20 秒**：3 次 Map、1 次 Evidence、1 次 Decision 全部真实模型成功，P1 事件再次被历史指纹拦截。三轮累计 13 次模型调用成功。

这里“真实”指实际调用本机 Qwen 和 BGE，**输入的 6 条评论是人工编写的验收数据，不是真实 Steam 评论**。这些冒烟不证明模型在全部任务上达到 95% 准确率，也不代替 8K 连续十次测试或 120 条评论的性能验收。

## 7. 反馈、审批与 Outbox 事务

修改文件：`_pipeline_base.py`、`durable_pipeline.py`、`memory.py`、`alerts.py`、`service.py`、`worker.py`。

- 修复 Severity 未导入问题。
- 在一个 SQLite 事务中执行反馈历史追加、当前反馈替换、记忆验证状态、策略参数、事件 FSM 和 Outbox 写入。
- 注入 Outbox 写入异常时，反馈和审批状态一起回滚；内存中的 LinUCB 参数也恢复。
- 同一有效反馈重复点击不再增加历史。改变标签保留修订历史，但当前反馈只有一个。网页带 expected_revision，过时页面的修改被拒绝，要求刷新。
- 网络发送放在事务提交之后。撤销/误报会取消尚未发送的待处理 Outbox；重新批准只能重新激活明确取消的事件或预览，不会重发已成功的事件。
- HTTP 500 最多尝试三次；发送成功前还校验飞书业务状态码。发送时进程中断或网络超时导致结果不确定，记录 `unknown_delivery`，不盲目再次发送。

边界：外部 HTTP 不可能与本地 SQLite 做同一原子事务。已经送达的消息不能靠数据库回滚撤回；不确定送达需人工确认，不能声称 exactly-once。

## 8. 可恢复工作单元与独立 Worker

修改文件：`durability.py`、`durable_pipeline.py`、`service.py`、`worker.py`、`worker_client.py`、`pipeline.py`、`cli.py`。

- 公共 `SignalGuardPipeline` 入口已统一指向持久化实现；旧整批重跑入口已移除。
- SQLite 保存输入修订、产品配置、模型/上下文配置、Agent 系统提示词与 Skill 快照、Schema hash。
- 工作单元分为 ingest、chunk、每个 Map 子批次、reduce、每个候选的 evidence/route/decision/guard。已完成输出复用；失败单元从自己的依赖检查点恢复。
- guard 的事件写入、Outbox 与其工作单元完成标记一起提交，消除“已经生成副作用，但检查点没完成，恢复后重复执行”的关键窗口。
- 启动扫描已登记数据库；将中断中的单元转为可重试，然后顺序恢复。等待人工复核、取消、永久失败、版本不匹配不自动批准/执行。
- Streamlit 和 CLI 通过带本地令牌的 loopback HTTP 调用独立 Worker；OS 文件锁保证数据库仅有一个运行所有者，`asyncio.Queue` 只存在于这个持久 Worker 的事件循环内。
- Worker 身份令牌和数据库登记表保存在已被 Git 忽略的 `data/runtime/worker`；不把 Webhook/API Key 写入登记表或提交到 Git。

验收：模拟 Evidence 失败后恢复，Map 工作单元 attempt 仍为 1；再次启动 PipelineService 自动完成待恢复任务；独立 Worker PID 的跨进程提交已成功，页面生命周期不再持有模型对象。

边界：保证复用的是**已经提交检查点的工作单元**。如果进程在模型返回、但对应纯计算单元尚未提交的狭小窗口崩溃，该单元可能重新计算，不能承诺 LLM 在任何崩溃点都绝不重复调用。旧数据库中没有不可变快照的历史失败任务标为不兼容，不猜测重放。

## 9. 超时、取消、审计和监控

修改文件：`execution.py`、`message_bus.py`、`isolated_tools.py`、`tools.py`、`runtime_v2.py`、`memory.py`、`durability.py`。

- 排队消息使用绝对 deadline，Worker 执行前、等待模型许可后、HTTP 返回后、业务结果提交前检查；超时的 Future 会发出取消信号。
- Ollama 使用异步 HTTP，请求取消会关闭客户端请求；潜在阻塞的检索工具在可终止子进程内运行，超时会终止该进程，迟到结果不能作为业务成功提交。
- 只有有界的本地只读查询允许原位执行；自定义潜在阻塞工具必须明确采用 process 模式，禁止把“线程 Future 超时”伪装成任务已终止。
- LLM Trace 在调用结束/失败时立刻落库，不再等整个批次成功；每次反思有独立 invocation_attempt。
- 回归测试发现跨线程共享日志连接的偶发 SQLITE_BUSY_SNAPSHOT；修复为线程独立连接、WAL 和受控写锁，并增加三线程并发写入/读取的专门回归。
- 候选级审计按相关 invocation ID 连接 message/tool/retrieval/manifest/trace。相关 Map 调用可能共含其他 chunk，会明确说明共享范围，不伪装成候选独占输入。
- 实测记录 ingress 到 Worker 的 queue_wait、模型许可等待、调用时长、输入/输出 tokens；按 Agent/模型/上下文分组统计样本数及 P50/P95。
- 每两秒采样 GPU，保留七天；GPU 不可读时为 null，而不是 0。本地 API 费用记 0，电费未知，不伪造云端价格估算。

边界：应用可以取消自己的 HTTP，但不能安全强杀用户共享 Ollama 的服务/runner。没有杀死用户其他程序，也不声称验证了“GPU 在取消瞬间立刻停止”。P95 的样本数会显示；两次冒烟的小样本 P95 不代表生产负载 SLO。

## 测试与审计文件

自动测试：

```powershell
.\.venv\Scripts\python.exe -m pytest -q --junitxml=data/runtime/acceptance-v2/unit-integration.xml
# 仅运行本轮逐项验收：
.\.venv\Scripts\python.exe -m pytest tests/test_durable_v2.py -q
# 明确使用真实Qwen/BGE；不会发送真实飞书告警：
.\.venv\Scripts\python.exe scripts/live_acceptance.py
```

本地证据：`data/runtime/acceptance-v2/unit-integration.xml`、`qwen-acceptance.json`、`qwen-report.json`、`qwen.db`。真实评论、数据库、模型输出、访问令牌均不加入 Git。Git 中保留测试代码和本报告。

检查调用日志，可只读查询：

```powershell
.\.venv\Scripts\python.exe -c "import sqlite3; c=sqlite3.connect('file:data/runtime/acceptance-v2/qwen.db?mode=ro',uri=True); print(c.execute('select stage,status,error from invocation_attempts order by started_at').fetchall())"
```

## 还需用户现场确认的内容

1. Steam 产品名和 App ID，且本机能访问对应公开 API。
2. 注册实际产品的计划任务，观察跨 12 小时的下一次运行及重启/休眠行为。
3. 若需要飞书端到端送达验收，提供测试群 Webhook，并明确开启真实发送。
4. 若要求 GPU 级强制取消，需要另行采用本系统独占管理的 Ollama 部署，不能强杀当前共享服务。
