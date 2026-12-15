"""One in-memory database per app, shared by its request threads."""
import sqlite3
from datetime import UTC, datetime
from threading import Lock
from typing import get_args
from uuid import UUID, uuid4

from .models import Deploy, DeployFilters, DeploymentStats, Environment, ListQuery, Status


class Conflict(Exception):
    """The deduplication ID already identifies a different deploy."""


class Store:
    def __init__(self):
        self.lock = Lock()
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("""
            CREATE TABLE deploys (
                id TEXT PRIMARY KEY NOT NULL, created_at TEXT NOT NULL,
                service_name TEXT NOT NULL, environment TEXT NOT NULL,
                status TEXT NOT NULL, deployed_at TEXT NOT NULL,
                version TEXT NOT NULL, deployer TEXT NOT NULL,
                description TEXT, dedup_id TEXT UNIQUE
            )
        """)

    def close(self):
        self.db.close()

    def create(self, deploy: Deploy) -> tuple[UUID, bool]:
        deploy_id = uuid4()
        if not isinstance(deploy_id, UUID):
            raise RuntimeError("Deploy ID must be a server-generated UUID")
        if deploy.deployed_at.tzinfo is not UTC:
            raise RuntimeError("Deployment time must be normalized to UTC before storage")

        fields = deploy.model_dump(mode="json")
        # Serialize the full transaction, including conflict resolution and commit.
        with self.lock, self.db:
            created_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            inserted = self.db.execute("""
                INSERT INTO deploys (id, created_at, service_name, environment, status,
                                     deployed_at, version, deployer, description, dedup_id)
                VALUES (:id, :created_at, :service_name, :environment, :status,
                        :deployed_at, :version, :deployer, :description, :dedup_id)
                ON CONFLICT(dedup_id) DO NOTHING
            """, dict(fields, id=str(deploy_id), created_at=created_at))
            if inserted.rowcount == 1:
                return deploy_id, True

            existing = self.db.execute(
                "SELECT * FROM deploys WHERE dedup_id = ?", (deploy.dedup_id,)
            ).fetchone()
            if existing is None:
                raise RuntimeError("Conflicting deploy must exist in the same transaction")
            if any(existing[key] != value for key, value in fields.items()):
                raise Conflict
            return UUID(existing["id"]), False

    def get(self, deploy_id: UUID) -> dict | None:
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM deploys WHERE id = ?", (str(deploy_id),)
            ).fetchone()
        if row is None:
            return None
        return {key: value for key, value in dict(row).items() if value is not None}

    @staticmethod
    def _filters(query: DeployFilters) -> tuple[str, dict]:
        filters = query.model_dump(
            include={"service_name", "environment", "status"}, exclude_none=True
        )
        where = " AND ".join(f"{column} = :{column}" for column in filters)
        return (f" WHERE {where}" if where else ""), filters

    def summarize(self, query: DeployFilters) -> DeploymentStats:
        clause, filters = self._filters(query)
        with self.lock:
            rows = self.db.execute(f"""
                SELECT status, environment, count(*) AS count
                FROM deploys{clause}
                GROUP BY status, environment
            """, filters).fetchall()

        statuses = dict.fromkeys(get_args(Status), 0)
        environments = dict.fromkeys(get_args(Environment), 0)
        for row in rows:
            statuses[row["status"]] += row["count"]
            environments[row["environment"]] += row["count"]
        completed = statuses["success"] + statuses["failure"]
        return DeploymentStats(
            total=sum(statuses.values()),
            by_status=statuses,
            by_environment=environments,
            success_rate_percent=round(100 * statuses["success"] / completed, 2) if completed else None,
        )

    def list_deploys(self, query: ListQuery) -> dict:
        clause, filters = self._filters(query)
        offset = (query.page - 1) * query.limit
        # Keep the count and page on the same snapshot of this shared connection.
        with self.lock:
            total = self.db.execute("SELECT count(*) FROM deploys" + clause, filters).fetchone()[0]
            rows = []
            if offset < total:
                # UTC seconds sort before fractional seconds once the trailing Z is removed.
                rows = self.db.execute(f"""
                    SELECT id, service_name, environment, status, deployed_at, version
                    FROM deploys{clause}
                    ORDER BY rtrim(deployed_at, 'Z') DESC, rowid DESC
                    LIMIT :limit OFFSET :offset
                """, dict(filters, limit=query.limit, offset=offset)).fetchall()
        return {
            "deploys": [dict(row) for row in rows],
            "pagination": {
                "page": query.page, "limit": query.limit, "total": total,
                "total_pages": (total + query.limit - 1) // query.limit,
            },
        }
