"""Independent FastAPI HTTP mock node for product incident tickets."""

from __future__ import annotations

import threading
from uuid import uuid4

from fastapi import FastAPI, HTTPException

from .models import TicketRequest, TicketResponse


def build_app() -> FastAPI:
    app = FastAPI(title="Product Ticket Agent", version="1.0.0")
    tickets: dict[str, TicketResponse] = {}
    lock = threading.Lock()

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/agent-card.json")
    async def agent_card() -> dict:
        return {
            "name": "Product Ticket Agent",
            "description": "Creates a mock product incident ticket from AlertDecision JSON.",
            "url": "http://127.0.0.1:9999",
            "protocol": "signalguard-http-mock/1.0",
            "capabilities": {"streaming": False},
            "skills": [{
                "id": "create_product_incident_ticket",
                "name": "Create product incident ticket",
                "inputSchema": "TicketRequest",
                "outputSchema": "TicketResponse",
            }],
            "note": "A2A-inspired teaching mock; not an A2A conformance claim.",
        }

    @app.post("/tickets", response_model=TicketResponse)
    async def create_ticket(request: TicketRequest) -> TicketResponse:
        if not request.decision.evidence_ids:
            return TicketResponse(ticket_id="", status="rejected")
        response = TicketResponse(
            ticket_id=f"TICKET-{uuid4().hex[:10].upper()}", status="created"
        )
        with lock:
            tickets[response.ticket_id] = response
        return response

    @app.get("/tickets/{ticket_id}", response_model=TicketResponse)
    async def get_ticket(ticket_id: str) -> TicketResponse:
        with lock:
            response = tickets.get(ticket_id)
        if response is None:
            raise HTTPException(status_code=404, detail="ticket not found")
        return response

    return app


app = build_app()


def main() -> None:
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=9999)


if __name__ == "__main__":
    main()
