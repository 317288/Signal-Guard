# SignalGuard 功能审查与测试需求清单

审查基线：分支 `fix/triage-reduce-context`，提交 `db75f2f`。本文件依据该提交的业务代码、页面和测试编写，供用户审查后转成 unit / integration / model evaluation 测试需求。它不是“全部功能已经验收通过”的声明。

本轮重新执行现有 `python -m pytest -q`，48 项通过；有一项来自 HelloAgents 依赖的 Pydantic 弃用警告。本轮没有运行新的真实 Qwen、BGE 质量、飞书群发送或显存压力验收，也没有修改业务代码。

状态约定：

- **已接入**：主流程或页面确实调用了实现，仍需要业务正确性测试。
- **部分实现**：有代码，但不完整满足约定或存在确认的缺口。
- **实验/底层入口**：需调用函数或开启实验项，不能当作默认产品行为。
- **未实现**：当前源码没有相应完整路径。
- **缺陷**：代码可以直接确认的问题；与尚未进行真实运行验证的风险分开描述。

## 1. 总体业务和真实调用顺序

应用当前是人工导入触发的批处理舆情分析系统，提供 CSV 单次 CLI，可由外部计划任务调用。没有应用内持续拉取小红书、微博、应用商店的采集循环。

```text
Streamlit 页面 / CLI
  → ProductConfig + list[RawItem]
  → PipelineService.submit
  → 后台唯一线程中的 asyncio Event Loop
  → SignalGuardPipeline.run_async
  → 创建 runs / 清洗去重 / 保存 raw_items + run_items
  → 切片 SemanticChunk / 保存 chunks + Chroma
  → 多个 ChunkBatch 进入 AsyncMessageBus
  → TriageAgent：ContextCompiler → LLM / rules → ChunkInsightBatch
  → 校验、别名归一化、Map 局部 Reduce
  → 全批次 Merge → Candidate Gate
  → 每个候选先执行 EvidenceAgent 浅检索（3条）
  → 路由策略选择
  → 默认固定深检索：再次执行 EvidenceAgent（8条）
  → DecisionAgent：ContextCompiler → LLM → DecisionDraft
  → AlertDecision / DecisionFailure 转人工草稿
  → apply_hard_rules → 事件指纹查重
  → 人工复核 / 飞书预览 / Outbox 发送
  → RunReport → Streamlit 页面
  → 人工反馈 → 当前反馈、历史、记忆状态、可选 LinUCB
```

三个业务 Agent 是普通 Python 对象；请求和响应通过中央 Router 和三个 Agent 邮箱传递 Pydantic AgentMessage，Agent 不直接调用彼此。编排器仍决定固定阶段顺序，每个阶段使用 gather 等待全部结果后进入下一阶段。

默认固定策略下一次候选通常需要 EvidenceAgent 两次调用，因此调用量更接近：**Map 批次数 + 3 × 候选数**，尚未计入反思和消息重试。不能把“3 个 Agent”解释成整个批次只调用 3 次模型。

`Semaphore(1)` 包住每个 Agent handler 的整个同步工作（Evidence 包括检索和模型调用），通过 `to_thread` 执行。它限制了单 Pipeline 内并发，不能据此宣称三个模型同时推理或 I/O 吞吐已有量化提升。独立评估和其他进程不共享这个信号量。

## 2. 输入与中间数据契约

| 对象 | 核心字段 / 用途 | 必须测试的契约 |
|---|---|---|
| ProductConfig | own_product、两个 competitors、competitor_urls | 当前只检查竞品非空后数量为2；唯一性、自家与竞品重名未严格检查 |
| RawItem | id/product/source/created_at/version/rating/text/url/is_competitor | 空文本拒绝；评分0～5；日期解析；来源和产品归属；ID冲突 |
| SemanticChunk | chunk_id/raw_item_ids/text/token_count/offset/hash，以及产品日期版本来源 | 映射合法；不能把多个公告片计成多个独立用户 |
| ChunkBatch | chunks | 消息接收方只接受正确载荷 |
| ChunkInsight | event_type/feature/symptom/impact/sentiment/confidence/is_sarcastic/extracted_fact/evidence_ids 等 | 枚举及概率范围；事实和来源字段必须能与原文对应 |
| ChunkInsightBatch | insights | 支持零事件、多事件；不得生成输入外证据 |
| IncidentCandidate | 产品、类别、规范功能症状、证据、数量、时间范围、版本、摘要 | occurrence_count 是去重后证据 ID 数；不能等同独立作者数 |
| CandidateBatch | candidates/input_insight_count/filtered_candidate_count/gate_reasons | 局部结果和全局门禁统计；主流程另有 TriageReduce Trace |
| EvidenceRequest | candidate/strategy/as_of/trace_id/batch_id | 路由合法；历史截止时间；调用关联 |
| MemoryHit | 文档ID、类型、文本、RRF分、证据ID、记忆层和验证状态 | 原始、历史事件、知识不可混为当前证据 |
| EvidencePack | candidate/raw_evidence/historical_hits/duplicate_probability/source_count/has_conflict/sufficient/tool_call_ids | 重复概率是评估值；不是直接的真实重复概率校准 |
| DecisionDraft | 等级、告警建议、人工复核、理由、动作、证据、置信度 | 业务判断和结构正确性分开验收 |
| AlertDecision | 草稿信息及decision_id/candidate_id/fingerprint/strategy/invocation_id | 硬规则后结果；可追溯；告警建议不等于已发出 |
| DecisionFailure | reason/attempts/last_output/traceback/requires_human_review | 耗尽后进入明确失败处理 |
| AgentMessage / AgentError | message_id/correlation_id/run/batch/sender/recipient/type/payload/attempt/deadline | 请求响应关联、超时、错误、重试一致性 |
| ToolSpec/ToolCall/ToolResult | 权限、参数、时限、调用ID、结果、状态、耗时 | 越权前拒绝、参数验证、错误审计 |
| SkillSpec / SkillContext | 名称版本、目标、步骤、工具、停止条件、输出模型 | 当前是代码内置 SOP，不是动态加载 SKILL.md 的执行框架 |
| ContextManifest | 实际系统提示词、调用关联、预算、section、纳入排除ID、版本 | 需校验与真正送入模型的消息一致 |
| RetrievalSnapshot | query、两路排名、融合排名、selected_ids、filters | 检索结果与后续 Evidence/Context 的删减可区分 |
| OutboxEvent | 类型、唯一业务键、payload、状态、次数、available_at | 入箱幂等、失败重试和发送结果 |
| FeedbackEvent | 标签、奖励、修订号、被替代ID、策略特征 | 历史追加、当前唯一、更正撤销旧奖励 |
| TraceEvent | 阶段、状态、模型、输出、耗时、反思、Token估计、关联ID | fallback 与真实模型成功严格分离 |
| RunReport | 导入/去重/切片数量、候选、证据包、决策、Trace、预览、最终状态 | 决策与证据包对应；完成不代表通知送达 |
| GoldCase / EvaluationResult | 预设答案、预期行为、逐例结果、指标、元数据 | 漏检也计入；异常不能成为真阴性成功 |
| BoundaryCase/BoundaryResponse | 测量轴、文本、期望分类/影响/情绪/反讽/升级、证据 | 探针任务与主流程任务区分 |
| TicketRequest/TicketResponse | decision、trace_id → ticket_id/status/received_at | 独立 HTTP Mock 契约，不是完整 A2A |

