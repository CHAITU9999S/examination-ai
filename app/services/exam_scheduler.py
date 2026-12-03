
from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from app.database import SessionLocal
from app.models import ExamSession, ProctorEvent
from app.services.exam_config import normalize_to_naive_utc
from app.services.evaluation_service import evaluate_exam_session


scheduler = BackgroundScheduler(
    timezone="UTC"
)


def submit_expired_exam_sessions():
    """
    Automatically submits all exam sessions
    whose server-side deadline has expired.

    Database row locking helps prevent conflicts
    with manual submission and answer-saving requests.
    """

    if SessionLocal is None:
        return

    db = SessionLocal()

    try:
        now = datetime.utcnow()

        # Recover missed disconnect callbacks after a backend outage. A
        # 30-second heartbeat lease is the server's detection time, not an
        # assertion of the exact moment the student's network failed.
        heartbeat_cutoff = now - timedelta(seconds=30)
        stale_sessions = db.query(ExamSession).filter(
            ExamSession.status == "in_progress",
            ExamSession.is_paused.is_(False),
        ).with_for_update(skip_locked=True).all()
        for session in stale_sessions:
            heartbeat_anchor = (
                normalize_to_naive_utc(session.last_heartbeat_at)
                or normalize_to_naive_utc(session.started_at)
            )
            if heartbeat_anchor is None or heartbeat_anchor > heartbeat_cutoff:
                continue
            pause_detected_at = heartbeat_anchor + timedelta(seconds=30)
            exam_end = normalize_to_naive_utc(session.exam.end_time) if session.exam else None
            if exam_end is not None and now >= exam_end:
                session.status = "expired"
                session.exam_token_refresh_hash = None
                continue
            if session.expires_at is not None and normalize_to_naive_utc(session.expires_at) <= pause_detected_at:
                # The allocated clock had already reached zero before the
                # heartbeat lease expired; leave it active for auto-submit below.
                continue
            session.is_paused = True
            session.paused_at = pause_detected_at
            metadata = dict(session.last_heartbeat_signals or {})
            metadata.update({
                "pause_reason": "network_disconnect",
                "pause_detected_at": pause_detected_at.isoformat(),
                "pause_detection_method": "heartbeat_lease_timeout",
                "heartbeat_lease_seconds": 30,
            })
            session.last_heartbeat_signals = metadata
            db.add(ProctorEvent(
                session_id=session.id,
                event_type="network_disconnect",
                description="No exam heartbeat was received for 30 seconds. The session was paused at the heartbeat lease timeout; this is the detection time, not the exact disconnect time.",
                suspicion_points=0,
                cumulative_suspicion_score=float(session.suspicion_score or 0),
                created_at=pause_detected_at,
            ))
        db.commit()

        # Paused attempts expire when the availability window closes.
        paused_sessions = db.query(ExamSession).filter(
            ExamSession.status == "in_progress",
            ExamSession.is_paused.is_(True),
        ).with_for_update(skip_locked=True).all()
        for session in paused_sessions:
            exam_end = normalize_to_naive_utc(session.exam.end_time) if session.exam else None
            if exam_end is not None and now >= exam_end:
                session.status = "expired"
                session.exam_token_refresh_hash = None
        db.commit()

        expired_sessions = db.query(
            ExamSession
        ).filter(
            ExamSession.status == "in_progress",
            ExamSession.is_paused.is_(False),
            ExamSession.expires_at.isnot(None),
            ExamSession.expires_at <= now
        ).with_for_update(
            skip_locked=True
        ).all()

        if not expired_sessions:
            return

        expired_session_ids = [
            session.id
            for session in expired_sessions
        ]

        submitted_count = 0

        for session in expired_sessions:

            # Recheck after acquiring the row lock.
            if (
                session.status == "in_progress"
                and not session.is_paused
                and session.expires_at is not None
                and session.expires_at <= now
            ):
                session.status = "submitted"
                session.submitted_at = now
                submitted_count += 1

        if submitted_count:
            db.commit()

            print(
                f"Automatically submitted "
                f"{submitted_count} expired exam session(s)."
            )

            # Objective answers are evaluated immediately after the
            # server-side timer submits each session. Subjective answers
            # remain pending for examiner review.
            for session_id in expired_session_ids:
                try:
                    evaluate_exam_session(
                        db,
                        session_id,
                    )
                except Exception as error:
                    db.rollback()
                    print(
                        f"Automatic evaluation failed for session "
                        f"{session_id}:",
                        str(error),
                    )

    except Exception as error:
        db.rollback()

        print(
            "Exam scheduler error:",
            str(error)
        )

    finally:
        db.close()


def start_exam_scheduler():
    """
    Starts the background scheduler.
    """

    if scheduler.running:
        return

    scheduler.add_job(
        submit_expired_exam_sessions,
        trigger="interval",
        seconds=10,
        id="automatic_exam_submission",
        replace_existing=True,
        max_instances=1,
        coalesce=True
    )

    scheduler.start()

    print("Exam submission scheduler started.")


def stop_exam_scheduler():
    """
    Stops the background scheduler.
    """

    if scheduler.running:
        scheduler.shutdown(wait=False)

        print("Exam submission scheduler stopped.")
                
