
import io
from datetime import datetime, timedelta, timezone

from PIL import Image
import app.routers.exam_sessions as exam_sessions_router

from app.auth import (
    create_access_token,
    create_exam_access_token,
    verify_token,
)
from app.services.session_service import generate_session_question_ids, get_or_create_session_question_ids
from app.models import (
    User,
    Exam,
    ExamSession,
    ExamAssignment,
    ExamQuestion,
    QuestionBank,
    Option,
    ExamBlockRequest,
)


def create_student(
    db,
    email="student@test.com",
    role="student",
    active=True,
):
    student = User(
        full_name="Test Student",
        email=email,
        password_hash="test-hash",
        role=role,
        is_active=active,
    )

    db.add(student)
    db.commit()
    db.refresh(student)

    return student


def create_exam(db, title="Security Test Exam"):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title=title,
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=False,
        start_time=now - timedelta(minutes=1),
        end_time=now + timedelta(hours=2),
        published_at=now - timedelta(minutes=1),
        created_by=None,
    )

    db.add(exam)
    db.commit()
    db.refresh(exam)

    return exam


def create_active_session(
    db,
    exam,
    student,
    selected_question_ids=None,
):
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    if student.role == "student":
        assignment = db.query(ExamAssignment).filter(
            ExamAssignment.exam_id == exam.id,
            ExamAssignment.student_id == student.id,
        ).first()
        if assignment is None:
            db.add(ExamAssignment(
                exam_id=exam.id,
                student_id=student.id,
                assigned_by=student.id,
                is_active=True,
            ))
            db.commit()

    session = ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        started_at=now,
        expires_at=now + timedelta(
            minutes=exam.duration_minutes
        ),
        status="in_progress",
        selected_question_ids=selected_question_ids,
    )

    db.add(session)
    db.commit()
    db.refresh(session)

    return session


def create_exam_token(exam, student, session):
    return create_exam_access_token(
        exam_id=exam.id,
        student_id=student.id,
        session_id=session.id,
        expires_at=session.expires_at,
    )


