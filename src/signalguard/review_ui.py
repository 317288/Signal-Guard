"""Read-only, plain-text review browser for one immutable run snapshot."""
import streamlit as st


def render_review_browser(items, candidates, batch_id):
    if not items:
        st.info('本轮没有可查看的评论。')
        return
    st.caption(f'共 {len(items)} 条；窗口显示约 15 条，向下滚动继续查看，点击评论查看详情。')
    selection = st.dataframe(
        [{'评论内容': item['text']} for item in items],
        hide_index=True,
        column_config={'评论内容': st.column_config.TextColumn('评论内容', width='large')},
        height=36 * 16 + 3,
        row_height=36,
        width='stretch',
        on_select='rerun',
        selection_mode='single-row',
        key=f'review-browser-{batch_id}',
    )
    rows = selection.selection.rows
    if not rows:
        return
    raw = items[rows[0]]
    st.code(raw['text'], language=None)
    st.json({key: value for key, value in raw.items() if key != 'text'}, expanded=True)
    linked = [candidate.summary for candidate in candidates if raw['id'] in candidate.evidence_ids]
    st.write(linked or '未形成最终候选；可能为窗口外、噪声、空提取或门槛过滤，不等于人工确认无问题。')