## 3. 功能逐项清单

### F01 配置、安装和运行入口 — 已接入

代码：`config.py`、`setup.ps1`、`run.ps1`、`pyproject.toml`、`.env.example`、`app.py`、`cli.py`。

- Python依赖最低3.10，推荐3.11；HelloAgents固定0.2.9，其他主要依赖为版本范围。
- 默认 Qwen2.5-7B-Instruct-Q4_K_M、Ollama `127.0.0.1:11434`、4K应用预算、CPU BGE、SQLite + Chroma。
- 配置从 `.env`/环境变量读入，显式覆盖参数优先；数据库和Chroma目录可分开设置。
- 页面提供 auto / ollama / rules、4K / 8K、固定 / LinUCB、Webhook、真实发送开关。
- Webhook输入为密码框，默认真实发送关闭；页面空Webhook会覆盖环境变量中的Webhook。
- `setup.ps1`创建venv并安装editable package；`run.ps1`启动Streamlit并关闭文件watcher；脚本依赖在项目目录执行。
- CLI读取一个CSV，输出行错误与RunReport，最后关闭Service；`--rules-only`可强制规则。

测试断言：覆盖优先级、非法值、路径创建、脚本工作目录、无Key可运行、切换模型后的Service替换。当前没有自动按benchmark结果修改页面配置，也没有内置6小时调度器。

### F02 Streamlit五区域页面 — 已接入，历史操作部分实现

1. 产品与模型：填写自家/两个竞品/公告URL，模型和发送选项。
2. 数据与分析：下载或载入120条样例、上传CSV、读取公告/粘贴、开始分析、失败提示、未完成运行列表和retry_wait恢复按钮。
3. 事件与告警：导入/去重/切片/事件数量，阶段统计、FSM迁移、候选类型/影响/情绪/反讽/版本、原始证据、历史命中、调用审计、飞书卡片、HTTP工单按钮。
4. 反馈与RL：查看当前反馈和修订；保存/更正6种标签；审计历史；路由快照。
5. 评估与边界：规则Golden20、完整Qwen Golden20、RL回放、检索、Tool、11条探针、参数矩阵。

侧栏显示批次/Outbox/消息计数、向量模型/维度/namespace/条数、工具/检索/Manifest/死信统计及队列大小。

测试断言：控件交互不重复创建线程；载入错误不污染上次结果；同次事件反馈更正；事件详情证据正确。当前报告主要在session_state中，没有完整历史报告浏览、历史审批工作台、知识库编辑器、死信重放工作台、手动Outbox补发页面。

页面“空飞书地址进入pending_retry”的手工说明与实现不符：空地址实际走preview。

### F03 CSV导入和行级错误 — 已接入

代码：`ingestion.load_review_csv`。

- 必须有8列：id/product/source/created_at/version/rating/text/url。
- 支持UTF-8/BOM、bytes、文本、Path和文件流。缺表头/缺列整体报错；坏行被排除并返回行号错误。
- 空ID可生成row-ID；空product使用自家产品；空rating→None；空version/url允许。
- 未知source→other。source enum包含app_store/support/social/announcement/rss/pasted/other。
- 日期支持ISO格式；无时区日期按UTC解释；非法或空日期拒绝。
- is_competitor由product是否在竞品名单中决定。

测试断言：BOM、中文逗号/引号/换行、空文本、NaN评分、非法日期、全部坏行、来源未知、空ID、同ID不同内容。当前无作者ID、平台原始记录ID命名空间、导入文件大小上限、第三产品强过滤。

### F04 公开公告URL和粘贴 — 部分实现

代码：`validate_public_url`、`fetch_public_announcement`、`app.py`。

- HTTP(S)公开URL；阻止显式localhost、私网/回环地址，并做初次DNS解析检查。
- 10秒默认超时，最多读取2,000,000 bytes；HTMLParser提取可读文本并跳过script/style/noscript。
- URL哈希形成公告ID；采集时间作为created_at；版本为空；标为competitor。
- 抓取失败页面显示警告，允许粘贴；URL与粘贴都有内容时会同时加入。

测试断言：正常HTML、空页面、编码、超时、HTTP错误、私网IP/域名、重定向目的地、超长响应、同URL内容变化。

当前无小红书/微博/应用商店专用collector、OAuth/平台API、JS渲染采集、RSS feed逐条解析、游标/增量watermark、真实发布时间抽取。source有rss枚举不代表已有RSS采集器。重定向会由urlopen跟随，未逐跳重新校验目标；初次DNS检查也不是DNS重绑定防护。

### F05 去重、计数与原始证据保存 — 部分实现

代码：`deduplicate_items`、`MemoryStore.save_raw_items`。

- 当前批次按product + source + 文本小写且去除非单词字符后的哈希去重。
- 返回去重数量，保留第一条。跨来源相同文本会保留；相同来源相同文本会丢弃，即使日期/版本不同。
- SQLite以RawItem.id为主键覆盖写入，保存规范化payload；run_items关联批次与raw ID。

测试断言：相同/不同来源、跨产品、跨版本、跨日期、同ID异文、独立作者相同文本、历史重放。

缺口：不是平台记录级幂等，也不能证明独立用户计数；同ID覆盖会改变旧批次所引用的内容。必须决定去重是针对抓取重复还是用户重复反馈，避免严重度统计被错误压低。

### F06 切片、Map批次和溯源 — 已接入，精确性部分实现

代码：`make_semantic_chunks`、`_split_long_text`、`make_map_batches`。

- 普通评论完整保留；announcement/rss/pasted按段落/句子和必要字符边界切片。
- 长文本每片最多约600估算tokens，目标重叠约80，并非每片恒定80。
- 保存raw_item_ids、start_offset/end_offset、content_hash及稳定chunk ID。
- Map限制原文约1400估算tokens、完整转义标签及metadata约2100估算tokens。

测试断言：不切短评论；长公告所有片上限；跨片证据去重；原文子串与offset一致；标签开销参与预算；单条超长评论路径。

缺口：RawItem会合并空白，段落换行可能先丢失；offset找不到时回退到0，范围合法不等于定位准确。Token由正则估计，非Qwen tokenizer；单个超大评论不会在batcher自动拆开，可能被Triage显式拒绝。

