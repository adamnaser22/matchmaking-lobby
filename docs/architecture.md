# Architecture

![Architecture diagram](architecture.png)

The same diagram as text (rendered by GitHub):

```mermaid
flowchart LR
    dev([Developer]) -- git push --> gh[(GitHub repository)]
    gh -- triggers --> ci

    subgraph ci [GitHub Actions pipeline]
        direction LR
        b[1. Build<br/>lint + compile] --> t[2. Test<br/>pytest] --> p[3. Package<br/>docker build] --> d[4. Deploy + verify<br/>docker compose up]
    end
    p -- push image --> ghcr[(GitHub Container<br/>Registry)]

    subgraph stack [docker compose stack]
        direction LR
        players([Players /<br/>traffic generator]) -- HTTP --> app[Matchmaker API<br/>FastAPI :8000]
        prom[Prometheus :9090<br/>+ alert rules] -- scrape /metrics every 5s --> app
        app -- JSON logs on stdout --> docker[(Docker<br/>log files)]
        alloy[Grafana Alloy] -- read via docker.sock --> docker
        alloy -- push logs --> loki[Loki :3100]
        graf[Grafana :3000<br/>dashboard] -- PromQL --> prom
        graf -- LogQL --> loki
    end

    d -. runs .-> stack
    user([Viewer]) --> graf
```

| Flow | From → To | How |
|------|-----------|-----|
| Code | Developer → GitHub → Actions | `git push` triggers `.github/workflows/ci.yml` |
| Image | Actions → GHCR | `docker/build-push-action` pushes `ghcr.io/<owner>/<repo>` on `main` |
| Metrics | App → Prometheus → Grafana | Prometheus **pulls** `/metrics` every 5s; Grafana queries with PromQL |
| Alerts | Prometheus | `alert_rules.yml` evaluated every 5s, visible at `:9090/alerts` |
| Logs | App → Docker → Alloy → Loki → Grafana | App writes JSON to stdout; Alloy tails it through the Docker API, extracts `level`, **pushes** to Loki; Grafana queries with LogQL |
