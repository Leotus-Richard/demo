# Deployment Tracking System API

Use DTS to answer “What shipped to production?” and retrieve the details of
a specific release. [Start the local server](../README.md#run-the-api) first.
It listens on `http://127.0.0.1:8080`, requires no authentication and forgets
all records on restart. Keep it on loopback and use synthetic data.

| Operation | Request | Success |
| --- | --- | --- |
| `listDeploys` | [GET /deploys](#list-deploys) | 200 with summaries and pagination |
| `summarizeDeploys` | [GET /deploys/summary](#summarize-deploys) | 200 with counts and success rate |
| `createDeploy` | [POST /deploys](#create-a-deploy) | 201 for a new deploy or 200 for a retry |
| `getDeploy` | [GET /deploys/{deploy_id}](#get-one-deploy) | 200 with one full record |

Import the [live OpenAPI JSON](http://127.0.0.1:8080/openapi.json) into a client tool.

## Try it in one terminal

Run from the project root with the server running. This creates one sample,
lists matching releases, then retrieves the exact record using its UUID.

```sh
base=http://127.0.0.1:8080
created=$(curl -fsS "$base/deploys" -H 'Content-Type: application/json' -d '{
  "service_name": "payment-service",
  "environment": "production",
  "status": "success",
  "deployed_at": "2025-10-10T15:30:00Z",
  "version": "v1.2.3",
  "deployer": "github-actions",
  "dedup_id": "payment-demo-1"
}')
echo "$created"
curl -fsS "$base/deploys?service_name=payment-service&environment=production&status=success&page=1&limit=5"
echo
id=$(echo "$created" | .venv/bin/python -c 'import json, sys; print(json.load(sys.stdin)["id"])')
curl -i "$base/deploys/$id"
```

Re-running the same example on the same server returns the original ID.
The UUID in the following example is illustrative. Use the ID from your response.

## List deploys

```sh
curl -i http://127.0.0.1:8080/deploys
curl -i "http://127.0.0.1:8080/deploys?service_name=test-service&page=1&limit=5"
```

All parameters are optional. Use each once. Filters are case-sensitive exact
matches. A record must satisfy every filter. Use normalized names and statuses
for both webhook formats.

| Parameter | Accepted values | Default |
| --- | --- | --- |
| `service_name` | Lowercase letters and digits in hyphen-separated groups, e.g. `payment-service` | All services |
| `environment` | `development`, `staging`, `production` | All environments |
| `status` | `success`, `failure`, `pending` | All statuses |
| `page` | Integer starting at 1 | 1 |
| `limit` | Integer from 1 through 100 | 10 |

The quickstart's filtered list on a fresh server looks like this.

```json
{
  "deploys": [
    {
      "id": "54ce953b-862f-42d1-b732-8213fefb1d81",
      "service_name": "payment-service",
      "environment": "production",
      "status": "success",
      "deployed_at": "2025-10-10T15:30:00Z",
      "version": "v1.2.3"
    }
  ],
  "pagination": {"page": 1, "limit": 5, "total": 1, "total_pages": 1}
}
```

- Newest deployment time comes first. Ties put the most recently inserted
  record first. The server converts timestamps to UTC before sorting.
- `total` counts all matches before pagination. With 25 matches and a limit
  of 10, `total_pages` is 3. Increment `page` and keep the same filters and limit.
- No matches gives `200`, `deploys: []` and both totals at zero. A page past
  the end also gives `200` and an empty array, preserving the matching totals.
- Each request sees the current data. Concurrent inserts can shift page
  boundaries. Deduplicate by ID when collecting several pages.

## Summarize deploys

`GET /deploys/summary` accepts the same optional `service_name`, `environment`
and `status` filters as the list. It counts every matching record once across
all pages. Supplying `page` or `limit` returns 422. For example, after the
quickstart on a fresh server, `GET /deploys/summary?environment=production` returns

```json
{
  "total": 1,
  "by_status": {"success": 1, "failure": 0, "pending": 0},
  "by_environment": {"development": 0, "staging": 0, "production": 1},
  "success_rate_percent": 100.0
}
```

The percentage is 100 × successes / (successes + failures), rounded to two
decimal places. Pending deploys contribute to counts but are excluded from the rate. With no completed
matches the rate is `null`. Empty groups always have zero counts. To compare
successes with failures, omit the status filter.

## Create a deploy

POST JSON with the six required fields shown in the quickstart.
`deployed_at` needs seconds and a time zone (`Z` or an offset), with up to
six fractional digits. Use SemVer for `version`, optionally prefixed by `v`.
`deployer` must be a nonblank string. Optional `description` and `dedup_id`
must be nonblank strings when present. Omit unused fields. The server assigns
`id` and `created_at`.

A new write returns `201` with only `{"id":"<uuid>"}`. For reliable retries
use a unique `dedup_id` per event across all services. Reuse it with the same
normalized content for a `200` response and the original ID. Changing the
content returns `409` and preserves the first record. Each unkeyed POST creates
a separate deploy.

### OpsLevel variant

Send this alternative body to the same endpoint. DTS requires a description,
environment, status, version and deployment time alongside the service and actor.

```json
{
  "service": "payment_service",
  "description": "Publish payment reconciliation",
  "environment": "Production",
  "status": "failed",
  "deployed_at": "2025-10-10 15:31:00",
  "version": "v1.2.4",
  "deployer": {"name": "release-bot"},
  "dedup_id": "payment-demo-2"
}
```

Use `service` alone for the alias. Underscores become hyphens. Environment
is lowercased. Status maps from `succeeded`, `failed` or `pending` to
`success`, `failure` or `pending`. The timestamp form above assumes UTC.
The deployer needs a name or valid email. Name takes precedence.

## Get one deploy

Use the UUID from POST or any list item in `GET /deploys/{deploy_id}`.
The response includes every summary field plus `deployer`, the server's UTC
`created_at` and any supplied `description` and `dedup_id`.

## Handle errors

```sh
curl -i "http://127.0.0.1:8080/deploys?limit=101"
```

This returns HTTP 422. Branch on the status and error code. Use the field
details to fix the request and the `X-Request-ID` header to trace it.

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Invalid query parameters",
    "details": [{"field": "limit", "message": "Input should be less than or equal to 100"}]
  }
}
```

| Status and code | What to check |
| --- | --- |
| 400 `MALFORMED_JSON` | Correct the JSON syntax. |
| 404 `DEPLOY_NOT_FOUND` | Verify the UUID and whether the server restarted. |
| 409 `DEPLOY_CONFLICT` | Check the original event before using another key. |
| 422 `VALIDATION_ERROR` | Correct invalid fields or UUIDs. Remove unknown, blank or repeated query parameters. |
| 500 `INTERNAL_ERROR` | Save the request ID and check the server logs before retrying a write. |