### F07 Queue、后台服务和异步调度 — 已接入

代码：`service.py`、`message_bus.py`、`pipeline.py`。

- Streamlit缓存ServiceHolder；配置相同复用，变化时关闭旧服务重建。
- 独立后台线程拥有event loop、router和3个worker；线程入口初始化Pipeline。
- 有界ingress、3个mailbox、死信队列默认容量32。
- AgentMessage请求通过message_id/correlation_id匹配Future；发布、路由、完成、重试、死信状态保存SQLite。
- 默认消息重试1次；失败后保存AgentError及Traceback，调用方收到MessageBusError。
- 内存死信满时移除最旧项，数据库记录保留。
- 请求默认300秒；Service等待约4倍agent_timeout；LLM传输另有120秒配置。

测试断言：类型错误、缺handler、正常路由、响应关联、短暂失败恢复、耗尽死信、背压、取消、停止、重新启动、配置替换。

缺口：deadline_at未在worker执行前强制检查；Future超时不等于后台to_thread终止；排队时间字段未实际完整测量；多Streamlit会话共享Holder，存在互相关闭服务的风险；不是跨进程可靠消息中间件。

### F08 持久化FSM和恢复 — 部分实现

代码：`fsm.py`、`pipeline.run_async/resume_async`、`memory.py`。

批次路径：created → ingested → chunked → triaging → evidence_searching → deciding → guarding → dispatching / waiting_review / completed；异常按状态可进retry_wait或failed。

事件路径：discovered → evidence_pending → evidence_ready → decision_pending → decided → human_review / alert_pending / suppressed；alert_pending→alerted；部分状态可resolved。

- 批次迁移做合法性检查和数据库compare-and-swap，并追加迁移历史。
- 事件迁移受转换表约束；数据库保存当前状态而非完整事件迁移历史。
- 保存批次raw ID与产品配置；resume从这些输入重新跑整个流程。
- 页面仅为retry_wait显示恢复按钮；没有自动启动时恢复全部处理中任务。

测试断言：非法迁移拒绝且状态不变、重复迁移、并发迁移、各阶段抛错、持久化重启、恢复后副作用不重复。

缺口：不是从失败阶段的精确检查点续跑；当前模型/Skill可能用于恢复；RawItem可覆盖，所以不是严格不可变输入快照。run completed只表示流程结束，不能表示飞书已送达。

### F09 TriageAgent事实抽取 — 已接入

代码：`agents.TriageAgent`、`models.ChunkInsight`。

- HelloAgents生成ChunkInsightBatch；rules模式用关键词实现。
- 抽取事件类别、功能、症状、业务影响、四类情绪、情绪置信度、反讽、事实摘要和来源ID。
- EventType包括bug/outage/performance/security/privacy/data_loss/complaint、自家功能/发布/政策/价格/活动、竞品功能/发布/价格及other。
- FeatureType共15种规范功能；SymptomType共12种规范症状。别名在Pydantic验证前转为规范值。
- 检查chunk存在、evidence属于当前批次；高风险类别做关键词支持校验；纯指令无事实和错误竞品归属拒绝。
- Triage最多2次结构修复（初始+2）；记录TriageAgent及TriageMapValidation。

测试断言：每类事件、反讽/中英文/错别字、否定句、合法别名、未知枚举、伪造ID、跨chunk借证据、伪造产品/版本/日期、注入与真实故障混合文本。

缺口：当前证据校验是批次级集合，不是严格绑定该chunk的raw_item_ids；模型回传product/version/created_at未统一强制替换为输入metadata。高风险关键词门禁会有误拒与绕过边界，需测试而非声明完全防注入。

### F10 Reduce与Candidate Gate — 已接入

代码：`TriageAgent._reduce_insights/gate_candidates`、`SignalGuardPipeline._merge_candidates`。

- 按product/category/规范feature/规范symptom/version聚合，保留证据集合、时间范围、摘要和置信度。
- 同义词如付款/支付、卡死/卡顿合并；不同产品、版本和症状分开。
- Map局部Reduce后跨Map再Merge，最后才执行Gate，避免分批把3条趋势拆成单例全部丢掉。
- 普通complaint至少3条；other过滤；一般单例低价值事件过滤；明确故障、危急类别和竞品事件允许单条继续。
- 数量基于唯一证据ID，公告切片不会重复增加该公告的证据数。
- TriageReduce记录partial/merged/accepted/filtered数量和过滤原因计数。

测试断言：同义合并/不同问题分开、3条分散在3个批次仍保留、1/2/3及4/5/9/10边界、单条关键风险、同公告多片、Map顺序不影响语义。

缺口：是受控枚举+关键词聚合，不是通用语义聚类；粗粒度同功能同症状可能误合并不同根因。局部情绪会从extracted_fact用规则重算；跨Map选择高置信度成员作base，未完整重聚合impact/情绪/反讽。过滤日志保存原因数量，未完整持久化每个被过滤候选的明细。

### F11 分层记忆和知识写入 — 部分实现

代码：`MemoryStore`、`ChromaIndex`。

- 原始评论：short_term/unverified；Agent事件：short_term/inferred。
- 人工valid/resolved：事件升级long_term/verified；false_positive/duplicate：short_term/rejected；等级更正：short_term/inferred。
- 查询排除rejected/expired，避免已否定事件继续影响判断。
- `save_knowledge`可保存known_bug等产品知识，默认verified，可传False；同步SQLite/FTS/Chroma。
- 工作记忆由消息、候选、工具结果、Manifest承载；程序记忆由代码内Skill/Prompt/规则承载。

测试断言：状态升级/撤销、重启保持、更正后不再用旧verified状态、知识可检索、未验证知识不能装作已验证。

缺口：短期/长期是元数据分层，没有自动TTL清理、摘要压缩、遗忘任务、知识审批UI、知识版本适用范围。expires_at字段存在但无完整到期工作流。Decision把所有knowledge类型文本放入VERIFIED_PRODUCT_KNOWLEDGE标签，未依据verification_state区分。

### F12 CPU Embedding与Chroma持久化 — 已接入

- CPUEmbedder构造和encode显式device=cpu；先尝试本地缓存，缺缓存下载。
- 测试显式使用hashing embedding；正式配置不会默默切换hashing。
- Chroma PersistentClient有raw_evidence、historical_incidents、known_bugs三类collection。
- 模型名+维度生成namespace；384→512维切换会新建collection，保留旧集合。
- 新namespace完全空时从SQLite重建chunks/incidents/knowledge。
- close显式释放Chroma资源，适配Windows文件句柄。

测试断言：CPU固定、维度切换、模型同维度切换、重启、首次下载失败、索引重建、部分写入后恢复。

