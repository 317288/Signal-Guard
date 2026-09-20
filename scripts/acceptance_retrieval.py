"""Actual CPU BGE + persistent Chroma + SQLite RRF evaluation, no LLM."""
import re
import time
from datetime import datetime, timezone, timedelta
from acceptance_benchmark import OUT, freeze, dump
from signalguard.memory import MemoryStore
from signalguard.models import RawItem, AlertDecision


def main():
    data=freeze(); directory=OUT/'retrieval-bge'
    store=MemoryStore(directory/'test.db',directory/'chroma','BAAI/bge-small-zh-v1.5')
    try:
        for m in data['memories']:
            product='Other Product' if m['id']=='M15' else 'Wallpaper Engine'
            if m['id']=='M13':
                store.save_knowledge(m['id'],product=product,text=m['text'],verified=False)
                continue
            item=RawItem(id='source-'+m['id'],product=product,source='app_store',text=m['text'],
                created_at=datetime(2026,9,17,12,tzinfo=timezone.utc),version='v2' if m['id']=='M11' else 'v1')
            store.save_raw_items([item])
            d=AlertDecision(decision_id=m['id'],candidate_id='candidate-'+m['id'],product=product,
                severity='P2',should_alert=False,reason=m['text'],suggested_action='manual review',
                evidence_ids=[item.id],confidence=.8,fingerprint='fixture-'+m['id'],created_at=item.created_at)
            store.save_decision(d,m['text'])
            store.connection.execute('UPDATE memory_records SET verification_state=? WHERE document_id=?',
                ('rejected' if m['id']=='M12' else 'verified','incident:'+m['id']))
        store.connection.commit()
        rows=[]
        for q in data['queries']:
            # First 22 have one primary item. The remaining relevance lists are
            # explicit; mentions following "exclude" are not positive labels.
            targets={**{f'Q{i:02}':[f'M{(i+1)//2:02}'] for i in range(1,21)},
                'Q21':['M14'],'Q22':['M14'],'Q23':['M11'],'Q24':['M02'],'Q25':['M02'],
                'Q26':['M01'],'Q27':['M03'],'Q28':['M09','M14'],'Q29':[],'Q30':['M06','M01']}[q['id']]
            start=time.perf_counter()
            hits=store.retrieve(q['input'],product='Wallpaper Engine',top_k=5)
            # Score approved memory IDs, not related raw rows as a shortcut.
            ids=[h.document_id.split(':',1)[1] for h in hits]
            ranks=[ids.index(t)+1 for t in targets if t in ids]
            rows.append(dict(**q,targets=targets,hits=[h.model_dump(mode='json') for h in hits],
                seconds=time.perf_counter()-start,hit_at_5=bool(ranks) if targets else None,
                recall_at_5=len(ranks)/len(targets) if targets else None,
                reciprocal_rank=1/min(ranks) if ranks else (0 if targets else None),
                forbidden_rejected=any(h.document_id=='incident:M12' for h in hits),
                cross_product_leak=any(h.product!='Wallpaper Engine' for h in hits)))
        ranked=[r for r in rows if r['targets']]
        dump(OUT/'retrieval-bge.json',dict(backend=store.embedder.backend,dimension=store.embedder.dimension,
            device=str(store.embedder._model.device),queries=rows,
            hit_at_5=sum(r['hit_at_5'] for r in ranked)/len(ranked),
            recall_at_5=sum(r['recall_at_5'] for r in ranked)/len(ranked),
            mrr=sum(r['reciprocal_rank'] for r in ranked)/len(ranked),
            note='Q29 retrieved items alone do not imply sufficient evidence; EvidenceAgent sufficiency is separate.'))
        print('BGE retrieval finished, 30 queries',flush=True)
    finally:store.close()


if __name__=='__main__':main()
