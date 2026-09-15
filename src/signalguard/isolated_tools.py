"""Killable, persistent subprocess for potentially blocking read-only tools."""

from __future__ import annotations
import multiprocessing
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from .execution import check_cancelled


def _serve(pipe, handler):
    try:
        while True:
            arguments = pipe.recv()
            if arguments is None:
                break
            try:
                pipe.send((True, handler(arguments)))
            except Exception as exc:
                pipe.send((False, f"{type(exc).__name__}: {exc}"))
    except (EOFError, BrokenPipeError):
        pass
    finally:
        if hasattr(handler, "close"):
            handler.close()
        pipe.close()


class IsolatedRunner:
    def __init__(self, handler):
        self.handler = handler
        self.process = None
        self.pipe = None
        self.lock = threading.Lock()

    def close(self):
        if self.process:
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(5)
            self.process.close()
            self.process = None
        if self.pipe:
            self.pipe.close()
            self.pipe = None

    def call(self, arguments, timeout):
        with self.lock:
            check_cancelled()
            if not self.process or not self.process.is_alive():
                self.close()
                ctx = multiprocessing.get_context("spawn")
                self.pipe, child = ctx.Pipe()
                self.process = ctx.Process(
                    target=_serve, args=(child, self.handler), daemon=True
                )
                self.process.start()
                child.close()
            try:
                self.pipe.send(arguments)
                deadline = time.monotonic() + timeout
                while not self.pipe.poll(0.05):
                    check_cancelled()
                    if time.monotonic() >= deadline:
                        raise TimeoutError("isolated tool deadline exceeded")
                    if not self.process.is_alive():
                        raise RuntimeError("tool process exited")
                check_cancelled()
                success, result = self.pipe.recv()
                if not success:
                    raise RuntimeError(result)
                return result
            except BaseException:
                self.close()  # No abandoned Python thread is left running.
                raise


@dataclass
class MemorySearchHandler:
    db_path: str
    chroma_path: str
    embedding_model: str
    store: object = None

    def __call__(self, args):
        from .memory import MemoryStore
        from datetime import datetime

        self.store = MemoryStore(
            Path(self.db_path), Path(self.chroma_path), self.embedding_model
        )
        try:
            hits = self.store.retrieve(
                args.query,
                product=args.product,
                top_k=args.top_k,
                as_of=datetime.fromisoformat(args.as_of) if args.as_of else None,
                trace_id=args.trace_id,
                batch_id=args.batch_id,
            )
            return {"hits": [x.model_dump(mode="json") for x in hits]}
        finally:
            self.store.close()
            self.store = None

    def close(self):
        if self.store:
            self.store.close()