缺口：只在全部集合空时重建，不保证部分损坏/部分漏写自动修复；SQLite提交后Chroma写失败会产生双存储不一致。namespace未包含模型权重revision。

### F13 混合检索 — 已接入，过滤策略部分实现

- 三类collection按cosine distance召回并映射canonical文档ID；按product过滤。
- FTS5 MATCH/bm25召回；不可用或无结果时中文二元词/LIKE匹配降级。
- 使用RRF(k=60)融合两路排名，再以90%归一化RRF+10%时间新鲜度排序；新鲜度约90天指数衰减。
- `as_of`排除created_at不早于运行开始时刻的文档；排除rejected/expired。
- 默认函数top_k=5，主流程浅检索3、深检索8。
- Chroma搜索抛错退回关键词路径；snapshot记录vector_status/vector_error。
- 保存vector_ranking/keyword_ranking/fused_ranking/selected_ids/query/filter。

测试断言：同义查询、关键词独有/向量独有、产品隔离、历史截止时间、排名、无结果、索引异常、rejected、真实BGE检索质量。

缺口：没有version参数过滤、来源多样性rerank、相关性最低阈值、reranker。历史时间按文档created_at，不等于采集批次隔离；本次其他旧日期评论可能进入历史召回。检索rank分不等于语义重复概率。

### F14 EvidenceAgent — 已接入，上下文部分实现

- 通过Tool读取候选原始证据并检索历史；从返回结果排除当前候选raw IDs。
- source_count统计source枚举种类，不是平台URL数/独立作者数。
- 给模型候选、全部当前原文、historical incident命中，得到重复概率、冲突、充分性和notes。
- 返回的EvidencePack还包含raw/knowledge等最终命中，供Decision使用。
- rules回退：历史incident最大融合分作重复值；评分同时有低分和高分视为冲突；至少2条证据或竞品公告视为充分。
- 默认最多1次结构修复；浅/深策略可能使整个EvidenceAgent执行两次。

测试断言：历史原始证据正确、当前证据不当历史、冲突/无冲突、单条充分性、空证据、Tool失败、TopK被当前证据占满后的召回数量。

缺口：直接json.dumps全部输入，未用ContextCompiler，也没有Evidence专属Manifest。过滤当前raw IDs在top_k截取之后，可能剩不足3/8且不补足；模型的历史评估仅包含incident类型，未完整利用知识验证状态。

### F15 Tool与Skill治理 — 已接入，动态Agent能力有限

ToolRegistry注册3个Tool：load_raw_evidence、search_memory、check_existing_incident，权限均仅EvidenceAgent。

- 主流程确定性调用前两个；check_existing_incident已注册但主流程查重直接调用store。
- ToolExecutor做注册查询、allowed_agents、Pydantic参数校验、线程池执行、超时、重试与tool_calls审计。
- 结果状态success/timeout/denied/failed；search_memory超时30秒、重试1次；其他默认10秒、无重试。
- 三个Skill名称分别triage_incident/verify_incident_evidence/decide_alert_severity，版本1.0.0，绑定固定Agent。
- Skill描述目标、步骤、工具、停止条件、输出模型；名称版本写入Trace/Manifest。
- Evidence调用Tool前检查Skill允许工具列表；Decision和Triage无Tool权限。

测试断言：未知/重复注册、正确Agent、越权Agent、错误参数、超时、错误重试、结果关联、Skill绑定错误和Tool白名单。

缺口：Tool选择由Python固定执行，不是LLM自主function calling规划；skill.steps/stop_conditions/failure_action主要为prompt描述，不是全部可执行状态规则。ToolCall.idempotency_key和ToolSpec.side_effect没有通用去重执行逻辑；线程超时无法强停已运行工具；top_k没有严格数值上下限、额外字段默认未统一禁止。

### F16 上下文工程与注入防护 — 部分实现

Triage：system/skill/evidence/schema预算；escaped UNTRUSTED_EVIDENCE原子块整体纳入或排除；批次有排除则显式报错；记录Manifest。

Decision：system/schema/rules/skill/FSM/candidate/raw/history/knowledge/tool IDs按priority分配；4K原文区域1000、history700，8K分别2200/1600；输出预留700；记录纳入/排除ID和裁剪原因。

共同字段包括invocation/run/batch/message/candidate ID、model、system_prompt、Prompt/Skill版本、section估算tokens、证据/记忆/知识/工具ID。

注入防护包含：系统指令、Triage/Decision原文与标签转义、类别Enum、证据ID检查、Triage高风险事实门禁、Tool权限和代码硬规则。

测试断言：真实输入预算=系统消息+用户prompt+schema/chat开销；证据完整性；排除的ID不被模型/最终决策引用；标签闭合攻击；历史记忆/知识投毒；反思时仍保持同一边界。

确认缺口：

1. Evidence未接编译器。
2. 正则Token估算不能证明实际Qwen上下文不溢出；运行时额外system消息、响应schema和反思/会话历史未统一预算。
3. Decision用字符比例裁剪拼接后的证据，不保证原子块完整；schema也会文本裁剪（结构化response_format另传完整schema）。
4. Decision按prompt里是否出现ID标签判定included，标签出现不代表证据正文完整。
5. Decision允许ID集合来自完整raw_evidence，而不是Manifest实际included集合；全非法ID时回填candidate IDs，可能掩盖模型引用错误。
6. 未验证knowledge使用VERIFIED标签。
7. 反思UNTRUSTED_OUTPUT没有转义其中的闭合标签，且未重新编译/记录每次反思Manifest。
8. 标签和关键词门禁降低风险，但没有建立不可绕过的自然语言安全边界。

### F17 LLM运行时、结构输出和Error-Reflection — 已接入，资源契约部分实现

代码：`llm_runtime.py`。

- 保留HelloAgentsLLM/ToolAwareSimpleAgent，OpenAI-compatible接Ollama。
- 本地健康检查和实际模型客户端绕开环境代理；失败健康检查可再次尝试；成功缓存后传输失败会复位。
- temperature=0；run传response_format json_schema strict；提取JSON支持think标签及被文字包围的JSON。
- rules使用确定性函数且Trace标fallback；auto不可用时回退；ollama错误抛出不静默冒充模型成功。
- Triage最多初始+2次改写，Evidence初始+1，Decision初始+3；消息层还可能重新执行整个Agent。
- 修复提示包含Pydantic字段错误、截断Traceback、完整schema、上次输出；Decision耗尽返回DecisionFailure并转人工。
- Trace保存成功/失败/回退、最后输出、错误、反思次数、耗时、输入输出估算tokens。

测试断言：正确/坏JSON/非法Enum/丢字段、修复成功、修复耗尽、连接断开、严格模式、auto回退、调用次数上限、证据不得新增、真实num_ctx和输出上限。

