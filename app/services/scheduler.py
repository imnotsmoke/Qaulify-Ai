"""
APScheduler task definitions.

Handles recurring background jobs:
- Post-viewing follow-ups (1-hour and 3-day WhatsApp check-ins)
- Follow-up message dispatch for leads in 'follow_up' status
- Lead re-engagement checks
- Expired viewing cleanup

``schedule_jobs(app)`` is called from the application factory once the
scheduler has been initialised.
"""
import logging
from datetime import datetime, timedelta, timezone

from flask import Flask, current_app

from app.models import db, Lead
from app.services.follow_up_service import FollowUpService
from app.services.whatsapp_service import WhatsAppService
from app.utils import templates

logger = logging.getLogger(__name__)

# How often the post-viewing follow-up job runs.
FOLLOW_UP_INTERVAL_MINUTES = 15


def schedule_jobs(app: Flask) -> None:
    """
    Register all recurring jobs with the application's APScheduler instance.

    Call this during app startup after the scheduler is initialised.
    """
    scheduler = app.scheduler

    # Post-viewing follow-ups (1 hour / 3 days after the viewing)
    scheduler.add_job(
        func=lambda: check_post_viewing_follow_ups(app),
        trigger="interval",
        minutes=FOLLOW_UP_INTERVAL_MINUTES,
        id="post_viewing_follow_ups",
        name="Post-viewing WhatsApp follow-ups (1 hour / 3 day)",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
        misfire_grace_time=300,
    )

    # Check for follow-ups every hour
    scheduler.add_job(
        func=lambda: send_follow_ups(app),
        trigger="interval",
        hours=1,
        id="send_follow_ups",
        name="Send follow-up messages to stale leads",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    # Clean up stale conversations daily
    scheduler.add_job(
        func=lambda: cleanup_stale_leads(app),
        trigger="interval",
        hours=24,
        id="cleanup_stale_leads",
        name="Clean up stale / expired leads",
        replace_existing=True,
        coalesce=True,
        max_instances=1,
    )

    logger.info("Scheduled background jobs registered")


def check_post_viewing_follow_ups(app: Flask) -> dict:
    """
    Run one pass of the post-viewing follow-up scheduler.

    Sends the 1-hour check-in for viewings that finished about an hour ago and
    the 3-day check-in for viewings three days old that the lead has not
    replied to. Idempotent: each stage is sent at most once per lead.
    """
    with app.app_context():
        try:
            return FollowUpService().check_and_send_follow_ups()
        except Exception as exc:
            logger.error("Post-viewing follow-up job failed: %s", exc, exc_info=True)
            db.session.rollback()
            return {"error": str(exc)}


def send_follow_ups(app: Flask) -> None:
    """
    Send follow-up messages to leads who have been idle.

    Leads with qualification_status='follow_up' who haven't received
    a follow-up in the last 24 hours get an automated check-in message.
    """
    with app.app_context():
        cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
        leads = Lead.query.filter(
            Lead.qualification_status == "follow_up",
            Lead.follow_up_sent == False,
            Lead.updated_at <= cutoff,
        ).all()

        logger.info("Found %d leads due for follow-up", len(leads))

        wa_service = WhatsAppService(
            token=current_app.config.get("WHATSAPP_TOKEN", ""),
            phone_number_id=current_app.config.get("WHATSAPP_PHONE_NUMBER_ID", ""),
        )

        for lead in leads:
            try:
                body = templates.follow_up(lead.name or "there")
                sent = wa_service.send_text(to=lead.phone, body=body)

                # The idle-lead nudge is single-shot: mark it either way so a
                # broken number is not retried every hour. Failures are logged
                # for the agent to pick up.
                lead.follow_up_sent = True
                lead.follow_up_last_sent_at = datetime.now(timezone.utc)
                db.session.commit()

                if sent:
                    logger.info("Follow-up dispatched for lead %s", lead.id)
                else:
                    logger.error(
                        "Follow-up for lead %s could not be delivered", lead.id
                    )
            except Exception as e:
                logger.error("Failed to send follow-up for lead %s: %s", lead.id, str(e))
                db.session.rollback()


def cleanup_stale_leads(app: Flask) -> None:
    """
    Archive or mark leads that have been inactive for > 7 days.
    """
    with app.app_context():
        cutoff = datetime.now(timezone.utc) - timedelta(days=7)
        stale = Lead.query.filter(
            Lead.updated_at <= cutoff,
            Lead.qualification_status.in_(["new", "qualifying"]),
        ).all()

        logger.info("Found %d stale leads to clean up", len(stale))

        for lead in stale:
            lead.qualification_status = "follow_up"
            db.session.commit()
            logger.info("Lead %s moved to follow_up (stale)", lead.id)
