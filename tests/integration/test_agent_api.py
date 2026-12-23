import pytest
from app.models import db, Lead, Conversation


@pytest.fixture(autouse=True)
def agent_token(app):
    """Configure the shared agent API token for every test in this module."""
    app.config["AGENT_API_TOKEN"] = "test-agent-token"
    return "test-agent-token"


@pytest.fixture
def auth(agent_token):
    """Authorization header carrying the valid agent API token."""
    return {"Authorization": f"Bearer {agent_token}"}


def test_list_leads(client, sample_lead, auth):
    response = client.get("/api/agent/leads", headers=auth)
    assert response.status_code == 200
    assert len(response.json["leads"]) >= 1
    assert response.json["leads"][0]["phone"] == sample_lead.phone

def test_list_leads_filter(client, sample_lead, auth):
    response = client.get("/api/agent/leads?status=qualified", headers=auth)
    assert response.status_code == 200
    assert len(response.json["leads"]) == 0

    response = client.get("/api/agent/leads?status=new", headers=auth)
    assert response.status_code == 200
    assert len(response.json["leads"]) >= 1

def test_get_lead(client, sample_lead, sample_conversation, auth):
    response = client.get(f"/api/agent/leads/{sample_lead.id}", headers=auth)
    assert response.status_code == 200
    assert response.json["lead"]["id"] == sample_lead.id
    assert len(response.json["conversations"]) == 1

def test_takeover_conversation(client, sample_conversation, auth):
    response = client.post(
        f"/api/agent/conversations/{sample_conversation.id}/takeover",
        headers=auth,
    )
    assert response.status_code == 200
    assert response.json["session_state"] == "agent_handover"

def test_mark_follow_up(client, sample_lead, auth):
    response = client.post(
        f"/api/agent/leads/{sample_lead.id}/follow-up", headers=auth
    )
    assert response.status_code == 200
    assert response.json["follow_up_sent"] is True
