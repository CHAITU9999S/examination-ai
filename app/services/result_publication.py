"""Cohort result publication rules shared by every examination source type."""

from datetime import datetime, timedelta

from sqlalchemy import func

from app.models import Exam, ExamAssignment, ExamBlockRequest, ExamSession, Result
from app.services.exam_config import normalize_to_naive_utc


COMPLETED_SESSION_STATUSES = {"submitted", "auto_submitted"}


def result_publication_deadline(exam: Exam):
    """Return the common publication instant: schedule end plus exam duration."""
    end_time = normalize_to_naive_utc(exam.end_time)
    if end_time is None or exam.duration_minutes is None:
        return None
    return end_time + timedelta(minutes=int(exam.duration_minutes))


def _is_integrity_disqualified(session: ExamSession) -> bool:
    metadata = session.last_heartbeat_signals if isinstance(session.last_heartbeat_signals, dict) else {}
    decision = metadata.get("integrity_decision")
    return isinstance(decision, dict) and decision.get("decision") == "disqualify"


def maybe_publish_exam_results(db, exam_id: int, now: datetime | None = None):
    """Publish one cohort together when the applicable completion conditions hold.

    Before the common deadline, every active assigned student must have submitted
    and every paper must be fully evaluated. At/after the deadline, only submitted
    attempts are included; all included papers must be fully evaluated. This keeps
    the same rule for AI-only, Examiner-only, and combined examinations.
    """
    now = now or datetime.utcnow()
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        return {"published": 0, "reason": "exam_not_found"}

    assignments = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.is_active.is_(True),
    ).all()
    if not assignments:
        return {"published": 0, "reason": "no_active_assignments"}

    student_ids = {item.student_id for item in assignments}
    sessions = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id.in_(student_ids),
    ).order_by(ExamSession.id.asc()).all()
    latest_by_student = {}
    for session in sessions:
        latest_by_student[session.student_id] = session

    completed = [
        latest_by_student[student_id]
        for student_id in student_ids
        if student_id in latest_by_student
        and latest_by_student[student_id].status in COMPLETED_SESSION_STATUSES
        and latest_by_student[student_id].submitted_at is not None
        and not _is_integrity_disqualified(latest_by_student[student_id])
    ]

    deadline = result_publication_deadline(exam)
    deadline_reached = deadline is not None and now >= deadline
    # A student who has exhausted all three permitted unblock grants is in a
    # terminal blocked state. They cannot submit an attempt, so do not let
    # that student hold the rest of the cohort's publication indefinitely.
    grant_counts = dict(
        db.query(
            ExamBlockRequest.student_id,
            func.count(ExamBlockRequest.id),
        ).filter(
            ExamBlockRequest.exam_id == exam_id,
            ExamBlockRequest.student_id.in_(student_ids),
            ExamBlockRequest.status == "access_given",
        ).group_by(ExamBlockRequest.student_id).all()
    )
    latest_block_by_student = {}
    block_requests = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.exam_id == exam_id,
        ExamBlockRequest.student_id.in_(student_ids),
        ExamBlockRequest.status.in_(("pending", "access_denied", "exam_expired", "permanently_blocked")),
    ).order_by(
        ExamBlockRequest.id.asc()
    ).all()
    for request in block_requests:
        latest_block_by_student[request.student_id] = request

    permanently_blocked_ids = {
        student_id
        for student_id, request in latest_block_by_student.items()
        if grant_counts.get(student_id, 0) >= 2
        and student_id in latest_by_student
        and latest_by_student[student_id].submitted_at is None
        and latest_by_student[student_id].status not in COMPLETED_SESSION_STATUSES
    }
    all_assigned_final = len(completed) + len(permanently_blocked_ids) == len(student_ids)

    if not deadline_reached and not all_assigned_final:
        return {"published": 0, "reason": "waiting_for_all_assigned_students"}

    if not completed:
        return {"published": 0, "reason": "no_completed_attempts"}

    results_by_session = {
        result.session_id: result
        for result in db.query(Result).filter(
            Result.session_id.in_([session.id for session in completed])
        ).all()
    }
    cohort_results = [results_by_session.get(session.id) for session in completed]

    if any(
        result is None or result.evaluated_at is None
        for result in cohort_results
    ):
        return {"published": 0, "reason": "waiting_for_evaluation"}

    # Only submitted/evaluated attempts receive result rows. Permanently blocked
    # students count as a final cohort outcome but have no score to publish.
    # All eligible students receive the same publication timestamp.
    publish_at = now
    newly_published = 0
    for result in cohort_results:
        if not result.is_published:
            result.is_published = True
            result.published_at = publish_at
            newly_published += 1

    if newly_published:
        db.commit()

    return {
        "published": newly_published,
        "cohort_size": len(student_ids),
        "completed_attempts": len(completed),
        "permanently_blocked_students": len(permanently_blocked_ids),
        "published_at": publish_at if newly_published else None,
        "reason": "published" if newly_published else "already_published",
    }


def process_due_exam_result_publications(db, now: datetime | None = None):
    """Run from the scheduler to publish completed cohorts at their deadline."""
    now = now or datetime.utcnow()
    exams = db.query(Exam).filter(
        Exam.end_time.isnot(None),
        Exam.duration_minutes.isnot(None),
    ).all()
    published = 0
    for exam in exams:
        deadline = result_publication_deadline(exam)
        if deadline is not None and now >= deadline:
            outcome = maybe_publish_exam_results(db, exam.id, now=now)
            published += int(outcome.get("published") or 0)
    return {"published": published}
