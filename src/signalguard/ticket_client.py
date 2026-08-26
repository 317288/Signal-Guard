"""Small typed HTTP client for the independent ticket mock node."""

from __future__ import annotations

import httpx

from .models import AlertDecision, TicketRequest, TicketResponse


def create_ticket(
    decision: AlertDecision,
    base_url: str = "http://127.0.0.1:9999",
    *,
    trace_id: str = "streamlit",
) -> TicketResponse:
    request = TicketRequest(trace_id=trace_id, decision=decision)
    response = httpx.post(
        base_url.rstrip("/") + "/tickets",
        json=request.model_dump(mode="json"),
        timeout=10,
    )
    response.raise_for_status()
    return TicketResponse.model_validate(response.json())
