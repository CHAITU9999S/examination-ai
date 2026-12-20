
import base64
import binascii
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only

from app.models import (
    Exam,
    ExamBlockRequest,
    ExamSession,
    ProctorEvent,
    User,
)


# ==========================================
# PROCTORING CONFIGURATION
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
    "context_menu_attempt": 1,
    "copy_attempt": 1,
    "cut_attempt": 1,
    "paste_attempt": 1,
    "text_selection_attempt": 1,
}

MAX_SUSPICION_SCORE = 100

MAX_DESCRIPTION_LENGTH = 2000
MAX_SNAPSHOT_LENGTH = 100000


# ==========================================
# HELPER FUNCTIONS
# ==========================================

def _value(value):
    """Convert an enum value to its underlying string."""

    return getattr(value, "value", value)


PAUSE_EVENT_TYPES = (
    "manual_pause",
    "manual_resume",
    "network_disconnect",
    "network_reconnected",
    "pause_expired",
    "suspicious_activity_block",
)
_PAUSE_START_TYPES = {"manual_pause", "network_disconnect", "suspicious_activity_block"}
_PAUSE_END_TYPES = {"manual_resume", "network_reconnected", "pause_expired"}


def _pause_time_utc(value):
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def build_pause_report(session, events, now=None):
    """Build a staff-only pause timeline from persisted manual/network events."""
    current_time = _pause_time_utc(now or datetime.utcnow())
    ordered_events = sorted(
        (event for event in events if event.event_type in PAUSE_EVENT_TYPES),
        key=lambda event: (_pause_time_utc(event.created_at) or current_time, event.id or 0),
    )
    history = []
    open_event = None
    for event in ordered_events:
        if event.event_type in _PAUSE_START_TYPES:
            if open_event is None:
                open_event = event
            continue
        if event.event_type in _PAUSE_END_TYPES and open_event is not None:
            started_at = _pause_time_utc(open_event.created_at)
            ended_at = _pause_time_utc(event.created_at)
            if started_at is not None and ended_at is not None:
                history.append({
                    "reason": ("network" if open_event.event_type == "network_disconnect" else "suspicious_activity_block" if open_event.event_type == "suspicious_activity_block" else "manual"),
                    "started_at": started_at.isoformat(),
                    "ended_at": ended_at.isoformat(),
                    "duration_seconds": max(0, int((ended_at - started_at).total_seconds())),
                    "status": "expired" if event.event_type == "pause_expired" else "resumed",
                    "end_event": event.event_type,
                })
            open_event = None

    currently_paused = bool(session.status == "in_progress" and session.is_paused)
    if open_event is not None:
        started_at = _pause_time_utc(open_event.created_at)
        if started_at is not None:
            history.append({
                "reason": ("network" if open_event.event_type == "network_disconnect" else "suspicious_activity_block" if open_event.event_type == "suspicious_activity_block" else "manual"),
                "started_at": started_at.isoformat(),
                "ended_at": None,
                "duration_seconds": max(0, int((current_time - started_at).total_seconds())),
                "status": "paused" if currently_paused else "awaiting_reconnect",
                "end_event": None,
            })
    elif currently_paused and session.paused_at is not None:
        started_at = _pause_time_utc(session.paused_at)
        if started_at is not None:
            metadata = session.last_heartbeat_signals if isinstance(session.last_heartbeat_signals, dict) else {}
            history.append({
                "reason": "network" if metadata.get("pause_reason") == "network_disconnect" else "manual",
                "started_at": started_at.isoformat(),
                "ended_at": None,
                "duration_seconds": max(0, int((current_time - started_at).total_seconds())),
                "status": "paused",
                "end_event": None,
            })

    current_pause = next((item for item in reversed(history) if item["status"] == "paused"), None)
    return {
        "pause_count": len(history),
        "total_paused_seconds": sum(item["duration_seconds"] for item in history),
        "is_currently_paused": currently_paused,
        "current_pause_reason": current_pause["reason"] if current_pause else None,
        "history": history,
    }


def _get_session_or_404(
    db: Session,
    session_id: int,
):
    """Retrieve an examination session."""

    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination session not found.",
        )

    return session


def _get_exam_or_404(
    db: Session,
    exam_id: int,
):
    """Retrieve an examination."""

    exam = db.query(Exam).filter(
        Exam.id == exam_id,
    ).first()

    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination not found.",
        )

    return exam


def _get_role(user: User):
    """Get a user's role."""

    return _value(user.role)


