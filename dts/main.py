"""Local deployment webhook API."""
import json
import logging
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from .models import (
    Created, DeployDetail, DeployFilters, DeploymentStats, DeployPage, ErrorResponse, ListQuery, Webhook,
)
from .store import Conflict, Store

logger = logging.getLogger("uvicorn.error.dts")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.store = Store()
    try:
        yield
    finally:
        app.state.store.close()


def error(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "details": details or []}},
        status_code=status,
    )


async def validation_error(request: Request, exc: RequestValidationError):
    details = []
    for issue in exc.errors():
        if issue["type"] == "json_invalid":
            return error(400, "MALFORMED_JSON", "Malformed JSON")
        source, *fields = issue["loc"]
        if source == "body" and fields and fields[0] in ("challenge", "opslevel"):
            fields.pop(0)
        field = ".".join(map(str, fields)) or source
        details.append({"field": field, "message": issue["msg"].removeprefix("Value error, ")})
    message = {
        "path": "Invalid deploy ID",
        "query": "Invalid query parameters",
    }.get(exc.errors()[0]["loc"][0], "Invalid deployment payload")
    return error(422, "VALIDATION_ERROR", message, details)


async def log_request(request: Request, call_next):
    started = perf_counter()
    request_id = str(uuid4())
    try:
        response = await call_next(request)
    except Exception as exc:
        # Do not log exception text, which can contain payload or database values.
        logger.error(json.dumps({"request_id": request_id, "failure": type(exc).__name__}))
        response = error(500, "INTERNAL_ERROR", "Internal server error")
    response.headers["X-Request-ID"] = request_id
    logger.info(json.dumps({
        "request_id": request_id,
        "method": request.method,
        "route": getattr(request.scope.get("route"), "path", "unmatched"),
        "status": response.status_code,
        "duration_ms": round((perf_counter() - started) * 1000, 3),
        "deploy_id": getattr(request.state, "deploy_id", None),
    }))
    return response


def duplicate_query_error(request: Request) -> JSONResponse | None:
    duplicates = [
        {"field": key, "message": "Specify this parameter only once"}
        for key in request.query_params if len(request.query_params.getlist(key)) > 1
    ]
    if duplicates:
        return error(422, "VALIDATION_ERROR", "Invalid query parameters", duplicates)
    return None


def create_app() -> FastAPI:
    app = FastAPI(
        title="Deployment Tracking System",
        description="Local, in-memory deployment history. Restarting the process clears all data.",
        version="0.3.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        responses={
            422: {"model": ErrorResponse, "description": "Invalid payload, query or path"},
            500: {"model": ErrorResponse, "description": "Internal error"},
        },
    )
    app.middleware("http")(log_request)
    app.add_exception_handler(RequestValidationError, validation_error)

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return error(exc.status_code, "HTTP_ERROR", exc.detail)

    @app.post(
        "/deploys", operation_id="createDeploy", summary="Record a deploy",
        status_code=201, response_model=Created,
        responses={
            200: {"model": Created, "description": "Equivalent retry of an existing dedup_id"},
            400: {"model": ErrorResponse, "description": "Malformed JSON"},
            409: {"model": ErrorResponse, "description": "Same dedup_id with different content"},
        },
    )
    def create(payload: Webhook, request: Request, response: Response) -> Created | JSONResponse:
        """Send either webhook format. Without dedup_id, each request creates a new record."""
        try:
            deploy_id, created = request.app.state.store.create(payload.normalized())
        except Conflict:
            return error(409, "DEPLOY_CONFLICT", "Deduplication ID already used for another deploy")
        request.state.deploy_id = str(deploy_id)
        response.status_code = 201 if created else 200
        return Created(id=deploy_id)

    @app.get("/deploys", operation_id="listDeploys", response_model=DeployPage)
    def list_deploys(request: Request, query: Annotated[ListQuery, Query()]):
        """Combine exact filters with AND and use each parameter once.

        Deployment time sorts newest first. Ties use latest insertion. Totals count all
        matches before pagination. Empty pages return 200 with an empty deploys array.
        """
        if invalid := duplicate_query_error(request):
            return invalid
        return request.app.state.store.list_deploys(query)

    @app.get("/deploys/summary", operation_id="summarizeDeploys", response_model=DeploymentStats)
    def summarize_deploys(request: Request, query: Annotated[DeployFilters, Query()]):
        """Count all matching deploys across pages. Pending events are excluded from the rate."""
        if invalid := duplicate_query_error(request):
            return invalid
        return request.app.state.store.summarize(query)

    @app.get(
        "/deploys/{deploy_id}", operation_id="getDeploy", summary="Retrieve one deploy by UUID",
        response_model=DeployDetail, response_model_exclude_none=True,
        responses={404: {"model": ErrorResponse, "description": "Deploy not found"}},
    )
    def get(deploy_id: UUID, request: Request):
        request.state.deploy_id = str(deploy_id)
        record = request.app.state.store.get(deploy_id)
        if record is None:
            return error(404, "DEPLOY_NOT_FOUND", "Deploy not found")
        return record

    return app
