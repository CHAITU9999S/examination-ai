
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.auth import create_exam_access_token
from app.routers.proctoring import reconcile_network_lease_on_connect
from app.services.proctoring_service import build_pause_report
from app.models import (
    User,
    Exam,
    ExamSession,
    ExamAssignment,
    ExamBlockRequest,
    ExamQuestion,
    Question,
    Answer,
    ProctorEvent,
)


@pytest.fixture
def proctoring_data(db_session):
    """Create a student, proctored exam and active exam session."""

    student = User(
        full_name="Proctoring Test Student",
        email="proctorstudent@example.com",
        password_hash="test-password-hash",
        role="student",
        is_active=True,
    )

    db_session.add(student)
    db_session.commit()
    db_session.refresh(student)

    exam = Exam(
        title="Proctoring Test Examination",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=False,
        proctoring_enabled=True,
        gaze_tracking_sensitivity=0.5,
        max_tab_switch_warnings=3,
        start_time=None,
        end_time=None,
        created_by=None,
    )

    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    session = ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        started_at=now,
        expires_at=now + timedelta(minutes=30),
        status="in_progress",
        suspicion_score=0,
        selected_question_ids=[],
    )

    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)

    token = create_exam_access_token(
        exam_id=exam.id,
        student_id=student.id,
        session_id=session.id,
        expires_at=session.expires_at,
    )

    return {
        "student": student,
        "exam": exam,
        "session": session,
        "token": token,
    }


def proctoring_headers(token):
    return {
        "Authorization": f"Bearer {token}",
    }


def submit_event(
    client,
    data,
    event_type,
    description="Test proctoring event",
):
    return client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/events",
        headers=proctoring_headers(data["token"]),
        json={
            "event_type": event_type,
            "description": description,
        },
    )


def test_student_can_submit_tab_switch_event(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "tab_switch",
        "Student switched browser tab.",
    )

    assert response.status_code in (200, 201)

    event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
        event_type="tab_switch",
    ).first()

    assert event is not None
    assert event.description == "Student switched browser tab."
    assert event.suspicion_points == pytest.approx(10)
    assert event.cumulative_suspicion_score == pytest.approx(10)


def test_tab_switch_increases_suspicion_score(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "tab_switch",
    )

    assert response.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score == pytest.approx(10)


def test_multiple_faces_increases_suspicion_score(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "multiple_faces",
        "Multiple faces detected.",
    )

    assert response.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score == pytest.approx(20)


def test_gaze_away_event_is_recorded(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "gaze_away",
        "Student looked away from the screen.",
    )

    assert response.status_code in (200, 201)

    event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
        event_type="gaze_away",
    ).first()

    assert event is not None


def test_suspicious_movement_event_is_recorded_with_low_weight(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "suspicious_movement",
        "Sustained head movement indicator recorded for human review.",
    )

    assert response.status_code in (200, 201)
    assert response.json()["suspicion_points"] == pytest.approx(2)

    db_session.refresh(data["session"])
    assert data["session"].suspicion_score == pytest.approx(2)

    event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
        event_type="suspicious_movement",
    ).one()
    assert "human review" in event.description.lower()


def test_face_not_detected_event_is_recorded(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "face_not_detected",
    )

    assert response.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score == pytest.approx(5)


def test_window_blur_event_is_recorded(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "window_blur",
    )

    assert response.status_code in (200, 201)

    event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
        event_type="window_blur",
    ).first()

    assert event is not None


def test_heartbeat_does_not_increase_suspicion_score(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "heartbeat",
    )

    assert response.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score == pytest.approx(0)


def test_multiple_events_accumulate_suspicion_score(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    first = submit_event(client, data, "tab_switch")
    second = submit_event(client, data, "multiple_faces")

    assert first.status_code in (200, 201)
    assert second.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score == pytest.approx(30)

    events = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
    ).order_by(ProctorEvent.id.asc()).all()

    assert [event.cumulative_suspicion_score for event in events] == [
        pytest.approx(10),
        pytest.approx(30),
    ]