def test_normal_access_token_rejected_for_exam_paper(
    client,
    db_session,
):
    student = create_student(db_session)
    exam = create_exam(db_session)

    create_active_session(
        db_session,
        exam,
        student,
    )

    token = create_access_token({
        "sub": str(student.id)
    })

    response = client.get(
        f"/exam-sessions/paper/{exam.id}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 401


def test_exam_token_rejected_for_wrong_exam(
    client,
    db_session,
):
    student = create_student(db_session)
    exam = create_exam(db_session)

    session = create_active_session(
        db_session,
        exam,
        student,
    )

    token = create_exam_token(
        exam,
        student,
        session,
    )

    response = client.get(
        f"/exam-sessions/paper/{exam.id + 1}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 403


def test_inactive_student_cannot_access_exam(
    client,
    db_session,
):
    student = create_student(
        db_session,
        active=False,
    )

    exam = create_exam(db_session)

    session = create_active_session(
        db_session,
        exam,
        student,
    )

    token = create_exam_token(
        exam,
        student,
        session,
    )

    response = client.get(
        f"/exam-sessions/paper/{exam.id}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 403


def test_non_student_cannot_access_exam(
    client,
    db_session,
):
    examiner = create_student(
        db_session,
        email="examiner@test.com",
        role="examiner",
    )

    exam = create_exam(db_session)

    session = create_active_session(
        db_session,
        exam,
        examiner,
    )

    token = create_exam_token(
        exam,
        examiner,
        session,
    )

    response = client.get(
        f"/exam-sessions/paper/{exam.id}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 403


def test_exam_access_requires_existing_session(
    client,
    db_session,
):
    student = create_student(db_session)
    exam = create_exam(db_session)

    token = create_exam_access_token(
        exam_id=exam.id,
        student_id=student.id,
        session_id=999999,
        expires_at=(
            datetime.now(timezone.utc)
            + timedelta(minutes=30)
        ),
    )

    response = client.get(
        f"/exam-sessions/paper/{exam.id}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 403


def test_valid_student_can_access_assigned_exam_paper(
    client,
    db_session,
):
    student = create_student(db_session)
    exam = create_exam(db_session)

    question = QuestionBank(
        question_text="What is the capital of India?",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=2,
        negative_marks=0.5,
    )

    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)

    # Assign the question to the examination.
    exam_question = ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    )

    db_session.add(exam_question)
    db_session.commit()

    option = Option(
        question_id=question.id,
        option_text="New Delhi",
        is_correct=True,
    )

    db_session.add(option)
    db_session.commit()

    # Save the selected question IDs in the session.
    session = create_active_session(
        db_session,
        exam,
        student,
        selected_question_ids=[question.id],
    )

    token = create_exam_token(
        exam,
        student,
        session,
    )

    response = client.get(
        f"/exam-sessions/paper/{exam.id}",
        headers={
            "Authorization": f"Bearer {token}"
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["exam_id"] == exam.id
    assert data["exam_title"] == exam.title
    assert data["duration_minutes"] == exam.duration_minutes
    assert data["session_id"] == session.id
    assert data["total_questions"] == 1

    assert len(data["questions"]) == 1

    returned_question = data["questions"][0]

    assert returned_question["id"] == question.id
    assert returned_question["question_id"] == question.id

    assert (
        returned_question["question_text"]
        == "What is the capital of India?"
    )

    assert len(returned_question["options"]) == 1

    returned_option = returned_question["options"][0]

    assert returned_option["option_text"] == "New Delhi"

    # Correct answers must never be exposed to students.
    assert "is_correct" not in returned_option
    


def test_saved_question_selection_uses_filtered_pool_when_total_is_unset(
    db_session,
):
    student = create_student(
        db_session,
        email="filtered-paper-student@test.com",
    )

    exam = Exam(
        title="Filtered Question Pool",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=None,
        randomize_questions=False,
        selection_rules={"difficulty": "easy"},
        created_by=None,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    easy_questions = [
        QuestionBank(
            question_text=f"Easy question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(1, 3)
    ]
    hard_question = QuestionBank(
        question_text="Hard question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="hard",
        marks=1,
        negative_marks=0,
    )
    db_session.add_all([*easy_questions, hard_question])
    db_session.commit()

    for question in [*easy_questions, hard_question]:
        db_session.add(
            ExamQuestion(
                exam_id=exam.id,
                question_id=question.id,
            )
        )
    db_session.commit()

    session = ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        started_at=datetime.now(timezone.utc).replace(tzinfo=None),
        expires_at=(
            datetime.now(timezone.utc).replace(tzinfo=None)
            + timedelta(minutes=30)
        ),
        status="in_progress",
        selected_question_ids=None,
    )
    db_session.add(session)
    db_session.commit()
    db_session.refresh(session)

    selected_ids = get_or_create_session_question_ids(
        session,
        exam,
        db_session,
    )

    assert len(selected_ids) == 2
    assert set(selected_ids) == {
        question.id for question in easy_questions
    }

def test_student_starts_exam_using_exam_id_path(
    client,
    db_session,
):
    student = create_student(
        db_session,
        email="start-exam-contract@test.com",
    )
    exam = create_exam(db_session, title="Start Contract Exam")
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()
    question = QuestionBank(
        question_text="A sample question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
        negative_marks=0,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add(
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=1,
        )
    )
    db_session.commit()

    access_token = create_access_token({"sub": str(student.id)})
    response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["exam_id"] == exam.id
    assert data["session_id"] > 0
    assert data["access_token"]
    assert data["token_type"] == "bearer"
    assert data["total_questions"] == 1
    assert data["prestart_stage"] == "face_capture"
    assert data["started_at"] is None
    assert data["expires_at"] is None
    session = db_session.query(ExamSession).filter_by(id=data["session_id"]).one()
    assert session.status == "not_started"
    assert session.expires_at is None

def test_face_capture_requires_summary_minute_and_starts_timer_only_on_start(
    client, db_session, monkeypatch
):
    student = create_student(db_session, email="face-capture-flow@test.com")
    exam = create_exam(db_session, title="Face Capture Flow")
    question = QuestionBank(
        question_text="Entry flow question", question_type="MCQ",
        subject="General Knowledge", difficulty="easy", marks=2, negative_marks=0,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=student.id, is_active=True),
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
    ])
    db_session.commit()

    login_token = create_access_token({"sub": str(student.id)})
    start = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {login_token}"},
    )
    assert start.status_code == 200
    started = start.json()
    exam_headers = {"Authorization": f"Bearer {started['access_token']}"}

    image_buffer = io.BytesIO()
    Image.new("RGB", (80, 80), color="white").save(image_buffer, format="JPEG")
    capture = client.post(
        f"/exam-sessions/face-capture/{started['session_id']}",
        headers={**exam_headers, "Content-Type": "image/jpeg"},
        content=image_buffer.getvalue(),
    )
    assert capture.status_code == 200
    assert capture.json()["stage"] == "summary"

    # A retry after a lost browser response must not reject an already-saved photo.
    repeated_capture = client.post(
        f"/exam-sessions/face-capture/{started['session_id']}",
        headers={**exam_headers, "Content-Type": "image/jpeg"},
        content=image_buffer.getvalue(),
    )
    assert repeated_capture.status_code == 200
    assert repeated_capture.json()["face_captured"] is True
    assert repeated_capture.json()["stage"] == "summary"

    session = db_session.query(ExamSession).filter_by(id=started["session_id"]).one()
    assert session.face_capture_data
    assert session.started_at is None
    assert session.expires_at is None

    paper = client.get(
        f"/exam-sessions/paper/session/{session.id}", headers=exam_headers,
    )
    assert paper.status_code == 200
    assert paper.json()["questions"] == []
    assert paper.json()["exam_summary"]["total_questions"] == 1

    answer_before_start = client.post(
        f"/answers/{session.id}/answers/{question.id}",
        headers=exam_headers,
        json={"answer_text": "Must remain locked until the exam starts."},
    )
    assert answer_before_start.status_code == 409

    summary_start = session.summary_started_at
    monkeypatch.setattr(
        exam_sessions_router, "get_current_utc_time",
        lambda: summary_start + timedelta(seconds=59),
    )
    too_early = client.post(
        f"/exam-sessions/summary/continue/{session.id}", headers=exam_headers,
    )
    assert too_early.status_code == 409

    monkeypatch.setattr(
        exam_sessions_router, "get_current_utc_time",
        lambda: summary_start + timedelta(seconds=60),
    )
    continue_response = client.post(
        f"/exam-sessions/summary/continue/{session.id}", headers=exam_headers,
    )
    assert continue_response.status_code == 200
    assert continue_response.json()["start_window_seconds_remaining"] == 17

    start_time = summary_start + timedelta(seconds=75)
    monkeypatch.setattr(exam_sessions_router, "get_current_utc_time", lambda: start_time)
    confirm = client.post(
        f"/exam-sessions/confirm-start/{session.id}", headers=exam_headers,
    )
    assert confirm.status_code == 200
    db_session.refresh(session)
    assert session.status == "in_progress"
    assert session.started_at == start_time
    assert session.expires_at == start_time + timedelta(minutes=exam.duration_minutes)


def test_prestart_auto_starts_after_seventeen_second_window(
    client, db_session, monkeypatch
):
    student = create_student(db_session, email="auto-prestart-flow@test.com")
    exam = create_exam(db_session, title="Automatic Start Flow")
    question = QuestionBank(
        question_text="Automatic entry question", question_type="MCQ",
        subject="General Knowledge", difficulty="easy", marks=1, negative_marks=0,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=student.id, is_active=True),
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
    ])
    db_session.commit()
    start = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {create_access_token({'sub': str(student.id)})}"},
    )
    assert start.status_code == 200
    session_id = start.json()["session_id"]
    token = start.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    image_buffer = io.BytesIO()
    Image.new("RGB", (80, 80), color="white").save(image_buffer, format="JPEG")
    capture = client.post(
        f"/exam-sessions/face-capture/{session_id}",
        headers={**headers, "Content-Type": "image/jpeg"}, content=image_buffer.getvalue(),
    )
    assert capture.status_code == 200
    session = db_session.query(ExamSession).filter_by(id=session_id).one()
    summary_start = session.summary_started_at

    monkeypatch.setattr(exam_sessions_router, "get_current_utc_time", lambda: summary_start + timedelta(seconds=120))
    waiting = client.get(f"/exam-sessions/prestart/{session_id}", headers=headers)
    assert waiting.status_code == 200
    assert waiting.json()["stage"] == "start_window"
    assert waiting.json()["start_window_seconds_remaining"] == 17

    monkeypatch.setattr(exam_sessions_router, "get_current_utc_time", lambda: summary_start + timedelta(seconds=137))
    automatic_start = client.get(f"/exam-sessions/prestart/{session_id}", headers=headers)
    assert automatic_start.status_code == 200
    assert automatic_start.json()["status"] == "in_progress"
    db_session.refresh(session)
    assert session.started_at == summary_start + timedelta(seconds=137)
    assert session.expires_at == session.started_at + timedelta(minutes=exam.duration_minutes)


