# SignalGuard

面向产品和运营人员的本地舆情监控应用：收集 Steam 中英文评论，提取异常，检索历史证据，生成 P0–P3 风险判断，并提供人工审核和飞书通知。

这是可运行的开发与验证项目。真实采集、模型推理、恢复和通知代码已实现；业务验收仍发现漏检、误候选、分类错误及事实遗漏，不能作为无人值守生产告警系统直接上线。飞书有模拟故障测试，历史验收没有真实外发。

## 1. 功能与架构

```text
Steam 公开评论 / CSV / 公开公告
  → 增量采集、版本冻结、去重与切片
  → TriageAgent：逐句观察、异常分类、Map/Reduce
  → EvidenceAgent：原文读取、历史检索与证据核验
  → DecisionAgent：风险分级、结构校验与硬规则
  → 人工审核 → 事务性 Outbox → 飞书 Webhook
                    ↘ 反馈更新记忆可信状态
```

- **自定义有状态工作流**：不是 LangGraph 或 AgentScope。三个 Agent 在同一个独立 Worker 进程中，由有界异步邮箱传递结构化消息；当前批次和模型推理受串行控制，不代表三个模型并行运行。
- **运行与恢复**：Streamlit/CLI 通过令牌认证的本机 HTTP 调用 Worker。SQLite 保存工作单元、快照、检查点和调用记录，已完成的 Map 可复用。关闭网页不会停止后台任务。
- **工具与上下文**：EvidenceAgent 可读取原文、检索记忆、检查历史事件；其他两个 Agent 没有这些工具权限。版本化 SOP、Token 预算、JSON Schema、Pydantic 和原文引用校验约束处理过程，失败后有界修复或转人工。
- **混合检索与记忆**：BGE CPU Embedding + Chroma + SQLite FTS5，以 RRF 和时间衰减排序。原始评论、推断事件和已验证知识区分可信状态，人工反馈可确认或撤回长期记忆。
- **持久化通知**：事务保存事件及待发送记录，本地幂等键抑制重复入队。超时或不可验证回执记为 `unknown_delivery`，不盲目重发；不承诺外部通知恰好发送一次。

主链路使用原生 Ollama 请求，`hello-agents` 依赖和旧适配器仍保留。HTTP 工单为 Mock，不是标准 A2A；没有 MCP 集成。LinUCB 是可选实验，默认固定本地深度检索；云端配置不构成实际云模型调用链路。

## 2. 部署条件

推荐 Windows、Python 3.11、Git、Ollama。项目声明 Python >=3.10，以下命令使用 Windows PowerShell；Linux/macOS 和容器部署未做同等验收。

- 默认模型 `qwen2.5:7b-instruct-q4_K_M`，上下文 4096。开发验证使用单张 8GB 显卡，实际资源需求随模型和负载变化。
- 首次安装需访问 Python 包源；真实推理需下载 Ollama 模型和 `BAAI/bge-small-zh-v1.5`。BGE 在 CPU 运行。
- Steam 采集需访问公开评论接口；飞书发送需访问自己的机器人 Webhook。
- 端口：网页 8501、Worker 8911、Ollama 11434、可选工单 Mock 9999。Worker 固定监听 `127.0.0.1`。
- 当前为本机单用户部署；网页没有公网用户鉴权，不应直接暴露到公网。

## 3. 下载与安装

