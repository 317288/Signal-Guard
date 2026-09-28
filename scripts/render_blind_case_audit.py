"""Readable audit of all frozen cases, including failures and assistant grading."""
import json
from blind_acceptance import OUT,DATA,ROOT,check


def main():
    check()
    rows=json.loads((OUT/'semantic-audit.json').read_text(encoding='utf-8'))
    adjudication=json.loads((DATA/'fact-adjudication-20260923.json').read_text(encoding='utf-8'))
    labels={'anomaly':'明确异常','none':'无事件','review':'人工核实','lead':'业务线索'}
    lines=['# 170 条验收逐例审计（2026-09-23）','',
        '真实 RB 与合成 SB 分开统计；批准答案未改。以下事实完整性由助手对照批准答案核对，并非独立第三方人工评分，供用户复核。', '',
        '事实完整性看最终提取摘要和结构化字段；原始引用存在不等于已完整提取。正常对照句可能仍在输入/Map观察中，但未进入候选摘要。', '',
        '底层完整请求与Trace：`data/runtime/blind-acceptance-20260923/semantic-valid.jsonl`。首次测试脚本事件循环错误保留在 `semantic.jsonl`，不计入成绩。','']
    for row in rows:
        key='synthetic' if row['id'].startswith('SB') else 'real'
        a=adjudication[key].get(row['id'])
        lines.extend([f"## {row['id']} · {'合成' if key=='synthetic' else '真实'} · 批准标签：{labels[row['approved']['label']]}", '',
            '原文：','',*['> '+s for s in row['text'].splitlines()],'',
            '批准关键事实：'+('；'.join(row['approved']['facts']) or '无'),'','批准注意事项：'+row['approved']['note'],'',
            '门禁/运行异常：'+str(row['gate'] or row['error'] or '无'),''])
        if not row['facts']:lines.append('最终没有候选。')
        for i,f in enumerate(row['facts'],1):
            lines.extend([f"提取 {i}：`{f['category']} / {f['feature']} / {f['symptom']} / {f['state']}`",'',f['fact'],''])
        if a:lines.extend(['事实完整性核对：'+('完整' if a[0] else '不完整/漏检'),'','核对说明：'+a[1],''])
        lines.append('')
    target=ROOT/'docs/blind_acceptance_case_audit_2026-09-23.md'
    target.write_text('\n'.join(lines),encoding='utf-8')
    print(target)


if __name__=='__main__':main()
