"""Tests for the post-viewing follow-up scheduler."""
from datetime import datetime, timedelta, timezone

from app.models import Lead, db
from app.services.follow_up_service import (
    STAGE_1_HOUR,
    STAGE_3_DAY,
    FollowUpService,
    record_follow_up_response,
)


class FakeWhatsApp:
    """Records messages instead of calling the WhatsApp Cloud API."""

    def __init__(self, ok: bool = True):
        self.ok = ok
        self.sent = []

    def send_text(self, to: str, body: str) -> bool:
        self.sent.append({"to": to, "body": body})
        return self.ok


def _make_lead(phone: str, hours_ago: float) -> Lead:
    viewing = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=hours_ago)
    lead = Lead(
        phone=phone,
        name="Jane Doe",
        viewing_booked=True,
        viewing_date=viewing,
    )
    db.session.add(lead)
    db.session.commit()
    return lead


def test_sends_one_hour_follow_up(app):
    with app.app_context():
        lead = _make_lead("1000000001", hours_ago=2)
        wa = FakeWhatsApp()

        stats = FollowUpService(whatsapp=wa).check_and_send_follow_ups()

        db.session.refresh(lead)
        assert stats[STAGE_1_HOUR] == 1
        assert len(wa.sent) == 1
        assert wa.sent[0]["to"] == "1000000001"
        assert "Loved It" in wa.sent[0]["body"]
        assert lead.follow_up_1h_sent is True
        assert lead.follow_up_stage == STAGE_1_HOUR
        assert lead.follow_up_sent is True


def test_no_follow_up_before_viewing_plus_one_hour(app):
    with app.app_context():
        lead = _make_lead("1000000002", hours_ago=0.25)
        wa = FakeWhatsApp()

        FollowUpService(whatsapp=wa).check_and_send_follow_ups()

        db.session.refresh(lead)
        assert wa.sent == []
        assert not lead.follow_up_1h_sent


def test_three_day_follow_up_after_no_response(app):
    with app.app_context():
        lead = _make_lead("1000000003", hours_ago=24 * 4)
        wa = FakeWhatsApp()

        stats = FollowUpService(whatsapp=wa).check_and_send_follow_ups()

        db.session.refresh(lead)
        assert stats[STAGE_3_DAY] == 1
        assert len(wa.sent) == 1
        # The stale 1-hour nudge is marked as covered, not sent.
        assert lead.follow_up_1h_sent is True
        assert lead.follow_up_3d_sent is True
        assert lead.follow_up_stage == STAGE_3_DAY


def test_three_day_follow_up_skipped_when_lead_replied(app):
    with app.app_context():
        lead = _make_lead("1000000004", hours_ago=24 * 4)
        lead.follow_up_1h_sent = True
        lead.follow_up_stage = STAGE_1_HOUR
        lead.follow_up_response = "Loved It"
        db.session.commit()
        wa = FakeWhatsApp()

        FollowUpService(whatsapp=wa).check_and_send_follow_ups()

        db.session.refresh(lead)
        assert wa.sent == []
        assert not lead.follow_up_3d_sent


def test_follow_up_is_not_sent_twice(app):
    with app.app_context():
        _make_lead("1000000005", hours_ago=2)
        wa = FakeWhatsApp()
        service = FollowUpService(whatsapp=wa)

        service.check_and_send_follow_ups()
        service.check_and_send_follow_ups()
        service.check_and_send_follow_ups()

        assert len(wa.sent) == 1


def test_failed_send_is_retried_and_not_marked_sent(app):
    with app.app_context():
        lead = _make_lead("1000000006", hours_ago=2)
        wa = FakeWhatsApp(ok=False)
        service = FollowUpService(whatsapp=wa)

        service.check_and_send_follow_ups()
        db.session.refresh(lead)
        assert wa.sent  # attempted
        assert lead.follow_up_1h_sent is False
        assert lead.follow_up_1h_attempts == 1

        service.check_and_send_follow_ups()
        db.session.refresh(lead)
        assert lead.follow_up_1h_attempts == 2
        assert lead.follow_up_1h_sent is False


def test_lead_without_viewing_date_is_ignored(app):
    with app.app_context():
        lead = Lead(phone="1000000007", name="No Viewing")
        db.session.add(lead)
        db.session.commit()
        wa = FakeWhatsApp()

        FollowUpService(whatsapp=wa).check_and_send_follow_ups()

        assert wa.sent == []


def test_record_follow_up_response(app):
    with app.app_context():
        lead = _make_lead("1000000008", hours_ago=2)
        FollowUpService(whatsapp=FakeWhatsApp()).check_and_send_follow_ups()

        assert record_follow_up_response("1000000008", "Loved It") is True

        db.session.refresh(lead)
        assert lead.follow_up_response == "Loved It"
