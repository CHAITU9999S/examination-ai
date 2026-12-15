from datetime import datetime, timedelta

from app.auth import create_access_token
from app.models import (
    Exam,
    ExamAssignment,
    ExamBlockRequest,
    ExamQuestion,
    ExamSession,
    QuestionBank,
    User,
)


def _create_user(db, role, email):
    user = User(
        full_name=f"Test {role.title()}",
        email=email,
        password_hash="test-password-hash",
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _headers(user):
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def _create_blocked_attempt(db, examiner, student, now):
    exam = Exam(
        title="Blocked attempt recovery test",
        subject="Science",
        duration_minutes=45,
        total_questions=1,
        randomize_questions=False,
        start_time=now - timedelta(hours=3),
        end_time=now - timedelta(minutes=10),
        published_at=now - timedelta(hours=3),
        created_by=examiner.id,
    )
    question = QuestionBank(
        question_text="What is gravity?",
        question_type="MCQ",
        difficulty="easy",
        marks=5,
        created_by=examiner.id,
    )
    db.add_all([exam, question])
    db.flush()
    db.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=1,
        ),
        ExamAssignment(
            exam_id=exam.id,
            student_id=student.id,
            assigned_by=examiner.id,
            is_active=True,
        ),
    ])
    db.flush()
    session = ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        started_at=now - timedelta(hours=1),
        expires_at=now + timedelta(minutes=20),
        status="expired",
        is_paused=True,
        paused_at=now - timedelta(minutes=20),
        last_heartbeat_signals={
            "pause_reason": "suspicious_activity_block",
            "block_request_pending": True,
        },
        selected_question_ids=[question.id],
        visited_question_ids=[],
    )
    db.add(session)
    db.flush()
    block = ExamBlockRequest(
        exam_id=exam.id,
        student_id=student.id,
        session_id=session.id,
        activity_type="tab_switch",
        reason="The configured tab-switch limit was reached.",
        event_details={"count": 3, "limit": 3},
        status="pending",
        created_at=now - timedelta(minutes=20),
    )
    db.add(block)
    db.commit()
    db.refresh(exam)
    db.refresh(session)
    db.refresh(block)
    return exam, session, block


def test_blocked_unsubmitted_attempt_stays_in_available_examinations(client, db_session):
    now = datetime.utcnow()
    examiner = _create_user(db_session, "examiner", "blocked_overview_examiner@test.com")
    student = _create_user(db_session, "student", "blocked_overview_student@test.com")
    exam, session, _ = _create_blocked_attempt(db_session, examiner, student, now)

    response = client.get(
        "/exams/student-overview",
        headers=_headers(student),
    )

    assert response.status_code == 200
    item = next(
        row for row in response.json()["examinations"]
        if row["id"] == exam.id
    )
    assert session.submitted_at is None
    assert item["session_status"] == "expired"
    assert item["category"] == "available"
    assert item["can_start"] is False


def test_examiner_can_unblock_and_student_can_resume_after_schedule_end(client, db_session):
    now = datetime.utcnow()
    examiner = _create_user(db_session, "examiner", "blocked_resume_examiner@test.com")
    student = _create_user(db_session, "student", "blocked_resume_student@test.com")
    exam, session, block = _create_blocked_attempt(db_session, examiner, student, now)

    decision = client.post(
        f"/unblock-requests/{block.id}/decision",
        headers=_headers(examiner),
        json={"decision": "grant", "reason": "Reviewed the evidence and approved access."},
    )

    assert decision.status_code == 200
    db_session.refresh(session)
    assert session.status == "in_progress"
    assert session.is_paused is True
    assert session.submitted_at is None

    start = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers=_headers(student),
    )
    assert start.status_code == 200
    credentials = start.json()
    assert credentials["session_id"] == session.id
    assert credentials["access_token"]

    resume = client.post(
        f"/exam-sessions/resume/{session.id}",
        headers={"Authorization": f"Bearer {credentials['access_token']}"},
    )

    assert resume.status_code == 200
    assert resume.json()["is_paused"] is False
    db_session.refresh(session)
    assert session.status == "in_progress"
    assert session.is_paused is False
    assert session.submitted_at is None
