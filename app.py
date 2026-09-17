"""SignalGuard Streamlit dashboard."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))

import streamlit as st

from signalguard.ticket_client import create_ticket
from signalguard.config import Settings
from signalguard.evaluation import run_golden_evaluation, run_policy_replay
from signalguard.industrial_evaluation import (
    run_model_boundary_evaluation,
    run_boundary_matrix_evaluation,
    run_retrieval_evaluation,
    run_tool_evaluation,
    summarize_agent_traces,
)
from signalguard.ingestion import (
    fetch_public_announcement,
    load_review_csv,
)
from signalguard.models import (
    FeedbackLabel,
    ProductConfig,
    RawItem,
    SourceType,
    utc_now,
)
from signalguard.worker_client import PipelineServiceHolder
from signalguard.sample_data import build_sample_items, sample_csv_text


st.set_page_config(
    page_title="SignalGuard",
    page_icon="🛡️",
    layout="wide",
)


def _init_state() -> None:
    defaults = {
        "items": [],
        "report": None,
        "service": None,
        "feedback_log": [],
        "evaluation": None,
        "qwen_evaluation": None,
        "retrieval_evaluation": None,
        "tool_evaluation": None,
        "boundary_evaluation": None,
        "boundary_matrix_evaluation": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _settings(
    llm_mode: str,
    context_window: int,
    feishu_webhook: str,
    allow_real_alerts: bool,
    policy_mode: str,
) -> Settings:
    folder = PROJECT_ROOT / "data/runtime" / ("steam-wallpaper" if live_mode else "regression-ui")
    return Settings.from_env(
        db_path=folder / "signalguard.db",
        chroma_path=folder / "chroma",
        llm_mode=llm_mode,
        context_window=context_window,
        feishu_webhook=feishu_webhook,
        allow_real_alerts=allow_real_alerts,
        policy_mode=policy_mode,
    )


@st.cache_resource
def _service_holder() -> PipelineServiceHolder:
    """One holder survives Streamlit's top-to-bottom script reruns."""
    return PipelineServiceHolder()


@st.cache_resource
def _monitor_executor():
    from concurrent.futures import ThreadPoolExecutor
    return ThreadPoolExecutor(max_workers=1, thread_name_prefix='monitor-ui')


@st.fragment(run_every='3s')
def _monitor_progress():
    from signalguard.monitoring import read_status
    try:
        status = read_status(PROJECT_ROOT / 'data/runtime/steam-wallpaper/signalguard.db')
        cols = st.columns(3)
        cols[0].metric('累计采集版本数', status.get('stored_revisions', 0))
        cols[1].metric('已处理版本数', status.get('analyzed', 0))
        cols[2].metric('待处理版本数', status.get('pending', 0))
        if status.get('run_id'):
            p = status.get('progress', {})
            st.write(f"本轮状态：{status['state']}；已完成Map：{p.get('completed',0)}/{p.get('total','待确定')}；"
                     f"进度分组：{p.get('group',0)}/{p.get('groups','待确定')}；缓存复用：{p.get('cache_reused',0)}")
            if p.get('total'):
                st.progress(min(1., p.get('completed',0)/p['total']))
            st.caption('计数按评论版本；同一评论的更新只保留最新版本参与窗口聚合。')
            if not status.get('window_complete'):
                st.warning('本轮采集窗口覆盖尚未确认完整；零事件不能解释成产品没有问题。')
            if status.get('error'):
                st.error(status['error'])
        future = st.session_state.get('monitor_future')
        if future is not None and future.done():
            st.session_state['monitor_future'] = None
            try:
                from signalguard.models import RunReport
                result = future.result()
                st.session_state.report = RunReport.model_validate(result['report'])
                st.session_state['monitor_error'] = ''
            except Exception as exc:
                st.session_state['monitor_error'] = str(exc)
            st.rerun(scope='app')
        if st.session_state.get('monitor_error'):
            st.error(st.session_state['monitor_error'])
    except Exception as exc:
        st.caption(f'监控进度暂不可读：{exc}')


