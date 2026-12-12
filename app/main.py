"""Matchmaking Lobby web API.

Endpoints
---------
POST   /queue               join the matchmaking queue, returns a ticket
GET    /queue/{ticket_id}   ticket status (optional long-poll with ?wait=seconds)
DELETE /queue/{ticket_id}   leave the queue
GET    /                    lobby web page that uses the API above
GET    /health              health of the service and the matchmaking loop
GET    /metrics             Prometheus metrics
"""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field

from . import metrics
from .matchmaker import (
    MATCHED,
    SEARCHING,
    AlreadyQueuedError,
    InvalidStateError,
    Matchmaker,
    Ticket,
    TicketNotFoundError,
)

OWNER_NAME = os.getenv("OWNER_NAME", "unknown")
STUDENT_ID = os.getenv("STUDENT_ID", "unknown")
TICK_INTERVAL = float(os.getenv("TICK_INTERVAL_SECONDS", "0.5"))
STALE_TICK_SECONDS = 5.0
WIDE_GAP_WARNING = 300

LOBBY_PAGE = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

log = logging.getLogger("matchmaker.api")

matchmaker = Matchmaker(
    base_window=int(os.getenv("BASE_SKILL_WINDOW", "100")),
    widen_per_second=float(os.getenv("WINDOW_WIDEN_PER_SECOND", "25")),
    max_window=int(os.getenv("MAX_SKILL_WINDOW", "600")),
    timeout_seconds=float(os.getenv("MATCH_TIMEOUT_SECONDS", "30")),
)
STARTED_AT = time.monotonic()


def process_tick(now: float | None = None) -> None:
    """Run one matchmaking round and record its results in logs and metrics."""
    result = matchmaker.tick(now)
    for match in result.matches:
        a, b = match.player_a, match.player_b
        metrics.MATCHES.labels(match.region).inc()
        metrics.SKILL_GAP.observe(match.skill_gap)
        for ticket in (a, b):
            metrics.QUEUE_WAIT.observe(ticket.waited(ticket.finished_at))
        fields = {
            "event": "match_found",
            "match_id": match.match_id,
            "region": match.region,
            "players": [a.player_id, b.player_id],
            "skill_gap": match.skill_gap,
            "max_wait_seconds": round(max(a.waited(a.finished_at), b.waited(b.finished_at)), 2),
        }
        if match.skill_gap > WIDE_GAP_WARNING:
            log.warning("match created with a wide skill gap", extra={"fields": fields})
        else:
            log.info("match found", extra={"fields": fields})
    for ticket in result.timed_out:
        metrics.TIMEOUTS.labels(ticket.region).inc()
        log.error(
            "matchmaking timeout: no opponent found",
            extra={
                "fields": {
                    "event": "match_timeout",
                    "ticket_id": ticket.id,
                    "player_id": ticket.player_id,
                    "skill": ticket.skill,
                    "region": ticket.region,
                    "waited_seconds": round(ticket.waited(ticket.finished_at), 2),
                }
            },
        )
    update_queue_gauge()


def update_queue_gauge() -> None:
    for region, size in matchmaker.queue_sizes().items():
        metrics.QUEUE_SIZE.labels(region).set(size)


async def matchmaking_loop() -> None:
    while True:
        try:
            process_tick()
        except Exception:
            log.exception("matchmaking tick failed")
        await asyncio.sleep(TICK_INTERVAL)


@asynccontextmanager
async def lifespan(_: FastAPI):
    task = asyncio.create_task(matchmaking_loop())
    log.info(
        f"Matchmaking Lobby started - owner: {OWNER_NAME} ({STUDENT_ID})",
        extra={
            "fields": {
                "event": "startup",
                "owner": OWNER_NAME,
                "student_id": STUDENT_ID,
                "timeout_seconds": matchmaker.timeout_seconds,
                "max_skill_window": matchmaker.max_window,
            }
        },
    )
    yield
    task.cancel()
    log.info("Matchmaking Lobby shutting down", extra={"fields": {"event": "shutdown"}})


app = FastAPI(title="Matchmaking Lobby", version="1.0.0", lifespan=lifespan)


# ----- request metrics and access log ---------------------------------------
@app.middleware("http")
async def observe_requests(request: Request, call_next):
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        elapsed = time.perf_counter() - start
        route = request.scope.get("route")
        route_path = getattr(route, "path", "unmatched")
        if route_path != "/metrics":
            metrics.HTTP_REQUESTS.labels(request.method, route_path, str(status)).inc()
            metrics.HTTP_LATENCY.labels(request.method, route_path).observe(elapsed)
        if route_path not in ("/metrics", "/health"):
            fields = {
                "event": "http_request",
                "method": request.method,
                "path": request.url.path,
                "route": route_path,
                "status": status,
                "duration_ms": round(elapsed * 1000, 1),
            }
            if status >= 500:
                log.error("request failed", extra={"fields": fields})
            else:
                log.info("request completed", extra={"fields": fields})


