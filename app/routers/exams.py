
from datetime import datetime, timedelta, timezone
import hashlib
import random
import math
import json
import os
import threading
import time

from fastapi import APIRouter, Body, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.database import get_db, SessionLocal
from app.question_bank_models import QuestionCollectionItem
from app.models import (
    AdminActivityLog, Exam, ExamQuestion, ExamSession, QuestionBank, Option, Answer,
    AnswerMarkRevision, ExamPaperMarkRevision, Result, ProctorEvent, ExamAssignment, ExamConfigurationRevision, ExamQuestionMarksRevision, ExamBlockRequest, ExamPaperPool, User, PlatformSetting,
)
from app.schemas import ExamCreate, ExamScheduleUpdate, QuestionCreate, UserRole
from app.services.question_validation import validate_question
from app.dependencies import require_role
from app.services.session_service import (
    generate_session_question_ids,
    get_or_create_session_question_ids,
    prepare_session_question_generation_context,
)
from app.services.exam_marks import (
    get_question_maximum_marks,
    get_question_negative_marks,
    allocate_fallback_question_marks,
    get_fallback_question_mark_bounds,
)
from app.services.evaluation_service import evaluate_exam_session
from app.services.exam_config import (
    validate_exam_config,
    normalize_to_naive_utc,
    normalize_schedule_input_to_naive_utc,
)
from app.services.ai_provider import create_ai_client, get_ai_api_key, get_ai_model
from app.services.paper_pool_service import allocate_exam_papers_to_students, calculate_maximum_paper_capacity, get_cached_maximum_paper_capacity, ensure_exam_paper_pool, release_unstarted_paper_allocations


router = APIRouter(
    prefix="/exams",
    tags=["Exam Configuration"]
)

_CAPACITY_JOB_THREADS: dict[int, threading.Thread] = {}
_CAPACITY_JOB_LOCK = threading.RLock()


class CapacityCalculationRequest(BaseModel):
    target_count: int = Field(default=0, ge=0, le=100000)


def _capacity_job_key(exam_id: int) -> str:
    return f"exam_capacity_job_{exam_id}"


def _read_capacity_job(db: Session, exam_id: int) -> dict | None:
    row = db.query(PlatformSetting).populate_existing().filter(
        PlatformSetting.setting_key == _capacity_job_key(exam_id)
    ).first()
    if row is None:
        return None
    try:
        value = json.loads(row.setting_value)
        return value if isinstance(value, dict) else None
    except (TypeError, ValueError):
        return None


def _write_capacity_job(db: Session, exam_id: int, value: dict) -> None:
    row = db.query(PlatformSetting).filter(
        PlatformSetting.setting_key == _capacity_job_key(exam_id)
    ).first()
    serialized = json.dumps(value, separators=(",", ":"))
    if row is None:
        db.add(PlatformSetting(
            setting_key=_capacity_job_key(exam_id),
            setting_value=serialized,
            updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
        ))
    else:
        row.setting_value = serialized
        row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()


def _run_capacity_job(exam_id: int, examiner_id: int, target_count: int) -> None:
    worker_db = SessionLocal()
    try:
        exam = worker_db.query(Exam).filter(
            Exam.id == exam_id,
            Exam.created_by == examiner_id,
        ).first()
        if exam is None:
            return
        state = _read_capacity_job(worker_db, exam_id) or {}
        state.update({"status": "running", "found_count": 0, "error": None})
        _write_capacity_job(worker_db, exam_id, state)

        def checkpoint(found_count: int) -> bool:
            while True:
                control_db = SessionLocal()
                try:
                    current = _read_capacity_job(control_db, exam_id) or {}
                    status_value = current.get("status")
                    current["found_count"] = max(int(current.get("found_count") or 0), int(found_count))
                    current["updated_at"] = datetime.now(timezone.utc).isoformat()
                    if status_value == "stopped":
                        _write_capacity_job(control_db, exam_id, current)
                        return False
                    if status_value == "paused":
                        _write_capacity_job(control_db, exam_id, current)
                        time.sleep(0.5)
                        continue
                    if target_count > 0 and found_count >= target_count:
                        current.update({"status": "target_reached", "found_count": int(found_count)})
                        _write_capacity_job(control_db, exam_id, current)
                        return False
                    current["status"] = "running"
                    _write_capacity_job(control_db, exam_id, current)
                    return True
                finally:
                    control_db.close()

        capacity = calculate_maximum_paper_capacity(
            exam, worker_db, progress_callback=checkpoint
        )
        state = _read_capacity_job(worker_db, exam_id) or {}
        if state.get("status") not in ("stopped", "paused", "target_reached"):
            state.update({"status": "completed", "found_count": int(capacity)})
        elif state.get("status") == "target_reached":
            state["found_count"] = max(int(state.get("found_count") or 0), int(capacity))
        _write_capacity_job(worker_db, exam_id, state)
    except Exception as error:
        worker_db.rollback()
        state = _read_capacity_job(worker_db, exam_id) or {}
        state.update({"status": "failed", "error": str(error)[:350]})
        _write_capacity_job(worker_db, exam_id, state)
    finally:
        worker_db.close()
        with _CAPACITY_JOB_LOCK:
            _CAPACITY_JOB_THREADS.pop(exam_id, None)


@router.get("/{exam_id}/capacity-calculation")
def get_capacity_calculation(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = db.query(Exam).filter(
        Exam.id == exam_id,
        Exam.created_by == current_user.id,
    ).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    state = _read_capacity_job(db, exam_id) or {
        "status": "idle", "found_count": 0, "target_count": 0,
    }
    if state.get("status") in ("queued", "running", "paused"):
        with _CAPACITY_JOB_LOCK:
            thread = _CAPACITY_JOB_THREADS.get(exam_id)
            if thread is None or not thread.is_alive():
                state.update({
                    "status": "interrupted",
                    "error": "The backend worker restarted before this search finished. Start a new count to continue.",
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                })
                _write_capacity_job(db, exam_id, state)
    return state


@router.post("/{exam_id}/capacity-calculation")
def start_capacity_calculation(
    exam_id: int,
    payload: CapacityCalculationRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = db.query(Exam).filter(
        Exam.id == exam_id,
        Exam.created_by == current_user.id,
    ).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.randomize_questions is False:
        raise HTTPException(status_code=400, detail="Capacity search is available only for randomized examinations.")
    with _CAPACITY_JOB_LOCK:
        thread = _CAPACITY_JOB_THREADS.get(exam_id)
        if thread is not None and thread.is_alive():
            raise HTTPException(status_code=409, detail="A capacity calculation is already running for this examination.")
        state = {
            "status": "queued", "found_count": 0,
            "target_count": int(payload.target_count),
            "started_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        }
        _write_capacity_job(db, exam_id, state)
        thread = threading.Thread(
            target=_run_capacity_job,
            args=(exam_id, current_user.id, int(payload.target_count)),
            daemon=True,
            name=f"exam-capacity-{exam_id}",
        )
        _CAPACITY_JOB_THREADS[exam_id] = thread
        thread.start()
    return state


@router.post("/{exam_id}/capacity-calculation/{command}")
def control_capacity_calculation(
    exam_id: int,
    command: str,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    if command not in ("pause", "resume", "stop"):
        raise HTTPException(status_code=400, detail="Unsupported capacity calculation command.")
    exam = db.query(Exam).filter(
        Exam.id == exam_id,
        Exam.created_by == current_user.id,
    ).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    state = _read_capacity_job(db, exam_id)
    if not state:
        raise HTTPException(status_code=404, detail="No capacity calculation exists.")
    if command == "pause" and state.get("status") not in ("running", "queued"):
        raise HTTPException(status_code=409, detail="Only a running calculation can be paused.")
    if command == "resume" and state.get("status") != "paused":
        raise HTTPException(status_code=409, detail="Only a paused calculation can be resumed.")
    if command == "stop" and state.get("status") not in ("running", "queued", "paused"):
        raise HTTPException(status_code=409, detail="This calculation has already finished.")
    state["status"] = {"pause": "paused", "resume": "running", "stop": "stopped"}[command]
    state["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write_capacity_job(db, exam_id, state)
    return state



def _audit_exam_action(db: Session, actor_id: int, action: str, details: dict):
    """Record examination-management actions for platform audit history."""
    db.add(AdminActivityLog(
        actor_user_id=actor_id,
        action=action,
        details=details,
    ))


def _ai_review_configuration_solution(exam, questions, changes):
    """Ask the configured AI model to review a deterministic, validated proposal.

    The AI may explain risks and relevance, but it cannot alter configuration
    values. The deterministic paper generator remains the final validity gate.
    """
    if os.getenv("PYTEST_CURRENT_TEST") or not get_ai_api_key(allow_openai_fallback=True):
        return {
            "analysis": "AI review is unavailable in this test/offline environment. Deterministic paper validation remains authoritative.",
            "checks": ["Configure the AI provider in the deployed backend to enable AI-assisted solution review."],
            "available": False,
        }

    question_context = [
        {
            "type": getattr(question.question_type, "value", question.question_type),
            "difficulty": getattr(question.difficulty, "value", question.difficulty),
            "marks": float(question.marks or 0),
            "text": (question.question_text or "")[:240],
            "has_image": bool(
                getattr(question, "question_image_data", None)
                or getattr(question, "question_image_path", None)
            ),
        }
        for question in questions[:80]
    ]
    client = create_ai_client(allow_openai_fallback=True, timeout=45.0)
    response = client.chat.completions.create(
        model=get_ai_model("OPENAI_MODEL"),
        temperature=0.1,
        max_tokens=1200,
        response_format={"type": "json_object"},
        messages=[
            {
                "role": "system",
                "content": (
                    "You are an examination configuration auditor. Review the proposed "
                    "resolution for relevance, marks consistency, question coverage and "
                    "image availability. Do not invent facts or propose changing the "
                    "examiner's fixed duration, question count, individual question marks "
                    "or total marks. Return JSON with an 'analysis' string and a 'checks' "
                    "array of short strings. If a requirement cannot be met, say so plainly."
                ),
            },
            {
                "role": "user",
                "content": json.dumps({
                    "exam_title": exam.title,
                    "subject": exam.subject,
                    "fixed_duration_minutes": exam.duration_minutes,
                    "fixed_question_count": exam.total_questions,
                    "fixed_total_marks": exam.total_marks,
                    "proposed_changes_for_review": changes,
                    "available_question_sample": question_context,
                }),
            },
        ],
    )
    payload = json.loads(response.choices[0].message.content or "{}")
    analysis = payload.get("analysis")
    checks = payload.get("checks")
    if not isinstance(analysis, str) or not analysis.strip():
        raise HTTPException(status_code=502, detail="AI could not produce a usable review of this solution. Please try again.")
    return {
        "analysis": analysis.strip()[:1800],
        "checks": [item.strip()[:240] for item in checks if isinstance(item, str) and item.strip()][:6]
        if isinstance(checks, list) else [],
        "available": True,
    }


def _ensure_exam_bank_not_started(exam: Exam, db: Session, invalidate_unstarted: bool = False) -> None:
    """Prevent changes after a published start or an actual student session start."""
    if exam.published_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unpublish the examination before editing its question bank or paper configuration.",
        )
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if scheduled_start is not None and now_utc >= scheduled_start:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The examination has started. Its question bank can no longer be changed.",
        )
    if db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam.id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A student examination session has started. Its question bank can no longer be changed.",
        )
    if invalidate_unstarted:
        unstarted_sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
            ExamSession.exam_id == exam.id,
            ExamSession.started_at.is_(None),
            ExamSession.status == "not_started",
        ).all()
        for session in unstarted_sessions:
            session.selected_question_ids = None
            session.question_marks_snapshot = None


# ==========================================
# CREATE EXAM
# ==========================================

@router.post("/", status_code=status.HTTP_201_CREATED)
def create_exam(
    data: ExamCreate,
    db: Session = Depends(get_db),
    current_user=Depends(
        require_role("examiner")
    )
):
    try:
        validate_exam_config(
            data.duration_minutes,
            data.start_time,
            data.end_time,
            data.selection_rules,
            data.total_questions if data.total_questions is not None else sum(((data.selection_rules or {}).get("group_counts") or {}).values()),
            data.gaze_tracking_sensitivity,
            data.max_tab_switch_warnings,
        )

    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error)
        )

    exam = Exam(
        title=data.title,
        subject=data.subject,
        duration_minutes=data.duration_minutes,
        total_questions=data.total_questions if data.total_questions is not None else sum((data.selection_rules or {}).get("group_counts", {}).values()) or None,
        total_marks=data.total_marks,
        randomize_questions=data.randomize_questions,
        selection_rules=data.selection_rules,

        start_time=normalize_schedule_input_to_naive_utc(
            data.start_time
        ),

        end_time=normalize_schedule_input_to_naive_utc(
            data.end_time
        ),

        negative_marking=data.negative_marking,
        proctoring_enabled=data.proctoring_enabled,
        gaze_tracking_sensitivity=data.gaze_tracking_sensitivity,
        max_tab_switch_warnings=data.max_tab_switch_warnings,
        suspicious_activity_limits=data.suspicious_activity_limits,
        suspicious_activity_enabled=data.suspicious_activity_enabled,
        created_by=current_user.id,
    )

    try:
        db.add(exam)
        db.flush()
        _audit_exam_action(db, current_user.id, "examination_created", {
            "exam_id": exam.id,
            "title": exam.title,
        })
        db.commit()
        db.refresh(exam)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Exam could not be created because of a database constraint."
        )

    return {
        "message": "Exam created successfully",
        "exam_id": exam.id,
    }


# ==========================================
# LIST EXAMS
# ==========================================

@router.get("/")
def list_exams(
    mine: bool = False,
    db: Session = Depends(get_db),
    current_user=Depends(
        require_role("student", "examiner", "admin")
    )
):
    query = db.query(Exam)

    # The Manage Examination page asks for only the current user's exams.
    # The normal examination list still lets Admins view every exam.
    if mine:
        if current_user.role == UserRole.STUDENT.value:
            raise HTTPException(status_code=403, detail="Only Admins and Examiners can manage examinations.")
        query = query.filter(Exam.created_by == current_user.id)
    # Students can discover available examinations.
    # Examiners can access only their own exams.
    # Admins can view all exams.
    elif current_user.role == UserRole.EXAMINER.value:
        query = query.filter(Exam.created_by == current_user.id)
    elif current_user.role == UserRole.STUDENT.value:
        query = query.join(
            ExamAssignment,
            ExamAssignment.exam_id == Exam.id,
        ).filter(
            ExamAssignment.student_id == current_user.id,
            ExamAssignment.is_active.is_(True),
            Exam.published_at.isnot(None),
        )

    exams = query.order_by(
        Exam.id.desc()
    ).all()

    creator_ids = {exam.created_by for exam in exams}
    creators = db.query(User).filter(User.id.in_(creator_ids)).all() if creator_ids else []
    creator_names = {
        creator.id: creator.full_name
        for creator in creators
    }
    creator_roles = {
        creator.id: creator.role
        for creator in creators
    }
    assigned_by_names = {}
    assigned_by_roles = {}
    if current_user.role == UserRole.STUDENT.value and exams:
        student_assignments = db.query(ExamAssignment).filter(
            ExamAssignment.student_id == current_user.id,
            ExamAssignment.exam_id.in_([exam.id for exam in exams]),
            ExamAssignment.is_active.is_(True),
        ).all()
        assigner_ids = {item.assigned_by for item in student_assignments if item.assigned_by is not None}
        assigners = db.query(User).filter(User.id.in_(assigner_ids)).all() if assigner_ids else []
        assigner_by_id = {user.id: user for user in assigners}
        for item in student_assignments:
            assigner = assigner_by_id.get(item.assigned_by)
            assigned_by_names[item.exam_id] = assigner.full_name if assigner else "Unknown"
            assigned_by_roles[item.exam_id] = assigner.role if assigner else None

    def utc_timestamp(value):
        if value is None:
            return None

        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)

        return value.astimezone(timezone.utc)

    # Fetch question and progress totals in batches instead of issuing
    # several database queries for every examination.
    exam_ids = [exam.id for exam in exams]
    questions_by_exam = {exam_id: [] for exam_id in exam_ids}
    if exam_ids:
        question_rows = db.query(
            ExamQuestion.exam_id,
            QuestionBank.question_type,
            QuestionBank.difficulty,
            QuestionBank.marks,
        ).join(
            QuestionBank,
            ExamQuestion.question_id == QuestionBank.id,
        ).filter(
            ExamQuestion.exam_id.in_(exam_ids),
        ).all()
        for exam_id, question_type, difficulty, marks in question_rows:
            questions_by_exam[exam_id].append((question_type, difficulty, marks))

        active_assignment_counts = dict(db.query(
            ExamAssignment.exam_id,
            func.count(ExamAssignment.id),
        ).filter(
            ExamAssignment.exam_id.in_(exam_ids),
            ExamAssignment.is_active.is_(True),
        ).group_by(ExamAssignment.exam_id).all())

        completed_session_counts = dict(db.query(
            ExamSession.exam_id,
            func.count(ExamSession.id),
        ).filter(
            ExamSession.exam_id.in_(exam_ids),
            ExamSession.status.in_(("submitted", "auto_submitted")),
        ).group_by(ExamSession.exam_id).all())

        expired_session_counts = dict(db.query(
            ExamSession.exam_id,
            func.count(ExamSession.id),
        ).filter(
            ExamSession.exam_id.in_(exam_ids),
            ExamSession.status == "expired",
        ).group_by(ExamSession.exam_id).all())

        published_result_counts = dict(db.query(
            ExamSession.exam_id,
            func.count(Result.id),
        ).join(
            Result,
            Result.session_id == ExamSession.id,
        ).filter(
            ExamSession.exam_id.in_(exam_ids),
            Result.is_published.is_(True),
        ).group_by(ExamSession.exam_id).all())
    else:
        active_assignment_counts = {}
        completed_session_counts = {}
        expired_session_counts = {}
        published_result_counts = {}

    # Calculate maximum marks using examination-specific overrides where present.
    # If an automatic paper distribution is required, derive it through the same
    # paper-generation service used when a student session is created.
    max_marks_by_exam = {}
    exam_summary_by_id = {}
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    for exam in exams:
        assigned_questions = questions_by_exam[exam.id]
        selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        marks_by_group = {}
        for question_type, difficulty, marks in assigned_questions:
            question_type = getattr(question_type, "value", question_type)
            marks_by_group[(difficulty, question_type)] = float(marks or 0)
        for group_key, configured_mark in (selection_rules.get("marks_by_group") or {}).items():
            if "|" in group_key:
                difficulty, question_type = group_key.split("|", 1)
                marks_by_group[(difficulty, question_type)] = float(configured_mark)

        group_counts = selection_rules.get("group_counts")
        maximum = None

        if exam.total_marks is not None and not group_counts:
            maximum = float(exam.total_marks)
        elif isinstance(group_counts, dict):
            needed_groups = [
                (key.split("|", 1)[0], key.split("|", 1)[1], int(count))
                for key, count in group_counts.items()
                if int(count) > 0 and "|" in key
            ]
            if all((difficulty, question_type) in marks_by_group for difficulty, question_type, _ in needed_groups):
                maximum = sum(
                    marks_by_group[(difficulty, question_type)] * count
                    for difficulty, question_type, count in needed_groups
                )
        elif selection_rules.get("marks_by_group") and assigned_questions:
            try:
                paper_ids = generate_session_question_ids(
                    exam=exam,
                    student_id=exam.created_by or 0,
                    db=db,
                )
                paper_questions = db.query(QuestionBank).filter(
                    QuestionBank.id.in_(paper_ids or [-1])
                ).all()
                maximum = sum(get_question_maximum_marks(exam, question) for question in paper_questions)
            except ValueError:
                maximum = None
        elif len(assigned_questions) == int(exam.total_questions or 0):
            maximum = sum(
                marks_by_group[(row[1], getattr(row[0], "value", row[0]))]
                for row in assigned_questions
            )
        elif assigned_questions:
            available_marks = {float(row[2] or 0) for row in assigned_questions}
            if len(available_marks) == 1:
                maximum = next(iter(available_marks)) * int(exam.total_questions or 0)

        max_marks_by_exam[exam.id] = round(maximum, 2) if maximum is not None else None
        active_assignments = active_assignment_counts.get(exam.id, 0)
        completed_sessions = completed_session_counts.get(exam.id, 0)
        expired_sessions = expired_session_counts.get(exam.id, 0)
        published_results = published_result_counts.get(exam.id, 0)
        start_at = normalize_to_naive_utc(exam.start_time)
        end_at = normalize_to_naive_utc(exam.end_time)
        if start_at is None or end_at is None:
            exam_status = "schedule_not_assigned"
        elif now_utc < start_at:
            exam_status = "scheduled"
        elif now_utc <= end_at:
            exam_status = "ongoing"
        elif completed_sessions > 0 and published_results >= completed_sessions:
            exam_status = "results_published"
        elif completed_sessions > 0:
            exam_status = "completed_not_evaluated"
        else:
            exam_status = "schedule_ended"
        exam_summary_by_id[exam.id] = {
            "assigned_question_count": len(assigned_questions),
            "active_assignment_count": active_assignments,
            "completed_session_count": completed_sessions,
            "expired_session_count": expired_sessions,
            "published_result_count": published_results,
            "exam_status": exam_status,
        }

    creation_logs = db.query(AdminActivityLog).filter(
        AdminActivityLog.action == "examination_created"
    ).order_by(AdminActivityLog.created_at.desc()).all()
    created_at_by_exam = {}
    for log in creation_logs:
        details = log.details if isinstance(log.details, dict) else {}
        logged_exam_id = details.get("exam_id")
        if logged_exam_id is not None and logged_exam_id not in created_at_by_exam:
            created_at_by_exam[logged_exam_id] = log.created_at

    return [
        {
            "id": exam.id,
            "title": exam.title,
            "subject": exam.subject,
            "duration_minutes": exam.duration_minutes,
            "total_questions": exam.total_questions,
            "max_marks": max_marks_by_exam.get(exam.id),
            **exam_summary_by_id.get(exam.id, {}),
            "randomize_questions": exam.randomize_questions,
            "selection_rules": exam.selection_rules,
            "start_time": utc_timestamp(exam.start_time),
            "end_time": utc_timestamp(exam.end_time),
            "published_at": utc_timestamp(exam.published_at),
            "created_at": utc_timestamp(created_at_by_exam.get(exam.id)),
            "negative_marking": exam.negative_marking,
            "proctoring_enabled": exam.proctoring_enabled,
            "gaze_tracking_sensitivity": exam.gaze_tracking_sensitivity,
            "max_tab_switch_warnings": exam.max_tab_switch_warnings,
            "suspicious_activity_limits": exam.suspicious_activity_limits or {},
            "suspicious_activity_enabled": exam.suspicious_activity_enabled or {},
            "created_by": exam.created_by,
            "created_by_name": creator_names.get(exam.created_by, "Unknown"),
            "created_by_role": creator_roles.get(exam.created_by),
            "assigned_by_name": assigned_by_names.get(exam.id),
            "assigned_by_role": assigned_by_roles.get(exam.id),
        }
        for exam in exams
    ]
    