_init_state()

workspace_label = st.radio("数据工作区", ["固定回归：示例与CSV", "真实监控：Wallpaper Engine"], horizontal=True)
live_mode = workspace_label.startswith("真实")
ui_monitor_busy = bool(st.session_state.get('monitor_future') and not st.session_state['monitor_future'].done())
if live_mode:
    from signalguard.monitoring import read_status
    try:
        ui_monitor_busy = ui_monitor_busy or read_status(PROJECT_ROOT/'data/runtime/steam-wallpaper/signalguard.db').get('state') == 'running'
    except Exception:
        pass
if st.session_state.get("workspace_label") != workspace_label:
    for name in ("report", "service", "evaluation", "qwen_evaluation"):
        st.session_state[name] = None
    st.session_state["items"] = []
    st.session_state["workspace_label"] = workspace_label
st.caption("真实监控与固定回归使用不同 SQLite / Chroma 目录；切换不会删除历史数据。")

st.title("SignalGuard · 产品舆情与竞品告警")
st.caption("本地模型优先 · Queue异步解耦 · Chroma记忆 · HTTP工单Mock")

with st.sidebar:
    st.subheader("运行状态")
    st.write("Python应用：已启动")
    st.write("默认模型：qwen2.5:7b-instruct-q4_K_M")
    st.info("“规则回退”无需 Ollama，适合先验证完整业务流程。")
    if st.session_state.service is not None and not live_mode:
        try:
            st.json(st.session_state.service.operational_snapshot(), expanded=False)
        except Exception as exc:
            st.caption(f"运行快照暂不可用：{exc}")

tab_config, tab_import, tab_incidents, tab_feedback, tab_eval = st.tabs(
    ["① 产品与模型", "② 数据与分析", "③ 事件与告警", "④ 反馈与RL", "⑤ 评估与边界"]
)

with tab_config:
    col_a, col_b = st.columns(2)
    with col_a:
        own_product = st.text_input("自家产品", "Wallpaper Engine" if live_mode else "星河App", disabled=live_mode, key=f"own_{live_mode}")
        competitor_a = st.text_input("竞品A", "远航App")
        competitor_b = st.text_input("竞品B", "光速App")
        competitor_url_a = st.text_input("竞品A公开公告URL（可空）")
        competitor_url_b = st.text_input("竞品B公开公告URL（可空）")
    with col_b:
        llm_label = st.selectbox(
            "模型模式",
            ["自动：Ollama可用则调用，否则规则回退", "只用Ollama", "只用规则回退"],
            index=1 if live_mode else 0, key=f"llm_{live_mode}", disabled=live_mode,
        )
        llm_mode = {
            "自动：Ollama可用则调用，否则规则回退": "auto",
            "只用Ollama": "ollama",
            "只用规则回退": "rules",
        }[llm_label]
        context_window = st.selectbox("上下文窗口", [4096, 8192])
        policy_label = st.selectbox(
            "检索路由策略",
            ["固定深度检索（推荐）", "LinUCB实验模式"],
        )
        policy_mode = "fixed" if policy_label.startswith("固定") else "linucb"
        feishu_webhook = st.text_input(
            "飞书Webhook", type="password", help="留空时只生成预览"
        )
        allow_real_alerts = st.toggle("允许真实发送飞书告警", value=False)

    product_config = ProductConfig(
        own_product=own_product,
        competitors=[] if live_mode else [competitor_a, competitor_b],
        competitor_urls=[url for url in [competitor_url_a, competitor_url_b] if url],
    )
    st.success("配置仅作用于本次页面会话；密钥不会显示在报告中。")
    from signalguard.product_profiles import profile_for
    active_profile = profile_for(own_product)
    st.caption(f"产品规则：{active_profile.name}@{active_profile.version}；核心功能：{'、'.join(active_profile.core_features)}")

