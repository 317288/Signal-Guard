# Wallpaper Engine 实时监控与产品配置

> 2026-09-17 已升级为整轮自动处理和24小时窗口Reduce。20现在是内部进度分组，不是单次处理上限。详细日志见 [窗口监控升级](window_monitoring_2026-09-17.md)。下方9月16日验收记录保留为历史，不代表当前待处理条数。

## 数据边界

- `src/signalguard/profiles/generic.json`：原固定回归业务。原支付、登录等测试不改成壁纸问题。
- `src/signalguard/profiles/wallpaper_engine.json`：Wallpaper Engine 功能别名、症状别名、核心功能、独立证据数量/时间窗口、平台归因与噪声词表。
- `product_profiles.py`：校验本地配置、选择产品规则、归一化和高精度预过滤。配置不是从评论或远程网页加载的；修改后重启 Worker。新增别名只改 JSON；增加全新标准功能类别还需扩展 `FeatureType` 并加测试。
- 词表在 Python 中执行，不把完整词表反复塞进 4K Prompt。Agent 只接收精简业务规则；运行快照保存完整配置，配置变化阻止旧任务用新规则错误恢复。
- 网页提供“固定回归：示例与CSV”和“真实监控：Wallpaper Engine”两种工作区。切换清理页面当前输入/结果，不删除数据库。

## 目录与防混用

| 内容 | 路径 |
| --- | --- |
| 真实 Steam 采集、待处理队列、分析、记忆 | `data/runtime/steam-wallpaper/signalguard.db`、同目录 `chroma/` |
| 6 条真实样本的独立验收 | 同目录 `live-acceptance.db`、`live-acceptance-chroma/` |
| 网页 CSV/模拟数据回归 | `data/runtime/regression-ui/` |
| 固定功能测试 | `tests/test_product_profiles.py`，pytest 临时库 |

真实工作区禁止加载示例/CSV/竞品公告，强制 Ollama 模式；下载的原文、作者/来源 ID 不会作为 Git 提交内容。
“读取最近一次真实监控结果（含定时任务）”只读 SQLite，不重新调用模型。

## 噪声和业务门禁

1. 原始数据先保存，再过滤。符号画（如 `x x √`）、明确无故障的转载/求赞、简单好评在 Map 前过滤，`InputQualityGate` 保存 revision ID 和原因。
2. 含具体故障的转载不直接删除；不能充当独立故障用户。含糊、反讽、多语言评论交给模型进一步判断。过滤规则不是全语言完美分类器。
3. 模型可以返回 `insights=[]`。Reduce 原有候选门槛继续阻挡无行动价值内容。
4. Wallpaper 核心功能为壁纸加载、运行稳定性、资源占用、多显示器和创意工坊。支付/登录不再是该产品的默认核心流程。
5. 明确 Steam 商店/购买/退款/平台下载问题记为平台或混合归因，P2 上限、不自动告警、转人工。关键词归因不等于证明根因，复杂表述仍需模型和人工判断。
6. 高等级门槛：运行快照前 24 小时内、至少 5 个独立用户、非相同文本、核心功能阻断。达标为 P1 且需人工确认；评论不自动证明 P0。安全/隐私/丢失类独立证据另外检查。
7. 单条故障、旧评论聚集、复制刷屏不为了演示升级 P1。正常结果允许零事件、零告警。

## 手动采集与分析

在项目根目录 PowerShell：

```powershell
# 只采集，无模型调用
& .\.venv\Scripts\python.exe -m signalguard.steam_collector `
  --app-id 431960 --product "Wallpaper Engine" `
  --db-path "./data/runtime/steam-wallpaper/signalguard.db" `
  --chroma-path "./data/runtime/steam-wallpaper/chroma" --collect-only

# 采集并自动处理本轮全部待办，每20条仅显示为一组进度
& .\.venv\Scripts\python.exe -m signalguard.steam_collector `
  --app-id 431960 --product "Wallpaper Engine" `
  --db-path "./data/runtime/steam-wallpaper/signalguard.db" `
  --chroma-path "./data/runtime/steam-wallpaper/chroma" `
  --llm-mode ollama --group-size 20

# 回归；不需要 Steam 网络或 Qwen
& .\.venv\Scripts\python.exe -m pytest -q

