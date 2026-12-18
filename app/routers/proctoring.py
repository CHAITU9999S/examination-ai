
import hmac
import json
from datetime import datetime, timedelta
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, defer

from app.auth import verify_token
from app.database import get_db
from app.dependencies import get_current_user
from app.services.exam_config import normalize_to_naive_utc
from app.models import (
    Answer,
    Exam,
    ExamAssignment,
    ExamBlockRequest,
    ExamQuestion,
    ExamSession,
    ProctorEvent,
    Result,
    User,
)
from app.services.proctoring_service import (
    get_proctoring_summary as get_staff_proctoring_summary,
    get_proctoring_history_for_staff,
    record_proctor_event,
)


router = APIRouter(
    prefix="/exam-sessions",
    tags=["AI Proctoring"],
)

exam_token_scheme = HTTPBearer(auto_error=False)
user_token_scheme = HTTPBearer(auto_error=False)


# ==========================================
# PROCTORING EVENT CONFIGURATION
# ==========================================

EVENT_SUSPICION_POINTS = {
    "tab_switch": 10,
    "window_blur": 5,
    "window_focus": 0,
    "face_not_detected": 5,
    "multiple_faces": 20,
    "gaze_away": 3,
    "suspicious_movement": 2,
    "webcam_error": 2,
    "fullscreen_exit": 0,
    "heartbeat": 0,
    "network_disconnect": 0,
    "network_reconnected": 0,
    "manual_pause": 0,
    "manual_resume": 0,
    "pause_expired": 0,
    "context_menu_attempt": 1,
    "copy_attempt": 1,
    "cut_attempt": 1,
    "paste_attempt": 1,
    "text_selection_attempt": 1,
}

MAX_SNAPSHOT_LENGTH = 100000


# ==========================================
# REQUEST SCHEMA
# ==========================================

class IntegrityDecisionSubmission(BaseModel):
    decision: str = Field(pattern="^(pass|disqualify)$")
    reason: str | None = Field(default=None, max_length=2000)


class ProctorEventSubmission(BaseModel):
    event_type: str = Field(
        min_length=1,
        max_length=100,
    )

    description: str | None = Field(
        default=None,
        max_length=1000,
    )

    gaze_data: dict[str, Any] | None = None

    snapshot_data: str | None = Field(
        default=None,
        max_length=MAX_SNAPSHOT_LENGTH,
    )


# ==========================================
# TIME HELPER
# ==========================================

def get_current_utc_time() -> datetime:
    """Return current UTC time without timezone information."""

    return datetime.utcnow()


# ==========================================
# EXAM TOKEN VALIDATION
# ==========================================

def validate_proctoring_token(
    token: str,
    session_id: int,
    db: Session,
):
    """Validate exam token and verify student/session ownership."""

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Exam access token is required.",
        )

    payload = verify_token(
        token,
        expected_token_type="exam",
    )

    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired exam access token.",
        )

    try:
        exam_id = int(payload.get("exam_id"))
        student_id = int(payload.get("student_id"))
        token_user_id = int(payload.get("sub"))
        token_session_id = int(payload.get("session_id"))

    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid exam token identity.",
        )

    if (
        student_id != token_user_id
        or token_session_id != session_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Exam token identity mismatch.",
        )

    student = db.query(User).filter(
        User.id == student_id,
    ).first()

    if (
        student is None
        or not student.is_active
        or student.role != "student"
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Student account is invalid or inactive.",
        )

    # A replaced login must lose access to proctoring events and heartbeat too.
    token_auth_session_id = payload.get("auth_session_id")
    if student.active_session_id:
        if (
            not isinstance(token_auth_session_id, str)
            or not hmac.compare_digest(token_auth_session_id, student.active_session_id)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="This examination was signed out because your account was used to sign in on another device.",
            )
    elif token_auth_session_id is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="This examination login session is no longer active.",
        )

    assignment = db.query(ExamAssignment.id).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student_id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your access to this examination has been revoked.",
        )

    session = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
        ExamSession.id == session_id,
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student_id,
    ).first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam session not found.",
        )

    active_block = db.query(ExamBlockRequest).filter(
        ExamBlockRequest.exam_id == exam_id,
        ExamBlockRequest.student_id == student_id,
        ExamBlockRequest.status.in_(("pending", "access_denied")),
    ).order_by(ExamBlockRequest.created_at.desc()).first()
    if active_block is not None:
        exam = db.query(Exam).filter(Exam.id == exam_id).first()
        creator = db.query(User).filter(User.id == exam.created_by).first() if exam else None
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "EXAM_ACCESS_BLOCKED",
                "message": "This examination is blocked pending creator review.",
                "activity_type": active_block.activity_type,
                "reason": active_block.reason,
                "creator_name": creator.full_name if creator else "Examination creator",
                "creator_email": creator.email if creator else None,
            },
        )

    return session


# ==========================================
# ACTIVE SESSION VALIDATION
# ==========================================