```powershell
git clone https://github.com/317288/Signal-Guard.git
Set-Location Signal-Guard
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

下文所有命令都在克隆出的项目根目录（包含 `app.py` 和 `pyproject.toml`）运行；本机旧工作区中该目录名为 `signalguard/`。升级时保留自己的 `.env`。全新目录也可执行 `Set-ExecutionPolicy -Scope Process Bypass` 后运行 `./setup.ps1`；手动命令便于逐步检查安装失败。

### 配置 `.env`

```dotenv
SIGNALGUARD_LLM_MODE=ollama
SIGNALGUARD_TRIAGE_MODE=facts
SIGNALGUARD_MODEL=qwen2.5:7b-instruct-q4_K_M
SIGNALGUARD_OLLAMA_BASE_URL=http://127.0.0.1:11434
SIGNALGUARD_CONTEXT_WINDOW=4096
SIGNALGUARD_EMBEDDING_MODEL=BAAI/bge-small-zh-v1.5
SIGNALGUARD_DB_PATH=./data/runtime/signalguard.db
SIGNALGUARD_CHROMA_PATH=./data/runtime/chroma
SIGNALGUARD_FEISHU_WEBHOOK=
SIGNALGUARD_ALLOW_REAL_ALERTS=false
```

`ollama` 要求真实模型可用；`rules` 用于流程演示；`auto` 在模型不可用时允许规则回退，不能将回退结果当模型成绩。

Windows 下 Chroma 非 ASCII 路径会映射到 `%LOCALAPPDATA%/SignalGuard/vectors/<路径哈希>`。如默认路径仍含中文，设置一个可写、持久、纯 ASCII 路径，例如 `SIGNALGUARD_VECTOR_ROOT=C:/SignalGuard/vectors`。原始数据以 SQLite 为准，不要复制损坏的 HNSW 索引。

## 4. 第一次启动与网页操作

先启动 Ollama 桌面程序；没有服务时在独立终端运行 `ollama serve`，不要重复启动已占用 11434 的服务。

```powershell
ollama pull qwen2.5:7b-instruct-q4_K_M
ollama list
Invoke-RestMethod http://127.0.0.1:11434/api/tags
.\.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1 --server.fileWatcherType none
```

打开 <http://127.0.0.1:8501>。首次分析自动启动 Worker 并加载 Embedding，可能需要等待下载。仅选规则模式也可能下载 BGE；若要跳过模型下载演示，启动前设置 `$env:SIGNALGUARD_EMBEDDING_MODEL='hashing'`。Hashing 仅用于功能验证，不代表真实语义检索；恢复真实检索时删除此环境覆盖并重启应用与 Worker。

### 示例与 CSV

1. 选择“固定回归：示例与CSV”。
2. “① 产品与模型”：填写自家产品及最多两个竞品。首次可选“只用规则回退”，真实模型测试改为“只用Ollama”。
3. “② 数据与分析”：点击“直接载入120条示例数据”，或上传 CSV 后点“读取上传CSV”，再点“开始分析”。
4. “③ 事件与告警”：查看等级、原始引用、核验结果、卡片预览及完整调用级审计链。
5. “④ 反馈与RL”：记录有效、误报、重复或已解决等反馈。默认固定深度检索，不需要启用 RL 实验。
6. “⑤ 评估与边界”：规则回归与真实 Qwen 测试分开执行、分开解读。

### 真实 Wallpaper Engine 监控

1. 选择“真实监控：Wallpaper Engine”。当前网页固定产品与 App ID `431960`，使用 Ollama。
2. 在“② 数据与分析”点击“立即执行一轮监控”，采集中英文评论，处理本轮全部冻结待办，汇总 24 小时窗口。
3. 查看采集、待办、Map 完成量和缓存进度。每 20 条是进度分组，不是最多分析 20 条；首轮可能较慢。
4. 重开网页可点“读取最近一次真实监控结果（含定时任务）”，读取保存结果不会重复调用模型。

各入口的数据目录独立：

| 入口 | 相对项目根目录的 SQLite 路径 |
| --- | --- |
| 网页示例/CSV | `data/runtime/regression-ui/signalguard.db` |
| 网页 Wallpaper / 对应定时任务 | `data/runtime/steam-wallpaper-schinese-clean/signalguard.db` |
| CLI 默认 | `.env` 中的 `SIGNALGUARD_DB_PATH` |

网页覆盖数据库路径，以页面模型、Webhook 和发送开关为准；`.env` 填了 Webhook 不代表网页已开启发送。

## 5. CSV 与其他 Steam 产品

CSV 使用 UTF-8，包含以下全部表头，时间推荐 ISO 8601 并带时区：

```csv
id,product,source,created_at,version,rating,text,url
r001,星河App,app_store,2026-09-28T10:00:00+08:00,6.2.1,1,升级后支付页面闪退,https://example.com/r001
```

`source`：`app_store`、`support`、`social`、`announcement`、`rss`、`pasted`、`other`。产品名应与选择的自家产品或竞品一致。真实监控按时间窗口筛选，不要把过期样例当当前事故。

```powershell
# CSV：使用 .env；可加 --rules-only
.\.venv\Scripts\python.exe -m signalguard.cli --csv ./reviews.csv --own-product 星河App

