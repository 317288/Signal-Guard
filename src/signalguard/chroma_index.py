"""CPU-only embeddings backed by a local persistent Chroma database."""

from __future__ import annotations

import hashlib
import re
import os
import threading
from functools import wraps
from pathlib import Path

import numpy as np

from .models import AlertDecision, SemanticChunk
from .durability import RuntimeLock


def vector_storage_path(requested: Path) -> Path:
    """Windows HNSW persistence cannot reliably reopen non-ASCII paths.

    Only derived vectors move; SQLite is still the source of truth. Do not copy
    old HNSW files: MemoryStore rehydrates an empty destination from SQLite.
    """
    requested = requested.resolve()
    if os.name != 'nt' or str(requested).isascii():
        return requested
    configured = os.getenv('SIGNALGUARD_VECTOR_ROOT')
    local_app_data = os.getenv('LOCALAPPDATA')
    if not configured and not local_app_data:
        raise RuntimeError('Set SIGNALGUARD_VECTOR_ROOT to a persistent ASCII-only directory')
    root = Path(configured) if configured else Path(local_app_data) / 'SignalGuard' / 'vectors'
    root = root.resolve()
    if not str(root).isascii():
        raise RuntimeError('SIGNALGUARD_VECTOR_ROOT must use an ASCII-only path on Windows')
    key = hashlib.sha256(os.path.normcase(str(requested)).encode('utf-8')).hexdigest()[:20]
    return root / key


