import pytest
from fastapi.testclient import TestClient

from app import main


@pytest.fixture
def client():
    main.matchmaker.reset()
    # No "with" block: the background matchmaking loop is not started,
    # so each test decides exactly when a matchmaking round runs.
    return TestClient(main.app)


def join(client, player_id, skill, region="eu"):
    return client.post("/queue", json={"player_id": player_id, "skill": skill, "region": region})


def test_health_reports_ok(client):
    response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["service"] == "matchmaking-lobby"


def test_lobby_page_is_served(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Matchmaking Lobby" in response.text


def test_two_players_get_matched(client):
    first = join(client, "alice", 1500)
    second = join(client, "bob", 1520)
    assert first.status_code == 201 and second.status_code == 201
    assert first.json()["status"] == "searching"

    main.process_tick()

    ticket = client.get(f"/queue/{first.json()['ticket_id']}").json()
    assert ticket["status"] == "matched"
    assert ticket["match"]["opponent_id"] == "bob"
    assert ticket["match"]["skill_gap"] == 20


def test_duplicate_join_is_rejected(client):
    join(client, "alice", 1500)

    response = join(client, "alice", 1500)

    assert response.status_code == 409
    assert response.json()["event"] == "duplicate_join"


def test_unknown_ticket_returns_404(client):
    response = client.get("/queue/nope")

    assert response.status_code == 404


def test_invalid_skill_returns_422(client):
    response = join(client, "alice", -50)

    assert response.status_code == 422
    assert response.json()["event"] == "validation_failed"


def test_cancel_then_cancel_again(client):
    ticket_id = join(client, "alice", 1500).json()["ticket_id"]

    first = client.delete(f"/queue/{ticket_id}")
    second = client.delete(f"/queue/{ticket_id}")

    assert first.status_code == 200
    assert first.json()["status"] == "cancelled"
    assert second.status_code == 409


def test_metrics_use_route_templates(client):
    join(client, "alice", 1500)
    client.get("/queue/abc123")

    text = client.get("/metrics").text

    assert 'mm_http_requests_total{method="GET",route="/queue/{ticket_id}",status="404"}' in text
    assert 'route="/queue/abc123"' not in text
    assert "mm_queue_size" in text