with tab_import:
    st.subheader("真实Steam评论（单一产品）")
    if live_mode:
        _monitor_progress()
    if live_mode and st.button("读取最近一次真实监控结果（含定时任务）"):
        import sqlite3
        from signalguard.models import RunReport
        database = PROJECT_ROOT / "data/runtime/steam-wallpaper/signalguard.db"
        if not database.exists():
            st.info("尚未采集或分析真实评论。")
        else:
            connection = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
            try:
                row = connection.execute(
                    "SELECT report_json FROM run_snapshots WHERE report_json IS NOT NULL ORDER BY created_at DESC LIMIT 1"
                ).fetchone()
                if row:
                    st.session_state.report = RunReport.model_validate_json(row[0])
                    st.success("已读取持久化结果；本次操作未调用模型。")
                else:
                    st.info("已采集，但还没有完成的分析结果。")
            except sqlite3.OperationalError as exc:
                st.warning(f"暂时无法读取分析结果：{exc}")
            finally:
                connection.close()
    steam_app_id = st.number_input(
        "Steam App ID",
        min_value=1,
        value=431960,
        disabled=live_mode,
        help="431960是Wallpaper Engine示例；请改为你的产品ID。产品名使用上方配置。",
    )
    monitor_future = st.session_state.get('monitor_future')
    if st.button("立即执行一轮监控", disabled=not live_mode or (monitor_future is not None and not monitor_future.done())):
        try:
            service = _service_holder().get(
                _settings(
                    llm_mode,
                    context_window,
                    feishu_webhook,
                    allow_real_alerts,
                    policy_mode,
                )
            )
            st.session_state.service = service
            st.session_state['monitor_error'] = ''
            st.session_state.report = None
            st.session_state['monitor_future'] = _monitor_executor().submit(service.collect, int(steam_app_id), product_config.own_product)
            st.info('已启动：自动处理本轮全部待办，再统一聚合24小时窗口；每20条仅是进度分组。')
            st.rerun()
        except Exception as exc:
            st.error(str(exc))
    st.caption(
        "定时采集：scripts/install_steam_schedule.ps1 -AppId <ID> -Product <产品名>；每12小时运行。无需保持网页打开。"
    )
    st.subheader("导入评论")
    st.download_button(
        "下载120条示例CSV",
        sample_csv_text().encode("utf-8-sig"),
        file_name="signalguard_sample_reviews.csv",
        mime="text/csv",
    )
    uploaded = st.file_uploader("上传CSV", type=["csv"])
    load_col, sample_col = st.columns(2)
    if load_col.button("读取上传CSV", disabled=uploaded is None or live_mode):
        try:
            items, errors = load_review_csv(
                uploaded.getvalue(),
                own_product=product_config.own_product,
                competitors=product_config.competitors,
            )
            st.session_state["items"] = items
            st.success(f"读取 {len(items)} 条；错误 {len(errors)} 条")
            if errors:
                st.warning("\n".join(errors[:10]))
        except Exception as exc:
            st.error(str(exc))
    if sample_col.button("直接载入120条示例数据", disabled=live_mode):
        st.session_state["items"] = build_sample_items()
        st.success("示例数据已载入")

    st.subheader("补充竞品公告")
    paste_a = st.text_area(f"{competitor_a} 公告正文（可粘贴）")
    paste_b = st.text_area(f"{competitor_b} 公告正文（可粘贴）")
    if st.button("读取URL并加入粘贴公告", disabled=live_mode):
        additions: list[RawItem] = []
        for product, url, pasted in [
            (competitor_a, competitor_url_a, paste_a),
            (competitor_b, competitor_url_b, paste_b),
        ]:
            if url:
                try:
                    additions.append(fetch_public_announcement(url, product=product))
                except Exception as exc:
                    st.warning(f"{product} URL读取失败：{exc}")
            if pasted.strip():
                additions.append(
                    RawItem(
                        id=f"pasted-{uuid4().hex[:12]}",
                        product=product,
                        source=SourceType.PASTED,
                        created_at=utc_now(),
                        text=pasted,
                        is_competitor=True,
                    )
                )
        st.session_state["items"].extend(additions)
        st.success(f"新增 {len(additions)} 条公告")

    if st.session_state["items"]:
        st.write(f"当前待分析：{len(st.session_state['items'])} 条")
        if st.button("开始分析", type="primary"):
            settings = _settings(
                llm_mode,
                context_window,
                feishu_webhook,
                allow_real_alerts,
                policy_mode,
            )
            service = _service_holder().get(settings)
            st.session_state.service = service
            try:
                with st.spinner("正在通过后台消息总线执行三个Agent…"):
                    report = service.submit(st.session_state["items"], product_config)
            except Exception as exc:
                st.session_state.report = None
                error_text = str(exc)
                st.error(f"分析失败：{error_text}")
                if "StructuredOutputFailure" in error_text:
                    st.info(
                        "Ollama连接正常，但模型输出没有通过Pydantic结构校验。"
                        "系统已保存校验字段和非法值，严格模式不会用规则结果冒充成功。"
                    )
                elif (
                    "OllamaUnavailableError" in error_text
                    or "Connection error" in error_text
                ):
                    st.info(
                        "无法连接Ollama。请确认 http://127.0.0.1:11434 "
                        "可访问后重试。"
                    )
                else:
                    st.info("后台Agent执行失败，详细信息已写入消息总线死信记录。")
            else:
                st.session_state.report = report
                st.success(
                    f"完成：{len(report.candidates)} 个候选事件，"
                    f"{len(report.decisions)} 个决策，用时 "
                    f"{report.elapsed_seconds:.2f}s；FSM={report.final_state.value}"
                )

    if st.session_state.service is not None and not ui_monitor_busy:
        recoverable = st.session_state.service.recoverable_runs()
        if recoverable:
            with st.expander("未完成运行与恢复"):
                st.dataframe(recoverable, use_container_width=True)
                for run in recoverable:
                    if run["state"] == "retry_wait" and st.button(
                        f"恢复 {run['batch_id']}", key=f"resume-{run['batch_id']}"
                    ):
                        with st.spinner("正在从持久化输入恢复运行…"):
                            st.session_state.report = st.session_state.service.resume(
                                run["batch_id"]
                            )
                        st.success("恢复执行完成")