def test_question_progress_persists_visited_question_ids(client, db_session):
    student = create_student(db_session, email="visited-progress@test.com")
    exam = create_exam(db_session, title="Visited Progress Exam")
    session = create_active_session(db_session, exam, student, selected_question_ids=[101, 202, 303])
    token = create_exam_token(exam, student, session)

    response = client.put(
        f"/exam-sessions/progress/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_question_index": 1},
    )
    assert response.status_code == 200
    assert response.json()["visited_question_ids"] == [202]

    response = client.put(
        f"/exam-sessions/progress/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"current_question_index": 2},
    )
    assert response.status_code == 200
    assert response.json()["visited_question_ids"] == [202, 303]

def test_exam_access_tokens_are_short_lived_and_refresh_tokens_rotate(
    client,
    db_session,
):
    student = create_student(
        db_session,
        email="rotating-token-student@test.com",
    )
    exam = create_exam(
        db_session,
        title="Rotating Token Exam",
    )
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()
    question = QuestionBank(
        question_text="A token refresh question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
        negative_marks=0,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add(
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=1,
        )
    )
    db_session.commit()

    login_token = create_access_token({"sub": str(student.id)})
    start_response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {login_token}"},
    )

    assert start_response.status_code == 200
    started = start_response.json()
    assert started["refresh_token"]

    session = db_session.query(ExamSession).filter_by(
        id=started["session_id"],
    ).one()
    assert session.exam_token_refresh_hash
    assert session.exam_token_refresh_hash != started["refresh_token"]

    first_claims = verify_token(
        started["access_token"],
        expected_token_type="exam",
    )
    assert first_claims is not None
    assert first_claims["exp"] <= first_claims["iat"] + 600

    refresh_url = f"/exam-sessions/refresh/{started['session_id']}"
    refresh_response = client.post(
        refresh_url,
        json={"refresh_token": started["refresh_token"]},
    )

    assert refresh_response.status_code == 200
    refreshed = refresh_response.json()
    assert refreshed["access_token"] != started["access_token"]
    assert refreshed["refresh_token"] != started["refresh_token"]

    replay_response = client.post(
        refresh_url,
        json={"refresh_token": started["refresh_token"]},
    )
    assert replay_response.status_code == 401

    second_refresh_response = client.post(
        refresh_url,
        json={"refresh_token": refreshed["refresh_token"]},
    )
    assert second_refresh_response.status_code == 200

