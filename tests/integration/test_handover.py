"""Tests that the bot stops replying once an agent has taken over."""
from unittest.mock import patch

from app.models import db, Conversation
from app.services.message_handler import process_incoming_message


@patch("app.services.message_handler.AIService")
@patch("app.services.message_handler.WhatsAppService")
@patch("app.services.message_handler.human_delay")
def test_no_reply_during_agent_handover(mock_delay, mock_wa, mock_ai, app, sample_lead, sample_conversation):
    with app.app_context():
        conv = db.session.get(Conversation, sample_conversation.id)
        conv.session_state = "agent_handover"
        db.session.commit()

        result = process_incoming_message(sample_lead.phone, "Hello, anyone there?")

        assert result is False
        mock_ai.return_value.chat_with_functions.assert_not_called()
        mock_wa.return_value.send_text.assert_not_called()
        mock_delay.assert_not_called()

        conv = db.session.get(Conversation, sample_conversation.id)
        assert conv.session_state == "agent_handover"
        # The message is still stored so the human agent can see it.
        assert len(conv.messages) == 1
        assert conv.messages[0]["role"] == "user"
        assert conv.messages[0]["content"] == "Hello, anyone there?"


@patch("app.services.message_handler.AIService")
@patch("app.services.message_handler.WhatsAppService")
@patch("app.services.message_handler.human_delay")
def test_bot_still_replies_when_not_in_handover(mock_delay, mock_wa, mock_ai, app, sample_lead, sample_conversation):
    with app.app_context():
        mock_ai.return_value.chat_with_functions.return_value = ("Hi there!", None)
        mock_wa.return_value.send_text.return_value = True

        result = process_incoming_message(sample_lead.phone, "Hello")

        assert result is True
        mock_ai.return_value.chat_with_functions.assert_called_once()
        mock_wa.return_value.send_text.assert_called_once()