# 与网页 Wallpaper 共享数据；其他产品替换 ID、名称、数据目录
.\.venv\Scripts\python.exe -m signalguard.steam_collector `
  --app-id 431960 --product "Wallpaper Engine" `
  --db-path ./data/runtime/steam-wallpaper-schinese-clean/signalguard.db `
  --chroma-path ./data/runtime/steam-wallpaper-schinese-clean/chroma `
  --llm-mode ollama --group-size 20
```

Steam 命令加 `--collect-only` 可仅采集。该命令强制关闭真实告警，不能只修改 `.env` 让定时采集外发。新产品默认使用通用规则，专属配置见 `src/signalguard/profiles/`。

## 6. 飞书与人工审核

1. 在自己的飞书群配置自定义机器人，取得 Webhook，按机器人的设置允许当前发送方式。
2. 在网页填写 Webhook，保持“允许真实发送飞书告警”关闭，先检查分析结果和卡片预览。
3. 确认接收群和内容后开启发送。只有符合告警条件的 P0/P1 才发送；需要人工审核的事件必须先确认。
4. 在反馈页更新判断；反馈历史和记忆可信状态持久保存，误报/重复不会升级为已验证知识。

明确失败可有界重试，单次发送流程最多三次尝试。超时、无效回执或发送中进程退出可产生 `unknown_delivery`，先人工检查飞书是否收到，不直接重发。Outbox 幂等属于本地控制，不保证远端恰好一次送达。

不要上传 `.env`、数据库、Worker token 或运行日志。历史验收禁用了真实外发，代码支持发送不代表已验证实际送达率。

## 7. 每 12 小时运行（Windows）

先手动成功运行一轮，再注册任务：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\install_steam_schedule.ps1 -AppId 431960 -Product "Wallpaper Engine"
Get-ScheduledTaskInfo -TaskName SignalGuard-Steam-431960
```

新任务约两分钟后首次启动，每 12 小时重复；同任务不并发，最长四小时。已存在任务只更新执行动作，保留触发器、账户和电源条件。依赖当前用户登录、机器开机及 Ollama 可用，默认电源设置可能限制电池运行，不是全天候服务器部署。

```powershell
# 暂停任务，恢复用 Enable-ScheduledTask
Disable-ScheduledTask -TaskName SignalGuard-Steam-431960
```

关闭网页不会取消计划任务或停止 Worker。

## 8. 维护、备份与故障排查

- **日志**：`data/runtime/worker/worker.log`；启动失败先检查该日志与 8911 端口。
- **备份**：暂停定时任务，等任务结束并停止 Worker，备份对应数据目录（含存在的 SQLite WAL/SHM 文件）、`.env` 和实际向量目录。不要在写入时仅复制主 `.db`。
- **升级**：暂停任务、等待完成、关闭 Streamlit 和 Worker；执行 `git pull --ff-only`、`pip install -e ".[dev]"`，再启动。代码或配置变化可能触发恢复兼容性检查，不强制续跑不兼容快照。
- **停止 Worker**：无运行任务时可核实以下 PID 后停止，下次访问会自动启动。关闭网页本身不停止它。

```powershell
$workerToken = Get-Content ./data/runtime/worker/token -Raw
$workerInfo = Invoke-RestMethod http://127.0.0.1:8911/health -Headers @{Authorization="Bearer $workerToken"}
if ($workerInfo.service -ne 'SignalGuard-v2') { throw 'Unexpected service' }
Get-Process -Id $workerInfo.pid
# 确认没有分析或发送任务后执行
Stop-Process -Id $workerInfo.pid
```

