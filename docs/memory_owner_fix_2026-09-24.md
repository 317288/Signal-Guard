# Chroma 检索生命周期修复

## 问题与范围

真实批次 `monitor-2feca55666a846bf9f14` 完成 486 条 Map 和 Reduce 后，在
Evidence 的 `search_memory` 失败。主进程持有 PersistentClient，旧工具又在
子进程构造 MemoryStore，重复打开同一索引，并可能在异常时强制终止子进程。
日志证实 HNSW 加载失败；没有证据能将全部索引故障唯一归因于该机制或 OneDrive。

进一步的独立最小复现定位到了关键路径问题：同一个 Python/Chroma 环境中，
新建 1,100 条三维向量，关闭进程，再开新进程读取：纯 ASCII 目录成功，
中文目录失败且报同一 HNSW loading error。两组都在临时目录中，不依赖 OneDrive。
所以不能将单进程化当作充分修复；必须解决 Windows 非 ASCII 路径的持久化问题。

## 修改

- search_memory 复用现有 MemoryStore，不再启动进程或重新加载 BGE。
- 保留输入校验、Agent 权限、ToolCall/ToolResult、RetrievalSnapshot 和 RRF。
- 每个 Chroma 目录增加 OS 所有权锁；客户端操作增加 PID 校验及串行锁。
- 检索前后检查取消/截止时间；超时结果不返回给 Agent，不重试慢调用。
- 本地原生调用不能安全强杀线程：关闭时等待工作结束；30 秒未退出则保留所有权，明确报错，不启动第二个客户端。
- 清理初始化失败时的连接；启动错误显示底层原因。
- 删除旧的子进程 MemorySearchHandler；其他工具仍可使用可终止的进程隔离。
- Windows 非 ASCII 请求路径自动映射到 `%LOCALAPPDATA%/SignalGuard/vectors/<路径哈希>`。
  可用 SIGNALGUARD_VECTOR_ROOT 覆盖为纯 ASCII 持久目录。只从 SQLite 重建，不复制损坏 HNSW。
  中文用户名导致默认目录仍非 ASCII 时明确要求配置，不偷偷回退到不安全路径。

## 验证策略

1. 写入新评论后走真实注册工具查询，关闭再重新打开查询。
2. 权限拒绝、第二客户端拒绝、进程归属拒绝、超时结果丢弃。
3. 完整流水线不绕过 Evidence 的工具执行器。
4. 全部 pytest 回归。
5. 真实 SQLite 备份，旧索引原地隔离，从 SQLite 重建。
6. 真实 Qwen 续跑失败批次；禁用外发；不重算已有 Map。
7. 再次启动并通过工具检索，检查 vector_status=ok，不能用 FTS 降级冒充通过。
8. 自动回归测试：中文逻辑路径写入 1,100 条后，由独立 Python 进程重新打开。

## 数据安全与边界

旧索引保留在 `chroma.quarantine-owner-fix-20260924-171129`。
SQLite 备份为 `signalguard.backup-20260924-memory-owner.db`。
未删除原文、Map、历史事件。未更改飞书配置或定时任务，未推送 GitHub。
该修复不代表长期稳定性、硬件故障或云盘同步风险已通过验证。

## 最终结果

- 最终代码全套 pytest：287 通过，0 失败、0 跳过；约 93 秒。
- 1,100 条向量、中文逻辑路径、独立新进程重开回归通过。
- 真实索引迁移：1,054 条原文向量、5 条历史事件向量；原文索引 ID 与 SQLite 一致。
- 新进程重开后真实 search_memory 成功，vector_status=ok，没有用关键词降级冒充通过。
- 真实批次续跑完成，search_memory 4 次成功，最终 3 个 P3，未真实外发。
  其中一个 DecisionAgent 证据引用校验失败，按既有策略转人工；不宣称模型输出全部正确。
- 实际独立 Worker 的 recoverable_runs 和 operational_snapshot RPC 均通过。
  返回 1 个待恢复列表项需区分人工审核状态，不表示又发生索引启动故障。
- 当前物理向量路径：`C:/Users/31728/AppData/Local/SignalGuard/vectors/56f75ee80544f6e28ba3`。
- 原始 SQLite、Map 缓存、审核记录保留；旧索引没有删除。业务代码未 push。
