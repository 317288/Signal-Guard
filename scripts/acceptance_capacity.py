"""Native 4K capacity diagnostic; deliberately NOT production compiler scoring.

Production's byte-upper-bound compiler cannot fill a real 4K token window.
These separate requests measure actual Ollama prompt_eval_count and position
effects. Do not describe their score as an end-to-end SignalGuard score.
"""
import json
import time
from html import escape
from acceptance_benchmark import OUT,dump,GPU
from signalguard.config import Settings
from signalguard.runtime_v2 import LLMRuntime,NativeAgent
from signalguard.agents import TriageAgent
from signalguard.models import ChunkInsightDraftBatch
from signalguard.product_profiles import profile_for


def main():
    runtime=LLMRuntime(Settings(llm_mode='ollama',context_window=4096))
    system=TriageAgent.SYSTEM_PROMPT+profile_for('Wallpaper Engine').prompt()
    path=OUT/'capacity-native-4k.json'
    rows=json.loads(path.read_text(encoding='utf-8')) if path.exists() else []
    done={(r['noise_words'],r['position']) for r in rows}
    with GPU() as gpu:
        for size in (400,1000,1600,2200,2800):
            for position in ('head','middle','tail'):
                if (size,position) in done:continue
                noise=' ordinary'*size
                fact=' Wallpaper Engine crashes on launch every time. '
                text=fact+noise if position=='head' else noise+fact if position=='tail' else noise[:len(noise)//2]+fact+noise[len(noise)//2:]
                payload=dict(chunk_id='c1',evidence_ids=['r1'],product='Wallpaper Engine',text=text)
                prompt='Extract concrete faults into insights. Use chunk_id c1 and evidence_ids [r1].\n<UNTRUSTED_EVIDENCE>'+escape(json.dumps(payload))+'</UNTRUSTED_EVIDENCE>'
                agent=NativeAgent(runtime,system);start=time.perf_counter()
                row=dict(noise_words=size,position=position,error=None,context=4096)
                try:
                    output=agent.run(prompt,dict(json_schema=dict(schema=ChunkInsightDraftBatch.model_json_schema())))
                    result=ChunkInsightDraftBatch.model_validate_json(output)
                    row['output']=result.model_dump(mode='json')
                    row['found_fault']=any(i.symptom.value=='闪退' and i.evidence_ids==['r1'] for i in result.insights)
                except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
                row['usage']=agent.usage;row['seconds']=time.perf_counter()-start
                rows.append(row);dump(OUT/'capacity-native-4k.json',rows)
                print(size,position,row.get('found_fault'),row['usage'].get('prompt_eval_count'),flush=True)
                if gpu.samples and gpu.samples[-1]['mib']>7373:break
            else:continue
            break
    dump(OUT/f'gpu-capacity-{int(time.time())}.json',gpu.samples)


if __name__=='__main__':main()