# 真网络/真模型抽样验收（不属于pytest）
& .\.venv\Scripts\python.exe scripts/verify_wallpaper_live.py
```

CLI 定时路径固定深度检索、禁止真实飞书发送，避免环境变量意外开启外部通知。飞书真实发送仍需在网页明确授权。

## 采集限制

- 首次按更新时间分页，直到覆盖最近24小时或达到20页上限；每页最多100条。旧版没有覆盖证明的单页采集会自动补采一次。
- 之后按水位与5分钟重叠增量采集，每次最多20页；游标未完成会保留。
- 一轮冻结所有待办（含历史积压），自动逐条小上下文提取，再统一聚合24小时窗口；20仅是进度分组。新到数据留下一轮，失败恢复已完成Map，不重新调用模型。单轮4小时保护上限，不承诺任何流量下都能及时清空。
- 原评论更新生成同 source_record_id 的新不可变 revision；旧原文仍可溯源。没有版本号不编造，没有星级不把推荐值伪造成星级。
- `outside_window` 表示本页返回但早于增量窗口的记录，不能把这部分叫作当次逐条比较的 unchanged。

## 12 小时 Windows 任务

安装脚本：`scripts/install_steam_schedule.ps1 -AppId 431960 -Product 'Wallpaper Engine'`。
独立任务名 `SignalGuard-Steam-431960`；路径固定真实库，Ollama 严格模式，每轮自动处理冻结的全部待办，不需要网页开着。
当前 Windows 用户需登录、电脑开机联网、Ollama 可用。保留 Windows 默认电源保护：电池供电时不启动、转为电池时停止，所以请接通电源。不是云端全天在线服务。

```powershell
Get-ScheduledTask -TaskName 'SignalGuard-Steam-431960'
Get-ScheduledTaskInfo -TaskName 'SignalGuard-Steam-431960'
# 暂停/恢复（不删除任何评论）
Disable-ScheduledTask -TaskName 'SignalGuard-Steam-431960'
Enable-ScheduledTask -TaskName 'SignalGuard-Steam-431960'
```

## 2026-09-16 验收记录

- 项目 Python 采集器：真实入库100条，invalid=0。
- 重复采集：inserted=0；增量窗口内2条 unchanged、98条 outside_window；无重复插入。
- 再读取公开响应：100条原文逐字相同，source_record_id、platform、source_product_id 与评论链接核对通过。
- 更新回归：独立临时库模拟同一评论变更，旧版本保留、新版本入库，重复运行不新增。不声称观察到了真实 Steam 用户恰好编辑评论。
- 真 Qwen 抽样：6条真实评论（优先差评、限制长度；不是随机代表性样本）产生1条壁纸不可用 P2、需复核、无即时告警。72.35秒，14次模型请求含1次 Evidence 语义校验重试，未使用规则回退。
- 该次 EvidenceAgent 首次错误赋予非零重复概率，在缺少历史事故引用时被拦截，反思后成功；后续提示词增加明确限制。
- 正式 CLI/Worker 路径：6条真实队列项完成，零事件零告警；状态从 pending 更新 analyzed。其余94条保持待处理。
- Streamlit 初始页面、真实工作区切换、读取任务持久化结果：异常数均为0。
- 初版完整产品配置导致4K预算不足，未绕过预算或放大上下文；已改精简规则、真实 Draft Schema 预算预检，并增加真实长度 revision ID 的4K测试。
- 最终pytest：78项通过，0失败/错误/跳过，99.665秒；2项第三方弃用警告，不影响通过。
- 任务已注册启用：`SignalGuard-Steam-431960`，间隔`PT12H`，首次计划时间2026-09-16 22:33:53（本机时区）。注册时Ready、尚未执行；不能把注册成功当作长期调度已验证。
- 22:34:43手动请求首次启动后状态为Queued；当时数据库没有新增采集记录，因此不将LastTaskResult=0解读成该轮采集已完成。下一计划时间2026-09-17 10:33:53。定时任务已启用，但尚未验证计划任务实际完成一轮；手动CLI/Worker路径已通过。
- 运行证据 JSON/XML 保存在 `data/runtime/`，不上传含真实评论的报告。

这些结果证明采集和模型路径可工作，不代表真实评论分类准确率已达到某个百分比。全语言噪声、模糊归因、讽刺仍需标注评估和人工反馈。