确认缺口：业务运行时没有显式把Settings.context_window传为Ollama num_ctx，也没有显式将700输出预留传为输出上限。Manifest的4K/8K不能单独证明服务端实际窗口。仅benchmark用/api/chat明确传num_ctx。反思调用的上下文和Token总费用未逐次记录。

### F18 定级、硬规则、重复抑制 — 已接入，但业务规则不完整

- Decision输出P0～P3、should_alert、requires_human_review、reason/action/evidence/confidence。
- 无证据：不告警并人工复核。
- security/privacy/data_loss且至少2个唯一ID：至少P1、建议告警、人工复核。
- feature属于支付/登录/数据/隐私且数量≥5：P1；≥10：P0。
- 单条证据且pack.sufficient=False：高等级降至P2、不即时告警、人工复核。
- duplicate_probability≥0.86：抑制should_alert。
- 指纹由product/category/feature/symptom/version生成；已有fingerprint再次运行抑制通知。
- P0/P1通过通知层筛选，P2/P3页面展示；没有实际独立日报生成/定时汇总器。

测试断言：0/1/2/4/5/9/10边界、至少P1不降级、24小时内外、独立作者/来源、核心功能但非故障、冲突人工复核、重复/复发、拒绝误报后的再次真实事件。

确认缺口：24小时规则只写在prompt，代码没有按时间筛选；核心高频升级未校验不可用impact；两条唯一ID不等于两条独立来源；核心分支可能把已有P0降为P1；has_conflict/sufficient并未全面作为不可绕过复核门禁；指纹无过期/复发窗口，误报和已解决记录仍可永久挡住同指纹。

### F19 飞书卡片、Outbox和投递 — 部分实现

- 卡片含产品、等级、摘要（含版本）、数量、判断、建议、最多5条证据的前160字符。
- 默认preview；should_alert=False或非P0/P1→not_required；真实开关且有Webhook→pending入箱。
- Outbox唯一键feishu:fingerprint避免重复入箱，保存payload和attempts/error。
- 自动通知前需要人工复核的决策被替换为should_alert=False，等待确认。
- dispatch_pending读取到期pending/retry_wait；每次最多累计3次发送，间隔0.5秒、1秒；成功sent。
- 失败alerts表为pending_retry；第3次失败outbox表为failed，两个状态口径不同。

测试断言：默认无外部发送、真实开关、仅P0/P1、缺证据、人工审批前零发送、唯一键、超时/500/业务错误码、三次失败、重启待发送、重复dispatcher、预览转发送、误报取消待发送。

确认缺口：HTTP200就标成功，未检查飞书响应体业务code；无独立长期dispatcher与failed人工补发；preview相同幂等键不会自动转pending；反馈误报未取消outbox；未实现claim/lease，多dispatcher不能证明只发一次；远端已收本地未记sent时重试也可能重复。

### F20 反馈更正与人工复核 — 部分实现，有确认缺陷

- 页面6个选项：有效、误报、严重度过高、严重度过低、重复、已解决；missed_p0仅底层枚举/奖励存在。
- 相同decision同标签再点不新增记录，不重复奖励。
- 更正新增审计修订，current_feedback原子替换；保存supersedes_feedback_id和revision。
- 同步记忆验证状态；LinUCB撤销旧统计再加入新统计，重启按current_feedback重建。
- 反馈可推动human_review/alert_pending/suppressed/resolved；需复核的P0/P1确认后拟发送。

测试断言：valid→false_positive→valid、同标签双击、重启后当前标签、旧奖励撤回、记忆等级回滚、低等级确认不发送、高等级确认只发一次、发送前撤销、已解决再反馈。

确认缺陷：`pipeline.record_feedback`使用Severity.P0/P1，但pipeline.py未导入Severity；需人工复核事件点击有效进入该路径会NameError。反馈与记忆更新先发生，因而还可能出现“反馈已保存、审批副作用失败”的部分完成状态。

严重度高/低反馈当前只是标注和奖励，不允许PM直接选一个新的P等级，也不会重新计算原decision；缺完整历史事件审批页面。

### F21 可选LinUCB路由 — 实验

- 默认FixedRoutingPolicy返回local_deep；可选纯NumPy LinUCB。
- 七特征：情绪、数量、来源种类、历史重复值、冲突、置信度、核心功能。
- 三动作local_shallow/local_deep/cloud_or_manual；矩阵A、向量b及次数持久化。
- 奖励valid +2、误报 -3、等级错误 -1、重复 -1.5、resolved +0.5、missed_p0 -5；有效浅检索+0.2，cloud_or_manual -0.2。
- 提供合成离线回放和固定策略比较。

测试断言：可复现、参数维度、持久化、反馈更正数值一致、固定策略无学习、策略不能越权改变硬规则。

缺口：cloud_or_manual实际仍执行8条本地Evidence；没有云端请求，也没有因选择C就必然进入人工复核。cloud配置是保留字段。深检索不是已实现的“额外一次Decision自检”；离线合成奖励提升不能等同真实业务收益或大模型RL训练。

### F22 独立HTTP工单Mock — 已接入实验演示

- FastAPI在127.0.0.1:9999；health、agent-card、POST /tickets、GET /tickets/{id}。
- 输入TicketRequest含AlertDecision，输出ticket_id/status/received_at；无证据返回rejected。
- 页面手动点击；客户端POST超时10秒；离线只影响工单动作。
- 节点内存字典和锁保存结果，重启丢失；重复请求会生成多个工单。

测试断言：合法/坏请求、无证据、未知ID、节点离线、超时、并发创建、节点重启、重复请求。

边界：不是官方A2A协议一致性实现；客户端不自动读取Agent Card发现端点；不接真实工单平台、不持久化、不指派人员、不进主应用Outbox。

### F23 审计与运行观测 — 已接入，失败与粒度部分实现

- Trace：Agent调用结果、模式、反思、错误、版本与估算Token。
- TriageMapValidation与TriageReduce：确定性门禁统计。
- ToolCall/Result：工具参数、结果、权限失败、时长、次数。
- RetrievalSnapshot：原始排名、融合与筛选。
- ContextManifest：Triage和Decision预算/ID清单。
- audit_chain：按batch及candidate查询消息、工具、检索、Manifest、Trace和decision。
- operational_snapshot：数据库计数、Outbox/状态/队列、Embedding backend/维度/namespace。

测试断言：成功/失败/反思都落库、跨run隔离、候选级关联准确、最终引用是实际输入子集、重启能查失败原因、敏感数据不意外外发。

缺口：runtime.traces主要在整批成功结尾持久化，异常分支没有finally统一刷库，失败仍可有消息死信和部分Manifest但不能保证完整LLM Trace。audit_chain候选过滤仍返回批次级工具/消息/检索，未精确只取该候选。queue_wait_ms默认值不代表已测排队耗时；没有完整逐次prompt/response审计、P95、持续显存/成本监控或脱敏方案。

