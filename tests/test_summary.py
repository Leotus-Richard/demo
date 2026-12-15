import pytest


def test_empty_summary(client):
    response = client.get("/deploys/summary")
    assert response.status_code == 200
    assert response.json() == {
        "total": 0,
        "by_status": {"success": 0, "failure": 0, "pending": 0},
        "by_environment": {"development": 0, "staging": 0, "production": 0},
        "success_rate_percent": None,
    }


def test_summary_counts_all_pages_and_excludes_retries(client, deploy, ops):
    for _ in range(11):
        assert client.post("/deploys", json=deploy).status_code == 201
    failed = {**ops, "environment": "Staging", "status": "failed"}
    assert client.post("/deploys", json=failed).status_code == 201
    assert client.post("/deploys", json=failed).status_code == 200
    pending = {**deploy, "status": "pending", "environment": "development"}
    assert client.post("/deploys", json=pending).status_code == 201
    assert client.get("/deploys/summary").json() == {
        "total": 13,
        "by_status": {"success": 11, "failure": 1, "pending": 1},
        "by_environment": {"development": 1, "staging": 1, "production": 11},
        "success_rate_percent": 91.67,
    }
    assert client.get("/deploys/summary?status=pending").json()["success_rate_percent"] is None
    assert client.get("/deploys/summary?status=failure").json()["success_rate_percent"] == 0


def test_summary_matches_filtered_list(client, deploy):
    for changes in [{}, {"service_name": "other"}, {"environment": "staging"}, {"status": "pending"}]:
        assert client.post("/deploys", json={**deploy, **changes}).status_code == 201
    query = "?service_name=user-service&environment=production&status=success"
    data = client.get("/deploys/summary" + query).json()
    assert data["total"] == client.get("/deploys" + query).json()["pagination"]["total"] == 1
    assert data["success_rate_percent"] == 100
    assert client.get("/deploys/summary?service_name=missing").json()["total"] == 0


@pytest.mark.parametrize("query", [
    "page=1", "limit=5", "status=bad", "environment=dev", "service_name=Bad",
    "status=success&status=failure",
])
def test_invalid_summary_query(client, query):
    response = client.get("/deploys/summary?" + query)
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["field"] == query.split("=")[0]


def test_summary_spec(client):
    operation = client.get("/openapi.json").json()["paths"]["/deploys/summary"]["get"]
    assert operation["operationId"] == "summarizeDeploys"
    assert {p["name"] for p in operation["parameters"]} == {"service_name", "status", "environment"}
