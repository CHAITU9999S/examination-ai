from sqlalchemy import tuple_
from sqlalchemy.orm import defer, selectinload

from datetime import datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from app.database import SessionLocal
from app.models import Answer, Exam, ExamAssignment, ExamSession, ExamBlockRequest, ProctorEvent
from app.services.exam_config import normalize_to_naive_utc
from app.services.evaluation_service import evaluate_exam_session
from app.services.ai_grading_queue import process_ai_grading_jobs
from app.services.result_publication import process_due_exam_result_publications
from app.services.paper_pool_service import allocate_exam_papers_to_students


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
        stale_sessions = db.query(ExamSession).options(
            selectinload(ExamSession.exam), defer(ExamSession.face_capture_data)
        ).filter(
            ExamSession.status == "in_progress",
            ExamSession.is_paused.is_(False),
        ).with_for_update(skip_locked=True).all()
        active_answer_pairs = []
        for candidate in stale_sessions:
            selected_ids = candidate.selected_question_ids or []
            question_index = int(candidate.current_question_index or 0)
            if 0 <= question_index < len(selected_ids):
                active_answer_pairs.append((candidate.id, selected_ids[question_index]))
        active_answers_by_pair = {}
        for offset in range(0, len(active_answer_pairs), 500):
            pair_batch = active_answer_pairs[offset:offset + 500]
            answer_rows = db.query(Answer).filter(
                tuple_(Answer.session_id, Answer.question_id).in_(pair_batch)
            ).with_for_update().all()
            active_answers_by_pair.update({
                (answer.session_id, answer.question_id): answer
                for answer in answer_rows
            })

        for session in stale_sessions:
            # Exams without proctoring do not open a heartbeat socket, so
            # their missing heartbeat must never be treated as a disconnect.
            if session.exam is not None and not session.exam.proctoring_enabled:
                continue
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
            selected_ids = session.selected_question_ids or []
            question_index = int(session.current_question_index or 0)
            if 0 <= question_index < len(selected_ids):
                active_answer = active_answers_by_pair.get(
                    (session.id, selected_ids[question_index])
                )
                if active_answer is not None and active_answer.question_started_at is not None:
                    question_started_at = normalize_to_naive_utc(active_answer.question_started_at)
                    elapsed = max(0, int((pause_detected_at - question_started_at).total_seconds()))
                    active_answer.question_elapsed_seconds = max(
                        0, int(active_answer.question_elapsed_seconds or 0)
                    ) + elapsed
                    active_answer.question_started_at = None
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

        # Active attempts retain their individual duration. Paused attempts
        # follow the configured rule that they must resume before availability ends.
        paused_sessions = db.query(ExamSession).options(
            selectinload(ExamSession.exam), defer(ExamSession.face_capture_data)
        ).filter(
            ExamSession.status == "in_progress",
            ExamSession.is_paused.is_(True),
        ).with_for_update(skip_locked=True).all()
        paused_session_ids = [session.id for session in paused_sessions]
        latest_block_by_session = {}
        if paused_session_ids:
            block_rows = db.query(ExamBlockRequest).filter(
                ExamBlockRequest.session_id.in_(paused_session_ids)
            ).order_by(
                ExamBlockRequest.session_id.asc(),
                ExamBlockRequest.created_at.desc(),
                ExamBlockRequest.id.desc(),
            ).all()
            for block in block_rows:
                latest_block_by_session.setdefault(block.session_id, block)

        paused_auto_submitted_ids = []
        for session in paused_sessions:
            latest_block_request = latest_block_by_session.get(session.id)
            if latest_block_request is not None and (
                latest_block_request.status in {"pending", "access_denied", "exam_expired"}
                or (
                    latest_block_request.status == "access_given"
                    and (session.last_heartbeat_signals or {}).get("pause_reason") == "suspicious_activity_block"
                )
            ):
                # Do not auto-submit or expire a blocked attempt while it awaits
                # examiner review or the student's post-unblock resumption.
                continue
            paused_at = normalize_to_naive_utc(session.paused_at)
            expires_at = normalize_to_naive_utc(session.expires_at)
            exam_end = normalize_to_naive_utc(session.exam.end_time) if session.exam else None
            if expires_at is not None and paused_at is not None and expires_at <= paused_at:
                # The allocated clock had reached zero by the time the pause
                # was recorded. A disconnect must not prevent auto-submission.
                session.status = "submitted"
                session.submitted_at = now
                session.is_paused = False
                session.paused_at = None
                session.exam_token_refresh_hash = None
                paused_auto_submitted_ids.append(session.id)
                db.add(ProctorEvent(
                    session_id=session.id,
                    event_type="pause_expired",
                    description="The allocated examination time had already expired when the pause was recorded. The system automatically submitted the attempt.",
                    suspicion_points=0,
                    cumulative_suspicion_score=float(session.suspicion_score or 0),
                    created_at=now,
                ))
            elif exam_end is not None and now >= exam_end:
                session.status = "expired"
                session.exam_token_refresh_hash = None
                db.add(ProctorEvent(
                    session_id=session.id,
                    event_type="pause_expired",
                    description="The paused examination expired because its availability window closed. The attempt can no longer be resumed.",
                    suspicion_points=0,
                    cumulative_suspicion_score=float(session.suspicion_score or 0),
                    created_at=now,
                ))
        db.commit()

        for session_id in paused_auto_submitted_ids:
            try:
                evaluate_exam_session(db, session_id)
            except Exception as error:
                db.rollback()
                print(
                    f"Automatic evaluation failed for paused session {session_id}:",
                    str(error),
                )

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
            # No sessions need auto-submission, but a completed cohort may
            # still be waiting for its common publication deadline.
            process_due_exam_result_publications(db, now=now)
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

        # Submit and evaluate sessions expiring at this instant before
        # deciding which students belong to the publication cohort.
        process_due_exam_result_publications(db, now=now)

    except Exception as error:
        db.rollback()

        print(
            "Exam scheduler error:",
            str(error)
        )

    finally:
        db.close()