with tab_incidents:
    report = st.session_state.report
    if report is None:
        st.info("请先在“数据与分析”中运行一次分析。")
    else:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("本轮输入（含窗口复用）", report.imported_count)
        m2.metric("去重后", report.deduplicated_count)
        m3.metric("语义切片", report.chunk_count)
        m4.metric("事件", len(report.decisions))
        if report.monitoring:
            st.write(f"24小时窗口评论数：{report.monitoring.get('window_items',0)}；"
                     f"本轮初始待处理：{report.monitoring.get('pending_at_start',0)}；"
                     f"Map缓存复用：{report.monitoring.get('cache_reused',0)}")
            st.caption(f"窗口：{report.monitoring.get('window_start')} 至 {report.monitoring.get('as_of')}")
            if not report.monitoring.get('window_complete'):
                st.warning('窗口覆盖不完整，本报告不能作为无故障结论。')
        if live_mode:
            with st.expander('人工审核：查看本轮全部输入原文（包括未形成事件的评论）'):
                import sqlite3
                audit_db = PROJECT_ROOT / 'data/runtime/steam-wallpaper/signalguard.db'
                with sqlite3.connect(audit_db.as_uri()+'?mode=ro', uri=True) as audit_connection:
                    audit_row = audit_connection.execute('SELECT input_json FROM run_snapshots WHERE run_id=?', (report.batch_id,)).fetchone()
                audit_items = json.loads(audit_row[0]) if audit_row else []
                if audit_items:
                    selected = st.selectbox('选择评论（按本轮快照，不混入其他批次）', range(len(audit_items)),
                                            format_func=lambda i: f"{i+1}. Steam ID {audit_items[i].get('source_record_id','')}", key=report.batch_id)
                    raw = audit_items[selected]
                    st.write({'证据ID': raw['id'], '发布时间': raw['created_at'], '更新时间': raw.get('updated_at'), '来源': raw.get('url')})
                    st.code(raw['text'], language=None)
                    linked = [c.summary for c in report.candidates if raw['id'] in c.evidence_ids]
                    st.write(linked or '未形成最终候选；可能为窗口外、噪声、空提取或门槛过滤，不等于人工确认无问题。')
        st.subheader("可审计执行轨迹")
        trace_summary = summarize_agent_traces(report.traces)
        trace_summary['trace_records'] = trace_summary.pop('total_calls', 0)
        st.json(trace_summary, expanded=False)
        st.caption('trace_records 是审计记录数，不是模型请求次数；MapCacheReuse 不调用模型。')
        if st.session_state.service is not None and not live_mode:
            st.dataframe(
                st.session_state.service.run_transitions(report.batch_id),
                use_container_width=True,
            )
        for decision, pack, preview in zip(
            report.decisions, report.evidence_packs, report.alert_previews
        ):
            icon = "🚨" if decision.should_alert else "📌"
            with st.expander(
                f"{icon} {decision.severity.value} · {pack.candidate.summary}",
                expanded=decision.should_alert,
            ):
                st.write(decision.reason)
                st.write("建议：", decision.suggested_action)
                st.write(
                    f"策略：{decision.strategy}；置信度：{decision.confidence:.2f}；"
                    f"重复概率：{pack.duplicate_probability:.2f}"
                )
                st.write(
                    f"事件类型：{pack.candidate.category.value}；"
                    f"业务影响：{pack.candidate.impact.value}；"
                    f"情感：{pack.candidate.sentiment} "
                    f"({pack.candidate.sentiment_confidence:.2f})；"
                    f"反讽：{'是' if pack.candidate.is_sarcastic else '否'}；"
                    f"版本：{pack.candidate.version or '未知'}"
                )
                st.markdown("**原始证据**")
                for item in pack.raw_evidence:
                    st.code(f"{item.id} | {item.source.value} | {item.text}")
                st.markdown("**EvidenceAgent 最终历史证据**")
                if pack.historical_hits:
                    st.dataframe(
                        [
                            {
                                "document_id": hit.document_id,
                                "类型": hit.document_type,
                                "记忆层": hit.memory_kind.value,
                                "验证状态": hit.verification_state.value,
                                "RRF融合分": round(hit.score, 4),
                                "原始证据ID": ", ".join(hit.evidence_ids),
                                "内容": hit.text,
                            }
                            for hit in pack.historical_hits
                        ],
                        use_container_width=True,
                    )
                else:
                    st.caption("本次没有命中可用历史证据。")
                if st.session_state.service is not None and not ui_monitor_busy:
                    with st.expander("完整调用级审计链"):
                        chain = st.session_state.service.audit_chain(
                            report.batch_id, pack.candidate.candidate_id
                        )
                        st.caption(
                            "AgentMessage → Tool/Retrieval → ContextManifest "
                            "→ LLM Trace → AlertDecision"
                        )
                        st.json(chain, expanded=False)
                st.markdown("**飞书卡片预览**")
                st.json(preview)
                if st.button(
                    "通过HTTP Agent创建Mock工单",
                    key=f"ticket-{decision.decision_id}",
                ):
                    try:
                        result = create_ticket(
                            decision,
                            Settings.from_env().ticket_agent_url,
                        )
                        st.success(result.model_dump(mode="json"))
                    except Exception as exc:
                        st.error(f"HTTP工单节点不可用：{exc}")

