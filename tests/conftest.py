import pytest


@pytest.fixture
def deploy():
    return {
        "service_name": "user-service",
        "environment": "production",
        "status": "success",
        "deployed_at": "2025-10-10T15:30:00Z",
        "version": "v1.2.3",
        "deployer": "github-actions",
    }


@pytest.fixture
def ops():
    return {
        "service": "user_service",
        "environment": "Production",
        "status": "succeeded",
        "deployed_at": "2025-10-10 15:30:00",
        "version": "v1.2.3",
        "deployer": {"name": "github-actions", "email": "deploy@example.com"},
        "description": "Release the notification preference fix",
        "dedup_id": "run-4821",
    }
