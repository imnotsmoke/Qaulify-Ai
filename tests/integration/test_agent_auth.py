"""Tests for bearer-token auth on every /api/agent/* route."""
import pytest


@pytest.fixture(autouse=True)
def agent_token(app):
    app.config["AGENT_API_TOKEN"] = "test-agent-token"
    return "test-agent-token"


@pytest.fixture
def auth(agent_token):
    return {"Authorization": f"Bearer {agent_token}"}


def test_leads_requires_token(client, sample_lead):
    response = client.get("/api/agent/leads")
    assert response.status_code == 401
    assert "leads" not in response.json


def test_leads_rejects_wrong_token(client, sample_lead):
    response = client.get(
        "/api/agent/leads", headers={"Authorization": "Bearer wrong-token"}
    )
    assert response.status_code == 401


def test_leads_rejects_wrong_scheme(client, sample_lead):
    response = client.get(
        "/api/agent/leads", headers={"Authorization": "Basic test-agent-token"}
    )
    assert response.status_code == 401


def test_leads_accepts_valid_token(client, sample_lead, auth):
    response = client.get("/api/agent/leads", headers=auth)
    assert response.status_code == 200


def test_get_lead_requires_token(client, sample_lead, sample_conversation):
    response = client.get(f"/api/agent/leads/{sample_lead.id}")
    assert response.status_code == 401


def test_takeover_requires_token(client, sample_conversation):
    response = client.post(
        f"/api/agent/conversations/{sample_conversation.id}/takeover"
    )
    assert response.status_code == 401


def test_follow_up_requires_token(client, sample_lead):
    response = client.post(f"/api/agent/leads/{sample_lead.id}/follow-up")
    assert response.status_code == 401


def test_missing_token_config_fails_closed(client, app, sample_lead):
    app.config["AGENT_API_TOKEN"] = ""
    response = client.get(
        "/api/agent/leads", headers={"Authorization": "Bearer anything"}
    )
    assert response.status_code == 503