# ==========================================
# EXAMINER DASHBOARD OVERVIEW
# ==========================================

@router.get("/dashboard/overview")
def get_examiner_dashboard_overview(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Return the current Examiner's published-evaluation completion count."""
    rows = db.query(
        Exam.id,
        ExamAssignment.id,
        Result.is_published,
    ).join(
        ExamAssignment,
        ExamAssignment.exam_id == Exam.id,
    ).outerjoin(
        ExamSession,
        (ExamSession.exam_id == Exam.id)
        & (ExamSession.student_id == ExamAssignment.student_id)
        & (ExamSession.status.in_(("not_started", "in_progress", "submitted", "auto_submitted"))),
    ).outerjoin(
        Result,
        Result.session_id == ExamSession.id,
    ).filter(
        Exam.created_by == current_user.id,
        ExamAssignment.is_active.is_(True),
    ).all()

    assignment_counts = {}
    published_counts = {}
    for exam_id, assignment_id, is_published in rows:
        assignment_counts[exam_id] = assignment_counts.get(exam_id, 0) + 1
        if is_published:
            published_counts[exam_id] = published_counts.get(exam_id, 0) + 1

    evaluation_completed = sum(
        1
        for exam_id, assigned_count in assignment_counts.items()
        if assigned_count > 0 and published_counts.get(exam_id, 0) == assigned_count
    )
    my_examinations = db.query(func.count(Exam.id)).filter(
        Exam.created_by == current_user.id,
    ).scalar() or 0
    return {
        "evaluation_completed": evaluation_completed,
        "my_examinations": my_examinations,
    }


# ==========================================
# STUDENT EXAMINATION OVERVIEW
# ==========================================

@router.get("/student-overview")
def get_student_examination_overview(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("student")),
):
    """Return only this student's active assignments and safe exam details."""

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    assignments = db.query(ExamAssignment, Exam).join(
        Exam, Exam.id == ExamAssignment.exam_id
    ).filter(
        ExamAssignment.student_id == current_user.id,
        ExamAssignment.is_active.is_(True),
        Exam.published_at.isnot(None),
    ).order_by(
        Exam.end_time.asc().nullslast(),
        Exam.id.desc(),
    ).all()

    def as_utc(value):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    exam_ids = [exam.id for _, exam in assignments]
    user_ids = {
        user_id
        for assignment, exam in assignments
        for user_id in (exam.created_by, assignment.assigned_by)
        if user_id is not None
    }
    users_by_id = {
        user.id: user
        for user in db.query(User).filter(User.id.in_(user_ids or {-1})).all()
    }
    sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
        ExamSession.exam_id.in_(exam_ids or {-1}),
        ExamSession.student_id == current_user.id,
    ).order_by(ExamSession.id.desc()).all()
    session_by_exam = {}
    for candidate in sessions:
        session_by_exam.setdefault(candidate.exam_id, candidate)
    session_ids = [candidate.id for candidate in session_by_exam.values()]
    block_requests = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.session_id.in_(session_ids or {-1})
    ).order_by(
        ExamBlockRequest.created_at.desc(),
        ExamBlockRequest.id.desc(),
    ).all()
    latest_block_by_session = {}
    for request in block_requests:
        latest_block_by_session.setdefault(request.session_id, request)

    items = []
    for assignment, exam in assignments:
        creator = users_by_id.get(exam.created_by)
        assigner = users_by_id.get(assignment.assigned_by)
        selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        configured_counts = selection_rules.get("group_counts")
        session = session_by_exam.get(exam.id)
        latest_block_request = (
            latest_block_by_session.get(session.id)
            if session is not None else None
        )
        block_review_hold = bool(
            latest_block_request is not None
            and (
                latest_block_request.status in {"pending", "access_denied", "exam_expired"}
                or (
                    latest_block_request.status == "access_given"
                    and bool(session.is_paused)
                    and (session.last_heartbeat_signals or {}).get("pause_reason") == "suspicious_activity_block"
                )
            )
            and session is not None
            and session.submitted_at is None
        )
        block_review_granted = bool(
            block_review_hold
            and latest_block_request is not None
            and latest_block_request.status == "access_given"
        )

        uses_type_difficulty_configuration = any(
            key in selection_rules
            for key in ("group_counts", "difficulty", "difficulty_counts", "question_type_counts")
        )
        # Backfill the new unconfigured random-paper mode for older assignments.
        if (
            not uses_type_difficulty_configuration
            and exam.total_marks is not None
            and (
                session is None
                or (
                    session.status == "not_started"
                    and not session.selected_question_ids
                    and session.prestart_stage is None
                )
            )
        ):
            try:
                selected_ids = generate_session_question_ids(
                    exam=exam,
                    student_id=current_user.id,
                    db=db,
                )
                if session is None:
                    session = ExamSession(
                        exam_id=exam.id,
                        student_id=current_user.id,
                        started_at=None,
                        expires_at=None,
                        status="not_started",
                        prestart_stage=None,
                        prestart_expires_at=None,
                        selected_question_ids=selected_ids,
                        visited_question_ids=[],
                    )
                    db.add(session)
                else:
                    session.selected_question_ids = selected_ids
                db.flush()
                db.commit()
                db.refresh(session)
            except ValueError:
                db.rollback()
                # Keep the overview available; the paper endpoint will explain
                # that this legacy assignment has no valid paper combination.
                pass

        selected_question_ids = (
            session.selected_question_ids
            if session is not None and isinstance(session.selected_question_ids, list) and session.selected_question_ids
            else None
        )
        question_query = db.query(
            QuestionBank.id,
            QuestionBank.question_type,
            QuestionBank.difficulty,
            QuestionBank.marks,
            QuestionBank.negative_marks,
            ExamQuestion.question_time_limit_seconds,
        ).join(
            ExamQuestion, ExamQuestion.question_id == QuestionBank.id
        ).filter(
            ExamQuestion.exam_id == exam.id
        )
        if selected_question_ids:
            question_query = question_query.filter(QuestionBank.id.in_(selected_question_ids))
        question_rows = question_query.all()

        group_rows = {}
        effective_negative_values = []
        configured_marks = selection_rules.get("marks_by_group") or {}
        negative_overrides = selection_rules.get("negative_marks_by_question", {})
        for question_id, question_type, difficulty, marks, negative_marks, time_limit in question_rows:
            q_type = getattr(question_type, "value", question_type)
            key = (str(difficulty or "unspecified").lower(), str(q_type))
            configured_mark = configured_marks.get(f"{key[0]}|{key[1]}")
            effective_marks = float(configured_mark if configured_mark is not None else marks or 0)
            effective_negative_marks = (
                float(negative_overrides.get(str(question_id), negative_marks or 0))
                if exam.negative_marking else 0.0
            )
            effective_negative_values.append(abs(effective_negative_marks))
            group = group_rows.setdefault(key, {
                "difficulty": key[0],
                "question_type": key[1],
                "count": 0,
                "marks_per_question": effective_marks,
                "negative_marks_per_question": abs(effective_negative_marks),
                "question_time_limit_seconds": time_limit,
            })
            group["count"] += 1

        breakdown = []
        maximum_marks = 0.0
        total_negative_marks = 0.0
        if isinstance(configured_counts, dict) and configured_counts:
            for raw_key, raw_count in configured_counts.items():
                if "|" not in raw_key:
                    continue
                difficulty, q_type = raw_key.split("|", 1)
                try:
                    count = max(0, int(raw_count))
                except (TypeError, ValueError):
                    continue
                if count == 0:
                    continue
                group = group_rows.get((difficulty.lower(), q_type))
                if group is None:
                    continue
                breakdown.append({
                    "difficulty": difficulty,
                    "question_type": q_type,
                    "count": count,
                    "marks_per_question": group["marks_per_question"],
                    "negative_marks_per_question": group["negative_marks_per_question"],
                    "question_time_limit_seconds": group["question_time_limit_seconds"],
                })
                maximum_marks += group["marks_per_question"] * count
                if exam.negative_marking:
                    total_negative_marks += group["negative_marks_per_question"] * count
        else:
            for group in group_rows.values():
                breakdown.append(dict(group))
                maximum_marks += group["marks_per_question"] * group["count"]
                if exam.negative_marking:
                    total_negative_marks += group["negative_marks_per_question"] * group["count"]

        breakdown.sort(key=lambda row: (row["difficulty"], row["question_type"]))
        total_negative_marks = sum(effective_negative_values)
        question_count = sum(row["count"] for row in breakdown)
        if not uses_type_difficulty_configuration and exam.total_marks is not None:
            if selected_question_ids:
                maximum_marks = float(sum(
                    get_question_maximum_marks(exam, question)
                    for question in db.query(QuestionBank).filter(
                        QuestionBank.id.in_(selected_question_ids)
                    ).all()
                ))
                question_count = len(selected_question_ids)
            else:
                maximum_marks = float(exam.total_marks)
                question_count = int(exam.total_questions or 0)
                breakdown = []
        instructions_value = (
            selection_rules.get("instructions")
            or selection_rules.get("exam_instructions")
            or []
        )
        if isinstance(instructions_value, str):
            instructions = [instructions_value] if instructions_value.strip() else []
        elif isinstance(instructions_value, list):
            instructions = [
                item.strip() for item in instructions_value
                if isinstance(item, str) and item.strip()
            ]
        else:
            instructions = []

        start_at = normalize_to_naive_utc(exam.start_time)
        end_at = normalize_to_naive_utc(exam.end_time)
        if session is not None and session.status == "in_progress" and not block_review_hold:
            session_deadline = normalize_to_naive_utc(session.expires_at)
            deadlines = [value for value in (session_deadline, end_at) if value is not None]
            deadline = min(deadlines) if deadlines else None
            if deadline is not None and now >= deadline:
                if session.is_paused and end_at is not None and now >= end_at:
                    session.status = "expired"
                    session.exam_token_refresh_hash = None
                    db.commit()
                    db.refresh(session)
                else:
                    session.status = "submitted"
                    session.submitted_at = deadline
                    db.commit()
                    db.refresh(session)
                    try:
                        evaluate_exam_session(db, session.id)
                    except Exception as error:
                        print("Automatic evaluation could not be completed:", str(error))

        result = None
        if session is not None:
            result = db.query(Result).filter(
                Result.session_id == session.id,
                Result.is_published.is_(True),
            ).first()

        start_at = normalize_to_naive_utc(exam.start_time)
        end_at = normalize_to_naive_utc(exam.end_time)
        has_schedule = start_at is not None and end_at is not None
        submitted_statuses = {"submitted", "auto_submitted"}
        session_status = session.status if session is not None else None
        is_submitted = (
            session_status in submitted_statuses
            or (session is not None and session.submitted_at is not None and session_status != "expired")
        )
        is_expired = has_schedule and now >= end_at and not is_submitted and not block_review_hold

        if is_submitted:
            category = "completed"
        elif is_expired:
            category = "expired"
        elif not has_schedule:
            category = "unscheduled"
        elif start_at is not None and now < start_at:
            # Exams whose scheduled end is within the next 12 hours are
            # surfaced in Available so students can prepare for the near-term
            # sitting; can_start remains false until the scheduled start.
            category = (
                "available"
                if end_at is not None and end_at <= now + timedelta(hours=12)
                else "upcoming"
            )
        else:
            category = "available"

        is_pending = bool(
            session is not None
            and session_status == "in_progress"
            and session.is_paused
        )
        is_in_progress = bool(
            session is not None
            and session_status == "in_progress"
            and not session.is_paused
        )
        can_start = bool(
            category == "available"
            and (
                (start_at is not None and end_at is not None and now >= start_at and now < end_at)
                or block_review_granted
            )
            and (session is None or session_status in {"not_started", "in_progress", "expired"})
        )

        items.append({
            "id": exam.id,
            "title": exam.title,
            "subject": exam.subject,
            "creator_name": creator.full_name if creator else "Unknown",
            "creator_role": creator.role if creator else None,
            "assigned_by_name": assigner.full_name if assigner else "Unknown",
            "assigned_by_role": assigner.role if assigner else None,
            "duration_minutes": exam.duration_minutes,
            "total_questions": question_count or int(exam.total_questions or 0),
            "question_breakdown": breakdown,
            "maximum_marks": round(maximum_marks, 2),
            "negative_marking": bool(exam.negative_marking),
            "total_possible_negative_marks": round(total_negative_marks, 2),
            "randomize_questions": bool(exam.randomize_questions),
            "proctoring_enabled": bool(exam.proctoring_enabled),
            "start_time": as_utc(exam.start_time),
            "end_time": as_utc(exam.end_time),
            "instructions": instructions,
            "session_id": session.id if session else None,
            "session_status": session_status,
            "is_paused": bool(session.is_paused) if session else False,
            "is_pending": is_pending,
            "is_in_progress": is_in_progress,
            "can_start": can_start,
            "category": category,
            "submitted_at": as_utc(session.submitted_at) if session else None,
            "result_published": bool(result),
            "obtained_marks": result.obtained_marks if result else None,
            "negative_marks": (
                round(sum(
                    abs(float(score.get("awarded_marks") or 0))
                    for score in (result.question_scores or [])
                    if isinstance(score, dict) and float(score.get("awarded_marks") or 0) < 0
                ), 2)
                if result else None
            ),
            "result_total_marks": result.total_marks if result else None,
            "percentage": result.percentage if result else None,
            "grade": (
                result.grade or (
                    "A+" if float(result.percentage or 0) >= 90 else
                    "A" if float(result.percentage or 0) >= 80 else
                    "B" if float(result.percentage or 0) >= 70 else
                    "C" if float(result.percentage or 0) >= 60 else
                    "D" if float(result.percentage or 0) >= 50 else "F"
                )
            ) if result else None,
            "published_at": as_utc(result.published_at) if result else None,
        })

    # Performance overview is based only on this student's published results.
    published_results = db.query(Result).join(
        ExamSession, ExamSession.id == Result.session_id
    ).join(
        ExamAssignment,
        (ExamAssignment.exam_id == ExamSession.exam_id)
        & (ExamAssignment.student_id == ExamSession.student_id)
        & (ExamAssignment.is_active.is_(True)),
    ).filter(
        ExamSession.student_id == current_user.id,
        Result.is_published.is_(True),
    ).all()
    percentages = [
        float(item.percentage)
        for item in published_results
        if item.percentage is not None
    ]
    category_counts = {
        category: sum(1 for item in items if item["category"] == category)
        for category in ("available", "upcoming", "unscheduled", "completed", "expired")
    }
    performance = {
        "assigned_examinations": len(items),
        "available_examinations": category_counts["available"],
        "upcoming_examinations": category_counts["upcoming"],
        "completed_examinations": category_counts["completed"],
        "expired_examinations": category_counts["expired"],
        "published_results": len(published_results),
        "average_percentage": round(sum(percentages) / len(percentages), 2) if percentages else None,
        "highest_percentage": round(max(percentages), 2) if percentages else None,
        "total_obtained_marks": round(sum(float(item.obtained_marks or 0) for item in published_results), 2),
    }
    return {
        "examinations": items,
        "performance": performance,
        "server_time": datetime.now(timezone.utc),
    }

# ==========================================
# ADD A QUESTION TO AN EXAMINATION BANK
# ==========================================

@router.post("/{exam_id}/questions", status_code=status.HTTP_201_CREATED)
def add_exam_question(
    exam_id: int,
    data: QuestionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Create a question owned by this exam's creator and add it to its bank."""

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )
    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the examination creator can add questions.",
        )
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    if exam.published_at is not None and (
        scheduled_start is None
        or datetime.now(timezone.utc).replace(tzinfo=None) < scheduled_start
    ):
        raise HTTPException(status_code=409, detail="Unpublish the examination before changing its question bank.")
    # Adding new questions is the only permitted question-bank change after
    # the scheduled start. Existing questions and every saved/started paper
    # remain untouched; selection and evaluation settings stay frozen.
    question_type = getattr(data.question_type, "value", data.question_type)
    options = data.options or []
    try:
        validate_question(
            question_type,
            data.question_text,
            data.marks,
            options,
            data.negative_marks,
            data.correct_option_index,
            data.correct_option_indices,
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        )

    # Individual marks are permitted in Total Marks and question-bank modes.
    # Type/difficulty mode uses its explicit marks_by_group override.
    
    tags = list(data.tags or [])
    if data.topic and data.topic not in tags:
        tags.append(data.topic)

    exam_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    marks_mode = exam_rules.get("marks_mode")
    question_marks = data.marks
    if marks_mode == "question_groups":
        group_key = f"{data.difficulty.value}|{question_type}"
        configured_group_marks = exam_rules.get("marks_by_group", {})
        question_marks = configured_group_marks.get(group_key)
        if question_marks is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Set examination marks for {group_key.replace('|', ' / ')} before adding this question.",
            )

    question = QuestionBank(
        question_text=data.question_text,
        question_type=question_type,
        subject=data.subject,
        difficulty=data.difficulty.value,
        expected_answer=data.expected_answer,
        model_answer_text=data.model_answer_text,
        marks=question_marks,
        negative_marks=data.negative_marks if exam.negative_marking else 0,
        tags=tags,
        created_by=current_user.id,
    )
    try:
        db.add(question)
        db.flush()
        for index, option_text in enumerate(options):
            is_correct = (
                question_type == "MCQ"
                and index == data.correct_option_index
            ) or (
                question_type == "multi_select"
                and index in (data.correct_option_indices or [])
            )
            db.add(Option(
                question_id=question.id,
                option_text=option_text,
                is_correct=is_correct,
            ))
        last_assignment = db.query(ExamQuestion).filter(
            ExamQuestion.exam_id == exam_id
        ).order_by(
            ExamQuestion.question_order.desc(),
            ExamQuestion.id.desc(),
        ).first()
        next_order = (last_assignment.question_order or 0) + 1 if last_assignment else 1
        configured_time_limits = (exam.selection_rules or {}).get("question_time_limits", {})
        db.add(ExamQuestion(
            exam_id=exam_id,
            question_id=question.id,
            question_order=next_order,
            question_time_limit_seconds=configured_time_limits.get(
                f"{question.difficulty}|{question_type}"
            ),
        ))
        db.flush()
        # Adding a question expands the candidate space but must not reshuffle
        # papers immediately. Successful post-start validation performs that
        # operation while preserving every already-started student's paper.
        exam.paper_validation_fingerprint = None
        exam.paper_validation_at = None
        exam.paper_validation_by = None
        _audit_exam_action(db, current_user.id, "exam_question_added", {
            "exam_id": exam_id,
            "question_id": question.id,
        })
        db.commit()
        db.refresh(question)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The question could not be added to this examination bank.",
        )

    return {
        "message": "Question added to the examination question bank.",
        "exam_id": exam_id,
        "question_id": question.id,
    }


