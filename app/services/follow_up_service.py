"""
Post-viewing follow-up automation.

Two automated WhatsApp check-ins are sent after a property viewing:

- ``1_hour``  — about one hour after ``Lead.viewing_date``
- ``3_day``   — three days after the viewing, only if the lead has not replied

Each stage is tracked on the lead itself (``follow_up_1h_sent`` /
``follow_up_3d_sent``) and claimed with a single atomic UPDATE before the
message is dispatched, so a lead is never messaged twice for the same stage —
even when the job overlaps, runs late, or runs in several workers at once.
"""
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from flask import current_app
from sqlalchemy import func, or_, update

from app.models import Lead, db
from app.services.whatsapp_service import WhatsAppService

logger = logging.getLogger(__name__)

STAGE_1_HOUR = "1_hour"
STAGE_3_DAY = "3_day"
STAGES = (STAGE_1_HOUR, STAGE_3_DAY)

# Timing
FIRST_FOLLOW_UP_AFTER = timedelta(hours=1)
SECOND_FOLLOW_UP_AFTER = timedelta(days=3)
# A viewing older than this is not worth chasing any more.
MAX_FOLLOW_UP_AGE = timedelta(days=14)
# Give up after this many failed dispatches for a stage (avoids retry spam).
MAX_SEND_ATTEMPTS = 3

STAGE_DELAY = {
    STAGE_1_HOUR: FIRST_FOLLOW_UP_AFTER,
    STAGE_3_DAY: SECOND_FOLLOW_UP_AFTER,
}

STAGE_SENT_FLAG = {
    STAGE_1_HOUR: "follow_up_1h_sent",
    STAGE_3_DAY: "follow_up_3d_sent",
}

STAGE_ATTEMPTS_FIELD = {
    STAGE_1_HOUR: "follow_up_1h_attempts",
    STAGE_3_DAY: "follow_up_3d_attempts",
}

# Varied 3-day check-ins, so leads do not get an identical message to the
# 1-hour one. Chosen deterministically per lead.
THREE_DAY_MESSAGES = (
    "Hi {name}! Just checking in on the property you viewed a few days ago — "
    "still interested, or would you like to see something similar?",
    "Hey {name}, following up on your viewing earlier this week. Any questions "
    "about the place? Happy to arrange a second look.",
    "Hi {name}, hope your week is going well! Are you still thinking about the "
    "property you saw? I can send you a couple of similar listings.",
    "{name}, a quick nudge on your viewing — would you like me to hold another "
    "slot so you can see it again?",
)


def _utcnow() -> datetime:
    """Current time, timezone-aware."""
    return datetime.now(timezone.utc)