def _owned_operation(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        if os.getpid() != self._owner_pid:
            raise RuntimeError('Chroma client must only be used by its owning process')
        with self._operation_lock:
            if self._closed:
                if method.__name__ == 'close':
                    return
                raise RuntimeError('Chroma index is closed')
            return method(self, *args, **kwargs)
    return guarded


def _tokens(text: str) -> list[str]:
    lowered = text.lower()
    words = re.findall(r"[a-z0-9_]+", lowered)
    chinese = "".join(re.findall(r"[\u3400-\u9fff]", lowered))
    grams = [chinese[index : index + 2] for index in range(max(0, len(chinese) - 1))]
    return words + list(chinese) + grams


class CPUEmbedder:
    """The production model is explicitly pinned to CPU to protect Ollama VRAM."""

    def __init__(self, model_name: str, dimension: int = 384):
        self.model_name = model_name
        self.dimension = dimension
        self.backend = "hashing"
        self._model = None
        if model_name == "hashing":
            return
        from sentence_transformers import SentenceTransformer

        try:
            self._model = SentenceTransformer(
                model_name,
                device="cpu",
                local_files_only=True,
            )
        except OSError:
            # First use may need a one-time download. Later starts stay offline.
            self._model = SentenceTransformer(model_name, device="cpu")
        dimension_getter = getattr(
            self._model,
            "get_embedding_dimension",
            self._model.get_sentence_embedding_dimension,
        )
        self.dimension = int(dimension_getter())
        self.backend = "sentence-transformers-cpu"

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if self._model is not None:
            vectors = self._model.encode(
                texts,
                normalize_embeddings=True,
                show_progress_bar=False,
                device="cpu",
            )
            return np.asarray(vectors, dtype=np.float32).tolist()
        matrix = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in _tokens(text):
                digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
                number = int.from_bytes(digest, "little")
                matrix[row, number % self.dimension] += 1.0 if number & 1 else -1.0
            norm = float(np.linalg.norm(matrix[row]))
            if norm:
                matrix[row] /= norm
        return matrix.tolist()


class ChromaIndex:
    """Chroma stores vectors; SQLite remains the source of truth for payloads."""

    def __init__(self, path: Path, embedder: CPUEmbedder):
        import chromadb

        self.requested_path = path.resolve()
        path = vector_storage_path(path)
        self.path = path
        self._owner_pid = os.getpid()
        self._operation_lock = threading.RLock()
        self._closed = False
        path.mkdir(parents=True, exist_ok=True)
        self.embedder = embedder
        self._path_owner = RuntimeLock(path / 'signalguard-index.owner.lock').acquire()
        try:
            self.client = chromadb.PersistentClient(path=str(path))
            self._open_collections(embedder)
        except BaseException:
            try:
                if hasattr(self, 'client'):
                    self.client.close()
            finally:
                self._path_owner.close()
            raise

    def _open_collections(self, embedder):
        identity = f"{embedder.model_name}|{embedder.dimension}"
        self.namespace = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
        metadata = {
            "hnsw:space": "cosine",
            "embedding_model": embedder.model_name,
            "embedding_dimension": embedder.dimension,
        }
        # A Chroma collection has one immutable vector dimension. Namespacing by
        # model identity prevents a previous 384-D index from receiving BGE's
        # 512-D vectors while preserving the old collection for rollback/audit.
        self.raw = self.client.get_or_create_collection(
            f"raw_evidence_{self.namespace}", metadata=metadata
        )
        self.incidents = self.client.get_or_create_collection(
            f"historical_incidents_{self.namespace}", metadata=metadata
        )
        self.known_bugs = self.client.get_or_create_collection(
            f"known_bugs_{self.namespace}", metadata=metadata
        )

    @_owned_operation
    def is_empty(self) -> bool:
        return not any(
            collection.count()
            for collection in (self.raw, self.incidents, self.known_bugs)
        )

    @_owned_operation
    def close(self) -> None:
        """Chroma 1.x must be closed explicitly on Windows to release HNSW files."""
        self.client.close()
        self._closed = True
        self._path_owner.close()

    @_owned_operation
    def upsert_chunks(self, chunks: list[SemanticChunk]) -> None:
        if not chunks:
            return
        self.raw.upsert(
            ids=[f"chunk:{item.chunk_id}" for item in chunks],
            documents=[item.text for item in chunks],
            embeddings=self.embedder.encode([item.text for item in chunks]),
            metadatas=[
                {
                    "canonical_id": f"raw:{item.raw_item_ids[0]}",
                    "product": item.product,
                    "version": item.version,
                    "source": item.source.value,
                }
                for item in chunks
            ],
        )

    @_owned_operation
    def upsert_incident(self, decision: AlertDecision, summary: str) -> None:
        identifier = f"incident:{decision.decision_id}"
        self.incidents.upsert(
            ids=[identifier],
            documents=[summary],
            embeddings=self.embedder.encode([summary]),
            metadatas=[
                {
                    "canonical_id": identifier,
                    "product": decision.product,
                    "severity": decision.severity.value,
                }
            ],
        )

    @_owned_operation
    def upsert_knowledge(
        self, knowledge_id: str, product: str, text: str, knowledge_type: str
    ) -> None:
        identifier = f"knowledge:{knowledge_id}"
        self.known_bugs.upsert(
            ids=[identifier],
            documents=[text],
            embeddings=self.embedder.encode([text]),
            metadatas=[
                {
                    "canonical_id": identifier,
                    "product": product,
                    "knowledge_type": knowledge_type,
                }
            ],
        )

    @_owned_operation
    def search(self, query: str, product: str, top_k: int) -> list[str]:
        from .execution import check_cancelled
        check_cancelled()
        vector = self.embedder.encode([query])[0]
        ranked: list[tuple[str, float]] = []
        for collection in (self.raw, self.incidents, self.known_bugs):
            check_cancelled()
            if collection.count() == 0:
                continue
            result = collection.query(
                query_embeddings=[vector],
                n_results=min(top_k, collection.count()),
                where={"product": product},
                include=["distances", "metadatas"],
            )
            ids = result.get("ids", [[]])[0]
            distances = result.get("distances", [[]])[0]
            metadatas = result.get("metadatas", [[]])[0]
            for raw_id, distance, metadata in zip(ids, distances, metadatas):
                canonical = (metadata or {}).get("canonical_id", raw_id)
                ranked.append((canonical, float(distance)))
        ranked.sort(key=lambda item: item[1])
        unique: list[str] = []
        for identifier, _ in ranked:
            if identifier not in unique:
                unique.append(identifier)
        return unique[:top_k]
