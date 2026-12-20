from datetime import datetime, timedelta
from typing import Literal
import json
import os

from openai import OpenAI, OpenAIError

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from app.database import get_db
from app.dependencies import get_current_user
from app.models import Exam, ExamBlockRequest, ExamSession, ProctorEvent, User
from app.services.exam_config import normalize_to_naive_utc

router = APIRouter(prefix="/unblock-requests", tags=["Exam Unblocking"])


class BlockDecision(BaseModel):
    decision: Literal["grant", "deny"]
    reason: str | None = Field(default=None, max_length=2000)


def _can_manage(exam: Exam, user: User) -> bool:
    return user.role == "admin" or (user.role == "examiner" and exam.created_by == user.id)


def _student_block_payload(request: ExamBlockRequest, exam: Exam, creator: User):
    return {
        "blocked": request.status in ("pending", "access_denied", "exam_expired", "permanently_blocked"),
        "request_id": request.id,
        "status": request.status,
        "exam_id": exam.id,
        "exam_title": exam.title,
        "activity_type": request.activity_type,
        "reason": request.reason,
        "event_details": request.event_details or {},
        "creator": {
            "name": creator.full_name if creator else "Examination creator",
            "email": creator.email if creator else None,
        },
        "unblock_grants_used": None,
        "maximum_unblock_grants": 3,
        "permanently_blocked": request.status == "permanently_blocked",
    }