def test_exam_refresh_rejects_inactive_student(
    client,
    db_session,
):
    student = create_student(
        db_session,
        email="inactive-refresh-student@test.com",
    )
    exam = create_exam(
        db_session,
        title="Inactive Refresh Exam",
    )
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()
    question = QuestionBank(
        question_text="A refresh authorization question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
        negative_marks=0,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add(
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=1,
        )
    )
    db_session.commit()

    login_token = create_access_token({"sub": str(student.id)})
    start_response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {login_token}"},
    )
    assert start_response.status_code == 200
    started = start_response.json()

    student.is_active = False
    db_session.commit()

    refresh_response = client.post(
        f"/exam-sessions/refresh/{started['session_id']}",
        json={"refresh_token": started["refresh_token"]},
    )
    assert refresh_response.status_code == 403



def test_student_cannot_start_exam_before_opening_time(client, db_session):
    student = create_student(db_session, email="early-start@test.com")
    exam = create_exam(db_session, title="Not Open Yet")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam.start_time = now + timedelta(hours=1)
    exam.end_time = now + timedelta(hours=2)
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()

    response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {create_access_token(str(student.id))}"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Exam has not started yet."


def test_student_cannot_start_exam_after_closing_time(client, db_session):
    student = create_student(db_session, email="late-start@test.com")
    exam = create_exam(db_session, title="Already Closed")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam.start_time = now - timedelta(hours=2)
    exam.end_time = now - timedelta(hours=1)
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=student.id,
        is_active=True,
    ))
    db_session.commit()

    response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {create_access_token(str(student.id))}"},
    )
    assert response.status_code == 400
    assert response.json()["detail"] == "Exam schedule has ended."