def resume_active_question_timer(
    session: ExamSession,
    db: Session,
    resumed_at: datetime,
):
    """Restart only the configured timer for the question active at reconnect."""
    selected_ids = session.selected_question_ids or []
    question_index = int(session.current_question_index or 0)
    if not (0 <= question_index < len(selected_ids)):
        return

    question_id = selected_ids[question_index]
    assignment = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == session.exam_id,
        ExamQuestion.question_id == question_id,
    ).first()
    if assignment is None or assignment.question_time_limit_seconds is None:
        return

    answer = db.query(Answer).filter(
        Answer.session_id == session.id,
        Answer.question_id == question_id,
    ).with_for_update().first()
    if answer is None or answer.is_locked:
        return

    limit_seconds = int(assignment.question_time_limit_seconds)
    elapsed_seconds = max(0, int(answer.question_elapsed_seconds or 0))
    if elapsed_seconds >= limit_seconds:
        answer.question_elapsed_seconds = limit_seconds
        answer.question_started_at = None
        answer.is_locked = True
        return

    answer.question_started_at = resumed_at


def reconcile_network_lease_on_connect(
    session: ExamSession,
    db: Session,
):
    """Reconcile a server outage using the last server-recorded heartbeat."""
    if session.status != "in_progress" or session.is_paused:
        return

    now = get_current_utc_time()
    heartbeat_anchor = (
        normalize_to_naive_utc(session.last_heartbeat_at)
        or normalize_to_naive_utc(session.started_at)
    )
    if heartbeat_anchor is None:
        return

    lease_seconds = 30
    pause_detected_at = heartbeat_anchor + timedelta(seconds=lease_seconds)
    if now < pause_detected_at:
        return

    exam_end = normalize_to_naive_utc(session.exam.end_time) if session.exam else None
    if exam_end is not None and now >= exam_end:
        session.status = "expired"
        session.exam_token_refresh_hash = None
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The examination availability window ended while the connection was unavailable.",
        )

    expires_at = normalize_to_naive_utc(session.expires_at)
    if expires_at is not None and expires_at <= pause_detected_at:
        return

    # Freeze at the heartbeat lease timeout, not at the later recovery time.
    if expires_at is not None:
        session.expires_at = expires_at + (now - pause_detected_at)

    selected_ids = session.selected_question_ids or []
    question_index = int(session.current_question_index or 0)
    if 0 <= question_index < len(selected_ids):
        active_answer = db.query(Answer).filter(
            Answer.session_id == session.id,
            Answer.question_id == selected_ids[question_index],
        ).with_for_update().first()
        if active_answer is not None and active_answer.question_started_at is not None:
            question_started_at = normalize_to_naive_utc(active_answer.question_started_at)
            elapsed = max(0, int((pause_detected_at - question_started_at).total_seconds()))
            active_answer.question_elapsed_seconds = max(
                0, int(active_answer.question_elapsed_seconds or 0)
            ) + elapsed
            active_answer.question_started_at = None

    # The WebSocket is being re-established now. Restart only the active
    # question's configured timer; the outage itself is not charged.
    resume_active_question_timer(session, db, now)

    metadata = dict(session.last_heartbeat_signals or {})
    metadata.update({
        "pause_reason": "network_disconnect",
        "pause_detected_at": pause_detected_at.isoformat(),
        "pause_detection_method": "heartbeat_lease_timeout",
        "heartbeat_lease_seconds": lease_seconds,
        "last_network_reconnected_at": now.isoformat(),
    })
    session.last_heartbeat_signals = metadata
    db.add(ProctorEvent(
        session_id=session.id,
        event_type="network_disconnect",
        description="The backend was unavailable or no heartbeat arrived for 30 seconds. The exam timer was frozen at the heartbeat lease timeout; this is the detection time, not the exact disconnect time.",
        suspicion_points=0,
        cumulative_suspicion_score=float(session.suspicion_score or 0),
        created_at=pause_detected_at,
    ))
    db.add(ProctorEvent(
        session_id=session.id,
        event_type="network_reconnected",
        description="The exam connection was restored. The remaining exam and active-question time resumed from their saved values.",
        suspicion_points=0,
        cumulative_suspicion_score=float(session.suspicion_score or 0),
        created_at=now,
    ))
    db.commit()


def validate_active_proctoring_session(
    session: ExamSession,
):
    """Ensure the exam session is still active and not expired."""

    if session.status != "in_progress":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Proctoring is unavailable for an inactive exam session.",
        )

    now = get_current_utc_time()
    paused_at = normalize_to_naive_utc(session.paused_at)
    expires_at = normalize_to_naive_utc(session.expires_at)
    if session.is_paused and paused_at is not None:
        # Manual and network pauses both freeze the clock at paused_at.
        if expires_at is not None and expires_at <= paused_at:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="The examination session has expired.",
            )
        return session

    # An unset overall deadline is valid when the examination uses only
    # per-question timers. The session remains server-authenticated.
    if expires_at is not None and now >= expires_at:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The examination session has expired.",
        )

    return session


def validate_proctoring_enabled(
    session: ExamSession,
    db: Session,
):
    """Ensure proctoring is enabled for the session's examination."""

    exam = db.query(Exam).filter(
        Exam.id == session.exam_id,
    ).first()

    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination not found.",
        )

    # Proctoring is mandatory for every active examination session.

    return exam


# ==========================================
# RECORD PROCTORING EVENT
# ==========================================

@router.post(
    "/{session_id}/proctoring/events",
    status_code=status.HTTP_201_CREATED,
)
def record_proctoring_event(
    session_id: int,
    submission: ProctorEventSubmission,
    credentials: HTTPAuthorizationCredentials = Depends(exam_token_scheme),
    db: Session = Depends(get_db),
):
    """Record a proctoring event for the authenticated exam session."""

    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Exam access token is required.",
        )

    session = validate_proctoring_token(
        token=credentials.credentials,
        session_id=session_id,
        db=db,
    )

    result = record_proctor_event(
        db=db,
        session_id=session_id,
        current_user=session.student,
        event_type=submission.event_type.strip().lower(),
        description=(
            submission.description.strip()
            if submission.description
            else None
        ),
        gaze_data=submission.gaze_data,
        snapshot_data=submission.snapshot_data,
    )

    return {
        **result,
        "session_id": session_id,
        "recorded": not result.get("ignored", False),
    }