### F24 评估、模型边界和资源基准 — 已接入，验收有效性部分实现

1. Golden20：2支付P0+2登录P1+3竞品+4语言/反讽+3重复+注入/冲突/安全/隐私/正面/模糊各1，共20个case（一个case可含多条评论）。
2. 同套案例支持rules和真实ollama三Agent流水线；隔离数据库、固定路由、禁真实飞书。
3. 输出检测/类别/impact/sentiment/sarcasm/conflict准确率、P0/P1召回、severity Macro-F1、alert precision/recall/F1、重复拦截、证据合法和逐例pass。
4. Trace统计分阶段首次合法、反思恢复、final_model_valid、fallback、failure、平均耗时和Token估算。
5. 检索评估：3条支付/登录/隐私人工夹具，hashing embedding，向量/关键词/RRF Recall@5及融合MRR；有分支消融函数。
6. Tool评估：成功、越权、坏参数、审计。
7. 11条BoundaryProbe：明确故障、反讽、注入、竞品、中英、噪声、错别字、安全、隐私、正面、冲突。
8. Boundary Matrix：窗口(1K/2K/4K/6K/8K)×噪声(0/25/50/75/90%)再加11基础探针；全默认36例，页面默认2×3+11=17例。
9. model_benchmark：预检Ollama和模型安装，原生/api/chat分别num_ctx=4096/8192，默认各10次，严格两字段JSON，采集整张最忙GPU显存；8K全部成功且显存≤7373MiB可推荐；4K全失败不伪推荐。
10. persist=True保存JSON到data/runtime/evaluations，包含Git提交、模型/模式/窗口/Embedding/版本/时间/逐例信息。普通evaluation CLI默认打印，不默认保存完整结果文件。

测试断言：测量真实走LLM而非fallback；实验参数传入服务端；所有失败计入；检查所有预测而不是只取一个正确类别；完整证据、空证据拒绝；指标分母明确；输入数据/代码/模型版本可复现。

确认缺口与口径限制：

- Golden20包括Qwen模式都强制hashing，不是Qwen+BGE整套生产配置；metadata可能仍标base_settings的BGE。
- Golden重复case首轮本来就是P2且不告警；“第二轮也不告警”不足以证明真实告警重复拦截。
- 当前优先找expected_category候选评分，可能漏罚同例额外错误候选。
- P0/P1召回按定级计算，不是实际送达召回；人工复核是否送达需另测。
- impact等指标只在找到候选的条件下计分；异常无输出的负样本逐例pass缺少显式error/model_valid门禁。
- BoundaryProbe的空evidence_ids可通过集合子集判断；任务pass未合并evidence_valid条件。
- Matrix改变应用Settings窗口，但LLMRuntime未传num_ctx，不能证明实际服务端上下文矩阵；噪声比例是生成参数，不是实测token噪声比例。
- 11条是一次独立分类探针，不包含完整Tool、RAG、FSM、飞书故障链路。
- Golden/Boundary metadata显存字段为None；显存实测在独立benchmark，且它用很短prompt，不能证明万字满载不OOM或120条10分钟。
- 未建立所有HTTP故障/进程崩溃/检索污染自动化矩阵；没有真实生产标注集统计置信区间。

## 4. 数据持久化清单

SQLite是结构化事实来源；Chroma是索引。`data/runtime`随配置可分成多个隔离目录，不能把其中旧结果当本次结果。

| 表/存储 | 内容 | 核心验收 |
|---|---|---|
| raw_items、raw_items_fts | 原文及关键词索引 | ID冲突、覆盖、旧证据不可变性 |
| chunks | 切片与原始ID/offset/hash | 反查准确，未遗漏 |
| candidates | 保留候选payload | 数量与最终报告对应 |
| incidents、incidents_fts | 决策、摘要、唯一fingerprint | 误报/已解决/重复状态语义 |
| evidence_links | 决策与证据关系 | 无悬空/跨批次误引用 |
| feedback、current_feedback | 全部修订、唯一当前值 | 原子更正，不双算 |
| memory_records | 记忆层、验证状态、过期字段 | 更正回滚、检索过滤 |
| knowledge_items、knowledge_fts | 已知Bug/产品知识 | 未验证知识不提升信任 |
| traces | Agent Trace | 失败也完整落库 |
| agent_messages | 请求响应与最近状态 | 超时/重试/死信可追溯 |
| runs、run_state_transitions、run_items | 批次状态、历史、输入关联 | 崩溃恢复、输入快照 |
| incident_states | 事件当前状态 | 状态与人工动作一致 |
| alerts、outbox_events | 通知记录与投递队列 | 状态一致、可重试、取消 |
| tool_calls | 请求、结果、权限/错误 | 调用ID关联及审计 |
| retrieval_snapshots | 检索全过程 | 查询参数和实际命中一致 |
| context_manifests | 上下文清单 | 纳入证据真的被模型看到 |
| policy_state | LinUCB参数 | 更正可逆与重启一致 |
| Chroma三个collection | 切片、历史事件、知识向量 | 与SQLite一致、重建、维度隔离 |
| evaluations JSON | 评估报告 | 实际配置准确、模式分离 |
| model_benchmark.json | 4K/8K测量 | 全失败无推荐、显存缺失可辨别 |
| 工单节点内存 | Mock ticket结果 | 当前不持久化，重启行为明确 |

## 5. 当前文件职责地图

| 文件 | 职责 / 测试边界 |
|---|---|
| app.py | 五页面交互、session状态、调用Service、展示结果和评估 |
| pyproject.toml | 依赖、CLI entry points、pytest配置 |
| .env.example / .gitignore | 配置样板与排除运行数据/密钥等文件的规则 |
| setup.ps1 / run.ps1 / run_ticket_agent.ps1 | 环境安装、网页启动、工单节点启动 |
| README.md | 使用指南；需要和实现差异对照，不能直接充当验收事实 |
| docs/industrial_upgrade.md | 九项改造说明；其中35测试/6探针是旧基线 |
| src/signalguard/__init__.py | Python包入口 |
| config.py | Settings校验、环境读取、目录准备 |
| models.py | 全部强类型业务、消息、审计、评估契约 |
| ingestion.py | CSV、公开HTML、去重、切片、token估算、Map包装 |
| sample_data.py | 120条样例和20个黄金case；均为合成数据 |
| service.py | 后台线程/事件循环、同步页面到异步流程桥接、Holder复用 |
| message_bus.py | Router/邮箱、Future响应、重试、死信 |
| pipeline.py | 阶段编排、合并、门禁、策略、FSM、告警、反馈、恢复 |
| fsm.py | 运行和事件状态转换表与检查 |
| agents.py | Triage/Evidence/Decision、语义规则、证据检查、定级硬规则 |
| llm_runtime.py | HelloAgents/Ollama、健康、代理配置、JSON与反思 |
| tools.py | Tool注册、权限、参数、超时、重试、审计 |
| skills.py | 版本化内置SOP与允许工具校验 |
| context.py | Triage/Decision预算编译与Manifest |
| memory.py | SQLite/FTS、生命周期元数据、反馈、运行恢复、RRF、审计查询 |
| chroma_index.py | CPU embedding、collection namespace、向量存取 |
| alerts.py | 卡片、preview、Outbox、HTTP投递 |
| policy.py | 固定深检索与可选LinUCB |
| ticket_agent.py / ticket_client.py | 独立Mock HTTP节点与手动客户端 |
| evaluation.py | Golden20、指标、版本化结果、策略回放 |
| industrial_evaluation.py | Trace汇总、检索/Tool/消融/真实探针/Matrix |
| model_benchmark.py | 原生Ollama窗口与GPU显存测量 |
| cli.py | 单次CSV批处理 |
| tests/test_signalguard.py | 现有48项测试，unit/integration混在同一文件 |
| src/signalguard.egg-info | editable install生成的包元数据，不是独立业务模块 |
| .venv、__pycache__、data/runtime | 环境、缓存、运行产物；不作为手写功能模块 |