def allocate_due_exam_papers():
    """Allocate papers to every active assignee when a published schedule opens.

    The operation is idempotent: saved papers are preserved, and only missing
    unstarted sessions receive a paper. A row lock serializes allocation for
    each examination so concurrent scheduler instances cannot duplicate papers.
    """
    if SessionLocal is None:
        return
    db = SessionLocal()
    try:
        now = datetime.utcnow()
        due_exams = db.query(Exam).filter(
            Exam.published_at.isnot(None),
            Exam.start_time.isnot(None),
            Exam.start_time <= now,
            Exam.end_time.isnot(None),
            Exam.end_time > now,
        ).order_by(Exam.id.asc()).all()
        if not due_exams:
            return

        for candidate in due_exams:
            exam = db.query(Exam).filter(
                Exam.id == candidate.id
            ).with_for_update().first()
            if exam is None:
                continue
            student_ids = [row[0] for row in db.query(
                ExamAssignment.student_id
            ).filter(
                ExamAssignment.exam_id == exam.id,
                ExamAssignment.is_active.is_(True),
            ).order_by(ExamAssignment.student_id.asc()).all()]
            if not student_ids:
                continue
            try:
                # Build and persist the complete valid paper pool, then
                # randomly allocate one unique paper to every active student.
                # Do not use the legacy per-student preparation path here: it
                # leaves the persistent pool empty until a student enters.
                allocate_exam_papers_to_students(exam, db, student_ids)
                db.commit()
            except ValueError as error:
                db.rollback()
                print(
                    f"Could not allocate papers for examination {exam.id} "
                    f"at scheduled start: {error}"
                )
    except Exception as error:
        db.rollback()
        print("Scheduled examination paper allocation error:", str(error))
    finally:
        db.close()


def start_exam_scheduler():
    """
    Starts the background scheduler.
    """

    if scheduler.running:
        return

    scheduler.add_job(
        allocate_due_exam_papers,
        trigger="interval",
        seconds=10,
        id="scheduled_exam_paper_allocation",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )

    scheduler.add_job(
        submit_expired_exam_sessions,
        trigger="interval",
        seconds=10,
        id="automatic_exam_submission",
        replace_existing=True,
        max_instances=1,
        coalesce=True
    )

    scheduler.add_job(
        process_ai_grading_jobs,
        trigger="interval",
        seconds=10,
        id="durable_ai_grading_queue",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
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
                
