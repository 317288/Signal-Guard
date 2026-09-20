"""Read recorded benchmark results and export an audit; does not rerun agents."""
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'data/runtime/fixes-20260920/revision2/core-ollama.jsonl'
OUTPUT = ROOT/'docs/miss_audit_2026-09-20.md'


def main():
    rows = [(n, json.loads(s)) for n, s in enumerate(SOURCE.read_text(encoding='utf-8').splitlines(), 1)]
    misses = [(n, r) for n, r in rows if r['expected_candidate'] is True and r.get('predicted_candidate') is not True]
    assert len(misses) == 40
    categories = Counter()
    details = []
    for line, r in misses:
        outputs = [t['output_json'] for t in r['traces'] if t['stage'] == 'TriageAgent']
        validations = [t['output_json'] for t in r['traces'] if t['stage'] == 'TriageMapValidation']
        if r.get('reduce_gate_reasons'):
            cause = 'Reduce：' + ', '.join(r['reduce_gate_reasons'])
        elif validations and validations[-1]['gate_reasons']:
            cause = 'Map 后校验：' + ', '.join(validations[-1]['gate_reasons'])
        elif outputs and all(not o.get('insights') for o in outputs):
            cause = 'LLM Map：insights=[]'
        else:
            raise AssertionError('Unclassified miss: ' + r['id'])
        categories[cause] += 1
        details.append((line, r, outputs, validations, cause))

    text = ['# 40 条漏检执行记录审计', '',
        '只读取已有日志，没有重跑模型、修改业务代码或改变黄金答案。', '',
        '## 数据口径', '',
        '- 来源：`data/runtime/fixes-20260920/revision2/core-ollama.jsonl`，120 条合成评测输入；70 条应有候选，发现 30 条，漏检 40 条。',
        '- 这是逐条 Triage + Reduce 的候选召回评测，不是 40 条真实 Steam 投诉，也不是 P1 告警召回率。',
        '- 每条单独送入 Map/Reduce，不跨案例聚合。单条具体异常应保留为待核实线索，不等于应立即告警。',
        '- 本脚本的 `map_candidates` 字段已经过 Map 校验和局部归一化，不是原始 LLM 输出；下面同时列出两者。',
        '- 这 40 条未送入 Evidence/Decision。本评测脚本本身只测 Triage/Reduce，不能把后两阶段的能力故障算作这里的原因。',
        '- 后续 revision3 只收紧 Evidence 引用合同，没有改变本次评测对应的 Triage/Reduce 逻辑。另一轮全流程中同名案例的结果不能替代这里的执行记录。',
        f'- 来源文件 SHA256：`{hashlib.sha256(SOURCE.read_bytes()).hexdigest()}`。', '',
        '## 最终丢弃位置（互斥计数；不是互斥根因）', '',
        '|位置/日志原因|条数|', '|---|---:|']
    text += [f'|{k}|{v}|' for k, v in categories.items()]
    text += ['', '说明：Reduce 丢弃前可能已经发生 LLM 类别/症状错误。不能把 29 条全部说成纯代码问题，也不能把它们全部说成模型没抽取。', '',
        '## 40 条总表', '', '|案例|原文|原始 LLM 类别/功能/症状|归一化后|最终丢弃原因|原日志行|', '|---|---|---|---|---|---:|']
    def cell(value):
        return str(value).replace('|', '\\|').replace('\n', ' ')
    for line, r, outputs, validations, cause in details:
        insights = [i for o in outputs for i in o.get('insights', [])]
        before = '; '.join('/'.join(i[k] for k in ('event_type','feature','symptom')) for i in insights) or 'insights=[]'
        after = '; '.join('/'.join(i[k] for k in ('category','feature','symptom')) for i in r.get('map_candidates', [])) or '无候选'
        text.append('|'+ '|'.join(cell(v) for v in (r['id'], r['text'], before, after, cause, line))+'|')
    text += ['', '## 逐条原始执行记录', '',
        '以下字段均摘录自已有记录。完整 ContextManifest、系统提示、耗时、模型名等保存在同目录 `misses-40.json`；原核心日志只有 input_summary 摘要，不冒称保存了每次完整 user prompt。', '']
    for line, r, outputs, validations, cause in details:
        text += [f"### {r['id']}（原日志第 {line} 行）", '', f"原文：{r['text']}", '',
            f"批准答案：{r['approved_answer']}", '', f'最后丢弃：{cause}', '',
            'LLM 原始结构化输出：', '```json', json.dumps(outputs, ensure_ascii=False, indent=2), '```', '',
            'Map 校验记录：', '```json', json.dumps(validations, ensure_ascii=False, indent=2), '```', '',
            'Reduce：', '```json', json.dumps({'candidates_before_gate':r['map_candidates'],
                'reduce_gate_reasons':r['reduce_gate_reasons'], 'candidates_after_gate':r['candidates'],
                'error':r['error']}, ensure_ascii=False, indent=2), '```', '']
    OUTPUT.write_text('\n'.join(text), encoding='utf-8')
    artifact = SOURCE.parent/'misses-40.json'
    artifact.write_text(json.dumps([{'source_line':n,'record':r} for n,r in misses], ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'counts':dict(categories), 'report':str(OUTPUT), 'raw_records':str(artifact)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
