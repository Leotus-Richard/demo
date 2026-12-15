from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from dts.main import create_app


@pytest.fixture
def client():
    with TestClient(create_app()) as client:
        yield client


@pytest.mark.parametrize("format_name", ["challenge", "opslevel"])
def test_round_trip(client, deploy, ops, format_name):
    payload = ops if format_name == "opslevel" else deploy
    before = datetime.now(UTC)
    created = client.post("/deploys", json=payload)
    after = datetime.now(UTC)
    assert created.status_code == 201
    deploy_id = created.json()["id"]
    assert str(UUID(deploy_id)) == deploy_id
    assert created.json() == {"id": deploy_id}

    found = client.get(f"/deploys/{deploy_id}")
    assert found.status_code == 200
    record = found.json()
    created_at = record.pop("created_at")
    assert created_at.endswith("Z")
    assert before <= datetime.fromisoformat(created_at) <= after
    expected = {**deploy, "id": deploy_id}
    if format_name == "opslevel":
        expected.update(description=ops["description"], dedup_id="run-4821")
    assert record == expected


def test_reject_service_name(client, deploy):
    response = client.post("/deploys", json={**deploy, "service_name": "Bad Name"})
    assert response.status_code == 422
    assert response.json()["error"] == {
        "code": "VALIDATION_ERROR",
        "message": "Invalid deployment payload",
        "details": [{"field": "service_name", "message": "Must be kebab-case"}],
    }


def test_replay_then_conflict_does_not_modify_record(client, ops):
    first = client.post("/deploys", json=ops)
    assert first.status_code == 201
    path = "/deploys/" + first.json()["id"]
    original = client.get(path).json()
    retry = client.post("/deploys", json={**ops, "deployed_at": "2025-10-10T17:30:00+02:00"})
    assert retry.status_code == 200
    assert retry.json() == first.json()
    conflict = client.post("/deploys", json={**ops, "version": "v1.2.4"})
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "DEPLOY_CONFLICT"
    assert client.get(path).json() == original


def test_unkeyed_posts_are_distinct(client, deploy):
    first = client.post("/deploys", json=deploy)
    second = client.post("/deploys", json=deploy)
    assert first.status_code == second.status_code == 201
    assert first.json()["id"] != second.json()["id"]


def test_cross_format_replay_matches_normalized_fields(client, deploy, ops):
    first = client.post("/deploys", json=ops)
    equivalent = {**deploy, "description": ops["description"], "dedup_id": ops["dedup_id"]}
    retry = client.post("/deploys", json=equivalent)
    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json() == first.json()


def test_failed_write_returns_no_id_and_preserves_key(client, ops):
    db = client.app.state.store.db
    db.execute("""
        CREATE TRIGGER reject AFTER INSERT ON deploys
        BEGIN SELECT RAISE(FAIL, 'synthetic fault'); END
    """)
    response = client.post("/deploys", json=ops)
    assert response.status_code == 500
    assert response.json() == {"error": {
        "code": "INTERNAL_ERROR", "message": "Internal server error", "details": []
    }}
    assert db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 0
    db.execute("DROP TRIGGER reject")
    assert client.post("/deploys", json=ops).status_code == 201


@pytest.mark.parametrize("invalid", [
    {"id": str(uuid4())}, {"created_at": "2025-10-10T15:30:00Z"},
    {"deployed_at": "2025-10-10T10:00:00+01:70"}, {"environment": "qa"},
    {"status": "cancelled"}, {"service_name": "Bad name"}, {"version": "1"},
])
def test_invalid_input_does_not_consume_key(client, deploy, invalid):
    event = {**deploy, "dedup_id": "example"}
    rejected = client.post("/deploys", json={**event, **invalid})
    assert rejected.status_code == 422
    assert rejected.json()["error"]["details"][0]["field"] == next(iter(invalid))
    assert client.app.state.store.db.execute("SELECT count(*) FROM deploys").fetchone()[0] == 0
    assert client.post("/deploys", json=event).status_code == 201


def test_malformed_and_non_object_json(client):
    bad = client.post("/deploys", content=b'{"key":', headers={"Content-Type": "application/json"})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "MALFORMED_JSON"
    assert client.post("/deploys", json=[]).status_code == 422


def test_wrong_id_never_returns_another_deploy(client, deploy):
    assert client.post("/deploys", json=deploy).status_code == 201
    missing = client.get(f"/deploys/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "DEPLOY_NOT_FOUND"
    malformed = client.get("/deploys/unknown")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["details"][0]["field"] == "deploy_id"


def test_different_apps_have_separate_databases(client, deploy):
    path = "/deploys/" + client.post("/deploys", json=deploy).json()["id"]
    with TestClient(create_app()) as other:
        assert other.get(path).status_code == 404
    assert client.get(path).status_code == 200


def test_internal_failure_is_generic(client, deploy, monkeypatch, caplog):
    def fail(event):
        raise RuntimeError("internal-private-detail")

    monkeypatch.setattr(client.app.state.store, "create", fail)
    response = client.post("/deploys", json=deploy)
    assert response.status_code == 500
    assert response.json() == {"error": {
        "code": "INTERNAL_ERROR", "message": "Internal server error", "details": []
    }}
    assert "internal-private-detail" not in caplog.text


def test_logs_have_only_request_metadata(client, deploy, caplog):
    import json

    with caplog.at_level("INFO", logger="uvicorn.error.dts"):
        response = client.post("/deploys", json={**deploy, "deployer": "sensitive-actor"})
        client.get("/deploys/sensitive-segment?key=sensitive-query")
    logs = [json.loads(item.message) for item in caplog.records if item.name == "uvicorn.error.dts"]
    assert len(logs) == 2
    assert logs[0]["request_id"] == response.headers["X-Request-ID"]
    assert logs[0]["method"] == "POST" and logs[0]["status"] == 201
    assert logs[0]["deploy_id"] == response.json()["id"]
    assert logs[0]["duration_ms"] >= 0
    assert logs[1]["route"] == "/deploys/{deploy_id}" and logs[1]["status"] == 422
    assert "sensitive" not in json.dumps(logs)