def _naive_utc(value: datetime) -> datetime:
    """Normalise a datetime to naive UTC for safe comparison."""
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class FollowUpService:
    """Finds viewings that are due a follow-up and sends the WhatsApp message."""

    def __init__(self, whatsapp: Optional[WhatsAppService] = None):
        self._whatsapp = whatsapp

    # -- WhatsApp ---------------------------------------------------------
    @property
    def whatsapp(self) -> WhatsAppService:
        """Lazily build the WhatsApp client from the current app config."""
        if self._whatsapp is None:
            self._whatsapp = WhatsAppService(
                token=current_app.config.get("WHATSAPP_TOKEN", ""),
                phone_number_id=current_app.config.get("WHATSAPP_PHONE_NUMBER_ID", ""),
            )
        return self._whatsapp

    # -- Entry point ------------------------------------------------------
    def check_and_send_follow_ups(self, now: Optional[datetime] = None) -> dict:
        """
        Send every follow-up that is due right now.

        Returns a small stats dict for logging/monitoring.
        """
        now = now or _utcnow()
        now_naive = _naive_utc(now)
        stats = {"checked": 0, STAGE_1_HOUR: 0, STAGE_3_DAY: 0, "failed": 0, "skipped": 0}

        candidates = Lead.query.filter(Lead.viewing_date.isnot(None)).all()
        logger.info("Checking %d lead(s) with a viewing date for follow-ups", len(candidates))

        for lead in candidates:
            due_stages = [
                stage
                for stage in STAGES
                if self._is_due(lead, stage, now_naive) and self._stage_pending(lead, stage)
            ]
            if not due_stages:
                continue

            stats["checked"] += 1

            # If several stages are overdue (e.g. the app was down), send only
            # the most advanced one and mark the earlier ones as covered, so
            # the lead does not get two messages at once.
            stage = due_stages[-1]
            for superseded in due_stages[:-1]:
                self._mark_superseded(lead, superseded)
                stats["skipped"] += 1

            if self.send_follow_up(lead, stage, now=now):
                stats[stage] += 1
            else:
                stats["failed"] += 1

        logger.info("Post-viewing follow-up run: %s", stats)
        return stats

    def send_follow_up(
        self, lead: Lead, stage: str, now: Optional[datetime] = None
    ) -> bool:
        """
        Send one follow-up stage to a lead.

        ``stage`` is ``'1_hour'`` or ``'3_day'``. Returns True only when the
        message was accepted by WhatsApp; on failure the stage stays pending
        so the next run retries (up to ``MAX_SEND_ATTEMPTS``).
        """
        if stage not in STAGES:
            raise ValueError(f"Unknown follow-up stage: {stage}")

        now = now or _utcnow()

        # Atomic claim: only one worker ever gets past this point per stage.
        if not self._claim(lead, stage):
            logger.info(
                "Follow-up '%s' for lead %s already sent or claimed — skipping",
                stage,
                lead.id,
            )
            return False

        body = self.build_message(lead, stage)
        sent = bool(self.whatsapp.send_text(to=lead.phone, body=body))

        if not sent:
            logger.warning(
                "Follow-up '%s' to lead %s failed to send — will retry", stage, lead.id
            )
            return False

        setattr(lead, STAGE_SENT_FLAG[stage], True)
        lead.follow_up_stage = stage
        lead.follow_up_last_sent_at = now
        if stage == STAGE_1_HOUR:
            # Legacy flag kept in sync for the agent dashboard / API.
            lead.follow_up_sent = True
        db.session.commit()

        logger.info("Follow-up '%s' sent to lead %s", stage, lead.id)
        return True

    # -- Messages ---------------------------------------------------------
    def build_message(self, lead: Lead, stage: str) -> str:
        """Render the WhatsApp body for a stage."""
        name = (lead.name or "").strip().split(" ")[0] or "there"
        agency = current_app.config.get("AGENCY_NAME", "QualifyAI Realty")

        if stage == STAGE_1_HOUR:
            return (
                f"Hi {name}! Hope the viewing went well 🏡\n\n"
                "How are you feeling about the place?\n\n"
                "❤️ Loved It\n"
                "👍 Interested\n"
                "🤔 Deciding\n"
                "👎 Not For Me\n\n"
                "Just reply with the one that fits and I'll take it from there.\n\n"
                f"— {agency}"
            )

        # 3-day check-in: deterministic pick so a given lead always gets the
        # same wording (no accidental repeats on retry).
        digest = hashlib.sha256(str(lead.id).encode("utf-8")).hexdigest()
        template = THREE_DAY_MESSAGES[int(digest, 16) % len(THREE_DAY_MESSAGES)]
        return template.format(name=name) + f"\n\n— {agency}"

    # -- Internal helpers -------------------------------------------------
    def _is_due(self, lead: Lead, stage: str, now_naive: datetime) -> bool:
        """True when the stage's due time has passed and is not ancient."""
        if lead.viewing_date is None:
            return False
        due_at = _naive_utc(lead.viewing_date) + STAGE_DELAY[stage]
        if due_at > now_naive:
            return False
        return (now_naive - due_at) <= MAX_FOLLOW_UP_AGE

    def _stage_pending(self, lead: Lead, stage: str) -> bool:
        """True when this stage still has to be sent for this lead."""
        if getattr(lead, STAGE_SENT_FLAG[stage]):
            return False
        attempts = getattr(lead, STAGE_ATTEMPTS_FIELD[stage]) or 0
        if attempts >= MAX_SEND_ATTEMPTS:
            return False
        if stage == STAGE_3_DAY and (lead.follow_up_response or "").strip():
            # The lead replied — no need to chase them again.
            return False
        return True

    def _claim(self, lead: Lead, stage: str) -> bool:
        """
        Atomically claim a stage for dispatch.

        Increments the attempt counter and returns True only if this caller
        won the claim; the WHERE clause guarantees a single winner even with
        concurrent workers.
        """
        flag = getattr(Lead, STAGE_SENT_FLAG[stage])
        attempts_col = getattr(Lead, STAGE_ATTEMPTS_FIELD[stage])

        conditions = [
            Lead.id == lead.id,
            or_(flag.is_(None), flag.is_(False)),
            func.coalesce(attempts_col, 0) < MAX_SEND_ATTEMPTS,
        ]
        if stage == STAGE_3_DAY:
            conditions.append(
                or_(Lead.follow_up_response.is_(None), Lead.follow_up_response == "")
            )

        result = db.session.execute(
            update(Lead)
            .where(*conditions)
            .values({STAGE_ATTEMPTS_FIELD[stage]: func.coalesce(attempts_col, 0) + 1})
            .execution_options(synchronize_session=False)
        )
        db.session.commit()
        return result.rowcount == 1

    def _mark_superseded(self, lead: Lead, stage: str) -> None:
        """Mark an overdue stage as covered without sending it."""
        setattr(lead, STAGE_SENT_FLAG[stage], True)
        db.session.commit()
        logger.info(
            "Follow-up '%s' for lead %s superseded by a later stage — not sent",
            stage,
            lead.id,
        )


def record_follow_up_response(phone: str, text: str) -> bool:
    """
    Record a lead's reply to a follow-up (e.g. "❤️ Loved It").

    Called from the WhatsApp webhook; returns True when a lead with a
    follow-up history was found and updated.
    """
    if not phone:
        return False
    lead = Lead.query.filter_by(phone=phone).first()
    if lead is None:
        return False
    if not (lead.follow_up_stage or lead.follow_up_1h_sent or lead.follow_up_3d_sent):
        return False

    lead.follow_up_response = (text or "").strip()[:255]
    db.session.commit()
    logger.info("Recorded follow-up response from lead %s: %s", lead.id, lead.follow_up_response)
    return True
