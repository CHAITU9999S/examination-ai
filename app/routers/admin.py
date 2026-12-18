from datetime import datetime, timezone
import secrets

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, or_, tuple_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, defer

from app.auth import hash_password
from app.database import get_db
from app.dependencies import get_current_admin, require_role
from app.models import (
    AdminActivityLog, Answer, AnswerMarkRevision, Exam, ExamAssignment,
    ExamConfigurationRevision, ExamQuestion, ExamQuestionMarksRevision,
    ExamSession, LoginHistory, Option, PlatformSetting, ProctorEvent, QuestionBank, Result, User,
)
from app.question_bank_models import QuestionCollection, QuestionCollectionItem
from app.schemas import (
    AdminUserCreate,
    MessageResponse,
    UserResponse,
    UserRole,
    UserStatusUpdate,
)
from app.services.admin_service import (
    get_dashboard_statistics,
    record_admin_activity,
)
from app.services.session_service import (
    generate_session_question_ids,
    prepare_session_question_generation_context,
)
from app.services.exam_marks import get_question_maximum_marks


router = APIRouter(
    prefix="/admin",
    tags=["Admin Management"]
)

def _utc_iso(value):
    """Serialize database UTC timestamps with an explicit UTC offset."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _performance_grade(percentage):
    value = float(percentage or 0)
    if value >= 90:
        return "A+"
    if value >= 80:
        return "A"
    if value >= 70:
        return "B"
    if value >= 60:
        return "C"
    if value >= 50:
        return "D"
    return "F"


@router.get("/dashboard")
def admin_dashboard(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return platform statistics to authenticated Admins."""
    return get_dashboard_statistics(db)


