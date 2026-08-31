# SignalGuard 工业级 Agent 改造说明

## 九项改造与代码位置

| 改造项 | 主要实现 |
|---|---|
| 持久化 FSM | `fsm.py`、SQLite `runs/run_state_transitions/incident_states` |
| 可靠消息与 Outbox | `message_bus.py` 有界重试/死信，`alerts.py` + `outbox_events` |
| Tool 治理 | `tools.py` 的 Registry、Executor、Pydantic 参数、权限、超时与审计 |
| Skill SOP | `skills.py` 的三个版本化 Skill，Trace 记录名称和版本 |
| 分层记忆 | `memory_records` 的 kind/verification，人工反馈升级长期记忆 |
| 混合检索 | Chroma + FTS5/中文 LIKE 降级 + RRF + 检索快照 |
| 上下文工程 | ChunkInsight Map、Feature/Symptom枚举归一化、Candidate Gate、确定性 Reduce、offset/hash、Triage/Decision ContextManifest、转义后的原子证据块与注入后置门禁 |
| 模型边界 | `industrial_evaluation.py` 的六类真实 Qwen 探针 |
| Agent 性能评估 | 分阶段 Trace、检索/Tool 指标与检索分支消融 |

## 安全控制面

宏观流程由 FSM 决定，LLM 不能改变状态拓扑。EvidenceAgent只能使用只读证据工具；DecisionAgent没有检索和告警工具权限。所有 P0/P1 先经过 Pydantic、Error-Reflection、硬规则、证据 ID 校验和重复指纹检查。需要人工复核的事件不会在审批前发送。

## 8GB 显存约束

Qwen2.5-7B Q4 通过一个 `asyncio.Semaphore(1)` 串行推理。采集、队列、SQLite、Chroma、Tools 和通知 I/O 仍可异步运行。BGE 显式固定 CPU，不与 Ollama 抢占显存。

## 当前验证基线

- pytest：35项通过。
- 真实 Qwen 小批次：4条支付评论聚合为1个候选，三个 Agent 均首次结构化成功，FSM完成，0死信。
- Tool：合法调用成功，DecisionAgent越权检索被拒绝，坏参数被Pydantic拒绝。
- 小型检索夹具：Chroma、关键词和RRF Recall@5均为1.0，MRR为1.0；仅证明工程链路，不代表生产数据指标。
- 六条真实模型边界：首次结构化成功率1.0、证据合法率1.0、任务准确率5/6。未通过项为竞品功能被正确分类，但模型没有建议升级处理。

完整边界结果保存在 `data/runtime/industrial_boundary_latest.json`。这些数字是本机小样本基线，不能写成生产准确率。

## 下一阶段数据工作

当前结构已经允许接入真实数据，但生产评估仍需要业务标注：至少准备真实候选事件、历史相似事故、检索相关性和最终处理结果。快速20条黄金集用于代码回归，真实 Qwen 评估、检索评估和告警准确率必须单独报告。