# ----- error handlers --------------------------------------------------------
def _client_error(status: int, message: str, fields: dict) -> JSONResponse:
    log.warning(message, extra={"fields": fields})
    return JSONResponse(status_code=status, content={"error": message, **fields})


@app.exception_handler(TicketNotFoundError)
async def ticket_not_found(_: Request, exc: TicketNotFoundError):
    return _client_error(404, "unknown ticket", {"event": "ticket_not_found", "ticket_id": exc.ticket_id})


@app.exception_handler(AlreadyQueuedError)
async def already_queued(_: Request, exc: AlreadyQueuedError):
    return _client_error(
        409,
        "player is already in the queue",
        {"event": "duplicate_join", "player_id": exc.player_id, "ticket_id": exc.ticket_id},
    )


@app.exception_handler(InvalidStateError)
async def invalid_state(_: Request, exc: InvalidStateError):
    return _client_error(
        409,
        f"ticket is already {exc.status}",
        {"event": "invalid_ticket_state", "ticket_id": exc.ticket_id, "status": exc.status},
    )


@app.exception_handler(RequestValidationError)
async def validation_failed(request: Request, exc: RequestValidationError):
    problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()]
    return _client_error(
        422,
        "request validation failed",
        {"event": "validation_failed", "path": request.url.path, "problems": problems},
    )


# ----- API -------------------------------------------------------------------
class JoinRequest(BaseModel):
    player_id: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9_-]+$")
    skill: int = Field(ge=0, le=3000, description="Skill rating, 0-3000")
    region: Literal["eu", "na", "asia"] = "eu"


def ticket_view(ticket: Ticket) -> dict:
    view = {
        "ticket_id": ticket.id,
        "player_id": ticket.player_id,
        "skill": ticket.skill,
        "region": ticket.region,
        "status": ticket.status,
        "waited_seconds": round(ticket.waited(matchmaker.clock()), 2),
    }
    if ticket.status == MATCHED and ticket.opponent is not None:
        view["match"] = {
            "match_id": ticket.match_id,
            "opponent_id": ticket.opponent.player_id,
            "opponent_skill": ticket.opponent.skill,
            "skill_gap": abs(ticket.skill - ticket.opponent.skill),
        }
    return view


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def lobby_page():
    return LOBBY_PAGE


@app.post("/queue", status_code=201)
async def join_queue(body: JoinRequest):
    ticket = matchmaker.enqueue(body.player_id, body.skill, body.region)
    update_queue_gauge()
    log.info(
        "player joined the queue",
        extra={
            "fields": {
                "event": "player_queued",
                "ticket_id": ticket.id,
                "player_id": ticket.player_id,
                "skill": ticket.skill,
                "region": ticket.region,
            }
        },
    )
    return ticket_view(ticket)


@app.get("/queue/{ticket_id}")
async def get_ticket(ticket_id: str, wait: float = Query(0, ge=0, le=10)):
    """Return the ticket. With ?wait=N, hold the request up to N seconds until it is matched."""
    ticket = matchmaker.get(ticket_id)
    deadline = time.monotonic() + wait
    while ticket.status == SEARCHING and time.monotonic() < deadline:
        await asyncio.sleep(0.2)
    return ticket_view(ticket)


@app.delete("/queue/{ticket_id}")
async def leave_queue(ticket_id: str):
    ticket = matchmaker.cancel(ticket_id)
    metrics.CANCELLATIONS.inc()
    update_queue_gauge()
    log.info(
        "player left the queue",
        extra={
            "fields": {
                "event": "ticket_cancelled",
                "ticket_id": ticket.id,
                "player_id": ticket.player_id,
                "waited_seconds": round(ticket.waited(ticket.finished_at), 2),
            }
        },
    )
    return ticket_view(ticket)


@app.get("/health")
async def health():
    since_tick = matchmaker.clock() - matchmaker.last_tick
    healthy = since_tick < STALE_TICK_SECONDS
    body = {
        "status": "ok" if healthy else "degraded",
        "service": "matchmaking-lobby",
        "owner": OWNER_NAME,
        "student_id": STUDENT_ID,
        "uptime_seconds": round(time.monotonic() - STARTED_AT, 1),
        "players_searching": sum(matchmaker.queue_sizes().values()),
        "seconds_since_last_tick": round(since_tick, 2),
    }
    if not healthy:
        log.warning("health check degraded: matchmaking loop is stalled", extra={"fields": body})
    return JSONResponse(status_code=200 if healthy else 503, content=body)


@app.get("/metrics")
async def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
