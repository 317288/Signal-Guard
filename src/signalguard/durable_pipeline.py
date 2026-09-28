"""Resumable orchestration over immutable inputs and committed work units."""

from __future__ import annotations
import asyncio
import copy
import json
import time
from datetime import datetime, timezone
from uuid import uuid4

from ._pipeline_base import SignalGuardPipeline as BasePipeline
from .durability import Journal, RuntimeLock, digest, ENGINE_VERSION
from .ingestion import freeze_items, deduplicate_items, make_semantic_chunks
from .models import *
from .agents import TriageAgent
from .policy import PolicyChoice
from .product_profiles import profile_for, noise_reason


class SignalGuardPipeline(BasePipeline):
    def __init__(self, settings=None):
        super().__init__(settings)
        self.journal = Journal(self.settings.db_path)
        self.runtime.journal = self.journal
        self.runtime.store = self.store
        self.run_lock = asyncio.Lock()
        self.bus.journal = self.journal
        self.base_prompts = {id(a): a.SYSTEM_PROMPT for a in
                             (self.triage_agent, self.evidence_agent, self.decision_agent)}

    async def shutdown(self):
        if self._closed:
            return
        for scope in self.bus.scopes.values():
            scope.cancelled.set()
        # Let async HTTP/process-tool cancellation leave their critical section
        # before closing SQLite or the persistent vector client.
        await asyncio.sleep(0.15)
        await super().shutdown()
        self.journal.close()

    async def _unit(self, run, stage, key, payload, call):
        ih = digest(payload)
        uid = f"{run}:{stage}:{key}"
        cached = self.journal.load_unit(uid, ih)
        if cached is not None:
            return cached
        self.journal.start_unit(uid, run, stage, key, ih)
        try:
            result = call()
            if asyncio.iscoroutine(result):
                result = await result
            from .execution import check_cancelled

            check_cancelled()
            self.journal.finish_unit(uid, result)
            return result
        except BaseException as exc:
            self.journal.finish_unit(uid, error=f"{type(exc).__name__}: {exc}")
            raise

    def _set_run(self, run, state):
        current = self.store.get_run_state(run)
        if current == state:
            return
        order = [
            RunState.CREATED,
            RunState.INGESTED,
            RunState.CHUNKED,
            RunState.TRIAGING,
            RunState.EVIDENCE_SEARCHING,
            RunState.DECIDING,
            RunState.GUARDING,
            RunState.DISPATCHING,
        ]
        if (
            current in order
            and state in order
            and order.index(current) > order.index(state)
        ):
            return
        if current in {RunState.COMPLETED, RunState.WAITING_REVIEW}:
            return
        if current in {RunState.RETRY_WAIT, RunState.FAILED}:
            # A durable checkpoint, not arbitrary user input, permits recovery.
            self.store.transition_run(
                run, current, state, reason="resume committed checkpoint dependencies"
            )
        else:
            self.fsm.transition(run, state)

    def _incident(self, candidate, run, state):
        current = self.store.get_incident_state(candidate)
        order = [
            IncidentState.DISCOVERED,
            IncidentState.EVIDENCE_PENDING,
            IncidentState.EVIDENCE_READY,
            IncidentState.DECISION_PENDING,
            IncidentState.DECIDED,
        ]
        if current == state:
            return
        if current is not None and (
            current not in order or order.index(current) > order.index(state)
        ):
            return
        self.fsm.set_incident(candidate, run, state, previous=current)

    def _map_batches(self, chunks):
        result = []
        current = []

        def fits(items):
            try:
                if self.settings.triage_mode == "facts" and self.settings.llm_mode != "rules":
                    from .fact_triage import sentence_rows, groups, OBSERVE
                    rows = sentence_rows(items)
                    if len(rows) > 24:
                        return False
                    for group in groups(rows):
                        self.triage_agent.compiler.compile_sentence_context(group,
                            task=f"返回observations；编号集合为{[r['index'] for r in group]}，每个恰好一次。",
                            system_prompt=OBSERVE, skill_text="先判事实状态；程序绑定来源；分类不得删除事实。")
                        if any(s.excluded_ids for s in self.triage_agent.compiler.last_manifest.sections if s.name == "evidence"):
                            return False
                    return True
                self.triage_agent.compiler.compile_triage_context(
                    items,
                    GroundedChunkInsightDraftBatch.model_json_schema(),
                    system_prompt=self.triage_agent.SYSTEM_PROMPT,
                    skill_text=self.triage_agent.skill.prompt_fragment(),
                )
                section = self.triage_agent.compiler.last_manifest.sections[0]
                return not section.excluded_ids
            except ValueError:
                return False

        for chunk in chunks:
            if current and not fits(current + [chunk]):
                result.append(current)
                current = []
            if not fits([chunk]):
                raise ValueError(
                    "single evidence atom cannot fit; lower chunk size or install matching tokenizer"
                )
            current.append(chunk)
            if (
                len(current) >= 3
            ):  # Also reserve output capacity for structured Map output.
                result.append(current)
                current = []
        if current:
            result.append(current)
        return result

    def _bounded_chunks(self, items):
        """Adapt exact source spans to the full request, never silently drop one."""
        pending = make_semantic_chunks(items)
        result = []
        while pending:
            chunk = pending.pop(0)
            try:
                self._map_batches([chunk])
                result.append(chunk)
            except ValueError:
                if len(chunk.text) < 16:
                    raise
                middle = len(chunk.text) // 2
                overlap = min(20, middle // 4)
                parts = []
                for a, b in ((0, middle + overlap), (middle, len(chunk.text))):
                    text = chunk.text[a:b]
                    start = chunk.start_offset + a
                    parts.append(
                        chunk.model_copy(
                            update={
                                "chunk_id": "chunk-"
                                + digest([chunk.raw_item_ids, start, text])[:24],
                                "text": text,
                                "start_offset": start,
                                "end_offset": chunk.start_offset + b,
                                "content_hash": __import__("hashlib")
                                .sha256(text.encode())
                                .hexdigest(),
                                "token_count": __import__(
                                    "signalguard.context", fromlist=["estimate_tokens"]
                                ).estimate_tokens(text),
                            }
                        )
                    )
                pending = parts + pending
        return result

    async def run_async(self, items, product_config, *, batch_id=None, monitor_context=None):
        async with self.run_lock:
            return await self._run(items, product_config, batch_id=batch_id, monitor_context=monitor_context)

    async def _run(self, items, product_config, *, batch_id=None, monitor_context=None):
        await self.start()
        started = time.perf_counter()
        run = batch_id or f"batch-{uuid4().hex[:12]}"
        trace_id = "trace-" + digest(run)[:20]
        clean, _ = deduplicate_items(items)
        clean = freeze_items(clean)
        profile = profile_for(product_config.own_product)
        from .fact_triage import OBSERVE, RECHECK, CLASSIFY
        for agent in (self.triage_agent, self.evidence_agent, self.decision_agent):
            agent.SYSTEM_PROMPT = self.base_prompts[id(agent)] + (profile.prompt(type(agent).__name__) if profile.name != "generic" else "")
        config = {
            "product_profile": profile.model_dump(mode="json"),
            "product_config": product_config.model_dump(mode="json"),
            "model": self.settings.model,
            "context_window": self.settings.context_window,
            "llm_mode": self.settings.llm_mode,
            "triage_mode": self.settings.triage_mode,
            "fact_prompt_contract": digest([OBSERVE, RECHECK, CLASSIFY]),
            "embedding_model": self.settings.embedding_model,
            "policy_mode": self.settings.policy_mode,
            "engine_version": ENGINE_VERSION,
            "reference_contract": "visible-evidence-v2-required-citation",
            "candidate_gate_version": "sentence-facts-v1",
            "skills": digest(
                [
                    a.skill.prompt_fragment()
                    for a in (
                        self.triage_agent,
                        self.evidence_agent,
                        self.decision_agent,
                    )
                ]
            ),
            "agent_contracts": [
                {"system": a.SYSTEM_PROMPT, "skill": a.skill.prompt_fragment()}
                for a in (self.triage_agent, self.evidence_agent, self.decision_agent)
            ],
            "output_reserve": 700,
            "schema_hash": digest(
                [
                    ChunkInsightDraftBatch.model_json_schema(),
                    SentenceObservationBatch.model_json_schema(),
                    SentenceClassificationBatch.model_json_schema(),
                    EvidencePack.model_json_schema(),
                    AlertDecision.model_json_schema(),
                ]
            ),
        }
        if monitor_context is not None:
            config['monitor_context'] = monitor_context
            config['monitor_map_version'] = 'review-map-v1'
            config['context_compiler_version'] = 'window-context-v1'
        self.journal.snapshot(run, config, [x.model_dump(mode="json") for x in clean])
        snapshot = self.journal.db.execute(
            "SELECT * FROM run_snapshots WHERE run_id=?", (run,)
        ).fetchone()
        if snapshot["report_json"]:
            return RunReport.model_validate_json(snapshot["report_json"])
        as_of = datetime.fromtimestamp(snapshot["created_at"], timezone.utc)
        if monitor_context is not None:
            as_of = datetime.fromisoformat(monitor_context['as_of'])
        self.fsm.create(run, trace_id, config)
        trace_start = len(self.runtime.traces)
        try:

            def ingest():
                self._set_run(run, RunState.INGESTED)
                self.store.save_raw_items(clean)
                self.store.link_run_items(run, clean)
                return {"count": len(clean)}

            await self._unit(run, "ingest", "all", [x.id for x in clean], ingest)

            def chunk():
                self._set_run(run, RunState.CHUNKED)
                excluded = {x.id: noise_reason(x.product, x.text) for x in clean if noise_reason(x.product, x.text)}
                self.runtime._trace(TraceEvent(
                    trace_id=trace_id, run_trace_id=trace_id, batch_id=run,
                    stage="InputQualityGate", status="completed", duration_ms=0,
                    model="deterministic-python", output_json={
                        "profile": profile.name, "version": profile.version,
                        "input_count": len(clean), "excluded": excluded,
                        "kept_count": len(clean) - len(excluded),
                        "raw_evidence_retained": True,
                    }))
                chunks = self._bounded_chunks([x for x in clean if x.id not in excluded])
                self.store.save_chunks(chunks)
                return [x.model_dump(mode="json") for x in chunks]

            chunks = [
                SemanticChunk.model_validate(x)
                for x in await self._unit(
                    run, "chunk", "all", [x.id for x in clean], chunk
                )
            ]
            batches = self._map_batches(chunks)

            async def triage(index, batch):
                async def call():
                    self._set_run(run, RunState.TRIAGING)
                    try:
                        result = await self.bus.request(
                            batch_id=run,
                            trace_id=trace_id,
                            recipient=AgentName.TRIAGE,
                            message_type=MessageType.TRIAGE_REQUEST,
                            payload=ChunkBatch(chunks=batch),
                        )
                    except Exception as exc:
                        if len(batch) <= 1 or not any(
                            marker in str(exc)
                            for marker in (
                                "StructuredOutputFailure",
                                "output_truncated",
                            )
                        ):
                            raise
                        # A bounded divide-and-retry tree, persisted at each child.
                        mid = len(batch) // 2
                        left = await triage(f"{index}.0", batch[:mid])
                        right = await triage(f"{index}.1", batch[mid:])
                        result = CandidateBatch(
                            candidates=left.candidates + right.candidates
                        )
                    return result.model_dump(mode="json")

                return CandidateBatch.model_validate(
                    await self._unit(
                        run, "triage", str(index), [x.chunk_id for x in batch], call
                    )
                )

            monitor_stats = {}
            self._set_run(run, RunState.TRIAGING)
            if monitor_context is None:
                partial = await asyncio.gather(
                    *[triage(i, batch) for i, batch in enumerate(batches)]
                )
            else:
                from .monitoring import progress
                contract = digest({k: v for k, v in config.items() if k != 'monitor_context'})
                per_item = {item.id: [] for item in clean}
                for chunk_item in chunks:
                    if len(chunk_item.raw_item_ids) != 1:
                        raise ValueError('monitor Map cache requires one source per chunk')
                    per_item[chunk_item.raw_item_ids[0]].append(chunk_item)
                partial = []
                reused = 0
                group_size = monitor_context['group_size']
                window_ids = set(monitor_context['window_ids'])
                for index, item in enumerate(clean):
                    saved = self.journal.db.execute(
                        'SELECT output_json,source_run_id FROM review_map_cache WHERE revision_id=? AND contract_hash=?',
                        (item.id, contract)).fetchone()
                    if saved:
                        result = CandidateBatch.model_validate_json(saved['output_json'])
                        reused += 1
                        self.runtime._trace(TraceEvent(
                            trace_id=trace_id, batch_id=run, run_trace_id=trace_id,
                            stage='MapCacheReuse', status='completed', duration_ms=0,
                            model='deterministic-python', output_json={'revision_id': item.id,
                                'source_run_id': saved['source_run_id'], 'contract_hash': contract}))
                    else:
                        # Small serial requests avoid queue deadlines expiring while
                        # the single 8GB GPU processes a large frozen review cohort.
                        parts = []
                        for chunk_item in per_item[item.id]:
                            parts.append(await triage(chunk_item.chunk_id, [chunk_item]))
                        result = CandidateBatch(candidates=[c for p in parts for c in p.candidates])
                        with self.journal.lock, self.journal.db:
                            self.journal.db.execute(
                                'INSERT OR REPLACE INTO review_map_cache VALUES(?,?,?,?,?,?)',
                                (item.id, contract, result.model_dump_json(), run, time.time(),
                                 noise_reason(item.product, item.text) or 'mapped'))
                    if item.id in window_ids:
                        partial.append(result)
                    progress(self.journal, run, stage='map', total=len(clean), completed=index+1,
                             group=(index//group_size)+1, groups=(len(clean)+group_size-1)//group_size,
                             cache_reused=reused, window_items=len(window_ids),
                             window_complete=monitor_context['window_complete'])
                monitor_stats = {k: monitor_context[k] for k in ('as_of','window_start','window_complete','superseded_pending')}
                monitor_stats.update(map_total=len(clean), cache_reused=reused,
                                     pending_at_start=len(monitor_context['pending_ids']),
                                     window_items=len(window_ids), group_size=group_size)
                progress(self.journal, run, stage='reduce', **monitor_stats)

            def reduce():
                merged = self._merge_candidates(
                    [candidate for part in partial for candidate in part.candidates]
                )
                if monitor_context is not None:
                    from .product_profiles import matches
                    raw_by_id = {x.id: x for x in clean}
                    for candidate in merged:
                        authors, texts = set(), set()
                        independent = 0
                        for eid in sorted(candidate.evidence_ids):
                            raw = raw_by_id[eid]
                            author = raw.author_id or raw.source_record_id or raw.id
                            text_key = ' '.join(raw.text.casefold().split())
                            if author in authors or text_key in texts or matches(raw.text, profile.noise_markers):
                                continue
                            authors.add(author)
                            texts.add(text_key)
                            independent += 1
                        candidate.independent_count = independent
                        candidate.confidence = min(.96, max(x.confidence for x in candidate.insights) + .04 * max(0, independent-1))
                        candidate.summary += f'；独立反馈{independent}条'
                merged = [
                    candidate.model_copy(
                        update={
                            "candidate_id": "cand-"
                            + digest([run, candidate.candidate_id])[:24]
                        }
                    )
                    for candidate in merged
                ]
                gated = TriageAgent.gate_candidates(merged)
                self.runtime._trace(
                    TraceEvent(
                        trace_id=trace_id,
                        run_trace_id=trace_id,
                        batch_id=run,
                        stage="TriageReduce",
                        status="completed",
                        model="deterministic-python",
                        duration_ms=0,
                        output_json={
                            "partial_candidates": sum(
                                len(x.candidates) for x in partial
                            ),
                            "merged_candidates": len(merged),
                            "accepted_candidates": len(gated.candidates),
                            "filtered_candidates": gated.filtered_candidate_count,
                            "gate_reasons": gated.gate_reasons,
                            "gate_audit": gated.gate_audit,
                        },
                    )
                )
                return gated.model_dump(mode="json")

            candidates = CandidateBatch.model_validate(
                await self._unit(
                    run,
                    "reduce",
                    "all",
                    [x.model_dump(mode="json") for x in partial],
                    reduce,
                )
            ).candidates
            packs = []
            decisions = []
            previews = []
            for candidate in candidates:
                self.store.save_candidate(candidate)
                self._incident(candidate.candidate_id, run, IncidentState.DISCOVERED)
                self._incident(
                    candidate.candidate_id, run, IncidentState.EVIDENCE_PENDING
                )

                async def evidence(strategy):
                    async def call():
                        self._set_run(run, RunState.EVIDENCE_SEARCHING)
                        pack = await self._request_evidence(
                            candidate, strategy, run, trace_id, as_of
                        )
                        if monitor_context is not None:
                            pack.window_complete = monitor_context['window_complete']
                        return pack.model_dump(mode="json")

                    return EvidencePack.model_validate(
                        await self._unit(
                            run,
                            "evidence-" + strategy,
                            candidate.candidate_id,
                            candidate.model_dump(mode="json"),
                            call,
                        )
                    )

                if self.settings.policy_mode == "fixed":
                    pack = await evidence("local_deep")
                    choice = self.policy.select(candidate, pack)
                else:
                    from dataclasses import asdict

                    pack = await evidence("local_shallow")
                    saved_choice = await self._unit(
                        run,
                        "route",
                        candidate.candidate_id,
                        pack.model_dump(mode="json"),
                        lambda: asdict(self.policy.select(candidate, pack)),
                    )
                    choice = PolicyChoice(**saved_choice)
                    if choice.action != "local_shallow":
                        pack = await evidence(choice.action)
                self._incident(
                    candidate.candidate_id, run, IncidentState.EVIDENCE_READY
                )
                self._incident(
                    candidate.candidate_id, run, IncidentState.DECISION_PENDING
                )

                async def decide():
                    self._set_run(run, RunState.DECIDING)
                    result = await self.bus.request(
                        batch_id=run,
                        trace_id=trace_id,
                        recipient=AgentName.DECISION,
                        message_type=MessageType.DECISION_REQUEST,
                        payload=pack,
                    )
                    if isinstance(result, DecisionFailure):
                        result = self.decision_agent.manual_fallback(pack, result)
                    return result.model_copy(
                        update={
                            "strategy": choice.action,
                            "policy_features": choice.features,
                        }
                    ).model_dump(mode="json")

                decision = AlertDecision.model_validate(
                    await self._unit(
                        run,
                        "decision",
                        candidate.candidate_id,
                        pack.model_dump(mode="json"),
                        decide,
                    )
                )
                self._incident(candidate.candidate_id, run, IncidentState.DECIDED)

                def guard():
                    self._set_run(run, RunState.GUARDING)
                    with self.store._lock, self.store.connection.atomic():
                        _, checked, preview = self._guard_candidate(pack, decision, run)
                        output = {
                            "decision": checked.model_dump(mode="json"),
                            "preview": preview,
                        }
                        # The side effect and its checkpoint commit together.
                        self.store.connection.execute(
                            "UPDATE work_units SET status='completed',output_json=?,completed_at=? WHERE unit_id=?",
                            (
                                json.dumps(output, ensure_ascii=False),
                                time.time(),
                                f"{run}:guard:{candidate.candidate_id}",
                            ),
                        )
                    return output

                guarded = await self._unit(
                    run,
                    "guard",
                    candidate.candidate_id,
                    decision.model_dump(mode="json"),
                    guard,
                )
                decisions.append(AlertDecision.model_validate(guarded["decision"]))
                packs.append(pack)
                previews.append(guarded["preview"])
            if not candidates:
                for state in (
                    RunState.TRIAGING,
                    RunState.EVIDENCE_SEARCHING,
                    RunState.DECIDING,
                    RunState.GUARDING,
                ):
                    self._set_run(run, state)
            if any(x.should_alert and not x.requires_human_review for x in decisions):
                self._set_run(run, RunState.DISPATCHING)
                if self.settings.allow_real_alerts and self.settings.feishu_webhook:
                    await asyncio.to_thread(self.notifier.dispatch_pending)
            final = (
                RunState.WAITING_REVIEW
                if any(x.requires_human_review for x in decisions)
                else RunState.COMPLETED
            )
            self._set_run(run, final)
            report = RunReport(
                monitoring=monitor_stats,
                batch_id=run,
                imported_count=len(items),
                deduplicated_count=len(clean),
                chunk_count=len(chunks),
                candidates=candidates,
                evidence_packs=packs,
                decisions=decisions,
                alert_previews=previews,
                traces=[
                    TraceEvent.model_validate_json(row[0])
                    for row in self.store.connection.execute(
                        "SELECT payload_json FROM traces WHERE json_extract(payload_json,'$.batch_id')=? ORDER BY id",
                        (run,),
                    )
                ],
                elapsed_seconds=time.perf_counter() - started,
                final_state=final,
            )
            with self.journal.db:
                self.journal.db.execute(
                    "UPDATE run_snapshots SET report_json=? WHERE run_id=?",
                    (report.model_dump_json(), run),
                )
            if monitor_context is not None:
                from .monitoring import finish_round, progress
                finish_round(self.journal, run)
                progress(self.journal, run, stage='completed', completed=len(clean), total=len(clean))
            return report
        except BaseException as exc:
            if monitor_context is not None:
                with self.journal.db:
                    self.journal.db.execute("UPDATE monitor_rounds SET state='failed',error=? WHERE run_id=?", (str(exc), run))
            if isinstance(exc, asyncio.CancelledError):
                with self.journal.lock, self.journal.db:
                    self.journal.db.execute(
                        "UPDATE run_snapshots SET recovery_status='cancelled' WHERE run_id=?",
                        (run,),
                    )
            self.fsm.fail(run, str(exc))
            raise

    async def resume_async(self, batch_id):
        row = self.journal.db.execute(
            "SELECT * FROM run_snapshots WHERE run_id=?", (batch_id,)
        ).fetchone()
        if not row:
            raise RuntimeError(
                "blocked_version: no immutable v2 checkpoint for legacy run"
            )
        config = json.loads(row["config_json"])
        if config.get('monitor_context'):
            with self.journal.db:
                self.journal.db.execute("UPDATE monitor_rounds SET state='running',error='' WHERE run_id=?", (batch_id,))
        return await self.run_async(
            [RawItem.model_validate(x) for x in json.loads(row["input_json"])],
            ProductConfig.model_validate(config["product_config"]),
            batch_id=batch_id,
            monitor_context=config.get('monitor_context'),
        )

    async def recover(self):
        self.journal.recover_interrupted()
        from .monitoring import finish_round, run_round
        # Crash after saving the report but before committing inbox completion.
        for row in self.journal.db.execute(
            "SELECT m.run_id FROM monitor_rounds m JOIN run_snapshots r ON m.run_id=r.run_id "
            "WHERE m.state NOT IN ('completed','cancelled') AND r.report_json IS NOT NULL").fetchall():
            finish_round(self.journal, row['run_id'])
        rows = self.journal.db.execute(
            "SELECT run_id FROM run_snapshots WHERE report_json IS NULL AND recovery_status NOT IN ('cancelled','permanent_failure','blocked_version') ORDER BY created_at"
        ).fetchall()
        for row in rows:
            state = self.store.get_run_state(row["run_id"])
            if state in {RunState.WAITING_REVIEW, RunState.COMPLETED}:
                continue
            attempts = (
                self.journal.db.execute(
                    "SELECT MAX(attempt) FROM work_units WHERE run_id=?",
                    (row["run_id"],),
                ).fetchone()[0]
                or 0
            )
            if attempts >= 3:
                with self.journal.db:
                    self.journal.db.execute(
                        "UPDATE run_snapshots SET recovery_status='permanent_failure' WHERE run_id=?",
                        (row["run_id"],),
                    )
                continue
            try:
                await self.resume_async(row["run_id"])
            except Exception as exc:
                with self.journal.db:
                    self.journal.db.execute(
                        "UPDATE run_snapshots SET recovery_status=? WHERE run_id=?",
                        (
                            (
                                "blocked_version"
                                if "blocked_version" in str(exc)
                                else "retry_wait"
                            ),
                            row["run_id"],
                        ),
                    )

        # Crash between freezing a cohort and creating its pipeline snapshot.
        for row in self.journal.db.execute(
            "SELECT m.request_json FROM monitor_rounds m LEFT JOIN run_snapshots r ON m.run_id=r.run_id "
            "WHERE m.state NOT IN ('completed','cancelled') AND r.run_id IS NULL").fetchall():
            request = json.loads(row[0])
            try:
                await run_round(self, request['app_id'], request['product'], request['group_size'])
            except Exception:
                import logging
                logging.exception('monitor round recovery failed; frozen inputs retained')

    def record_feedback(self, decision, label, comment=""):
        backup = copy.deepcopy(
            (
                getattr(self.policy, "A", None),
                getattr(self.policy, "b", None),
                self.policy.counts,
            )
        )
        try:
            with self.store._lock, self.store.connection.atomic():
                event = super().record_feedback(decision, label, comment)
                if label in {
                    FeedbackLabel.FALSE_POSITIVE,
                    FeedbackLabel.DUPLICATE,
                    FeedbackLabel.RESOLVED,
                }:
                    self.store.connection.execute(
                        "UPDATE outbox_events SET status='failed',last_error='cancelled by human feedback' WHERE aggregate_id=? AND status IN ('pending','retry_wait','preview')",
                        (decision.decision_id,),
                    )
                return event
        except BaseException:
            if backup[0] is not None:
                self.policy.A, self.policy.b = backup[:2]
            self.policy.counts = backup[2]
            raise
