# Matchmaking Lobby

A small game-backend service that pairs players of similar skill into 1v1 matches,
packaged with Docker, built and tested by GitHub Actions, and observed with
Prometheus, Grafana and Loki.

[![CI/CD](https://github.com/adamnaser22/matchmaking-lobby/actions/workflows/ci.yml/badge.svg)](https://github.com/adamnaser22/matchmaking-lobby/actions/workflows/ci.yml)

ESOF401 Software Deployment and Maintenance, final assignment (group submission).

## Team

| Member | Student ID | Role | Responsible for |
|--------|------------|------|-----------------|
| Adam Basim Jamal Naser | 20222022729 | Application and CI/CD | Matchmaking service (`app/`), tests (`tests/`), lobby page, GitHub Actions pipeline and container registry (`.github/workflows/`), repository and README |
| Seif Amjed Ali Hamdan | 20222022595 | Packaging and observability | `Dockerfile`, `docker-compose.yml`, Prometheus and alert rules, Grafana dashboard, Loki and Alloy log pipeline (`monitoring/`), traffic and verification scripts (`scripts/`) |

Shared: architecture diagram, end-to-end testing, evidence screenshots and the report.

## How matchmaking works

1. A player joins the queue for a region (`eu`, `na`, `asia`) with a skill rating (0–3000) and gets a ticket.
2. Twice a second the matchmaker sorts each region's queue by skill and pairs neighbours whose
   skill gap fits inside both players' **search window**.
3. The window starts at ±100 and widens by 25 per second of waiting, capped at ±600.
4. A ticket that waits longer than the timeout (20s in Docker, 30s by default) is dropped as `timed_out`
   and an **error** is logged.

## API

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/` | Lobby web page: join the queue from the browser and watch for a match |
| `POST` | `/queue` | Join the queue. Body: `{"player_id": "alice", "skill": 1500, "region": "eu"}` → `201` + ticket |
| `GET` | `/queue/{ticket_id}?wait=5` | Ticket status (`searching`, `matched`, `cancelled`, `timed_out`). `wait` long-polls up to 10s until a match is found |
| `DELETE` | `/queue/{ticket_id}` | Leave the queue |
| `GET` | `/health` | Service health, `503` if the matchmaking loop has stalled |
| `GET` | `/metrics` | Prometheus metrics |

Lobby page: <http://localhost:8000> · Interactive API docs: <http://localhost:8000/docs>

Errors are expected and logged as warnings: unknown ticket `404`, joining twice `409`,
cancelling a finished ticket `409`, invalid input `422`.

```bash
curl -X POST localhost:8000/queue -H 'Content-Type: application/json' \
     -d '{"player_id":"alice","skill":1500,"region":"eu"}'
curl -X POST localhost:8000/queue -H 'Content-Type: application/json' \
     -d '{"player_id":"bob","skill":1550,"region":"eu"}'
curl "localhost:8000/queue/<alice's ticket_id>?wait=5"
```

## Tools

| Phase | Tool | Files |
|-------|------|-------|
| Packaging | Docker + Docker Compose | `Dockerfile`, `docker-compose.yml` |
| Deployment (CI/CD) | GitHub Actions → GitHub Container Registry | `.github/workflows/ci.yml` |
| Monitoring | Prometheus + Grafana (dashboard + alert rules) | `monitoring/prometheus/`, `monitoring/grafana/` |
| Logging (bonus) | Grafana Loki, collected by Grafana Alloy | `monitoring/loki/`, `monitoring/alloy/` |

![Architecture diagram](docs/architecture.png)

More detail: [docs/architecture.md](docs/architecture.md).

## Run it

### Option A: GitHub Codespaces (recommended for laptops with less than 8 GB RAM)

1. On GitHub: **Code → Codespaces → Create codespace on main**. The dev container
   (`.devcontainer/devcontainer.json`) installs Docker and Python automatically.
2. In the Codespace terminal:

   ```bash
   cp .env.example .env        # put your name and student ID in .env
   docker compose up -d --build
   python scripts/generate_traffic.py --duration 120
   python scripts/verify_stack.py
   ```

3. Open the **Ports** tab and click the globe icon next to port 3000 (Grafana), 9090 (Prometheus) or 8000 (API).

### Option B: Local machine with Docker

Requirements: Docker with Compose v2, about 1.5 GB of free RAM, Python 3 for the scripts.

```bash
cp .env.example .env
docker compose up -d --build
python scripts/generate_traffic.py --duration 120
python scripts/verify_stack.py
```

| Service | URL | Login |
|---------|-----|-------|
| Lobby page / API docs | <http://localhost:8000> · <http://localhost:8000/docs> | – |
| Grafana | <http://localhost:3000> | anonymous view, or the admin user from `.env` |
| Prometheus | <http://localhost:9090> (alerts: `/alerts`) | – |
| Loki API | <http://localhost:3100/ready> | – |
| Alloy UI | <http://localhost:12345> | – |

Stop everything with `docker compose down` (add `-v` to delete the stored data).

### Run without Docker (development)

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -v
python -m app                                         # http://localhost:8000
```

## What to look at

- **Grafana → Dashboards → Matchmaking Lobby**: players searching, matches per minute,
  timeouts, 4xx ratio, request rate, p50/p95 response time, queue size per region,
  queue wait time, and a live log panel. Use the **Level** and **Search** variables at the
  top to filter the logs.
- **Grafana → Explore → Loki**, useful queries:

  ```logql
  {service="matchmaker"}                                     # all logs
  {service="matchmaker", level="error"}                      # only errors
  {service="matchmaker", level="warning"} |= "duplicate"     # text search
  {service="matchmaker"} | json | event="match_found" | skill_gap > 200
  sum by (level) (count_over_time({service="matchmaker"}[1m]))
  ```

- **Prometheus → Alerts**: `MatchmakerDown`, `MatchmakingTimeouts`, `HighClientErrorRate`, `SlowMatchmaking`.
  The traffic generator's lone 2990-rated "smurf" player keeps timing out, which fires `MatchmakingTimeouts`.

## CI/CD pipeline

`.github/workflows/ci.yml` runs on every push and pull request:

1. **Build**: install dependencies, `pip check`, lint with ruff, compile the sources.
2. **Test**: `pytest` (unit tests for the matching rules and API tests), JUnit report uploaded as an artifact.
3. **Package**: build the Docker image; on `main` push it to `ghcr.io/<owner>/<repo>` tagged `latest` and the commit SHA.
4. **Deploy and verify**: start the whole compose stack on the runner, generate traffic, and run
   `scripts/verify_stack.py` to check that metrics, logs and the dashboard all have data.

No secrets are stored in the repository: the registry login uses the built-in `GITHUB_TOKEN`
and the Grafana admin password comes from `.env`, which is ignored by git.

## Logs

The app writes one JSON object per line:

```json
{"timestamp": "2026-12-13T10:15:02.418+00:00", "level": "info", "logger": "matchmaker.api",
 "message": "match found", "service": "matchmaker", "event": "match_found",
 "match_id": "m-3f9c1a2b7d", "region": "eu", "players": ["player-004", "player-011"],
 "skill_gap": 37, "max_wait_seconds": 1.52}
```

| Level | Examples |
|-------|----------|
| info | service started (with owner name and student ID), player joined, match found, request completed |
| warning | unknown ticket, duplicate join, invalid input, match with a skill gap above 300, health degraded |
| error | matchmaking timeout, unhandled exception, matchmaking loop failure |

## Configuration

| Variable | Default | Meaning |
|----------|---------|---------|
| `OWNER_NAME`, `STUDENT_ID` | team names / IDs in compose, `unknown` otherwise | Shown in the startup log, `/health` and the lobby page |
| `MATCH_TIMEOUT_SECONDS` | `30` (`20` in compose) | Time before a ticket times out |
| `BASE_SKILL_WINDOW` | `100` | Starting skill window |
| `WINDOW_WIDEN_PER_SECOND` | `25` | Window growth per second of waiting |
| `MAX_SKILL_WINDOW` | `600` | Largest allowed skill gap |
| `TICK_INTERVAL_SECONDS` | `0.5` | How often matchmaking runs |
| `LOG_LEVEL` | `INFO` | Minimum log level |

## Project structure

```
app/
  main.py            API routes, request metrics, error handlers, matchmaking loop
  matchmaker.py      matching rules (no web code, easy to test)
  metrics.py         Prometheus metric definitions
  logging_config.py  JSON log formatter
  static/index.html  lobby web page (plain HTML + JavaScript, calls the API)
tests/               pytest tests
scripts/
  generate_traffic.py  simulated players + deliberate errors
  verify_stack.py      end-to-end check of metrics, logs and dashboard
monitoring/
  prometheus/        prometheus.yml, alert_rules.yml
  grafana/           data sources, dashboard provider, dashboard JSON
  loki/              loki-config.yml
  alloy/             config.alloy (log collection)
.github/workflows/   ci.yml
.devcontainer/       GitHub Codespaces setup
```