def test_student_can_pause_and_resume_exam_session(client, db_session):
    student = create_student(db_session, email="pause-resume@test.com")
    exam = create_exam(db_session, title="Pause and Resume")
    session = create_active_session(db_session, exam, student)
    token = create_exam_token(exam, student, session)
    original_expiry = session.expires_at

    pause_response = client.post(
        f"/exam-sessions/pause/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert pause_response.status_code == 200
    assert pause_response.json()["is_paused"] is True
    db_session.refresh(session)
    assert session.is_paused is True
    assert session.expires_at == original_expiry
    paused_at = session.paused_at
    assert paused_at is not None

    resume_response = client.post(
        f"/exam-sessions/resume/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resume_response.status_code == 200
    assert resume_response.json()["is_paused"] is False
    db_session.refresh(session)
    assert session.is_paused is False
    assert session.paused_at is None
    assert session.expires_at >= original_expiry
    assert session.expires_at >= paused_at


def test_examiner_unblock_preserves_remaining_time_and_refreshes_pause_anchor(client, db_session):
    examiner = create_student(db_session, email="unblock-examiner@test.com", role="examiner")
    student = create_student(db_session, email="unblock-student@test.com")
    exam = create_exam(db_session, title="Blocked Exam Recovery")
    exam.created_by = examiner.id
    db_session.commit()
    session = create_active_session(db_session, exam, student)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    original_expiry = now + timedelta(minutes=15)
    session.expires_at = original_expiry
    session.is_paused = True
    session.paused_at = now - timedelta(minutes=20)
    session.last_heartbeat_signals = {"pause_reason": "suspicious_activity_block"}
    request = ExamBlockRequest(
        exam_id=exam.id,
        student_id=student.id,
        session_id=session.id,
        activity_type="tab_switching",
        reason="Suspicious activity limit reached.",
        status="pending",
        created_at=now - timedelta(minutes=20),
    )
    db_session.add(request)
    db_session.commit()
    db_session.refresh(request)

    response = client.post(
        f"/unblock-requests/{request.id}/decision",
        headers={"Authorization": f"Bearer {create_access_token(str(examiner.id))}"},
        json={"decision": "grant", "reason": "Reviewed and approved."},
    )

    assert response.status_code == 200
    db_session.refresh(session)
    assert session.is_paused is True
    assert session.paused_at is not None
    assert abs((session.paused_at - now).total_seconds()) < 5
    assert session.expires_at >= original_expiry + timedelta(minutes=19, seconds=50)
    assert session.last_heartbeat_signals["pause_reason"] == "suspicious_activity_block"


def test_expired_exam_session_is_submitted_automatically(client, db_session):
    student = create_student(db_session, email="auto-submit@test.com")
    exam = create_exam(db_session, title="Auto Submit")
    session = create_active_session(db_session, exam, student)
    token = create_exam_token(exam, student, session)
    session.expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=1)
    db_session.commit()

    response = client.post(
        f"/exam-sessions/submit/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    db_session.refresh(session)
    assert session.status == "submitted"
    assert session.submitted_at is not None


def test_students_get_different_question_sets_when_pool_allows_it(db_session):
    exam = Exam(
        title="Distinct Student Papers",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=None,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    questions = [
        QuestionBank(
            question_text=f"Distinct paper question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(3)
    ]
    db_session.add_all(questions)
    db_session.commit()
    for order, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=order,
        ))
    db_session.commit()

    first_student = create_student(db_session, email="paper-one@test.com")
    second_student = create_student(db_session, email="paper-two@test.com")
    first_session = create_active_session(db_session, exam, first_student)
    first_paper = get_or_create_session_question_ids(first_session, exam, db_session)
    second_session = create_active_session(db_session, exam, second_student)
    second_paper = get_or_create_session_question_ids(second_session, exam, db_session)

    assert len(first_paper) == 2
    assert len(second_paper) == 2
    assert set(first_paper) != set(second_paper)


def test_student_can_load_exam_paper_using_session_id_without_browser_exam_id(
    client,
    db_session,
):
    student = create_student(db_session, email="paper-session-route@test.com")
    creator = create_student(
        db_session, email="paper-session-creator@test.com", role="examiner"
    )
    exam = create_exam(db_session, title="Session ID Paper Route")
    exam.created_by = creator.id
    db_session.add(exam)
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=creator.id,
        is_active=True,
    ))
    db_session.commit()
    question = QuestionBank(
        question_text="Which planet is known as the Red Planet?",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=2,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=1,
        ),
        Option(
            question_id=question.id,
            option_text="Mars",
            is_correct=True,
        ),
        Option(
            question_id=question.id,
            option_text="Venus",
            is_correct=False,
        ),
    ])
    db_session.commit()

    session = create_active_session(
        db_session,
        exam,
        student,
        selected_question_ids=[question.id],
    )
    token = create_exam_token(exam, student, session)

    response = client.get(
        f"/exam-sessions/paper/session/{session.id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    paper = response.json()
    assert paper["session_id"] == session.id
    assert paper["exam_id"] == exam.id
    assert paper["exam_title"] == exam.title
    assert paper["creator_name"] == creator.full_name
    assert paper["assigned_by_name"] == creator.full_name
    assert len(paper["questions"]) == 1
    assert paper["questions"][0]["id"] == question.id
    assert {option["option_text"] for option in paper["questions"][0]["options"]} == {"Mars", "Venus"}


def test_student_cannot_load_another_session_paper_by_session_id(
    client,
    db_session,
):
    student = create_student(db_session, email="paper-session-owner@test.com")
    other_student = create_student(db_session, email="paper-session-other@test.com")
    exam = create_exam(db_session, title="Session Ownership Check")
    question = QuestionBank(
        question_text="Session ownership question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
    )
    db_session.add(question)
    db_session.commit()
    db_session.refresh(question)
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id))
    db_session.commit()

    owner_session = create_active_session(
        db_session, exam, student, selected_question_ids=[question.id]
    )
    other_session = create_active_session(
        db_session, exam, other_student, selected_question_ids=[question.id]
    )
    owner_token = create_exam_token(exam, student, owner_session)

    response = client.get(
        f"/exam-sessions/paper/session/{other_session.id}",
        headers={"Authorization": f"Bearer {owner_token}"},
    )

    assert response.status_code == 403