def _require_student_session_access(
    session: ExamSession,
    current_user: User,
):
    """Ensure that a student accesses only their own session."""

    if _get_role(current_user) != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can submit proctoring events.",
        )

    if not current_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive.",
        )

    if session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot access another student's session.",
        )


def _validate_proctoring_enabled(
    db: Session,
    session: ExamSession,
):
    """Check whether proctoring is enabled for the examination."""

    exam = _get_exam_or_404(
        db,
        session.exam_id,
    )

    # Proctoring is mandatory for every active examination session.

    return exam


def _validate_event_data(
    event_type: str,
    description,
    gaze_data,
    snapshot_data,
):
    """Validate submitted proctoring event data."""

    if not isinstance(event_type, str):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Event type must be text.",
        )

    if event_type not in EVENT_SUSPICION_POINTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported proctoring event type.",
        )

    if description is not None:
        if not isinstance(description, str):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Event description must be text.",
            )

        if len(description) > MAX_DESCRIPTION_LENGTH:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Event description is too long.",
            )

    if gaze_data is not None and not isinstance(gaze_data, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Gaze data must be a JSON object.",
        )

    # Only low-resolution, event-triggered JPEG evidence is accepted.
    # Continuous webcam video/frames are never uploaded.
    if snapshot_data is not None:
        if event_type not in {"multiple_faces", "gaze_away"}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Snapshots are accepted only for multiple-face and gaze-away events.",
            )
        if (
            not isinstance(snapshot_data, str)
            or not snapshot_data.startswith("data:image/jpeg;base64,")
            or len(snapshot_data) > MAX_SNAPSHOT_LENGTH
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid or oversized JPEG evidence snapshot.",
            )
        try:
            image_bytes = base64.b64decode(snapshot_data.split(",", 1)[1], validate=True)
        except (ValueError, binascii.Error):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JPEG evidence snapshot is not valid base64 data.",
            )
        if not image_bytes or len(image_bytes) > 70000 or not image_bytes.startswith(b"\xff\xd8\xff"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="JPEG evidence snapshot is empty, oversized, or invalid.",
            )


# ==========================================
# RECORD PROCTORING EVENT
# ==========================================