@router.get("/student")
def get_student_block_statuses(
    exam_ids: list[int] = Query(default=[]),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return block status for multiple student examinations in a single request."""
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can check their examination block status.")
    unique_exam_ids = list(dict.fromkeys(exam_ids))
    if len(unique_exam_ids) > 500:
        raise HTTPException(status_code=422, detail="Check no more than 500 examinations at a time.")
    statuses = {str(exam_id): {"blocked": False, "exam_id": exam_id} for exam_id in unique_exam_ids}
    if not unique_exam_ids:
        return {"statuses": statuses}

    rows = db.query(
        ExamBlockRequest,
        Exam,
        User,
    ).join(
        Exam,
        Exam.id == ExamBlockRequest.exam_id,
    ).join(
        User,
        User.id == Exam.created_by,
    ).filter(
        ExamBlockRequest.exam_id.in_(unique_exam_ids),
        ExamBlockRequest.student_id == current_user.id,
        ExamBlockRequest.status.in_(("pending", "access_denied", "exam_expired", "permanently_blocked")),
    ).order_by(
        ExamBlockRequest.created_at.desc(),
        ExamBlockRequest.id.desc(),
    ).all()
    latest_by_exam = {}
    for request, exam, creator in rows:
        latest_by_exam.setdefault(exam.id, (request, exam, creator))

    grant_rows = db.query(
        ExamBlockRequest.exam_id,
        func.count(ExamBlockRequest.id),
    ).filter(
        ExamBlockRequest.exam_id.in_(unique_exam_ids),
        ExamBlockRequest.student_id == current_user.id,
        ExamBlockRequest.status == "access_given",
    ).group_by(ExamBlockRequest.exam_id).all()
    grants_by_exam = {exam_id: int(count) for exam_id, count in grant_rows}

    for exam_id, (request, exam, creator) in latest_by_exam.items():
        payload = _student_block_payload(request, exam, creator)
        payload["unblock_grants_used"] = grants_by_exam.get(exam_id, 0)
        statuses[str(exam_id)] = payload
    return {"statuses": statuses}


@router.get("/student/{exam_id}")
def get_student_block_status(
    exam_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can check their examination block status.")
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    request = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.exam_id == exam_id,
        ExamBlockRequest.student_id == current_user.id,
        ExamBlockRequest.status.in_(("pending", "access_denied", "exam_expired", "permanently_blocked")),
    ).order_by(ExamBlockRequest.created_at.desc(), ExamBlockRequest.id.desc()).first()
    if request is None:
        return {"blocked": False, "exam_id": exam_id}
    creator = db.query(User).filter(User.id == exam.created_by).first()
    result = _student_block_payload(request, exam, creator)
    grants = db.query(func.count(ExamBlockRequest.id)).filter(
        ExamBlockRequest.exam_id == exam_id,
        ExamBlockRequest.student_id == current_user.id,
        ExamBlockRequest.status == "access_given",
    ).scalar() or 0
    result["unblock_grants_used"] = int(grants)
    return result


@router.get("")
def list_unblock_requests(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ("admin", "examiner"):
        raise HTTPException(status_code=403, detail="Only Admins and Examiners can review unblock requests.")
    creator_account = aliased(User)
    query = db.query(
        ExamBlockRequest, Exam, User, creator_account
    ).join(
        Exam, Exam.id == ExamBlockRequest.exam_id
    ).join(
        User, User.id == ExamBlockRequest.student_id
    ).outerjoin(
        creator_account, creator_account.id == Exam.created_by
    )
    if current_user.role == "examiner":
        query = query.filter(Exam.created_by == current_user.id)
    requests = query.order_by(
        ExamBlockRequest.created_at.desc(), ExamBlockRequest.id.desc()
    ).all()

    request_pairs = {(item.exam_id, item.student_id) for item, _, _, _ in requests}
    grants_by_pair = {}
    if request_pairs:
        grant_rows = db.query(
            ExamBlockRequest.exam_id,
            ExamBlockRequest.student_id,
            func.count(ExamBlockRequest.id),
        ).filter(
            ExamBlockRequest.status == "access_given",
            ExamBlockRequest.exam_id.in_({exam_id for exam_id, _ in request_pairs}),
            ExamBlockRequest.student_id.in_({student_id for _, student_id in request_pairs}),
        ).group_by(
            ExamBlockRequest.exam_id, ExamBlockRequest.student_id
        ).all()
        grants_by_pair = {
            (exam_id, student_id): int(count)
            for exam_id, student_id, count in grant_rows
        }

    session_ids = {item.session_id for item, _, _, _ in requests if item.session_id is not None}
    events_by_session = {}
    if session_ids:
        event_rows = db.query(ProctorEvent).filter(
            ProctorEvent.session_id.in_(session_ids)
        ).order_by(
            ProctorEvent.session_id.asc(),
            ProctorEvent.created_at.asc(),
            ProctorEvent.id.asc(),
        ).all()
        for event in event_rows:
            events_by_session.setdefault(event.session_id, []).append(event)

    response = []
    for item, exam, student, creator in requests:
        grants = grants_by_pair.get((item.exam_id, item.student_id), 0)
        events = events_by_session.get(item.session_id, [])
        response.append({
            "id": item.id,
            "exam_id": exam.id,
            "exam_title": exam.title,
            "session_id": item.session_id,
            "student_id": student.id,
            "student_name": student.full_name,
            "student_email": student.email,
            "creator_name": creator.full_name if creator else None,
            "creator_email": creator.email if creator else None,
            "activity_type": item.activity_type,
            "reason": item.reason,
            "event_details": item.event_details or {},
            "status": item.status,
            "decision_reason": item.decision_reason,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "decided_at": item.decided_at.isoformat() if item.decided_at else None,
            "unblock_grants_used": int(grants),
            "maximum_unblock_grants": 3,
            "ai_suggestion": (item.event_details or {}).get("ai_suggestion"),
            "events": [{
                "event_type": event.event_type,
                "description": event.description,
                "created_at": event.created_at.isoformat() if event.created_at else None,
                "suspicion_points": event.suspicion_points,
                "cumulative_suspicion_score": event.cumulative_suspicion_score,
                "gaze_data": event.gaze_data,
                "snapshot_data": event.snapshot_data,
            } for event in events],
        })
    db.commit()
    return {"requests": response}


@router.get("/counts")
def get_exam_block_counts(
    exam_id: int,
    student_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the number of block requests and successful unblock grants for one student and exam."""
    if current_user.role not in ("admin", "examiner"):
        raise HTTPException(status_code=403, detail="Only Admins and Examiners can view examination block history.")
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if current_user.role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You cannot view this examination's block history.")
    base_query = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.exam_id == exam_id,
        ExamBlockRequest.student_id == student_id,
    )
    blocked_count = base_query.count()
    unblocked_count = base_query.filter(ExamBlockRequest.status == "access_given").count()
    return {
        "exam_id": exam_id,
        "student_id": student_id,
        "blocked_count": blocked_count,
        "unblocked_count": unblocked_count,
    }


