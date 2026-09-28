import asyncio
import time
import os
import subprocess
import sys
from unittest.mock import patch

import pytest

from signalguard.memory import MemoryStore
from signalguard.ingestion import make_semantic_chunks
from signalguard.models import AgentName
from signalguard.tools import build_default_tooling
from test_monitoring_rounds import pipeline, item, put, NOW, run_round


def test_write_tool_search_reopen_same_store(tmp_path):
    for iteration in range(2):
        store = MemoryStore(tmp_path/'data.db', tmp_path/'chroma', 'hashing')
        registry, executor = build_default_tooling(store)
        try:
            raw = item(iteration, '壁纸加载失败，黑屏')
            store.save_raw_items([raw])
            store.save_chunks(make_semantic_chunks([raw]))
            assert registry.get('search_memory').spec.execution_mode == 'cooperative'
            with patch('signalguard.tools.IsolatedRunner', side_effect=AssertionError('must not spawn')):
                result = executor.call(agent=AgentName.EVIDENCE, tool_name='search_memory',
                    arguments={'query': raw.text, 'product': raw.product})
            assert result.status == 'success'
            assert any(raw.id in hit['evidence_ids'] for hit in result.output['hits'])
            assert not executor._isolated
            denied = executor.call(agent=AgentName.TRIAGE, tool_name='search_memory',
                arguments={'query': raw.text, 'product': raw.product})
            assert denied.status == 'denied'
        finally:
            executor.close()
            store.close()


def test_local_tool_timeout_discards_late_result_without_retry(tmp_path):
    store = MemoryStore(tmp_path/'data.db', tmp_path/'chroma', 'hashing')
    registry, executor = build_default_tooling(store)
    try:
        registry.get('search_memory').spec.timeout_seconds = 0.001
        def slow(*args, **kwargs):
            time.sleep(0.02)
            return []
        with patch.object(store, 'retrieve', side_effect=slow) as retrieve:
            result = executor.call(agent=AgentName.EVIDENCE, tool_name='search_memory',
                arguments={'query': '黑屏', 'product': 'Wallpaper Engine'})
        assert result.status == 'timeout'
        assert result.output == {}
        assert retrieve.call_count == 1
    finally:
        executor.close()
        store.close()


def test_index_rejects_foreign_process(tmp_path):
    store = MemoryStore(tmp_path/'data.db', tmp_path/'chroma', 'hashing')
    try:
        with patch('signalguard.chroma_index.os.getpid', return_value=-1):
            with pytest.raises(RuntimeError, match='owning process'):
                store.chroma.search('test', 'Wallpaper Engine', 5)
    finally:
        store.close()


def test_second_client_cannot_open_owned_directory(tmp_path):
    from signalguard.chroma_index import ChromaIndex, CPUEmbedder
    index = ChromaIndex(tmp_path/'chroma', CPUEmbedder('hashing'))
    try:
        with pytest.raises(RuntimeError, match='already owned'):
            ChromaIndex(tmp_path/'chroma', CPUEmbedder('hashing'))
    finally:
        index.close()
    reopened = ChromaIndex(tmp_path/'chroma', CPUEmbedder('hashing'))
    reopened.close()


@pytest.mark.skipif(os.name != 'nt', reason='Windows HNSW path regression')
def test_unicode_requested_path_over_1000_vectors_reopens_in_new_process(tmp_path, monkeypatch):
    from signalguard.chroma_index import ChromaIndex, CPUEmbedder, vector_storage_path
    root = tmp_path/'ascii-vectors'
    monkeypatch.setenv('SIGNALGUARD_VECTOR_ROOT', str(root))
    requested = tmp_path/'中文'/'chroma'
    index = ChromaIndex(requested, CPUEmbedder('hashing'))
    try:
        assert index.path == vector_storage_path(requested)
        assert str(index.path).isascii()
        index.raw.add(ids=[str(i) for i in range(1100)],
                      embeddings=[[1., i/1100, 0.5] for i in range(1100)])
    finally:
        index.close()
    code = "from pathlib import Path; import sys; from signalguard.chroma_index import ChromaIndex,CPUEmbedder; x=ChromaIndex(Path(sys.argv[1]),CPUEmbedder('hashing')); assert x.raw.count()==1100; x.close(); print('REOPEN_OK')"
    result = subprocess.run([sys.executable, '-c', code, str(requested)],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert 'REOPEN_OK' in result.stdout


def test_full_round_uses_real_registered_memory_tool(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        # Older round tests bypassed this production execution path.
        p.evidence_agent.tool_executor = p.tool_executor
        try:
            put(p.journal, [item(i) for i in range(5)])
            report = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert report.decisions
            rows = p.store.connection.execute("SELECT status FROM tool_calls WHERE tool_name='search_memory'").fetchall()
            assert rows and all(row[0] == 'success' for row in rows)
            assert not p.tool_executor._isolated
        finally:
            await p.shutdown()
    asyncio.run(case())
