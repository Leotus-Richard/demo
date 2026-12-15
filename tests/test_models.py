from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from dts.models import Deploy, OpsDeploy


@pytest.mark.parametrize("version", ["1.2.3", "v1.0.0", "0.0.1-rc.1+build.9"])
def test_version_round_trips(deploy, version):
    assert Deploy(**{**deploy, "version": version}).version == version


@pytest.mark.parametrize("field,value", [
    ("service_name", "UPPER"), ("service_name", "two_words"), ("service_name", "a--b"),
    ("service_name", "x-"), ("service_name", "a\nb"), ("environment", "qa"),
    ("status", "cancelled"), ("status", "succeeded"), ("version", "1.2"),
    ("version", "v01.2.3"), ("version", "1.2.3-01"), ("version", "1.2.3\n"),
    ("deployed_at", 1760110200), ("deployed_at", "2025-10-10"),
    ("deployed_at", "2025-10-10T15:30:00"), ("deployed_at", "2025-10-10X15:30:00Z"),
    ("deployed_at", "2025-02-29T12:00:00Z"), ("deployed_at", "2025-10-10T10:00:00+01:70"),
    ("dedup_id", ""), ("dedup_id", None), ("description", "   "),
    ("deployer", {"name": "bot"}), ("created_at", "2025-10-10T12:30:00Z"), ("id", "x"),
])
def test_invalid_challenge_fields(deploy, field, value):
    with pytest.raises(ValidationError) as raised:
        Deploy.model_validate({**deploy, field: value})
    assert raised.value.errors()[0]["loc"] == (field,)


@pytest.mark.parametrize("field", [
    "service_name", "environment", "version", "status", "deployer", "deployed_at",
])
@pytest.mark.parametrize("value", [None, "  ", "missing"])
def test_required_fields(deploy, field, value):
    if value == "missing":
        del deploy[field]
    else:
        deploy[field] = value
    with pytest.raises(ValidationError):
        Deploy.model_validate(deploy)


@pytest.mark.parametrize("field,value", [
    ("service_name", "mixed-service"), ("service", "bad service"),
    ("description", ""), ("deployer", {"id": "123"}), ("deployer", "bot"),
    ("deployer", {"email": "invalid"}), ("status", "cancelled"),
    ("deployed_at", "2025-10-10T12:00:00"), ("environment", "qa"),
])
def test_invalid_ops_fields(ops, field, value):
    with pytest.raises(ValidationError):
        OpsDeploy.model_validate({**ops, field: value})


@pytest.mark.parametrize("field", [
    "service", "description", "environment", "status", "version", "deployer", "deployed_at",
])
def test_required_ops_fields(ops, field):
    del ops[field]
    with pytest.raises(ValidationError):
        OpsDeploy.model_validate(ops)


@pytest.mark.parametrize("status,expected", [("failed", "failure"), ("pending", "pending")])
def test_ops_normalization_without_key(ops, status, expected):
    del ops["dedup_id"]
    ops.update(deployer={"email": "dev@example.com"}, status=status,
               deployed_at="2025-10-10T15:00:00+02:00")
    record = OpsDeploy.model_validate(ops).normalized()
    assert record.deployed_at == datetime(2025, 10, 10, 13, tzinfo=UTC)
    assert record.deployed_at.tzinfo is UTC
    assert record.deployer == "dev@example.com"
    assert record.status == expected
    assert record.dedup_id is None