def record_proctor_event(
    db: Session,
    session_id: int,
    current_user: User,
    event_type: str,
    description=None,
    gaze_data=None,
    snapshot_data=None,
):
    """
    Record a proctoring event for an active examination.

    Suspicion points are calculated by the server.
    Client-submitted suspicion scores are never trusted.
    """

    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).with_for_update().first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination session not found.",
        )

    _require_student_session_access(
        session,
        current_user,
    )

    _validate_proctoring_enabled(
        db,
        session,
    )

    if session.status != "in_progress":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The examination session is not active.",
        )

    now = datetime.utcnow()

    if session.expires_at is not None and session.expires_at <= now:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The examination session has expired.",
        )

    _validate_event_data(
        event_type,
        description,
        gaze_data,
        snapshot_data,
    )

    exam = _get_exam_or_404(db, session.exam_id)
    enabled_settings = exam.suspicious_activity_enabled if isinstance(exam.suspicious_activity_enabled, dict) else {}
    # Missing keys default to enabled so pre-existing examinations retain their behaviour.
    if enabled_settings.get(event_type, True) is False:
        return {
            "message": "This activity is disabled for this examination.",
            "event_type": event_type,
            "ignored": True,
            "activity_count": None,
            "activity_limit": None,
            "blocked": False,
        }

    suspicion_points = EVENT_SUSPICION_POINTS[event_type]

    # Keep evidence storage bounded per examination session.
    if snapshot_data is not None:
        existing_snapshots = db.query(func.count(ProctorEvent.id)).filter(
            ProctorEvent.session_id == session_id,
            ProctorEvent.snapshot_data.isnot(None),
        ).scalar() or 0
        if existing_snapshots >= 8:
            snapshot_data = None

    try:
        tab_switch_count = None

        if event_type == "tab_switch":
            previous_count = (
                db.query(func.count(ProctorEvent.id))
                .filter(
                    ProctorEvent.session_id == session_id,
                    ProctorEvent.event_type == "tab_switch",
                )
                .scalar()
            )

            tab_switch_count = previous_count + 1

        current_score = float(session.suspicion_score or 0)
        cumulative_score = min(
            MAX_SUSPICION_SCORE,
            current_score + suspicion_points,
        )

        event = ProctorEvent(
            session_id=session_id,
            event_type=event_type,
            description=description,
            suspicion_points=suspicion_points,
            cumulative_suspicion_score=cumulative_score,
            gaze_data=gaze_data,
            # Store only bounded, event-triggered JPEG evidence when supplied.
            snapshot_data=snapshot_data,
            tab_switch_count=tab_switch_count,
            created_at=now,
        )

        db.add(event)
        session.suspicion_score = cumulative_score
        db.flush()

        limits = exam.suspicious_activity_limits if isinstance(exam.suspicious_activity_limits, dict) else {}
        configured_limit = limits.get(event_type)
        metadata = session.last_heartbeat_signals if isinstance(session.last_heartbeat_signals, dict) else {}
        reset_at = None
        reset_at_value = metadata.get("suspicious_activity_reset_at")
        if isinstance(reset_at_value, str):
            try:
                reset_at = datetime.fromisoformat(reset_at_value.replace("Z", "+00:00"))
                if reset_at.tzinfo is not None:
                    reset_at = reset_at.astimezone(timezone.utc).replace(tzinfo=None)
            except ValueError:
                reset_at = None

        activity_query = db.query(func.count(ProctorEvent.id)).filter(
            ProctorEvent.session_id == session_id,
            ProctorEvent.event_type == event_type,
        )
        if reset_at is not None:
            activity_query = activity_query.filter(ProctorEvent.created_at > reset_at)
        activity_count = activity_query.scalar() or 0
        block_request = None
        if isinstance(configured_limit, int) and not isinstance(configured_limit, bool) and configured_limit > 0 and activity_count >= configured_limit:
            block_request = db.query(ExamBlockRequest).filter(
                ExamBlockRequest.exam_id == session.exam_id,
                ExamBlockRequest.student_id == session.student_id,
                ExamBlockRequest.status == "pending",
            ).with_for_update().first()
            if block_request is None:
                block_request = db.query(ExamBlockRequest).filter(
                    ExamBlockRequest.exam_id == session.exam_id,
                    ExamBlockRequest.student_id == session.student_id,
                    ExamBlockRequest.status == "permanently_blocked",
                ).order_by(ExamBlockRequest.created_at.desc(), ExamBlockRequest.id.desc()).first()
            if block_request is None:
                grants_used = db.query(func.count(ExamBlockRequest.id)).filter(
                    ExamBlockRequest.exam_id == session.exam_id,
                    ExamBlockRequest.student_id == session.student_id,
                    ExamBlockRequest.status == "access_given",
                ).scalar() or 0
                permanently_blocked = grants_used >= 3
                block_request = ExamBlockRequest(
                    exam_id=session.exam_id,
                    student_id=session.student_id,
                    session_id=session.id,
                    triggering_event_id=event.id,
                    activity_type=event_type,
                    reason=(
                        "The examination was blocked for the fourth time after three successful unblocks. "
                        "Access is permanently blocked and cannot be unblocked again."
                        if permanently_blocked else
                        f"The configured limit of {configured_limit} occurrences for {event_type.replace('_', ' ')} was reached."
                    ),
                    event_details={
                        "activity_type": event_type,
                        "count": int(activity_count),
                        "limit": int(configured_limit),
                        "triggered_at": now.isoformat(),
                        "event_description": description,
                        "block_number": int(grants_used) + 1,
                        "permanently_blocked": permanently_blocked,
                    },
                    status="permanently_blocked" if permanently_blocked else "pending",
                    created_at=now,
                )
                db.add(block_request)
            if not session.is_paused:
                session.is_paused = True
                session.paused_at = now
            metadata = dict(session.last_heartbeat_signals or {})
            metadata.update({
                "pause_reason": "suspicious_activity_block",
                "block_activity_type": event_type,
                "block_request_pending": block_request.status == "pending",
                "permanently_blocked": block_request.status == "permanently_blocked",
            })
            session.last_heartbeat_signals = metadata
            db.add(ProctorEvent(
                session_id=session.id,
                event_type="suspicious_activity_block",
                description=block_request.reason,
                suspicion_points=0,
                cumulative_suspicion_score=cumulative_score,
                created_at=now,
            ))

        db.commit()
        db.refresh(event)
        if block_request is not None:
            db.refresh(block_request)

        return {
            "message": "Proctoring event recorded successfully.",
            "event_id": event.id,
            "event_type": event.event_type,
            "created_at": (event.created_at.isoformat() if event.created_at else now.isoformat()) + "Z",
            "suspicion_points": event.suspicion_points,
            "cumulative_suspicion_score": event.cumulative_suspicion_score,
            "suspicion_score": session.suspicion_score,
            "tab_switch_count": tab_switch_count,
            "snapshot_stored": bool(event.snapshot_data),
            "activity_count": int(activity_count),
            "activity_limit": configured_limit,
            "blocked": block_request is not None,
            "block_request_id": block_request.id if block_request is not None else None,
            "block_reason": block_request.reason if block_request is not None else None,
        }

    except SQLAlchemyError:
        db.rollback()

        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Database error while recording the proctoring event.",
        )