@router.get("/proctoring/analytics")
def get_exam_proctoring_analytics(
    exam_id: int = Query(..., gt=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return cohort-level proctoring aggregates for an exam visible to this staff user."""
    role = getattr(current_user.role, "value", current_user.role)
    if role not in {"admin", "examiner"} or not current_user.is_active:
        raise HTTPException(status_code=403, detail="Only active Admins and Examiners can view proctoring analytics.")

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    # Admins have platform-wide review access; Examiner analytics stay owner-scoped.
    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can only view analytics for examinations you created.")

    sessions = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.status.in_(["submitted", "auto_submitted", "expired"]),
    ).order_by(ExamSession.id.asc()).all()
    session_ids = [session.id for session in sessions]
    event_rows = db.query(
        ProctorEvent.session_id,
        ProctorEvent.event_type,
        func.count(ProctorEvent.id),
    ).filter(
        ProctorEvent.session_id.in_(session_ids or [-1]),
    ).group_by(
        ProctorEvent.session_id,
        ProctorEvent.event_type,
    ).all()

    counts_by_session: dict[int, dict[str, int]] = {}
    for session_id, event_type, count in event_rows:
        counts_by_session.setdefault(session_id, {})[event_type] = int(count)

    total = len(sessions)
    def percentage(predicate):
        return round(sum(1 for session in sessions if predicate(session, counts_by_session.get(session.id, {}))) / total * 100, 1) if total else None

    monitoring_totals = {
        "monitoring_seconds": 0,
        "face_present_seconds": 0,
        "gaze_measured_seconds": 0,
        "gaze_on_screen_seconds": 0,
    }
    for session in sessions:
        signals = session.last_heartbeat_signals or {}
        metrics = signals.get("client_reported_monitoring_metrics", {})
        if not isinstance(metrics, dict):
            continue
        for key in monitoring_totals:
            value = metrics.get(key, 0)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                monitoring_totals[key] += value

    def rate(numerator: str, denominator: str):
        total_seconds = monitoring_totals[denominator]
        return round(monitoring_totals[numerator] / total_seconds * 100, 1) if total_seconds else None

    expected_monitoring_seconds = sum(
        max(0, int(((session.submitted_at or session.expires_at) - session.started_at).total_seconds()))
        for session in sessions
        if session.started_at is not None and (session.submitted_at is not None or session.expires_at is not None)
    )
    monitoring_coverage = (
        round(min(100.0, monitoring_totals["monitoring_seconds"] / expected_monitoring_seconds * 100), 1)
        if expected_monitoring_seconds > 0 else None
    )

    bands = [
        {"label": "0–20", "count": 0},
        {"label": "21–40", "count": 0},
        {"label": "41–60", "count": 0},
        {"label": "61–80", "count": 0},
        {"label": "81–100", "count": 0},
    ]
    for session in sessions:
        score = max(0.0, min(100.0, float(session.suspicion_score or 0)))
        index = min(4, int(score // 20))
        bands[index]["count"] += 1

    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "cohort_size": total,
        "metrics": {
            "no_face_loss_events": percentage(lambda _s, c: c.get("face_not_detected", 0) == 0),
            "no_gaze_away_events": percentage(lambda _s, c: c.get("gaze_away", 0) == 0),
            "no_tab_switches": percentage(lambda _s, c: c.get("tab_switch", 0) == 0),
            "no_multiple_face_events": percentage(lambda _s, c: c.get("multiple_faces", 0) == 0),
            "high_suspicion_over_60": percentage(lambda s, _c: float(s.suspicion_score or 0) > 60),
            "face_present_rate": rate("face_present_seconds", "monitoring_seconds"),
            "gaze_on_screen_rate": rate("gaze_on_screen_seconds", "gaze_measured_seconds"),
            "monitoring_coverage_rate": monitoring_coverage,
        },
        "monitoring_totals": monitoring_totals,
        "score_distribution": bands,
        "metric_note": "Event percentages are the share of finished sessions with no corresponding event. Face-present and gaze-on-screen rates are browser-side detector estimates from one-second samples; monitoring coverage compares sampled seconds with elapsed session time. These are indicative metrics, not tamper-proof proof of candidate conduct.",
    }

def _exam_attribution(exam: Exam, student_id: int, db: Session) -> dict:
    creator = db.query(User).filter(User.id == exam.created_by).first()
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam.id,
        ExamAssignment.student_id == student_id,
    ).first()
    assigner = (
        db.query(User).filter(User.id == assignment.assigned_by).first()
        if assignment is not None else None
    )
    return {
        "creator_name": creator.full_name if creator else "Unknown",
        "creator_role": creator.role if creator else None,
        "assigned_by_name": assigner.full_name if assigner else "Unknown",
        "assigned_by_role": assigner.role if assigner else None,
    }


def _exam_attribution_batch(pairs: list[tuple[Exam, int]], db: Session) -> dict:
    exam_by_id = {exam.id: exam for exam, _ in pairs}
    pair_keys = {(exam.id, student_id) for exam, student_id in pairs}
    creator_ids = {exam.created_by for exam, _ in pairs if exam.created_by is not None}
    creators = {
        user.id: user for user in db.query(User).filter(User.id.in_(creator_ids or {-1})).all()
    }
    exam_ids = {exam_id for exam_id, _ in pair_keys}
    student_ids = {student_id for _, student_id in pair_keys}
    assignments_by_pair = {}
    if exam_ids and student_ids:
        assignments = db.query(ExamAssignment).filter(
            ExamAssignment.exam_id.in_(exam_ids),
            ExamAssignment.student_id.in_(student_ids),
        ).order_by(ExamAssignment.id.asc()).all()
        for assignment in assignments:
            key = (assignment.exam_id, assignment.student_id)
            if key in pair_keys:
                assignments_by_pair.setdefault(key, assignment)
    assigner_ids = {
        assignment.assigned_by
        for assignment in assignments_by_pair.values()
        if assignment.assigned_by is not None
    }
    assigners = {
        user.id: user for user in db.query(User).filter(User.id.in_(assigner_ids or {-1})).all()
    }
    output = {}
    for exam_id, student_id in pair_keys:
        exam = exam_by_id[exam_id]
        assignment = assignments_by_pair.get((exam_id, student_id))
        creator = creators.get(exam.created_by)
        assigner = assigners.get(assignment.assigned_by) if assignment else None
        output[(exam_id, student_id)] = {
            "creator_name": creator.full_name if creator else "Unknown",
            "creator_role": creator.role if creator else None,
            "assigned_by_name": assigner.full_name if assigner else "Unknown",
            "assigned_by_role": assigner.role if assigner else None,
        }
    return output


# ==========================================
# LIST FLAGGED EXAMINATION SESSIONS
# ==========================================

@router.get("/proctoring/flagged")
def list_flagged_proctoring_sessions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List suspicious sessions for authorized examiners and Admins."""

    role = getattr(current_user.role, "value", current_user.role)
    if role not in {"admin", "examiner"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only examiners and administrators can review flagged sessions.",
        )

    query = db.query(
        ExamSession,
        Exam,
        User,
    ).options(defer(ExamSession.face_capture_data)).join(
        Exam,
        ExamSession.exam_id == Exam.id,
    ).join(
        User,
        ExamSession.student_id == User.id,
    )

    # Admin reviews flagged sessions platform-wide; Examiners remain scoped
    # to examinations created by their own account.
    if role == "examiner":
        query = query.filter(Exam.created_by == current_user.id)

    rows = query.order_by(
        ExamSession.started_at.desc(),
        ExamSession.id.desc(),
    ).limit(250).all()

    session_ids = [session.id for session, _, _ in rows]
    event_counts_by_session = {}
    block_rows_by_session = {}
    events_by_session = {}
    decision_users_by_id = {}

    if session_ids:
        count_rows = db.query(
            ProctorEvent.session_id,
            ProctorEvent.event_type,
            func.count(ProctorEvent.id),
        ).filter(
            ProctorEvent.session_id.in_(session_ids)
        ).group_by(
            ProctorEvent.session_id,
            ProctorEvent.event_type,
        ).all()
        for session_id, event_type, count in count_rows:
            event_counts_by_session.setdefault(session_id, {})[event_type] = int(count)

        block_rows = db.query(ExamBlockRequest).filter(
            ExamBlockRequest.session_id.in_(session_ids)
        ).order_by(
            ExamBlockRequest.session_id.asc(),
            ExamBlockRequest.created_at.asc(),
            ExamBlockRequest.id.asc(),
        ).all()
        decision_ids = {
            block.decided_by for block in block_rows if block.decided_by is not None
        }
        decision_users_by_id = {
            user.id: user for user in db.query(User).filter(
                User.id.in_(decision_ids or {-1})
            ).all()
        }
        for block in block_rows:
            block_rows_by_session.setdefault(block.session_id, []).append(block)

        ranked_events = db.query(
            ProctorEvent.id.label("event_id"),
            func.row_number().over(
                partition_by=ProctorEvent.session_id,
                order_by=(ProctorEvent.created_at.desc(), ProctorEvent.id.desc()),
            ).label("event_rank"),
        ).filter(
            ProctorEvent.session_id.in_(session_ids)
        ).subquery()
        preview_rows = db.query(
            ProctorEvent,
            ProctorEvent.snapshot_data.isnot(None).label("snapshot_available"),
        ).options(
            defer(ProctorEvent.snapshot_data),
            defer(ProctorEvent.gaze_data),
        ).join(
            ranked_events, ranked_events.c.event_id == ProctorEvent.id
        ).filter(
            ranked_events.c.event_rank <= 20
        ).order_by(
            ProctorEvent.session_id.asc(),
            ProctorEvent.created_at.desc(),
            ProctorEvent.id.desc(),
        ).all()
        for event, snapshot_available in preview_rows:
            events_by_session.setdefault(event.session_id, []).append(
                (event, bool(snapshot_available))
            )

    attribution_by_pair = _exam_attribution_batch(
        [(exam, student.id) for session, exam, student in rows],
        db,
    )

    flagged_sessions = []
    for session, exam, student in rows:
        event_counts = event_counts_by_session.get(session.id, {})
        tab_switch_count = event_counts.get("tab_switch", 0)
        threshold = (
            int(exam.max_tab_switch_warnings)
            if exam.max_tab_switch_warnings is not None
            else None
        )
        auto_flagged = (
            threshold is not None
            and threshold > 0
            and tab_switch_count >= threshold
        )
        score = float(session.suspicion_score or 0)
        # A session is flagged by the actual recorded activity type, not only
        # by its aggregate score. A block request is itself a reviewable flag.
        block_rows = block_rows_by_session.get(session.id, [])

        flagged_types = []
        if block_rows:
            flagged_types.append("examination_blocking")
        if event_counts.get("tab_switch", 0) or event_counts.get("window_blur", 0) or event_counts.get("fullscreen_exit", 0):
            flagged_types.append("tab_switching")
        if event_counts.get("face_not_detected", 0):
            flagged_types.append("face_not_detected")
        if event_counts.get("multiple_faces", 0):
            flagged_types.append("multiple_faces")
        if event_counts.get("gaze_away", 0):
            flagged_types.append("gaze_away")
        if event_counts.get("suspicious_movement", 0) or event_counts.get("head_turn", 0) or event_counts.get("head_nod_or_tilt", 0) or event_counts.get("head_tilt", 0):
            flagged_types.append("suspicious_head_movement")
        if event_counts.get("webcam_error", 0):
            flagged_types.append("webcam_issues")
        known_flag_event_types = {
            "tab_switch", "window_blur", "window_focus", "fullscreen_exit",
            "face_not_detected", "multiple_faces", "gaze_away",
            "suspicious_movement", "head_turn", "head_nod_or_tilt", "head_tilt",
            "webcam_error", "context_menu_attempt", "copy_attempt",
            "cut_attempt", "paste_attempt", "text_selection_attempt",
        }
        non_suspicious_operational_events = {
            "heartbeat", "network_disconnect", "network_reconnected",
            "manual_pause", "manual_resume", "pause_expired",
        }
        has_other_suspicious_event = any(
            count > 0
            and event_type not in known_flag_event_types
            and event_type not in non_suspicious_operational_events
            for event_type, count in event_counts.items()
        )
        if has_other_suspicious_event:
            flagged_types.append("other_suspicious_activity")

        movement_review = "suspicious_head_movement" in flagged_types
        if score >= 50 and not flagged_types:
            flagged_types.append("other_suspicious_activity")
        reviewable = bool(flagged_types) or auto_flagged or score >= 50

        if not reviewable:
            continue

        block_history = []
        for block in block_rows:
            decision_user = decision_users_by_id.get(block.decided_by) if block.decided_by else None
            block_history.append({
                "request_id": block.id,
                "activity_type": block.activity_type,
                "block_reason": block.reason,
                "status": block.status,
                "unblock_reason": block.decision_reason,
                "unblocked_by": decision_user.full_name if decision_user else None,
                "blocked_at": block.created_at,
                "unblocked_at": block.decided_at,
            })

        # The flagged-session list displays snapshot availability, not the
        # snapshot bytes. Select a boolean so large base64 images stay in Postgres
        # until an examiner opens the dedicated proctoring-history view.
        events = events_by_session.get(session.id, [])

        flagged_sessions.append({
            "session_id": session.id,
            "exam_id": exam.id,
            "exam_title": exam.title,
            **attribution_by_pair[(exam.id, student.id)],
            "student_id": student.id,
            "student_name": student.full_name,
            "session_status": session.status,
            "started_at": session.started_at,
            "submitted_at": session.submitted_at,
            "suspicion_score": score,
            "auto_flagged": auto_flagged,
            "movement_review": movement_review,
            "flagged_types": flagged_types,
            "block_history": block_history,
            "tab_switch_count": tab_switch_count,
            "tab_switch_threshold": threshold,
            "event_counts": event_counts,
            "events": [
                {
                    "event_id": event.id,
                    "event_type": event.event_type,
                    "description": event.description,
                    "suspicion_points": event.suspicion_points,
                    "cumulative_suspicion_score": event.cumulative_suspicion_score,
                    "created_at": event.created_at,
                    "snapshot_available": snapshot_available,
                }
                for event, snapshot_available in events
            ],
            "webcam_snapshots_available": any(snapshot_available for _, snapshot_available in events),
        })

    return {
        "total_flagged": len(flagged_sessions),
        "sessions": flagged_sessions,
    }


# ==========================================
# GET PROCTORING SUMMARY
# ==========================================

@router.get(
    "/{session_id}/proctoring/summary",
)
def get_proctoring_summary(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return account-scoped proctoring history to an authorized staff user."""
    return get_staff_proctoring_summary(
        db=db,
        session_id=session_id,
        current_user=current_user,
    )


@router.post("/{session_id}/proctoring/integrity-decision")
def record_integrity_decision(
    session_id: int,
    submission: IntegrityDecisionSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Record an auditable examiner integrity decision without altering grading or publication."""
    role = getattr(current_user.role, "value", current_user.role)
    if role != "examiner" or not current_user.is_active:
        raise HTTPException(status_code=403, detail="Only active Examiners can record integrity decisions.")

    session = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(ExamSession.id == session_id).with_for_update().first()
    if session is None:
        raise HTTPException(status_code=404, detail="Examination session not found.")
    if session.status not in {"submitted", "auto_submitted", "expired"}:
        raise HTTPException(status_code=409, detail="Integrity decisions can be recorded only for submitted or expired examination sessions.")
    published_result = db.query(Result.id).filter(
        Result.session_id == session_id,
        Result.is_published.is_(True),
    ).first()
    if published_result is not None:
        raise HTTPException(status_code=409, detail="The result is already published. Integrity decisions must be completed before publication.")

    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can only decide integrity for examinations you created.")
    if submission.decision == "disqualify" and not (submission.reason or "").strip():
        raise HTTPException(status_code=422, detail="A reason is required when disqualifying a session.")

    signals = dict(session.last_heartbeat_signals or {})
    existing_history = signals.get("integrity_decision_history", [])
    history = list(existing_history) if isinstance(existing_history, list) else []
    decision = {
        "decision": submission.decision,
        "reason": (submission.reason or "").strip() or None,
        "decided_by_user_id": current_user.id,
        "decided_by_name": current_user.full_name,
        "decided_by_role": role,
        "decided_at": get_current_utc_time().isoformat(),
    }
    history.append(decision)
    signals["integrity_decision"] = decision
    signals["integrity_decision_history"] = history[-20:]
    session.last_heartbeat_signals = signals
    db.commit()
    return {
        "message": "Integrity decision recorded. Examination marks and result publication were not changed.",
        "integrity_decision": decision,
        "integrity_decision_history": signals["integrity_decision_history"],
    }


@router.get("/{session_id}/proctoring/history")
def get_staff_proctoring_history(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return all proctoring events for one session to its authorized staff."""
    history = get_proctoring_history_for_staff(
        db=db,
        session_id=session_id,
        current_user=current_user,
    )
    session = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(ExamSession.id == session_id).first()
    exam = db.query(Exam).filter(Exam.id == session.exam_id).first() if session else None
    student = db.query(User).filter(User.id == session.student_id).first() if session else None
    return {
        "session_id": session_id,
        "exam_id": history["exam_id"],
        "exam_title": exam.title if exam else "Unknown examination",
        **(_exam_attribution(exam, history["student_id"], db) if exam else {}),
        "student_id": history["student_id"],
        "student_name": student.full_name if student else "Unknown student",
        "session_status": history["session_status"],
        "started_at": session.started_at if session else None,
        "submitted_at": session.submitted_at if session else None,
        "suspicion_score": history["suspicion_score"],
        "last_heartbeat_at": history["last_heartbeat_at"],
        "last_heartbeat_signals": history["last_heartbeat_signals"],
        "integrity_decision": (history["last_heartbeat_signals"] or {}).get("integrity_decision"),
        "integrity_decision_history": (history["last_heartbeat_signals"] or {}).get("integrity_decision_history", []),
        "tab_switch_count": history["tab_switch_count"],
        "tab_switch_threshold": history["auto_flag_threshold"],
        "auto_flagged": history["auto_flagged"],
        "event_counts": {
            event_type: sum(1 for event in history["events"] if event.event_type == event_type)
            for event_type in {event.event_type for event in history["events"]}
        },
        "total_events": history["total_events"],
        "events": [
            {
                "event_id": event.id,
                "event_type": event.event_type,
                "description": event.description,
                "suspicion_points": event.suspicion_points,
                "cumulative_suspicion_score": event.cumulative_suspicion_score,
                "created_at": event.created_at,
                "snapshot_data": event.snapshot_data,
            }
            for event in history["events"]
        ],
        "webcam_snapshots_available": any(event.snapshot_data for event in history["events"]),
    }


# ==========================================
# WEBSOCKET HEARTBEAT
# ==========================================

@router.websocket(
    "/{session_id}/proctoring/heartbeat",
)
async def proctoring_heartbeat(
    websocket: WebSocket,
    session_id: int,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    """
    Maintain a WebSocket connection during an examination.

    The frontend should send a JSON heartbeat message every 10 seconds.
    """

    try:
        session = validate_proctoring_token(
            token=token,
            session_id=session_id,
            db=db,
        )

        reconcile_network_lease_on_connect(session, db)
        validate_active_proctoring_session(session)
        validate_proctoring_enabled(session, db)

    except HTTPException as error:
        await websocket.close(
            code=4401 if error.status_code == 401 else 4403,
            reason=error.detail,
        )
        return

    await websocket.accept()
    last_handled_heartbeat_at = normalize_to_naive_utc(session.last_heartbeat_at)

    try:
        while True:
            message = await websocket.receive_text()

            # The WebSocket must not keep an expired access token alive.
            # The browser rotates its token periodically and reconnects.
            if not verify_token(
                token,
                expected_token_type="exam",
            ):
                await websocket.send_json({
                    "type": "token_expired",
                    "message": "The examination access token expired. Renew the token and reconnect.",
                })
                await websocket.close(
                    code=4401,
                    reason="Exam access token expired.",
                )
                break

            try:
                payload = json.loads(message)

            except json.JSONDecodeError:
                await websocket.send_json({
                    "type": "error",
                    "message": "Invalid heartbeat message.",
                })
                continue

            if (
                not isinstance(payload, dict)
                or payload.get("type") != "heartbeat"
            ):
                await websocket.send_json({
                    "type": "error",
                    "message": "Expected a heartbeat message.",
                })
                continue

            raw_signals = payload.get("signals", {})
            if not isinstance(raw_signals, dict):
                await websocket.send_json({
                    "type": "error",
                    "message": "Heartbeat signals must be a JSON object.",
                })
                continue

            event_counts = raw_signals.get("event_counts", {})
            if not isinstance(event_counts, dict):
                await websocket.send_json({
                    "type": "error",
                    "message": "Heartbeat event_counts must be a JSON object.",
                })
                continue

            allowed_event_types = set(EVENT_SUSPICION_POINTS) - {"heartbeat"}
            normalized_counts = {}
            invalid_counts = False
            for event_type, count in event_counts.items():
                if (
                    event_type not in allowed_event_types
                    or isinstance(count, bool)
                    or not isinstance(count, int)
                    or count < 0
                ):
                    invalid_counts = True
                    break
                normalized_counts[event_type] = min(count, 1000000)

            total_event_count = raw_signals.get("total_event_count", 0)
            tab_switch_count = raw_signals.get("tab_switch_count", 0)
            auto_flagged = raw_signals.get("auto_flagged", False)
            if (
                invalid_counts
                or isinstance(total_event_count, bool)
                or not isinstance(total_event_count, int)
                or total_event_count < 0
                or isinstance(tab_switch_count, bool)
                or not isinstance(tab_switch_count, int)
                or tab_switch_count < 0
                or not isinstance(auto_flagged, bool)
            ):
                await websocket.send_json({
                    "type": "error",
                    "message": "Heartbeat signal summary is invalid.",
                })
                continue

            raw_monitoring_metrics = raw_signals.get("monitoring_metrics", {})
            if not isinstance(raw_monitoring_metrics, dict):
                await websocket.send_json({
                    "type": "error",
                    "message": "Heartbeat monitoring_metrics must be a JSON object.",
                })
                continue

            metric_names = (
                "monitoring_seconds",
                "face_present_seconds",
                "multiple_face_seconds",
                "face_missing_seconds",
                "gaze_measured_seconds",
                "gaze_on_screen_seconds",
                "gaze_away_seconds",
            )
            monitoring_metrics = {}
            invalid_metrics = False
            for metric_name in metric_names:
                metric_value = raw_monitoring_metrics.get(metric_name, 0)
                if (
                    isinstance(metric_value, bool)
                    or not isinstance(metric_value, int)
                    or metric_value < 0
                ):
                    invalid_metrics = True
                    break
                monitoring_metrics[metric_name] = min(metric_value, 36000)

            if (
                invalid_metrics
                or monitoring_metrics["face_present_seconds"] > monitoring_metrics["monitoring_seconds"]
                or monitoring_metrics["multiple_face_seconds"] > monitoring_metrics["monitoring_seconds"]
                or monitoring_metrics["face_missing_seconds"] > monitoring_metrics["monitoring_seconds"]
                or monitoring_metrics["gaze_measured_seconds"] > monitoring_metrics["monitoring_seconds"]
                or monitoring_metrics["gaze_on_screen_seconds"] > monitoring_metrics["gaze_measured_seconds"]
                or monitoring_metrics["gaze_away_seconds"] > monitoring_metrics["gaze_measured_seconds"]
                or monitoring_metrics["gaze_on_screen_seconds"] + monitoring_metrics["gaze_away_seconds"] > monitoring_metrics["gaze_measured_seconds"]
            ):
                await websocket.send_json({
                    "type": "error",
                    "message": "Heartbeat monitoring metrics are invalid.",
                })
                continue

            normalized_signals = {
                "event_counts": normalized_counts,
                "total_event_count": min(total_event_count, 1000000),
                "tab_switch_count": min(tab_switch_count, 1000000),
                "auto_flagged": auto_flagged,
                "monitoring_metrics": monitoring_metrics,
            }

            db.expire_all()

            # Revalidate the login identity and assignment on every heartbeat.
            # This closes an already-open socket if the student signs in on
            # another device or the examination assignment is revoked.
            try:
                session = validate_proctoring_token(
                    token=token,
                    session_id=session_id,
                    db=db,
                )
                validate_active_proctoring_session(session)
                validate_proctoring_enabled(session, db)
            except HTTPException as error:
                await websocket.send_json({
                    "type": "session_expired",
                    "message": error.detail,
                })
                await websocket.close(
                    code=4401 if error.status_code == 401 else 4403,
                    reason=error.detail,
                )
                break

            heartbeat_time = get_current_utc_time()

            # A network interruption pauses the server clock. When the
            # student reconnects, resume automatically only while the
            # availability window is still open.
            pause_metadata = session.last_heartbeat_signals or {}
            if (
                session.is_paused
                and isinstance(pause_metadata, dict)
                and pause_metadata.get("pause_reason") == "network_disconnect"
            ):
                exam_end = normalize_to_naive_utc(session.exam.end_time) if session.exam else None
                if exam_end is not None and heartbeat_time >= exam_end:
                    session.status = "expired"
                    session.exam_token_refresh_hash = None
                    db.commit()
                    await websocket.send_json({
                        "type": "session_expired",
                        "message": "The examination availability window has ended. This interrupted attempt can no longer be resumed.",
                    })
                    await websocket.close(code=4403, reason="Examination availability window ended.")
                    break

                paused_at = normalize_to_naive_utc(session.paused_at)
                if paused_at is not None and session.expires_at is not None:
                    paused_duration = max(0.0, (heartbeat_time - paused_at).total_seconds())
                    session.expires_at = normalize_to_naive_utc(session.expires_at) + timedelta(seconds=paused_duration)
                session.is_paused = False
                session.paused_at = None
                resume_active_question_timer(session, db, heartbeat_time)
                pause_metadata = dict(pause_metadata)
                pause_metadata["pause_reason"] = None
                pause_metadata["last_network_reconnected_at"] = heartbeat_time.isoformat()
                session.last_heartbeat_signals = pause_metadata
                db.add(ProctorEvent(
                    session_id=session_id,
                    event_type="network_reconnected",
                    description="The exam connection was restored and the saved remaining time resumed.",
                    suspicion_points=0,
                    cumulative_suspicion_score=float(session.suspicion_score or 0),
                    created_at=heartbeat_time,
                ))
                db.flush()

            # Heartbeat counters originate in the browser and can be forged.
            # Keep them as diagnostic client telemetry, but calculate the
            # official event summary and auto-flag state from persisted events.
            persisted_counts = db.query(
                ProctorEvent.event_type,
                func.count(ProctorEvent.id),
            ).filter(
                ProctorEvent.session_id == session_id,
            ).group_by(
                ProctorEvent.event_type,
            ).all()

            server_event_counts = {
                event_type: int(count)
                for event_type, count in persisted_counts
            }
            server_total_event_count = sum(server_event_counts.values())
            server_tab_switch_count = server_event_counts.get("tab_switch", 0)

            exam = db.query(Exam).filter(
                Exam.id == session.exam_id,
            ).first()
            flag_threshold = (
                int(exam.max_tab_switch_warnings)
                if exam is not None and exam.max_tab_switch_warnings is not None
                else None
            )
            server_auto_flagged = (
                flag_threshold is not None
                and flag_threshold > 0
                and server_tab_switch_count >= flag_threshold
            )

            authoritative_signals = {
                "event_counts": server_event_counts,
                "total_event_count": server_total_event_count,
                "tab_switch_count": server_tab_switch_count,
                "auto_flagged": server_auto_flagged,
                "auto_flag_threshold": flag_threshold,
                "client_reported_signals": normalized_signals,
                # These are browser-side detector estimates, not tamper-proof evidence.
                "client_reported_monitoring_metrics": monitoring_metrics,
            }

            session.last_heartbeat_at = heartbeat_time
            session.last_heartbeat_signals = authoritative_signals
            db.commit()
            last_handled_heartbeat_at = heartbeat_time

            remaining_reference_time = (
                normalize_to_naive_utc(session.paused_at)
                if session.is_paused and session.paused_at is not None
                else heartbeat_time
            )
            remaining_seconds = (
                max(
                    0,
                    int(
                        (
                            normalize_to_naive_utc(session.expires_at)
                            - remaining_reference_time
                        ).total_seconds()
                    ),
                )
                if session.expires_at is not None
                else None
            )

            await websocket.send_json({
                "type": "heartbeat_ack",
                "session_id": session_id,
                "server_time": heartbeat_time.isoformat(),
                "last_heartbeat_at": heartbeat_time.isoformat(),
                "signals_received": authoritative_signals,
                "server_suspicion_score": float(session.suspicion_score or 0),
                "server_event_counts": server_event_counts,
                "server_auto_flagged": server_auto_flagged,
                "remaining_seconds": remaining_seconds,
                "status": session.status,
            })

    except WebSocketDisconnect:
        pass

    finally:
        # A clean server-observed socket close freezes the attempt. If the
        # server itself was unavailable, the scheduler uses the heartbeat
        # lease timeout as the conservative pause timestamp after recovery.
        try:
            db.expire_all()
            disconnected_session = db.query(ExamSession).options(defer(ExamSession.face_capture_data)).filter(
                ExamSession.id == session_id,
            ).with_for_update().first()
            disconnected_at = get_current_utc_time()
            if (
                disconnected_session is not None
                and disconnected_session.status == "in_progress"
                and not disconnected_session.is_paused
                and (
                    normalize_to_naive_utc(disconnected_session.last_heartbeat_at) is None
                    or last_handled_heartbeat_at is None
                    or normalize_to_naive_utc(disconnected_session.last_heartbeat_at) <= last_handled_heartbeat_at
                )
            ):
                disconnected_session.is_paused = True
                disconnected_session.paused_at = disconnected_at
                metadata = dict(disconnected_session.last_heartbeat_signals or {})
                metadata.update({
                    "pause_reason": "network_disconnect",
                    "pause_detected_at": disconnected_at.isoformat(),
                    "pause_detection_method": "websocket_disconnect",
                })
                disconnected_session.last_heartbeat_signals = metadata
                selected_ids = disconnected_session.selected_question_ids or []
                question_index = int(disconnected_session.current_question_index or 0)
                if 0 <= question_index < len(selected_ids):
                    active_answer = db.query(Answer).filter(
                        Answer.session_id == disconnected_session.id,
                        Answer.question_id == selected_ids[question_index],
                    ).with_for_update().first()
                    if active_answer is not None and active_answer.question_started_at is not None:
                        question_started_at = normalize_to_naive_utc(active_answer.question_started_at)
                        elapsed = max(0, int((disconnected_at - question_started_at).total_seconds()))
                        active_answer.question_elapsed_seconds = max(
                            0, int(active_answer.question_elapsed_seconds or 0)
                        ) + elapsed
                        active_answer.question_started_at = None
                db.add(ProctorEvent(
                    session_id=session_id,
                    event_type="network_disconnect",
                    description="The exam connection was lost. The server paused the allocated exam timer at the observed disconnect time.",
                    suspicion_points=0,
                    cumulative_suspicion_score=float(disconnected_session.suspicion_score or 0),
                    created_at=disconnected_at,
                ))
                db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