# ==========================================
# REMOVE A QUESTION FROM AN EXAMINATION BANK
# ==========================================

@router.delete("/{exam_id}/questions/{question_id}")
def remove_exam_question(
    exam_id: int,
    question_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Remove only this exam's link; keep the original question intact."""

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )
    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the examination creator can remove questions.",
        )
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam_id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Questions cannot be removed after an exam session has been created.",
        )

    assignment = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam_id,
        ExamQuestion.question_id == question_id,
    ).first()
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Question is not part of this examination bank.",
        )

    db.delete(assignment)
    _audit_exam_action(db, current_user.id, "exam_question_removed_from_bank", {
        "exam_id": exam_id,
        "question_id": question_id,
    })
    db.commit()
    return {
        "message": "Question removed from this examination bank. The original question was preserved.",
        "exam_id": exam_id,
        "question_id": question_id,
    }


# ==========================================
# ASSIGN QUESTIONS TO AN EXAM
# ==========================================

@router.put("/{exam_id}/questions")
def assign_exam_questions(
    exam_id: int,
    question_ids: list[int] = Body(..., min_length=1),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Replace an exam's question assignments before any student starts."""

    exam = db.query(Exam).filter(
        Exam.id == exam_id,
    ).first()

    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )

    # Ownership applies equally to Admins and Examiners. Admins may
    # inspect every examination, but must not edit another creator's exam.
    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the examination creator can change its question assignments.",
        )
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)

    if any(
        isinstance(question_id, bool)
        or not isinstance(question_id, int)
        or question_id <= 0
        for question_id in question_ids
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Question IDs must be positive integers.",
        )

    if len(question_ids) != len(set(question_ids)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Duplicate question IDs are not allowed.",
        )

    # Partial question pools are allowed while the creator gathers questions
    # from multiple banks. The final paper generator still enforces the full
    # configured question counts before a student can start.
    existing_sessions = db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam_id,
    ).first()

    if existing_sessions is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Question assignments cannot change after an exam session has been created.",
        )

    questions = db.query(QuestionBank).filter(
        QuestionBank.id.in_(question_ids),
    ).all()

    if len(questions) != len(question_ids):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="One or more question IDs do not exist.",
        )

    current_bank_ids = {
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.exam_id == exam_id
        ).all()
    }
    if not set(question_ids).issubset(current_bank_ids):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only questions already copied into this examination bank can be assigned. Use the previous-bank reuse endpoint to create independent copies first.",
        )

    # Individual question marks are allowed outside the type/difficulty mode.
    
    mandatory_by_question = {
        row.question_id: bool(row.is_mandatory)
        for row in db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam_id).all()
    }
    try:
        db.query(ExamQuestion).filter(
            ExamQuestion.exam_id == exam_id,
        ).delete(synchronize_session=False)

        configured_time_limits = (exam.selection_rules or {}).get("question_time_limits", {})
        for order, question_id in enumerate(question_ids, start=1):
            question = next(item for item in questions if item.id == question_id)
            question_type = getattr(question.question_type, "value", question.question_type)
            group_key = f"{question.difficulty}|{question_type}"
            db.add(
                ExamQuestion(
                    exam_id=exam_id,
                    question_id=question_id,
                    question_order=order,
                    question_time_limit_seconds=configured_time_limits.get(group_key),
                    is_mandatory=mandatory_by_question.get(question_id, False),
                )
            )

        db.flush()
        configured_groups = (exam.selection_rules or {}).get("group_counts") or {}
        available_by_group = {}
        for question in questions:
            question_type = getattr(question.question_type, "value", question.question_type)
            group_key = f"{question.difficulty}|{question_type}"
            available_by_group[group_key] = available_by_group.get(group_key, 0) + 1

        # A bank may contribute only part of a configured group. Keep that
        # selection; the creator can add the remaining questions from other
        # banks. Paper generation remains blocked until every configured
        # group has its full required count.
        pool_is_complete = len(questions) >= int(exam.total_questions or 0)
        if configured_groups:
            pool_is_complete = pool_is_complete and all(
                available_by_group.get(group, 0) >= int(required_count)
                for group, required_count in configured_groups.items()
            )

        configured_group_marks = (exam.selection_rules or {}).get("marks_by_group", {})
        if pool_is_complete and (configured_groups or exam.total_marks is not None or configured_time_limits or configured_group_marks):
            try:
                # Validate the fixed paper distribution only after the pool
                # contains enough questions for a complete student paper.
                sample_question_ids = generate_session_question_ids(
                    exam=exam,
                    student_id=current_user.id,
                    db=db,
                )
            except ValueError as error:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=str(error),
                )
            if configured_time_limits:
                sample_questions = db.query(QuestionBank).filter(
                    QuestionBank.id.in_(sample_question_ids)
                ).all()
                missing_timer_groups = sorted({
                    f"{question.difficulty}|{getattr(question.question_type, 'value', question.question_type)}"
                    for question in sample_questions
                    if f"{question.difficulty}|{getattr(question.question_type, 'value', question.question_type)}" not in configured_time_limits
                })
                if missing_timer_groups:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Set a question time limit for every type/difficulty group selected for student papers.",
                    )

        db.commit()

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Question assignments could not be saved.",
        )

    return {
        "message": "Exam questions assigned successfully.",
        "exam_id": exam_id,
        "assigned_question_ids": question_ids,
        "total_assigned": len(question_ids),
    }


@router.get("/{exam_id}/questions")
def list_exam_questions(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """List assigned questions in their configured order."""

    exam = db.query(Exam).filter(
        Exam.id == exam_id,
    ).first()

    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )

    if (
        current_user.role == UserRole.EXAMINER.value
        and exam.created_by != current_user.id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view assignments for your own examinations.",
        )

    assignments = db.query(
        ExamQuestion,
        QuestionBank,
        (QuestionBank.question_image_data.isnot(None) | QuestionBank.question_image_path.isnot(None)).label("question_image_available"),
    ).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).join(
        QuestionBank,
        QuestionBank.id == ExamQuestion.question_id,
    ).filter(
        ExamQuestion.exam_id == exam_id,
    ).order_by(
        ExamQuestion.question_order.asc(),
        ExamQuestion.id.asc(),
    ).all()
    question_ids = [question.id for assignment, question, image_available in assignments]
    option_rows = db.query(Option).filter(
        Option.question_id.in_(question_ids or [-1])
    ).order_by(Option.question_id.asc(), Option.id.asc()).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)
    creator = db.query(User).filter(User.id == exam.created_by).first()

    return {
        "exam_id": exam_id,
        "created_by": exam.created_by,
        "created_by_name": creator.full_name if creator else "Unknown",
        "created_by_role": creator.role if creator else None,
        "total_assigned": len(assignments),
        "questions": [
            {
                "question_id": question.id,
                "question_order": assignment.question_order,
                "question_text": question.question_text,
                "question_type": getattr(
                    question.question_type,
                    "value",
                    question.question_type,
                ),
                "subject": question.subject,
                "difficulty": question.difficulty,
                "marks": get_question_maximum_marks(exam, question),
                "negative_marks": get_question_negative_marks(exam, question),
                "tags": question.tags or [],
                "question_time_limit_seconds": assignment.question_time_limit_seconds,
                "is_mandatory": bool(assignment.is_mandatory),
                "source_question_id": question.source_question_id,
                "expected_answer": question.expected_answer,
                "model_answer_text": question.model_answer_text,
                "options": [
                    {
                        "id": option.id,
                        "option_text": option.option_text,
                        "is_correct": bool(option.is_correct),
                    }
                    for option in options_by_question.get(question.id, [])
                ],
                "question_image_available": bool(question_image_available),
            }
            for assignment, question, question_image_available in assignments
        ],
    }


@router.patch("/{exam_id}/questions/{question_id}/mandatory")
def update_mandatory_question(
    exam_id: int,
    question_id: int,
    data: dict = Body(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Mark or unmark a question as mandatory for every student paper."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can change mandatory questions.")
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Mandatory questions cannot change after a student session has been created.")
    is_mandatory = data.get("is_mandatory")
    if not isinstance(is_mandatory, bool):
        raise HTTPException(status_code=400, detail="is_mandatory must be true or false.")
    assignment = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam_id,
        ExamQuestion.question_id == question_id,
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="Question is not assigned to this examination.")
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    mandatory_enabled = bool(rules.get("mandatory_questions_enabled")) and bool(exam.randomize_questions)
    if is_mandatory:
        if not exam.randomize_questions:
            raise HTTPException(status_code=400, detail="Mandatory questions are available only when randomized question selection is enabled.")
        if not mandatory_enabled:
            raise HTTPException(status_code=400, detail="Enable mandatory question selection in the examination settings first.")
        if assignment.is_mandatory is not True:
            mandatory_count = db.query(ExamQuestion.id).filter(
                ExamQuestion.exam_id == exam_id,
                ExamQuestion.is_mandatory.is_(True),
            ).count()
            configured_mandatory_count = rules.get("mandatory_question_count")
            mandatory_limit = int(configured_mandatory_count) if configured_mandatory_count not in (None, "") else int(exam.total_questions or 0)
            if mandatory_count >= mandatory_limit:
                raise HTTPException(
                    status_code=400,
                    detail=f"You configured exactly {mandatory_limit} mandatory question(s). No more can be selected.",
                )
    assignment.is_mandatory = is_mandatory
    _audit_exam_action(db, current_user.id, "exam_mandatory_question_updated", {
        "exam_id": exam_id, "question_id": question_id, "is_mandatory": is_mandatory,
    })
    db.commit()
    return {"message": "Mandatory question setting saved.", "question_id": question_id, "is_mandatory": is_mandatory}


# ==========================================
# QUESTION BANK AND EXAM WORKFLOW REQUESTS
# ==========================================

class ReuseQuestionsRequest(BaseModel):
    question_ids: list[int] = Field(min_length=1, max_length=500)


class AssignStudentsRequest(BaseModel):
    student_ids: list[int] = Field(min_length=1, max_length=2000)


class QuestionTimerRequest(BaseModel):
    seconds: int | None = Field(default=None, ge=1, le=7200)


class QuestionNegativeMarksRequest(BaseModel):
    negative_marks: float = Field(default=0.0, ge=0, allow_inf_nan=False)


class ConfigurationSolutionRequest(BaseModel):
    issue_index: int = Field(ge=0, le=100)


# ==========================================
# LIST PREVIOUS QUESTION BANKS AVAILABLE FOR REUSE
# ==========================================

