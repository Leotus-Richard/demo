# Deployment Tracking System

This local FastAPI service records, lists, retrieves and summarizes deployments.

## Getting started

Clone the repository and enter the project directory.

```sh
git clone https://github.com/Leotus-Richard/demo.git
cd demo
```

## Run the API

Start with the [API quickstart and specification](docs/API.md). Client tools can import
[OpenAPI JSON](http://127.0.0.1:8080/openapi.json) while the service runs.

Use Python 3.13 and curl. From the project root, create an environment,
install the API and test dependencies, run the tests and start Uvicorn.

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/python -m uvicorn dts.main:create_app --factory --host 127.0.0.1 --port 8080 --no-access-log
```

Keep one worker. Each process owns an in-memory SQLite database and
**restarting clears all deploys**. The API is for local use without
authentication or Swagger UI. Disabling Uvicorn access logs keeps raw
URLs out of the logs. DTS logs request IDs, route templates, timings,
status codes and deploy IDs.

In another terminal at the project root, create a deploy and use the
returned UUID to retrieve it.

```sh
base=http://127.0.0.1:8080
created=$(curl -fsS "$base/deploys" -H 'Content-Type: application/json' -d '{
  "service_name": "user-service",
  "environment": "production",
  "status": "success",
  "deployed_at": "2025-10-10T15:30:00Z",
  "version": "v1.2.3",
  "deployer": "github-actions",
  "dedup_id": "run-123"
}')
echo "$created"
id=$(echo "$created" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -i "$base/deploys/$id"
```

The first POST returns `201`. Repeating it with the same `dedup_id` and
equivalent fields returns `200` and the same ID. Changing the version
under that key returns `409` and leaves the original intact. Omit the
key to create a separate record on every delivery.

List deploys or narrow the results to one service and environment.

```sh
curl -i http://127.0.0.1:8080/deploys
curl -i "http://127.0.0.1:8080/deploys?service_name=user-service&environment=production&page=1&limit=5"
```

The [list endpoint](docs/API.md#list-deploys) returns the newest deploys
first, with 10 results per page by default and a maximum of 100.

Get [summary counts and success rate](docs/API.md#summarize-deploys) across all pages.

```sh
curl -fsS "http://127.0.0.1:8080/deploys/summary?environment=production"
```