def test_paper_generation_allows_questions_from_any_subject(db_session):
    exam = create_exam(db_session, title="Mixed Subject Examination")
    exam.subject = "Mathematics"
    question = QuestionBank(
        question_text="A science question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        negative_marks=0,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    selected_ids = generate_session_question_ids(
        exam=exam,
        student_id=987654,
        db=db_session,
    )

    assert selected_ids == [question.id]


def test_paper_generation_rejects_question_times_exceeding_overall_duration(db_session):
    exam = create_exam(db_session, title="Question Time Budget")
    exam.duration_minutes = 1
    exam.total_questions = 2
    exam.selection_rules = {
        "group_counts": {"easy|MCQ": 2},
        "question_time_limits": {"easy|MCQ": 40},
    }
    questions = [
        QuestionBank(
            question_text=f"Timed question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(2)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=index,
            question_time_limit_seconds=40,
        )
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    try:
        generate_session_question_ids(exam=exam, student_id=987655, db=db_session)
    except ValueError as error:
        assert "exceeds the overall examination duration" in str(error)
    else:
        raise AssertionError("A paper whose individual timers exceed the overall duration must be rejected.")


def test_paper_generation_accepts_question_times_equal_to_overall_duration(db_session):
    exam = create_exam(db_session, title="Exact Question Time Budget")
    exam.duration_minutes = 1
    exam.total_questions = 2
    exam.selection_rules = {
        "group_counts": {"easy|MCQ": 2},
        "question_time_limits": {"easy|MCQ": 30},
    }
    questions = [
        QuestionBank(
            question_text=f"Timed question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(2)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=index,
            question_time_limit_seconds=30,
        )
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    selected_ids = generate_session_question_ids(
        exam=exam,
        student_id=987656,
        db=db_session,
    )

    assert len(selected_ids) == 2


def test_unconfigured_student_papers_use_diverse_types_and_difficulty_levels(db_session):
    student = create_student(db_session, email="diverse-paper-student@test.com")
    exam = create_exam(db_session, title="Balanced Unrestricted Paper")
    exam.total_questions = 8
    exam.randomize_questions = True
    exam.selection_rules = {
        "mandatory_questions_enabled": True,
        "mandatory_question_count": 1,
    }
    db_session.commit()

    question_types = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"]
    difficulties = ["easy", "medium", "hard"]
    assigned = []
    for difficulty in difficulties:
        for question_type in question_types:
            for index in range(2):
                question = QuestionBank(
                    question_text=f"{difficulty} {question_type} question {index}",
                    question_type=question_type,
                    subject="General Knowledge",
                    difficulty=difficulty,
                    marks=1,
                    negative_marks=0,
                )
                db_session.add(question)
                db_session.flush()
                row = ExamQuestion(
                    exam_id=exam.id,
                    question_id=question.id,
                    question_order=len(assigned) + 1,
                    is_mandatory=(not assigned),
                )
                db_session.add(row)
                assigned.append((question, row))
    db_session.commit()

    selected_ids = generate_session_question_ids(exam, student.id, db_session)
    selected_questions = [question for question, _ in assigned if question.id in selected_ids]

    assert len(selected_ids) == 8
    assert len({question.question_type for question in selected_questions}) >= 4
    assert len({question.difficulty for question in selected_questions}) == 3


def test_student_cannot_start_an_unpublished_exam(client, db_session):
    student = create_student(db_session, email="unpublished-start-student@test.com")
    exam = create_exam(db_session, title="Unpublished Exam")
    exam.published_at = None
    question = QuestionBank(
        question_text="Hidden question", question_type="MCQ",
        subject="General Knowledge", difficulty="easy", marks=1, negative_marks=0,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=student.id, is_active=True),
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
    ])
    db_session.commit()

    response = client.post(
        f"/exam-sessions/start/{exam.id}",
        headers={"Authorization": f"Bearer {create_access_token(str(student.id))}"},
    )
    assert response.status_code == 403
    assert "not been published" in response.json()["detail"]



