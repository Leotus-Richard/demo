import json

import pytest


def create(client, event, **changes):
    response = client.post("/deploys", json={**event, **changes})
    assert response.status_code == 201
    return response.json()["id"]


def test_empty_collection(client):
    response = client.get("/deploys")
    assert response.status_code == 200
    assert response.json() == {
        "deploys": [],
        "pagination": {"page": 1, "limit": 10, "total": 0, "total_pages": 0},
    }


def test_summary_is_normalized_and_excludes_detail_fields(client, ops):
    uid = create(client, ops)
    assert client.post("/deploys", json=ops).status_code == 200
    result = client.get("/deploys?service_name=user-service&status=success")
    assert result.status_code == 200
    assert result.json() == {
        "deploys": [{
            "id": uid, "service_name": "user-service", "environment": "production",
            "status": "success", "deployed_at": "2025-10-10T15:30:00Z", "version": "v1.2.3",
        }],
        "pagination": {"page": 1, "limit": 10, "total": 1, "total_pages": 1},
    }
    assert client.get(f"/deploys/{uid}").json()["deployer"] == "github-actions"


def test_filters_apply_before_count_and_pagination(client, deploy):
    matches = [create(client, deploy, status="failure") for _ in range(3)]
    create(client, deploy, status="failure", service_name="user-service-v2")
    create(client, deploy, status="failure", environment="staging")
    create(client, deploy)
    url = "/deploys?service_name=user-service&environment=production&status=failure&limit=2"
    for page, expected in [(1, [matches[2], matches[1]]), (2, [matches[0]]), (3, [])]:
        response = client.get(f"{url}&page={page}")
        assert response.status_code == 200
        data = response.json()
        assert [item["id"] for item in data["deploys"]] == expected
        assert data["pagination"] == {"page": page, "limit": 2, "total": 3, "total_pages": 2}


@pytest.mark.parametrize("query,expected", [
    ("service_name=api", 1), ("environment=staging", 1), ("status=pending", 1),
    ("environment=development", 0), ("service_name=missing", 0),
])
def test_individual_filters(client, deploy, query, expected):
    create(client, deploy)
    uid = create(client, deploy, service_name="api", environment="staging", status="pending")
    data = client.get("/deploys?" + query).json()
    assert data["pagination"]["total"] == data["pagination"]["total_pages"] == expected
    assert [item["id"] for item in data["deploys"]] == [uid] * expected


def test_page_boundaries_and_ties(client, deploy):
    ids = [create(client, deploy) for _ in range(20)]
    for page, path in [(1, "/deploys"), (2, "/deploys?page=2")]:
        data = client.get(path).json()
        assert data["pagination"] == {"page": page, "limit": 10, "total": 20, "total_pages": 2}
        expected = list(reversed(ids))[(page - 1) * 10:page * 10]
        assert [item["id"] for item in data["deploys"]] == expected
    assert len(client.get("/deploys?limit=100").json()["deploys"]) == 20
    assert client.get("/deploys?page=9223372036854775808").json()["deploys"] == []


def test_sort_by_instant_including_microseconds(client, deploy):
    latest = create(client, deploy, deployed_at="2025-10-10T15:30:00.000001Z")
    earliest = create(client, deploy, deployed_at="2025-10-10T16:00:00+01:00")
    middle = create(client, deploy)
    page = client.get("/deploys").json()
    assert [item["id"] for item in page["deploys"]] == [latest, middle, earliest]


@pytest.mark.parametrize("query,field", [
    ("page=0", "page"), ("page=-1", "page"), ("page=abc", "page"),
    ("page=1.0", "page"), ("limit=0", "limit"), ("limit=101", "limit"),
    ("limit=", "limit"), ("limit=2.5", "limit"), ("environment=Production", "environment"),
    ("service_name=", "service_name"), ("service_name=api_test", "service_name"),
    ("status=cancelled", "status"), ("status=failed", "status"), ("unknown=yes", "unknown"),
    ("page=1&page=2", "page"), ("status=success&status=failure", "status"),
])
def test_reject_invalid_query(client, query, field):
    response = client.get("/deploys?" + query)
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    assert error["message"] == "Invalid query parameters"
    assert error["details"][0]["field"] == field
    assert error["details"][0]["message"]


def test_list_logs_exclude_query_values(client, caplog):
    with caplog.at_level("INFO", logger="uvicorn.error.dts"):
        response = client.get("/deploys?service_name=private-service")
    logs = [record.message for record in caplog.records if record.name == "uvicorn.error.dts"]
    assert len(logs) == 1 and "private-service" not in logs[0]
    event = json.loads(logs[0])
    assert event["request_id"] == response.headers["X-Request-ID"]
    assert (event["method"], event["route"], event["status"]) == ("GET", "/deploys", 200)
