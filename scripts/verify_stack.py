"""Check that the running stack is wired together end to end.

    python scripts/verify_stack.py

Checks:
  1. the app is healthy
  2. Prometheus scrapes the app and has request metrics
  3. Loki has received the app's logs, including warnings and errors
  4. Grafana is up and the dashboard was provisioned
Exits with code 1 if any check fails (used by the CI pipeline).
"""

import argparse
import json
import sys
import urllib.parse
import urllib.request


def get_json(url):
    with urllib.request.urlopen(url, timeout=10) as resp:
        return json.loads(resp.read())


def prom_value(prom, query):
    data = get_json(f"{prom}/api/v1/query?" + urllib.parse.urlencode({"query": query}))
    result = data["data"]["result"]
    return float(result[0]["value"][1]) if result else 0.0


def loki_count(loki, selector, minutes=15):
    query = f"sum(count_over_time({selector}[{minutes}m]))"
    data = get_json(f"{loki}/loki/api/v1/query?" + urllib.parse.urlencode({"query": query}))
    result = data["data"]["result"]
    return int(float(result[0]["value"][1])) if result else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", default="http://localhost:8000")
    parser.add_argument("--prometheus", default="http://localhost:9090")
    parser.add_argument("--loki", default="http://localhost:3100")
    parser.add_argument("--grafana", default="http://localhost:3000")
    args = parser.parse_args()

    failures = []

    def check(name, ok, detail):
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")
        if not ok:
            failures.append(name)

    health = get_json(f"{args.app}/health")
    check("app health", health.get("status") == "ok", health)

    targets = get_json(f"{args.prometheus}/api/v1/targets")["data"]["activeTargets"]
    app_target = [t for t in targets if t["labels"].get("job") == "matchmaker"]
    check("prometheus scrapes app", bool(app_target) and app_target[0]["health"] == "up",
          app_target[0]["health"] if app_target else "no target")
    requests = prom_value(args.prometheus, "sum(mm_http_requests_total)")
    check("request metrics recorded", requests > 0, f"{requests:.0f} requests")
    matches = prom_value(args.prometheus, "sum(mm_matches_total)")
    check("matches recorded", matches > 0, f"{matches:.0f} matches")
    alerts = get_json(f"{args.prometheus}/api/v1/alerts")["data"]["alerts"]
    print(f"[INFO] alerts pending/firing: {[(a['labels']['alertname'], a['state']) for a in alerts] or 'none'}")

    for level in ("info", "warning", "error"):
        n = loki_count(args.loki, f'{{service="matchmaker", level="{level}"}}')
        check(f"loki has {level} logs", n > 0, f"{n} lines in the last 15 minutes")

    grafana = get_json(f"{args.grafana}/api/health")
    check("grafana healthy", grafana.get("database") == "ok", grafana)
    dashboard = get_json(f"{args.grafana}/api/dashboards/uid/matchmaking-lobby")
    check("dashboard provisioned", "dashboard" in dashboard, dashboard.get("dashboard", {}).get("title"))

    if failures:
        print(f"\n{len(failures)} check(s) failed: {failures}")
        sys.exit(1)
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