@router.get("/{exam_id}/question-bank/sources")
def list_reusable_question_banks(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """List completed/previous exam banks the current creator may reuse."""

    target = db.query(Exam).filter(Exam.id == exam_id).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if current_user.role != UserRole.ADMIN.value and target.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can manage this question bank.")

    query = db.query(Exam, ExamQuestion, QuestionBank).join(
        ExamQuestion, ExamQuestion.exam_id == Exam.id
    ).join(
        QuestionBank, QuestionBank.id == ExamQuestion.question_id
    ).filter(
        Exam.id < target.id,
    )

    rows = query.order_by(Exam.id.desc(), ExamQuestion.question_order.asc()).all()
    banks = {}
    for source_exam, assignment, question in rows:
        bank = banks.setdefault(source_exam.id, {
            "source_exam_id": source_exam.id,
            "source_exam_title": source_exam.title,
            "subject": source_exam.subject,
            "questions": [],
        })
        bank["questions"].append({
            "question_id": question.id,
            "question_text": question.question_text,
            "question_type": getattr(question.question_type, "value", question.question_type),
            "difficulty": question.difficulty,
            "marks": question.marks,
            "source_question_id": question.source_question_id,
        })
    return {"exam_id": exam_id, "banks": list(banks.values())}


# ==========================================
# COPY QUESTIONS INTO THE NEW EXAMINATION BANK
# ==========================================

@router.post("/{exam_id}/question-bank/reuse", status_code=status.HTTP_201_CREATED)
def reuse_questions_from_previous_banks(
    exam_id: int,
    data: ReuseQuestionsRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Copy selected previous-bank questions as independent exam snapshots."""

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can add questions.")
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="The question bank is locked after an exam session is created.")
    if len(data.question_ids) != len(set(data.question_ids)):
        raise HTTPException(status_code=400, detail="Duplicate question IDs are not allowed.")

    source_rows = db.query(QuestionBank).filter(
        QuestionBank.id.in_(data.question_ids)
    ).all()
    if len(source_rows) != len(data.question_ids):
        raise HTTPException(status_code=404, detail="One or more source questions do not exist.")

    already_reused = {
        row[0] for row in db.query(QuestionBank.source_question_id).join(
            ExamQuestion, ExamQuestion.question_id == QuestionBank.id
        ).filter(
            ExamQuestion.exam_id == exam_id,
            QuestionBank.source_question_id.isnot(None),
        ).all()
    }
    if set(data.question_ids).intersection(already_reused):
        raise HTTPException(
            status_code=409,
            detail="One or more selected source questions are already copied into this examination bank.",
        )

    source_ids = {question.id for question in source_rows}
    source_assignments = db.query(ExamQuestion, Exam).join(
        Exam, Exam.id == ExamQuestion.exam_id
    ).filter(ExamQuestion.question_id.in_(source_ids)).all()
    allowed_source_ids = set()
    for assignment, source_exam in source_assignments:
        if source_exam.id >= exam_id:
            continue
        # Admins and Examiners can browse all creators' question banks.
        # Only the destination examination itself remains owner-editable.
        if source_exam.created_by is not None:
            allowed_source_ids.add(assignment.question_id)
    if allowed_source_ids != source_ids:
        raise HTTPException(
            status_code=403,
            detail="You may reuse only questions from question banks you are authorized to access.",
        )

    # Apply the same eligibility rules as the all-question-bank picker.
    # With no type/difficulty restrictions, any question group is eligible.
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    def is_eligible_for_exam(question):
        question_type = getattr(question.question_type, "value", question.question_type)
        difficulty = (question.difficulty or "").casefold()
        if "group_counts" in rules:
            group_counts = rules.get("group_counts") or {}
            return isinstance(group_counts, dict) and group_counts.get(f"{difficulty}|{question_type}", 0) > 0
        required_difficulty = rules.get("difficulty")
        if isinstance(required_difficulty, str) and difficulty != required_difficulty.casefold():
            return False
        difficulty_counts = rules.get("difficulty_counts")
        if difficulty_counts is not None and int(difficulty_counts.get(difficulty, 0)) <= 0:
            return False
        type_counts = rules.get("question_type_counts")
        if type_counts is not None and int(type_counts.get(question_type, 0)) <= 0:
            return False
        return True

    ineligible = [question for question in source_rows if not is_eligible_for_exam(question)]
    if ineligible:
        invalid_groups = sorted({
            f"{(question.difficulty or 'unspecified').casefold()}|{getattr(question.question_type, 'value', question.question_type)}"
            for question in ineligible
        })
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Only the question types and difficulty levels configured for this examination can be added.",
                "ineligible_groups": invalid_groups,
            },
        )

    existing_ids = {
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.exam_id == exam_id,
            ExamQuestion.question_id.in_(data.question_ids),
        ).all()
    }
    if existing_ids:
        raise HTTPException(status_code=409, detail="One or more questions are already in this examination bank.")

    last_assignment = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam_id
    ).order_by(
        ExamQuestion.question_order.desc(),
        ExamQuestion.id.desc(),
    ).first()
    last_order = (last_assignment.question_order or 0) if last_assignment else 0
    marks_by_group = {}
    existing_groups = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).all()
    for existing in existing_groups:
        group_key = (
            getattr(existing.question_type, "value", existing.question_type),
            existing.difficulty,
        )
        marks_by_group[group_key] = float(existing.marks or 0)

    new_questions = []
    try:
        for source in source_rows:
            group_key = (
                getattr(source.question_type, "value", source.question_type),
                source.difficulty,
            )
            # These are independent snapshots. Preserve each source question's
            # marks unless the creator selected explicit group-based marks.
            configured_group_marks = rules.get("marks_by_group") or {}
            group_mark_key = f"{(source.difficulty or 'unspecified').casefold()}|{getattr(source.question_type, 'value', source.question_type)}"
            exam_marks = (
                configured_group_marks.get(group_mark_key, float(source.marks or 1.0))
                if isinstance(configured_group_marks, dict) and configured_group_marks
                else float(source.marks or 1.0)
            )
            marks_by_group[group_key] = exam_marks

            copied = QuestionBank(
                question_text=source.question_text,
                question_type=source.question_type,
                subject=source.subject,
                difficulty=source.difficulty,
                expected_answer=source.expected_answer,
                model_answer_text=source.model_answer_text,
                question_image_path=source.question_image_path,
                question_image_data=source.question_image_data,
                question_image_mime_type=source.question_image_mime_type,
                expected_answer_image_data=source.expected_answer_image_data,
                expected_answer_image_mime_type=source.expected_answer_image_mime_type,
                marks=exam_marks,
                negative_marks=float(source.negative_marks or 0) if exam.negative_marking else 0.0,
                tags=list(source.tags or []),
                created_by=current_user.id,
                source_question_id=source.id,
            )
            db.add(copied)
            db.flush()
            for option in source.options:
                db.add(Option(
                    question_id=copied.id,
                    option_text=option.option_text,
                    is_correct=option.is_correct,
                ))
            new_questions.append(copied)

        configured_time_limits = (exam.selection_rules or {}).get("question_time_limits", {})
        for offset, copied in enumerate(new_questions, start=1):
            copied_type = getattr(copied.question_type, "value", copied.question_type)
            db.add(ExamQuestion(
                exam_id=exam_id,
                question_id=copied.id,
                question_order=last_order + offset,
                question_time_limit_seconds=configured_time_limits.get(
                    f"{copied.difficulty}|{copied_type}"
                ),
            ))
        _audit_exam_action(db, current_user.id, "exam_questions_reused", {
            "exam_id": exam_id,
            "source_question_ids": data.question_ids,
            "copied_question_ids": [question.id for question in new_questions],
        })
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return {
        "message": "Questions copied into this examination as independent snapshots.",
        "exam_id": exam_id,
        "copied_question_ids": [question.id for question in new_questions],
        "source_question_ids": [question.source_question_id for question in new_questions],
    }


# ==========================================
# DELETE THE COMPLETE EXAMINATION QUESTION BANK
# ==========================================

@router.delete("/{exam_id}/question-bank")
def delete_exam_question_bank(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Delete one exam's bank links without deleting reused/original records."""

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can delete this question bank.")
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(
            status_code=409,
            detail="A question bank cannot be deleted after an exam session has been created.",
        )

    assignments = db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam_id).all()
    question_ids = [item.question_id for item in assignments]
    for assignment in assignments:
        db.delete(assignment)
    db.flush()

    # Remove only unused, locally-created snapshots. Resolve every safety
    # dependency in batches instead of querying separately for each question.
    candidate_questions = db.query(QuestionBank).options(
            defer(QuestionBank.question_image_data),
            defer(QuestionBank.expected_answer_image_data),
        ).filter(
        QuestionBank.id.in_(question_ids or [-1]),
        QuestionBank.created_by == current_user.id,
    ).all()
    candidate_ids = {question.id for question in candidate_questions}
    still_assigned_ids = {
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    answered_ids = {
        row[0] for row in db.query(Answer.question_id).filter(
            Answer.question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    used_as_source_ids = {
        row[0] for row in db.query(QuestionBank.source_question_id).filter(
            QuestionBank.source_question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    removed_question_ids = sorted(
        candidate_ids - still_assigned_ids - answered_ids - used_as_source_ids
    )
    for question in candidate_questions:
        if question.id in removed_question_ids:
            db.delete(question)

    active_assignments = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.is_active.is_(True),
    ).all()
    for student_assignment in active_assignments:
        student_assignment.is_active = False

    _audit_exam_action(db, current_user.id, "exam_question_bank_deleted", {
        "exam_id": exam_id,
        "removed_bank_entries": len(assignments),
        "removed_question_records": removed_question_ids,
        "deactivated_student_assignments": [
            item.student_id for item in active_assignments
        ],
    })
    db.commit()
    return {
        "message": "The examination question bank was deleted. Shared source questions and questions used by other exams were preserved.",
        "exam_id": exam_id,
        "removed_question_records": removed_question_ids,
        "removed_bank_entries": len(assignments),
    }


# ==========================================
# ASSIGN EXAM TO SELECTED STUDENTS
# ==========================================

def _assignment_progress_event(progress: int, label: str) -> tuple[str, dict]:
    return ("progress", {"progress": progress, "label": label})


def _assign_exam_to_students_with_progress(exam_id, data, db, current_user):
    """Perform one atomic assignment while yielding server-side progress milestones."""
    try:
        if len(data.student_ids) != len(set(data.student_ids)):
            raise HTTPException(status_code=400, detail="Duplicate student IDs are not allowed.")
        yield _assignment_progress_event(12, "Assignment request validated")

        exam = db.query(Exam).filter(Exam.id == exam_id).first()
        if exam is None:
            raise HTTPException(status_code=404, detail="Exam not found.")
        if current_user.role != UserRole.ADMIN.value and exam.created_by != current_user.id:
            raise HTTPException(status_code=403, detail="Only the exam creator can assign students.")
        scheduled_end = normalize_to_naive_utc(exam.end_time)
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
        if scheduled_end is not None and now_utc >= scheduled_end:
            raise HTTPException(status_code=409, detail="Exam has ended. New students cannot be assigned.")

        students = db.query(User).filter(User.id.in_(data.student_ids)).all()
        if len(students) != len(data.student_ids) or any(
            student.role != UserRole.STUDENT.value or not student.is_active
            for student in students
        ):
            raise HTTPException(status_code=400, detail="Every assigned account must be an active Student.")
        yield _assignment_progress_event(25, "Examination and student validation completed")

        selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        uses_type_difficulty_configuration = any(
            key in selection_rules
            for key in ("group_counts", "difficulty", "difficulty_counts", "question_type_counts")
        )
        # Assignment changes the class size but never allocates papers before
        # the published schedule opens. Capacity is checked again at publication.
        freeze_paper_on_assignment = False
        student_ids = [student.id for student in students]
        existing_assignments = db.query(ExamAssignment).filter(
            ExamAssignment.exam_id == exam_id,
            ExamAssignment.student_id.in_(student_ids or [-1]),
        ).order_by(ExamAssignment.id.asc()).all()
        assignment_by_student = {}
        for assignment in existing_assignments:
            assignment_by_student.setdefault(assignment.student_id, assignment)

        existing_sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
            ExamSession.exam_id == exam_id,
            ExamSession.student_id.in_(student_ids or [-1]),
        ).order_by(ExamSession.id.asc()).all()
        session_by_student = {}
        for student_session in existing_sessions:
            session_by_student.setdefault(student_session.student_id, student_session)
        yield _assignment_progress_event(38, "Existing assignments and sessions loaded")

        # Paper allocation is finalized by the shared class validator before
        # publication. For already-published exams, the helper below allocates
        # papers immediately when new students are assigned.
        yield _assignment_progress_event(50, "Question-paper generation rules prepared")

        total_students = max(1, len(students))
        for index, student in enumerate(students):
            assignment = assignment_by_student.get(student.id)
            student_session = session_by_student.get(student.id)
            student_has_started_session = bool(
                student_session is not None
                and (
                    student_session.started_at is not None
                    or student_session.prestart_stage is not None
                    or student_session.prestart_expires_at is not None
                    or student_session.status != "not_started"
                )
            )
            # A revoked student's existing paper and attempt are retained.
            # Reassignment restores access to that same paper rather than
            # consuming another random paper.
            progress = 51 + math.ceil(((index + 1) / total_students) * 11)
            yield _assignment_progress_event(progress, "Checking student sessions and generating individual papers")
        yield _assignment_progress_event(62, "Question-paper processing completed")

        for index, student in enumerate(students):
            assignment = assignment_by_student.get(student.id)
            student_session = session_by_student.get(student.id)
            if assignment is None:
                db.add(ExamAssignment(
                    exam_id=exam_id,
                    student_id=student.id,
                    assigned_by=current_user.id,
                    is_active=True,
                ))
            else:
                assignment.is_active = True
                assignment.assigned_by = current_user.id

            # Keep the durable student-session record for assignment/status
            # reporting, but deliberately leave its paper fields empty. The
            # question paper is generated and reserved only when the student
            # enters after the published schedule has started.
            if student_session is None:
                db.add(ExamSession(
                    exam_id=exam_id,
                    student_id=student.id,
                    started_at=None,
                    expires_at=None,
                    status="not_started",
                    selected_question_ids=None,
                    question_marks_snapshot=None,
                    visited_question_ids=[],
                ))

            progress = 63 + math.ceil(((index + 1) / total_students) * 12)
            yield _assignment_progress_event(progress, "Creating student assignments and examination sessions")
        yield _assignment_progress_event(75, "Student assignment records prepared")
        db.flush()
        scheduled_start = normalize_to_naive_utc(exam.start_time)
        active_student_ids = [row[0] for row in db.query(ExamAssignment.student_id).filter(
            ExamAssignment.exam_id == exam_id,
            ExamAssignment.is_active.is_(True),
        ).order_by(ExamAssignment.student_id.asc()).all()]
        has_assigned_questions = db.query(ExamQuestion.id).filter(
            ExamQuestion.exam_id == exam_id
        ).first() is not None
        if exam.randomize_questions is not False and has_assigned_questions:
            maximum_capacity = calculate_maximum_paper_capacity(exam, db)
            if len(active_student_ids) > maximum_capacity:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Cannot assign {len(active_student_ids)} students: the current "
                        f"question bank and settings support at most {maximum_capacity} "
                        "distinct papers (maximum permitted pairwise overlap is 25%)."
                    ),
                )
        exam.paper_validation_fingerprint = None
        exam.paper_validation_at = None
        exam.paper_validation_by = None

        if (
            exam.published_at is not None
            and scheduled_start is not None
            and now_utc >= scheduled_start
        ):
            active_student_ids = [row[0] for row in db.query(ExamAssignment.student_id).filter(
                ExamAssignment.exam_id == exam_id,
                ExamAssignment.is_active.is_(True),
            ).order_by(ExamAssignment.student_id.asc()).all()]
            try:
                _prepare_assigned_student_papers(exam, db, active_student_ids, persist=True)
            except ValueError as error:
                detail = str(error)
                if "distinct paper" in detail.casefold() or "different question paper" in detail.casefold():
                    detail = "No random papers available. All generated random examination papers have already been allocated. You cannot assign this examination to another student."
                raise HTTPException(status_code=409, detail=detail) from error

        if freeze_paper_on_assignment:
            active_student_ids = [row[0] for row in db.query(ExamAssignment.student_id).filter(
                ExamAssignment.exam_id == exam_id,
                ExamAssignment.is_active.is_(True),
            ).order_by(ExamAssignment.student_id.asc()).all()]
            try:
                _prepare_assigned_student_papers(exam, db, active_student_ids, persist=True)
            except ValueError as error:
                raise HTTPException(status_code=400, detail=str(error)) from error

        _audit_exam_action(db, current_user.id, "exam_assigned_to_students", {
            "exam_id": exam_id,
            "student_ids": data.student_ids,
        })
        db.flush()
        yield _assignment_progress_event(87, "Audit record saved; database transaction prepared")
        yield _assignment_progress_event(88, "Committing the assignment transaction")
        db.commit()
        yield ("complete", {
            "progress": 100,
            "label": "Assignment completed",
            "message": "Examination assigned successfully.",
            "exam_id": exam_id,
            "student_ids": data.student_ids,
        })
    except Exception:
        db.rollback()
        raise


@router.post("/{exam_id}/assignments")
def assign_exam_to_students(
    exam_id: int,
    data: AssignStudentsRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    events = _assign_exam_to_students_with_progress(exam_id, data, db, current_user)
    if "text/event-stream" in request.headers.get("accept", "").lower():
        def event_stream():
            try:
                for event_name, payload in events:
                    yield f"event: {event_name}\ndata: {json.dumps(payload, default=str)}\n\n"
            except HTTPException as error:
                yield f"event: error\ndata: {json.dumps({'detail': error.detail, 'status_code': error.status_code})}\n\n"
            except Exception:
                yield f"event: error\ndata: {json.dumps({'detail': 'Assignment failed. No changes were saved.'})}\n\n"
        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    result = None
    for event_name, payload in events:
        if event_name == "complete":
            result = payload
    return result


@router.get("/{exam_id}/assignments")
def list_exam_assignments(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if current_user.role != UserRole.ADMIN.value and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view assignments only for examinations you created.")
    rows = db.query(ExamAssignment, User).join(
        User, User.id == ExamAssignment.student_id
    ).filter(
        ExamAssignment.exam_id == exam_id,
    ).order_by(User.full_name.asc()).all()
    assigner_ids = {assignment.assigned_by for assignment, _ in rows}
    assigners = db.query(User).filter(User.id.in_(assigner_ids)).all() if assigner_ids else []
    assigner_names = {user.id: user.full_name for user in assigners}
    assigner_roles = {user.id: user.role for user in assigners}

    sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
        ExamSession.exam_id == exam_id
    ).all()
    session_by_student = {
        session.student_id: session
        for session in sessions
    }
    now = datetime.utcnow()
    # Assignment history must stay responsive. Capacity is calculated by the
    # controllable background job from the question-bank page, never inline
    # while loading student assignments.
    maximum_paper_capacity = None
    capacity_calculation_error = None
    if exam.randomize_questions is not False:
        try:
            # Reuse only a completed result. Never make assignment history wait
            # for a new capacity search.
            maximum_paper_capacity = get_cached_maximum_paper_capacity(exam, db)
        except Exception as error:
            capacity_calculation_error = str(error) or error.__class__.__name__

    def student_exam_status(session):
        if session is None:
            if exam.end_time is not None and now >= exam.end_time:
                return "expired"
            if exam.start_time is None or now < exam.start_time:
                return "schedule_not_started"
            return "not_taken"
        if session.status in {"submitted", "auto_submitted"}:
            return "completed"
        if session.status == "expired":
            return "expired"
        if exam.end_time is not None and now >= exam.end_time:
            return "expired"
        if session.status == "in_progress":
            return "partially_attempted"
        if session.status == "not_started":
            if exam.start_time is None or now < exam.start_time:
                return "schedule_not_started"
            return "not_taken"
        return "not_taken"

    return {
        "exam_id": exam_id,
        "exam_end_time": exam.end_time,
        "assignment_closed": bool(exam.end_time is not None and now >= exam.end_time),
        "maximum_paper_capacity": maximum_paper_capacity,
        "capacity_calculation_error": capacity_calculation_error,
        "paper_capacity_summary": (
            {
                "maximum_distinct_papers": int(maximum_paper_capacity),
                "assigned_students": sum(1 for assignment, _ in rows if assignment.is_active),
                "remaining_capacity": max(
                    0,
                    int(maximum_paper_capacity)
                    - sum(1 for assignment, _ in rows if assignment.is_active),
                ),
                "maximum_pairwise_overlap_percent": 25,
                "distinctness_basis": "question_ids",
                "capacity_status": (
                    "sufficient"
                    if sum(1 for assignment, _ in rows if assignment.is_active)
                    <= int(maximum_paper_capacity)
                    else "insufficient"
                ),
            }
            if maximum_paper_capacity is not None else None
        ),
        "active_assigned_student_count": sum(1 for assignment, _ in rows if assignment.is_active),
        "paper_pool_counts": {
            "generated": db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam_id).count(),
            "allocated": db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam_id, ExamPaperPool.status.in_(("allocated", "locked"))).count(),
            "remaining": db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam_id, ExamPaperPool.status == "available").count(),
        },
        "students": [
            {
                "student_id": user.id,
                "full_name": user.full_name,
                "email": user.email,
                "department": user.department,
                "assigned_at": assignment.assigned_at,
                "assigned_by": assignment.assigned_by,
                "assigned_by_name": assigner_names.get(assignment.assigned_by, "Unknown"),
                "assigned_by_role": assigner_roles.get(assignment.assigned_by),
                "is_active": assignment.is_active,
                "session_id": session_by_student[user.id].id if user.id in session_by_student else None,
                "session_status": session_by_student[user.id].status if user.id in session_by_student else None,
                "student_exam_status": student_exam_status(session_by_student.get(user.id)),
            }
            for assignment, user in rows
        ],
    }


# ==========================================
# REMOVE A STUDENT FROM AN EXAMINATION
# ==========================================

@router.delete("/{exam_id}/assignments/{student_id}")
def revoke_exam_assignment(
    exam_id: int,
    student_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Stop a student's access while keeping their account and exam history."""

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")

    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the examination creator can remove student access.",
        )
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student_id,
    ).first()

    if assignment is None:
        raise HTTPException(
            status_code=404,
            detail="This student is not assigned to the examination.",
        )

    if not assignment.is_active:
        return {
            "message": "This student's examination access has already been removed.",
            "exam_id": exam_id,
            "student_id": student_id,
            "is_active": False,
        }

    scheduled_start = normalize_to_naive_utc(exam.start_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    scheduled_end = normalize_to_naive_utc(exam.end_time)
    if scheduled_end is not None and now_utc >= scheduled_end:
        raise HTTPException(status_code=409, detail="Student access cannot be revoked after the examination schedule has ended.")

    assignment.is_active = False
    student_session = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student_id,
    ).order_by(ExamSession.id.desc()).first()
    if student_session is not None:
        session_started = bool(
            student_session.started_at is not None
            or student_session.status not in (None, "not_started")
            or student_session.prestart_stage is not None
            or student_session.prestart_expires_at is not None
        )
        if not session_started:
            # Release an unstarted paper back into the available pool. Started
            # attempts keep their exact question and marks snapshots forever.
            student_session.selected_question_ids = None
            student_session.question_marks_snapshot = None
            release_unstarted_paper_allocations(exam_id, db, [student_id])
    _audit_exam_action(db, current_user.id, "exam_student_access_revoked", {
        "exam_id": exam_id,
        "student_id": student_id,
    })
    db.commit()

    return {
        "message": "Student access removed. Their account and examination history were kept.",
        "exam_id": exam_id,
        "student_id": student_id,
        "is_active": False,
    }


# ==========================================
# CONFIGURE A PER-QUESTION TIMER
# ==========================================

@router.patch("/{exam_id}/questions/{question_id}/timer")
def configure_question_timer(
    exam_id: int,
    question_id: int,
    data: QuestionTimerRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can configure question timers.")
    _ensure_exam_bank_not_started(exam, db)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Question timers cannot change after an exam session is created.")
    assignment = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam_id,
        ExamQuestion.question_id == question_id,
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="Question is not in this examination bank.")
    assignment.question_time_limit_seconds = data.seconds
    _audit_exam_action(db, current_user.id, "exam_question_timer_configured", {
        "exam_id": exam_id,
        "question_id": question_id,
        "seconds": data.seconds,
    })
    db.commit()
    return {"exam_id": exam_id, "question_id": question_id, "question_time_limit_seconds": assignment.question_time_limit_seconds}


# ==========================================
# CONFIGURE PER-QUESTION NEGATIVE MARKS
# ==========================================