@router.post("/{request_id}/ai-suggestion")
def generate_unblock_ai_suggestion(
    request_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "examiner":
        raise HTTPException(status_code=403, detail="Only Examiners can request an AI review.")
    item = db.query(ExamBlockRequest).filter(ExamBlockRequest.id == request_id).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Unblock request not found.")
    exam = db.query(Exam).filter(Exam.id == item.exam_id).first()
    if exam is None or not _can_manage(exam, current_user):
        raise HTTPException(status_code=403, detail="You cannot review this examination.")
    details = dict(item.event_details or {})
    if details.get("ai_suggestion"):
        return details["ai_suggestion"]
    ai_enabled = os.getenv("AI_GRADING_ENABLED")
    if ai_enabled is not None and ai_enabled.strip().lower() not in {"1", "true", "yes", "on"}:
        raise HTTPException(status_code=503, detail="AI review is disabled by the application administrator.")
    api_key = (os.getenv("MENTORS_API_KEY") or "").strip()
    if not api_key:
        raise HTTPException(status_code=503, detail="AI review is unavailable because the configured AI provider key is missing.")
    model = (os.getenv("MENTORS_API_MODEL") or os.getenv("AI_GRADING_MODEL") or "gpt-4o-mini").strip()
    options = {"api_key": api_key, "timeout": 25.0, "max_retries": 1}
    provider_base_url = os.getenv("MENTORS_API_BASE_URL")
    if provider_base_url:
        options["base_url"] = provider_base_url
    events = db.query(ProctorEvent).filter(
        ProctorEvent.session_id == item.session_id,
    ).order_by(ProctorEvent.created_at.asc(), ProctorEvent.id.asc()).all()
    evidence = [{
        "event_type": event.event_type,
        "description": event.description,
        "timestamp": event.created_at.isoformat() if event.created_at else None,
        "suspicion_points": event.suspicion_points,
    } for event in events]
    prompt = {
        "exam_title": exam.title,
        "activity_type": item.activity_type,
        "block_reason": item.reason,
        "trigger_details": item.event_details or {},
        "event_history": evidence,
        "unblock_grants_used": db.query(func.count(ExamBlockRequest.id)).filter(
            ExamBlockRequest.exam_id == item.exam_id,
            ExamBlockRequest.student_id == item.student_id,
            ExamBlockRequest.status == "access_given",
        ).scalar() or 0,
        "maximum_grants": 3,
    }
    try:
        client = OpenAI(**options)
        completion = client.chat.completions.create(
            model=model,
            temperature=0,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You assist an examination creator reviewing a suspicious-activity block. "
                        "Do not claim that an event proves cheating. Consider false positives, webcam/network conditions, "
                        "event frequency, descriptions, and grant history. Recommend either grant or deny, but leave the "
                        "final decision to the creator. Return JSON with recommendation (grant or deny), explanation, "
                        "and evidence_considered (array of short strings)."
                    ),
                },
                {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)},
            ],
        )
        raw = completion.choices[0].message.content or ""
        suggestion = json.loads(raw)
        if suggestion.get("recommendation") not in ("grant", "deny") or not isinstance(suggestion.get("explanation"), str) or not isinstance(suggestion.get("evidence_considered"), list):
            raise ValueError("AI returned an invalid review suggestion.")
        suggestion = {
            "recommendation": suggestion["recommendation"],
            "explanation": suggestion["explanation"][:3000],
            "evidence_considered": [str(value)[:500] for value in suggestion["evidence_considered"][:10]],
            "model": model,
            "generated_at": datetime.utcnow().isoformat(),
        }
    except (OpenAIError, ValueError, json.JSONDecodeError) as error:
        raise HTTPException(status_code=502, detail="Unable to generate an AI review suggestion. You can still decide manually.") from error
    details["ai_suggestion"] = suggestion
    item.event_details = details
    db.commit()
    return suggestion