def test_randomized_papers_may_overlap_but_must_not_be_identical(db_session):
    exam = Exam(
        title="Overlapping but Different Papers",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    questions = [
        QuestionBank(
            question_text=f"Overlap paper question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(3)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    papers = []
    for index in range(3):
        student = create_student(db_session, email=f"overlap-paper-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        papers.append(get_or_create_session_question_ids(session, exam, db_session))

    assert all(len(paper) == 2 for paper in papers)
    assert len({frozenset(paper) for paper in papers}) == 3
    assert any(set(papers[0]).intersection(paper) for paper in papers[1:])


def test_randomized_papers_allow_high_overlap_when_question_sets_are_distinct(db_session):
    exam = Exam(
        title="High Overlap Distinct Papers",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=3,
        randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 3}},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    questions = [
        QuestionBank(
            question_text=f"High overlap question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(4)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    papers = []
    for index in range(2):
        student = create_student(db_session, email=f"high-overlap-paper-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        papers.append(get_or_create_session_question_ids(session, exam, db_session))

    assert len({frozenset(paper) for paper in papers}) == 2
    assert len(set(papers[0]).intersection(papers[1])) == 2


def test_randomized_exam_rejects_an_identical_paper_when_all_combinations_are_used(db_session):
    exam = Exam(
        title="Exhausted Unique Papers",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    questions = [
        QuestionBank(
            question_text=f"Exhausted pool question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(3)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    for index in range(3):
        student = create_student(db_session, email=f"exhausted-paper-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        get_or_create_session_question_ids(session, exam, db_session)

    fourth_student = create_student(db_session, email="exhausted-paper-four@test.com")
    fourth_session = create_active_session(db_session, exam, fourth_student)
    try:
        get_or_create_session_question_ids(fourth_session, exam, db_session)
    except ValueError as error:
        assert "different question paper" in str(error)
    else:
        raise AssertionError("The system must not assign an identical complete paper to another student.")



def test_randomized_exam_with_only_mandatory_questions_cannot_duplicate_identical_papers(db_session):
    exam = Exam(
        title="Only Mandatory Paper",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=True,
        selection_rules={"mandatory_questions_enabled": True, "mandatory_question_count": 1},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    question = QuestionBank(
        question_text="The only mandatory question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
        negative_marks=0,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
        is_mandatory=True,
    ))
    db_session.commit()

    first_student = create_student(db_session, email="mandatory-only-first@test.com")
    first_session = create_active_session(db_session, exam, first_student)
    assert get_or_create_session_question_ids(first_session, exam, db_session) == [question.id]

    second_student = create_student(db_session, email="mandatory-only-second@test.com")
    second_session = create_active_session(db_session, exam, second_student)
    try:
        get_or_create_session_question_ids(second_session, exam, db_session)
    except ValueError as error:
        assert "non-mandatory question" in str(error)
    else:
        raise AssertionError("An identical all-mandatory paper must not be assigned to another student.")


def test_large_question_combination_pool_searches_past_100000_and_prioritizes_exact_marks(db_session):
    import itertools
    import random

    exam = Exam(
        title="Large Combination Capacity With Exact Marks",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=2,
        total_marks=None,
        randomize_questions=True,
        selection_rules={},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    questions = [
        QuestionBank(
            question_text=f"Large pool question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1 if index == 0 else 2,
            negative_marks=0,
        )
        for index in range(500)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    optional_ids = [question.id for question in questions]
    special_question_id = questions[0].id
    student_id = 1
    while True:
        shuffled_ids = list(optional_ids)
        random.Random(f"{exam.id}-{student_id}-balanced-paper").shuffle(shuffled_ids)
        if shuffled_ids[-1] == special_question_id:
            break
        student_id += 1

    # The only exact-mark combinations contain the final shuffled question,
    # so they occur after the first 100,000 combinations.
    assert shuffled_ids[-1] == special_question_id
    previously_used_papers = {
        frozenset(paper)
        for paper in itertools.islice(itertools.combinations(shuffled_ids, 2), 100001)
    }
    context = {
        "questions": questions,
        "mandatory_ids": set(),
        "previous_selections": [],
        "preferred_total_marks": 3,
        "assignment_timers": {question.id: None for question in questions},
        "_paper_selection_cache": {
            "previous_paper_lists": [],
            "used_papers": set(previously_used_papers),
            "position_counts": [{}, {}],
            "optional_index": {question_id: index for index, question_id in enumerate(optional_ids)},
            "previous_optional_masks": [],
            "usage_counts": {question_id: 0 for question_id in optional_ids},
            "usage_histogram": {0: len(optional_ids)},
        },
    }

    selected = generate_session_question_ids(
        exam=exam,
        student_id=student_id,
        db=db_session,
        generation_context=context,
    )

    assert len(selected) == 2
    assert frozenset(selected) not in previously_used_papers
    assert sum(next(question.marks for question in questions if question.id == question_id) for question_id in selected) == 3


def test_mandatory_questions_are_common_to_all_randomized_student_papers(db_session):
    exam = Exam(
        title="Common Mandatory Question",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=True,
        selection_rules={"mandatory_questions_enabled": True, "mandatory_question_count": 1},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()
    questions = [
        QuestionBank(
            question_text=f"Mandatory pool question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(4)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index, is_mandatory=(index == 2))
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    papers = []
    for index in range(2):
        student = create_student(db_session, email=f"mandatory-paper-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        papers.append(get_or_create_session_question_ids(session, exam, db_session))

    assert questions[1].id in papers[0] and questions[1].id in papers[1]
    assert set(papers[0]) != set(papers[1])
    assert papers[0].index(questions[1].id) != papers[1].index(questions[1].id)


def test_randomized_papers_balance_question_reuse_without_position_bias(db_session):
    exam = Exam(
        title="Balanced Random Question Exposure",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=5,
        randomize_questions=True,
        selection_rules={"mandatory_questions_enabled": True, "mandatory_question_count": 1},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()

    questions = [
        QuestionBank(
            question_text=f"Balanced exposure question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(13)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=index,
            is_mandatory=(index == 6),
        )
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    papers = []
    for index in range(5):
        student = create_student(db_session, email=f"balanced-exposure-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        paper = get_or_create_session_question_ids(session, exam, db_session)
        papers.append(paper)

    mandatory_id = questions[5].id
    assert all(paper.count(mandatory_id) == 1 for paper in papers)
    assert all(len(paper) == 5 and len(set(paper)) == 5 for paper in papers)

    exposure = {
        question.id: sum(question.id in paper for paper in papers)
        for question in questions
        if question.id != mandatory_id
    }
    assert sorted(exposure.values()) == [1] * 4 + [2] * 8
    repeated_ids = {question_id for question_id, count in exposure.items() if count == 2}
    assert repeated_ids != {question.id for question in questions[:8] if question.id != mandatory_id}
    assert repeated_ids != {question.id for question in questions[-8:] if question.id != mandatory_id}


def test_randomized_papers_balance_all_questions_when_no_mandatory_question(db_session):
    exam = Exam(
        title="Balanced Random Exposure Without Mandatory",
        subject="General Knowledge",
        duration_minutes=30,
        total_questions=5,
        randomize_questions=True,
        selection_rules={},
        created_by=None,
    )
    db_session.add(exam)
    db_session.flush()

    questions = [
        QuestionBank(
            question_text=f"No mandatory exposure question {index}",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=1,
            negative_marks=0,
        )
        for index in range(15)
    ]
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=index,
        )
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    papers = []
    for index in range(5):
        student = create_student(db_session, email=f"balanced-no-mandatory-{index}@test.com")
        session = create_active_session(db_session, exam, student)
        paper = get_or_create_session_question_ids(session, exam, db_session)
        papers.append(paper)

    assert all(len(paper) == 5 and len(set(paper)) == 5 for paper in papers)
    exposure = {
        question.id: sum(question.id in paper for paper in papers)
        for question in questions
    }
    assert sorted(exposure.values()) == [1] * 5 + [2] * 10