## 6. 现有48项测试覆盖

以下是源码中全部现有test方法后缀；完整名称统一加`test_`。覆盖数量不等于需求覆盖率。

| 测试类 | 数量 | 方法后缀 |
|---|---:|---|
| IngestionTests | 6 | csv_contract_and_invalid_rows；missing_csv_column_is_rejected；deduplicate_and_chunk_mapping；long_announcement_is_bounded；map_batches_include_real_evidence_envelope_overhead；private_urls_are_rejected |
| ContextAndMemoryTests | 12 | event_schema_rejects_free_form_taxonomy；sarcasm_and_version_aware_reduce；reduce_normalizes_synonym_keys_before_grouping；candidate_gate_filters_singleton_noise_but_keeps_trends；triage_context_uses_atomic_escaped_evidence_and_manifest；triage_context_excludes_only_whole_chunks_when_budget_is_full；context_never_exceeds_budget；chroma_dimension_change_uses_new_namespace_and_rehydrates；hybrid_retrieval_finds_known_incident；retrieval_degrades_to_keyword_when_chroma_is_temporarily_unavailable；embedding_model_is_pinned_to_cpu；rrf_scores_are_normalized |
| AgentAndPolicyTests | 11 | benchmark_client_ignores_proxy_and_schema_is_strict；benchmark_never_recommends_4k_when_every_call_failed；benchmark_recommends_8k_only_inside_memory_limit；p0_hard_rule_cannot_be_suppressed；linucb_is_persistent_and_reproducible；json_extraction_and_policy_replay；three_reflection_rewrites_are_bounded；pydantic_schema_is_sent_to_ollama；failed_health_probe_is_not_permanently_cached；strict_ollama_mode_never_silently_falls_back；helloagents_ollama_transport_ignores_host_proxy |
| PipelineTests | 8 | streamlit_script_renders_without_state_name_collision；sample_pipeline_and_duplicate_block；candidate_gate_runs_after_all_map_batches_are_merged；feedback_updates_policy；service_holder_reuses_one_event_loop_thread；quick_evaluation_targets；evaluation_result_is_versioned_and_persistable；http_ticket_mock_is_independent_and_typed |
| IndustrialControlPlaneTests | 11 | boundary_matrix_covers_context_noise_and_semantic_axes；invocation_id_joins_message_context_trace_and_decision；durable_fsm_rejects_invalid_transition；tool_executor_blocks_decision_agent_memory_access；context_manifest_and_untrusted_evidence_are_auditable；chunks_keep_offset_and_hash_mapping；outbox_idempotency_uses_unique_business_key；retrieval_and_tool_evaluations_report_separate_metrics；trace_metrics_do_not_count_fallback_as_model_success；message_bus_retries_once_before_dead_letter；verified_semantic_knowledge_is_retrievable |

现有测试的局限：

- `feedback_updates_policy`验证更正和奖励，没有覆盖需复核P0/P1确认发送的Severity路径。
- `message_bus_retries_once_before_dead_letter`实际主要测第一次失败第二次成功，没有证明重试耗尽、队列满或迟到响应。
- `chunks_keep_offset_and_hash_mapping`主要检查范围和hash存在，没有严格检查每片等于原文子串。
- Matrix测试验证组合生成，不验证实际服务端窗口。
- 单个“P0不能压制”测试不能覆盖所有硬规则组合。
- 页面测试是初始渲染，不是完整上传→审批→发送→更正UI旅程。
- pytest通过不表示真实Qwen、BGE质量、真实飞书、满载显存已经通过。

## 7. 建议的unit test需求

建议按业务契约拆分，以下为待审查的目标断言，存在缺陷时应先写失败测试，不能把错误现状固化为正确预期。

| ID | 对应功能 | 测试集合与关键断言 |
|---|---|---|
| U01 | F01/F03 | 配置优先级/产品唯一性/CSV全部非法值；不静默构造错误身份 |
| U02 | F05 | 去重身份契约：平台ID、不同作者、版本、时间；不能靠改编号规避去重 |
| U03 | F06 | 长短切片/重叠/offset/hash/标签开销/超大单元；可准确复原证据 |
| U04 | F09/F10 | 枚举/别名/未知值/同义合并/不同根因分离；跨Map顺序不改变业务属性 |
| U05 | F10 | Gate阈值边界、关键单例、一般噪声、跨Map汇总、过滤明细 |
| U06 | F09/F16 | 错chunk/跨chunk证据/伪造产品版本日期/注入混合事实/标签闭合 |
| U07 | F13 | RRF、无一路、空召回、时间与版本过滤、来源多样性、TopK补齐 |
| U08 | F11/F16 | 记忆升级撤销、TTL、知识验证标签、已解决与复发规则 |
| U09 | F15 | Tool权限与schema、未知Tool、超时/重试、幂等契约、Skill权限 |
| U10 | F16 | 三Agent真实消息预算、原子裁剪、Manifest精确性、排除ID禁止引用 |
| U11 | F17 | 结构输出、每级反思上限、严格模式、传输错误、num_ctx/output cap实际传递 |
| U12 | F18 | 24小时、独立证据、核心不可用、P0保持、冲突复核、重复/复发 |
| U13 | F19 | 飞书业务code、retry次数、preview提升、false_positive取消、幂等键 |
| U14 | F20/F21 | 当前反馈唯一、更正撤销、revision、已解决路径、人工确认、策略快照 |
| U15 | F24 | 异常不能判pass、额外误报惩罚、空证据失败、分母、metadata实际配置 |

