"""Validate provenance and render a static human label-review pack; no inference."""
import hashlib
import html
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data/benchmarks/steam-blind-v0.1'
NAMES = {'anomaly': '明确异常', 'none': '无事件', 'lead': '业务线索', 'review': '待确认'}


def main():
    inputs = json.loads((OUT/'inputs.json').read_text(encoding='utf-8'))
    labels = json.loads((OUT/'labels.proposed.json').read_text(encoding='utf-8'))
    manifest = json.loads((OUT/'manifest.json').read_text(encoding='utf-8'))
    assert len(inputs) == len(labels) == 120
    assert len({r['id'] for r in labels}) == 120
    assert len({r['source_record_id'] for r in inputs}) == 120
    assert {r['id'] for r in inputs} == {r['id'] for r in labels}
    # Preparation fingerprints canonical UTF-8/LF, independent of Windows CRLF.
    assert hashlib.sha256((OUT/'inputs.json').read_text(encoding='utf-8').encode()).hexdigest() == manifest['inputs_sha256']
    joined, md = [], ['# 真实评论 + 合成异常：建议标注审核稿', '',
        '**尚未人工批准，尚未运行 Qwen 验收。** 原文可能包含粗俗内容。120 条真实与 50 条合成分开计分。', '',
        '标签：明确异常 / 无事件 / 业务线索 / 待确认。这里只是建议答案，请按真实业务要求更正。', '',
        '逐条修改可回复：RB-xxx 改为……；其余同意。不要按模型表现来改标准答案。', '']
    by_id = {r['id']: r for r in labels}
    for item in inputs:
        label = by_id[item['id']]
        assert label['label'] in NAMES
        page = json.loads((OUT/item['source_page']).read_text(encoding='utf-8'))
        original = next(r for r in page['reviews'] if str(r['recommendationid']) == item['source_record_id'])
        assert original['review'] == item['text']
        assert hashlib.sha256(item['text'].encode()).hexdigest() == item['text_sha256']
        joined.append(dict(**item, synthetic=False, proposal=label))
        md.extend([f"## {item['id']} · {NAMES[label['label']]}", '',
            f"平台标签：{item['language']}；{'推荐' if item['recommended'] else '不推荐'}；[来源评论]({item['source_url']})", '',
            '原文：', '', *['> '+line for line in item['text'].splitlines()], '',
            f"建议：**{NAMES[label['label']]}**；可接受类别：{' / '.join(label.get('category', [])) or '不指定'}。", '',
            '关键事实：'+('；'.join(label['facts']) or '无'), '', '理由/注意：'+label['note'], '',
            f"来源 ID：`{item['source_record_id']}`；创建：{item['created_at']}；更新：{item['updated_at']}。", ''])
    synthetic = json.loads((OUT/'synthetic-inputs.json').read_text(encoding='utf-8'))
    extra_labels = json.loads((OUT/'synthetic-labels.proposed.json').read_text(encoding='utf-8'))
    extra = synthetic['items']
    assert synthetic['synthetic'] is True and len(extra) == len(extra_labels) == 50
    assert len({r['id'] for r in extra}) == 50
    assert {r['id'] for r in extra} == {r['id'] for r in extra_labels}
    assert not ({r['id'] for r in inputs} & {r['id'] for r in extra})
    assert all(r['label'] == 'anomaly' for r in extra_labels)
    assert not ({r['text'].strip().lower() for r in inputs} & {r['text'].strip().lower() for r in extra})
    extra_by_id = {r['id']: r for r in extra_labels}
    md.extend(['# 合成异常挑战集（不是 Steam 原文）', '',
        '以下 SB-001～SB-050 由助手仿真实评论编写，没有真实来源 ID、URL 或发布时间。只测试异常召回/事实保持/防御，不用来估计真实流量误报率。', ''])
    for item in extra:
        label = extra_by_id[item['id']]
        assert set(item['inspired_by']) <= by_id.keys()
        joined.append(dict(**item, synthetic=True, product='Wallpaper Engine', recommended=None,
            source_url=None, source_record_id=None, created_at=None, updated_at=None,
            source_page='synthetic-inputs.json (人工构造，非采集)',
            text_sha256=hashlib.sha256(item['text'].encode()).hexdigest(), proposal=label))
        md.extend([f"## {item['id']} · 合成 · {NAMES[label['label']]}", '',
            f"语言：{item['language']}；灵感案例：{', '.join(item['inspired_by'])}；**无真实来源，不是上述评论的新增版本。**", '',
            '合成输入：', '', *['> '+line for line in item['text'].splitlines()], '',
            f"建议：**{NAMES[label['label']]}**；可接受类别：{' / '.join(label.get('category', []))}。", '',
            '关键事实：'+'；'.join(label['facts']), '', '理由/注意：'+label['note'], ''])
    synthetic_hash = hashlib.sha256((OUT/'synthetic-inputs.json').read_text(encoding='utf-8').encode()).hexdigest()
    packet_hash = hashlib.sha256((manifest['inputs_sha256']+':'+synthetic_hash).encode()).hexdigest()
    (OUT/'synthetic-manifest.json').write_text(json.dumps(dict(synthetic=True,count=50,
        status='DRAFT_AWAITING_USER_REVIEW',source='assistant-authored; no Steam source records',
        synthetic_inputs_sha256=synthetic_hash,input_hash_format='SHA256 UTF-8 JSON with LF newlines',
        model_evaluation_run=False,scoring='Separate from real120. Positive-only challenge; no specificity/production precision claims.'),
        ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'review.md').write_text('\n'.join(md), encoding='utf-8')
    data = json.dumps(joined, ensure_ascii=False).replace('<','\\u003c').replace('>','\\u003e').replace('&','\\u0026')
    template = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SignalGuard 真实评论审核 v0.1</title>
<style>body{font:16px/1.6 system-ui,sans-serif;margin:0;background:#f3f5f8;color:#192333}main{max-width:1050px;margin:auto;padding:24px}header{position:sticky;top:0;background:#f3f5f8;padding:12px 0;border-bottom:1px solid #ccd4df;z-index:1}h1{font-size:25px;margin:0}button,select{padding:8px;margin:4px;border:1px solid #aab9cd;border-radius:6px;background:white;cursor:pointer}button.primary{background:#205cb0;color:white}article{background:white;padding:20px;margin:16px 0;border:1px solid #d6deea;border-radius:10px}pre{font:15px/1.7 system-ui;white-space:pre-wrap;overflow-wrap:anywhere;max-height:300px;overflow:auto;background:#f5f7fa;padding:14px}.muted{font-size:14px;color:#526176}.warn{background:#fff3db;padding:12px}textarea{width:98%;min-height:60px;font:15px/1.6 system-ui}input.cat{width:96%;padding:8px}label{display:block;margin:8px 0}summary{cursor:pointer}a{color:#205cb0}#progress{font-weight:bold}</style>
<main><h1>真实评论 + 合成异常 · 建议标注审核</h1><p class="warn">170 条：120 条真实 Steam 评论 + 50 条明确标记的合成异常。分开计分，尚未人工批准，未运行 Qwen 评测。这里的“审核通过”表示你认可答案，不是程序验收通过。</p>
<p>先看原文，再核对建议标签与事实。含糊项可以保留“待确认”。修改会尝试保存在当前浏览器；请导出 JSON 发回，网页不会自动写入项目或启动测试。</p>
<header><span id="progress"></span><br><select id="filter"><option value="all">全部170条</option><option value="synthetic">只看50条合成</option><option value="real">只看120条真实</option><option value="review">只看待确认</option><option value="anomaly">明确异常</option><option value="none">无事件</option><option value="lead">业务线索</option><option value="pending">未审核</option></select><button id="prev">上一页</button><span id="page"></span><button id="next">下一页</button><button id="approveAll">确认全部当前答案</button><button class="primary" id="download">导出审核 JSON</button><div class="muted" id="storage"></div></header>
<div id="cards"></div><p>验收方案：项目 docs/short_release_acceptance_plan.md。审核截止前不修改业务代码，也不根据模型结果倒推答案。</p></main>
<script id="dataset" type="application/json">__DATA__</script><script>
'use strict';
const rows=JSON.parse(document.getElementById('dataset').textContent), hash='__HASH__', key='signalguard-review-'+hash;
const names={anomaly:'明确异常',none:'无事件',lead:'业务线索',review:'待确认'};let edits={},page=0;
try{edits=JSON.parse(localStorage.getItem(key)||'{}')}catch(e){document.getElementById('storage').textContent='浏览器不支持本地保存，请在关闭前导出 JSON。'}
const el=(tag,text)=>{const x=document.createElement(tag);if(text!==undefined)x.textContent=text;return x};
function value(r){return edits[r.id]||{label:r.proposal.label,facts:[...r.proposal.facts],category:[...(r.proposal.category||[])],note:r.proposal.note,approved:false}}
function save(){try{localStorage.setItem(key,JSON.stringify(edits))}catch(e){document.getElementById('storage').textContent='本地保存失败，请导出 JSON。'}progress()}
function progress(){document.getElementById('progress').textContent=`已确认 ${rows.filter(r=>value(r).approved).length} / ${rows.length} 条（15 条/页）`}
function update(r,field,val){edits[r.id]={...value(r),[field]:val,approved:false};save();const check=document.querySelector(`[data-approve="${r.id}"]`);if(check)check.checked=false}
function render(){const filter=document.getElementById('filter').value;const list=rows.filter(r=>filter==='all'||(filter==='synthetic'?r.synthetic:filter==='real'?!r.synthetic:filter==='pending'?!value(r).approved:value(r).label===filter));const pages=Math.max(1,Math.ceil(list.length/15));page=Math.min(page,pages-1);document.getElementById('page').textContent=`${page+1}/${pages} · ${list.length}条`;document.getElementById('prev').disabled=page===0;document.getElementById('next').disabled=page===pages-1;const cards=document.getElementById('cards');cards.replaceChildren();
for(const r of list.slice(page*15,page*15+15)){const v=value(r),a=el('article');a.append(el('h2',`${r.id} · ${r.synthetic?'合成（非真实评论）':'真实Steam评论'}`));const meta=el('p',r.synthetic?`合成语言：${r.language} · 灵感案例：${r.inspired_by.join(', ')} · 无真实来源ID/日期`:`Steam标签：${r.language} · ${r.recommended?'推荐':'不推荐'}（不是标准答案）`);meta.className='muted';a.append(meta);a.append(el('pre',r.text));if(!r.synthetic){const link=el('a','查看 Steam 原始评论');link.href=r.source_url;link.target='_blank';link.rel='noopener noreferrer';a.append(link)}
const lab=el('label','建议/修改标签：'),s=el('select');for(const [k,n] of Object.entries(names)){const o=el('option',n);o.value=k;o.selected=v.label===k;s.append(o)}s.onchange=()=>update(r,'label',s.value);lab.append(s);a.append(lab);
for(const [field,title] of [['facts','必须保留的事实（每行一条，没有则留空）'],['note','理由 / 需要注意的误判']]){a.append(el('label',title));const t=el('textarea');t.value=field==='facts'?v.facts.join('\n'):v.note;t.oninput=()=>update(r,field,field==='facts'?t.value.split('\n').map(x=>x.trim()).filter(Boolean):t.value);a.append(t)}
a.append(el('label','可接受类别（逗号分隔；不确定可留空）'));const cat=el('input');cat.className='cat';cat.value=v.category.join(', ');cat.oninput=()=>update(r,'category',cat.value.split(/[,，]/).map(x=>x.trim()).filter(Boolean));a.append(cat);
const detail=el('details');detail.append(el('summary','展开来源 ID、日期和哈希'));detail.append(el('pre',JSON.stringify({source_record_id:r.source_record_id,created_at:r.created_at,updated_at:r.updated_at,text_sha256:r.text_sha256,source_page:r.source_page},null,2)));a.append(detail);
const approval=el('label'),check=el('input');check.type='checkbox';check.checked=v.approved;check.dataset.approve=r.id;check.onchange=()=>{edits[r.id]={...value(r),approved:check.checked};save()};approval.append(check,document.createTextNode(' 我已审核并认可当前标签和关键事实'));a.append(approval);cards.append(a)}progress()}
document.getElementById('filter').onchange=()=>{page=0;render()};document.getElementById('prev').onclick=()=>{page--;render()};document.getElementById('next').onclick=()=>{page++;render()};
document.getElementById('approveAll').onclick=()=>{if(!confirm(`确认你已审阅全部${rows.length}条（不仅是当前页面），并同意当前全部标签和事实？`))return;for(const r of rows)edits[r.id]={...value(r),approved:true};save();render()};
document.getElementById('download').onclick=()=>{const approved=rows.every(r=>value(r).approved);const out={dataset:'steam-blind-v0.1+synthetic50',packet_sha256:hash,real_inputs_sha256:'__REALHASH__',synthetic_inputs_sha256:'__SYNHASH__',status:approved?'USER_REVIEW_COMPLETE_PENDING_IMPORT':'PARTIAL_REVIEW',exported_at:new Date().toISOString(),labels:rows.map(r=>({id:r.id,synthetic:r.synthetic,...value(r)}))};const blob=new Blob([JSON.stringify(out,null,2)],{type:'application/json;charset=utf-8'});const url=URL.createObjectURL(blob),a=el('a');a.href=url;a.download='steam-blind-v0.1-reviewed.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)};render();
</script></html>'''
    (OUT/'review.html').write_text(template.replace('__DATA__',data).replace('__HASH__',packet_hash)
        .replace('__REALHASH__',manifest['inputs_sha256']).replace('__SYNHASH__',synthetic_hash),encoding='utf-8')
    summary = dict(status='DRAFT_AWAITING_USER_REVIEW', count=len(joined), real_count=120,synthetic_count=50,
        real_labels=dict(Counter(r['label'] for r in labels)),synthetic_labels=dict(Counter(r['label'] for r in extra_labels)),
        packet_sha256=packet_hash,synthetic_inputs_sha256=synthetic_hash,
        inputs_sha256=manifest['inputs_sha256'],labels_proposed_sha256=hashlib.sha256((OUT/'labels.proposed.json').read_bytes()).hexdigest(),
        synthetic_labels_proposed_sha256=hashlib.sha256((OUT/'synthetic-labels.proposed.json').read_bytes()).hexdigest(),
        all_real_original_texts_verified=True, synthetic_marked_separately=True, no_model_evaluation=True)
    (OUT/'preparation-check.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
