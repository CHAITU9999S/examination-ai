"""Cohort result publication rules shared by every examination source type."""

from datetime import datetime, timedelta

from app.models import Exam, ExamAssignment, ExamSession, Result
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
    all_assigned_completed = len(completed) == len(student_ids)

    if not deadline_reached and not all_assigned_completed:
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
        "cohort_size": len(completed),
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
