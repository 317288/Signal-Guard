"""Feishu alert cards with preview, idempotency and retry persistence."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any
from uuid import uuid4

from .config import Settings
from .memory import MemoryStore
from .models import AlertDecision, EvidencePack, OutboxEvent, Severity


def build_feishu_card(decision: AlertDecision, pack: EvidencePack) -> dict[str, Any]:
    evidence_lines = [
        f"- `{item.id}` {item.text[:160]}" for item in pack.raw_evidence[:5]
    ]
    color = "red" if decision.severity == Severity.P0 else "orange"
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": color,
                "title": {
                    "tag": "plain_text",
                    "content": f"[{decision.severity.value}] {decision.product} 舆情告警",
                },
            },
            "elements": [
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": (
                            f"**问题**：{pack.candidate.summary}\n"
                            f"**出现次数**：{pack.candidate.occurrence_count}\n"
                            f"**判断**：{decision.reason}\n"
                            f"**建议**：{decision.suggested_action}"
                        ),
                    },
                },
                {
                    "tag": "div",
                    "text": {
                        "tag": "lark_md",
                        "content": "**证据**\n" + "\n".join(evidence_lines),
                    },
                },
            ],
        },
    }


class FeishuNotifier:
    def __init__(self, settings: Settings, store: MemoryStore):
        self.settings = settings
        self.store = store

    def notify(
        self, decision: AlertDecision, pack: EvidencePack
    ) -> tuple[str, dict[str, Any]]:
        """Compatibility wrapper: enqueue durably, then dispatch due events."""
        status, payload = self.enqueue(decision, pack)
        if status == "pending":
            results = self.dispatch_pending(limit=10)
            status = results.get(decision.decision_id, status)
        return status, payload

    def enqueue(
        self, decision: AlertDecision, pack: EvidencePack
    ) -> tuple[str, dict[str, Any]]:
        payload = build_feishu_card(decision, pack)
        if not decision.should_alert or decision.severity not in {
            Severity.P0,
            Severity.P1,
        }:
            self.store.upsert_alert(
                decision, payload, status="not_required", attempts=0
            )
            return "not_required", payload
        if not self.settings.allow_real_alerts or not self.settings.feishu_webhook:
            self.store.upsert_alert(decision, payload, status="preview", attempts=0)
            self.store.enqueue_outbox(
                OutboxEvent(
                    event_id=f"outbox-{uuid4().hex[:16]}",
                    event_type="feishu_alert",
                    aggregate_id=decision.decision_id,
                    idempotency_key=f"feishu:{decision.fingerprint}",
                    payload={
                        "card": payload,
                        "decision": decision.model_dump(mode="json"),
                    },
                    status="preview",
                )
            )
            return "preview", payload

        self.store.enqueue_outbox(
            OutboxEvent(
                event_id=f"outbox-{uuid4().hex[:16]}",
                event_type="feishu_alert",
                aggregate_id=decision.decision_id,
                idempotency_key=f"feishu:{decision.fingerprint}",
                payload={"card": payload, "decision": decision.model_dump(mode="json")},
                status="pending",
            )
        )
        self.store.upsert_alert(decision, payload, status="pending", attempts=0)
        return "pending", payload

    def dispatch_pending(self, limit: int = 100) -> dict[str, str]:
        results: dict[str, str] = {}
        if not self.settings.allow_real_alerts or not self.settings.feishu_webhook:
            return results
        for event in self.store.list_outbox(limit=limit):
            decision = AlertDecision.model_validate(event.payload["decision"])
            payload = event.payload["card"]
            status = self._send_event(event, decision, payload)
            results[decision.decision_id] = status
        return results

    def _send_event(
        self, event: OutboxEvent, decision: AlertDecision, payload: dict[str, Any]
    ) -> str:
        with self.store._lock:
            changed = self.store.connection.execute(
                "UPDATE outbox_events SET status='processing' WHERE event_id=? AND status IN ('pending','retry_wait')",
                (event.event_id,),
            ).rowcount
            self.store.connection.commit()
        if not changed:
            return "not_claimed"
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error = ""
        for attempt in range(event.attempts + 1, 4):
            try:
                request = urllib.request.Request(
                    self.settings.feishu_webhook,
                    data=encoded,
                    method="POST",
                    headers={"Content-Type": "application/json; charset=utf-8"},
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    response_text = response.read().decode("utf-8", errors="replace")
                if response.status // 100 != 2:
                    raise RuntimeError(f"HTTP {response.status}: {response_text}")
                try:
                    response_payload = json.loads(response_text)
                    if not isinstance(response_payload, dict) or not any(
                        key in response_payload for key in ("code", "StatusCode")
                    ):
                        raise ValueError("missing acknowledgement status")
                except (ValueError, TypeError):
                    # HTTP success with an unreadable ACK may have delivered the
                    # card. Do not blindly resend or strand a processing claim.
                    error = "unverifiable Feishu acknowledgement; delivery unknown"
                    self.store.update_outbox(event.event_id, status="unknown_delivery", attempts=attempt, last_error=error)
                    self.store.upsert_alert(decision, payload, status="unknown_delivery", attempts=attempt, last_error=error)
                    return "unknown_delivery"
                if (
                    response_payload.get("code", response_payload.get("StatusCode", 0))
                    != 0
                ):
                    raise RuntimeError("Feishu rejected card: " + response_text[:200])
                self.store.upsert_alert(
                    decision, payload, status="sent", attempts=attempt
                )
                self.store.update_outbox(
                    event.event_id, status="sent", attempts=attempt
                )
                from .models import IncidentState

                batch = self.store.incident_batch(decision.candidate_id)
                if (
                    batch
                    and self.store.get_incident_state(decision.candidate_id)
                    == IncidentState.ALERT_PENDING
                ):
                    self.store.set_incident_state(
                        decision.candidate_id,
                        batch,
                        IncidentState.ALERTED,
                        "outbox delivery confirmed",
                    )
                return "sent"
            except (OSError, urllib.error.URLError, RuntimeError) as exc:
                last_error = str(exc)
                if isinstance(exc, OSError) and not isinstance(
                    exc, urllib.error.HTTPError
                ):
                    self.store.update_outbox(
                        event.event_id,
                        status="unknown_delivery",
                        attempts=attempt,
                        last_error=last_error,
                    )
                    self.store.upsert_alert(
                        decision,
                        payload,
                        status="unknown_delivery",
                        attempts=attempt,
                        last_error=last_error,
                    )
                    return "unknown_delivery"
                self.store.upsert_alert(
                    decision,
                    payload,
                    status="pending_retry",
                    attempts=attempt,
                    last_error=last_error,
                )
                self.store.update_outbox(
                    event.event_id,
                    status="retry_wait" if attempt < 3 else "failed",
                    attempts=attempt,
                    last_error=last_error,
                )
                if attempt < 3:
                    time.sleep(0.5 * (2 ** (attempt - 1)))
        return f"pending_retry: {last_error}"