@router.post("/{request_id}/decision")
def decide_unblock_request(
    request_id: int,
    submission: BlockDecision,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "examiner":
        raise HTTPException(status_code=403, detail="Only Examiners can decide unblock requests.")
    item = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.id == request_id,
    ).with_for_update().first()
    if item is None:
        raise HTTPException(status_code=404, detail="Unblock request not found.")
    exam = db.query(Exam).filter(Exam.id == item.exam_id).first()
    if exam is None or not _can_manage(exam, current_user):
        raise HTTPException(status_code=403, detail="You cannot manage this examination.")
    if item.status not in ("pending", "exam_expired"):
        raise HTTPException(status_code=409, detail="This unblock request has already been decided.")
    if not (submission.reason or "").strip():
        raise HTTPException(status_code=422, detail="Enter a reason for granting or denying examination access.")
    now = datetime.utcnow()
    # Serialize all unblock decisions for this student. Locking the
    # student row before counting grants prevents two concurrent requests
    # from both observing (for example) two grants and creating a fourth.
    locked_student = db.query(User).filter(
        User.id == item.student_id,
    ).with_for_update().first()
    if locked_student is None:
        raise HTTPException(status_code=404, detail="Student account not found.")

    grants = db.query(func.count(ExamBlockRequest.id)).filter(
        ExamBlockRequest.exam_id == item.exam_id,
        ExamBlockRequest.student_id == item.student_id,
        ExamBlockRequest.status == "access_given",
    ).scalar() or 0
    if submission.decision == "grant" and grants >= 3:
        raise HTTPException(status_code=409, detail="This examination has reached its fourth-block permanent lock after three successful unblocks. No further unblock is allowed.")
    if submission.decision == "grant":
        blocked_session = db.query(ExamSession).filter(
            ExamSession.id == item.session_id,
            ExamSession.exam_id == item.exam_id,
            ExamSession.student_id == item.student_id,
        ).with_for_update().first()
        if blocked_session is None or blocked_session.submitted_at is not None or blocked_session.status in {"submitted", "auto_submitted"}:
            raise HTTPException(status_code=409, detail="This examination attempt has already been submitted and cannot be reopened.")
        # Older deployments may have marked a blocked, unsubmitted attempt
        # expired when the schedule closed. Restore that same paused attempt.
        if blocked_session.status == "expired":
            blocked_session.status = "in_progress"
        if blocked_session.status != "in_progress":
            raise HTTPException(status_code=409, detail="This examination attempt is no longer available to resume.")
        # Preserve the full remaining exam time while the examiner reviews
        # the block. Extend the deadline up to the grant decision, then reset
        # the pause anchor so the later student resume extends only the
        # additional time spent waiting after access was granted.
        paused_at = normalize_to_naive_utc(blocked_session.paused_at)
        expires_at = normalize_to_naive_utc(blocked_session.expires_at)
        if paused_at is not None and expires_at is not None:
            paused_seconds = max(0.0, (now - paused_at).total_seconds())
            blocked_session.expires_at = expires_at + timedelta(seconds=paused_seconds)
        blocked_session.is_paused = True
        blocked_session.paused_at = now
        metadata = dict(blocked_session.last_heartbeat_signals or {})
        metadata["pause_reason"] = "suspicious_activity_block"
        metadata["block_request_pending"] = False
        # Preserve the full event history, but start a fresh suspicious-activity
        # counting window for every configured activity from this successful grant.
        metadata["suspicious_activity_reset_at"] = now.isoformat()
        metadata["permanently_blocked"] = False
        blocked_session.last_heartbeat_signals = metadata
    item.status = "access_given" if submission.decision == "grant" else "access_denied"
    item.decision_reason = (submission.reason or "").strip() or None
    item.decided_by = current_user.id
    item.decided_at = now
    db.commit()
    return {
        "request_id": item.id,
        "status": item.status,
        "unblock_grants_used": int(grants + (1 if submission.decision == "grant" else 0)),
        "message": "Access granted. The student can resume the saved examination." if submission.decision == "grant" else "Access denied. The student remains blocked from this examination.",
    }
