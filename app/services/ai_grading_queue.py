"""Persistent background queue for AI-assisted subjective grading."""

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import and_, or_

from app.database import SessionLocal
from app.models import AIGradingJob, Answer, ExamSession, QuestionBank
from app.services.evaluation_service import calculate_session_result
from app.services.result_publication import maybe_publish_exam_results
from app.services.subjective_grading import generate_ai_grading_suggestion
from app.services.subjective_grading import is_ai_grading_enabled
from app.services.ai_provider import get_ai_api_key


def process_ai_grading_jobs(db=None, batch_size=5):
    """Process due AI grading jobs with bounded retries.

    Queue records live in PostgreSQL, so jobs survive Render restarts.
    A single APScheduler worker runs this function in the API process.
    """
    owns_session = db is None
    if owns_session:
        if SessionLocal is None:
            return {"processed": 0, "reason": "Database is unavailable."}
        db = SessionLocal()

    if not is_ai_grading_enabled() or not get_ai_api_key(allow_openai_fallback=True):
        if owns_session:
            db.close()
        return {"processed": 0, "reason": "AI grading is disabled or no supported provider key is configured."}

    processed = 0
    completed = 0
    retried = 0
    failed = 0
    try:
        now = datetime.utcnow()
        jobs = db.query(AIGradingJob).filter(
            or_(
                and_(
                    AIGradingJob.status.in_(["pending", "retry"]),
                    AIGradingJob.next_attempt_at <= now,
                ),
                and_(
                    AIGradingJob.status == "running",
                    AIGradingJob.updated_at <= now - timedelta(minutes=5),
                ),
            ),
        ).order_by(
            AIGradingJob.next_attempt_at.asc(),
            AIGradingJob.id.asc(),
        ).with_for_update(skip_locked=True).limit(batch_size).all()

        job_ids = [job.id for job in jobs]
        for job_id in job_ids:
            job = db.query(AIGradingJob).filter(
                AIGradingJob.id == job_id,
            ).with_for_update().first()
            if job is None or job.status not in {"pending", "retry", "running"}:
                continue

            job.status = "running"
            job.attempts = int(job.attempts or 0) + 1
            job.updated_at = datetime.utcnow()
            attempt = job.attempts
            answer_id = job.answer_id
            max_attempts = int(job.max_attempts or 5)
            db.commit()
            processed += 1

            try:
                # A worker may have completed the provider call and saved the
                # suggestion before a restart interrupted the job-status update.
                # Reuse that durable suggestion instead of charging for a second call.
                existing_answer = db.query(Answer).filter(
                    Answer.id == answer_id,
                ).with_for_update().first()
                if existing_answer is None:
                    job = db.query(AIGradingJob).filter(AIGradingJob.id == job_id).first()
                    if job is not None:
                        job.status = "completed"
                        job.last_error = "Answer was removed before AI evaluation."
                        job.updated_at = datetime.utcnow()
                        db.commit()
                    completed += 1
                    continue

                if existing_answer.ai_suggested_marks is None:
                    generate_ai_grading_suggestion(
                        db=db,
                        answer_id=answer_id,
                        current_user=None,
                    )
                    db.expire_all()

                # Expected-answer questions are finalized by AI, not left
                # waiting for a separate Examiner approval. Questions without
                # a reference answer are never queued by auto_generate_ai_suggestions.
                answer = db.query(Answer).filter(Answer.id == answer_id).with_for_update().first()
                if answer is not None and answer.ai_suggested_marks is not None:
                    question = db.query(QuestionBank).filter(QuestionBank.id == answer.question_id).first()
                    has_reference = bool(
                        question
                        and (
                            (question.expected_answer or "").strip()
                            or (question.model_answer_text or "").strip()
                            or question.expected_answer_image_data
                        )
                    )
                    if has_reference and answer.awarded_marks is None:
                        answer.awarded_marks = float(answer.ai_suggested_marks)
                        answer.evaluation_source = "ai"
                        answer.evaluated_by_name = "ExamGuard AI"
                        answer.evaluated_at = datetime.utcnow()
                        db.commit()
                        session = db.query(ExamSession).filter(
                            ExamSession.id == answer.session_id
                        ).first()
                        if session is not None:
                            calculate_session_result(db, session.id)
                            maybe_publish_exam_results(db, session.exam_id)

                job = db.query(AIGradingJob).filter(
                    AIGradingJob.id == job_id,
                ).first()
                if job is not None:
                    job.status = "completed"
                    job.last_error = None
                    job.updated_at = datetime.utcnow()
                    db.commit()
                completed += 1

            except HTTPException as error:
                db.rollback()
                job = db.query(AIGradingJob).filter(
                    AIGradingJob.id == job_id,
                ).with_for_update().first()
                if job is None:
                    continue
                retryable = error.status_code == 429 or error.status_code >= 500
                _record_failure(
                    db,
                    job,
                    str(error.detail),
                    retryable and attempt < max_attempts,
                    attempt,
                )
                if retryable and attempt < max_attempts:
                    retried += 1
                else:
                    failed += 1

            except Exception as error:
                db.rollback()
                job = db.query(AIGradingJob).filter(
                    AIGradingJob.id == job_id,
                ).with_for_update().first()
                if job is None:
                    continue
                should_retry = attempt < max_attempts
                _record_failure(
                    db,
                    job,
                    str(error),
                    should_retry,
                    attempt,
                )
                if should_retry:
                    retried += 1
                else:
                    failed += 1

        return {
            "processed": processed,
            "completed": completed,
            "retried": retried,
            "failed": failed,
        }
    finally:
        if owns_session:
            db.close()


def _record_failure(db, job, error_message, should_retry, attempt):
    """Persist a bounded exponential retry schedule."""
    delay_seconds = min(30 * (2 ** max(0, attempt - 1)), 900)
    job.status = "retry" if should_retry else "failed"
    job.last_error = (error_message or "AI grading failed.")[:2000]
    job.next_attempt_at = datetime.utcnow() + timedelta(seconds=delay_seconds)
    job.updated_at = datetime.utcnow()
    db.commit()