@router.patch("/{exam_id}/questions/{question_id}/negative-marks")
def configure_question_negative_marks(
    exam_id: int,
    question_id: int,
    data: QuestionNegativeMarksRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can configure question penalties.")
    _ensure_exam_bank_not_started(exam, db)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Question penalties cannot change after an exam session is created.")
    question = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(
        ExamQuestion.exam_id == exam_id,
        QuestionBank.id == question_id,
    ).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question is not in this examination bank.")
    if not exam.negative_marking and data.negative_marks != 0:
        raise HTTPException(
            status_code=409,
            detail="Enable negative marking in Examination Settings before configuring question penalties.",
        )
    rules = dict(exam.selection_rules or {}) if isinstance(exam.selection_rules, dict) else {}
    negative_overrides = dict(rules.get("negative_marks_by_question") or {})
    negative_overrides[str(question_id)] = data.negative_marks
    rules["negative_marks_by_question"] = negative_overrides
    exam.selection_rules = rules
    _audit_exam_action(db, current_user.id, "exam_question_negative_marks_configured", {
        "exam_id": exam_id,
        "question_id": question_id,
        "negative_marks": data.negative_marks,
        "negative_marking_enabled": bool(exam.negative_marking),
    })
    db.commit()
    return {
        "exam_id": exam_id,
        "question_id": question_id,
        "negative_marks": data.negative_marks,
        "negative_marking_enabled": bool(exam.negative_marking),
    }


# ==========================================
# UPDATE EXAM CONFIGURATION
# ==========================================

@router.put("/{exam_id}")
def update_exam_configuration(
    exam_id: int,
    data: ExamCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can edit this exam.")
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Exam configuration is locked after a student session is created.")

    try:
        validate_exam_config(
            data.duration_minutes, data.start_time, data.end_time,
            data.selection_rules,
            data.total_questions if data.total_questions is not None else sum((data.selection_rules or {}).get("group_counts", {}).values()),
            data.gaze_tracking_sensitivity, data.max_tab_switch_warnings,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    assigned_questions = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).all()
    assigned_count = len(assigned_questions)
    configured_question_count = data.total_questions if data.total_questions is not None else sum((data.selection_rules or {}).get("group_counts", {}).values()) or None
    existing_mandatory_count = db.query(ExamQuestion.id).filter(
        ExamQuestion.exam_id == exam_id,
        ExamQuestion.is_mandatory.is_(True),
    ).count()
    new_rules = data.selection_rules if isinstance(data.selection_rules, dict) else {}
    new_mandatory_count = int(
        new_rules.get("mandatory_question_count", configured_question_count or 0) or 0
    )
    if existing_mandatory_count > new_mandatory_count:
        raise HTTPException(
            status_code=400,
            detail=f"{existing_mandatory_count} mandatory question(s) are already selected. Remove the extra selection(s) before reducing the configured mandatory count to {new_mandatory_count}.",
        )
    if existing_mandatory_count and not new_rules.get("mandatory_questions_enabled"):
        raise HTTPException(
            status_code=400,
            detail="Remove the selected mandatory questions before disabling mandatory question selection.",
        )
    # Allow the creator to save configuration while building a question pool
    # from multiple banks. Student paper generation checks the final pool size.
    configured_groups = (data.selection_rules or {}).get("group_counts") or {}
    try:
        exam.title = data.title
        exam.subject = data.subject
        exam.duration_minutes = data.duration_minutes
        exam.total_questions = configured_question_count
        exam.total_marks = data.total_marks
        exam.randomize_questions = data.randomize_questions
        exam.selection_rules = data.selection_rules
        configured_time_limits = (data.selection_rules or {}).get("question_time_limits", {})
        for assignment, question in db.query(ExamQuestion, QuestionBank).join(
            QuestionBank, QuestionBank.id == ExamQuestion.question_id
        ).filter(ExamQuestion.exam_id == exam_id).all():
            q_type = getattr(question.question_type, "value", question.question_type)
            group_key = f"{question.difficulty}|{q_type}"
            assignment.question_time_limit_seconds = configured_time_limits.get(group_key)
        if "start_time" in data.model_fields_set or "end_time" in data.model_fields_set:
            exam.start_time = normalize_schedule_input_to_naive_utc(data.start_time)
            exam.end_time = normalize_schedule_input_to_naive_utc(data.end_time)
        exam.negative_marking = data.negative_marking
        exam.proctoring_enabled = data.proctoring_enabled
        exam.gaze_tracking_sensitivity = data.gaze_tracking_sensitivity
        exam.max_tab_switch_warnings = data.max_tab_switch_warnings
        exam.suspicious_activity_limits = data.suspicious_activity_limits
        exam.suspicious_activity_enabled = data.suspicious_activity_enabled
        # Total Marks mode is saved before individual question marks are
        # finalized. The creator can then edit all question marks together and
        # use Validate Paper Configuration. Paper generation itself always
        # enforces the exact total and refuses an invalid combination.
        if exam.total_marks is None:
            try:
                generate_session_question_ids(
                    exam=exam,
                    student_id=2147483647,
                    db=db,
                )
            except ValueError as error:
                raise HTTPException(
                    status_code=400,
                    detail=f"Updated configuration cannot generate a valid paper: {error}",
                )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return {"message": "Examination configuration updated successfully.", "exam_id": exam_id}


@router.patch("/{exam_id}/proctoring-settings")
def update_exam_proctoring_settings(
    exam_id: int,
    data: dict = Body(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """Update only proctoring controls before publication and scheduled start."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can edit proctoring settings.")
    if exam.published_at is not None:
        raise HTTPException(status_code=409, detail="Proctoring settings are locked after the examination is published.")
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    if scheduled_start is not None and datetime.now(timezone.utc).replace(tzinfo=None) >= scheduled_start:
        raise HTTPException(status_code=409, detail="Proctoring settings are locked because the scheduled examination start time has been reached.")
    allowed = {"face_not_detected","multiple_faces","gaze_away","suspicious_movement","tab_switch","window_blur","webcam_error","fullscreen_exit","context_menu_attempt","copy_attempt","cut_attempt","paste_attempt","text_selection_attempt"}
    limits, enabled = data.get("suspicious_activity_limits", {}), data.get("suspicious_activity_enabled", {})
    if not isinstance(limits, dict) or set(limits) - allowed or any(isinstance(v,bool) or not isinstance(v,int) or v < 0 or v > 100 for v in limits.values()):
        raise HTTPException(status_code=422, detail="Suspicious-activity limits must use supported activities and whole numbers from 0 to 100.")
    if not isinstance(enabled, dict) or set(enabled) - allowed or any(not isinstance(v,bool) for v in enabled.values()):
        raise HTTPException(status_code=422, detail="Each suspicious-activity setting must be true or false.")
    active = data.get("proctoring_enabled", exam.proctoring_enabled)
    sensitivity = data.get("gaze_tracking_sensitivity", exam.gaze_tracking_sensitivity or 0.5)
    if not isinstance(active,bool) or isinstance(sensitivity,bool) or not isinstance(sensitivity,(int,float)) or not 0 <= float(sensitivity) <= 1:
        raise HTTPException(status_code=422, detail="Invalid proctoring enabled or gaze sensitivity value.")
    tab_limit = limits.get("tab_switch", data.get("max_tab_switch_warnings", exam.max_tab_switch_warnings or 3))
    if isinstance(tab_limit,bool) or not isinstance(tab_limit,int) or tab_limit < 0:
        raise HTTPException(status_code=422, detail="Maximum tab warnings must be a non-negative whole number.")
    exam.proctoring_enabled = active
    exam.gaze_tracking_sensitivity = float(sensitivity)
    exam.max_tab_switch_warnings = tab_limit
    exam.suspicious_activity_limits = limits
    exam.suspicious_activity_enabled = enabled
    _audit_exam_action(db, current_user.id, "exam_proctoring_settings_updated", {"exam_id": exam_id})
    db.commit()
    return {"message": "Proctoring settings updated successfully.", "exam_id": exam_id}


@router.get("/{exam_id}/eligible-students")
def list_eligible_students_for_exam(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """List active Student accounts that the exam creator may assign."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can assign students.")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    scheduled_end = normalize_to_naive_utc(exam.end_time)
    assignment_closed = bool(scheduled_end is not None and now >= scheduled_end)
    students = db.query(User).filter(
        User.role == UserRole.STUDENT.value,
        User.is_active.is_(True),
        User.is_deleted.is_(False),
        ~db.query(ExamAssignment.id).filter(
            ExamAssignment.exam_id == exam_id,
            ExamAssignment.student_id == User.id,
            ExamAssignment.is_active.is_(True),
        ).exists(),
    ).order_by(User.full_name.asc()).all()
    return {
        "assignment_closed": assignment_closed,
        "message": "Exam has ended. New students cannot be assigned." if assignment_closed else None,
        "students": [
            {"id": student.id, "full_name": student.full_name, "email": student.email, "department": student.department}
            for student in students
        ]
    }


@router.delete("/{exam_id}/assignments/{student_id}")
def remove_exam_assignment(
    exam_id: int,
    student_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Revoke one student's access without deleting exam or attempt history."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can manage assignments.")
    if exam.published_at is not None:
        raise HTTPException(status_code=409, detail="Unpublish the examination before changing its student assignments.")
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student_id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="Active student assignment not found.")
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if scheduled_start is not None and now_utc >= scheduled_start:
        raise HTTPException(status_code=409, detail="Student access can only be revoked before the scheduled start time.")
    assignment.is_active = False
    _audit_exam_action(db, current_user.id, "exam_student_access_revoked", {
        "exam_id": exam_id,
        "student_id": student_id,
    })
    db.commit()
    return {"message": "Student access to this examination has been revoked.", "exam_id": exam_id, "student_id": student_id}


@router.post("/{exam_id}/configuration-solution")
def generate_exam_configuration_solution(
    exam_id: int,
    data: ConfigurationSolutionRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Generate a read-only proposal that can make an exact paper possible."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can generate a solution.")
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Exam configuration is locked after a student session is created.")

    rows = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).order_by(
        ExamQuestion.question_order.asc(), ExamQuestion.id.asc()
    ).all()
    rules = dict(exam.selection_rules) if isinstance(exam.selection_rules, dict) else {}
    group_counts = dict(rules.get("group_counts") or {})
    available_by_group = {}
    for question in rows:
        question_type = getattr(question.question_type, "value", question.question_type)
        difficulty = getattr(question.difficulty, "value", question.difficulty)
        key = f"{str(difficulty).casefold()}|{question_type}"
        available_by_group.setdefault(key, []).append(question)

    required_questions = int(exam.total_questions or sum(group_counts.values()) or len(rows))
    count_issues = []
    if len(rows) < required_questions:
        count_issues.append("total")
    for key, required in group_counts.items():
        if isinstance(required, int) and required > len(available_by_group.get(key, [])):
            count_issues.append(key)

    def nearest_attainable_total_marks(proposed_groups, proposed_count):
        """Find the closest achievable paper maximum for a proposed question count."""
        if exam.total_marks is None:
            return None
        target_cents = round(float(exam.total_marks) * 100)
        if target_cents <= 0 or not math.isclose(target_cents / 100, float(exam.total_marks), rel_tol=0, abs_tol=0.0001):
            raise HTTPException(status_code=409, detail="Total Marks must be positive and contain no more than two decimal places before a solution can be generated.")

        def mark_cents(question):
            question_type = getattr(question.question_type, "value", question.question_type)
            difficulty = getattr(question.difficulty, "value", question.difficulty)
            group_key = f"{difficulty}|{question_type}"
            individual = rules.get("question_marks") if isinstance(rules.get("question_marks"), dict) else {}
            group_marks = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
            value = individual.get(str(question.id), group_marks.get(group_key, question.marks or 0))
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise HTTPException(status_code=409, detail=f"Question {question.id} has invalid or missing maximum marks. Correct its marks before generating a solution.")
            cents = round(float(value) * 100)
            if not math.isclose(cents / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise HTTPException(status_code=409, detail=f"Question {question.id} has marks with more than two decimal places. Correct its marks before generating a solution.")
            return cents

        def pool_totals(pool, count):
            states = {(0, 0)}
            for question in pool:
                cents = mark_cents(question)
                for selected_count, amount in list(states):
                    if selected_count < count:
                        states.add((selected_count + 1, amount + cents))
                if len(states) > 150000:
                    raise HTTPException(status_code=409, detail="The question bank has too many possible mark combinations for a safe automatic proposal. Review Total Marks manually.")
            return {amount for selected_count, amount in states if selected_count == count}

        if proposed_groups:
            combined_totals = {0}
            for group_key, required in sorted(proposed_groups.items()):
                if required <= 0:
                    continue
                options = pool_totals(available_by_group.get(group_key, []), required)
                if not options:
                    raise HTTPException(status_code=409, detail=f"The proposed group {group_key} cannot supply its required question count.")
                combined_totals = {left + right for left in combined_totals for right in options}
                if len(combined_totals) > 150000:
                    raise HTTPException(status_code=409, detail="The question bank has too many possible mark combinations for a safe automatic proposal. Review Total Marks manually.")
        else:
            eligible_pool = list(rows)
            if rules.get("difficulty") and not rules.get("difficulty_counts") and not rules.get("question_type_counts"):
                eligible_pool = [question for question in eligible_pool if getattr(question.difficulty, "value", question.difficulty) == rules["difficulty"]]
            if isinstance(rules.get("difficulty_counts"), dict):
                eligible_pool = [question for question in eligible_pool if getattr(question.difficulty, "value", question.difficulty) in rules["difficulty_counts"]]
            if isinstance(rules.get("question_type_counts"), dict):
                eligible_pool = [question for question in eligible_pool if getattr(question.question_type, "value", question.question_type) in rules["question_type_counts"]]
            combined_totals = pool_totals(eligible_pool, proposed_count)

        if not combined_totals:
            raise HTTPException(status_code=409, detail="No valid question combination can produce a positive paper maximum from the currently assigned questions.")
        nearest_cents = min(combined_totals, key=lambda amount: (abs(amount - target_cents), amount))
        if nearest_cents <= 0:
            raise HTTPException(status_code=409, detail="The available questions do not produce a positive paper maximum.")
        return nearest_cents / 100

    # Keep the existing question-shortage solution behaviour, while proposing
    # the nearest attainable Total Marks value when a fixed total is configured.
    if data.issue_index < len(count_issues):
        selected_issue = count_issues[data.issue_index]
        proposed_rules = dict(rules)
        proposed_groups = dict(group_counts)
        if selected_issue == "total":
            if group_counts:
                raise HTTPException(status_code=409, detail="The total question shortage is controlled by configured question groups. Generate a solution for the affected group instead.")
            eligible_rows = list(rows)
            if rules.get("difficulty") and not rules.get("difficulty_counts") and not rules.get("question_type_counts"):
                eligible_rows = [question for question in eligible_rows if getattr(question.difficulty, "value", question.difficulty) == rules["difficulty"]]
            proposed_total = len(eligible_rows)
            if proposed_total <= 0:
                raise HTTPException(status_code=409, detail="Add at least one eligible question before generating a solution.")
            proposed_marks = nearest_attainable_total_marks(None, proposed_total)
            explanation = f"Reduce Total Questions from {required_questions} to {proposed_total}, matching the questions currently assigned."
            changes = [f"Total Questions: {required_questions} → {proposed_total}"]
            if proposed_marks is not None and not math.isclose(proposed_marks, float(exam.total_marks), rel_tol=0, abs_tol=0.0001):
                changes.append(f"Total Marks: {float(exam.total_marks):g} → {proposed_marks:g}")
                explanation += f" The closest achievable Total Marks value is {proposed_marks:g}."
        else:
            available = len(available_by_group.get(selected_issue, []))
            current_count = int(proposed_groups[selected_issue])
            if available <= 0:
                raise HTTPException(status_code=409, detail=f"No {selected_issue.replace('|', ' ').upper()} questions are available. Add suitable questions before changing this group.")
            proposed_groups[selected_issue] = available
            proposed_total = sum(int(value) for value in proposed_groups.values())
            proposed_rules["group_counts"] = proposed_groups
            proposed_marks = nearest_attainable_total_marks(proposed_groups, proposed_total)
            explanation = f"Reduce the {selected_issue.replace('|', ' ').upper()} group from {current_count} to {available}, matching the available questions."
            changes = [
                f"{selected_issue.replace('|', ' ').upper()} questions: {current_count} → {available}",
                f"Total Questions: {required_questions} → {proposed_total}",
            ]
            if proposed_marks is not None and not math.isclose(proposed_marks, float(exam.total_marks), rel_tol=0, abs_tol=0.0001):
                changes.append(f"Total Marks: {float(exam.total_marks):g} → {proposed_marks:g}")
                explanation += f" The closest achievable Total Marks value is {proposed_marks:g}."
    else:
        # For an exact-marks validation issue, first try to keep the requested
        # question count and total marks by finding another valid group mix.
        try:
            generate_session_question_ids(exam=exam, student_id=2147483647, db=db)
        except ValueError as generation_error:
            message = str(generation_error).casefold()
            if "total marks" not in message and "exactly" not in message and "maximum marks" not in message:
                raise HTTPException(status_code=409, detail=f"No safe automatic solution is available for this issue: {generation_error}")
        else:
            raise HTTPException(status_code=409, detail="The paper can already be generated. Validate the latest configuration again.")

        if exam.total_marks is None:
            raise HTTPException(status_code=409, detail="This issue is not an exact Total Marks problem. Review the validation suggestions.")

        target_cents = round(float(exam.total_marks) * 100)
        if target_cents <= 0 or not math.isclose(target_cents / 100, float(exam.total_marks), rel_tol=0, abs_tol=0.0001):
            raise HTTPException(status_code=409, detail="Total Marks must be positive and contain no more than two decimal places before a solution can be generated.")

        def effective_mark_cents(question):
            question_type = getattr(question.question_type, "value", question.question_type)
            difficulty = getattr(question.difficulty, "value", question.difficulty)
            group_key = f"{difficulty}|{question_type}"
            individual = rules.get("question_marks")
            group_marks = rules.get("marks_by_group")
            if isinstance(individual, dict) and individual:
                value = individual.get(str(question.id), question.marks or 0)
            elif isinstance(group_marks, dict):
                value = group_marks.get(group_key, question.marks or 0)
            else:
                value = question.marks or 0
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise HTTPException(status_code=409, detail=f"Question {question.id} has invalid or missing maximum marks. Correct its marks before generating a solution.")
            cents = round(float(value) * 100)
            if not math.isclose(cents / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise HTTPException(status_code=409, detail=f"Question {question.id} has marks with more than two decimal places. Correct its marks before generating a solution.")
            return cents

        eligible = list(rows)
        if rules.get("difficulty") and not rules.get("difficulty_counts") and not rules.get("question_type_counts"):
            eligible = [q for q in eligible if getattr(q.difficulty, "value", q.difficulty) == rules["difficulty"]]
        if required_questions <= 0 or required_questions > len(eligible):
            raise HTTPException(status_code=409, detail="There are not enough eligible questions to build a paper with the configured question count.")

        # A bounded subset-sum search uses integer cents to avoid floating-point
        # errors. It stores one deterministic question combination per state.
        def find_exact_subset(target, count):
            states = {(0, 0): ()}
            for question in eligible:
                cents = effective_mark_cents(question)
                for (selected_count, amount), selected_ids in list(states.items()):
                    if selected_count >= count or amount + cents > target:
                        continue
                    key = (selected_count + 1, amount + cents)
                    if key not in states:
                        states[key] = selected_ids + (question.id,)
                if len(states) > 150000:
                    return None
            return states.get((count, target))

        selected_ids = find_exact_subset(target_cents, required_questions)
        proposed_rules = dict(rules)
        proposed_total = required_questions
        proposed_marks = float(exam.total_marks)
        if selected_ids is not None and group_counts:
            # Keep the exact total marks and number of questions, changing only
            # the configured group mix to match a feasible eligible subset.
            proposed_groups = {}
            question_by_id = {q.id: q for q in eligible}
            for question_id in selected_ids:
                question = question_by_id[question_id]
                question_type = getattr(question.question_type, "value", question.question_type)
                difficulty = getattr(question.difficulty, "value", question.difficulty)
                key = f"{str(difficulty).casefold()}|{question_type}"
                proposed_groups[key] = proposed_groups.get(key, 0) + 1
            proposed_rules["group_counts"] = proposed_groups
            explanation = f"Keep {required_questions} questions and Total Marks at {proposed_marks:g}. The system found an eligible combination with a different question-type/difficulty distribution."
            changes = [
                "Total Questions: unchanged",
                f"Total Marks: unchanged at {proposed_marks:g}",
                "Question group counts: " + ", ".join(f"{key.replace('|', ' / ')} = {value}" for key, value in sorted(proposed_groups.items())),
            ]
        else:
            # If the exact requested marks cannot be reached with any available
            # group mix, preserve the creator's group counts and find the nearest
            # attainable total for that exact count/distribution.
            if group_counts:
                grouped_options = []
                for group_key, required in sorted(group_counts.items()):
                    if not isinstance(required, int) or required < 0:
                        raise HTTPException(status_code=409, detail="Configured question-group counts are invalid. Correct them manually.")
                    pool = available_by_group.get(group_key, [])
                    if required > len(pool):
                        raise HTTPException(status_code=409, detail=f"Not enough questions are available in {group_key}. Add questions before changing Total Marks.")
                    group_states = {(0, 0): ()}
                    for question in pool:
                        cents = effective_mark_cents(question)
                        for (n, amount), ids in list(group_states.items()):
                            if n < required:
                                key = (n + 1, amount + cents)
                                if key not in group_states:
                                    group_states[key] = ids + (question.id,)
                        if len(group_states) > 150000:
                            raise HTTPException(status_code=409, detail="The question bank is too large for a safe automatic marks proposal. Review the marks manually.")
                    options = {amount: ids for (n, amount), ids in group_states.items() if n == required}
                    if not options:
                        raise HTTPException(status_code=409, detail=f"The configured group {group_key} cannot supply its required question count.")
                    grouped_options.append(options)
                combined = {0: ()}
                for options in grouped_options:
                    next_combined = {}
                    for old_amount, old_ids in combined.items():
                        for amount, ids in options.items():
                            total = old_amount + amount
                            if total not in next_combined:
                                next_combined[total] = old_ids + ids
                    combined = next_combined
                    if len(combined) > 150000:
                        raise HTTPException(status_code=409, detail="The question bank has too many possible mark combinations for a safe automatic proposal. Review Total Marks manually.")
                possible_totals = [amount for amount, ids in combined.items() if len(ids) == required_questions]
            else:
                # No group counts were requested: calculate attainable totals
                # from any eligible combination of the configured size.
                states = {(0, 0): ()}
                for question in eligible:
                    cents = effective_mark_cents(question)
                    for (n, amount), ids in list(states.items()):
                        if n < required_questions:
                            key = (n + 1, amount + cents)
                            if key not in states:
                                states[key] = ids + (question.id,)
                    if len(states) > 150000:
                        raise HTTPException(status_code=409, detail="The question bank has too many possible mark combinations for a safe automatic proposal. Review Total Marks manually.")
                possible_totals = [amount for (n, amount), ids in states.items() if n == required_questions]
            if not possible_totals:
                raise HTTPException(status_code=409, detail="No valid question combination can be generated from the currently assigned questions. Add or correct eligible questions first.")
            nearest_cents = min(possible_totals, key=lambda amount: (abs(amount - target_cents), amount))
            if nearest_cents <= 0:
                raise HTTPException(status_code=409, detail="The available questions do not produce a positive paper maximum.")
            proposed_marks = nearest_cents / 100
            explanation = f"Keep the configured {required_questions} questions and current question-group counts. The nearest achievable paper maximum using the saved question marks is {proposed_marks:g}, rather than {float(exam.total_marks):g}."
            changes = [
                f"Total Questions: unchanged at {required_questions}",
                "Question group counts: unchanged",
                f"Total Marks: {float(exam.total_marks):g} → {proposed_marks:g}",
            ]

    try:
        validate_exam_config(
            exam.duration_minutes, exam.start_time, exam.end_time,
            proposed_rules, proposed_total,
            exam.gaze_tracking_sensitivity, exam.max_tab_switch_warnings,
        )
        original_total = exam.total_questions
        original_marks = exam.total_marks
        original_rules = exam.selection_rules
        try:
            exam.total_questions = proposed_total
            exam.total_marks = proposed_marks
            exam.selection_rules = proposed_rules
            generate_session_question_ids(exam=exam, student_id=2147483647, db=db)
        finally:
            exam.total_questions = original_total
            exam.total_marks = original_marks
            exam.selection_rules = original_rules
    except ValueError as error:
        raise HTTPException(status_code=409, detail=f"The proposed change does not produce a valid paper: {error}. Please review the settings manually.")

    try:
        ai_review = _ai_review_configuration_solution(exam, rows, changes)
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail="AI solution review failed. Check the configured AI service and try again.",
        ) from error

    return {
        "exam_id": exam_id,
        "issue_index": data.issue_index,
        "explanation": explanation,
        "ai_review": ai_review,
        "changes": changes,
        "proposed_configuration": {
            "total_questions": proposed_total,
            "total_marks": proposed_marks,
            "selection_rules": proposed_rules,
        },
        "message": "AI reviewed the proposed solution. Nothing has been changed yet. Review the proposal and apply it only if you approve.",
    }




def _paper_validation_fingerprint(exam: Exam, db: Session) -> str:
    """Fingerprint every value that can change a student's generated paper."""
    question_rows = db.query(ExamQuestion, QuestionBank).join(
        QuestionBank, QuestionBank.id == ExamQuestion.question_id,
    ).filter(
        ExamQuestion.exam_id == exam.id,
    ).order_by(ExamQuestion.question_order.asc(), ExamQuestion.id.asc()).all()
    question_ids = [question.id for _, question in question_rows]
    option_rows = db.query(Option).filter(
        Option.question_id.in_(question_ids or [-1]),
    ).order_by(Option.question_id.asc(), Option.id.asc()).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append({
            "id": option.id,
            "text": option.option_text,
            "is_correct": bool(option.is_correct),
        })
    active_student_ids = [
        row[0] for row in db.query(ExamAssignment.student_id).filter(
            ExamAssignment.exam_id == exam.id,
            ExamAssignment.is_active.is_(True),
        ).order_by(ExamAssignment.student_id.asc()).all()
    ]
    payload = {
        "active_student_ids": active_student_ids,
        "exam": {
            "total_questions": exam.total_questions,
            "total_marks": exam.total_marks,
            "randomize_questions": exam.randomize_questions,
            "selection_rules": exam.selection_rules or {},
            "duration_minutes": exam.duration_minutes,
            "negative_marking": exam.negative_marking,
        },
        "questions": [{
            "id": question.id,
            "order": assignment.question_order,
            "mandatory": bool(assignment.is_mandatory),
            "time_limit": assignment.question_time_limit_seconds,
            "text": question.question_text,
            "type": getattr(question.question_type, "value", question.question_type),
            "difficulty": getattr(question.difficulty, "value", question.difficulty),
            "marks": question.marks,
            "negative_marks": question.negative_marks,
            "expected_answer": question.expected_answer,
            "model_answer_text": question.model_answer_text,
            "options": options_by_question.get(question.id, []),
        } for assignment, question in question_rows],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _ai_suggest_fallback_question_marks(exam: Exam, questions: list[QuestionBank]) -> dict | None:
    """Ask the configured AI model for a mark proposal; deterministic rules remain authoritative."""
    if os.getenv("PYTEST_CURRENT_TEST") or not get_ai_api_key(allow_openai_fallback=True):
        return None
    question_context = []
    for question in questions:
        minimum, maximum = get_fallback_question_mark_bounds(question)
        question_context.append({
            "question_id": str(question.id),
            "question_type": getattr(question.question_type, "value", question.question_type),
            "difficulty": getattr(question.difficulty, "value", question.difficulty),
            "question_text": (question.question_text or "")[:240],
            "allowed_marks": {"minimum": minimum, "maximum": maximum},
        })
    try:
        client = create_ai_client(allow_openai_fallback=True, timeout=15.0)
        response = client.chat.completions.create(
            model=get_ai_model("OPENAI_MODEL"),
            temperature=0.1,
            max_tokens=500,
            response_format={"type": "json_object"},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "Allocate marks to the supplied questions for one student's examination paper. "
                        "Return JSON only as {\\\"marks\\\":{\\\"question_id\\\":number}}. "
                        "Every mark must stay within that question's allowed range and all marks must sum "
                        "to the exact configured total. Prioritize higher difficulty and longer-answer work. "
                        "Do not add or omit question IDs."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps({
                        "configured_total_marks": exam.total_marks,
                        "questions": question_context,
                    }),
                },
            ],
        )
        payload = json.loads(response.choices[0].message.content or "{}")
        marks = payload.get("marks") if isinstance(payload, dict) else None
        return marks if isinstance(marks, dict) else None
    except Exception:
        # AI is an assistive proposer only. A timeout or invalid response must
        # never prevent the deterministic, range-checked allocation from working.
        return None


def _paper_mark_signature(question_ids, marks_snapshot=None):
    """Identify a paper by its question IDs, independent of order or marks."""
    return tuple(sorted({int(question_id) for question_id in question_ids}))


def _prepare_assigned_student_papers(exam: Exam, db: Session, student_ids: list[int], persist: bool = False) -> dict:
    """Prepare a unique question-ID set per student; marks never create paper identity."""
    student_ids = list(dict.fromkeys(int(student_id) for student_id in student_ids))
    if persist and exam.randomize_questions is not False:
        counts = allocate_exam_papers_to_students(exam, db, student_ids)
        return {
            "assigned_student_count": len(student_ids),
            "papers_pre_generated": counts["allocated"],
            "distinct_papers_proven": counts["generated"],
            "marks_fallback_used": False,
            "papers_generated": counts["generated"],
            "papers_allocated": counts["allocated"],
            "papers_remaining": counts["remaining"],
        }
    if persist and exam.randomize_questions is not False:
        random.SystemRandom().shuffle(student_ids)
    else:
        student_ids.sort()
    if not student_ids:
        generate_session_question_ids(exam=exam, student_id=2147483647, db=db)
        return {
            "assigned_student_count": 0,
            "papers_pre_generated": 0,
            "distinct_papers_proven": 0,
            "marks_fallback_used": False,
        }

    published = exam.published_at is not None
    sessions = db.query(ExamSession).options(
        defer(ExamSession.face_capture_data)
    ).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.student_id.in_(student_ids),
    ).order_by(ExamSession.id.desc()).all()
    session_by_student = {}
    for student_session in sessions:
        session_by_student.setdefault(student_session.student_id, student_session)

    assigned_questions = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(
        ExamQuestion.exam_id == exam.id
    ).all()
    questions_by_id = {question.id: question for question in assigned_questions}
    if not questions_by_id:
        raise ValueError("No questions have been assigned to this examination.")

    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    mandatory_enabled = bool(rules.get("mandatory_questions_enabled")) and bool(exam.randomize_questions)
    mandatory_ids = set()
    if mandatory_enabled:
        mandatory_ids = {
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.exam_id == exam.id,
                ExamQuestion.is_mandatory.is_(True),
            ).all()
        }

    def default_marks_snapshot(question_ids):
        return {
            str(question_id): get_question_maximum_marks(exam, questions_by_id[question_id])
            for question_id in question_ids
        }

    def session_marks_snapshot(student_session, question_ids):
        snapshot = student_session.question_marks_snapshot
        expected_keys = {str(question_id) for question_id in question_ids}
        if isinstance(snapshot, dict) and set(snapshot) == expected_keys:
            return {
                key: float(value)
                for key, value in snapshot.items()
            }
        return default_marks_snapshot(question_ids)

    existing_records = []
    existing_papers = []
    used_question_sets = set()
    used_signatures = set()
    ignored_existing_student_ids = set()
    for student_id in student_ids:
        student_session = session_by_student.get(student_id)
        if student_session is None:
            if published and not persist:
                raise ValueError(
                    "This published examination has an assigned student without a saved paper. "
                    "Unpublish the examination before repairing its paper allocations."
                )
            continue

        session_has_started = bool(
            student_session.started_at is not None
            or student_session.status not in (None, "not_started")
            or student_session.prestart_stage is not None
            or student_session.prestart_expires_at is not None
        )
        saved_ids = student_session.selected_question_ids
        if saved_ids is None:
            if session_has_started:
                raise ValueError(
                    f"Student {student_id} already entered or started the examination without a saved question paper. "
                    "Do not rewrite that attempt; contact support before publishing."
                )
            if published and not persist:
                raise ValueError(
                    "This published examination has an assigned student without a saved paper. "
                    "Unpublish the examination before repairing its paper allocations."
                )
            continue

        try:
            selected_ids = get_or_create_session_question_ids(student_session, exam, db)
        except ValueError as error:
            if session_has_started or published:
                raise ValueError(
                    f"The saved paper for student {student_id} cannot be changed safely: {error}"
                ) from error
            if persist:
                student_session.selected_question_ids = None
                student_session.question_marks_snapshot = None
            ignored_existing_student_ids.add(student_id)
            continue

        snapshot = session_marks_snapshot(student_session, selected_ids)
        signature = _paper_mark_signature(selected_ids, snapshot)
        if exam.randomize_questions is not False and signature in used_signatures:
            if session_has_started or published:
                raise ValueError(
                    "Two students already have identical question papers with identical marks. "
                    "A started or published paper cannot be rewritten; unpublish before repairing unstarted papers."
                )
            # Older releases could persist duplicate unstarted papers. Keep the
            # first valid paper and rebuild only the later duplicate.
            if persist:
                student_session.selected_question_ids = None
                student_session.question_marks_snapshot = None
            ignored_existing_student_ids.add(student_id)
            continue

        used_signatures.add(signature)
        used_question_sets.add(frozenset(selected_ids))
        existing_papers.append(list(selected_ids))
        existing_records.append({
            "student_id": student_id,
            "question_ids": list(selected_ids),
            "marks_snapshot": snapshot,
        })

    if published and not persist:
        # Read-only validation verifies existing saved papers. The scheduled
        # start allocator and a permitted late assignment may persist papers.
        if len(existing_records) != len(student_ids):
            raise ValueError(
                "Unpublish the examination before creating or repairing student question papers."
            )
        return {
            "assigned_student_count": len(student_ids),
            "papers_pre_generated": 0,
            "distinct_papers_proven": len(used_signatures),
            "marks_fallback_used": any(
                isinstance(session_by_student.get(student_id).question_marks_snapshot, dict)
                for student_id in student_ids
                if session_by_student.get(student_id) is not None
            ) and any(
                len({
                    _paper_mark_signature(record["question_ids"], record["marks_snapshot"])
                    for record in existing_records
                    if frozenset(record["question_ids"]) == frozenset(candidate["question_ids"])
                }) > 1
                for candidate in existing_records
            ),
        }

    configured_total_marks = exam.total_marks

    def make_fallback_snapshot(question_ids, seed_prefix, excluded_signatures=None):
        selected_questions = [questions_by_id[question_id] for question_id in question_ids]
        fixed_marks = {
            str(question.id): get_question_maximum_marks(exam, question)
            for question in selected_questions
            if question.id in mandatory_ids
        }
        if configured_total_marks is None:
            raise ValueError("Per-student marks fallback requires a configured Total Marks value.")
        excluded = set(used_signatures) | set(excluded_signatures or ())
        current_total = exam.total_marks
        exam.total_marks = configured_total_marks
        try:
            last_error = None
            for attempt in range(max(100, len(student_ids) * 30)):
                try:
                    snapshot = allocate_fallback_question_marks(
                        exam,
                        selected_questions,
                        variation_seed=f"{seed_prefix}:{attempt}",
                        fixed_marks=fixed_marks,
                    )
                except ValueError as error:
                    last_error = error
                    break
                signature = _paper_mark_signature(question_ids, snapshot)
                if signature not in excluded:
                    return snapshot
            detail = f" {last_error}" if last_error else ""
            raise ValueError(
                "The question pool is exhausted and cannot create another paper with a different valid "
                "per-question marks allocation while keeping mandatory-question marks fixed."
                + detail
            )
        finally:
            exam.total_marks = current_total

    def generate_missing_papers(total_marks_value, allow_repeated=False):
        original_total_marks = exam.total_marks
        exam.total_marks = total_marks_value
        try:
            context = prepare_session_question_generation_context(exam, db)
            # Exact configured-mark combinations rank first. If they are
            # exhausted, the generator can select another unique question set
            # whose marks can be safely adjusted within type/level bounds.
            context["preferred_total_marks"] = original_total_marks
            # Only preserved papers for active assignees count toward capacity.
            context["previous_selections"] = list(existing_papers)
            generated_papers = {}
            generated_marks = {}
            paper_records = list(existing_records)
            signatures = set(used_signatures)
            local_question_sets = set(used_question_sets)
            fallback_used = False

            for assigned_student_id in student_ids:
                existing_session = session_by_student.get(assigned_student_id)
                if (
                    existing_session is not None
                    and existing_session.selected_question_ids is not None
                    and assigned_student_id not in ignored_existing_student_ids
                ):
                    continue

                try:
                    selected_question_ids = generate_session_question_ids(
                        exam=exam,
                        student_id=assigned_student_id,
                        db=db,
                        generation_context=context,
                    )
                    if (
                        exam.randomize_questions is not False
                        and frozenset(selected_question_ids) in local_question_sets
                    ):
                        raise ValueError(
                            "The assigned question pool cannot create a different question paper for every student."
                        )
                except ValueError as error:
                    is_capacity_exhausted = (
                        "different question paper" in str(error).casefold()
                        or "identical complete paper" in str(error).casefold()
                    )
                    if not (allow_repeated and is_capacity_exhausted and original_total_marks is not None):
                        if is_capacity_exhausted:
                            raise ValueError(
                                f"Only {len(signatures)} valid distinct paper(s) could be prepared for "
                                f"{len(student_ids)} assigned student(s). {error}"
                            ) from error
                        raise

                    # Every valid question-ID combination has been used. Reuse
                    # one of those combinations only with a new, valid marks
                    # snapshot. Mandatory questions keep their configured marks.
                    repeated = False
                    candidates = sorted(
                        paper_records,
                        key=lambda item: (
                            sum(
                                1 for record in paper_records
                                if frozenset(record["question_ids"]) == frozenset(item["question_ids"])
                            ),
                            tuple(sorted(item["question_ids"])),
                        ),
                    )
                    for source in candidates:
                        if not (set(source["question_ids"]) - mandatory_ids):
                            continue
                        try:
                            snapshot = make_fallback_snapshot(
                                source["question_ids"],
                                f"{exam.id}:{assigned_student_id}:reused",
                                excluded_signatures=signatures,
                            )
                        except ValueError:
                            continue
                        signature = _paper_mark_signature(source["question_ids"], snapshot)
                        if signature in signatures:
                            continue
                        selected_question_ids = list(source["question_ids"])
                        generated_papers[assigned_student_id] = selected_question_ids
                        generated_marks[assigned_student_id] = snapshot
                        paper_records.append({
                            "student_id": assigned_student_id,
                            "question_ids": selected_question_ids,
                            "marks_snapshot": snapshot,
                        })
                        signatures.add(signature)
                        fallback_used = True
                        repeated = True
                        break

                    if not repeated:
                        raise ValueError(
                            f"Only {len(signatures)} valid distinct paper(s) could be prepared for "
                            f"{len(student_ids)} assigned student(s). The question pool has no unused "
                            "question combination, and per-question marks cannot create another distinct "
                            "paper within the permitted type/difficulty ranges."
                        ) from error
                    continue

                generated_papers[assigned_student_id] = list(selected_question_ids)
                snapshot = default_marks_snapshot(selected_question_ids)
                if (
                    original_total_marks is not None
                    and not math.isclose(
                        sum(float(value) for value in snapshot.values()),
                        float(original_total_marks),
                        rel_tol=0,
                        abs_tol=0.0001,
                    )
                ):
                    snapshot = make_fallback_snapshot(
                        selected_question_ids,
                        f"{exam.id}:{assigned_student_id}:new",
                        excluded_signatures=signatures,
                    )
                    generated_marks[assigned_student_id] = snapshot
                    fallback_used = True

                signature = _paper_mark_signature(selected_question_ids, snapshot)
                signatures.add(signature)
                local_question_sets.add(frozenset(selected_question_ids))
                paper_records.append({
                    "student_id": assigned_student_id,
                    "question_ids": list(selected_question_ids),
                    "marks_snapshot": snapshot,
                })

            return generated_papers, signatures, generated_marks, fallback_used
        finally:
            exam.total_marks = original_total_marks

    generation_total_marks = (
        None
        if exam.randomize_questions is not False and exam.total_marks is not None
        else exam.total_marks
    )
    try:
        generated, final_signatures, generated_marks, fallback_marks_used = generate_missing_papers(
            generation_total_marks,
            allow_repeated=exam.randomize_questions is not False,
        )
    except ValueError as error:
        if str(error).startswith("Only "):
            raise
        raise ValueError(
            f"Only {len(used_signatures)} distinct question paper(s) could be prepared for "
            f"{len(student_ids)} assigned student(s). Add eligible questions or correct the "
            f"configured question distribution. {error}"
        ) from error

    if persist:
        selected_by_student = {}
        for student_id in student_ids:
            student_session = session_by_student.get(student_id)
            selected_ids = (
                student_session.selected_question_ids
                if student_session is not None and student_session.selected_question_ids is not None
                else generated.get(student_id)
            )
            if selected_ids is None:
                raise ValueError(f"No question paper was prepared for assigned student {student_id}.")
            selected_by_student[student_id] = list(selected_ids)
            if student_session is None:
                student_session = ExamSession(
                    exam_id=exam.id,
                    student_id=student_id,
                    started_at=None,
                    expires_at=None,
                    status="not_started",
                    prestart_stage=None,
                    prestart_expires_at=None,
                    selected_question_ids=list(selected_ids),
                    visited_question_ids=[],
                )
                db.add(student_session)
                session_by_student[student_id] = student_session
            else:
                student_session.selected_question_ids = list(selected_ids)

        for student_id, selected_ids in selected_by_student.items():
            student_session = session_by_student[student_id]
            if student_id in generated_marks:
                marks_snapshot = generated_marks[student_id]
            elif (
                isinstance(student_session.question_marks_snapshot, dict)
                and set(student_session.question_marks_snapshot) == {str(question_id) for question_id in selected_ids}
            ):
                marks_snapshot = {
                    key: float(value)
                    for key, value in student_session.question_marks_snapshot.items()
                }
            elif student_session.started_at is not None or student_session.status not in (None, "not_started"):
                # Never backfill or alter the marks of an already-started attempt.
                continue
            else:
                marks_snapshot = default_marks_snapshot(selected_ids)

            if not isinstance(marks_snapshot, dict) or set(marks_snapshot) != {str(question_id) for question_id in selected_ids}:
                raise ValueError(f"The saved mark allocation for student {student_id} does not match their question paper.")
            if any(
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
                for value in marks_snapshot.values()
            ):
                raise ValueError(f"The saved maximum marks for student {student_id} must all be positive finite numbers.")
            if exam.total_marks is not None and not math.isclose(
                sum(float(value) for value in marks_snapshot.values()),
                float(exam.total_marks),
                rel_tol=0,
                abs_tol=0.0001,
            ):
                raise ValueError(
                    f"The maximum marks for student {student_id}'s paper do not equal the configured Total Marks."
                )
            student_session.question_marks_snapshot = marks_snapshot
        db.flush()

    return {
        "assigned_student_count": len(student_ids),
        "papers_pre_generated": len(existing_records) + len(generated) if persist else 0,
        "distinct_papers_proven": len(final_signatures),
        "marks_fallback_used": fallback_marks_used,
    }