# ==========================================
# GET STUDENT PROCTORING HISTORY
# ==========================================

def get_student_proctoring_history(
    db: Session,
    session_id: int,
    current_user: User,
):
    """Allow a student to view their own proctoring history."""

    session = _get_session_or_404(
        db,
        session_id,
    )

    if _get_role(current_user) != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This operation is available to students only.",
        )

    if session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You cannot access another student's history.",
        )

    events = db.query(ProctorEvent).filter(
        ProctorEvent.session_id == session_id,
    ).order_by(
        ProctorEvent.created_at.asc(),
        ProctorEvent.id.asc(),
    ).all()

    return {
        "session_id": session_id,
        "suspicion_score": session.suspicion_score or 0,
        "last_heartbeat_at": session.last_heartbeat_at,
        "last_heartbeat_signals": session.last_heartbeat_signals,
        "total_events": len(events),
        "events": events,
    }


# ==========================================
# GET EXAMINER / ADMIN PROCTORING HISTORY
# ==========================================

def get_proctoring_history_for_staff(
    db: Session,
    session_id: int,
    current_user: User,
    include_snapshots: bool = True,
):
    """
    Allow the examination owner or an administrator
    to review a student's proctoring history.
    """

    session = _get_session_or_404(
        db,
        session_id,
    )

    role = _get_role(current_user)

    if role not in {"admin", "examiner"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators and examiners can review this history.",
        )

    exam = _get_exam_or_404(
        db,
        session.exam_id,
    )

    # Admins can review every examination. Examiners remain restricted to
    # sessions belonging to examinations they created.
    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only review proctoring records for examinations you created.",
        )

    event_query = db.query(ProctorEvent)
    if not include_snapshots:
        # Summary cards need event metadata only. Defer the potentially large
        # base64 snapshot column so it is never transferred from Postgres.
        event_query = event_query.options(load_only(
            ProctorEvent.id,
            ProctorEvent.event_type,
        ))

    events = event_query.filter(
        ProctorEvent.session_id == session_id,
    ).order_by(
        ProctorEvent.created_at.asc(),
        ProctorEvent.id.asc(),
    ).all()

    tab_switch_count = sum(
        1
        for event in events
        if event.event_type == "tab_switch"
    )

    # A configured threshold of zero disables automatic tab-switch
    # flagging. It must not flag every session before any switch occurs.
    auto_flag_threshold = (
        int(exam.max_tab_switch_warnings)
        if exam.max_tab_switch_warnings is not None
        else None
    )
    auto_flagged = (
        auto_flag_threshold is not None
        and auto_flag_threshold > 0
        and tab_switch_count >= auto_flag_threshold
    )

    return {
        "session_id": session_id,
        "exam_id": session.exam_id,
        "student_id": session.student_id,
        "session_status": session.status,
        "suspicion_score": session.suspicion_score or 0,
        "last_heartbeat_at": session.last_heartbeat_at,
        "last_heartbeat_signals": session.last_heartbeat_signals,
        "tab_switch_count": tab_switch_count,
        "auto_flag_threshold": auto_flag_threshold,
        "auto_flagged": auto_flagged,
        "total_events": len(events),
        "events": events,
    }


# ==========================================
# GET PROCTORING SUMMARY
# ==========================================

def get_proctoring_summary(
    db: Session,
    session_id: int,
    current_user: User,
):
    """Return event counts and suspicion score for authorized staff."""

    history = get_proctoring_history_for_staff(
        db,
        session_id,
        current_user,
        include_snapshots=False,
    )

    event_counts = {}

    for event in history["events"]:
        event_counts[event.event_type] = (
            event_counts.get(event.event_type, 0) + 1
        )

    return {
        "session_id": session_id,
        "exam_id": history["exam_id"],
        "student_id": history["student_id"],
        "session_status": history["session_status"],
        "suspicion_score": history["suspicion_score"],
        "last_heartbeat_at": history["last_heartbeat_at"],
        "last_heartbeat_signals": history["last_heartbeat_signals"],
        "tab_switch_count": history["tab_switch_count"],
        "auto_flag_threshold": history["auto_flag_threshold"],
        "auto_flagged": history["auto_flagged"],
        "total_events": history["total_events"],
        "event_counts": event_counts,
    }
