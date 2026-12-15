import pytest


def test_openapi_contract(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    spec = response.json()
    paths = spec["paths"]
    operations = [
        (paths["/deploys"]["post"], "createDeploy", {200, 201, 400, 409, 422, 500}),
        (paths["/deploys"]["get"], "listDeploys", {200, 422, 500}),
        (paths["/deploys/{deploy_id}"]["get"], "getDeploy", {200, 404, 422, 500}),
    ]
    for operation, name, codes in operations:
        assert operation["operationId"] == name
        assert set(operation["responses"]) == set(map(str, codes))
        for code in codes:
            schema = operation["responses"][str(code)]["content"]["application/json"]["schema"]
            if code >= 400:
                assert schema["$ref"] == "#/components/schemas/ErrorResponse"

    params = {p["name"]: p["schema"] for p in paths["/deploys"]["get"]["parameters"]}
    assert set(params) == {"page", "limit", "service_name", "environment", "status"}
    assert params["page"]["minimum"] == params["page"]["default"] == 1
    assert params["limit"]["default"] == 10
    assert params["limit"]["maximum"] == 100
    schemas = spec["components"]["schemas"]
    assert set(schemas["DeploySummary"]["required"]) == {
        "id", "service_name", "environment", "status", "deployed_at", "version",
    }
    assert {"created_at", "deployer"} <= set(schemas["DeployDetail"]["required"])
    assert set(schemas["DeployPage"]["required"]) == {"deploys", "pagination"}
    assert "service" in schemas["OpsDeploy"]["required"]
    assert "service_name" in schemas["Deploy"]["required"]


@pytest.mark.parametrize("path", ["/docs", "/redoc"])
def test_interactive_docs_disabled(client, path):
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("field", ["description", "dedup_id"])
def test_optional_text_contract(client, deploy, field):
    spec = client.get("/openapi.json").json()
    model = spec["components"]["schemas"]["Deploy"]
    assert field not in model["required"]
    assert model["properties"][field]["type"] == "string"
    for invalid in (None, " "):
        response = client.post("/deploys", json={**deploy, field: invalid})
        assert response.status_code == 422
        details = response.json()["error"]["details"]
        assert [issue["field"] for issue in details] == [field]