def _reallocate_unstarted_assigned_papers(exam: Exam, db: Session) -> dict:
    """Return every unstarted assignment's paper and allocate from the expanded pool.

    Started attempts are immutable. Unstarted papers are released first, then
    regenerated and randomly assigned across the active student cohort.
    """
    active_student_ids = [row[0] for row in db.query(
        ExamAssignment.student_id
    ).filter(
        ExamAssignment.exam_id == exam.id,
        ExamAssignment.is_active.is_(True),
    ).all()]
    if not active_student_ids:
        return {
            "assigned_student_count": 0,
            "papers_pre_generated": 0,
            "distinct_papers_proven": 0,
            "marks_fallback_used": False,
        }

    sessions = db.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.student_id.in_(active_student_ids),
    ).all()
    release_unstarted_paper_allocations(exam.id, db, active_student_ids)
    for student_session in sessions:
        has_started = bool(
            student_session.started_at is not None
            or student_session.status not in (None, "not_started")
            or student_session.prestart_stage is not None
            or student_session.prestart_expires_at is not None
        )
        if not has_started:
            student_session.selected_question_ids = None
            student_session.question_marks_snapshot = None
    db.flush()
    summary = _prepare_assigned_student_papers(
        exam, db, active_student_ids, persist=True
    )
    # New questions expand the candidate space. Rebuild/extend the persistent
    # pool after preserving started papers and reassigning only unstarted ones,
    # so generated/allocated/remaining counts stay accurate immediately.
    ensure_exam_paper_pool(exam, db)
    return summary