| 现象 | 排查 |
| --- | --- |
| Ollama 不可用 | 检查 `/api/tags`、`ollama list`、模型名和 11434；严格模式失败不能用规则结果冒充 |
| 首次分析慢 | 检查 BGE 下载、Worker 日志；模型串行推理，首轮不保证秒级完成 |
| HNSW loading error | 先备份，使用纯 ASCII 向量路径，检查另一进程占用；停止所有使用者后隔离损坏索引，让空索引从 SQLite 重建 |
| 上下文超预算 | 保持默认 4096，检查输入切片和日志；系统会明确拒绝过量输入，不承诺无限长度 |
| 窗口未完整覆盖 | 检查采集错误和待办，保留人工审核，不将部分评论当完整统计 |
| 飞书未收到 | 检查等级、审批、页面发送开关、Webhook 和 Outbox 状态；Steam CLI 默认不发送 |
| 看不到之前数据 | 对照第 4 节目录；网页真实、回归与 CLI 默认数据库互相独立 |

## 9. 测试、结果与边界

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m signalguard.evaluation
# 可选评估，先阅读模块并确保真实模型可用
.\.venv\Scripts\python.exe -m signalguard.industrial_evaluation
```

回归测试使用隔离数据，不等同于模型业务验收。模型评测消耗本地推理时间。`scripts/` 中部分脚本服务于固定日期验收，依赖对应数据或本地运行产物，不是通用部署入口。

历史记录：2026-09-24 工程回归 287 项通过；2026-09-23 隔离验收包含 120 条真实评论和 50 条合成样例：

| 指标 | 结果 |
| --- | --- |
| 真实明确异常召回 | 12/14，85.71% |
| 真实无事件评论误候选 | 5/81，6.17% |
| 真实检出样例事实完整性 | 11/12，91.67% |
| 合成异常召回 | 49/50，98% |
| 合成检出样例事实完整性 | 30/49，61.22% |

这些是候选提取指标，不是告警准确率。事实完整性由助手对照批准答案核对，非独立评审；真实组分层抽样，不代表线上自然分布。业务验收未通过，工程测试不能替代语义质量评估。20 条重复批处理分诊调用由 29 降为 0，其他 Agent 仍可能调用模型。

详见 [真实验收报告](docs/blind_acceptance_report_2026-09-23.md)、[逐例审计](docs/blind_acceptance_case_audit_2026-09-23.md)、[检索修复](docs/memory_owner_fix_2026-09-24.md)。报告引用的部分本地运行日志不随代码分发。

## 10. 可选 HTTP 工单 Mock

```powershell
.\run_ticket_agent.ps1
# 在另一终端验证
Invoke-RestMethod http://127.0.0.1:9999/health
Invoke-RestMethod http://127.0.0.1:9999/.well-known/agent-card.json
```

网页可调用“通过HTTP Agent创建Mock工单”。这是内存保存工单的本机 HTTP 演示服务，重启丢失，不是实际工单平台或标准 A2A。

## 11. 代码导航

| 路径（Python 模块位于 `src/signalguard/`） | 职责 |
| --- | --- |
| `app.py` | Streamlit 界面 |
| `worker.py`、`worker_client.py`、`service.py` | 本机 RPC、后台服务和事件循环 |
| `durable_pipeline.py`、`durability.py`、`fsm.py` | 工作单元、检查点、恢复和状态迁移 |
| `agents.py`、`fact_triage.py`、`conflict_ledger.py` | 三 Agent、事实提取和证据核验 |
| `message_bus.py`、`tools.py`、`skills.py` | 邮箱、权限工具和版本化 SOP |
| `compiled_context.py`、`runtime_v2.py` | 上下文预算、原生 Ollama 与校验重试 |
| `memory.py`、`chroma_index.py` | SQLite、FTS5、向量索引与混合检索 |
| `steam_collector.py`、`ingestion.py`、`monitoring.py` | 采集、冻结、切片与窗口进度 |
| `alerts.py`、`ticket_agent.py` | 飞书 Outbox 与工单 Mock |
| `tests/`、`docs/`、`scripts/` | 测试、历史验收记录和辅助脚本 |

当前不提供已经验收的 Docker 镜像、分布式集群或公网多用户部署方案。
