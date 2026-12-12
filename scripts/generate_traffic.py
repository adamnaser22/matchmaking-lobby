"""Simulate players using the Matchmaking Lobby so the dashboards have data.

Uses only the Python standard library, so it runs anywhere:

    python scripts/generate_traffic.py --duration 120

Each simulated player joins the queue, long-polls until matched, then plays
"a match" and queues again. Some players cancel, and a few requests are
deliberately wrong so warnings/errors appear in the logs:
  - unknown ticket            -> 404
  - joining twice             -> 409
  - invalid skill rating      -> 422
  - cancelling a finished one -> 409
  - a lone very high-skill "smurf" in Asia -> matchmaking timeout (error log)
"""

import argparse
import json
import random
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

REGIONS = ["eu", "eu", "eu", "na", "na", "asia"]  # EU is the busiest region
stats = Counter()
stats_lock = threading.Lock()


def call(base, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            status, payload = resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        status, payload = err.code, {}
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        status, payload = 0, {}
    with stats_lock:
        stats[status] += 1
    return status, payload


def player(base, name, stop_at, rng):
    skill = max(0, min(3000, int(rng.gauss(1500, 350))))
    region = rng.choice(REGIONS)
    while time.time() < stop_at:
        status, ticket = call(base, "POST", "/queue", {"player_id": name, "skill": skill, "region": region})
        if status != 201:
            time.sleep(1)
            continue
        ticket_id = ticket["ticket_id"]

        if rng.random() < 0.08:  # impatient player
            time.sleep(rng.uniform(0.05, 0.4))
            call(base, "DELETE", f"/queue/{ticket_id}")
            continue

        state = "searching"
        while state == "searching" and time.time() < stop_at:
            status, ticket = call(base, "GET", f"/queue/{ticket_id}?wait=5")
            state = ticket.get("status", "error") if status == 200 else "error"

        if state == "matched" and rng.random() < 0.05:
            call(base, "DELETE", f"/queue/{ticket_id}")  # too late, already matched -> 409
        time.sleep(rng.uniform(1, 4))  # "play" the match, then queue again


def troublemaker(base, stop_at, rng):
    """Sends a few bad requests so warnings show up in the logs."""
    while time.time() < stop_at:
        choice = rng.random()
        if choice < 0.35:
            call(base, "GET", f"/queue/{rng.getrandbits(48):012x}")
        elif choice < 0.65:
            call(base, "POST", "/queue", {"player_id": "cheater", "skill": rng.choice([-50, 9999]), "region": "eu"})
        else:
            name = f"double-{rng.randint(1, 999)}"
            status, ticket = call(base, "POST", "/queue", {"player_id": name, "skill": 1500, "region": "na"})
            call(base, "POST", "/queue", {"player_id": name, "skill": 1500, "region": "na"})
            if status == 201:
                call(base, "DELETE", f"/queue/{ticket['ticket_id']}")
        time.sleep(rng.uniform(1, 3))


def smurf(base, stop_at):
    """A lone 2990-rated player in Asia: nobody is close enough, so the ticket times out."""
    n = 0
    while time.time() < stop_at:
        n += 1
        status, ticket = call(base, "POST", "/queue", {"player_id": f"smurf-{n}", "skill": 2990, "region": "asia"})
        if status == 201:
            state = "searching"
            while state == "searching" and time.time() < stop_at:
                _, ticket = call(base, "GET", f"/queue/{ticket['ticket_id']}?wait=10")
                state = ticket.get("status", "error")
        time.sleep(5)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--duration", type=int, default=120, help="seconds to run")
    parser.add_argument("--players", type=int, default=16, help="simulated players")
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    stop_at = time.time() + args.duration
    threads = [
        threading.Thread(target=player, args=(args.base_url, f"player-{i:03d}", stop_at, random.Random(rng.random())))
        for i in range(args.players)
    ]
    threads.append(threading.Thread(target=troublemaker, args=(args.base_url, stop_at, random.Random(rng.random()))))
    threads.append(threading.Thread(target=smurf, args=(args.base_url, stop_at)))

    print(f"Sending traffic to {args.base_url} for {args.duration}s with {args.players} players...")
    for t in threads:
        t.daemon = True
        t.start()
    while time.time() < stop_at:
        time.sleep(10)
        with stats_lock:
            print("  responses so far:", dict(sorted(stats.items())))
    for t in threads:
        t.join(timeout=15)
    print("Done. Final status-code counts:", dict(sorted(stats.items())))
    if stats.get(0):
        print(f"WARNING: {stats[0]} requests could not reach the service.")


if __name__ == "__main__":
    main()
