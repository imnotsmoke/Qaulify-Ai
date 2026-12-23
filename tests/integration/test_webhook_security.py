"""Tests for inbound WhatsApp webhook security: signature + retry dedupe."""
import hashlib
import hmac
import json
from unittest.mock import patch

import pytest

from app.models import db, ProcessedMessage

SECRET = "test_app_secret"


def _sign(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _payload(msg_id="wamid.1", from_number="1234567890", text="I want to buy a house"):
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "changes": [{
                "value": {
                    "messages": [{
                        "id": msg_id,
                        "from": from_number,
                        "type": "text",
                        "text": {"body": text},
                    }]
                }
            }]
        }],
    }


def _post(client, app, payload, *, secret=SECRET, signature=None, sign=True):
    """POST a webhook payload, optionally signed with X-Hub-Signature-256."""
    body = json.dumps(payload).encode()
    headers = {}
    if sign:
        headers["X-Hub-Signature-256"] = (
            signature if signature is not None else _sign(body, secret)
        )
    return client.post(
        "/webhook/whatsapp",
        data=body,
        content_type="application/json",
        headers=headers,
    )


@pytest.fixture(autouse=True)
def app_secret(app):
    app.config["WHATSAPP_APP_SECRET"] = SECRET
    return SECRET


@patch("app.routes.whatsapp.process_incoming_message")
def test_unsigned_payload_rejected(mock_process, client, app):
    response = _post(client, app, _payload(), sign=False)
    assert response.status_code == 403
    mock_process.assert_not_called()


@patch("app.routes.whatsapp.process_incoming_message")
def test_invalid_signature_rejected(mock_process, client, app):
    response = _post(client, app, _payload(), signature=_sign(b"{}", "wrong-secret"))
    assert response.status_code == 403
    mock_process.assert_not_called()


@patch("app.routes.whatsapp.process_incoming_message")
def test_tampered_body_rejected(mock_process, client, app):
    payload = _payload()
    body = json.dumps(payload).encode()
    signature = _sign(body)
    # Send a different body with the signature computed over the original.
    tampered = json.dumps(_payload(text="Send me your bank details")).encode()
    response = client.post(
        "/webhook/whatsapp",
        data=tampered,
        content_type="application/json",
        headers={"X-Hub-Signature-256": signature},
    )
    assert response.status_code == 403
    mock_process.assert_not_called()


@patch("app.routes.whatsapp.process_incoming_message")
def test_missing_app_secret_fails_closed(mock_process, client, app):
    app.config["WHATSAPP_APP_SECRET"] = ""
    response = _post(client, app, _payload())
    assert response.status_code == 403
    mock_process.assert_not_called()


@patch("app.routes.whatsapp.process_incoming_message")
def test_signed_payload_accepted(mock_process, client, app):
    mock_process.return_value = True
    response = _post(client, app, _payload())
    assert response.status_code == 200
    mock_process.assert_called_once_with(
        from_number="1234567890", text_body="I want to buy a house"
    )


@patch("app.routes.whatsapp.process_incoming_message")
def test_duplicate_message_id_processed_once(mock_process, client, app):
    mock_process.return_value = True
    payload = _payload(msg_id="wamid.dup-1")

    first = _post(client, app, payload)
    second = _post(client, app, payload)

    assert first.status_code == 200
    assert second.status_code == 200
    mock_process.assert_called_once()

    with app.app_context():
        assert db.session.get(ProcessedMessage, "wamid.dup-1") is not None


@patch("app.routes.whatsapp.process_incoming_message")
def test_distinct_message_ids_both_processed(mock_process, client, app):
    mock_process.return_value = True

    _post(client, app, _payload(msg_id="wamid.a", text="first"))
    _post(client, app, _payload(msg_id="wamid.b", text="second"))

    assert mock_process.call_count == 2


@patch("app.routes.whatsapp.process_incoming_message")
def test_rejected_payload_does_not_claim_message_id(mock_process, client, app):
    payload = _payload(msg_id="wamid.retry-after-bad-sig")
    _post(client, app, payload, sign=False)

    with app.app_context():
        assert db.session.get(ProcessedMessage, "wamid.retry-after-bad-sig") is None

    # A later, properly signed delivery of the same message is processed.
    mock_process.return_value = True
    response = _post(client, app, payload)
    assert response.status_code == 200
    mock_process.assert_called_once()