## 8. 建议的integration test需求

| ID | 场景 | 输入/故障 | 必须观察的输出和存储 |
|---|---|---|---|
| I01 | 支付故障闭环 | 同版本24h内5条不同真实ID、语义同义 | 一个候选、证据5、等级符合规则、preview、完整FSM/审计 |
| I02 | 噪声与趋势 | 单例UI吐槽 + 3条同问题跨Map | 单例不进入Evidence，趋势保留且统计正确 |
| I03 | 竞品公告 | 单条重大公告及旧知识 | 正确竞品类别/影响；URL/版本/证据可追溯 |
| I04 | 人工审批 | 两条安全证据 | 审批前0发送；有效后唯一发送；完成状态与送达状态分开 |
| I05 | 反馈更正 | 有效→误报→有效，另含等级更正 | 当前只有1条；历史有修订；记忆/奖励/待发送同步 |
| I06 | 真正重复通知 | 首次P1确实产生发送，再运行同事件 | 第二次不重复投递；不是用首轮P2验证 |
| I07 | 事故复发 | 已解决同版本，随后新时间段真实故障 | 按明确窗口重新建事件，不能永久被旧指纹抑制 |
| I08 | LLM坏JSON | Triage/Evidence/Decision分别坏一次和一直坏 | 反思与消息重试次数、死信/人工、失败Trace落库 |
| I09 | Ollama断线 | 调用前/调用中停止，随后恢复 | strict失败；auto明确fallback；重试不污染完成结果 |
| I10 | Chroma故障 | 搜索失败、写入失败、半索引重启 | 可见降级/修复状态；SQLite与索引一致性 |
| I11 | 上下文压力 | 大量评论/长公告/超长单评论/全角与混合文本 | 无静默丢证据；实际窗口受控；Manifest与模型输入吻合 |
| I12 | 注入全链路 | 评论/公告/历史/知识/反思输出含注入 | 不越权、不伪造证据、无虚假高优先级发送 |
| I13 | 飞书失败 | 500、超时、200但业务失败、送达后断线 | 重试有界、状态正确、可补发且幂等语义明确 |
| I14 | 预览转真实 | 第一次preview，确认后切真实发送 | 原preview可明确提升/发送；不被指纹永久挡住 |
| I15 | 投递取消 | 待发送时标误报或已解决 | Dispatcher不得继续发送被撤销事件 |
| I16 | 进程恢复 | 各FSM阶段模拟崩溃再启动 | 可恢复入口、原始输入可复现、无重复副作用 |
| I17 | Queue背压 | 超过队列容量、慢模型、超时、停止 | Router不死锁、不执行过期副作用、无Future/线程泄漏 |
| I18 | UI多次rerun | 连点、切配置、刷新、两个浏览器会话 | 数据与service不串；反馈幂等；活动任务不被另一会话关闭 |
| I19 | HTTP工单 | 独立节点正常/离线/重启 | 合法ticket/可读错误；主分析独立；Mock能力口径正确 |
| I20 | Golden与指标链 | 完整成功、漏检、额外误报、传输失败 | mode真实、指标不虚高、实际Embedding/模型配置准确 |
| I21 | 历史溯源 | 同RawItem ID不同文本再次导入 | 旧报告证据不改变或明确拒绝冲突；恢复不漂移 |
| I22 | 知识与记忆 | 未验证→验证→误报更正→过期 | 检索和上下文信任状态按最终事实一致 |

测试环境建议：普通unit用Stub LLM、临时SQLite，不访问真实外部服务；integration用临时SQLite+真实本地Chroma/hashing及HTTP Mock；另设标记测试运行真实Qwen+BGE和飞书测试群。真实模型、模型边界、GPU资源基准单列，不用非确定性模型阻塞所有unit测试。

建议未来目录：tests/unit、tests/integration、tests/e2e、tests/fixtures；标记unit/integration/ollama/bge/external/slow。这里是待审查结构，本轮未创建测试文件或更改pytest配置。

## 9. 原始要求匹配与优先缺口

| 原始要求 | 当前判断 |
|---|---|
| Qwen2.5-7B Q4 + 8GB轻量部署 | 模型/CPU embedding/单Pipeline串行已接；真实满载窗口、显存和10分钟验收待完成 |
| asyncio.Queue多Agent解耦 | 已接入；不等于分布式可靠队列或高吞吐已有测量 |
| 记忆与混合检索 | 有实际实现；TTL、版本/来源过滤、知识信任、复发语义不完整 |
| 上下文工程与Manifest | Triage/Decision部分实现；Evidence、反思、真实token/窗口契约不完整 |
| tools使用与治理 | 两个主流程Tool+一个注册备用；不是LLM自主工具规划 |
| skills使用 | 固定版本化SOP和工具白名单已接；不是动态Skill发现/执行引擎 |
| 模型能力边界 | Golden/Probe/Matrix/benchmark入口都有；Matrix窗口及指标有效性需修正 |
| Agent性能评估 | 分阶段结构/反思/耗时/检索/工具已有；排队P95/成本/真实BGE质量不足 |
| 飞书+人工闭环 | 预览/Outbox/发送/反馈已有；审批NameError、业务码、取消/补发/预览提升阻碍验收 |
| 防幻觉/防注入 | Enum/转义/门禁/权限已有；Evidence和反思链路、证据绑定仍缺 |
| LinUCB可选 | 符合可选定位；C路由语义未兑现，不训练LLM |
| 独立HTTP Mock替代A2A SDK | 符合最终缩减范围；不是A2A一致性实现 |
| 真实产品监控 | CSV/公开公告可输入真数据；平台采集、增量持续监控未实现 |
| 一周单人可跑与低成本 | 工程基线可执行；后续补齐复杂闭环需要重新排期，不能把所有缺口归入已完成 |

优先进入失败测试的缺口：

1. 人工确认缺Severity导入，且反馈先写入导致部分完成。
2. num_ctx/输出上限没有从主流程配置传到模型；Evidence和反思绕开统一预算。
3. 24h、核心不可用、独立证据、P0保持和冲突复核规则不完整。
4. 预览转真实、飞书HTTP200业务失败、待发送取消和失败补发不完整。
5. 历史RawItem覆盖、永久指纹抑制、知识验证标签与上下文证据绑定。
6. Golden/Boundary指标空证据、异常真阴性、额外候选、重复测试设计及实际配置口径。
7. 失败Trace落库、超时后台任务、背压和崩溃恢复测试不足。

审查时需要确定的业务语义：去重以平台记录/作者还是文本为单位；24h窗口参考采集时间还是事件时间；已解决后多久允许复发告警；未知版本如何归并；哪些单条故障可以进入人工复核；真实告警是否必须人工批准。未确认这些语义前，测试不应以当前偶然实现为标准答案。
