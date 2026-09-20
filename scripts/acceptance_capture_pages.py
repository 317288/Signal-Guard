"""Capture two public page fixtures, then replay them without further network."""
from unittest.mock import patch
from acceptance_benchmark import OUT,dump
from signalguard.steam_collector import SteamCollector
from signalguard.durability import Journal


def main():
    pages={lang:SteamCollector._fetch(431960,'*',lang) for lang in ('schinese','english')}
    dump(OUT/'live-pages.json',pages)
    observations={}
    for lang,page in pages.items():
        stamps=[r['timestamp_updated'] for r in page['reviews']]
        observations[lang]=dict(count=len(stamps),descending=all(a>=b for a,b in zip(stamps,stamps[1:])),
            ascending_pairs=sum(a<b for a,b in zip(stamps,stamps[1:])),min_updated=min(stamps),max_updated=max(stamps))
    journal=Journal(OUT/'live-page-replay'/'test.db')
    try:
        with patch.object(SteamCollector,'_fetch',side_effect=lambda app,cursor,lang:pages[lang]):
            first=SteamCollector(journal).collect(431960,'Wallpaper Engine',max_pages=1)
            second=SteamCollector(journal).collect(431960,'Wallpaper Engine',max_pages=1)
        observations['replay']=dict(first=first,second=second,duplicate_import_blocked=second['inserted']==0)
        dump(OUT/'live-page-observations.json',observations)
        print(observations,flush=True)
    finally:journal.close()


if __name__=='__main__':main()