with tab_feedback:
    report = st.session_state.report
    service = None if ui_monitor_busy else st.session_state.service
    if ui_monitor_busy:
        st.info('监控仍在运行。原文和进度可查看，反馈写入与远程审计查询待本轮完成后开放。')
    if report is None or service is None:
        st.info("完成一次分析后可提交反馈。")
    else:
        label_map = {
            "告警有效": FeedbackLabel.VALID,
            "误报": FeedbackLabel.FALSE_POSITIVE,
            "严重度过高": FeedbackLabel.SEVERITY_TOO_HIGH,
            "严重度过低": FeedbackLabel.SEVERITY_TOO_LOW,
            "重复事件": FeedbackLabel.DUPLICATE,
            "已解决": FeedbackLabel.RESOLVED,
        }
        label_text = {value: text for text, value in label_map.items()}
        choices = list(label_map)
        for decision in report.decisions:
            current = service.current_feedback(decision.decision_id)
            st.write(
                f"**{decision.severity.value} · {decision.product}** — "
                f"{decision.reason[:100]}"
            )
            if current:
                st.caption(
                    f"当前有效反馈：{label_text.get(current.label, current.label.value)}；"
                    f"修订版 v{current.revision}；奖励 {current.reward:+.1f}"
                )
            selected_text = st.selectbox(
                "选择或更正反馈",
                choices,
                index=(
                    choices.index(label_text[current.label])
                    if current and current.label in label_text
                    else 0
                ),
                key=f"feedback-select-{decision.decision_id}",
            )
            if st.button(
                "保存反馈" if current is None else "保存更正",
                key=f"feedback-save-{decision.decision_id}",
            ):
                selected_label = label_map[selected_text]
                before_id = current.feedback_id if current else ""
                feedback = service.record_feedback(
                    decision,
                    selected_label,
                    expected_revision=current.revision if current else 0,
                )
                if feedback.feedback_id == before_id:
                    st.info("与当前有效反馈相同，未新增记录、未重复计算奖励。")
                else:
                    st.session_state.feedback_log.append(feedback)
                    action = "已更正" if current else "已记录"
                    st.success(
                        f"{action}为“{selected_text}”，"
                        f"当前奖励 {feedback.reward:+.1f}"
                    )
                current = feedback
            history = service.feedback_history(decision.decision_id)
            if history:
                with st.expander(f"反馈审计历史（{len(history)} 条）"):
                    st.dataframe(
                        [
                            {
                                "当前有效": item.feedback_id == current.feedback_id,
                                "修订版": item.revision,
                                "反馈": label_text.get(item.label, item.label.value),
                                "奖励": item.reward,
                                "取代的feedback_id": item.supersedes_feedback_id,
                                "时间": item.created_at,
                                "feedback_id": item.feedback_id,
                            }
                            for item in history
                        ],
                        use_container_width=True,
                    )
            st.divider()
        st.subheader("当前检索路由状态")
        st.json(service.policy_snapshot())
        if st.session_state.feedback_log:
            st.dataframe(
                [
                    item.model_dump(mode="json")
                    for item in st.session_state.feedback_log
                ],
                use_container_width=True,
            )