@router.get("/{exam_id}/validate-configuration")
def validate_exam_question_configuration(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Validate paper capacity without allocating or saving student papers."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the exam creator can validate this configuration.")

    rows = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).all()
    available_by_group = {}
    for question in rows:
        question_type = getattr(question.question_type, "value", question.question_type)
        difficulty = getattr(question.difficulty, "value", question.difficulty)
        group_key = f"{str(difficulty).casefold()}|{question_type}"
        available_by_group[group_key] = available_by_group.get(group_key, 0) + 1

    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    group_counts = rules.get("group_counts") if isinstance(rules.get("group_counts"), dict) else {}
    required_questions = int(exam.total_questions or sum(group_counts.values()) or len(rows))
    active_student_ids = [row[0] for row in db.query(ExamAssignment.student_id).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.is_active.is_(True),
    ).order_by(ExamAssignment.student_id.asc()).all()]
    issues = []
    suggestions = []
    solution_issue_indexes = []
    manual_add_suggestions = []

    if len(rows) < required_questions:
        missing = required_questions - len(rows)
        issues.append(f"The paper requires {required_questions} questions, but only {len(rows)} eligible questions are assigned ({missing} missing).")
        suggestions.append(f"Add at least {missing} eligible question(s) to this examination question bank, or reduce the total question count to no more than {len(rows)}.")
        manual_add_suggestions.append({"missing_count": missing, "question_type": None, "difficulty": None, "label": f"Add {missing} eligible question(s)"})

    for group_key, required in group_counts.items():
        available = available_by_group.get(group_key, 0)
        if isinstance(required, int) and not isinstance(required, bool) and required > available:
            missing = required - available
            readable_group = group_key.replace("|", " ").upper()
            solution_issue_indexes.append(len(issues))
            issues.append(f"{readable_group}: {required} questions are required, but only {available} are available ({missing} missing).")
            suggestions.append(f"Add at least {missing} {readable_group} question(s), or reduce this group count to no more than {available} and review the total question count and marks.")
            difficulty, question_type = group_key.split("|", 1)
            manual_add_suggestions.append({"missing_count": missing, "question_type": question_type, "difficulty": difficulty, "label": f"Add {missing} {readable_group} question(s)"})

    paper_summary = {"assigned_student_count": len(active_student_ids), "papers_pre_generated": 0, "distinct_papers_proven": 0}
    generation_error = None
    capacity_calculation_error = None
    if not issues:
        try:
            if exam.randomize_questions is not False:
                # Capacity calculation itself validates the full configured
                # question-selection and marks rules. Do not separately generate
                # one temporary paper per assigned student during validation:
                # that repeated the full combination search and delayed the
                # capacity response without persisting or allocating anything.
                maximum_capacity = calculate_maximum_paper_capacity(exam, db)
                paper_summary["maximum_paper_capacity"] = maximum_capacity
                paper_summary["distinct_papers_proven"] = maximum_capacity
                if len(active_student_ids) > maximum_capacity:
                    generation_error = (
                        f"Only {maximum_capacity} valid distinct paper(s) are available "
                        f"for {len(active_student_ids)} assigned student(s). "
                        "Add eligible questions or correct the configured question distribution."
                    )
                    issues.append(generation_error)
                elif maximum_capacity < 1:
                    # A paper must be valid even when no students have been
                    # assigned yet. In particular, reject impossible total-mark
                    # configurations instead of treating an empty assignment
                    # list as a valid examination.
                    generation_error = (
                        "No valid examination paper can be generated from the "
                        "current question bank and configured marks/settings."
                    )
                    solution_issue_indexes.append(len(issues))
                    issues.append(generation_error)
                    suggestions.extend([
                        "Review the Total Marks value against the permitted marks ranges for the selected question types and difficulty levels.",
                        "Adjust the question selection or total marks so at least one complete paper can reach the exact configured total.",
                    ])
            else:
                # A non-randomized exam has no distinct-paper capacity limit;
                # still validate that its common paper can be generated.
                publication_marker = exam.published_at
                exam.published_at = None
                try:
                    paper_summary = _prepare_assigned_student_papers(
                        exam, db, active_student_ids, persist=False
                    )
                finally:
                    exam.published_at = publication_marker
                paper_summary["maximum_paper_capacity"] = None

            exam.paper_validation_fingerprint = _paper_validation_fingerprint(exam, db)
            exam.paper_validation_at = datetime.now(timezone.utc).replace(tzinfo=None)
            exam.paper_validation_by = current_user.id

            # Validation remains read-only for papers at every schedule stage.
            # Actual randomized papers are allocated by the student-start flow
            # after the scheduled opening time has been reached.
            db.commit()
        except ValueError as error:
            db.rollback()
            exam = db.query(Exam).filter(Exam.id == exam_id).first()
            if exam is not None:
                exam.paper_validation_fingerprint = None
                exam.paper_validation_at = None
                exam.paper_validation_by = None
                db.commit()
            generation_error = str(error)
            if exam.randomize_questions is not False:
                # Prevent a second identical capacity search in the fallback
                # block below when the first calculation already failed.
                paper_summary["maximum_paper_capacity"] = None
                capacity_calculation_error = generation_error
            if generation_error.startswith("Only "):
                try:
                    paper_summary["distinct_papers_proven"] = int(generation_error.split(" ", 2)[1])
                except (ValueError, IndexError):
                    pass
            issues.append(generation_error)
            message = generation_error.casefold()
            if "total marks" in message or "exactly" in message or "maximum marks" in message:
                solution_issue_indexes.append(len(issues) - 1)
                suggestions.extend([
                    "Review the Total Marks value and the maximum marks assigned to eligible questions.",
                    "If using question-group marks, ensure every selected group has a positive maximum mark and that the configured group counts add up to the requested question count.",
                    "Add more eligible questions with suitable marks so the system can form a paper with the exact required total; do not rely on automatic question-count reduction.",
                ])
            if "time limit" in message or "duration" in message or "timer" in message:
                suggestions.extend([
                    "Add a valid time limit for every question group that may appear in the paper.",
                    "Increase the overall examination duration or reduce individual question time limits so their combined time fits.",
                ])
            if "not enough" in message or "configured group" in message or "distribution" in message:
                suggestions.extend([
                    "Compare each configured question-type/difficulty count with the available counts shown below.",
                    "Add questions to the short groups, or lower only the affected group counts and then review total questions and marks.",
                ])
            if not suggestions:
                suggestions.append("Review the question counts, difficulty/type distribution, marks, and timing settings against the available question bank, then validate again.")

    # Capacity is an independent read-only metric, not a side effect of
    # the other configuration checks. Calculate it even when an unrelated
    # validation issue (for example, a missing question count) already exists,
    # so the examiner can see the actual maximum instead of a misleading zero.
    if exam.randomize_questions is not False and "maximum_paper_capacity" not in paper_summary:
        try:
            paper_summary["maximum_paper_capacity"] = calculate_maximum_paper_capacity(exam, db)
            paper_summary["distinct_papers_proven"] = paper_summary["maximum_paper_capacity"]
        except ValueError as error:
            # Preserve a partial capacity already recovered from the generator's
            # "Only N valid distinct paper(s)" error instead of replacing it
            # with zero when the same calculation is retried independently.
            capacity = int(paper_summary.get("distinct_papers_proven") or 0)
            message = str(error)
            if capacity == 0 and message.startswith("Only "):
                try:
                    capacity = int(message.split(" ", 2)[1])
                except (ValueError, IndexError):
                    capacity = 0
            paper_summary["maximum_paper_capacity"] = capacity
            paper_summary["distinct_papers_proven"] = capacity
            if generation_error is None:
                generation_error = message
            capacity_calculation_error = message
        except Exception as error:
            capacity_calculation_error = str(error) or error.__class__.__name__
            if generation_error is None:
                generation_error = capacity_calculation_error
    elif exam.randomize_questions is False:
        # Distinct-paper capacity is not a constraint for non-randomized exams.
        paper_summary["maximum_paper_capacity"] = None

    if issues:
        exam = db.query(Exam).filter(Exam.id == exam_id).first()
        if exam is not None and exam.paper_validation_fingerprint is not None:
            exam.paper_validation_fingerprint = None
            exam.paper_validation_at = None
            exam.paper_validation_by = None
            db.commit()

    valid = not issues
    maximum_capacity = paper_summary.get("maximum_paper_capacity")
    assigned_capacity = len(active_student_ids)
    capacity_summary = None
    if exam.randomize_questions is not False and maximum_capacity is not None:
        configured_count = int(exam.total_questions or required_questions or 0)
        capacity_summary = {
            "maximum_distinct_papers": int(maximum_capacity),
            "assigned_students": assigned_capacity,
            "remaining_capacity": max(0, int(maximum_capacity) - assigned_capacity),
            "question_count_options": [
                value for value in (configured_count - 1, configured_count, configured_count + 1)
                if value > 0
            ],
            "maximum_pairwise_overlap_percent": 25,
            "distinctness_basis": "question_ids",
            "capacity_status": "sufficient" if assigned_capacity <= int(maximum_capacity) else "insufficient",
        }
    return {
        "valid": valid,
        "paper_capacity_summary": capacity_summary,
        "exam_id": exam_id,
        "required_questions": required_questions,
        "available_questions": len(rows),
        "available_by_group": available_by_group,
        "selection_rules": rules,
        "assigned_student_count": paper_summary["assigned_student_count"],
        "distinct_papers_required": len(active_student_ids) if exam.randomize_questions is not False else (1 if active_student_ids else 0),
        "distinct_papers_proven": paper_summary["distinct_papers_proven"],
        "maximum_paper_capacity": paper_summary.get("maximum_paper_capacity", paper_summary["distinct_papers_proven"]),
        "paper_capacity_shortfall": max(0, (len(active_student_ids) if exam.randomize_questions is not False else (1 if active_student_ids else 0)) - paper_summary["distinct_papers_proven"]),
        "papers_pre_generated": paper_summary["papers_pre_generated"],
        "marks_fallback_used": bool(paper_summary.get("marks_fallback_used", False)),
        "message": (
            f"Validated capacity for {paper_summary['assigned_student_count']} active student(s); "
            "no student papers were allocated or saved."
            if valid else "The examination cannot be published yet because its question paper capacity or configuration needs changes."
        ),
        "issues": issues,
        "solution_issue_indexes": solution_issue_indexes,
        "manual_add_suggestions": manual_add_suggestions,
        "suggestions": list(dict.fromkeys(suggestions)),
        "generation_error": generation_error,
        "capacity_calculation_error": capacity_calculation_error,
    }