def test_suspicion_score_does_not_exceed_100(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    for _ in range(12):
        response = submit_event(
            client,
            data,
            "multiple_faces",
        )

        assert response.status_code in (200, 201)

    db_session.refresh(data["session"])

    assert data["session"].suspicion_score <= 100


def test_proctoring_rejects_unknown_event_type(
    client,
    proctoring_data,
):
    data = proctoring_data

    response = submit_event(
        client,
        data,
        "unknown_event",
    )

    assert response.status_code in (400, 422)


def test_inactive_student_cannot_submit_event(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    data["student"].is_active = False
    db_session.commit()

    response = submit_event(
        client,
        data,
        "tab_switch",
    )

    assert response.status_code == 403


def test_student_cannot_submit_event_for_another_session(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    another_student = User(
        full_name="Another Proctoring Student",
        email="anotherproctorstudent@example.com",
        password_hash="test-password-hash",
        role="student",
        is_active=True,
    )

    db_session.add(another_student)
    db_session.commit()
    db_session.refresh(another_student)

    now = datetime.now(timezone.utc).replace(tzinfo=None)

    another_session = ExamSession(
        exam_id=data["exam"].id,
        student_id=another_student.id,
        started_at=now,
        expires_at=now + timedelta(minutes=30),
        status="in_progress",
        suspicion_score=0,
        selected_question_ids=[],
    )

    db_session.add(another_session)
    db_session.commit()
    db_session.refresh(another_session)

    response = client.post(
        f"/exam-sessions/{another_session.id}/proctoring/events",
        headers=proctoring_headers(data["token"]),
        json={
            "event_type": "tab_switch",
            "description": "Unauthorized event.",
        },
    )

    assert response.status_code == 403


def test_proctoring_is_mandatory_even_when_legacy_exam_setting_is_false(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].proctoring_enabled = False
    db_session.commit()

    response = submit_event(client, data, "tab_switch")
    assert response.status_code == 201



def test_fullscreen_exit_is_recorded_without_suspicion_points(client, db_session, proctoring_data):
    data = proctoring_data
    response = submit_event(client, data, "fullscreen_exit", "Student exited full-screen mode.")
    assert response.status_code == 201
    assert response.json()["event_type"] == "fullscreen_exit"
    assert response.json()["suspicion_points"] == 0
    event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id, event_type="fullscreen_exit",
    ).one()
    assert event.cumulative_suspicion_score == 0

def test_expired_session_rejects_events(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    data["session"].expires_at = (
        datetime.now(timezone.utc).replace(tzinfo=None)
        - timedelta(minutes=1)
    )

    db_session.commit()

    response = submit_event(
        client,
        data,
        "tab_switch",
    )

    assert response.status_code in (400, 403, 409)


def test_submitted_session_rejects_events(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    data["session"].status = "submitted"
    data["session"].submitted_at = (
        datetime.now(timezone.utc).replace(tzinfo=None)
    )

    db_session.commit()

    response = submit_event(
        client,
        data,
        "tab_switch",
    )

    assert response.status_code in (400, 403, 409)


def test_event_history_is_available_to_examiner_or_admin(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data

    submit_event(client, data, "tab_switch")

    admin = User(
        full_name="Proctoring Admin",
        email="proctoradmin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )

    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token

    admin_token = create_access_token({
        "sub": str(admin.id),
    })

    response = client.get(
        f"/exam-sessions/{data['session'].id}/proctoring/summary",
        headers=proctoring_headers(admin_token),
    )

    assert response.status_code == 200


def test_suspicious_movement_session_is_listed_for_human_review(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    submit_event(client, data, "suspicious_movement")

    admin = User(
        full_name="Movement Review Admin",
        email="movementreviewadmin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token

    admin_token = create_access_token({"sub": str(admin.id)})
    response = client.get(
        "/exam-sessions/proctoring/flagged",
        headers=proctoring_headers(admin_token),
    )

    assert response.status_code == 200
    session = next(
        item for item in response.json()["sessions"]
        if item["session_id"] == data["session"].id
    )
    assert session["movement_review"] is True
    assert session["auto_flagged"] is False
    assert session["suspicion_score"] == pytest.approx(2)


def test_student_cannot_access_own_proctoring_history(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    heartbeat_time = datetime.now(timezone.utc).replace(tzinfo=None)
    data["session"].last_heartbeat_at = heartbeat_time
    data["session"].last_heartbeat_signals = {
        "event_counts": {"tab_switch": 2, "gaze_away": 1},
        "total_event_count": 3,
        "tab_switch_count": 2,
        "auto_flagged": False,
    }
    db_session.commit()

    response = client.get(
        f"/exam-sessions/{data['session'].id}/proctoring/summary",
        headers=proctoring_headers(data["token"]),
    )

    # Exam-only credentials cannot authenticate to staff proctoring APIs.
    assert response.status_code in (401, 403)



def test_webcam_snapshot_upload_is_rejected(
    client,
    proctoring_data,
):
    data = proctoring_data

    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/events",
        headers=proctoring_headers(data["token"]),
        json={
            "event_type": "face_not_detected",
            "snapshot_data": "base64-webcam-frame",
        },
    )

    assert response.status_code == 400
    assert "only for multiple-face and gaze-away" in response.json()["detail"]



def test_zero_tab_switch_threshold_disables_auto_flag(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].max_tab_switch_warnings = 0
    db_session.commit()

    submit_response = submit_event(client, data, "tab_switch")
    assert submit_response.status_code in (200, 201)

    admin = User(
        full_name="Zero Threshold Admin",
        email="zero-threshold-admin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token

    token = create_access_token({"sub": str(admin.id)})
    response = client.get(
        f"/exam-sessions/{data['session'].id}/proctoring/summary",
        headers=proctoring_headers(token),
    )

    assert response.status_code == 200
    assert response.json()["auto_flag_threshold"] == 0
    assert response.json()["auto_flagged"] is False


def test_positive_tab_switch_threshold_flags_session(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].max_tab_switch_warnings = 1
    db_session.commit()

    submit_response = submit_event(client, data, "tab_switch")
    assert submit_response.status_code in (200, 201)

    admin = User(
        full_name="Threshold Admin",
        email="threshold-admin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token

    token = create_access_token({"sub": str(admin.id)})
    response = client.get(
        f"/exam-sessions/{data['session'].id}/proctoring/summary",
        headers=proctoring_headers(token),
    )

    assert response.status_code == 200
    assert response.json()["auto_flag_threshold"] == 1
    assert response.json()["auto_flagged"] is True

def test_heartbeat_uses_server_persisted_events_not_client_counters(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].max_tab_switch_warnings = 1
    db_session.commit()

    event_response = submit_event(client, data, "tab_switch")
    assert event_response.status_code in (200, 201)

    websocket_url = (
        f"/exam-sessions/{data['session'].id}/proctoring/heartbeat"
        f"?token={data['token']}"
    )

    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {
                "event_counts": {
                    "tab_switch": 999,
                    "multiple_faces": 999,
                },
                "total_event_count": 1998,
                "tab_switch_count": 999,
                "auto_flagged": True,
            },
        })

        acknowledgement = websocket.receive_json()

    assert acknowledgement["type"] == "heartbeat_ack"
    assert acknowledgement["server_event_counts"] == {
        "tab_switch": 1,
    }
    assert acknowledgement["server_suspicion_score"] == pytest.approx(10)
    assert acknowledgement["server_auto_flagged"] is True
    assert acknowledgement["signals_received"]["tab_switch_count"] == 1
    assert (
        acknowledgement["signals_received"]["client_reported_signals"]
        ["tab_switch_count"]
        == 999
    )

    stored_session = db_session.query(ExamSession).filter_by(
        id=data["session"].id,
    ).one()
    assert stored_session.last_heartbeat_signals["tab_switch_count"] == 1
    assert stored_session.last_heartbeat_signals["auto_flagged"] is True



def test_admin_can_list_flagged_sessions_without_webcam_snapshots(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].max_tab_switch_warnings = 1
    db_session.commit()
    event_response = submit_event(client, data, "tab_switch")
    assert event_response.status_code in (200, 201)

    admin = User(
        full_name="Flagged Review Admin",
        email="flagged-review-admin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token
    token = create_access_token({"sub": str(admin.id)})
    response = client.get(
        "/exam-sessions/proctoring/flagged",
        headers=proctoring_headers(token),
    )

    assert response.status_code == 200
    sessions = response.json()["sessions"]
    assert len(sessions) == 1
    flagged = sessions[0]
    assert flagged["session_id"] == data["session"].id
    assert flagged["auto_flagged"] is True
    assert flagged["webcam_snapshots_available"] is False
    assert "snapshot_data" not in flagged["events"][0]


def test_student_cannot_list_flagged_sessions(
    client,
    proctoring_data,
):
    data = proctoring_data
    from app.auth import create_access_token

    student_token = create_access_token({"sub": str(data["student"].id)})
    response = client.get(
        "/exam-sessions/proctoring/flagged",
        headers=proctoring_headers(student_token),
    )
    assert response.status_code == 403


def test_event_triggered_snapshot_is_stored_and_staff_can_review_it(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    snapshot = "data:image/jpeg;base64,/9j/2Q=="
    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/events",
        headers=proctoring_headers(data["token"]),
        json={
            "event_type": "gaze_away",
            "description": "Candidate gaze moved away from the screen.",
            "gaze_data": {"direction": "left", "confidence": 0.9},
            "snapshot_data": snapshot,
        },
    )
    assert response.status_code == 201
    assert response.json()["snapshot_stored"] is True

    admin = User(
        full_name="Snapshot Review Admin",
        email="snapshot-review-admin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token
    token = create_access_token({"sub": str(admin.id)})
    history = client.get(
        f"/exam-sessions/{data['session'].id}/proctoring/history",
        headers=proctoring_headers(token),
    )
    assert history.status_code == 200
    assert history.json()["webcam_snapshots_available"] is True
    assert history.json()["events"][0]["snapshot_data"] == snapshot

    # The flagged-session list should report snapshot availability without
    # returning the stored base64 image payload.
    flagged = client.get(
        "/exam-sessions/proctoring/flagged",
        headers=proctoring_headers(token),
    )
    assert flagged.status_code == 200
    flagged_session = next(
        item for item in flagged.json()["sessions"]
        if item["session_id"] == data["session"].id
    )
    assert flagged_session["events"][0]["snapshot_available"] is True
    assert "snapshot_data" not in flagged_session["events"][0]


def test_snapshot_is_rejected_for_non_visual_event(
    client,
    proctoring_data,
):
    data = proctoring_data
    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/events",
        headers=proctoring_headers(data["token"]),
        json={
            "event_type": "tab_switch",
            "snapshot_data": "data:image/jpeg;base64,/9j/2Q==",
        },
    )
    assert response.status_code == 400
    assert "only for multiple-face and gaze-away" in response.json()["detail"]


def test_heartbeat_persists_bounded_browser_monitoring_metrics(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    websocket_url = (
        f"/exam-sessions/{data['session'].id}/proctoring/heartbeat"
        f"?token={data['token']}"
    )
    metrics = {
        "monitoring_seconds": 20,
        "face_present_seconds": 18,
        "multiple_face_seconds": 1,
        "face_missing_seconds": 1,
        "gaze_measured_seconds": 16,
        "gaze_on_screen_seconds": 14,
        "gaze_away_seconds": 2,
    }
    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {"monitoring_metrics": metrics},
        })
        acknowledgement = websocket.receive_json()

    assert acknowledgement["type"] == "heartbeat_ack"
    stored = db_session.query(ExamSession).filter_by(id=data["session"].id).one()
    assert stored.last_heartbeat_signals["client_reported_monitoring_metrics"] == metrics


def test_heartbeat_rejects_inconsistent_monitoring_metrics(
    client,
    proctoring_data,
):
    data = proctoring_data
    websocket_url = (
        f"/exam-sessions/{data['session'].id}/proctoring/heartbeat"
        f"?token={data['token']}"
    )
    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {
                "monitoring_metrics": {
                    "monitoring_seconds": 5,
                    "face_present_seconds": 8,
                    "gaze_measured_seconds": 0,
                    "gaze_on_screen_seconds": 0,
                }
            },
        })
        response = websocket.receive_json()
    assert response["type"] == "error"
    assert "monitoring metrics are invalid" in response["message"]


def test_admin_cannot_record_integrity_decisions(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["session"].status = "submitted"
    data["session"].submitted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db_session.commit()

    admin = User(
        full_name="Integrity Decision Admin",
        email="integrity-decision-admin@example.com",
        password_hash="test-password-hash",
        role="admin",
        is_active=True,
    )
    db_session.add(admin)
    db_session.flush()
    data["exam"].created_by = admin.id
    db_session.commit()
    db_session.refresh(admin)

    from app.auth import create_access_token
    token = create_access_token({"sub": str(admin.id)})
    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/integrity-decision",
        headers=proctoring_headers(token),
        json={"decision": "disqualify", "reason": "Multiple people visible in evidence."},
    )
    assert response.status_code == 403
    assert "Examiner" in response.json()["detail"]


def test_disqualification_requires_a_reason(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["session"].status = "submitted"
    data["session"].submitted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db_session.commit()
    examiner = User(
        full_name="Reason Required Examiner",
        email="reason-required-examiner@example.com",
        password_hash="test-password-hash",
        role="examiner",
        is_active=True,
    )
    db_session.add(examiner)
    db_session.flush()
    data["exam"].created_by = examiner.id
    db_session.commit()
    db_session.refresh(examiner)
    from app.auth import create_access_token
    token = create_access_token({"sub": str(examiner.id)})
    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/integrity-decision",
        headers=proctoring_headers(token),
        json={"decision": "disqualify"},
    )
    assert response.status_code == 422


def test_examiner_cannot_decide_integrity_for_another_exam(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["session"].status = "submitted"
    data["session"].submitted_at = datetime.now(timezone.utc).replace(tzinfo=None)
    other_examiner = User(
        full_name="Unrelated Examiner",
        email="unrelated-examiner@example.com",
        password_hash="test-password-hash",
        role="examiner",
        is_active=True,
    )
    db_session.add(other_examiner)
    db_session.commit()
    db_session.refresh(other_examiner)
    from app.auth import create_access_token
    token = create_access_token({"sub": str(other_examiner.id)})
    response = client.post(
        f"/exam-sessions/{data['session'].id}/proctoring/integrity-decision",
        headers=proctoring_headers(token),
        json={"decision": "pass"},
    )
    assert response.status_code == 403


def test_websocket_disconnect_pauses_and_reconnect_resumes_exam_clock(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    session = data["session"]
    original_expiry = session.expires_at

    question = Question(
        question_text="Explain a test concept.",
        question_type="short_answer",
        created_by=data["student"].id,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    question_id = question.id
    db_session.add(ExamQuestion(
        exam_id=session.exam_id,
        question_id=question.id,
        question_order=0,
        question_time_limit_seconds=90,
    ))
    session.selected_question_ids = [question.id]
    session.current_question_index = 0
    answer = Answer(
        session_id=session.id,
        question_id=question.id,
        answer_text="Saved answer",
        question_started_at=datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=10),
        question_elapsed_seconds=0,
    )
    db_session.add(answer)
    db_session.commit()
    websocket_url = (
        f"/exam-sessions/{session.id}/proctoring/heartbeat"
        f"?token={data['token']}"
    )

    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {
                "event_counts": {},
                "total_event_count": 0,
                "tab_switch_count": 0,
                "auto_flagged": False,
                "monitoring_metrics": {},
            },
        })
        assert websocket.receive_json()["type"] == "heartbeat_ack"

    saved_session = db_session.query(ExamSession).filter(
        ExamSession.id == session.id,
    ).first()
    assert saved_session.is_paused is True
    assert saved_session.paused_at is not None
    disconnect_event = db_session.query(ProctorEvent).filter_by(
        session_id=session.id,
        event_type="network_disconnect",
    ).first()
    assert disconnect_event is not None

    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {
                "event_counts": {},
                "total_event_count": 0,
                "tab_switch_count": 0,
                "auto_flagged": False,
                "monitoring_metrics": {},
            },
        })
        acknowledgement = websocket.receive_json()
        assert acknowledgement["type"] == "heartbeat_ack"
        resumed_session = db_session.query(ExamSession).filter(
            ExamSession.id == session.id,
        ).first()
        assert resumed_session.is_paused is False
        assert resumed_session.paused_at is None
        assert resumed_session.expires_at >= original_expiry
        answer = db_session.query(Answer).filter(
            Answer.session_id == session.id,
            Answer.question_id == question_id,
        ).one()
        assert answer.question_started_at is not None
        assert answer.question_elapsed_seconds >= 10



def test_backend_outage_reconciles_heartbeat_lease_and_pause_history(
    db_session,
    proctoring_data,
    monkeypatch,
):
    session = proctoring_data["session"]
    recovery_time = datetime.now(timezone.utc).replace(tzinfo=None)
    session.last_heartbeat_at = recovery_time - timedelta(seconds=90)
    session.expires_at = recovery_time + timedelta(minutes=10)
    original_expiry = session.expires_at
    db_session.commit()

    monkeypatch.setattr(
        "app.routers.proctoring.get_current_utc_time",
        lambda: recovery_time,
    )

    reconcile_network_lease_on_connect(session, db_session)
    db_session.refresh(session)

    assert session.is_paused is False
    assert session.expires_at == original_expiry + timedelta(seconds=60)
    disconnect_event = db_session.query(ProctorEvent).filter_by(
        session_id=session.id,
        event_type="network_disconnect",
    ).one()
    reconnect_event = db_session.query(ProctorEvent).filter_by(
        session_id=session.id,
        event_type="network_reconnected",
    ).one()
    assert disconnect_event.created_at == recovery_time - timedelta(seconds=60)
    assert reconnect_event.created_at == recovery_time
    assert session.last_heartbeat_signals["pause_detection_method"] == "heartbeat_lease_timeout"


def test_proctoring_heartbeat_supports_exam_without_overall_timer(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["session"].expires_at = None
    db_session.commit()
    websocket_url = (
        f"/exam-sessions/{data['session'].id}/proctoring/heartbeat"
        f"?token={data['token']}"
    )

    with client.websocket_connect(websocket_url) as websocket:
        websocket.send_json({
            "type": "heartbeat",
            "signals": {
                "event_counts": {},
                "total_event_count": 0,
                "tab_switch_count": 0,
                "auto_flagged": False,
                "monitoring_metrics": {},
            },
        })
        acknowledgement = websocket.receive_json()
        assert acknowledgement["type"] == "heartbeat_ack"
        assert acknowledgement["remaining_seconds"] is None




def test_pause_report_pairs_manual_pause_and_resume():
    started = datetime(2026, 12, 4, 10, 0, 0)
    resumed = started + timedelta(minutes=3, seconds=20)
    session = SimpleNamespace(
        status="in_progress", is_paused=False, paused_at=None,
        last_heartbeat_signals=None,
    )
    events = [
        SimpleNamespace(event_type="manual_pause", created_at=started, id=1),
        SimpleNamespace(event_type="manual_resume", created_at=resumed, id=2),
    ]
    report = build_pause_report(session, events, now=resumed + timedelta(seconds=10))
    assert report["pause_count"] == 1
    assert report["total_paused_seconds"] == 200
    assert report["is_currently_paused"] is False
    assert report["history"][0]["reason"] == "manual"
    assert report["history"][0]["status"] == "resumed"


def test_pause_report_includes_an_active_network_pause():
    paused_at = datetime(2026, 12, 4, 10, 0, 0)
    session = SimpleNamespace(
        status="in_progress", is_paused=True, paused_at=paused_at,
        last_heartbeat_signals={"pause_reason": "network_disconnect"},
    )
    events = [
        SimpleNamespace(event_type="network_disconnect", created_at=paused_at, id=3),
    ]
    report = build_pause_report(session, events, now=paused_at + timedelta(seconds=75))
    assert report["pause_count"] == 1
    assert report["total_paused_seconds"] == 75
    assert report["is_currently_paused"] is True
    assert report["current_pause_reason"] == "network"
    assert report["history"][0]["status"] == "paused"


def test_configured_activity_limit_blocks_and_pauses_question_timed_session(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].suspicious_activity_limits = {"tab_switch": 2}
    # Question-timed examinations may have no overall expires_at deadline.
    data["session"].expires_at = None
    db_session.commit()

    first = submit_event(client, data, "tab_switch", "First tab switch.")
    assert first.status_code == 201
    assert first.json()["activity_count"] == 1
    assert first.json()["activity_limit"] == 2
    assert first.json()["blocked"] is False

    second = submit_event(client, data, "tab_switch", "Second tab switch.")
    assert second.status_code == 201
    payload = second.json()
    assert payload["activity_count"] == 2
    assert payload["activity_limit"] == 2
    assert payload["blocked"] is True
    assert payload["block_request_id"] is not None

    db_session.refresh(data["session"])
    assert data["session"].is_paused is True
    assert data["session"].paused_at is not None

    block = db_session.query(ExamBlockRequest).filter_by(
        exam_id=data["exam"].id,
        student_id=data["student"].id,
        status="pending",
    ).one()
    assert block.activity_type == "tab_switch"
    assert block.triggering_event_id is not None

    block_pause_event = db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id,
        event_type="suspicious_activity_block",
    ).one()
    assert "tab switch" in block_pause_event.description.lower()


def test_zero_activity_limit_does_not_automatically_block(
    client,
    db_session,
    proctoring_data,
):
    data = proctoring_data
    data["exam"].suspicious_activity_limits = {"tab_switch": 0}
    db_session.commit()

    response = submit_event(client, data, "tab_switch")
    assert response.status_code == 201
    assert response.json()["blocked"] is False
    assert response.json()["activity_limit"] == 0
    assert db_session.query(ExamBlockRequest).count() == 0


def test_disabled_suspicious_activity_is_ignored_without_scoring_or_blocking(
    client, db_session, proctoring_data,
):
    data = proctoring_data
    data["exam"].suspicious_activity_limits = {"tab_switch": 1}
    data["exam"].suspicious_activity_enabled = {"tab_switch": False}
    db_session.commit()

    response = submit_event(client, data, "tab_switch", "Disabled tab switch check.")

    assert response.status_code == 201
    assert response.json()["ignored"] is True
    assert response.json()["recorded"] is False
    assert response.json()["blocked"] is False
    assert data["session"].suspicion_score == 0
    assert db_session.query(ProctorEvent).filter_by(
        session_id=data["session"].id, event_type="tab_switch",
    ).count() == 0
    assert db_session.query(ExamBlockRequest).count() == 0


def test_unblock_resets_configured_activity_counter_to_zero(
    client, db_session, proctoring_data,
):
    data = proctoring_data
    data["exam"].suspicious_activity_limits = {"tab_switch": 2}
    reset_at = datetime.utcnow() - timedelta(seconds=1)
    data["session"].last_heartbeat_signals = {
        "suspicious_activity_reset_at": reset_at.isoformat(),
    }
    db_session.add_all([
        ProctorEvent(
            session_id=data["session"].id,
            event_type="tab_switch",
            description="Before examiner unblock",
            created_at=reset_at - timedelta(seconds=2),
        ),
        ProctorEvent(
            session_id=data["session"].id,
            event_type="tab_switch",
            description="Before examiner unblock",
            created_at=reset_at - timedelta(seconds=1),
        ),
    ])
    db_session.commit()

    response = submit_event(client, data, "tab_switch", "First event after unblock.")

    assert response.status_code == 201
    assert response.json()["activity_count"] == 1
    assert response.json()["blocked"] is False


def test_fourth_suspicious_activity_block_after_three_unblocks_is_permanent(
    client, db_session, proctoring_data,
):
    data = proctoring_data
    data["exam"].suspicious_activity_limits = {"tab_switch": 1}
    reset_at = datetime.utcnow() - timedelta(seconds=1)
    data["session"].last_heartbeat_signals = {
        "suspicious_activity_reset_at": reset_at.isoformat(),
    }
    db_session.add_all([
        ExamBlockRequest(
            exam_id=data["exam"].id,
            student_id=data["student"].id,
            session_id=data["session"].id,
            activity_type="tab_switch",
            reason="First block was reviewed and access was granted.",
            status="access_given",
            created_at=reset_at - timedelta(minutes=2),
        ),
        ExamBlockRequest(
            exam_id=data["exam"].id,
            student_id=data["student"].id,
            session_id=data["session"].id,
            activity_type="tab_switch",
            reason="Second block was reviewed and access was granted.",
            status="access_given",
            created_at=reset_at - timedelta(minutes=2),
        ),
        ExamBlockRequest(
            exam_id=data["exam"].id,
            student_id=data["student"].id,
            session_id=data["session"].id,
            activity_type="tab_switch",
            reason="Third block was reviewed and access was granted.",
            status="access_given",
            created_at=reset_at - timedelta(minutes=1),
        ),
    ])
    db_session.commit()

    response = submit_event(client, data, "tab_switch", "Fourth block event after three successful unblocks.")

    assert response.status_code == 201
    payload = response.json()
    assert payload["activity_count"] == 1
    assert payload["blocked"] is True
    block = db_session.query(ExamBlockRequest).filter_by(
        exam_id=data["exam"].id,
        student_id=data["student"].id,
        status="permanently_blocked",
    ).one()
    assert block.event_details["block_number"] == 4
    assert block.event_details["permanently_blocked"] is True