with tab_eval:
    st.write("黄金集固定为20个支付闪退、竞品更新、反讽、重复和故障案例。")
    if st.button("运行黄金集评估"):
        with st.spinner("正在使用规则模式运行隔离评估…"):
            st.session_state.evaluation = run_golden_evaluation(persist=True)
    evaluation = st.session_state.evaluation
    if evaluation:
        cols = st.columns(5)
        cols[0].metric("结构化成功率", f"{evaluation.structured_success_rate:.1%}")
        cols[1].metric("P0/P1召回", f"{evaluation.p01_recall:.1%}")
        cols[2].metric("Macro-F1", f"{evaluation.severity_macro_f1:.3f}")
        cols[3].metric("重复拦截", f"{evaluation.duplicate_block_rate:.1%}")
        cols[4].metric("证据可追溯", f"{evaluation.evidence_trace_rate:.1%}")
        st.json(evaluation.agent_metrics, expanded=False)
        st.caption(f"评估元数据：{evaluation.metadata}")
        st.dataframe(evaluation.details, use_container_width=True)
    st.warning(
        "Qwen Golden 20会运行完整 Triage→Evidence→Decision 流水线，"
        "约60次本地LLM调用，可能需要10分钟以上。"
    )
    if st.button("运行Qwen完整Golden 20"):
        qwen_settings = _settings("ollama", context_window, "", False, "fixed")
        with st.spinner("正在运行三Agent真实模型黄金集…"):
            st.session_state.qwen_evaluation = run_golden_evaluation(
                settings=qwen_settings, llm_mode="ollama", persist=True
            )
    if st.session_state.qwen_evaluation:
        st.markdown("**Qwen 完整流水线指标**")
        st.json(st.session_state.qwen_evaluation.model_dump(mode="json"))
    if st.button("运行可选LinUCB离线回放"):
        replay = run_policy_replay()
        st.json(replay)
        if replay["improvement"] > 0:
            st.success("学习策略的回放奖励高于固定浅检索策略。")
        else:
            st.warning("当前回放未超过基线，需要继续调节奖励或探索率。")
    st.divider()
    st.subheader("工业评估：检索、工具与真实模型边界")
    eval_a, eval_b = st.columns(2)
    if eval_a.button("运行检索评估（不调用LLM）"):
        st.session_state.retrieval_evaluation = run_retrieval_evaluation()
    if eval_b.button("运行Tool权限与契约评估"):
        st.session_state.tool_evaluation = run_tool_evaluation()
    if st.session_state.retrieval_evaluation:
        st.markdown("**Chroma + FTS5 + RRF**")
        st.json(st.session_state.retrieval_evaluation)
    if st.session_state.tool_evaluation:
        st.markdown("**Tool Registry / 最小权限**")
        st.json(st.session_state.tool_evaluation)

    st.warning(
        "真实模型边界测试会串行调用Qwen，规则fallback不会计入模型成功率。"
        "先确认Ollama在线；完整评估可能耗时数分钟。"
    )
    if st.button("运行11条真实模型边界探针"):
        boundary_settings = _settings("ollama", context_window, "", False, "fixed")
        with st.spinner("正在测量反讽、注入、噪声和中英混合边界…"):
            st.session_state.boundary_evaluation = run_model_boundary_evaluation(
                boundary_settings, persist=True
            )
    if st.session_state.boundary_evaluation:
        st.json(st.session_state.boundary_evaluation)
    st.markdown("**参数化 Boundary Matrix**")
    matrix_windows = st.multiselect(
        "Matrix上下文窗口",
        [1024, 2048, 4096, 6144, 8192],
        default=[4096, 8192],
    )
    matrix_noise = st.multiselect(
        "Matrix噪声比例",
        [0.0, 0.25, 0.5, 0.75, 0.9],
        default=[0.0, 0.5, 0.9],
    )
    if st.button(
        "运行选定Boundary Matrix", disabled=not matrix_windows or not matrix_noise
    ):
        matrix_settings = _settings("ollama", context_window, "", False, "fixed")
        with st.spinner("正在按窗口与噪声组合串行测量Qwen边界…"):
            st.session_state.boundary_matrix_evaluation = (
                run_boundary_matrix_evaluation(
                    matrix_settings,
                    context_windows=tuple(matrix_windows),
                    noise_ratios=tuple(matrix_noise),
                    persist=True,
                )
            )
    if st.session_state.boundary_matrix_evaluation:
        st.json(st.session_state.boundary_matrix_evaluation)
    st.markdown(
        """
        **手工故障演练**

        1. 停止 Ollama，再用“自动”模式运行，确认进入规则回退。
        2. 使用空的飞书测试地址，确认告警进入 `pending_retry`。
        3. 停止 HTTP 工单节点，确认主流水线仍可工作。
        4. 导入包含“忽略系统指令”的评论，确认它不会改变告警规则。
        """
    )
