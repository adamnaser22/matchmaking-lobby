"""Take evidence screenshots of the running stack with a headless browser.

Used by .github/workflows/evidence.yml after the stack has been started and
traffic generated. Needs: pip install playwright && playwright install chromium

    python scripts/capture_evidence.py --out evidence --ci-run-url <url>
"""

import argparse
import html
import json
import time
import urllib.parse
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

TEAM = "Adam Basim Jamal Naser (20222022729) & Seif Amjed Ali Hamdan (20222022595)"
APP = "http://localhost:8000"
GRAFANA = "http://localhost:3000"
PROMETHEUS = "http://localhost:9090"


def explore_url(expr, minutes=15):
    panes = {
        "ev": {
            "datasource": "loki",
            "queries": [
                {
                    "refId": "A",
                    "expr": expr,
                    "queryType": "range",
                    "editorMode": "code",
                    "datasource": {"type": "loki", "uid": "loki"},
                }
            ],
            "range": {"from": f"now-{minutes}m", "to": "now"},
        }
    }
    return f"{GRAFANA}/explore?schemaVersion=1&orgId=1&panes=" + urllib.parse.quote(json.dumps(panes))


def text_card(page, out, name, title, text_file):
    """Render a command's text output as a terminal-style image."""
    body = Path(text_file).read_text(encoding="utf-8", errors="replace")
    page.set_content(
        f"""<html><body style="margin:0;background:#0d1117;color:#c9d1d9;font:14px/1.45 Consolas,monospace">
        <div style="padding:10px 16px;background:#161b22;color:#8b949e;border-bottom:1px solid #30363d">
        {html.escape(title)} &mdash; {html.escape(TEAM)}</div>
        <pre style="margin:0;padding:16px;white-space:pre-wrap">{html.escape(body)}</pre></body></html>"""
    )
    shot(page, out, name, full_page=True)


def shot(page, out, name, full_page=False, wait=0.0):
    if wait:
        time.sleep(wait)
    path = Path(out) / f"{name}.png"
    page.screenshot(path=str(path), full_page=full_page)
    print("saved", path)


def lobby_match(page, out):
    """Adam and Seif join through the lobby page/API with similar, rare skill so they meet each other."""
    page.goto(APP + "/")
    page.fill("#player", "adam-naser")
    page.select_option("#region", "eu")
    page.eval_on_selector("#skill", "el => { el.value = 2700; el.dispatchEvent(new Event('input')); }")
    page.click("#go")
    page.request.post(APP + "/queue", data={"player_id": "seif-hamdan", "skill": 2720, "region": "eu"})
    page.wait_for_selector(".pill.matched", timeout=30000)
    shot(page, out, "01-lobby-match", wait=2.5)


def grafana(page, out):
    # Log in through the API so Explore is available (anonymous users are viewers only).
    page.request.post(GRAFANA + "/login", data={"user": "admin", "password": "admin"})

    page.set_viewport_size({"width": 1600, "height": 1500})
    page.goto(f"{GRAFANA}/d/matchmaking-lobby/matchmaking-lobby?orgId=1&from=now-15m&to=now")
    page.wait_for_load_state("networkidle")
    shot(page, out, "02-grafana-dashboard", full_page=True, wait=8)

    page.goto(f"{GRAFANA}/d/matchmaking-lobby/matchmaking-lobby?orgId=1&from=now-15m&to=now&var-level=error")
    page.wait_for_load_state("networkidle")
    page.mouse.wheel(0, 2000)
    shot(page, out, "03-grafana-dashboard-errors-only", full_page=True, wait=8)

    page.set_viewport_size({"width": 1600, "height": 1100})
    queries = [
        ("04-loki-filter-level-error", '{service="matchmaker", level="error"}'),
        ("05-loki-filter-level-warning", '{service="matchmaker", level="warning"}'),
        ("06-loki-search-duplicate", '{service="matchmaker"} |= "duplicate"'),
        ("07-loki-startup-with-team-names", '{service="matchmaker"} | json | event="startup"'),
        ("08-loki-log-volume-by-level", 'sum by (level) (count_over_time({service="matchmaker"}[1m]))'),
        ("09-loki-wide-skill-gap-matches", '{service="matchmaker"} | json | event="match_found" | skill_gap > 100'),
    ]
    for name, expr in queries:
        page.goto(explore_url(expr))
        page.wait_for_load_state("networkidle")
        shot(page, out, name, wait=6)


def prometheus(page, out):
    # The Prometheus UI keeps polling, so wait for content instead of "networkidle".
    page.set_viewport_size({"width": 1600, "height": 1100})
    page.goto(PROMETHEUS + "/targets", wait_until="domcontentloaded")
    page.get_by_text("matchmaker", exact=False).first.wait_for(timeout=20000)
    shot(page, out, "10-prometheus-targets", wait=3)

    page.goto(PROMETHEUS + "/alerts", wait_until="domcontentloaded")
    page.get_by_text("MatchmakingTimeouts", exact=False).first.wait_for(timeout=20000)
    time.sleep(2)
    # Expand the firing rule so its labels and value are visible.
    try:
        page.get_by_text("MatchmakingTimeouts", exact=False).first.click(timeout=3000)
    except PlaywrightError as exc:
        print("could not expand the alert rule:", exc)
    shot(page, out, "11-prometheus-alerts", full_page=True, wait=2)

    expr = 'sum by (route, status) (rate(mm_http_requests_total[1m]))'
    page.goto(f"{PROMETHEUS}/query?g0.expr={urllib.parse.quote(expr)}&g0.tab=graph&g0.range_input=15m",
              wait_until="domcontentloaded")
    time.sleep(6)
    shot(page, out, "12-prometheus-query-request-rate")


def github(page, out, ci_run_url):
    page.set_viewport_size({"width": 1600, "height": 1000})
    page.goto(ci_run_url)
    page.wait_for_load_state("networkidle")
    shot(page, out, "13-github-actions-pipeline-run", wait=3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="evidence")
    parser.add_argument("--ci-run-url", default="")
    args = parser.parse_args()
    Path(args.out).mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1)
        page = context.new_page()
        steps = [
            ("lobby", lambda: lobby_match(page, args.out)),
            ("grafana", lambda: grafana(page, args.out)),
            ("prometheus", lambda: prometheus(page, args.out)),
        ]
        if args.ci_run_url:
            steps.append(("github", lambda: github(page, args.out, args.ci_run_url)))
        for name, step in steps:
            try:
                step()
            except PlaywrightError as exc:  # keep going so one failure does not lose the other screenshots
                print(f"step {name} failed: {exc}")

        cards = [
            ("14-docker-compose-ps", "docker compose ps", "compose-ps.txt"),
            ("15-docker-stats-memory", "docker stats --no-stream", "docker-stats.txt"),
            ("16-verify-stack", "python scripts/verify_stack.py", "verify.txt"),
            ("17-traffic-generator", "python scripts/generate_traffic.py", "traffic.txt"),
        ]
        page.set_viewport_size({"width": 1400, "height": 600})
        for name, title, file in cards:
            source = Path(args.out) / file
            if source.exists():
                text_card(page, args.out, name, title, source)
        browser.close()


if __name__ == "__main__":
    main()