@router.post(
    "/users",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
def create_staff_account(
    user_data: AdminUserCreate,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """Allow authenticated Admins to create Student, Examiner, and Admin accounts."""

    normalized_email = str(user_data.email).strip().lower()

    existing_user = db.query(User).filter(
        func.lower(User.email) == normalized_email
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    new_user = User(
        full_name=user_data.full_name.strip(),
        email=normalized_email,
        department=(
            user_data.department.strip()
            if user_data.department and user_data.department.strip()
            else None
        ),
        password_hash=hash_password(user_data.password),
        role=user_data.role.value,
        created_by_user_id=current_admin.id,
        is_active=True
    )

    try:
        db.add(new_user)
        db.flush()

        record_admin_activity(
            db=db,
            actor_user_id=current_admin.id,
            target_user_id=new_user.id,
            action={
                UserRole.STUDENT: "student_created",
                UserRole.EXAMINER: "examiner_created",
                UserRole.ADMIN: "admin_created",
            }[user_data.role],
            details={
                "email": normalized_email,
                "role": user_data.role.value,
                "department": new_user.department,
            },
        )

        db.commit()
        db.refresh(new_user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    return new_user


@router.get(
    "/users",
    response_model=list[UserResponse]
)
def list_users(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """Allow Admins to view all user accounts."""
    return db.query(User).filter(User.is_deleted.is_(False)).order_by(User.id).all()


@router.get("/all-activity-logs")
def list_all_role_activity_logs(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return a unified chronological audit view for Admin, Examiner, and Student activity."""
    actor = aliased(User)
    target = aliased(User)
    rows = (
        db.query(AdminActivityLog, actor, target)
        .join(actor, AdminActivityLog.actor_user_id == actor.id)
        .outerjoin(target, AdminActivityLog.target_user_id == target.id)
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(500)
        .all()
    )
    activity = [
        {
            "id": f"audit-{log.id}",
            "role": actor_user.role,
            "actor_user_id": log.actor_user_id,
            "actor_name": actor_user.full_name,
            "actor_email": actor_user.email,
            "actor_role": actor_user.role,
            "actor_identity": f"{actor_user.full_name} ({actor_user.role}) · {actor_user.email} · User ID {actor_user.id}",
            "is_current_user": actor_user.id == current_admin.id,
            "target_name": target_user.full_name if target_user else None,
            "action": log.action,
            "details": log.details or {},
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log, actor_user, target_user in rows
    ]

    # Successful sign-ins are part of the audit timeline for every account role.
    login_rows = (
        db.query(LoginHistory, User)
        .join(User, LoginHistory.user_id == User.id)
        .order_by(LoginHistory.logged_in_at.desc(), LoginHistory.id.desc())
        .limit(1000)
        .all()
    )
    for login, user in login_rows:
        activity.append({
            "id": f"login-{login.id}",
            "role": user.role,
            "actor_user_id": user.id,
            "actor_name": user.full_name,
            "actor_email": user.email,
            "actor_role": user.role,
            "actor_identity": f"{user.full_name} ({user.role}) · {user.email} · User ID {user.id}",
            "is_current_user": user.id == current_admin.id,
            "target_name": "Account sign-in",
            "action": "logged_in",
            "details": {"ip_address": login.ip_address, "user_agent": login.user_agent},
            "created_at": _utc_iso(login.logged_in_at),
        })

    # Student examination lifecycle and proctoring events are recorded on their
    # sessions rather than in the Admin/Examiner audit table.
    sessions = (
        db.query(ExamSession, User, Exam).options(defer(ExamSession.face_capture_data))
        .join(User, ExamSession.student_id == User.id)
        .join(Exam, ExamSession.exam_id == Exam.id)
        .filter(ExamSession.started_at.is_not(None))
        .order_by(ExamSession.started_at.desc())
        .limit(500)
        .all()
    )
    for session, student, exam in sessions:
        activity.append({
            "id": f"student-start-{session.id}",
            "role": "student",
            "actor_user_id": student.id,
            "actor_name": student.full_name,
            "actor_email": student.email,
            "actor_role": student.role,
            "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
            "is_current_user": student.id == current_admin.id,
            "target_name": exam.title,
            "action": "examination_started",
            "details": {"exam_id": exam.id, "exam_title": exam.title, "session_id": session.id},
            "created_at": session.started_at.isoformat() if session.started_at else None,
        })
        if session.submitted_at:
            activity.append({
                "id": f"student-submit-{session.id}",
                "role": "student",
                "actor_user_id": student.id,
                "actor_name": student.full_name,
                "actor_email": student.email,
                "actor_role": student.role,
                "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
                "is_current_user": student.id == current_admin.id,
                "target_name": exam.title,
                "action": "examination_submitted" if session.status != "auto_submitted" else "examination_auto_submitted",
                "details": {"exam_id": exam.id, "exam_title": exam.title, "session_id": session.id, "status": session.status},
                "created_at": session.submitted_at.isoformat(),
            })

    proctor_rows = (
        db.query(ProctorEvent, ExamSession, User, Exam)
        .join(ExamSession, ProctorEvent.session_id == ExamSession.id)
        .join(User, ExamSession.student_id == User.id)
        .join(Exam, ExamSession.exam_id == Exam.id)
        .order_by(ProctorEvent.created_at.desc(), ProctorEvent.id.desc())
        .limit(1000)
        .all()
    )
    for event, session, student, exam in proctor_rows:
        activity.append({
            "id": f"student-event-{event.id}",
            "role": "student",
            "actor_user_id": student.id,
            "actor_name": student.full_name,
            "actor_email": student.email,
            "actor_role": student.role,
            "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
            "is_current_user": student.id == current_admin.id,
            "target_name": exam.title,
            "action": event.event_type,
            "details": {"exam_id": exam.id, "exam_title": exam.title, "session_id": session.id, "description": event.description, "suspicion_points": event.suspicion_points},
            "created_at": event.created_at.isoformat() if event.created_at else None,
        })

    activity.sort(key=lambda item: (item["created_at"] or "", str(item["id"])), reverse=True)
    return activity[:1000]


@router.get("/examiner/activity-logs")
def list_examiner_own_and_student_activity_logs(
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    """Return the signed-in Examiner's own audit activity and student activity
    for examinations created by that Examiner only."""
    actor = aliased(User)
    target = aliased(User)
    rows = (
        db.query(AdminActivityLog, actor, target)
        .join(actor, AdminActivityLog.actor_user_id == actor.id)
        .outerjoin(target, AdminActivityLog.target_user_id == target.id)
        .filter(AdminActivityLog.actor_user_id == current_examiner.id)
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(500)
        .all()
    )
    activity = [
        {
            "id": f"examiner-audit-{log.id}",
            "role": "examiner",
            "actor_user_id": log.actor_user_id,
            "actor_name": actor_user.full_name,
            "actor_email": actor_user.email,
            "actor_role": actor_user.role,
            "actor_identity": f"{actor_user.full_name} (examiner) · {actor_user.email} · User ID {actor_user.id}",
            "is_current_user": actor_user.id == current_examiner.id,
            "target_name": target_user.full_name if target_user else None,
            "action": log.action,
            "details": log.details or {},
            "created_at": _utc_iso(log.created_at),
        }
        for log, actor_user, target_user in rows
    ]

    # Include this Examiner's own successful sign-ins in My Activity.
    login_rows = db.query(LoginHistory).filter(
        LoginHistory.user_id == current_examiner.id
    ).order_by(LoginHistory.logged_in_at.desc(), LoginHistory.id.desc()).limit(500).all()
    for login in login_rows:
        activity.append({
            "id": f"examiner-login-{login.id}",
            "role": "examiner",
            "actor_user_id": current_examiner.id,
            "actor_name": current_examiner.full_name,
            "actor_email": current_examiner.email,
            "actor_role": current_examiner.role,
            "actor_identity": f"{current_examiner.full_name} (examiner) · {current_examiner.email} · User ID {current_examiner.id}",
            "is_current_user": True,
            "target_name": "Account sign-in",
            "action": "logged_in",
            "details": {"ip_address": login.ip_address, "user_agent": login.user_agent},
            "created_at": _utc_iso(login.logged_in_at),
        })

    sessions = (
        db.query(ExamSession, User, Exam).options(defer(ExamSession.face_capture_data))
        .join(User, ExamSession.student_id == User.id)
        .join(Exam, ExamSession.exam_id == Exam.id)
        .filter(
            Exam.created_by == current_examiner.id,
            ExamSession.started_at.is_not(None),
        )
        .order_by(ExamSession.started_at.desc())
        .limit(500)
        .all()
    )
    for session, student, exam in sessions:
        activity.append({
            "id": f"student-start-{session.id}",
            "role": "student",
            "actor_user_id": student.id,
            "actor_name": student.full_name,
            "actor_email": student.email,
            "actor_role": student.role,
            "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
            "is_current_user": student.id == current_examiner.id,
            "target_name": exam.title,
            "action": "examination_started",
            "details": {"exam_id": exam.id, "exam_title": exam.title, "session_id": session.id},
            "created_at": _utc_iso(session.started_at),
        })
        if session.submitted_at:
            activity.append({
                "id": f"student-submit-{session.id}",
                "role": "student",
                "actor_user_id": student.id,
                "actor_name": student.full_name,
                "actor_email": student.email,
                "actor_role": student.role,
                "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
                "is_current_user": student.id == current_examiner.id,
                "target_name": exam.title,
                "action": "examination_submitted" if session.status != "auto_submitted" else "examination_auto_submitted",
                "details": {"exam_id": exam.id, "exam_title": exam.title, "session_id": session.id, "status": session.status},
                "created_at": _utc_iso(session.submitted_at),
            })

    proctor_rows = (
        db.query(ProctorEvent, ExamSession, User, Exam)
        .join(ExamSession, ProctorEvent.session_id == ExamSession.id)
        .join(User, ExamSession.student_id == User.id)
        .join(Exam, ExamSession.exam_id == Exam.id)
        .filter(Exam.created_by == current_examiner.id)
        .order_by(ProctorEvent.created_at.desc(), ProctorEvent.id.desc())
        .limit(1000)
        .all()
    )
    for event, session, student, exam in proctor_rows:
        activity.append({
            "id": f"student-event-{event.id}",
            "role": "student",
            "actor_user_id": student.id,
            "actor_name": student.full_name,
            "actor_email": student.email,
            "actor_role": student.role,
            "actor_identity": f"{student.full_name} (student) · {student.email} · User ID {student.id}",
            "is_current_user": student.id == current_examiner.id,
            "target_name": exam.title,
            "action": event.event_type,
            "details": {
                "exam_id": exam.id,
                "exam_title": exam.title,
                "session_id": session.id,
                "description": event.description,
                "suspicion_points": event.suspicion_points,
            },
            "created_at": _utc_iso(event.created_at),
        })

    activity.sort(key=lambda item: (item["created_at"] or "", str(item["id"])), reverse=True)
    return activity[:1000]


@router.get("/activity-logs")
def list_admin_activity_logs(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return the latest 100 Admin audit events."""

    actor = aliased(User)
    target = aliased(User)

    rows = (
        db.query(AdminActivityLog, actor, target)
        .join(actor, AdminActivityLog.actor_user_id == actor.id)
        .outerjoin(target, AdminActivityLog.target_user_id == target.id)
        .filter(actor.role == UserRole.ADMIN.value)
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(100)
        .all()
    )

    return [
        {
            "id": log.id,
            "actor_user_id": log.actor_user_id,
            "actor_name": actor_user.full_name,
            "target_user_id": log.target_user_id,
            "target_name": target_user.full_name if target_user else None,
            "action": log.action,
            "details": log.details or {},
            "created_at": (
                log.created_at.isoformat()
                if isinstance(log.created_at, datetime)
                else None
            ),
        }
        for log, actor_user, target_user in rows
    ]


@router.get("/examiner-activity-logs")
def list_examiner_activity_logs(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return recent examination and question-bank actions performed by Examiners."""
    actor = aliased(User)
    rows = (
        db.query(AdminActivityLog, actor)
        .join(actor, AdminActivityLog.actor_user_id == actor.id)
        .filter(
            actor.role == UserRole.EXAMINER.value,
            AdminActivityLog.action.in_(
                (
                    "examination_created",
                    "exam_configuration_updated",
                    "examination_scheduled",
                    "examination_published",
                    "examination_deleted",
                    "exam_question_added",
                    "exam_question_removed_from_bank",
                    "exam_questions_reused",
                    "exam_questions_copied_from_banks",
                    "exam_question_bank_deleted",
                    "exam_question_marks_updated",
                    "exam_question_timer_configured",
                    "exam_question_negative_marks_configured",
                    "exam_assigned_to_students",
                    "exam_student_access_revoked",
                    "question_bank_created",
                    "question_bank_updated",
                    "question_bank_deleted",
                    "question_added_to_bank",
                    "question_updated_in_bank",
                    "question_deleted_from_bank",
                    "question_removed_from_bank",
                )
            ),
        )
        .order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc())
        .limit(200)
        .all()
    )
    return [
        {
            "id": log.id,
            "actor_user_id": log.actor_user_id,
            "actor_name": actor_user.full_name,
            "action": log.action,
            "details": log.details or {},
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log, actor_user in rows
    ]


def _session_is_completed(db: Session, session: ExamSession) -> bool:
    return (
        session.status in {
            "submitted", "auto_submitted", "expired", "completed"
        }
        or session.submitted_at is not None
        or db.query(Result.id).filter(Result.session_id == session.id).first() is not None
    )


def _completed_session_ids(db: Session, sessions: list[ExamSession]) -> set[int]:
    """Determine completion for many sessions with at most one result lookup."""
    completed_ids = {
        session.id for session in sessions
        if (
            session.status in {"submitted", "auto_submitted", "expired", "completed"}
            or session.submitted_at is not None
        )
    }
    remaining_ids = [
        session.id for session in sessions if session.id not in completed_ids
    ]
    if remaining_ids:
        completed_ids.update(
            row[0] for row in db.query(Result.session_id).filter(
                Result.session_id.in_(remaining_ids)
            ).all()
        )
    return completed_ids


def _delete_session_history(db: Session, session_ids: list[int]) -> None:
    if not session_ids:
        return
    answer_ids = [
        row[0] for row in db.query(Answer.id).filter(
            Answer.session_id.in_(session_ids)
        ).all()
    ]
    if answer_ids:
        db.query(AnswerMarkRevision).filter(
            AnswerMarkRevision.answer_id.in_(answer_ids)
        ).delete(synchronize_session=False)
    db.query(Result).filter(Result.session_id.in_(session_ids)).delete(
        synchronize_session=False
    )
    db.query(ProctorEvent).filter(ProctorEvent.session_id.in_(session_ids)).delete(
        synchronize_session=False
    )
    db.query(Answer).filter(Answer.session_id.in_(session_ids)).delete(
        synchronize_session=False
    )
    db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(ExamSession.id.in_(session_ids)).delete(
        synchronize_session=False
    )


def _delete_exam_and_history(db: Session, exam_id: int) -> None:
    question_ids = [
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.exam_id == exam_id
        ).all()
    ]
    session_ids = [
        row[0] for row in db.query(ExamSession.id).filter(
            ExamSession.exam_id == exam_id
        ).all()
    ]
    _delete_session_history(db, session_ids)
    db.query(ExamAssignment).filter(ExamAssignment.exam_id == exam_id).delete(
        synchronize_session=False
    )
    db.query(ExamConfigurationRevision).filter(
        ExamConfigurationRevision.exam_id == exam_id
    ).delete(synchronize_session=False)
    db.query(ExamQuestionMarksRevision).filter(
        ExamQuestionMarksRevision.exam_id == exam_id
    ).delete(synchronize_session=False)
    db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam_id).delete(
        synchronize_session=False
    )
    db.query(Exam).filter(Exam.id == exam_id).delete(synchronize_session=False)

    # Remove only detached questions that have no remaining use anywhere.
    candidate_questions = db.query(QuestionBank).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(question_ids or [-1]),
        QuestionBank.created_by.is_(None),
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
    collection_ids = {
        row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
            QuestionCollectionItem.question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    source_ids = {
        row[0] for row in db.query(QuestionBank.source_question_id).filter(
            QuestionBank.source_question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    removable_ids = candidate_ids - still_assigned_ids - answered_ids - collection_ids - source_ids
    if removable_ids:
        db.query(Option).filter(
            Option.question_id.in_(removable_ids)
        ).delete(synchronize_session=False)
        for question in candidate_questions:
            if question.id in removable_ids:
                db.delete(question)


def _delete_exams_and_history(db: Session, exam_ids: list[int]) -> None:
    """Delete several unretained examinations and their history in one batch."""
    unique_exam_ids = list(set(exam_ids))
    if not unique_exam_ids:
        return
    question_ids = {
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.exam_id.in_(unique_exam_ids)
        ).distinct().all()
    }
    session_ids = [
        row[0] for row in db.query(ExamSession.id).filter(
            ExamSession.exam_id.in_(unique_exam_ids)
        ).all()
    ]
    _delete_session_history(db, session_ids)
    db.query(ExamAssignment).filter(
        ExamAssignment.exam_id.in_(unique_exam_ids)
    ).delete(synchronize_session=False)
    db.query(ExamConfigurationRevision).filter(
        ExamConfigurationRevision.exam_id.in_(unique_exam_ids)
    ).delete(synchronize_session=False)
    db.query(ExamQuestionMarksRevision).filter(
        ExamQuestionMarksRevision.exam_id.in_(unique_exam_ids)
    ).delete(synchronize_session=False)
    db.query(ExamQuestion).filter(
        ExamQuestion.exam_id.in_(unique_exam_ids)
    ).delete(synchronize_session=False)
    db.query(Exam).filter(
        Exam.id.in_(unique_exam_ids)
    ).delete(synchronize_session=False)

    candidate_questions = db.query(QuestionBank).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(question_ids or {-1}),
        QuestionBank.created_by.is_(None),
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
    collection_ids = {
        row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
            QuestionCollectionItem.question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    source_ids = {
        row[0] for row in db.query(QuestionBank.source_question_id).filter(
            QuestionBank.source_question_id.in_(candidate_ids or {-1})
        ).distinct().all()
    }
    removable_ids = candidate_ids - still_assigned_ids - answered_ids - collection_ids - source_ids
    if removable_ids:
        db.query(Option).filter(
            Option.question_id.in_(removable_ids)
        ).delete(synchronize_session=False)
        for question in candidate_questions:
            if question.id in removable_ids:
                db.delete(question)


def _anonymize_deleted_account(user: User) -> None:
    user.full_name = f"Deleted {user.role.title()} #{user.id}"
    user.email = f"deleted-user-{user.id}@deleted.invalid"
    user.department = None
    user.password_hash = hash_password(secrets.token_urlsafe(40))
    user.is_active = False
    user.is_deleted = True
    user.active_session_id = None
    user.account_refresh_token_hash = None
    user.deleted_at = datetime.now(timezone.utc).replace(tzinfo=None)


def _delete_account_preserving_history(
    user_id: int,
    current_admin: User,
    db: Session,
    expected_role: str | None = None,
) -> MessageResponse:
    target = db.query(User).filter(
        User.id == user_id,
        User.is_deleted.is_(False),
    ).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User account not found.")
    if target.id == current_admin.id:
        raise HTTPException(status_code=400, detail="You cannot delete your own account.")
    if expected_role and target.role != expected_role:
        raise HTTPException(status_code=404, detail="User account not found.")
    if target.role not in {
        UserRole.STUDENT.value, UserRole.EXAMINER.value, UserRole.ADMIN.value
    }:
        raise HTTPException(status_code=400, detail="This account type cannot be deleted.")
    if target.role == UserRole.ADMIN.value and target.is_active:
        active_admins = db.query(User.id).filter(
            User.role == UserRole.ADMIN.value,
            User.is_active.is_(True),
            User.is_deleted.is_(False),
        ).count()
        if active_admins <= 1:
            raise HTTPException(
                status_code=400,
                detail="The last active Admin account cannot be deleted.",
            )

    original = {
        "target_user_id": target.id,
        "role": target.role,
    }
    try:
        # Completed attempts remain available as historical records. Unfinished
        # attempts and future assignments are removed.
        own_sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
            ExamSession.student_id == target.id
        ).all()
        owned_exam_ids = []
        owned_exam_sessions = []
        if target.role in {UserRole.ADMIN.value, UserRole.EXAMINER.value}:
            owned_exam_ids = [
                row[0] for row in db.query(Exam.id).filter(
                    Exam.created_by == target.id
                ).all()
            ]
            if owned_exam_ids:
                owned_exam_sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
                    ExamSession.exam_id.in_(owned_exam_ids)
                ).all()

        all_relevant_sessions = own_sessions + owned_exam_sessions
        completed_session_ids = _completed_session_ids(db, all_relevant_sessions)
        completed_student_sessions = [
            item.id for item in own_sessions if item.id in completed_session_ids
        ]
        unfinished_student_sessions = [
            item.id for item in own_sessions if item.id not in completed_session_ids
        ]
        _delete_session_history(db, unfinished_student_sessions)

        sessions_by_exam = {}
        for item in owned_exam_sessions:
            sessions_by_exam.setdefault(item.exam_id, []).append(item)

        retained_exam_ids: list[int] = []
        deleted_exam_ids: list[int] = []
        if target.role in {UserRole.ADMIN.value, UserRole.EXAMINER.value}:
            for exam_id in owned_exam_ids:
                exam_sessions = sessions_by_exam.get(exam_id, [])
                completed = [
                    item.id for item in exam_sessions
                    if item.id in completed_session_ids
                ]
                unfinished = [
                    item.id for item in exam_sessions
                    if item.id not in completed_session_ids
                ]
                _delete_session_history(db, unfinished)
                if completed:
                    retained_exam_ids.append(exam_id)
                else:
                    deleted_exam_ids.append(exam_id)

            if deleted_exam_ids:
                _delete_exams_and_history(db, deleted_exam_ids)

            # The retained examinations are now historical, not scheduled.
            if retained_exam_ids:
                db.query(ExamAssignment).filter(
                    ExamAssignment.exam_id.in_(retained_exam_ids)
                ).delete(synchronize_session=False)

            # Remove the deleted staff member's named banks. Keep question
            # records only when retained exams, completed answers, another
            # collection, or a copied question still depends on them.
            collection_ids = [
                row[0] for row in db.query(QuestionCollection.id).filter(
                    QuestionCollection.created_by == target.id
                ).all()
            ]
            if collection_ids:
                db.query(QuestionCollectionItem).filter(
                    QuestionCollectionItem.collection_id.in_(collection_ids)
                ).delete(synchronize_session=False)
                db.query(QuestionCollection).filter(
                    QuestionCollection.id.in_(collection_ids)
                ).delete(synchronize_session=False)

            owned_questions = db.query(QuestionBank).options(
                defer(QuestionBank.question_image_data),
                defer(QuestionBank.expected_answer_image_data),
            ).filter(
                QuestionBank.created_by == target.id
            ).all()
            owned_question_ids = {question.id for question in owned_questions}
            still_assigned_ids = {
                row[0] for row in db.query(ExamQuestion.question_id).filter(
                    ExamQuestion.question_id.in_(owned_question_ids or {-1})
                ).distinct().all()
            }
            answered_ids = {
                row[0] for row in db.query(Answer.question_id).filter(
                    Answer.question_id.in_(owned_question_ids or {-1})
                ).distinct().all()
            }
            collection_question_ids = {
                row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
                    QuestionCollectionItem.question_id.in_(owned_question_ids or {-1})
                ).distinct().all()
            }
            source_question_ids = {
                row[0] for row in db.query(QuestionBank.source_question_id).filter(
                    QuestionBank.source_question_id.in_(owned_question_ids or {-1})
                ).distinct().all()
            }
            used_question_ids = (
                still_assigned_ids | answered_ids
                | collection_question_ids | source_question_ids
            )
            removable_question_ids = owned_question_ids - used_question_ids
            if removable_question_ids:
                db.query(Option).filter(
                    Option.question_id.in_(removable_question_ids)
                ).delete(synchronize_session=False)
                for question in owned_questions:
                    if question.id in removable_question_ids:
                        db.delete(question)
            # Questions still in use retain ownership attribution on the
            # deleted-account tombstone for Admin > Retained Data.

        # Remove assignments involving this account. Revision history and
        # Admin activity logs are intentionally retained for later review.
        db.query(ExamAssignment).filter(
            or_(
                ExamAssignment.student_id == target.id,
                ExamAssignment.assigned_by == target.id,
            )
        ).delete(synchronize_session=False)

        _anonymize_deleted_account(target)
        record_admin_activity(
            db=db,
            actor_user_id=current_admin.id,
            target_user_id=target.id,
            action="user_account_deleted",
            details={
                **original,
                "retained_completed_exam_ids": retained_exam_ids,
                "retained_completed_submission_ids": completed_student_sessions,
                "deleted_unfinished_submission_count": len(unfinished_student_sessions),
                "deleted_exam_ids": deleted_exam_ids,
                "note": "Account anonymized; retained history can be reviewed and deleted separately.",
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="The account could not be deleted safely. No changes were saved.",
        )

    retained_count = len(retained_exam_ids) + len(completed_student_sessions)
    return MessageResponse(
        message=(
            f"{target.role.title()} account deleted and anonymized. "
            f"{retained_count} completed examination record(s) retained. "
            "The Admin can review and delete retained records later from Retained Data."
        )
    )


@router.delete("/users/{user_id}/with-records", response_model=MessageResponse)
@router.delete("/users/{user_id}", response_model=MessageResponse)
def delete_user(
    user_id: int,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return _delete_account_preserving_history(user_id, current_admin, db)


@router.delete("/examiners/{user_id}/with-records", response_model=MessageResponse)
def delete_examiner_with_records(
    user_id: int,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return _delete_account_preserving_history(
        user_id, current_admin, db, expected_role=UserRole.EXAMINER.value
    )


@router.delete("/admins/{user_id}/with-records", response_model=MessageResponse)
def delete_admin_with_records(
    user_id: int,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    return _delete_account_preserving_history(
        user_id, current_admin, db, expected_role=UserRole.ADMIN.value
    )


@router.get("/retained-data")
def list_retained_data(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """List completed records retained after Admin account deletion."""
    deleted_users = db.query(User).filter(
        User.is_deleted.is_(True)
    ).order_by(User.deleted_at.desc()).all()
    deleted_user_ids = {user.id for user in deleted_users}
    staff_ids = {
        user.id for user in deleted_users
        if user.role in {UserRole.ADMIN.value, UserRole.EXAMINER.value}
    }

    exams = db.query(Exam).filter(
        Exam.created_by.in_(staff_ids or {-1})
    ).order_by(Exam.id.desc()).all()
    exams_by_owner = {}
    for exam in exams:
        exams_by_owner.setdefault(exam.created_by, []).append(exam)

    owned_exam_ids = {exam.id for exam in exams}
    relevant_sessions = db.query(ExamSession, Exam).options(defer(ExamSession.face_capture_data)).join(
        Exam, Exam.id == ExamSession.exam_id
    ).filter(
        or_(
            ExamSession.exam_id.in_(owned_exam_ids or {-1}),
            ExamSession.student_id.in_(deleted_user_ids or {-1}),
        )
    ).order_by(ExamSession.id.desc()).all()
    session_ids = [session.id for session, _ in relevant_sessions]
    results_by_session = {
        result.session_id: result
        for result in db.query(Result).filter(
            Result.session_id.in_(session_ids or [-1])
        ).all()
    }
    completed_session_ids = {
        session.id for session, _ in relevant_sessions
        if (
            session.status in {"submitted", "auto_submitted", "expired", "completed"}
            or session.submitted_at is not None
            or session.id in results_by_session
        )
    }
    completed_counts_by_exam = {}
    student_sessions_by_owner = {}
    for session, exam in relevant_sessions:
        if session.id not in completed_session_ids:
            continue
        if exam.id in owned_exam_ids:
            completed_counts_by_exam[exam.id] = completed_counts_by_exam.get(exam.id, 0) + 1
        if session.student_id in deleted_user_ids:
            student_sessions_by_owner.setdefault(session.student_id, []).append((session, exam))

    retained_questions = db.query(QuestionBank).filter(
        QuestionBank.created_by.in_(staff_ids or {-1})
    ).order_by(QuestionBank.id.desc()).all()
    questions_by_owner = {}
    for question in retained_questions:
        questions_by_owner.setdefault(question.created_by, []).append(question)

    activity_rows = db.query(AdminActivityLog).filter(
        or_(
            AdminActivityLog.actor_user_id.in_(deleted_user_ids or {-1}),
            AdminActivityLog.target_user_id.in_(deleted_user_ids or {-1}),
        )
    ).order_by(AdminActivityLog.id.desc()).all()
    activity_by_owner = {}
    for activity in activity_rows:
        for owner_id in (activity.actor_user_id, activity.target_user_id):
            if owner_id in deleted_user_ids:
                activity_by_owner.setdefault(owner_id, []).append(activity)

    revision_specs = (
        (ExamConfigurationRevision, "exam_configuration_revision", "Examination configuration history", "changed_by"),
        (ExamQuestionMarksRevision, "exam_question_marks_revision", "Question-paper marks history", "changed_by"),
        (AnswerMarkRevision, "answer_mark_revision", "Answer grading history", "revised_by"),
    )
    revisions_by_owner = {}
    for revision_model, kind, label, owner_field in revision_specs:
        owner_column = getattr(revision_model, owner_field)
        revisions = db.query(revision_model).filter(
            owner_column.in_(deleted_user_ids or {-1})
        ).all()
        for revision in revisions:
            revisions_by_owner.setdefault(
                (revision_model, getattr(revision, owner_field)), []
            ).append((revision, kind, label))

    items = []
    seen_activity_ids = set()
    for deleted_user in deleted_users:
        if deleted_user.role in {UserRole.ADMIN.value, UserRole.EXAMINER.value}:
            for exam in exams_by_owner.get(deleted_user.id, []):
                completed_count = completed_counts_by_exam.get(exam.id, 0)
                if completed_count:
                    items.append({
                        "kind": "completed_exam",
                        "id": exam.id,
                        "title": exam.title,
                        "owner_id": deleted_user.id,
                        "owner_name": deleted_user.full_name,
                        "owner_role": deleted_user.role,
                        "description": f"{completed_count} completed student attempt(s)",
                    })

        for session, exam in student_sessions_by_owner.get(deleted_user.id, []):
            items.append({
                "kind": "completed_submission",
                "id": session.id,
                "title": exam.title,
                "owner_id": deleted_user.id,
                "owner_name": deleted_user.full_name,
                "owner_role": deleted_user.role,
                "description": f"Completed student submission (session #{session.id})",
            })

        if deleted_user.role in {UserRole.ADMIN.value, UserRole.EXAMINER.value}:
            for question in questions_by_owner.get(deleted_user.id, []):
                items.append({
                    "kind": "retained_question",
                    "id": question.id,
                    "title": question.question_text[:120],
                    "owner_id": deleted_user.id,
                    "owner_name": deleted_user.full_name,
                    "owner_role": deleted_user.role,
                    "description": "Question retained because examination or answer records still reference it. It can be deleted after those references are removed.",
                })

        for activity in activity_by_owner.get(deleted_user.id, []):
            if activity.id in seen_activity_ids:
                continue
            seen_activity_ids.add(activity.id)
            items.append({
                "kind": "admin_activity_log",
                "id": activity.id,
                "title": f"Admin activity: {activity.action}",
                "owner_id": deleted_user.id,
                "owner_name": deleted_user.full_name,
                "owner_role": deleted_user.role,
                "description": "Audit entry linked to this deleted account",
            })

        for revision_model, kind, label, owner_field in revision_specs:
            for revision, revision_kind, revision_label in revisions_by_owner.get(
                (revision_model, deleted_user.id), []
            ):
                items.append({
                    "kind": revision_kind,
                    "id": revision.id,
                    "title": revision_label,
                    "owner_id": deleted_user.id,
                    "owner_name": deleted_user.full_name,
                    "owner_role": deleted_user.role,
                    "description": f"Retained revision #{revision.id}",
                })

    return {"total": len(items), "items": items}


@router.delete("/retained-data/{kind}/{record_id}", response_model=MessageResponse)
def delete_retained_data(
    kind: str,
    record_id: int,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Delete one retained historical property only after explicit Admin action."""
    try:
        if kind == "completed_exam":
            exam = db.query(Exam).join(
                User, User.id == Exam.created_by
            ).filter(
                Exam.id == record_id,
                User.is_deleted.is_(True),
            ).first()
            if exam is None:
                raise HTTPException(status_code=404, detail="Retained examination not found.")
            if not any(
                _session_is_completed(db, session)
                for session in db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
                    ExamSession.exam_id == exam.id
                ).all()
            ):
                raise HTTPException(status_code=409, detail="This examination is no longer retained as completed.")
            _delete_exam_and_history(db, exam.id)

        elif kind == "completed_submission":
            session = db.query(ExamSession).join(
                User, User.id == ExamSession.student_id
            ).filter(
                ExamSession.id == record_id,
                User.is_deleted.is_(True),
            ).first()
            if session is None or not _session_is_completed(db, session):
                raise HTTPException(status_code=404, detail="Retained submission not found.")
            _delete_session_history(db, [session.id])

        elif kind == "admin_activity_log":
            activity = db.query(AdminActivityLog).join(
                User,
                or_(
                    AdminActivityLog.actor_user_id == User.id,
                    AdminActivityLog.target_user_id == User.id,
                ),
            ).filter(
                AdminActivityLog.id == record_id,
                User.is_deleted.is_(True),
            ).first()
            if activity is None:
                raise HTTPException(status_code=404, detail="Retained activity log not found.")
            db.delete(activity)

        elif kind == "retained_question":
            question = db.query(QuestionBank).filter(
                QuestionBank.id == record_id,
                QuestionBank.creator.has(User.is_deleted.is_(True)),
            ).first()
            if question is None:
                raise HTTPException(status_code=404, detail="Retained question not found.")
            still_used = any((
                db.query(ExamQuestion.id).filter(
                    ExamQuestion.question_id == question.id
                ).first(),
                db.query(Answer.id).filter(
                    Answer.question_id == question.id
                ).first(),
                db.query(QuestionCollectionItem.id).filter(
                    QuestionCollectionItem.question_id == question.id
                ).first(),
                db.query(QuestionBank.id).filter(
                    QuestionBank.source_question_id == question.id
                ).first(),
            ))
            if still_used:
                raise HTTPException(
                    status_code=409,
                    detail="This question is still used by another examination, answer, or question bank. Delete those records first, then try again.",
                )
            db.query(Option).filter(
                Option.question_id == question.id
            ).delete(synchronize_session=False)
            db.delete(question)

        elif kind in {
            "exam_configuration_revision",
            "exam_question_marks_revision",
            "answer_mark_revision",
        }:
            revision_model, actor_field = {
                "exam_configuration_revision": (ExamConfigurationRevision, "changed_by"),
                "exam_question_marks_revision": (ExamQuestionMarksRevision, "changed_by"),
                "answer_mark_revision": (AnswerMarkRevision, "revised_by"),
            }[kind]
            revision = db.query(revision_model).filter(
                revision_model.id == record_id
            ).first()
            if revision is None:
                raise HTTPException(status_code=404, detail="Retained history record not found.")
            actor_id = getattr(revision, actor_field)
            actor = db.query(User).filter(
                User.id == actor_id,
                User.is_deleted.is_(True),
            ).first()
            if actor is None:
                raise HTTPException(status_code=404, detail="Retained history record not found.")
            db.delete(revision)
        else:
            raise HTTPException(status_code=400, detail="Unsupported retained record type.")

        record_admin_activity(
            db=db,
            actor_user_id=current_admin.id,
            target_user_id=None,
            action="retained_record_deleted",
            details={"kind": kind, "record_id": record_id},
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This retained record is still referenced by other data and cannot be deleted safely.",
        )

    return MessageResponse(message="Retained record deleted successfully.")


@router.get("/questions/reset-status")
def get_all_questions_reset_status(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Report whether the one-time global question deletion is still available."""
    setting = db.query(PlatformSetting).filter(
        PlatformSetting.setting_key == "all_questions_deleted_once",
    ).first()
    used = bool(setting and setting.setting_value == "true")
    available = setting is not None and not used
    return {
        "available": available,
        "used": used,
        "message": (
            "The database migration for the one-time question deletion has not been applied."
            if setting is None else
            "The one-time question deletion has already been used."
            if used else
            "The one-time question deletion is available to an Admin."
        ),
    }


@router.delete("/questions/all", response_model=MessageResponse)
def delete_all_questions_once(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Delete every question and dependent answer row exactly once."""
    try:
        setting = db.query(PlatformSetting).filter(
            PlatformSetting.setting_key == "all_questions_deleted_once",
        ).with_for_update().first()
        if setting is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="The one-time deletion setting is not initialized. Apply the platform settings migration first.",
            )
        if setting.setting_value == "true":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The one-time deletion of all questions has already been used.",
            )

        # Lock the Admin rows as an additional serialization guard. The setting
        # row lock is the primary cross-Admin concurrency protection.
        db.query(User.id).filter(
            User.role == UserRole.ADMIN.value,
        ).order_by(User.id).with_for_update().all()

        question_ids = [row[0] for row in db.query(QuestionBank.id).all()]
        answer_ids = [row[0] for row in db.query(Answer.id).all()]

        if answer_ids:
            db.query(AnswerMarkRevision).filter(
                AnswerMarkRevision.answer_id.in_(answer_ids),
            ).delete(synchronize_session=False)
            db.query(Answer).filter(
                Answer.id.in_(answer_ids),
            ).delete(synchronize_session=False)

        # Keep examination sessions and Result snapshots, but remove the
        # question-dependent paper and answer rows that prevent question deletion.
        db.query(ExamQuestion).delete(synchronize_session=False)
        db.query(QuestionCollectionItem).delete(synchronize_session=False)
        if question_ids:
            db.query(QuestionBank).filter(
                QuestionBank.id.in_(question_ids),
            ).update(
                {QuestionBank.source_question_id: None},
                synchronize_session=False,
            )
            db.query(Option).filter(
                Option.question_id.in_(question_ids),
            ).delete(synchronize_session=False)
            db.query(QuestionBank).filter(
                QuestionBank.id.in_(question_ids),
            ).delete(synchronize_session=False)

        setting.setting_value = "true"
        setting.updated_by = current_admin.id
        setting.updated_at = datetime.utcnow()
        record_admin_activity(
            db=db,
            actor_user_id=current_admin.id,
            target_user_id=None,
            action="all_questions_deleted_once",
            details={
                "deleted_questions": len(question_ids),
                "deleted_answers": len(answer_ids),
                "deleted_exam_question_links": True,
                "exam_sessions_and_result_snapshots_preserved": True,
            },
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

    return MessageResponse(
        message=(
            f"Deleted {len(question_ids)} questions and {len(answer_ids)} dependent answers. "
            "Examinations, sessions, and existing result snapshots were retained. "
            "This one-time action is now permanently disabled."
        )
    )


@router.patch(
    "/users/{user_id}/status",
    response_model=UserResponse
)
def update_user_status(
    user_id: int,
    status_data: UserStatusUpdate,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db)
):
    """Allow Admins to activate or deactivate user accounts."""

    target_user = db.query(User).filter(
        User.id == user_id,
        User.is_deleted.is_(False),
    ).first()

    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User account not found."
        )

    if target_user.id == current_admin.id and not status_data.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account."
        )

    if (
        target_user.role == UserRole.ADMIN.value
        and target_user.is_active
        and not status_data.is_active
    ):
        active_admin_count = db.query(User).filter(
            User.role == UserRole.ADMIN.value,
            User.is_active.is_(True),
            User.is_deleted.is_(False),
        ).count()

        if active_admin_count <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The last active Admin cannot be deactivated."
            )

    previous_status = bool(target_user.is_active)
    target_user.is_active = status_data.is_active
    if previous_status and not status_data.is_active:
        target_user.active_session_id = None
        target_user.account_refresh_token_hash = None

    try:
        if previous_status != status_data.is_active:
            record_admin_activity(
                db=db,
                actor_user_id=current_admin.id,
                target_user_id=target_user.id,
                action=(
                    "user_activated"
                    if status_data.is_active
                    else "user_deactivated"
                ),
                details={
                    "email": target_user.email,
                    "role": target_user.role,
                    "previous_status": previous_status,
                    "new_status": status_data.is_active,
                },
            )

        db.commit()
        db.refresh(target_user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Unable to update account status."
        )

    return target_user


@router.get("/examiners", response_model=list[UserResponse])
def list_examiners(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return all Examiner accounts, including inactive accounts."""
    return db.query(User).filter(
        User.role == UserRole.EXAMINER.value,
        User.is_deleted.is_(False),
    ).order_by(User.full_name.asc()).all()


@router.get("/students", response_model=list[UserResponse])
def list_students(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return all Student accounts, including inactive accounts."""
    return db.query(User).filter(
        User.role == UserRole.STUDENT.value,
        User.is_deleted.is_(False),
    ).order_by(User.full_name.asc()).all()


@router.get("/exams")
def list_all_examinations(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return all exams with creator and session counts for Admin oversight."""
    rows = db.query(Exam, User).outerjoin(
        User, User.id == Exam.created_by
    ).order_by(Exam.id.desc()).all()
    session_counts = dict(
        db.query(ExamSession.exam_id, func.count(ExamSession.id))
        .group_by(ExamSession.exam_id)
        .all()
    )
    return {
        "total": len(rows),
        "exams": [
            {
                "exam_id": exam.id,
                "title": exam.title,
                "subject": exam.subject,
                "created_by": exam.created_by,
                "creator_name": creator.full_name if creator else None,
                "duration_minutes": exam.duration_minutes,
                "total_questions": exam.total_questions,
                "start_time": _utc_iso(exam.start_time),
                "end_time": _utc_iso(exam.end_time),
                "session_count": session_counts.get(exam.id, 0),
            }
            for exam, creator in rows
        ],
    }


def _build_student_performance(current_user: User, db: Session, include_all_assignments: bool = False):
    """Build student assignment and performance summaries. The caller controls scope.
    """
    StudentAccount = aliased(User)
    CreatorAccount = aliased(User)
    AssignerAccount = aliased(User)

    students = db.query(User).filter(
        User.role == UserRole.STUDENT.value,
        User.is_deleted.is_(False),
    ).order_by(User.full_name.asc()).all()

    student_items = {
        student.id: {
            "student_id": student.id,
            "student_name": student.full_name,
            "student_email": student.email,
            "department": student.department,
            "total_assigned_examinations": 0,
            "total_taken_examinations": 0,
            "total_started_examinations": 0,
            "attempts": [],
        }
        for student in students
    }

    assignment_query = db.query(
        ExamAssignment, Exam, StudentAccount, CreatorAccount, AssignerAccount
    ).join(
        Exam, Exam.id == ExamAssignment.exam_id
    ).join(
        StudentAccount, StudentAccount.id == ExamAssignment.student_id
    ).outerjoin(
        CreatorAccount, CreatorAccount.id == Exam.created_by
    ).outerjoin(
        AssignerAccount, AssignerAccount.id == ExamAssignment.assigned_by
    ).filter(
        ExamAssignment.is_active.is_(True),
        StudentAccount.role == UserRole.STUDENT.value,
        StudentAccount.is_deleted.is_(False),
    )

    if not include_all_assignments:
        # Examiner tracking is scoped to examinations owned by the logged-in
        # examiner, regardless of which authorized account assigned students.
        assignment_query = assignment_query.filter(
            Exam.created_by == current_user.id
        )

    assignment_rows = assignment_query.order_by(
        StudentAccount.full_name.asc(),
        ExamAssignment.assigned_at.desc(),
        Exam.id.desc(),
    ).limit(20000).all()

    # Examiner Student Tracking shows the institution-wide student directory.
    # The attempts attached to each student remain restricted by the assignment
    # query above to examinations created by the signed-in examiner.

    # Resolve the latest session for every assigned exam/student pair in batches.
    # This replaces one session lookup per assignment with a bounded set of queries.
    assignment_pairs = list({
        (exam.id, student.id)
        for _, exam, student, _, _ in assignment_rows
    })
    session_by_pair = {}
    for offset in range(0, len(assignment_pairs), 500):
        pair_batch = assignment_pairs[offset:offset + 500]
        session_rows = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
            tuple_(ExamSession.exam_id, ExamSession.student_id).in_(pair_batch)
        ).order_by(ExamSession.id.desc()).all()
        for session_row in session_rows:
            session_by_pair.setdefault(
                (session_row.exam_id, session_row.student_id), session_row
            )

    # Resolve/backfill the exact paper IDs first. Paper generation remains the
    # same student-specific service; only the surrounding reads are batched.
    prepared_rows = []
    backfilled_sessions = False
    generation_context_by_exam = {}
    now = datetime.utcnow()
    for assignment, exam, student, creator, assigner in assignment_rows:
        session = session_by_pair.get((exam.id, student.id))
        selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        uses_type_difficulty_configuration = any(
            key in selection_rules
            for key in ("group_counts", "difficulty", "difficulty_counts", "question_type_counts")
        )
        schedule_has_expired = bool(exam.end_time is not None and now >= exam.end_time)
        needs_empty_paper = bool(
            session is None
            or (
                session.status == "not_started"
                and not session.selected_question_ids
                and session.prestart_stage is None
            )
        )
        needs_expired_report_paper = schedule_has_expired and needs_empty_paper
        needs_legacy_marks_paper = (
            not uses_type_difficulty_configuration
            and exam.total_marks is not None
            and needs_empty_paper
        )
        if needs_expired_report_paper or needs_legacy_marks_paper:
            try:
                generation_context = generation_context_by_exam.get(exam.id)
                if generation_context is None:
                    generation_context = prepare_session_question_generation_context(exam, db)
                    generation_context_by_exam[exam.id] = generation_context
                selected_ids = generate_session_question_ids(
                    exam=exam,
                    student_id=student.id,
                    db=db,
                    generation_context=generation_context,
                )
                if session is None:
                    session = ExamSession(
                        exam_id=exam.id,
                        student_id=student.id,
                        started_at=None,
                        expires_at=None,
                        status="not_started",
                        prestart_stage=None,
                        prestart_expires_at=None,
                        selected_question_ids=selected_ids,
                        visited_question_ids=[],
                    )
                    db.add(session)
                    session_by_pair[(exam.id, student.id)] = session
                else:
                    session.selected_question_ids = selected_ids
                backfilled_sessions = True
            except ValueError:
                pass

        question_ids = list(session.selected_question_ids or []) if session else []
        if not question_ids:
            try:
                # Keep the same configured, student-specific paper calculation.
                question_ids = generate_session_question_ids(
                    exam=exam,
                    student_id=student.id,
                    db=db,
                )
            except ValueError:
                question_ids = []
        prepared_rows.append((
            assignment, exam, student, creator, assigner, session,
            question_ids, uses_type_difficulty_configuration,
        ))

    if backfilled_sessions:
        db.flush()

    # Load results and answers for all relevant sessions in batches.
    session_ids = list({
        session.id for *_, session, _, _ in prepared_rows
        if session is not None and session.id is not None
    })
    results_by_session = {}
    answers_by_session = {}
    for offset in range(0, len(session_ids), 5000):
        session_batch = session_ids[offset:offset + 5000]
        result_rows = db.query(Result).filter(
            Result.session_id.in_(session_batch)
        ).order_by(Result.id.asc()).all()
        for result_row in result_rows:
            results_by_session.setdefault(result_row.session_id, result_row)
        answer_rows = db.query(Answer).filter(
            Answer.session_id.in_(session_batch)
        ).all()
        for answer_row in answer_rows:
            answers_by_session.setdefault(answer_row.session_id, []).append(answer_row)

    # Fetch every selected question once, even when it appears in multiple papers.
    all_question_ids = list({
        question_id
        for *_, question_ids, _ in prepared_rows
        for question_id in question_ids
    })
    questions_by_id = {}
    for offset in range(0, len(all_question_ids), 5000):
        question_batch = all_question_ids[offset:offset + 5000]
        question_rows = db.query(QuestionBank).options(
            defer(QuestionBank.question_image_data),
            defer(QuestionBank.expected_answer_image_data),
        ).filter(
            QuestionBank.id.in_(question_batch)
        ).all()
        questions_by_id.update({question.id: question for question in question_rows})

    flat_performance = []
    for (
        assignment, exam, student, creator, assigner, session,
        question_ids, uses_type_difficulty_configuration,
    ) in prepared_rows:
        result = results_by_session.get(session.id) if session is not None else None
        question_rows = [
            questions_by_id[question_id]
            for question_id in question_ids
            if question_id in questions_by_id
        ]
        question_marks = {
            question.id: get_question_maximum_marks(exam, question)
            for question in question_rows
        }
        total_questions = (
            len(question_ids)
            if question_ids
            else int(exam.total_questions or 0)
        )
        total_marks = (
            float(result.total_marks)
            if result is not None and result.total_marks is not None
            else sum(question_marks.values())
            if question_marks
            else float(exam.total_marks)
            if not uses_type_difficulty_configuration and exam.total_marks is not None
            else None
        )

        answers = answers_by_session.get(session.id, []) if session is not None else []
        evaluated_answers = [
            answer for answer in answers if answer.awarded_marks is not None
        ]
        positive_marks = round(sum(
            max(0.0, float(answer.awarded_marks))
            for answer in evaluated_answers
        ), 2)
        negative_marks = round(sum(
            abs(min(0.0, float(answer.awarded_marks)))
            for answer in evaluated_answers
        ), 2)
        correct_answers = 0
        wrong_answers = 0
        partially_correct_answers = 0
        for answer in evaluated_answers:
            maximum = question_marks.get(answer.question_id)
            if maximum is None:
                continue
            awarded = float(answer.awarded_marks)
            if abs(awarded - maximum) < 0.0001:
                correct_answers += 1
            elif awarded <= 0:
                wrong_answers += 1
            elif awarded < maximum:
                partially_correct_answers += 1

        marked_values = [float(answer.awarded_marks) for answer in evaluated_answers]
        obtained_marks = (
            float(result.obtained_marks)
            if result is not None and result.obtained_marks is not None
            else round(sum(marked_values), 2) if marked_values else None
        )
        percentage = (
            float(result.percentage)
            if result is not None and result.percentage is not None
            else (
                round(obtained_marks / total_marks * 100, 2)
                if obtained_marks is not None and total_marks
                else None
            )
        )
        status_value = session.status if session is not None else "not_started"
        if (
            exam.end_time is not None
            and now >= exam.end_time
            and status_value in {"not_started", "in_progress"}
        ):
            status_value = "expired"
        status_labels = {
            "not_started": "Not Started",
            "in_progress": "In Progress",
            "submitted": "Submitted",
            "auto_submitted": "Auto Submitted",
            "expired": "Expired",
            "completed": "Completed",
        }
        published = bool(result and result.is_published)
        is_started = bool(session is not None and session.started_at is not None)
        is_taken = bool(
            session is not None and (
                session.submitted_at is not None
                or status_value in ("submitted", "auto_submitted", "completed")
                or (status_value == "expired" and session.started_at is not None)
            )
        )
        attempt = {
            "assignment_id": assignment.id,
            "assigned_at": _utc_iso(assignment.assigned_at),
            "session_id": session.id if session else None,
            "exam_id": exam.id,
            "exam_title": exam.title,
            "exam_subject": exam.subject,
            "exam_start_time": _utc_iso(exam.start_time),
            "exam_end_time": _utc_iso(exam.end_time),
            "creator_id": exam.created_by,
            "creator_name": creator.full_name if creator else "Deleted account",
            "assigned_by_name": assigner.full_name if assigner else "Deleted account",
            "assigned_by_role": assigner.role if assigner else None,
            "started_at": _utc_iso(session.started_at) if session else None,
            "submitted_at": _utc_iso(session.submitted_at) if session else None,
            "session_status": status_value,
            "status_label": status_labels.get(status_value, str(status_value or "Not Started").replace("_", " ").title()),
            "is_started": is_started,
            "is_taken": is_taken,
            "total_questions": total_questions,
            "correct_answers": correct_answers,
            "wrong_answers": wrong_answers,
            "partially_correct_answers": partially_correct_answers,
            "unanswered_questions": max(0, total_questions - len(answers)),
            "positive_marks": positive_marks,
            "negative_marks": negative_marks,
            "obtained_marks": obtained_marks,
            "total_marks": total_marks,
            "percentage": percentage,
            "grade": (
                (result.grade or _performance_grade(result.percentage))
                if published and result is not None
                else None
            ),
            "result_published": published,
            "marks_status": (
                "Result published" if published
                else "Evaluated — awaiting publication" if result is not None
                else "Evaluation in progress" if marked_values
                else "Not evaluated" if is_taken
                else "Not started" if not is_started
                else "In progress"
            ),
            "published_at": _utc_iso(result.published_at) if result else None,
        }

        if student.id in student_items:
            student_item = student_items[student.id]
            student_item["attempts"].append(attempt)
            student_item["total_assigned_examinations"] += 1
            student_item["total_started_examinations"] += int(is_started)
            student_item["total_taken_examinations"] += int(is_taken)

        flat_performance.append({
            "result_id": result.id if result else None,
            "student_id": student.id,
            "student_name": student.full_name,
            **attempt,
        })

    if backfilled_sessions:
        db.commit()

    return {
        "total_students": len(student_items),
        "total_assignments": len(flat_performance),
        "total_taken_examinations": sum(
            student["total_taken_examinations"] for student in student_items.values()
        ),
        "total_published_results": sum(
            1 for attempt in flat_performance if attempt["result_published"]
        ),
        "students": list(student_items.values()),
        # Keep the earlier flat response key for existing API consumers.
        "performance": flat_performance,
    }


@router.get("/performance")
def get_historical_student_performance(
    current_user: User = Depends(require_role("admin", "examiner")),
    db: Session = Depends(get_db),
):
    """Student Tracking: only assignments created by the logged-in account."""
    return _build_student_performance(current_user, db, include_all_assignments=False)


@router.get("/student-performance")
def get_platform_student_performance(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Admin-only Student Performance across all Admin and Examiner assignments."""
    return _build_student_performance(current_admin, db, include_all_assignments=True)


@router.get("/schedules")
def list_all_exam_schedules(
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Return all active student assignments with examination schedules."""
    StudentAccount = aliased(User)
    CreatorAccount = aliased(User)
    rows = db.query(
        ExamAssignment, Exam, StudentAccount, CreatorAccount
    ).join(
        Exam, Exam.id == ExamAssignment.exam_id
    ).join(
        StudentAccount, StudentAccount.id == ExamAssignment.student_id
    ).outerjoin(
        CreatorAccount, CreatorAccount.id == Exam.created_by
    ).filter(
        ExamAssignment.is_active.is_(True),
        Exam.start_time.is_not(None),
        Exam.start_time > datetime.now(timezone.utc).replace(tzinfo=None),
        StudentAccount.is_deleted.is_(False),
    ).order_by(
        Exam.start_time.asc(),
        Exam.title.asc(),
        StudentAccount.full_name.asc(),
    ).all()

    return {
        "total_assignments": len(rows),
        "schedules": [
            {
                "exam_id": exam.id,
                "exam_title": exam.title,
                "creator_id": exam.created_by,
                "creator_name": creator.full_name if creator else None,
                "student_id": student.id,
                "student_name": student.full_name,
                "student_email": student.email,
                "start_time": _utc_iso(exam.start_time),
                "end_time": _utc_iso(exam.end_time),
                "duration_minutes": exam.duration_minutes,
                "assigned_at": _utc_iso(assignment.assigned_at),
                "assigned_by": assignment.assigned_by,
            }
            for assignment, exam, student, creator in rows
        ],
    }

@router.delete(
    "/users/{user_id}/with-records",
    response_model=MessageResponse,
)
def delete_user_with_records(
    user_id: int,
    current_admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Delete a Student, Examiner, or Admin with the records for that role."""

    target_user = db.query(User).filter(User.id == user_id).first()

    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User account not found.",
        )

    if target_user.role == UserRole.STUDENT.value:
        return delete_user(user_id, current_admin, db)

    if target_user.role == UserRole.EXAMINER.value:
        return delete_examiner_with_records(user_id, current_admin, db)

    if target_user.role == UserRole.ADMIN.value:
        return delete_admin_with_records(user_id, current_admin, db)

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This account type cannot be deleted.",
    )



# Examiner Student Management: institution-wide, student-only account controls.
@router.get("/examiner/students", response_model=list[UserResponse])
def examiner_list_students(
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    return db.query(User).filter(
        User.role == UserRole.STUDENT.value,
        User.is_deleted.is_(False),
    ).order_by(User.full_name.asc(), User.id.asc()).all()


@router.post("/examiner/students", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def examiner_create_student(
    user_data: AdminUserCreate,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    normalized_email = str(user_data.email).strip().lower()
    if db.query(User.id).filter(func.lower(User.email) == normalized_email).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    student = User(
        full_name=user_data.full_name.strip(),
        email=normalized_email,
        department=user_data.department.strip() if user_data.department and user_data.department.strip() else None,
        password_hash=hash_password(user_data.password),
        role=UserRole.STUDENT.value,
        created_by_user_id=current_examiner.id,
        is_active=True,
    )
    db.add(student)
    try:
        db.flush()
        record_admin_activity(
            db=db, actor_user_id=current_examiner.id, target_user_id=student.id,
            action="student_created_by_examiner",
            details={"email": normalized_email, "role": UserRole.STUDENT.value},
        )
        db.commit()
        db.refresh(student)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    return student


@router.patch("/examiner/students/{user_id}/status", response_model=UserResponse)
def examiner_update_student_status(
    user_id: int,
    status_data: UserStatusUpdate,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    student = db.query(User).filter(
        User.id == user_id, User.role == UserRole.STUDENT.value, User.is_deleted.is_(False)
    ).first()
    if student is None:
        raise HTTPException(status_code=404, detail="Student account not found.")
    previous = bool(student.is_active)
    student.is_active = status_data.is_active
    if previous and not status_data.is_active:
        student.active_session_id = None
        student.account_refresh_token_hash = None
    if previous != status_data.is_active:
        record_admin_activity(
            db=db, actor_user_id=current_examiner.id, target_user_id=student.id,
            action="student_activated_by_examiner" if status_data.is_active else "student_deactivated_by_examiner",
            details={"previous_status": previous, "new_status": status_data.is_active},
        )
    db.commit()
    db.refresh(student)
    return student


@router.delete("/examiner/students/{user_id}", response_model=MessageResponse)
def examiner_delete_student(
    user_id: int,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    return _delete_account_preserving_history(
        user_id, current_examiner, db, expected_role=UserRole.STUDENT.value
    )


@router.get("/examiner/students/{user_id}/activity")
def examiner_student_activity(
    user_id: int,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    student = db.query(User).filter(User.id == user_id, User.role == UserRole.STUDENT.value).first()
    if student is None:
        raise HTTPException(status_code=404, detail="Student account not found.")
    rows = db.query(AdminActivityLog).filter(
        or_(AdminActivityLog.actor_user_id == student.id, AdminActivityLog.target_user_id == student.id)
    ).order_by(AdminActivityLog.created_at.desc(), AdminActivityLog.id.desc()).limit(300).all()
    items = [{
        "id": f"audit-{row.id}", "action": row.action, "details": row.details or {},
        "created_at": _utc_iso(row.created_at),
    } for row in rows]
    sessions = db.query(ExamSession, Exam).options(defer(ExamSession.face_capture_data)).join(Exam, Exam.id == ExamSession.exam_id).filter(
        ExamSession.student_id == student.id
    ).order_by(ExamSession.id.desc()).limit(300).all()
    session_ids = [session.id for session, _ in sessions]
    events_by_session = {}
    if session_ids:
        events = db.query(ProctorEvent).filter(
            ProctorEvent.session_id.in_(session_ids)
        ).order_by(
            ProctorEvent.session_id.asc(),
            ProctorEvent.created_at.desc(),
            ProctorEvent.id.desc(),
        ).all()
        for event in events:
            events_by_session.setdefault(event.session_id, []).append(event)

    for session, exam in sessions:
        if session.started_at:
            items.append({"id": f"session-start-{session.id}", "action": "examination_started",
                "details": {"exam_title": exam.title, "session_id": session.id},
                "created_at": _utc_iso(session.started_at)})
        if session.submitted_at:
            items.append({"id": f"session-submit-{session.id}", "action": "examination_submitted",
                "details": {"exam_title": exam.title, "session_id": session.id, "status": session.status},
                "created_at": _utc_iso(session.submitted_at)})
        for event in events_by_session.get(session.id, [])[:100]:
            items.append({"id": f"proctor-{event.id}", "action": event.event_type,
                "details": {"exam_title": exam.title, "description": event.description,
                    "suspicion_points": event.suspicion_points},
                "created_at": _utc_iso(event.created_at)})
    items.sort(key=lambda item: item["created_at"] or "", reverse=True)
    return {"student": {"id": student.id, "full_name": student.full_name, "email": student.email},
        "total": len(items), "items": items[:500]}


@router.get("/examiner/students/{user_id}/retained-data")
def examiner_student_retained_data(
    user_id: int,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    student = db.query(User).filter(User.id == user_id, User.role == UserRole.STUDENT.value).first()
    if student is None:
        raise HTTPException(status_code=404, detail="Student account not found.")
    rows = db.query(ExamSession, Exam).options(defer(ExamSession.face_capture_data)).join(Exam, Exam.id == ExamSession.exam_id).filter(
        ExamSession.student_id == student.id
    ).order_by(ExamSession.id.desc()).all()
    session_ids = [session.id for session, _ in rows]
    results_by_session = {
        result.session_id: result
        for result in db.query(Result).filter(
            Result.session_id.in_(session_ids or [-1])
        ).all()
    }
    items = []
    for session, exam in rows:
        result = results_by_session.get(session.id)
        is_completed = (
            session.status in {"submitted", "auto_submitted", "expired", "completed"}
            or session.submitted_at is not None
            or result is not None
        )
        if is_completed:
            items.append({
                "session_id": session.id, "exam_id": exam.id, "exam_title": exam.title,
                "status": session.status, "started_at": _utc_iso(session.started_at),
                "submitted_at": _utc_iso(session.submitted_at),
                "result_id": result.id if result else None,
                "score": getattr(result, "obtained_marks", None) if result else None,
            })
    return {"student": {"id": student.id, "full_name": student.full_name},
        "total": len(items), "items": items}



@router.delete(
    "/examiner/students/{user_id}/retained-data/{session_id}",
    response_model=MessageResponse,
)
def examiner_delete_retained_student_submission(
    user_id: int,
    session_id: int,
    current_examiner: User = Depends(require_role("examiner")),
    db: Session = Depends(get_db),
):
    """Allow Examiners to delete one completed retained submission for a student."""
    student = db.query(User).filter(
        User.id == user_id,
        User.role == UserRole.STUDENT.value,
    ).first()
    if student is None:
        raise HTTPException(status_code=404, detail="Student account not found.")

    session = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
        ExamSession.id == session_id,
        ExamSession.student_id == student.id,
    ).first()
    if session is None or not _session_is_completed(db, session):
        raise HTTPException(
            status_code=404,
            detail="Completed retained examination record not found.",
        )

    try:
        _delete_session_history(db, [session.id])
        record_admin_activity(
            db=db,
            actor_user_id=current_examiner.id,
            target_user_id=student.id,
            action="student_retained_submission_deleted_by_examiner",
            details={"session_id": session_id},
        )
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This retained submission is still referenced and cannot be deleted safely.",
        )

    return MessageResponse(message="Retained examination record deleted successfully.")