@router.get("/{exam_id}/question-marks")
def get_exam_question_marks(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """Return the current maximum marks and their separate revision history."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if current_user.role == UserRole.EXAMINER.value and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view only your own examination marks.")

    questions = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).all()

    marks_by_group = {}
    group_counts = {}
    for question in questions:
        question_type = getattr(question.question_type, "value", question.question_type)
        key = f"{question.difficulty}|{question_type}"
        configured_marks = (exam.selection_rules or {}).get("marks_by_group", {}) if isinstance(exam.selection_rules, dict) else {}
        marks_by_group.setdefault(key, float(configured_marks.get(key, question.marks or 0)))
        group_counts[key] = group_counts.get(key, 0) + 1

    has_sessions = db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam_id
    ).first() is not None
    has_started_sessions = db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam_id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first() is not None
    is_owner = exam.created_by == current_user.id

    return {
        "exam_id": exam_id,
        "marks_by_group": marks_by_group,
        "question_marks": (
            (exam.selection_rules or {}).get("question_marks", {})
            if isinstance(exam.selection_rules, dict) else {}
        ),
        "negative_marks_by_question": (
            (exam.selection_rules or {}).get("negative_marks_by_question", {})
            if isinstance(exam.selection_rules, dict) else {}
        ),
        "group_counts": group_counts,
        "revisions_used": 0,
        "revisions_remaining": None,
        "can_edit": is_owner and not has_started_sessions,
        "has_started_sessions": has_started_sessions,
        "marks_mode": (
            (exam.selection_rules or {}).get("marks_mode")
            if isinstance(exam.selection_rules, dict) and (exam.selection_rules or {}).get("marks_mode")
            else "total" if exam.total_marks is not None else "question_groups"
        ),
        "has_sessions": has_sessions,
        "revisions": [],
    }


@router.put("/{exam_id}/question-marks")
def update_exam_question_marks(
    exam_id: int,
    data: dict = Body(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Save all pending per-question maximum and negative marks in one transaction."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can change question settings.")
    _ensure_exam_bank_not_started(exam, db, invalidate_unstarted=True)
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id, (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started")).first():
        raise HTTPException(status_code=409, detail="Question settings cannot change after a student session has been created.")

    questions = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam_id).all()
    if not questions:
        raise HTTPException(status_code=409, detail="Add questions to the bank before changing question settings.")

    question_by_id = {str(question.id): question for question in questions}
    saved_rules = dict(exam.selection_rules) if isinstance(exam.selection_rules, dict) else {}
    marks_mode = saved_rules.get("marks_mode") or ("total" if exam.total_marks is not None else "question_groups")
    updated_rules = dict(saved_rules)
    audit_details = {"exam_id": exam_id}
    changed = False

    question_marks = data.get("question_marks")
    if question_marks is not None:
        if marks_mode == "question_bank":
            raise HTTPException(status_code=409, detail="Question-bank marks are locked in this mode. Change the marks mode to Total Marks to edit individual question marks.")
        if exam.total_marks is None or marks_mode != "total":
            raise HTTPException(status_code=409, detail="Individual question marks can only be edited in Total Marks mode.")
        if not isinstance(question_marks, dict) or set(question_marks) != set(question_by_id):
            raise HTTPException(status_code=400, detail="Provide maximum marks for every question in this examination bank.")
        cleaned_marks = {}
        for question_id, value in question_marks.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise HTTPException(status_code=400, detail=f"Maximum marks for question {question_id} must be a positive number.")
            if not math.isclose(round(float(value) * 100) / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise HTTPException(status_code=400, detail=f"Maximum marks for question {question_id} must have at most two decimal places.")
            cleaned_marks[question_id] = float(value)
        existing_marks = saved_rules.get("question_marks") if isinstance(saved_rules.get("question_marks"), dict) else {}
        changed = changed or any(
            not math.isclose(float(existing_marks.get(qid, question_by_id[qid].marks or 0)), value, rel_tol=0, abs_tol=0.0001)
            for qid, value in cleaned_marks.items()
        )
        updated_rules["marks_mode"] = "total"
        updated_rules["question_marks"] = cleaned_marks
        audit_details["question_marks"] = cleaned_marks

    marks_by_group = data.get("marks_by_group")
    if marks_by_group is not None:
        if exam.total_marks is not None or marks_mode == "total":
            raise HTTPException(status_code=409, detail="This examination uses Total Marks. Individual question marks must be saved instead of marks by type/difficulty.")
        current_groups = {}
        for question in questions:
            question_type = getattr(question.question_type, "value", question.question_type)
            current_groups.setdefault(f"{question.difficulty}|{question_type}", []).append(question)
        if not isinstance(marks_by_group, dict) or set(marks_by_group) != set(current_groups):
            raise HTTPException(status_code=400, detail="Provide maximum marks for every question group in this examination bank.")
        cleaned_group_marks = {}
        for key, value in marks_by_group.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise HTTPException(status_code=400, detail=f"Maximum marks for {key} must be a positive number.")
            if not math.isclose(round(float(value) * 100) / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise HTTPException(status_code=400, detail=f"Maximum marks for {key} must have at most two decimal places.")
            cleaned_group_marks[key] = float(value)
        existing_group_marks = saved_rules.get("marks_by_group") if isinstance(saved_rules.get("marks_by_group"), dict) else {}
        changed = changed or any(
            not math.isclose(
                float(existing_group_marks.get(key, question.marks or 0)),
                cleaned_group_marks[key],
                rel_tol=0,
                abs_tol=0.0001,
            )
            for key, group_questions in current_groups.items()
            for question in group_questions
        )
        updated_rules["marks_by_group"] = cleaned_group_marks
        audit_details["marks_by_group"] = cleaned_group_marks

    negative_marks_by_question = data.get("negative_marks_by_question")
    if negative_marks_by_question is not None:
        if not isinstance(negative_marks_by_question, dict) or set(negative_marks_by_question) != set(question_by_id):
            raise HTTPException(status_code=400, detail="Provide negative marks for every question in this examination bank.")
        cleaned_negative_marks = {}
        for question_id, value in negative_marks_by_question.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise HTTPException(status_code=400, detail=f"Negative marks for question {question_id} must be a non-negative number.")
            if not math.isclose(round(float(value) * 100) / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise HTTPException(status_code=400, detail=f"Negative marks for question {question_id} must have at most two decimal places.")
            if not exam.negative_marking and value != 0:
                raise HTTPException(status_code=409, detail="Enable negative marking in Examination Settings before configuring question penalties.")
            cleaned_negative_marks[question_id] = float(value)
        existing_negative_marks = saved_rules.get("negative_marks_by_question") if isinstance(saved_rules.get("negative_marks_by_question"), dict) else {}
        changed = changed or any(
            not math.isclose(float(existing_negative_marks.get(qid, question_by_id[qid].negative_marks or 0)), value, rel_tol=0, abs_tol=0.0001)
            for qid, value in cleaned_negative_marks.items()
        )
        updated_rules["negative_marks_by_question"] = cleaned_negative_marks
        audit_details["negative_marks_by_question"] = cleaned_negative_marks

    mandatory_status_by_question = data.get("mandatory_status_by_question")
    if mandatory_status_by_question is not None:
        if not isinstance(mandatory_status_by_question, dict) or set(mandatory_status_by_question) != set(question_by_id):
            raise HTTPException(status_code=400, detail="Provide mandatory status for every question in this examination bank.")
        if any(not isinstance(value, bool) for value in mandatory_status_by_question.values()):
            raise HTTPException(status_code=400, detail="Every mandatory status must be true or false.")
        selected_mandatory_count = sum(1 for value in mandatory_status_by_question.values() if value)
        mandatory_enabled = bool(saved_rules.get("mandatory_questions_enabled")) and bool(exam.randomize_questions)
        configured_mandatory_count = saved_rules.get("mandatory_question_count")
        mandatory_limit = int(configured_mandatory_count) if configured_mandatory_count not in (None, "") else int(exam.total_questions or 0)
        if selected_mandatory_count and not mandatory_enabled:
            raise HTTPException(status_code=409, detail="Enable mandatory question selection in the examination settings first.")
        if selected_mandatory_count > mandatory_limit:
            raise HTTPException(status_code=400, detail=f"You configured at most {mandatory_limit} mandatory question(s).")
        exam_question_rows = db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam_id).all()
        exam_question_by_id = {str(row.question_id): row for row in exam_question_rows}
        if set(exam_question_by_id) != set(question_by_id):
            raise HTTPException(status_code=409, detail="The examination question list changed. Reload before saving.")
        changed = changed or any(
            bool(exam_question_by_id[qid].is_mandatory) != value
            for qid, value in mandatory_status_by_question.items()
        )
        for qid, value in mandatory_status_by_question.items():
            exam_question_by_id[qid].is_mandatory = value
        audit_details["mandatory_status_by_question"] = mandatory_status_by_question

    if not any(key in data for key in ("question_marks", "marks_by_group", "negative_marks_by_question", "mandatory_status_by_question")):
        raise HTTPException(status_code=400, detail="No question changes were provided.")
    if not changed:
        return {"message": "All question settings are already saved.", "revisions_used": 0}

    exam.selection_rules = updated_rules
    _audit_exam_action(db, current_user.id, "exam_question_settings_updated", audit_details)
    try:
        db.flush()
        if marks_by_group is not None and exam.total_marks is None and len(questions) >= int(exam.total_questions or 0):
            generate_session_question_ids(exam=exam, student_id=current_user.id, db=db)
        db.commit()
    except ValueError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error))
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Question settings could not be saved.")
    return {
        "message": "All question settings saved successfully.",
        "question_marks": updated_rules.get("question_marks", {}),
        "negative_marks_by_question": updated_rules.get("negative_marks_by_question", {}),
        "marks_by_group": updated_rules.get("marks_by_group", {}),
    }


@router.post("/{exam_id}/publish")
def publish_exam(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Record the one-time publication instant for an examination."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the examination creator can publish this exam.",
        )

    if exam.published_at is not None:
        current_fingerprint = _paper_validation_fingerprint(exam, db)
        if (
            not exam.paper_validation_fingerprint
            or exam.paper_validation_fingerprint != current_fingerprint
        ):
            raise HTTPException(
                status_code=409,
                detail="The examination settings, question bank, or active student assignments changed after validation. Unpublish before the scheduled start, validate the latest configuration, and publish again.",
            )
        published_at = exam.published_at
        if published_at.tzinfo is None:
            published_at = published_at.replace(tzinfo=timezone.utc)
        return {
            "message": "Examination was already published.",
            "exam_id": exam.id,
            "published_at": published_at.isoformat(),
        }

    has_start = exam.start_time is not None
    has_end = exam.end_time is not None
    if has_start != has_end:
        raise HTTPException(status_code=409, detail="Set both the examination start and end times, or leave both empty to publish as unscheduled.")

    scheduled_start = normalize_to_naive_utc(exam.start_time)
    scheduled_end = normalize_to_naive_utc(exam.end_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    minimum_schedule_time = now_utc + timedelta(seconds=1)
    if has_start and (
        scheduled_start is None or scheduled_end is None
        or scheduled_start < minimum_schedule_time
        or scheduled_end < minimum_schedule_time
    ):
        raise HTTPException(
            status_code=409,
            detail="The scheduled time has passed. Set a new future examination schedule before publishing.",
        )

    question_count = db.query(ExamQuestion.id).filter(
        ExamQuestion.exam_id == exam_id,
    ).count()
    if question_count < int(exam.total_questions or 0):
        raise HTTPException(
            status_code=409,
            detail="Add enough questions to the Examination Bank before publishing.",
        )
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    mandatory_count = db.query(ExamQuestion.id).filter(
        ExamQuestion.exam_id == exam_id,
        ExamQuestion.is_mandatory.is_(True),
    ).count()
    configured_mandatory_count = rules.get("mandatory_question_count")
    if configured_mandatory_count not in (None, ""):
        required_mandatory_count = int(configured_mandatory_count)
        if mandatory_count != required_mandatory_count:
            raise HTTPException(
                status_code=409,
                detail=f"Select exactly {required_mandatory_count} mandatory question(s) matching the configured constraints before publishing. Currently selected: {mandatory_count}.",
            )
    elif rules.get("mandatory_questions_enabled") and mandatory_count < 1:
        raise HTTPException(
            status_code=409,
            detail="Select at least one mandatory question, or generate mandatory questions from the selected PDF source, before publishing.",
        )
    elif not rules.get("mandatory_questions_enabled") and mandatory_count:
        raise HTTPException(
            status_code=409,
            detail="Mandatory questions are selected but the feature is not enabled in Examination Settings.",
        )
    if mandatory_count > int(exam.total_questions or 0):
        raise HTTPException(
            status_code=409,
            detail="The number of mandatory questions cannot exceed the questions in each student's paper.",
        )

    current_fingerprint = _paper_validation_fingerprint(exam, db)
    if not exam.paper_validation_fingerprint or exam.paper_validation_fingerprint != current_fingerprint:
        raise HTTPException(
            status_code=409,
            detail="Validate the examination paper after the latest question-bank, settings, or student-assignment change. Every assigned student must have a saved paper before publication.",
        )

    active_student_ids = [row[0] for row in db.query(ExamAssignment.student_id).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.is_active.is_(True),
    ).order_by(ExamAssignment.student_id.asc()).all()]
    if exam.randomize_questions is not False:
        # Publication must use the same theoretical capacity calculation as
        # validation. Re-generating a finite set of candidate papers here can
        # undercount capacity because the randomized selector is not an
        # exhaustive enumerator and may revisit a candidate.
        try:
            distinct_capacity = calculate_maximum_paper_capacity(exam, db)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if distinct_capacity < len(active_student_ids):
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Only {distinct_capacity} valid distinct paper(s) "
                    f"are available for {len(active_student_ids)} assigned student(s). "
                    "Add eligible questions or correct the configured question distribution."
                ),
            )
    else:
        try:
            paper_capacity = _prepare_assigned_student_papers(
                exam, db, active_student_ids, persist=False
            )
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        papers_required = 1 if active_student_ids else 0
        if paper_capacity["distinct_papers_proven"] < papers_required:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Only {paper_capacity['distinct_papers_proven']} valid paper(s) "
                    f"are available for {len(active_student_ids)} assigned student(s). "
                    "Add eligible questions or correct the configured question distribution."
                ),
            )

    exam.published_at = datetime.now(timezone.utc).replace(tzinfo=None)

    _audit_exam_action(db, current_user.id, "examination_published", {
        "exam_id": exam.id,
        "title": exam.title,
        "published_at": exam.published_at.isoformat(),
    })
    db.commit()
    db.refresh(exam)

    return {
        "message": "Examination published successfully.",
        "exam_id": exam.id,
        "published_at": exam.published_at.replace(tzinfo=timezone.utc).isoformat(),
    }


@router.post("/{exam_id}/unpublish")
def unpublish_exam(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Hide a published examination again, but only before its scheduled start."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can unpublish this exam.")
    if exam.published_at is None:
        return {"message": "Examination is already unpublished.", "exam_id": exam.id}

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    if scheduled_start is not None and now_utc >= scheduled_start:
        raise HTTPException(status_code=409, detail="An examination can only be unpublished before its scheduled start time.")

    started_session = db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam_id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first()
    if started_session is not None:
        raise HTTPException(status_code=409, detail="An examination cannot be unpublished after a student session has started.")

    current_fingerprint = _paper_validation_fingerprint(exam, db)
    if (
        not exam.paper_validation_fingerprint
        or exam.paper_validation_fingerprint != current_fingerprint
    ):
        raise HTTPException(
            status_code=409,
            detail=(
                "Validate the examination paper after the latest question-bank, "
                "settings, or student-assignment change before unpublishing."
            ),
        )

    exam.published_at = None
    _audit_exam_action(db, current_user.id, "examination_unpublished", {
        "exam_id": exam.id,
        "title": exam.title,
    })
    db.commit()
    return {"message": "Examination unpublished successfully. It is now hidden from all student examination sections.", "exam_id": exam.id}


@router.patch("/{exam_id}/schedule")
def update_exam_schedule(
    exam_id: int,
    data: ExamScheduleUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Update an upcoming schedule, or only its end after a published start."""
    exam = db.query(Exam).filter(Exam.id == exam_id).with_for_update().first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can schedule this exam.")
    if exam.published_at is not None:
        raise HTTPException(status_code=409, detail="Unpublish the examination before changing its schedule.")

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    minimum_schedule_time = now_utc + timedelta(seconds=1)
    current_start = normalize_to_naive_utc(exam.start_time)
    current_end = normalize_to_naive_utc(exam.end_time)

    # Once the closing time has arrived, the schedule is final.
    if exam.published_at is not None and current_end is not None and now_utc >= current_end:
        raise HTTPException(status_code=409, detail="The scheduled end time has been reached. The examination schedule can no longer be changed.")

    sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(ExamSession.exam_id == exam_id).all()

    requested_start = normalize_schedule_input_to_naive_utc(data.start_time)
    requested_end = normalize_schedule_input_to_naive_utc(data.end_time)
    if requested_start is None or requested_end is None:
        raise HTTPException(status_code=400, detail="Set both the examination start and end times.")

    # A published exam's start becomes immutable once reached. Its end may
    # still be adjusted, provided the existing schedule has not ended.
    start_is_locked = (
        current_start is not None
        and now_utc >= current_start
        and exam.published_at is not None
    )
    started_sessions = [
        session for session in sessions
        if session.started_at is not None or session.status != "not_started"
    ]
    if started_sessions and not start_is_locked:
        raise HTTPException(status_code=409, detail="The examination schedule cannot change after a student examination session has started, except for the closing time after the scheduled start.")
    if start_is_locked:
        if requested_start != current_start:
            raise HTTPException(status_code=409, detail="The scheduled start time is locked because it has already been reached.")
        if requested_end < minimum_schedule_time:
            raise HTTPException(status_code=400, detail="The new end time must be at least one second in the future.")
        if requested_end <= current_start:
            raise HTTPException(status_code=400, detail="End time must be after the scheduled start time.")
        new_start = current_start
        new_end = requested_end
    else:
        # An unpublished missed start may be moved forward for publication,
        # but both replacement values must be at least one second ahead.
        if requested_start < minimum_schedule_time:
            raise HTTPException(status_code=400, detail="Start time must be at least one second in the future.")
        if requested_end < minimum_schedule_time:
            raise HTTPException(status_code=400, detail="End time must be at least one second in the future.")
        if requested_end <= requested_start:
            raise HTTPException(status_code=400, detail="End time must be after start time.")
        new_start = requested_start
        new_end = requested_end

    exam.start_time = new_start
    exam.end_time = new_end
    for session in sessions:
        session.prestart_expires_at = new_end
    _audit_exam_action(db, current_user.id, "examination_scheduled", {
        "exam_id": exam.id,
        "start_time": new_start.isoformat(),
        "end_time": new_end.isoformat(),
    })
    db.commit()
    return {
        "message": "Examination schedule saved.",
        "exam_id": exam.id,
        "start_time": new_start.replace(tzinfo=timezone.utc).isoformat(),
        "end_time": new_end.replace(tzinfo=timezone.utc).isoformat(),
    }


# ==========================================
# DELETE AN EXAMINATION AND ITS RECORDS
# ==========================================

@router.delete("/{exam_id}")
def delete_exam(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Allow only the examination creator to delete the exam and its attempts."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")

    # Admins may view every examination, but only its creator may modify or delete it.
    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=403,
            detail="Only the examination creator can delete this examination.",
        )
    session_ids = [
        row[0] for row in db.query(ExamSession.id)
        .filter(ExamSession.exam_id == exam_id).all()
    ]
    answer_ids = []
    if session_ids:
        answer_ids = [
            row[0] for row in db.query(Answer.id)
            .filter(Answer.session_id.in_(session_ids)).all()
        ]

    try:
        if answer_ids:
            db.query(AnswerMarkRevision).filter(
                AnswerMarkRevision.answer_id.in_(answer_ids)
            ).delete(synchronize_session=False)

        # Remove exam-owned paper rows explicitly, including for databases
        # where foreign-key cascade enforcement is not enabled.
        db.query(ExamPaperPool).filter(
            ExamPaperPool.exam_id == exam_id
        ).delete(synchronize_session=False)

        if session_ids:
            # Block requests reference both the examination and its session;
            # remove them before deleting their triggering proctor events.
            db.query(ExamBlockRequest).filter(
                ExamBlockRequest.exam_id == exam_id
            ).delete(synchronize_session=False)
            db.query(ExamPaperMarkRevision).filter(
                ExamPaperMarkRevision.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
            db.query(Result).filter(
                Result.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
            db.query(ProctorEvent).filter(
                ProctorEvent.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
            db.query(Answer).filter(
                Answer.session_id.in_(session_ids)
            ).delete(synchronize_session=False)
            db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
                ExamSession.id.in_(session_ids)
            ).delete(synchronize_session=False)

        db.query(ExamAssignment).filter(
            ExamAssignment.exam_id == exam_id
        ).delete(synchronize_session=False)
        db.query(ExamConfigurationRevision).filter(
            ExamConfigurationRevision.exam_id == exam_id
        ).delete(synchronize_session=False)
        db.query(ExamQuestionMarksRevision).filter(
            ExamQuestionMarksRevision.exam_id == exam_id
        ).delete(synchronize_session=False)
        question_ids = [
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.exam_id == exam_id
            ).all()
        ]
        db.query(ExamQuestion).filter(
            ExamQuestion.exam_id == exam_id
        ).delete(synchronize_session=False)
        db.flush()

        # Remove exam-owned questions only when no other exam, answer,
        # reusable question, or named question bank still uses them.
        candidate_questions = db.query(QuestionBank).options(
            defer(QuestionBank.question_image_data),
            defer(QuestionBank.expected_answer_image_data),
        ).filter(
            QuestionBank.id.in_(question_ids or [-1]),
            QuestionBank.created_by == exam.created_by,
        ).all()
        candidate_ids = {question.id for question in candidate_questions}
        still_assigned_ids = {
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.question_id.in_(candidate_ids or {-1})
            ).distinct().all()
        }
        answered_ids = {
            row[0] for row in db.query(Answer.question_id).filter(
                Answer.question_id.in_(candidate_ids or {-1})
            ).distinct().all()
        }
        used_as_source_ids = {
            row[0] for row in db.query(QuestionBank.source_question_id).filter(
                QuestionBank.source_question_id.in_(candidate_ids or {-1})
            ).distinct().all()
        }
        bank_reference_ids = {
            row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
                QuestionCollectionItem.question_id.in_(candidate_ids or {-1})
            ).distinct().all()
        }
        removed_question_ids = sorted(
            candidate_ids - still_assigned_ids - answered_ids
            - used_as_source_ids - bank_reference_ids
        )
        for question in candidate_questions:
            if question.id in removed_question_ids:
                db.delete(question)

        _audit_exam_action(db, current_user.id, "examination_deleted", {
            "exam_id": exam_id,
            "title": exam.title,
            "deleted_sessions": len(session_ids),
            "deleted_answers": len(answer_ids),
            "removed_unused_questions": removed_question_ids,
        })
        db.delete(exam)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This examination could not be deleted because another record still depends on it.",
        )

    return {
        "message": "The examination and its related records were deleted. Questions still used by another exam or question bank were kept.",
        "exam_id": exam_id,
    }


@router.get("/{exam_id}")
def get_exam_details(
    exam_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner", "admin")),
):
    """Return examination configuration to authorized staff; Admin access is read-only unless owner."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if current_user.role == UserRole.EXAMINER.value and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view only your own examination configuration.")
    creator = db.query(User).filter(User.id == exam.created_by).first()

    # Staff examination details must show the marks for one student's paper,
    # not the sum of every question available in the examination pool.
    selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    group_counts = selection_rules.get("group_counts")
    max_marks_per_student = float(exam.total_marks) if exam.total_marks is not None else None
    if group_counts:
        bank_rows = db.query(
            QuestionBank.question_type,
            QuestionBank.difficulty,
            QuestionBank.marks,
        ).join(
            ExamQuestion,
            ExamQuestion.question_id == QuestionBank.id,
        ).filter(ExamQuestion.exam_id == exam_id).all()
        marks_by_group = {
            (getattr(question_type, "value", question_type), difficulty): float(marks or 0)
            for question_type, difficulty, marks in bank_rows
        }
        for group_key, configured_mark in (selection_rules.get("marks_by_group") or {}).items():
            if "|" in group_key:
                difficulty, question_type = group_key.split("|", 1)
                marks_by_group[(question_type, difficulty)] = float(configured_mark)
        required_groups = [
            (key.split("|", 1)[1], key.split("|", 1)[0], int(count))
            for key, count in group_counts.items()
            if "|" in key and int(count) > 0
        ]
        if required_groups and all((question_type, difficulty) in marks_by_group for question_type, difficulty, _ in required_groups):
            max_marks_per_student = sum(
                marks_by_group[(question_type, difficulty)] * count
                for question_type, difficulty, count in required_groups
            )
    elif max_marks_per_student is None:
        bank_questions = db.query(QuestionBank).join(
            ExamQuestion,
            ExamQuestion.question_id == QuestionBank.id,
        ).filter(ExamQuestion.exam_id == exam_id).all()
        if len(bank_questions) == int(exam.total_questions or 0):
            max_marks_per_student = sum(get_question_maximum_marks(exam, question) for question in bank_questions)
        elif bank_questions and exam.total_questions:
            available_marks = {float(get_question_maximum_marks(exam, question)) for question in bank_questions}
            if len(available_marks) == 1:
                max_marks_per_student = next(iter(available_marks)) * int(exam.total_questions)
    return {
        "id": exam.id,
        "title": exam.title,
        "subject": exam.subject,
        "duration_minutes": exam.duration_minutes,
        "total_questions": exam.total_questions,
        "total_marks": round(max_marks_per_student, 2) if max_marks_per_student is not None else None,
        "max_marks": round(max_marks_per_student, 2) if max_marks_per_student is not None else None,
        "randomize_questions": exam.randomize_questions,
        "selection_rules": exam.selection_rules or {},
        "start_time": exam.start_time.replace(tzinfo=timezone.utc) if exam.start_time and exam.start_time.tzinfo is None else exam.start_time,
        "end_time": exam.end_time.replace(tzinfo=timezone.utc) if exam.end_time and exam.end_time.tzinfo is None else exam.end_time,
        "published_at": exam.published_at.replace(tzinfo=timezone.utc) if exam.published_at and exam.published_at.tzinfo is None else exam.published_at,
        "negative_marking": exam.negative_marking,
        "proctoring_enabled": exam.proctoring_enabled,
        "gaze_tracking_sensitivity": exam.gaze_tracking_sensitivity,
        "max_tab_switch_warnings": exam.max_tab_switch_warnings,
        "suspicious_activity_limits": exam.suspicious_activity_limits or {},
        "suspicious_activity_enabled": exam.suspicious_activity_enabled or {},
        "created_by": exam.created_by,
        "created_by_name": creator.full_name if creator else "Unknown",
        "created_by_role": creator.role if creator else None,
        "can_manage": (
            current_user.role == UserRole.EXAMINER.value
            and exam.created_by == current_user.id
        ),
        "can_edit": (
            current_user.role == UserRole.EXAMINER.value
            and exam.created_by == current_user.id
            and (normalize_to_naive_utc(exam.start_time) is None or datetime.now(timezone.utc).replace(tzinfo=None) < normalize_to_naive_utc(exam.start_time))
            and db.query(ExamSession.id).filter(
                ExamSession.exam_id == exam_id,
                (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
            ).first() is None
        ),
    }
