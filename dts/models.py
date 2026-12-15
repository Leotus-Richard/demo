"""Validate webhook formats at the boundary and normalize to one deploy."""
import re
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel, ConfigDict, Discriminator, EmailStr, Field, Tag,
    field_validator, model_validator,
)
from semver import Version

Text = Annotated[str, Field(pattern=r"\S")]
Environment = Literal["development", "staging", "production"]


# fromisoformat alone accepts arbitrary separators and rolls excess offset
# minutes into hours. Check the wire format before parsing the calendar date.
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])"
)


class DeployFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    service_name: str
    environment: Environment
    deployed_at: datetime
    version: str
    dedup_id: Text | None = None

    @field_validator("service_name")
    @classmethod
    def validate_service(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
            raise ValueError("Must be kebab-case")
        return value

    @field_validator("version")
    @classmethod
    def validate_version(cls, value: str) -> str:
        if not Version.is_valid(value.removeprefix("v")):
            raise ValueError("Expected SemVer with an optional leading v")
        return value

    @field_validator("deployed_at", mode="before")
    @classmethod
    def parse_time(cls, value: object) -> datetime:
        if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
            raise ValueError("Expected an ISO 8601 timestamp with a UTC offset or Z")
        try:
            return datetime.fromisoformat(value).astimezone(UTC)
        except (ValueError, OverflowError):
            raise ValueError("Invalid calendar date, time or offset") from None

    @field_validator("description", "dedup_id", check_fields=False)
    @classmethod
    def reject_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("Omit this field or provide a nonblank string")
        return value


class Deploy(DeployFields):
    status: Literal["success", "failure", "pending"]
    deployer: Text
    description: Text | None = None

    def normalized(self) -> "Deploy":
        return self


class Actor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Text | None = None
    email: EmailStr | None = None
    id: Text | None = None

    @model_validator(mode="after")
    def require_identity(self):
        if not (self.name or self.email):
            raise ValueError("Provide a deployer name or email")
        return self


class OpsDeploy(DeployFields):
    service_name: str = Field(alias="service")
    status: Literal["succeeded", "failed", "pending"]
    deployer: Actor
    description: Text

    @field_validator("service_name", mode="before")
    @classmethod
    def normalize_alias(cls, value):
        return value.replace("_", "-") if isinstance(value, str) else value

    @field_validator("environment", mode="before")
    @classmethod
    def normalize_environment(cls, value):
        return value.lower() if isinstance(value, str) else value

    @field_validator("deployed_at", mode="before")
    @classmethod
    def allow_utc_time(cls, value):
        if isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", value):
            return value + "Z"
        return value

    def normalized(self) -> Deploy:
        statuses = {"succeeded": "success", "failed": "failure", "pending": "pending"}
        return Deploy(
            **self.model_dump(mode="json", exclude={"status", "deployer"}, exclude_none=True),
            status=statuses[self.status],
            deployer=self.deployer.name or self.deployer.email,
        )


def format_tag(value: object) -> str:
    if isinstance(value, OpsDeploy) or (isinstance(value, dict) and "service" in value):
        return "opslevel"
    return "challenge"


Webhook = Annotated[
    Annotated[Deploy, Tag("challenge")] | Annotated[OpsDeploy, Tag("opslevel")],
    Discriminator(format_tag),
]


class Created(BaseModel):
    id: UUID
