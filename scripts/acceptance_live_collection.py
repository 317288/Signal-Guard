"""Read-only Steam requests into an isolated test inbox; no production writes."""
import json
from acceptance_benchmark import OUT,dump
from signalguard.durability import Journal
from signalguard.steam_collector import SteamCollector
from signalguard.models import RawItem


def main():
    journal=Journal(OUT/'live-collector'/'test.db');rows=[]
    try:
        for i in range(2):
            try:
                result=SteamCollector(journal).collect(431960,'Wallpaper Engine',max_pages=1)
                items=[RawItem.model_validate_json(row[0]) for row in journal.db.execute('SELECT payload_json FROM ingestion_inbox')]
                result.update(round=i+1,rows=len(items),valid_sources=all(x.source_record_id and x.url and x.text for x in items),
                    unique_revision_ids=len({x.id for x in items})==len(items))
                rows.append(result)
            except Exception as exc:rows.append(dict(round=i+1,error=f'{type(exc).__name__}: {exc}'))
            dump(OUT/'live-collection.json',rows)
            print(json.dumps(rows[-1],ensure_ascii=False),flush=True)
    finally:journal.close()


if __name__=='__main__':main()
