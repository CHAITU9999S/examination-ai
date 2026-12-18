from datetime import datetime, timedelta, timezone

from app.auth import create_access_token
from app.models import User, Exam, ExamAssignment, ExamQuestion, ExamSession, QuestionBank, Option
from app.question_bank_models import QuestionCollection, QuestionCollectionItem


def validate_exam_before_publish(client, exam_id, creator):
    response = client.get(
        f"/exams/{exam_id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    assert response.json()["valid"] is True
    return response.json()


def create_user(db, role, email):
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


def get_auth_headers(user):
    token = create_access_token({
        "sub": str(user.id)
    })

    return {
        "Authorization": f"Bearer {token}"
    }


def valid_exam_data():
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    end = start + timedelta(hours=2)

    return {
        "title": "General Knowledge Test",
        "subject": "General Knowledge",
        "duration_minutes": 60,
        "total_questions": 4,
        "randomize_questions": True,
        "selection_rules": {
            "difficulty_counts": {
                "easy": 2,
                "medium": 1,
                "hard": 1,
            },
            "question_type_counts": {
                "MCQ": 2,
                "short_answer": 1,
                "long_answer": 1,
            },
        },
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
        "negative_marking": True,
        "proctoring_enabled": True,
        "gaze_tracking_sensitivity": 0.65,
        "max_tab_switch_warnings": 3,
    }



def test_student_overview_returns_creator_and_assigner_and_only_own_assignments(
    client, db_session
):
    creator = create_user(db_session, "examiner", "overview_creator@test.com")
    student = create_user(db_session, "student", "overview_student@test.com")
    other_student = create_user(db_session, "student", "overview_other@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    exam = Exam(
        title="Student overview attribution test",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=False,
        selection_rules={"instructions": ["Read each question carefully."]},
        start_time=start,
        end_time=start + timedelta(hours=2),
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        negative_marking=True,
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="What is gravity?",
        question_type="MCQ",
        difficulty="easy",
        marks=5,
        negative_marks=1,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=creator.id,
        is_active=True,
    ))
    db_session.commit()

    response = client.get(
        "/exams/student-overview",
        headers=get_auth_headers(student),
    )
    list_response = client.get(
        "/exams",
        headers=get_auth_headers(student),
    )
    other_response = client.get(
        "/exams/student-overview",
        headers=get_auth_headers(other_student),
    )

    assert response.status_code == 200
    items = response.json()["examinations"]
    assert len(items) == 1
    assert items[0]["title"] == exam.title
    assert items[0]["creator_name"] == creator.full_name
    assert items[0]["assigned_by_name"] == creator.full_name
    assert list_response.status_code == 200
    listed_exam = next(item for item in list_response.json() if item["id"] == exam.id)
    assert listed_exam["created_by_name"] == creator.full_name
    assert listed_exam["assigned_by_name"] == creator.full_name
    assert items[0]["category"] == "available"
    assert items[0]["can_start"] is False
    assert items[0]["question_breakdown"][0]["count"] == 1
    assert items[0]["instructions"] == ["Read each question carefully."]
    assert other_response.status_code == 200
    assert other_response.json()["examinations"] == []




def test_expired_student_session_is_not_reported_as_completed(
    client, db_session
):
    examiner = create_user(db_session, "examiner", "expired_owner@test.com")
    student = create_user(db_session, "student", "expired_student@test.com")
    unattempted_student = create_user(db_session, "student", "expired_unattempted@test.com")
    paused_student = create_user(db_session, "student", "expired_paused@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Expired session status test",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=now - timedelta(hours=2),
        end_time=now - timedelta(hours=1),
        created_by=examiner.id,
    )
    db_session.add(exam)
    db_session.flush()
    db_session.add_all([
        ExamAssignment(
            exam_id=exam.id,
            student_id=student.id,
            assigned_by=examiner.id,
            is_active=True,
        ),
        ExamAssignment(
            exam_id=exam.id,
            student_id=unattempted_student.id,
            assigned_by=examiner.id,
            is_active=True,
        ),
        ExamAssignment(
            exam_id=exam.id,
            student_id=paused_student.id,
            assigned_by=examiner.id,
            is_active=True,
        ),
    ])
    db_session.add_all([
        ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        status="expired",
        ),
        ExamSession(
            exam_id=exam.id,
            student_id=paused_student.id,
            started_at=now - timedelta(minutes=20),
            expires_at=now + timedelta(minutes=20),
            status="in_progress",
            is_paused=True,
            paused_at=now - timedelta(minutes=10),
        ),
    ])
    db_session.commit()

    headers = get_auth_headers(examiner)
    assignments_response = client.get(
        f"/exams/{exam.id}/assignments",
        headers=headers,
    )
    exams_response = client.get("/exams?mine=true", headers=headers)
    performance_response = client.get("/admin/performance", headers=headers)

    assert assignments_response.status_code == 200
    assignment_statuses = {
        item["student_id"]: item["student_exam_status"]
        for item in assignments_response.json()["students"]
    }
    assert assignment_statuses[student.id] == "expired"
    assert assignment_statuses[unattempted_student.id] == "expired"
    assert assignment_statuses[paused_student.id] == "expired"
    assert exams_response.status_code == 200
    assert performance_response.status_code == 200
    performance_students = {
        item["student_id"]: item
        for item in performance_response.json()["students"]
    }
    unattempted_attempt = performance_students[unattempted_student.id]["attempts"][0]
    paused_attempt = performance_students[paused_student.id]["attempts"][0]
    assert unattempted_attempt["status_label"] == "Expired"
    assert unattempted_attempt["is_started"] is False
    assert unattempted_attempt["is_taken"] is False
    assert paused_attempt["status_label"] == "Expired"
    assert paused_attempt["is_started"] is True
    assert paused_attempt["is_taken"] is True
    exam_row = exams_response.json()[0]
    assert exam_row["completed_session_count"] == 0
    assert exam_row["expired_session_count"] == 1




def test_student_overview_distinguishes_paused_pending_from_active_in_progress(
    client, db_session
):
    creator = create_user(db_session, "examiner", "pending_creator@test.com")
    paused_student = create_user(db_session, "student", "pending_paused@test.com")
    active_student = create_user(db_session, "student", "pending_active@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Paused versus active status test",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=now - timedelta(minutes=30),
        end_time=now + timedelta(minutes=30),
        published_at=now - timedelta(minutes=25),
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    db_session.add_all([
        ExamAssignment(
            exam_id=exam.id,
            student_id=paused_student.id,
            assigned_by=creator.id,
            is_active=True,
        ),
        ExamAssignment(
            exam_id=exam.id,
            student_id=active_student.id,
            assigned_by=creator.id,
            is_active=True,
        ),
        ExamSession(
            exam_id=exam.id,
            student_id=paused_student.id,
            started_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(minutes=25),
            status="in_progress",
            is_paused=True,
            paused_at=now - timedelta(minutes=1),
        ),
        ExamSession(
            exam_id=exam.id,
            student_id=active_student.id,
            started_at=now - timedelta(minutes=5),
            expires_at=now + timedelta(minutes=25),
            status="in_progress",
            is_paused=False,
        ),
    ])
    db_session.commit()

    paused_response = client.get(
        "/exams/student-overview",
        headers=get_auth_headers(paused_student),
    )
    active_response = client.get(
        "/exams/student-overview",
        headers=get_auth_headers(active_student),
    )

    assert paused_response.status_code == 200
    assert active_response.status_code == 200
    paused_exam = paused_response.json()["examinations"][0]
    active_exam = active_response.json()["examinations"][0]
    assert paused_exam["is_pending"] is True
    assert paused_exam["is_in_progress"] is False
    assert paused_exam["is_paused"] is True
    assert active_exam["is_pending"] is False
    assert active_exam["is_in_progress"] is True
    assert active_exam["is_paused"] is False



def test_examiner_can_create_exam(client, db_session):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_create@test.com",
    )

    response = client.post(
        "/exams/",
        json=valid_exam_data(),
        headers=get_auth_headers(examiner),
    )

    assert response.status_code == 201
    assert response.json()["message"] == "Exam created successfully"
    assert "exam_id" in response.json()


def test_admin_cannot_create_exam(client, db_session):
    admin = create_user(
        db_session,
        "admin",
        "admin_create_exam@test.com",
    )

    response = client.post(
        "/exams/",
        json=valid_exam_data(),
        headers=get_auth_headers(admin),
    )

    assert response.status_code == 403
    assert db_session.query(Exam).count() == 0


def test_exam_configuration_is_saved_and_returned(
    client,
    db_session,
):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_list@test.com",
    )

    create_response = client.post(
        "/exams/",
        json=valid_exam_data(),
        headers=get_auth_headers(examiner),
    )

    assert create_response.status_code == 201

    response = client.get(
        "/exams/",
        headers=get_auth_headers(examiner),
    )

    assert response.status_code == 200

    exam_id = create_response.json()["exam_id"]

    exam = next(
        item
        for item in response.json()
        if item["id"] == exam_id
    )

    assert exam["title"] == "General Knowledge Test"
    assert exam["subject"] == "General Knowledge"
    assert exam["duration_minutes"] == 60
    assert exam["total_questions"] == 4
    assert exam["randomize_questions"] is True
    assert exam["negative_marking"] is True
    assert exam["proctoring_enabled"] is True
    assert exam["gaze_tracking_sensitivity"] == 0.65
    assert exam["max_tab_switch_warnings"] == 3

    assert (
        exam["selection_rules"]["difficulty_counts"]["easy"]
        == 2
    )

    assert (
        exam["selection_rules"]["question_type_counts"]["MCQ"]
        == 2
    )


def test_rejects_incomplete_distribution_rules(
    client,
    db_session,
):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_invalid_rules@test.com",
    )

    data = valid_exam_data()

    data["selection_rules"] = {
        "difficulty_counts": {
            "easy": 4,
        }
    }

    response = client.post(
        "/exams/",
        json=data,
        headers=get_auth_headers(examiner),
    )

    assert response.status_code == 400


def test_rejects_invalid_gaze_sensitivity(
    client,
    db_session,
):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_gaze@test.com",
    )

    data = valid_exam_data()
    data["gaze_tracking_sensitivity"] = 1.5

    response = client.post(
        "/exams/",
        json=data,
        headers=get_auth_headers(examiner),
    )

    assert response.status_code == 422


def test_rejects_negative_tab_switch_warnings(
    client,
    db_session,
):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_warnings@test.com",
    )

    data = valid_exam_data()
    data["max_tab_switch_warnings"] = -1

    response = client.post(
        "/exams/",
        json=data,
        headers=get_auth_headers(examiner),
    )

    assert response.status_code == 422


def test_student_cannot_create_exam(client, db_session):
    student = create_user(
        db_session,
        "student",
        "student_create_exam@test.com",
    )

    response = client.post(
        "/exams/",
        json=valid_exam_data(),
        headers=get_auth_headers(student),
    )

    assert response.status_code == 403


def test_student_can_list_available_exams(client, db_session):
    student = create_user(
        db_session,
        "student",
        "student_list_exams@test.com",
    )
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_student_list@test.com",
    )
    exam = Exam(
        title="Student Visible Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=5,
        start_time=datetime.now(timezone.utc) - timedelta(minutes=1),
        end_time=datetime.now(timezone.utc) + timedelta(hours=1),
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        created_by=examiner.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=examiner.id,
        is_active=True,
    ))
    db_session.commit()

    response = client.get(
        "/exams/",
        headers=get_auth_headers(student),
    )

    assert response.status_code == 200
    exams = response.json()
    visible_exam = next(item for item in exams if item["id"] == exam.id)
    assert visible_exam["title"] == "Student Visible Exam"
    assert "options" not in visible_exam
    assert "answers" not in visible_exam


def test_examiner_cannot_list_another_examiners_exams(
    client,
    db_session,
):
    first_examiner = create_user(
        db_session,
        "examiner",
        "first_examiner@test.com",
    )

    second_examiner = create_user(
        db_session,
        "examiner",
        "second_examiner@test.com",
    )

    exam = Exam(
        title="Private Examiner Exam",
        subject="Mathematics",
        duration_minutes=60,
        total_questions=4,
        created_by=first_examiner.id,
    )

    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.get(
        "/exams/",
        headers=get_auth_headers(second_examiner),
    )

    assert response.status_code == 200

    returned_ids = [
        item["id"]
        for item in response.json()
    ]

    assert exam.id not in returned_ids


def test_admin_can_list_exams_created_by_examiners(
    client,
    db_session,
):
    examiner = create_user(
        db_session,
        "examiner",
        "examiner_admin_visibility@test.com",
    )

    admin = create_user(
        db_session,
        "admin",
        "admin_exam_visibility@test.com",
    )

    exam = Exam(
        title="Examiner Created Exam",
        subject="Science",
        duration_minutes=45,
        total_questions=3,
        created_by=examiner.id,
    )

    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.get(
        "/exams/",
        headers=get_auth_headers(admin),
    )

    assert response.status_code == 200

    returned_ids = [
        item["id"]
        for item in response.json()
    ]

    assert exam.id in returned_ids

def test_admin_and_other_examiner_cannot_edit_an_exam_they_do_not_own(
    client,
    db_session,
):
    owner = create_user(
        db_session,
        "examiner",
        "assignment_owner@test.com",
    )
    admin = create_user(
        db_session,
        "admin",
        "assignment_admin@test.com",
    )
    other_examiner = create_user(
        db_session,
        "examiner",
        "assignment_other@test.com",
    )
    exam = Exam(
        title="Creator-Owned Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=owner.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    for user in (admin, other_examiner):
        response = client.put(
            f"/exams/{exam.id}/questions",
            json=[1],
            headers=get_auth_headers(user),
        )
        assert response.status_code == 403

    admin_assignments = client.get(
        f"/exams/{exam.id}/assignments",
        headers=get_auth_headers(admin),
    )
    assert admin_assignments.status_code == 200
    assert admin_assignments.json()["exam_id"] == exam.id

    examiner_assignments = client.get(
        f"/exams/{exam.id}/assignments",
        headers=get_auth_headers(other_examiner),
    )
    assert examiner_assignments.status_code == 403

def test_exam_creator_can_add_question_to_own_exam_bank(
    client,
    db_session,
):
    creator = create_user(
        db_session,
        "examiner",
        "bank_add_creator@test.com",
    )
    exam = Exam(
        title="Bank Management Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.post(
        f"/exams/{exam.id}/questions",
        json={
            "question_text": "Explain photosynthesis.",
            "question_type": "short_answer",
            "subject": "Science",
            "difficulty": "easy",
            "marks": 5,
            "expected_answer": "Plants make food using light.",
        },
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 201
    question_id = response.json()["question_id"]
    assert db_session.query(QuestionBank).filter(
        QuestionBank.id == question_id
    ).first() is not None
    assert db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id,
        ExamQuestion.question_id == question_id,
    ).first() is not None


def test_exam_creator_can_remove_question_without_deleting_original(
    client,
    db_session,
):
    creator = create_user(
        db_session,
        "examiner",
        "bank_remove_creator@test.com",
    )
    source_question = QuestionBank(
        question_text="What is gravity?",
        question_type="short_answer",
        subject="Science",
        difficulty="easy",
        marks=5,
        created_by=creator.id,
    )
    db_session.add(source_question)
    db_session.flush()
    exam = Exam(
        title="Question Removal Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=source_question.id,
        question_order=1,
    ))
    db_session.commit()
    db_session.refresh(exam)
    db_session.refresh(source_question)

    response = client.delete(
        f"/exams/{exam.id}/questions/{source_question.id}",
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 200
    assert db_session.query(QuestionBank).filter(
        QuestionBank.id == source_question.id
    ).first() is not None
    assert db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id,
        ExamQuestion.question_id == source_question.id,
    ).first() is None


def test_non_creator_cannot_add_question_to_exam_bank(
    client,
    db_session,
):
    creator = create_user(
        db_session,
        "examiner",
        "bank_owner@test.com",
    )
    admin = create_user(
        db_session,
        "admin",
        "bank_non_owner_admin@test.com",
    )
    exam = Exam(
        title="Protected Question Bank",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.post(
        f"/exams/{exam.id}/questions",
        json={
            "question_text": "Explain photosynthesis.",
            "question_type": "short_answer",
            "subject": "Science",
            "difficulty": "easy",
            "marks": 5,
        },
        headers=get_auth_headers(admin),
    )
    assert response.status_code == 403


def test_exam_creator_can_update_question_marks_and_view_history(client, db_session):
    creator = create_user(db_session, "examiner", "marks_owner@test.com")
    exam = Exam(
        title="Marks Settings Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    first = QuestionBank(
        question_text="Question one",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    second = QuestionBank(
        question_text="Question two",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add_all([first, second])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=first.id, question_order=1),
        ExamQuestion(exam_id=exam.id, question_id=second.id, question_order=2),
    ])
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"marks_by_group": {"easy|MCQ": 3}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    # Examination-specific marks must not mutate reusable Question Bank data.
    assert db_session.get(QuestionBank, first.id).marks == 2
    assert db_session.get(QuestionBank, second.id).marks == 2

    history = client.get(
        f"/exams/{exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert history.status_code == 200
    assert history.json()["marks_by_group"]["easy|MCQ"] == 3
    assert history.json()["revisions_used"] == 0
    assert history.json()["revisions"] == []


def test_question_paper_marks_can_be_updated_more_than_three_times(client, db_session):
    creator = create_user(db_session, "examiner", "marks_limit@test.com")
    exam = Exam(
        title="Marks Revision Limit",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    question = QuestionBank(
        question_text="Question",
        question_type="short_answer",
        subject="Science",
        difficulty="medium",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    for new_marks in (2, 3, 4, 5, 6):
        response = client.put(
            f"/exams/{exam.id}/question-marks",
            json={"marks_by_group": {"medium|short_answer": new_marks}},
            headers=get_auth_headers(creator),
        )
        assert response.status_code == 200
    history = client.get(
        f"/exams/{exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert history.json()["revisions"] == []
    assert history.json()["revisions_used"] == 0


def test_admin_cannot_change_another_creators_question_marks(client, db_session):
    creator = create_user(db_session, "examiner", "marks_creator@test.com")
    admin = create_user(db_session, "admin", "marks_admin@test.com")
    exam = Exam(
        title="Owned Marks Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    question = QuestionBank(
        question_text="Question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"marks_by_group": {"easy|MCQ": 2}},
        headers=get_auth_headers(admin),
    )
    assert response.status_code == 403


def test_question_marks_cannot_change_after_student_session(client, db_session):
    creator = create_user(db_session, "examiner", "marks_locked@test.com")
    student = create_user(db_session, "student", "marks_locked_student@test.com")
    exam = Exam(
        title="Started Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    question = QuestionBank(
        question_text="Question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.add(ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        status="in_progress",
        started_at=datetime.now(timezone.utc).replace(tzinfo=None),
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None),
    ))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"marks_by_group": {"easy|MCQ": 2}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 409
    assert db_session.get(QuestionBank, question.id).marks == 1


def test_question_marks_cannot_change_question_shared_with_another_exam(client, db_session):
    creator = create_user(db_session, "examiner", "shared_marks@test.com")
    first_exam = Exam(
        title="First Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    second_exam = Exam(
        title="Second Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add_all([first_exam, second_exam])
    db_session.flush()
    question = QuestionBank(
        question_text="Shared Question",
        question_type="short_answer",
        subject="Science",
        difficulty="medium",
        marks=2,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=first_exam.id, question_id=question.id, question_order=1),
        ExamQuestion(exam_id=second_exam.id, question_id=question.id, question_order=1),
    ])
    db_session.commit()

    response = client.put(
        f"/exams/{first_exam.id}/question-marks",
        json={"marks_by_group": {"medium|short_answer": 3}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    assert db_session.get(QuestionBank, question.id).marks == 2
    history = client.get(
        f"/exams/{first_exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert history.status_code == 200
    assert history.json()["marks_by_group"]["medium|short_answer"] == 3
    other_exam_history = client.get(
        f"/exams/{second_exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert other_exam_history.status_code == 200
    assert other_exam_history.json()["marks_by_group"]["medium|short_answer"] == 2


def test_exam_creator_can_delete_whole_question_bank_safely(client, db_session):
    creator = create_user(db_session, "examiner", "whole_bank_owner@test.com")
    student = create_user(db_session, "student", "whole_bank_student@test.com")
    source = QuestionBank(
        question_text="Original question",
        question_type="short_answer",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add(source)
    db_session.flush()
    local_question = QuestionBank(
        question_text="Local question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    copied_question = QuestionBank(
        question_text="Copied question",
        question_type="short_answer",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
        source_question_id=source.id,
    )
    exam = Exam(
        title="Delete Bank Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=creator.id,
    )
    db_session.add_all([local_question, copied_question, exam])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=local_question.id, question_order=1),
        ExamQuestion(exam_id=exam.id, question_id=copied_question.id, question_order=2),
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True),
    ])
    db_session.commit()

    response = client.delete(
        f"/exams/{exam.id}/question-bank",
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    assert db_session.get(QuestionBank, local_question.id) is None
    assert db_session.get(QuestionBank, copied_question.id) is None
    assert db_session.get(QuestionBank, source.id) is not None
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).count() == 0
    assignment = db_session.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam.id,
        ExamAssignment.student_id == student.id,
    ).one()
    assert assignment.is_active is False


def test_exam_question_bank_cannot_be_deleted_after_session(client, db_session):
    creator = create_user(db_session, "examiner", "whole_bank_locked@test.com")
    student = create_user(db_session, "student", "whole_bank_locked_student@test.com")
    exam = Exam(
        title="Locked Bank Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    question = QuestionBank(
        question_text="Question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.add(ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        status="in_progress",
        started_at=datetime.now(timezone.utc).replace(tzinfo=None),
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).replace(tzinfo=None),
    ))
    db_session.commit()

    response = client.delete(
        f"/exams/{exam.id}/question-bank",
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 409
    assert db_session.get(QuestionBank, question.id) is not None


def test_exam_configuration_can_be_updated_without_revision_history(client, db_session):
    creator = create_user(db_session, "examiner", "config_revision_limit@test.com")
    exam_data = valid_exam_data()
    exam_data["total_questions"] = 1
    exam_data["selection_rules"] = {}
    exam_data["total_marks"] = 1
    create_response = client.post("/exams/", json=exam_data, headers=get_auth_headers(creator))
    assert create_response.status_code == 201
    exam_id = create_response.json()["exam_id"]

    question = QuestionBank(
        question_text="One question", question_type="MCQ", subject="General Knowledge",
        difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam_id, question_id=question.id, question_order=1))
    db_session.commit()

    for revision in range(1, 6):
        update_data = valid_exam_data()
        update_data["total_questions"] = 1
        update_data["selection_rules"] = {}
        update_data["total_marks"] = 1
        update_data["title"] = f"Configuration update {revision}"
        response = client.put(f"/exams/{exam_id}", json=update_data, headers=get_auth_headers(creator))
        assert response.status_code == 200

    history_response = client.get(f"/exams/{exam_id}/configuration-revisions", headers=get_auth_headers(creator))
    assert history_response.status_code == 404


def test_question_marks_do_not_create_configuration_history(client, db_session):
    creator = create_user(db_session, "examiner", "separate_revision_limits@test.com")
    exam_data = valid_exam_data()
    exam_data["total_questions"] = 1
    exam_data["selection_rules"] = {}
    exam_data["total_marks"] = None
    create_response = client.post(
        "/exams/",
        json=exam_data,
        headers=get_auth_headers(creator),
    )
    exam_id = create_response.json()["exam_id"]
    question = QuestionBank(
        question_text="One question",
        question_type="MCQ",
        subject="General Knowledge",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam_id, question_id=question.id, question_order=1))
    db_session.commit()

    for new_marks in (2, 3, 4):
        marks_response = client.put(
            f"/exams/{exam_id}/question-marks",
            json={"marks_by_group": {"easy|MCQ": new_marks}},
            headers=get_auth_headers(creator),
        )
        assert marks_response.status_code == 200

    update_data = valid_exam_data()
    update_data["total_questions"] = 1
    update_data["selection_rules"] = {}
    # Switching back to total-marks mode uses the unchanged bank maximum.
    update_data["total_marks"] = 1
    update_response = client.put(
        f"/exams/{exam_id}",
        json=update_data,
        headers=get_auth_headers(creator),
    )
    assert update_response.status_code == 200

    marks_history = client.get(
        f"/exams/{exam_id}/question-marks",
        headers=get_auth_headers(creator),
    )
    config_history = client.get(
        f"/exams/{exam_id}/configuration-revisions",
        headers=get_auth_headers(creator),
    )
    assert marks_history.json()["revisions_used"] == 0
    assert marks_history.json()["revisions"] == []
    assert config_history.status_code == 404


def test_copying_questions_from_multiple_creators_uses_destination_exam_marks(client, db_session):
    exam_creator = create_user(db_session, "examiner", "destination_exam_creator@test.com")
    first_owner = create_user(db_session, "examiner", "first_source_owner@test.com")
    second_owner = create_user(db_session, "admin", "second_source_owner@test.com")

    exam = Exam(
        title="Destination Marks Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=exam_creator.id,
    )
    first_bank = QuestionCollection(name="First Owner Bank", created_by=first_owner.id)
    second_bank = QuestionCollection(name="Second Owner Bank", created_by=second_owner.id)
    db_session.add_all([exam, first_bank, second_bank])
    db_session.flush()

    first_question = QuestionBank(
        question_text="Question from first creator",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        expected_answer="First expected answer",
        model_answer_text="First model answer",
        marks=2,
        negative_marks=0.75,
        question_image_data=b"first-prompt-image",
        question_image_mime_type="image/png",
        expected_answer_image_data=b"first-answer-image",
        expected_answer_image_mime_type="image/png",
        created_by=first_owner.id,
    )
    second_question = QuestionBank(
        question_text="Question from second creator",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        expected_answer="Second expected answer",
        marks=8,
        negative_marks=1.25,
        created_by=second_owner.id,
    )
    db_session.add_all([first_question, second_question])
    db_session.flush()
    db_session.add_all([
        Option(question_id=first_question.id, option_text="Correct choice", is_correct=True),
        Option(question_id=first_question.id, option_text="Wrong choice", is_correct=False),
        Option(question_id=second_question.id, option_text="Correct choice 2", is_correct=True),
        QuestionCollectionItem(collection_id=first_bank.id, question_id=first_question.id),
        QuestionCollectionItem(collection_id=second_bank.id, question_id=second_question.id),
    ])
    db_session.commit()

    response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [first_question.id, second_question.id]},
        headers=get_auth_headers(exam_creator),
    )
    assert response.status_code == 201

    copied_rows = db_session.query(ExamQuestion, QuestionBank).join(
        QuestionBank, QuestionBank.id == ExamQuestion.question_id
    ).filter(ExamQuestion.exam_id == exam.id).order_by(ExamQuestion.question_order).all()
    assert len(copied_rows) == 2
    copied_by_text = {question.question_text: question for _, question in copied_rows}

    first_copy = copied_by_text["Question from first creator"]
    second_copy = copied_by_text["Question from second creator"]
    assert first_copy.marks == 2
    assert second_copy.marks == 8
    assert first_copy.negative_marks == 0
    assert second_copy.negative_marks == 0
    assert copied_rows[0][0].question_time_limit_seconds is None
    assert copied_rows[1][0].question_time_limit_seconds is None
    assert first_question.negative_marks == 0.75
    assert second_question.negative_marks == 1.25
    assert first_question.marks == 2
    assert second_question.marks == 8
    assert first_copy.expected_answer == "First expected answer"
    assert first_copy.model_answer_text == "First model answer"
    assert first_copy.question_image_data == b"first-prompt-image"
    assert first_copy.expected_answer_image_data == b"first-answer-image"
    copied_options = db_session.query(Option).filter(Option.question_id == first_copy.id).all()
    assert {(option.option_text, option.is_correct) for option in copied_options} == {
        ("Correct choice", True),
        ("Wrong choice", False),
    }

    marks_response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"marks_by_group": {"easy|MCQ": 6}},
        headers=get_auth_headers(exam_creator),
    )
    assert marks_response.status_code == 200
    db_session.refresh(first_copy)
    db_session.refresh(second_copy)
    assert first_copy.marks == 2
    assert second_copy.marks == 8
    marks_history = client.get(
        f"/exams/{exam.id}/question-marks",
        headers=get_auth_headers(exam_creator),
    )
    assert marks_history.status_code == 200
    assert marks_history.json()["marks_by_group"]["easy|MCQ"] == 6
    assert first_question.marks == 2
    assert second_question.marks == 8


def test_reusing_previous_exam_questions_keeps_destination_exam_marks_independent(client, db_session):
    creator = create_user(db_session, "examiner", "reuse_marks_creator@test.com")
    source_exam = Exam(
        title="Source Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(source_exam)
    db_session.flush()
    source_question = QuestionBank(
        question_text="Reusable source question",
        question_type="short_answer",
        subject="Science",
        difficulty="medium",
        expected_answer="Source answer",
        marks=9,
        created_by=creator.id,
    )
    db_session.add(source_question)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=source_exam.id,
        question_id=source_question.id,
        question_order=1,
    ))
    target_exam = Exam(
        title="New Destination Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=creator.id,
    )
    db_session.add(target_exam)
    db_session.commit()

    response = client.post(
        f"/exams/{target_exam.id}/question-bank/reuse",
        json={"question_ids": [source_question.id]},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 201
    copied_id = db_session.query(ExamQuestion.question_id).filter(
        ExamQuestion.exam_id == target_exam.id
    ).scalar()
    copied = db_session.get(QuestionBank, copied_id)
    assert copied.question_text == source_question.question_text
    assert copied.expected_answer == "Source answer"
    assert copied.marks == 9
    assert source_question.marks == 9

    marks_response = client.put(
        f"/exams/{target_exam.id}/question-marks",
        json={"marks_by_group": {"medium|short_answer": 4}},
        headers=get_auth_headers(creator),
    )
    assert marks_response.status_code == 200
    db_session.refresh(copied)
    assert copied.marks == 9
    marks_history = client.get(
        f"/exams/{target_exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert marks_history.status_code == 200
    assert marks_history.json()["marks_by_group"]["medium|short_answer"] == 4
    assert source_question.marks == 9


def test_question_pool_can_contain_more_questions_than_each_student_paper(client, db_session):
    exam_creator = create_user(db_session, "examiner", "flexible_pool_creator@test.com")
    source_owner = create_user(db_session, "examiner", "flexible_pool_source@test.com")
    exam = Exam(
        title="Flexible Question Pool",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=exam_creator.id,
    )
    bank = QuestionCollection(name="Large Science Pool", created_by=source_owner.id)
    db_session.add_all([exam, bank])
    db_session.flush()
    source_questions = [
        QuestionBank(
            question_text=f"Pool question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            negative_marks=0,
            created_by=source_owner.id,
        )
        for index in range(3)
    ]
    db_session.add_all(source_questions)
    db_session.flush()
    for question in source_questions:
        db_session.add(QuestionCollectionItem(
            collection_id=bank.id,
            question_id=question.id,
        ))
    db_session.commit()

    response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [question.id for question in source_questions]},
        headers=get_auth_headers(exam_creator),
    )
    assert response.status_code == 201
    assert response.json()["question_count"] == 3
    assert db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id
    ).count() == 3


def test_question_pool_can_be_left_empty_during_exam_setup(client, db_session):
    creator = create_user(db_session, "examiner", "empty_pool_creator@test.com")
    exam = Exam(
        title="Build Questions Later",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": []},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 201
    assert response.json()["question_count"] == 0


def test_exam_creator_can_set_negative_marks_for_each_exam_question(client, db_session):
    creator = create_user(db_session, "examiner", "question_penalty_creator@test.com")
    exam = Exam(
        title="Per Question Penalties",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        negative_marking=True,
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Penalty test question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        negative_marks=0,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    response = client.patch(
        f"/exams/{exam.id}/questions/{question.id}/negative-marks",
        json={"negative_marks": 0.75},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    assert response.json()["negative_marks"] == 0.75
    db_session.refresh(question)
    assert question.negative_marks == 0
    assert exam.selection_rules["negative_marks_by_question"][str(question.id)] == 0.75



def test_question_negative_marks_cannot_be_configured_when_exam_negative_marking_is_disabled(client, db_session):
    creator = create_user(db_session, "examiner", "negative_marking_disabled@test.com")
    exam = Exam(
        title="No Negative Marking",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        negative_marking=False,
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="No penalty question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        negative_marks=0,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    response = client.patch(
        f"/exams/{exam.id}/questions/{question.id}/negative-marks",
        json={"negative_marks": 0.5},
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 409
    assert "Enable negative marking" in response.json()["detail"]
    assert question.negative_marks == 0


def test_adding_questions_from_another_bank_preserves_existing_exam_pool(client, db_session):
    creator = create_user(db_session, "examiner", "append_bank_creator@test.com")
    bank_owner = create_user(db_session, "examiner", "append_bank_owner@test.com")
    exam = Exam(
        title="Edit Existing Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=creator.id,
    )
    existing_question = QuestionBank(
        question_text="Question already in the exam",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    first_bank = QuestionCollection(name="First source bank", created_by=bank_owner.id)
    second_bank = QuestionCollection(name="Second source bank", created_by=bank_owner.id)
    db_session.add_all([exam, existing_question, first_bank, second_bank])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=existing_question.id, question_order=1))
    first_source = QuestionBank(
        question_text="Question from first bank",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=5,
        created_by=bank_owner.id,
    )
    second_source = QuestionBank(
        question_text="Question from second bank",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=8,
        created_by=bank_owner.id,
    )
    db_session.add_all([first_source, second_source])
    db_session.flush()
    db_session.add_all([
        QuestionCollectionItem(collection_id=first_bank.id, question_id=first_source.id),
        QuestionCollectionItem(collection_id=second_bank.id, question_id=second_source.id),
    ])
    db_session.commit()

    first_response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [first_source.id]},
        headers=get_auth_headers(creator),
    )
    assert first_response.status_code == 201
    assert first_response.json()["total_question_count"] == 2

    second_response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [second_source.id]},
        headers=get_auth_headers(creator),
    )
    assert second_response.status_code == 201
    assert second_response.json()["question_count"] == 1
    assert second_response.json()["total_question_count"] == 3

    copied_rows = db_session.query(ExamQuestion, QuestionBank).join(
        QuestionBank, QuestionBank.id == ExamQuestion.question_id
    ).filter(ExamQuestion.exam_id == exam.id).order_by(ExamQuestion.question_order).all()
    assert [question.question_text for _, question in copied_rows] == [
        "Question already in the exam",
        "Question from first bank",
        "Question from second bank",
    ]
    assert copied_rows[1][1].source_question_id == first_source.id
    assert copied_rows[2][1].source_question_id == second_source.id

    duplicate_response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [second_source.id]},
        headers=get_auth_headers(creator),
    )
    assert duplicate_response.status_code == 201
    assert duplicate_response.json()["question_count"] == 0
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).count() == 3


def test_imported_questions_must_match_exam_configured_type_and_difficulty(client, db_session):
    creator = create_user(db_session, "examiner", "eligible_import_creator@test.com")
    bank_owner = create_user(db_session, "examiner", "eligible_import_bank_owner@test.com")
    exam = Exam(
        title="Configured Question Levels",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        selection_rules={"group_counts": {"easy|MCQ": 1}},
        created_by=creator.id,
    )
    bank = QuestionCollection(name="Mixed Levels", created_by=bank_owner.id)
    db_session.add_all([exam, bank])
    db_session.flush()

    eligible_questions = [
        QuestionBank(
            question_text=f"Eligible easy MCQ {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=5 + index,
            negative_marks=0.5,
            created_by=bank_owner.id,
        )
        for index in range(2)
    ]
    ineligible_question = QuestionBank(
        question_text="Ineligible medium MCQ",
        question_type="MCQ",
        subject="Science",
        difficulty="medium",
        marks=9,
        created_by=bank_owner.id,
    )
    db_session.add_all(eligible_questions + [ineligible_question])
    db_session.flush()
    for question in eligible_questions + [ineligible_question]:
        db_session.add(QuestionCollectionItem(collection_id=bank.id, question_id=question.id))
    db_session.commit()

    rejected = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [eligible_questions[0].id, ineligible_question.id]},
        headers=get_auth_headers(creator),
    )
    assert rejected.status_code == 400
    assert "configured for this examination" in rejected.json()["detail"]["message"]
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).count() == 0

    accepted = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [question.id for question in eligible_questions]},
        headers=get_auth_headers(creator),
    )
    assert accepted.status_code == 201
    assert accepted.json()["question_count"] == 2
    copied_questions = db_session.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam.id).all()
    assert len(copied_questions) == 2
    assert all(question.difficulty == "easy" and question.question_type == "MCQ" for question in copied_questions)
    assert sorted(question.marks for question in copied_questions) == [5, 6]
    assert all(question.negative_marks == 0 for question in copied_questions)



def test_admin_cannot_delete_examination_created_by_another_user(client, db_session):
    owner = create_user(db_session, "examiner", "exam_owner_for_admin_delete@test.com")
    admin = create_user(db_session, "admin", "exam_admin_delete@test.com")

    created = client.post(
        "/exams/",
        json=valid_exam_data(),
        headers=get_auth_headers(owner),
    )
    assert created.status_code == 201
    exam_id = created.json()["exam_id"]

    deleted = client.delete(
        f"/exams/{exam_id}",
        headers=get_auth_headers(admin),
    )

    assert deleted.status_code == 403
    assert db_session.query(Exam).filter(Exam.id == exam_id).first() is not None

def test_exam_creator_cannot_assign_students_after_schedule_end(client, db_session):
    creator = create_user(
        db_session,
        "examiner",
        "assignment_deadline_creator@test.com",
    )
    student = create_user(
        db_session,
        "student",
        "assignment_deadline_student@test.com",
    )
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Ended Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=now - timedelta(hours=2),
        end_time=now - timedelta(minutes=1),
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.post(
        f"/exams/{exam.id}/assignments",
        json={"student_ids": [student.id]},
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Exam has ended. New students cannot be assigned."
    assignment = db_session.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam.id,
        ExamAssignment.student_id == student.id,
    ).first()
    assert assignment is None




def test_examiner_can_reuse_questions_from_another_exam_creator(client, db_session):
    source_owner = create_user(db_session, "admin", "cross_creator_source@test.com")
    exam_creator = create_user(db_session, "examiner", "cross_creator_target@test.com")
    source_exam = Exam(
        title="Admin Source Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=source_owner.id,
    )
    db_session.add(source_exam)
    db_session.flush()
    source_question = QuestionBank(
        question_text="Question from another creator",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=source_owner.id,
    )
    target_exam = Exam(
        title="Examiner Destination Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=exam_creator.id,
    )
    db_session.add_all([source_question, target_exam])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=source_exam.id,
        question_id=source_question.id,
        question_order=1,
    ))
    db_session.commit()

    sources = client.get(
        f"/exams/{target_exam.id}/question-bank/sources",
        headers=get_auth_headers(exam_creator),
    )
    assert sources.status_code == 200
    assert any(
        bank["source_exam_id"] == source_exam.id
        for bank in sources.json()["banks"]
    )

    copied = client.post(
        f"/exams/{target_exam.id}/question-bank/reuse",
        json={"question_ids": [source_question.id]},
        headers=get_auth_headers(exam_creator),
    )
    assert copied.status_code == 201
    copied_question_id = copied.json()["copied_question_ids"][0]
    copied_question = db_session.query(QuestionBank).filter(
        QuestionBank.id == copied_question_id
    ).first()
    assert copied_question is not None
    assert copied_question.source_question_id == source_question.id
    assert copied_question.created_by == exam_creator.id


def test_exam_question_bank_cannot_be_changed_after_scheduled_start(client, db_session):
    creator = create_user(db_session, "examiner", "started_bank_creator@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Started Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=now - timedelta(minutes=1),
        end_time=now + timedelta(hours=1),
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Existing question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    removed = client.delete(
        f"/exams/{exam.id}/questions/{question.id}",
        headers=get_auth_headers(creator),
    )
    assert removed.status_code == 409
    assert removed.json()["detail"] == (
        "The examination has started. Its question bank can no longer be changed."
    )
    assert db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id,
        ExamQuestion.question_id == question.id,
    ).first() is not None


def test_exam_creator_can_publish_and_publication_time_is_returned(client, db_session):
    creator = create_user(db_session, "examiner", "publish_exam_creator@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Ready to Publish",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Published exam question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=5,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    validate_exam_before_publish(client, exam.id, creator)
    response = client.post(
        f"/exams/{exam.id}/publish",
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 200
    assert response.json()["message"] == "Examination published successfully."
    assert response.json()["published_at"]

    listing = client.get("/exams/", headers=get_auth_headers(creator))
    listed_exam = next(item for item in listing.json() if item["id"] == exam.id)
    assert listed_exam["published_at"] == response.json()["published_at"]


def test_validation_pre_generates_a_unique_saved_paper_for_each_assigned_student(client, db_session):
    creator = create_user(db_session, "examiner", "prepaper_creator@test.com")
    students = [
        create_user(db_session, "student", "prepaper_student_one@test.com"),
        create_user(db_session, "student", "prepaper_student_two@test.com"),
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Pre-generated Student Papers", subject="Science", duration_minutes=30,
        total_questions=1, randomize_questions=True,
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(question_text=f"Question {index}", question_type="MCQ", subject="Science", difficulty="easy", marks=1, created_by=creator.id)
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
    db_session.commit()

    validation = client.get(f"/exams/{exam.id}/validate-configuration", headers=get_auth_headers(creator))
    assert validation.status_code == 200
    assert validation.json()["valid"] is True
    assert validation.json()["assigned_student_count"] == 2
    assert validation.json()["papers_pre_generated"] == 2
    sessions = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).all()
    assert len(sessions) == 2
    assert all(session.selected_question_ids and len(session.selected_question_ids) == 1 for session in sessions)
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 2

    published = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert published.status_code == 200


def test_revalidation_repairs_duplicate_papers_in_existing_unstarted_sessions(client, db_session):
    creator = create_user(db_session, "examiner", "legacy_paper_creator@test.com")
    students = [
        create_user(db_session, "student", f"legacy_paper_student_{index}@test.com")
        for index in range(3)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Repair Existing Random Papers", subject="Science", duration_minutes=30,
        total_questions=1, randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 1}},
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(question_text=f"Legacy pool question {index}", question_type="MCQ", subject="Science", difficulty="easy", marks=1, created_by=creator.id)
        for index in range(3)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
        db_session.add(ExamSession(
            exam_id=exam.id,
            student_id=student.id,
            status=None if student.id == students[0].id else "not_started",
            selected_question_ids=[questions[0].id],
            question_marks_snapshot={str(questions[0].id): 1},
            visited_question_ids=[],
        ))
    db_session.commit()

    validation = client.get(f"/exams/{exam.id}/validate-configuration", headers=get_auth_headers(creator))

    assert validation.status_code == 200
    assert validation.json()["valid"] is True, validation.json()
    assert validation.json()["papers_pre_generated"] == 3
    sessions = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).all()
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 3
    assert all(session.question_marks_snapshot for session in sessions)


def test_limited_question_pool_can_generate_every_mathematically_available_distinct_paper(client, db_session):
    creator = create_user(db_session, "examiner", "limited_pool_creator@test.com")
    students = [
        create_user(db_session, "student", f"limited_pool_student_{index}@test.com")
        for index in range(6)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Limited Pool Exact Capacity", subject="Science", duration_minutes=30,
        total_questions=2, randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(question_text=f"Limited pool question {index}", question_type="MCQ", subject="Science", difficulty="easy", marks=1, created_by=creator.id)
        for index in range(4)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
    db_session.commit()

    validation = client.get(f"/exams/{exam.id}/validate-configuration", headers=get_auth_headers(creator))

    assert validation.status_code == 200
    assert validation.json()["valid"] is True
    assert validation.json()["distinct_papers_required"] == 6
    assert validation.json()["distinct_papers_proven"] == 6
    sessions = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).all()
    assert len(sessions) == 6
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 6


def test_publication_requires_revalidation_after_question_content_changes(client, db_session):
    creator = create_user(db_session, "examiner", "paper_revalidation_creator@test.com")
    student = create_user(db_session, "student", "paper_revalidation_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Revalidate Changed Question", subject="Science", duration_minutes=30,
        total_questions=1, randomize_questions=True,
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Original validation question", question_type="MCQ", subject="Science",
        difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True),
    ])
    db_session.commit()

    validate_exam_before_publish(client, exam.id, creator)
    question.question_text = "Changed after validation"
    db_session.commit()

    publish = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert publish.status_code == 409
    assert "Validate the examination paper" in publish.json()["detail"]


def test_marks_fallback_keeps_each_student_paper_at_the_configured_total(client, db_session):
    creator = create_user(db_session, "examiner", "paper_marks_fallback_creator@test.com")
    student = create_user(db_session, "student", "paper_marks_fallback_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Per Student Marks Fallback", subject="Science", duration_minutes=30,
        total_questions=2, total_marks=6, randomize_questions=True,
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(question_text=f"Written question {index}", question_type="short_answer", subject="Science", difficulty="medium", marks=4, created_by=creator.id)
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
    db_session.commit()

    validation = client.get(f"/exams/{exam.id}/validate-configuration", headers=get_auth_headers(creator))
    assert validation.status_code == 200
    assert validation.json()["valid"] is True
    session = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id, ExamSession.student_id == student.id).one()
    assert session.question_marks_snapshot is not None
    assert sum(session.question_marks_snapshot.values()) == 6
    assert all(2 <= value <= 4 for value in session.question_marks_snapshot.values())


def test_validation_blocks_publication_when_distinct_papers_are_insufficient(client, db_session):
    creator = create_user(db_session, "examiner", "paper_capacity_creator@test.com")
    students = [
        create_user(db_session, "student", "paper_capacity_one@test.com"),
        create_user(db_session, "student", "paper_capacity_two@test.com"),
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Insufficient Distinct Papers", subject="Science", duration_minutes=30,
        total_questions=2, randomize_questions=True,
        start_time=start.replace(tzinfo=None), end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(question_text=f"Fixed question {index}", question_type="MCQ", subject="Science", difficulty="easy", marks=1, created_by=creator.id)
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
    db_session.commit()

    validation = client.get(f"/exams/{exam.id}/validate-configuration", headers=get_auth_headers(creator))
    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert "Only 1 valid distinct paper(s)" in validation.json()["generation_error"]
    assert validation.json()["distinct_papers_proven"] == 1
    assert validation.json()["paper_capacity_shortfall"] == 1
    assert db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).count() == 0
    publish = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert publish.status_code == 409
    assert "Validate the examination paper" in publish.json()["detail"]


def test_exam_cannot_be_published_without_schedule_or_enough_questions(client, db_session):
    creator = create_user(db_session, "examiner", "publish_exam_incomplete@test.com")
    exam = Exam(
        title="Incomplete Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    response = client.post(
        f"/exams/{exam.id}/publish",
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Add enough questions to the Examination Bank before publishing."
    )


def test_only_exam_creator_can_publish_an_examination(client, db_session):
    owner = create_user(db_session, "examiner", "publish_exam_owner@test.com")
    other_creator = create_user(db_session, "examiner", "publish_exam_other@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Owned Examination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=owner.id,
    )
    db_session.add(exam)
    db_session.commit()

    response = client.post(
        f"/exams/{exam.id}/publish",
        headers=get_auth_headers(other_creator),
    )

    assert response.status_code == 403


def test_publishing_an_exam_twice_keeps_the_original_publication_time(client, db_session):
    creator = create_user(db_session, "examiner", "publish_exam_idempotent@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Idempotent Publication",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="One required question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=5,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    validate_exam_before_publish(client, exam.id, creator)
    first = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    second = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["published_at"] == first.json()["published_at"]



def test_unconfigured_random_papers_are_frozen_when_students_are_assigned(client, db_session):
    creator = create_user(db_session, "examiner", "fixed-paper-creator@test.com")
    first_student = create_user(db_session, "student", "fixed-paper-one@test.com")
    second_student = create_user(db_session, "student", "fixed-paper-two@test.com")

    start = datetime.now(timezone.utc) + timedelta(hours=1)
    exam_data = {
        "title": "Fixed Random Papers",
        "subject": "General Knowledge",
        "duration_minutes": 30,
        "total_questions": 2,
        "total_marks": 4,
        "randomize_questions": True,
        "selection_rules": {},
        "start_time": start.isoformat(),
        "end_time": (start + timedelta(hours=2)).isoformat(),
    }
    create_response = client.post(
        "/exams/",
        json=exam_data,
        headers=get_auth_headers(creator),
    )
    assert create_response.status_code == 201
    exam_id = create_response.json()["exam_id"]
    exam = db_session.query(Exam).filter(Exam.id == exam_id).first()

    questions = [
        QuestionBank(
            question_text="Fixed MCQ question one",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="Fixed MCQ question two",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="Fixed short-answer question",
            question_type="short_answer",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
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

    assign_response = client.post(
        f"/exams/{exam_id}/assignments",
        json={"student_ids": [first_student.id, second_student.id]},
        headers=get_auth_headers(creator),
    )
    assert assign_response.status_code == 200

    sessions = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id.in_([first_student.id, second_student.id]),
    ).all()
    assert len(sessions) == 2
    assert all(session.status == "not_started" for session in sessions)
    assert all(session.started_at is None for session in sessions)
    assert all(len(session.selected_question_ids) == 2 for session in sessions)

    question_marks = {question.id: question.marks for question in questions}
    question_by_id = {question.id: question for question in questions}
    session_by_student = {session.student_id: session for session in sessions}
    first_session = session_by_student[first_student.id]
    second_session = session_by_student[second_student.id]
    assert all(
        sum(question_marks[question_id] for question_id in session.selected_question_ids) == 4
        for session in sessions
    )
    # Without explicit type/difficulty counts, any mix is valid.
    # The paper must still contain the configured number of unique pool questions.
    assert all(
        len(session.selected_question_ids) == 2
        and len(set(session.selected_question_ids)) == 2
        and set(session.selected_question_ids).issubset(question_by_id)
        for session in sessions
    )
    assert set(first_session.selected_question_ids) != set(second_session.selected_question_ids)
    first_paper = list(first_session.selected_question_ids)
    revoke_response = client.delete(
        f"/exams/{exam_id}/assignments/{first_student.id}",
        headers=get_auth_headers(creator),
    )
    assert revoke_response.status_code == 200

    reassign_response = client.post(
        f"/exams/{exam_id}/assignments",
        json={"student_ids": [first_student.id]},
        headers=get_auth_headers(creator),
    )
    assert reassign_response.status_code == 200
    db_session.refresh(first_session)
    assert first_session.selected_question_ids == first_paper



def test_unconfigured_paper_allows_single_type_when_other_types_are_available(client, db_session):
    creator = create_user(db_session, "examiner", "mixed-paper-creator@test.com")
    student = create_user(db_session, "student", "mixed-paper-student@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    response = client.post(
        "/exams/",
        json={
            "title": "Require Mixed Question Types",
            "subject": "General Knowledge",
            "duration_minutes": 30,
            "total_questions": 2,
            "total_marks": 4,
            "randomize_questions": False,
            "selection_rules": {},
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=2)).isoformat(),
        },
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 201
    exam_id = response.json()["exam_id"]

    questions = [
        QuestionBank(
            question_text="MCQ one",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="MCQ two",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="Short answer",
            question_type="short_answer",
            subject="General Knowledge",
            difficulty="easy",
            marks=3,
        ),
    ]
    db_session.add_all(questions)
    db_session.commit()
    for order, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(
            exam_id=exam_id,
            question_id=question.id,
            question_order=order,
        ))
    db_session.commit()

    assignment_response = client.post(
        f"/exams/{exam_id}/assignments",
        json={"student_ids": [student.id]},
        headers=get_auth_headers(creator),
    )
    assert assignment_response.status_code == 200
    session = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student.id,
    ).one()
    question_by_id = {question.id: question for question in questions}
    assert len(session.selected_question_ids) == 2
    assert set(session.selected_question_ids) == {questions[0].id, questions[1].id}
    assert {
        question_by_id[question_id].question_type
        for question_id in session.selected_question_ids
    } == {"MCQ"}
    assert db_session.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student.id,
    ).first() is not None



def test_student_overview_uses_exact_frozen_random_paper_marks_and_count(client, db_session):
    creator = create_user(db_session, "examiner", "overview-paper-creator@test.com")
    student = create_user(db_session, "student", "overview-paper-student@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    create_response = client.post(
        "/exams/",
        json={
            "title": "Overview Exact Paper",
            "subject": "General Knowledge",
            "duration_minutes": 30,
            "total_questions": 2,
            "total_marks": 4,
            "randomize_questions": True,
            "selection_rules": {},
            "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=2)).isoformat(),
        },
        headers=get_auth_headers(creator),
    )
    assert create_response.status_code == 201
    exam_id = create_response.json()["exam_id"]

    questions = [
        QuestionBank(
            question_text="Overview MCQ one",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="Overview MCQ two",
            question_type="MCQ",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
        QuestionBank(
            question_text="Overview short answer",
            question_type="short_answer",
            subject="General Knowledge",
            difficulty="easy",
            marks=2,
        ),
    ]
    db_session.add_all(questions)
    db_session.commit()
    for order, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(
            exam_id=exam_id,
            question_id=question.id,
            question_order=order,
        ))
    db_session.add(ExamAssignment(
        exam_id=exam_id,
        student_id=student.id,
        assigned_by=creator.id,
        is_active=True,
    ))
    db_session.commit()
    validate_exam_before_publish(client, exam_id, creator)
    publish_response = client.post(f"/exams/{exam_id}/publish", headers=get_auth_headers(creator))
    assert publish_response.status_code == 200

    response = client.get(
        "/exams/student-overview",
        headers=get_auth_headers(student),
    )
    assert response.status_code == 200
    item = response.json()["examinations"][0]
    assert item["total_questions"] == 2
    assert item["maximum_marks"] == 4
    assert sum(group["count"] for group in item["question_breakdown"]) == 2
    assert {group["question_type"] for group in item["question_breakdown"]} == {"MCQ", "short_answer"}

    session = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student.id,
    ).first()
    assert session is not None
    assert len(session.selected_question_ids) == 2


def test_exam_specific_marks_override_different_bank_marks_across_add_assign_and_list(client, db_session):
    creator = create_user(db_session, "examiner", "exam_override_full_flow@test.com")
    exam = Exam(
        title="Examination-Specific Marks",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        selection_rules={
            "group_counts": {"easy|MCQ": 2},
            "marks_by_group": {"easy|MCQ": 5},
        },
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    question_ids = []
    for number, bank_marks in enumerate((2, 9), start=1):
        response = client.post(
            f"/exams/{exam.id}/questions",
            json={
                "question_text": f"Question {number}",
                "question_type": "MCQ",
                "subject": "Science",
                "difficulty": "easy",
                "marks": bank_marks,
                "options": ["A", "B"],
                "correct_option_index": 0,
            },
            headers=get_auth_headers(creator),
        )
        assert response.status_code == 201
        question_ids.append(response.json()["question_id"])

    assignment_response = client.put(
        f"/exams/{exam.id}/questions",
        json=question_ids,
        headers=get_auth_headers(creator),
    )
    assert assignment_response.status_code == 200

    assert db_session.get(QuestionBank, question_ids[0]).marks == 2
    assert db_session.get(QuestionBank, question_ids[1]).marks == 9

    list_response = client.get("/exams", headers=get_auth_headers(creator))
    assert list_response.status_code == 200
    listed_exam = next(
        item for item in list_response.json()
        if item["id"] == exam.id
    )
    assert listed_exam["max_marks"] == 10


def test_exam_creation_accepts_exam_specific_marks_by_group(client, db_session):
    creator = create_user(db_session, "examiner", "create_group_marks@test.com")
    exam_data = valid_exam_data()
    exam_data["total_questions"] = 1
    exam_data["total_marks"] = None
    exam_data["selection_rules"] = {
        "group_counts": {"easy|MCQ": 1},
        "marks_by_group": {"easy|MCQ": 7},
    }

    response = client.post(
        "/exams/",
        json=exam_data,
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 201
    exam = db_session.get(Exam, response.json()["exam_id"])
    assert exam.selection_rules["marks_by_group"]["easy|MCQ"] == 7


def test_question_timer_only_paper_rejects_selected_groups_without_timers(db_session):
    from app.services.session_service import generate_session_question_ids

    creator = create_user(db_session, "examiner", "timer_coverage_creator@test.com")
    exam = Exam(
        title="Question Timer Coverage",
        subject="Science",
        duration_minutes=None,
        total_questions=1,
        selection_rules={
            "group_counts": {"easy|MCQ": 1},
            "question_time_limits": {"medium|MCQ": 30},
        },
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Question without a configured group timer",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    try:
        generate_session_question_ids(exam=exam, student_id=creator.id, db=db_session)
    except ValueError as error:
        assert "every question in the selected paper" in str(error)
    else:
        raise AssertionError("Paper generation should reject a selected question without a timer.")


def test_exam_assignment_rejects_missing_exam_specific_marks_for_selected_group(client, db_session):
    creator = create_user(db_session, "examiner", "missing_group_mark_creator@test.com")
    exam = Exam(
        title="Incomplete Group Marks",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        selection_rules={"marks_by_group": {"medium|MCQ": 5}},
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Easy question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/questions",
        json=[question.id],
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 400
    assert "Maximum marks must be configured" in response.json()["detail"]
    assert db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id
    ).count() == 1


def test_question_marks_endpoint_cannot_enable_group_marks_while_total_marks_mode_is_active(client, db_session):
    creator = create_user(db_session, "examiner", "exclusive_marks_mode@test.com")
    exam = Exam(
        title="Total Marks Mode",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        total_marks=2,
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="One question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"marks_by_group": {"easy|MCQ": 5}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 409
    db_session.refresh(exam)
    assert exam.total_marks == 2
    assert exam.selection_rules is None
    assert db_session.get(QuestionBank, question.id).marks == 2


def test_question_bank_marks_mode_accepts_total_marks_without_allowing_mark_edits(client, db_session):
    creator = create_user(db_session, "examiner", "bank_marks_total@test.com")
    exam = Exam(
        title="Question Bank Marks with Total",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        total_marks=3,
        selection_rules={"marks_mode": "question_bank"},
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Original bank-marked question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=3,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"question_marks": {str(question.id): 5}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 409
    assert "Question-bank marks are locked" in response.json()["detail"]
    db_session.refresh(question)
    assert question.marks == 3
    assert exam.total_marks == 3
    assert exam.selection_rules["marks_mode"] == "question_bank"


def test_total_marks_mode_saves_individual_question_marks_and_blocks_invalid_papers(client, db_session):
    creator = create_user(db_session, "examiner", "individual_marks_total@test.com")
    exam = Exam(
        title="Individual Marks Total Mode",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        total_marks=2,
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="One question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={"question_marks": {str(question.id): 5}},
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    db_session.refresh(question)
    assert question.marks == 2
    assert exam.selection_rules["question_marks"][str(question.id)] == 5

    question_list = client.get(
        f"/exams/{exam.id}/questions",
        headers=get_auth_headers(creator),
    )
    assert question_list.status_code == 200
    assert question_list.json()["questions"][0]["marks"] == 5
    marks_settings = client.get(
        f"/exams/{exam.id}/question-marks",
        headers=get_auth_headers(creator),
    )
    assert marks_settings.status_code == 200
    assert marks_settings.json()["question_marks"][str(question.id)] == 5

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert validation.json()["issues"]
    assert validation.json()["suggestions"]


def test_exam_can_accept_partial_questions_from_a_configured_group_until_pool_is_complete(
    client, db_session
):
    creator = create_user(db_session, "examiner", "partial_group_pool@test.com")
    exam = Exam(
        title="Partial Configured Group Pool",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=False,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()

    first_question = QuestionBank(
        question_text="First easy MCQ",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(first_question)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=first_question.id,
        question_order=1,
    ))
    db_session.commit()

    partial_response = client.put(
        f"/exams/{exam.id}/questions",
        json=[first_question.id],
        headers=get_auth_headers(creator),
    )
    assert partial_response.status_code == 200
    assert partial_response.json()["total_assigned"] == 1

    # A partial pool can be saved, but it cannot yet produce the required paper.
    incomplete_validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert incomplete_validation.status_code == 200
    assert incomplete_validation.json()["valid"] is False
    assert incomplete_validation.json()["issues"]
    assert incomplete_validation.json()["suggestions"]

    second_question = QuestionBank(
        question_text="Second easy MCQ",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(second_question)
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=second_question.id,
        question_order=2,
    ))
    db_session.commit()

    complete_response = client.put(
        f"/exams/{exam.id}/questions",
        json=[first_question.id, second_question.id],
        headers=get_auth_headers(creator),
    )
    assert complete_response.status_code == 200
    assert complete_response.json()["total_assigned"] == 2

    complete_validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert complete_validation.status_code == 200
    assert complete_validation.json()["valid"] is True




def test_editing_exam_accepts_questions_from_different_subjects(client, db_session):
    creator = create_user(db_session, "examiner", "edit_mixed_subjects@test.com")
    exam = Exam(
        title="Mathematics Examination",
        subject="Mathematics",
        duration_minutes=2,
        total_questions=2,
        randomize_questions=False,
        selection_rules={},
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text="A science question",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            created_by=creator.id,
        ),
        QuestionBank(
            question_text="A history question",
            question_type="MCQ",
            subject="History",
            difficulty="easy",
            marks=1,
            created_by=creator.id,
        ),
    ]
    db_session.add(exam)
    db_session.flush()
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    update_data = valid_exam_data()
    update_data["title"] = "Edited Mixed Subject Examination"
    update_data["subject"] = "Mathematics"
    update_data["duration_minutes"] = 2
    update_data["total_questions"] = 2
    update_data["selection_rules"] = {
        "group_counts": {"easy|MCQ": 2},
        "question_time_limits": {"easy|MCQ": 30},
    }

    response = client.put(
        f"/exams/{exam.id}",
        json=update_data,
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 200
    db_session.refresh(exam)
    assert exam.title == "Edited Mixed Subject Examination"


def test_editing_exam_rejects_individual_question_time_above_overall_duration(client, db_session):
    creator = create_user(db_session, "examiner", "edit_timer_budget@test.com")
    exam = Exam(
        title="Timer Budget Examination",
        subject="Mathematics",
        duration_minutes=1,
        total_questions=2,
        randomize_questions=False,
        selection_rules={},
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Timed question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            created_by=creator.id,
        )
        for index in range(2)
    ]
    db_session.add(exam)
    db_session.flush()
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    update_data = valid_exam_data()
    update_data["duration_minutes"] = 1
    update_data["total_questions"] = 2
    update_data["selection_rules"] = {
        "group_counts": {"easy|MCQ": 2},
        "question_time_limits": {"easy|MCQ": 40},
    }

    response = client.put(
        f"/exams/{exam.id}",
        json=update_data,
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 400
    assert "exceeds the overall examination duration" in response.json()["detail"]



def test_configuration_solution_is_preview_only_and_reduces_only_selected_group(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_solution_creator@test.com")
    exam = Exam(
        title="Configuration Solution Preview",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Available easy MCQ",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert len(validation.json()["issues"]) == 2
    assert validation.json()["solution_issue_indexes"] == [1]

    solution = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 1},
        headers=get_auth_headers(creator),
    )
    assert solution.status_code == 200
    proposed = solution.json()["proposed_configuration"]
    assert proposed["total_questions"] == 1
    assert proposed["selection_rules"]["group_counts"]["easy|MCQ"] == 1
    assert solution.json()["changes"]

    # Generating a solution must never save it automatically.
    db_session.refresh(exam)
    assert exam.total_questions == 2
    assert exam.selection_rules["group_counts"]["easy|MCQ"] == 2




def test_configuration_solution_keeps_total_marks_by_proposing_available_group_mix(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_solution_group_mix@test.com")
    exam = Exam(
        title="Exact Marks Group Mix",
        subject="Science",
        duration_minutes=30,
        total_questions=5,
        total_marks=25,
        selection_rules={
            "marks_mode": "question_bank",
            "group_counts": {"easy|MCQ": 5},
        },
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Easy question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=4,
            created_by=creator.id,
        )
        for index in range(5)
    ] + [
        QuestionBank(
            question_text=f"Hard question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="hard",
            marks=5,
            created_by=creator.id,
        )
        for index in range(5)
    ]
    db_session.add(exam)
    db_session.flush()
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert validation.json()["solution_issue_indexes"] == [0]

    solution = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 0},
        headers=get_auth_headers(creator),
    )
    assert solution.status_code == 200
    proposed = solution.json()["proposed_configuration"]
    assert proposed["total_questions"] == 5
    assert proposed["total_marks"] == 25
    assert proposed["selection_rules"]["group_counts"] == {"hard|MCQ": 5}

    # A generated proposal is preview-only until the creator applies it.
    db_session.refresh(exam)
    assert exam.total_questions == 5
    assert exam.total_marks == 25
    assert exam.selection_rules["group_counts"] == {"easy|MCQ": 5}


def test_configuration_solution_proposes_attainable_total_marks_for_fixed_group_counts(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_solution_marks_total@test.com")
    exam = Exam(
        title="Attainable Marks Total",
        subject="Science",
        duration_minutes=30,
        total_questions=5,
        total_marks=25,
        selection_rules={
            "marks_mode": "question_bank",
            "group_counts": {"easy|MCQ": 5},
        },
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Easy MCQ {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=4,
            created_by=creator.id,
        )
        for index in range(5)
    ]
    db_session.add(exam)
    db_session.flush()
    db_session.add_all(questions)
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert validation.json()["solution_issue_indexes"] == [0]

    solution = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 0},
        headers=get_auth_headers(creator),
    )
    assert solution.status_code == 200
    proposed = solution.json()["proposed_configuration"]
    assert proposed["total_questions"] == 5
    assert proposed["total_marks"] == 20
    assert proposed["selection_rules"]["group_counts"] == {"easy|MCQ": 5}

    db_session.refresh(exam)
    assert exam.total_marks == 25
    assert exam.selection_rules["group_counts"] == {"easy|MCQ": 5}


def test_configuration_solution_preserves_fixed_total_marks_and_exam_ownership(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_solution_owner@test.com")
    other_creator = create_user(db_session, "examiner", "configuration_solution_other@test.com")
    exam = Exam(
        title="Fixed Marks Configuration",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=10,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="One available question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=5,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
    ))
    db_session.commit()

    forbidden = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 1},
        headers=get_auth_headers(other_creator),
    )
    assert forbidden.status_code == 403

    solution = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 1},
        headers=get_auth_headers(creator),
    )
    assert solution.status_code == 200
    proposed = solution.json()["proposed_configuration"]
    assert proposed["total_questions"] == 1
    assert proposed["total_marks"] == 5
    assert proposed["selection_rules"]["group_counts"]["easy|MCQ"] == 1
    db_session.refresh(exam)
    assert exam.total_questions == 2
    assert exam.total_marks == 10


def test_unpublished_assigned_exam_is_hidden_from_all_student_exam_sections(client, db_session):
    creator = create_user(db_session, "examiner", "unpublished_visibility_owner@test.com")
    student = create_user(db_session, "student", "unpublished_visibility_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    exam = Exam(
        title="Hidden Until Published", subject="Science", duration_minutes=30,
        total_questions=1, start_time=start, end_time=start + timedelta(hours=1),
        published_at=None, created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    db_session.add(ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True))
    db_session.commit()

    listing = client.get("/exams/", headers=get_auth_headers(student))
    overview = client.get("/exams/student-overview", headers=get_auth_headers(student))
    assert listing.status_code == 200
    assert all(item["id"] != exam.id for item in listing.json())
    assert overview.status_code == 200
    assert all(item["id"] != exam.id for item in overview.json()["examinations"])


def test_exam_can_be_assigned_before_schedule_and_unpublished_schedule_can_be_replaced_after_start(client, db_session):
    creator = create_user(db_session, "examiner", "assign_before_schedule_owner@test.com")
    student = create_user(db_session, "student", "assign_before_schedule_student@test.com")
    exam = Exam(
        title="Assign First Then Schedule", subject="Science", duration_minutes=30,
        total_questions=1, total_marks=1, randomize_questions=False, created_by=creator.id,
    )
    question = QuestionBank(
        question_text="One mark question", question_type="MCQ", subject="Science",
        difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    assigned = client.post(
        f"/exams/{exam.id}/assignments", json={"student_ids": [student.id]},
        headers=get_auth_headers(creator),
    )
    assert assigned.status_code == 200
    session = db_session.query(ExamSession).filter_by(exam_id=exam.id, student_id=student.id).one()
    assert session.status == "not_started"

    first_start = datetime.now(timezone.utc) + timedelta(minutes=30)
    first_end = first_start + timedelta(hours=1)
    scheduled = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": first_start.isoformat(), "end_time": first_end.isoformat()},
        headers=get_auth_headers(creator),
    )
    assert scheduled.status_code == 200

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam.start_time = now - timedelta(minutes=5)
    exam.end_time = now + timedelta(minutes=30)
    db_session.commit()
    replacement_start = datetime.now(timezone.utc) + timedelta(hours=2)
    replacement_end = replacement_start + timedelta(hours=1)
    rescheduled = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": replacement_start.isoformat(), "end_time": replacement_end.isoformat()},
        headers=get_auth_headers(creator),
    )
    assert rescheduled.status_code == 200
    db_session.refresh(session)
    assert session.prestart_expires_at == exam.end_time


def test_student_access_cannot_be_revoked_at_or_after_schedule_start(client, db_session):
    creator = create_user(db_session, "examiner", "revoke_deadline_owner@test.com")
    student = create_user(db_session, "student", "revoke_deadline_student@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Revoke Deadline", subject="Science", duration_minutes=30, total_questions=1,
        start_time=now - timedelta(minutes=1), end_time=now + timedelta(hours=1),
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.flush()
    assignment = ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True)
    db_session.add(assignment)
    db_session.commit()

    response = client.delete(
        f"/exams/{exam.id}/assignments/{student.id}", headers=get_auth_headers(creator),
    )
    assert response.status_code == 409
    assert assignment.is_active is True


def test_missed_unpublished_start_can_be_rescheduled_before_publication(client, db_session):
    creator = create_user(db_session, "examiner", "missed_publish_owner@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam = Exam(
        title="Missed Publication Window", subject="Science", duration_minutes=30,
        total_questions=1, start_time=now - timedelta(minutes=5),
        end_time=now + timedelta(hours=1), created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Ready question", question_type="MCQ", subject="Science",
        difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    blocked = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert blocked.status_code == 409
    assert "new future examination schedule" in blocked.json()["detail"]

    new_start = datetime.now(timezone.utc) + timedelta(hours=2)
    new_end = new_start + timedelta(hours=1)
    schedule = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": new_start.isoformat(), "end_time": new_end.isoformat()},
        headers=get_auth_headers(creator),
    )
    assert schedule.status_code == 200
    validate_exam_before_publish(client, exam.id, creator)
    published = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert published.status_code == 200


def test_published_exam_schedule_cannot_change_without_unpublishing(client, db_session):
    creator = create_user(db_session, "examiner", "published_schedule_lock_owner@test.com")
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    start = now - timedelta(minutes=5)
    end = now + timedelta(minutes=30)
    exam = Exam(
        title="Published Schedule Lock", subject="Science", duration_minutes=30,
        total_questions=1, start_time=start, end_time=end,
        published_at=now - timedelta(hours=1), created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    extended_end = datetime.now(timezone.utc) + timedelta(hours=1)
    blocked_end_change = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": start.replace(tzinfo=timezone.utc).isoformat(), "end_time": extended_end.isoformat()},
        headers=get_auth_headers(creator),
    )
    assert blocked_end_change.status_code == 409
    assert "unpublish" in blocked_end_change.json()["detail"].casefold()
    db_session.refresh(exam)
    assert exam.start_time == start
    assert exam.end_time == end

    changed_start = datetime.now(timezone.utc) + timedelta(hours=2)
    blocked_start_change = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": changed_start.isoformat(), "end_time": (changed_start + timedelta(hours=1)).isoformat()},
        headers=get_auth_headers(creator),
    )
    assert blocked_start_change.status_code == 409


def test_unpublished_exam_can_be_unpublished_before_start_and_republished(client, db_session):
    creator = create_user(db_session, "examiner", "unpublish_owner@test.com")
    student = create_user(db_session, "student", "unpublish_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    exam = Exam(
        title="Unpublish Before Start", subject="Science", duration_minutes=30,
        total_questions=1, start_time=start, end_time=start + timedelta(hours=1),
        published_at=datetime.now(timezone.utc).replace(tzinfo=None), created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Unpublish test question", question_type="MCQ",
        subject="Science", difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True),
    ])
    db_session.commit()

    response = client.post(f"/exams/{exam.id}/unpublish", headers=get_auth_headers(creator))
    assert response.status_code == 200
    db_session.refresh(exam)
    assert exam.published_at is None
    overview = client.get("/exams/student-overview", headers=get_auth_headers(student))
    assert all(item["id"] != exam.id for item in overview.json()["examinations"])


def test_bulk_question_settings_save_marks_and_penalties_together(client, db_session):
    creator = create_user(db_session, "examiner", "bulk_question_settings_owner@test.com")
    exam = Exam(
        title="Bulk Question Settings", subject="Science", duration_minutes=30,
        total_questions=2, total_marks=5, negative_marking=True, randomize_questions=True,
        selection_rules={"marks_mode": "total", "mandatory_questions_enabled": True, "mandatory_question_count": 1}, created_by=creator.id,
    )
    first = QuestionBank(
        question_text="First question", question_type="MCQ", subject="Science",
        difficulty="easy", marks=1, negative_marks=0, created_by=creator.id,
    )
    second = QuestionBank(
        question_text="Second question", question_type="short_answer", subject="Science",
        difficulty="medium", marks=2, negative_marks=0, created_by=creator.id,
    )
    db_session.add_all([exam, first, second])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=first.id, question_order=1),
        ExamQuestion(exam_id=exam.id, question_id=second.id, question_order=2),
    ])
    db_session.commit()

    response = client.put(
        f"/exams/{exam.id}/question-marks",
        json={
            "question_marks": {str(first.id): 2.5, str(second.id): 2.5},
            "negative_marks_by_question": {str(first.id): 0.5, str(second.id): 1.0},
            "mandatory_status_by_question": {str(first.id): True, str(second.id): False},
        },
        headers=get_auth_headers(creator),
    )
    assert response.status_code == 200
    db_session.refresh(exam)
    assert exam.selection_rules["question_marks"] == {str(first.id): 2.5, str(second.id): 2.5}
    assert exam.selection_rules["negative_marks_by_question"] == {str(first.id): 0.5, str(second.id): 1.0}
    assert db_session.query(ExamQuestion).filter_by(exam_id=exam.id, question_id=first.id).one().is_mandatory is True
    assert db_session.query(ExamQuestion).filter_by(exam_id=exam.id, question_id=second.id).one().is_mandatory is False
    assert db_session.get(QuestionBank, first.id).marks == 1
    assert db_session.get(QuestionBank, second.id).marks == 2


def test_published_unscheduled_exam_appears_in_student_unscheduled_section(client, db_session):
    creator = create_user(db_session, "examiner", "unscheduled_publish_owner@test.com")
    student = create_user(db_session, "student", "unscheduled_publish_student@test.com")
    exam = Exam(
        title="Published But Unscheduled", subject="Science", duration_minutes=30,
        total_questions=1, randomize_questions=False, created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Unscheduled exam question", question_type="MCQ",
        subject="Science", difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1),
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True),
    ])
    db_session.commit()

    validate_exam_before_publish(client, exam.id, creator)
    publish = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert publish.status_code == 200
    overview = client.get("/exams/student-overview", headers=get_auth_headers(student))
    assert overview.status_code == 200
    item = next(value for value in overview.json()["examinations"] if value["id"] == exam.id)
    assert item["category"] == "unscheduled"
    assert item["can_start"] is False
    assert item["start_time"] is None
    assert item["end_time"] is None


def test_publish_rejects_a_partially_entered_schedule(client, db_session):
    creator = create_user(db_session, "examiner", "partial_schedule_owner@test.com")
    exam = Exam(
        title="Partial Schedule", subject="Science", duration_minutes=30,
        total_questions=1, start_time=datetime.now(timezone.utc) + timedelta(hours=1),
        end_time=None, created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Schedule question", question_type="MCQ",
        subject="Science", difficulty="easy", marks=1, created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    response = client.post(f"/exams/{exam.id}/publish", headers=get_auth_headers(creator))
    assert response.status_code == 409
    assert "both the examination start and end times" in response.json()["detail"]



def test_configuration_solution_repairs_group_shortage_with_fixed_total_marks(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_solution_fixed_marks@test.com")
    exam = Exam(
        title="Fixed Marks Group Shortage",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=4,
        selection_rules={"marks_mode": "question_bank", "group_counts": {"easy|MCQ": 2}},
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="Only available easy MCQ",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=2,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=1))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["solution_issue_indexes"] == [1]

    solution = client.post(
        f"/exams/{exam.id}/configuration-solution",
        json={"issue_index": 1},
        headers=get_auth_headers(creator),
    )
    assert solution.status_code == 200
    proposed = solution.json()["proposed_configuration"]
    assert proposed["total_questions"] == 1
    assert proposed["selection_rules"]["group_counts"]["easy|MCQ"] == 1
    assert proposed["total_marks"] == 2
    db_session.refresh(exam)
    assert exam.total_questions == 2
    assert exam.total_marks == 4


def test_assignment_stream_reports_server_progress_and_commits_before_100_percent(client, db_session):
    examiner = create_user(db_session, "examiner", "assignment_stream_examiner@test.com")
    student = create_user(db_session, "student", "assignment_stream_student@test.com")
    exam = Exam(
        title="Assignment progress stream",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=examiner.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.post(
        f"/exams/{exam.id}/assignments",
        json={"student_ids": [student.id]},
        headers={**get_auth_headers(examiner), "Accept": "text/event-stream"},
    )

    assert response.status_code == 200
    events = []
    current_event = None
    for line in response.text.splitlines():
        if line.startswith("event: "):
            current_event = line[7:]
        elif line.startswith("data: ") and current_event:
            import json
            events.append((current_event, json.loads(line[6:])))
            current_event = None

    progress_values = [payload["progress"] for name, payload in events if name == "progress"]
    assert progress_values == sorted(progress_values)
    assert progress_values[0] == 12
    for milestone in (25, 38, 50, 62, 75, 87):
        assert milestone in progress_values
    assert [name for name, _ in events][-1] == "complete"
    assert events[-1][1]["progress"] == 100
    assert db_session.query(ExamAssignment).filter_by(
        exam_id=exam.id, student_id=student.id, is_active=True
    ).count() == 1


def test_assignment_stream_reports_validation_errors_without_committing(client, db_session):
    examiner = create_user(db_session, "examiner", "assignment_stream_error_examiner@test.com")
    student = create_user(db_session, "student", "assignment_stream_error_student@test.com")
    exam = Exam(
        title="Assignment progress error",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        created_by=examiner.id,
    )
    db_session.add(exam)
    db_session.commit()
    db_session.refresh(exam)

    response = client.post(
        f"/exams/{exam.id}/assignments",
        json={"student_ids": [student.id, student.id]},
        headers={**get_auth_headers(examiner), "Accept": "text/event-stream"},
    )

    assert response.status_code == 200
    assert "event: error" in response.text
    assert "Duplicate student IDs are not allowed." in response.text
    assert db_session.query(ExamAssignment).filter_by(exam_id=exam.id).count() == 0


def test_schedule_update_rejects_closing_time_at_or_before_opening_time(client, db_session):
    creator = create_user(db_session, "examiner", "schedule_order_owner@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=2)
    end = start + timedelta(hours=1)
    exam = Exam(
        title="Schedule Order Validation",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=start,
        end_time=end,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    original_start = start.replace(tzinfo=None)
    original_end = end.replace(tzinfo=None)

    response = client.patch(
        f"/exams/{exam.id}/schedule",
        json={"start_time": start.isoformat(), "end_time": start.isoformat()},
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 400
    assert "End time must be after start time" in response.json()["detail"]
    db_session.refresh(exam)
    assert exam.start_time == original_start
    assert exam.end_time == original_end


def test_general_configuration_save_without_schedule_fields_preserves_saved_schedule(client, db_session):
    creator = create_user(db_session, "examiner", "configuration_schedule_preserve@test.com")
    start = datetime.now(timezone.utc) + timedelta(hours=2)
    end = start + timedelta(hours=1)
    exam = Exam(
        title="Preserve Saved Schedule",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        total_marks=1,
        start_time=start,
        end_time=end,
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()
    original_start = start.replace(tzinfo=None)
    original_end = end.replace(tzinfo=None)

    update_data = valid_exam_data()
    update_data["title"] = "Updated Configuration Only"
    update_data["total_questions"] = 1
    update_data["total_marks"] = 1
    update_data["selection_rules"] = {}
    update_data.pop("start_time")
    update_data.pop("end_time")

    response = client.put(
        f"/exams/{exam.id}",
        json=update_data,
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 200
    db_session.refresh(exam)
    assert exam.title == "Updated Configuration Only"
    assert exam.start_time == original_start
    assert exam.end_time == original_end


def test_published_exam_must_be_unpublished_before_question_bank_changes(client, db_session):
    creator = create_user(db_session, "examiner", "published_bank_lock_creator@test.com")
    exam = Exam(
        title="Published Question Bank Lock",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=True,
        start_time=(datetime.now(timezone.utc) + timedelta(days=1)).replace(tzinfo=None),
        end_time=(datetime.now(timezone.utc) + timedelta(days=1, hours=1)).replace(tzinfo=None),
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    response = client.delete(
        f"/exams/{exam.id}/question-bank",
        headers=get_auth_headers(creator),
    )

    assert response.status_code == 409
    assert "unpublish" in response.json()["detail"].casefold()


def test_exam_summary_uses_the_saved_per_student_fallback_marks(db_session):
    from app.routers.exam_sessions import _build_exam_summary

    creator = create_user(db_session, "examiner", "paper_summary_marks_creator@test.com")
    student = create_user(db_session, "student", "paper_summary_marks_student@test.com")
    exam = Exam(
        title="Per Student Mark Summary",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=True,
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Summary fallback question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    session = ExamSession(
        exam_id=exam.id,
        student_id=student.id,
        status="not_started",
        selected_question_ids=[question.id for question in questions],
        question_marks_snapshot={str(question.id): 3 for question in questions},
        visited_question_ids=[],
    )
    db_session.add(session)
    db_session.commit()

    summary = _build_exam_summary(session, exam, db_session)

    assert summary["maximum_marks"] == 6
    assert all(
        item["positive_marks_per_question"] == 3
        for item in summary["marking_scheme"]
    )


def test_published_exam_blocks_assignment_and_schedule_edits(client, db_session):
    creator = create_user(db_session, "examiner", "published_assignment_lock_creator@test.com")
    student = create_user(db_session, "student", "published_assignment_lock_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Published Assignment Lock",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        randomize_questions=True,
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        published_at=datetime.now(timezone.utc).replace(tzinfo=None),
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    assignment = client.post(
        f"/exams/{exam.id}/assignments",
        json={"student_ids": [student.id]},
        headers=get_auth_headers(creator),
    )
    schedule = client.patch(
        f"/exams/{exam.id}/schedule",
        json={
            "start_time": (start + timedelta(hours=1)).isoformat(),
            "end_time": (start + timedelta(hours=2)).isoformat(),
        },
        headers=get_auth_headers(creator),
    )

    assert assignment.status_code == 409
    assert "unpublish" in assignment.json()["detail"].casefold()
    assert schedule.status_code == 409
    assert "unpublish" in schedule.json()["detail"].casefold()


def test_random_papers_reuse_question_ids_only_after_capacity_is_exhausted_and_vary_marks(client, db_session):
    creator = create_user(db_session, "examiner", "paper_capacity_marks_fallback_creator@test.com")
    students = [
        create_user(db_session, "student", f"paper_capacity_marks_fallback_student_{index}@test.com")
        for index in range(2)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Question Capacity Then Marks Fallback",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=True,
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Fallback paper question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(
            exam_id=exam.id,
            student_id=student.id,
            assigned_by=creator.id,
            is_active=True,
        ))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200, validation.json()
    payload = validation.json()
    assert payload["valid"] is True, payload
    assert payload["assigned_student_count"] == 2
    assert payload["papers_pre_generated"] == 2
    assert payload["distinct_papers_proven"] == 2
    assert "marks_fallback_used" not in payload

    sessions = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam.id
    ).order_by(ExamSession.student_id.asc()).all()
    assert len(sessions) == 2
    assert frozenset(sessions[0].selected_question_ids) == frozenset(sessions[1].selected_question_ids)
    assert sessions[0].question_marks_snapshot != sessions[1].question_marks_snapshot
    for session in sessions:
        assert sum(session.question_marks_snapshot.values()) == 6
        assert all(2 <= value <= 4 for value in session.question_marks_snapshot.values())



def test_all_distinct_question_combinations_are_used_before_reusing_a_paper_with_new_marks(client, db_session):
    creator = create_user(db_session, "examiner", "paper_all_combos_before_marks_creator@test.com")
    students = [
        create_user(db_session, "student", f"paper_all_combos_before_marks_student_{index}@test.com")
        for index in range(4)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Use Every Question Combination First",
        subject="Science",
        duration_minutes=30,
        total_questions=3,
        total_marks=8,
        randomize_questions=True,
        selection_rules={
            "mandatory_questions_enabled": True,
            "mandatory_question_count": 1,
            "marks_mode": "total",
        },
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    mandatory = QuestionBank(
        question_text="Mandatory common question",
        question_type="MCQ",
        subject="Science",
        difficulty="medium",
        marks=2,
        created_by=creator.id,
    )
    optional_questions = [
        QuestionBank(
            question_text=f"Optional question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(3)
    ]
    db_session.add_all([exam, mandatory, *optional_questions])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=mandatory.id,
        question_order=1,
        is_mandatory=True,
    ))
    for index, question in enumerate(optional_questions, start=2):
        db_session.add(ExamQuestion(
            exam_id=exam.id,
            question_id=question.id,
            question_order=index,
            is_mandatory=False,
        ))
    for student in students:
        db_session.add(ExamAssignment(
            exam_id=exam.id,
            student_id=student.id,
            assigned_by=creator.id,
            is_active=True,
        ))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200, validation.json()
    payload = validation.json()
    assert payload["valid"] is True, payload
    assert payload["papers_pre_generated"] == 4
    assert payload["distinct_papers_proven"] == 4
    assert "marks_fallback_used" not in payload

    sessions = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam.id
    ).order_by(ExamSession.student_id.asc()).all()
    assert len(sessions) == 4
    paper_sets = [frozenset(session.selected_question_ids) for session in sessions]
    assert len(set(paper_sets)) == 3
    for session in sessions:
        snapshot = session.question_marks_snapshot
        assert snapshot[str(mandatory.id)] == 2
        assert sum(snapshot.values()) == 8
        assert all(2 <= snapshot[str(question.id)] <= 4 for question in optional_questions if str(question.id) in snapshot)

    repeated_set = next(paper_set for paper_set in set(paper_sets) if paper_sets.count(paper_set) == 2)
    repeated_sessions = [
        session for session in sessions
        if frozenset(session.selected_question_ids) == repeated_set
    ]
    assert repeated_sessions[0].question_marks_snapshot != repeated_sessions[1].question_marks_snapshot


def test_random_paper_generation_exhausts_combinations_beyond_legacy_sampling_cap(client, db_session):
    creator = create_user(db_session, "examiner", "combination_capacity_creator@test.com")
    students = [
        create_user(db_session, "student", f"combination_capacity_student_{index}@test.com")
        for index in range(257)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Exhaustive Combination Capacity",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        randomize_questions=True,
        selection_rules={"group_counts": {"easy|MCQ": 2}},
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Combination capacity question {index}",
            question_type="MCQ",
            subject="Science",
            difficulty="easy",
            marks=1,
            created_by=creator.id,
        )
        for index in range(24)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True)
        for student in students
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200
    assert validation.json()["valid"] is True, validation.json()
    assert validation.json()["distinct_papers_required"] == 257
    assert validation.json()["distinct_papers_proven"] == 257
    sessions = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).all()
    assert len(sessions) == 257
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 257


def test_marks_fallback_is_used_only_after_exact_marks_cannot_fill_unique_question_sets(client, db_session):
    creator = create_user(db_session, "examiner", "fallback_unique_creator@test.com")
    students = [
        create_user(db_session, "student", f"fallback_unique_student_{index}@test.com")
        for index in range(2)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Unique Papers With Per Student Marks",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=True,
        selection_rules={"group_counts": {"medium|short_answer": 2}},
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Fallback uniqueness question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(3)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True)
        for student in students
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200
    assert validation.json()["valid"] is True, validation.json()
    assert validation.json()["distinct_papers_proven"] == 2
    sessions = db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).all()
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 2
    for session in sessions:
        assert round(sum(session.question_marks_snapshot.values()), 2) == 6
        assert all(2 <= value <= 4 for value in session.question_marks_snapshot.values())


def test_random_exam_with_only_mandatory_questions_cannot_assign_identical_papers_to_multiple_students(client, db_session):
    creator = create_user(db_session, "examiner", "mandatory_only_creator@test.com")
    students = [
        create_user(db_session, "student", f"mandatory_only_student_{index}@test.com")
        for index in range(2)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Mandatory Only Random Paper",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        total_marks=1,
        randomize_questions=True,
        selection_rules={
            "mandatory_questions_enabled": True,
            "mandatory_question_count": 1,
            "group_counts": {"easy|MCQ": 1},
        },
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    question = QuestionBank(
        question_text="The only mandatory question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add_all([exam, question])
    db_session.flush()
    db_session.add(ExamQuestion(
        exam_id=exam.id,
        question_id=question.id,
        question_order=1,
        is_mandatory=True,
    ))
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=student.id, assigned_by=creator.id, is_active=True)
        for student in students
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert "different question paper" in validation.json()["generation_error"].casefold()


def test_similar_paper_mode_never_uses_randomized_marks_fallback(client, db_session):
    creator = create_user(db_session, "examiner", "similar_marks_no_fallback_creator@test.com")
    student = create_user(db_session, "student", "similar_marks_no_fallback_student@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Similar Papers Keep Configured Marks",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=False,
        selection_rules={"group_counts": {"medium|short_answer": 2}},
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Similar mode marks question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(2)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    db_session.add_all([
        ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index)
        for index, question in enumerate(questions, start=1)
    ])
    db_session.add(ExamAssignment(
        exam_id=exam.id,
        student_id=student.id,
        assigned_by=creator.id,
        is_active=True,
    ))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )

    assert validation.status_code == 200
    assert validation.json()["valid"] is False
    assert "total marks" in validation.json()["generation_error"].casefold()
    assert db_session.query(ExamSession).filter(ExamSession.exam_id == exam.id).count() == 0


def test_marks_fallback_is_applied_only_to_the_student_who_needs_it(client, db_session):
    creator = create_user(db_session, "examiner", "selective_fallback_creator@test.com")
    students = [
        create_user(db_session, "student", f"selective_fallback_student_{index}@test.com")
        for index in range(2)
    ]
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Selective Per Student Marks Fallback",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=True,
        selection_rules={"group_counts": {"medium|short_answer": 2}},
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Selective fallback question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=marks,
            created_by=creator.id,
        )
        for index, marks in enumerate((3, 3, 4))
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    for student in students:
        db_session.add(ExamAssignment(
            exam_id=exam.id,
            student_id=student.id,
            assigned_by=creator.id,
            is_active=True,
        ))
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is True, validation.json()

    sessions = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam.id
    ).all()
    assert len(sessions) == 2
    assert len({frozenset(session.selected_question_ids) for session in sessions}) == 2
    normal_session = next(
        session for session in sessions
        if set(session.selected_question_ids) == {questions[0].id, questions[1].id}
    )
    fallback_session = next(session for session in sessions if session.id != normal_session.id)
    assert normal_session.question_marks_snapshot == {
        str(questions[0].id): 3.0,
        str(questions[1].id): 3.0,
    }
    assert questions[2].id in fallback_session.selected_question_ids
    assert sum(fallback_session.question_marks_snapshot.values()) == 6
    configured_marks = {
        str(question.id): float(question.marks)
        for question in questions
        if question.id in fallback_session.selected_question_ids
    }
    assert fallback_session.question_marks_snapshot != configured_marks
    assert all(2 <= value <= 4 for value in fallback_session.question_marks_snapshot.values())


def test_marks_fallback_does_not_rewrite_a_started_students_saved_marks(client, db_session):
    creator = create_user(db_session, "examiner", "started_marks_preserve_creator@test.com")
    started_student = create_user(db_session, "student", "started_marks_preserve_started@test.com")
    new_student = create_user(db_session, "student", "started_marks_preserve_new@test.com")
    start = datetime.now(timezone.utc) + timedelta(days=1)
    exam = Exam(
        title="Preserve Started Paper Marks",
        subject="Science",
        duration_minutes=30,
        total_questions=2,
        total_marks=6,
        randomize_questions=True,
        selection_rules={"group_counts": {"medium|short_answer": 2}},
        start_time=start.replace(tzinfo=None),
        end_time=(start + timedelta(hours=1)).replace(tzinfo=None),
        created_by=creator.id,
    )
    questions = [
        QuestionBank(
            question_text=f"Started fallback question {index}",
            question_type="short_answer",
            subject="Science",
            difficulty="medium",
            marks=4,
            created_by=creator.id,
        )
        for index in range(3)
    ]
    db_session.add_all([exam, *questions])
    db_session.flush()
    for index, question in enumerate(questions, start=1):
        db_session.add(ExamQuestion(exam_id=exam.id, question_id=question.id, question_order=index))
    db_session.add_all([
        ExamAssignment(exam_id=exam.id, student_id=started_student.id, assigned_by=creator.id, is_active=True),
        ExamAssignment(exam_id=exam.id, student_id=new_student.id, assigned_by=creator.id, is_active=True),
        ExamSession(
            exam_id=exam.id,
            student_id=started_student.id,
            status="in_progress",
            started_at=datetime.now(timezone.utc).replace(tzinfo=None),
            selected_question_ids=[questions[0].id, questions[1].id],
            question_marks_snapshot={str(questions[0].id): 2.5, str(questions[1].id): 3.5},
            visited_question_ids=[],
        ),
    ])
    db_session.commit()

    validation = client.get(
        f"/exams/{exam.id}/validate-configuration",
        headers=get_auth_headers(creator),
    )
    assert validation.status_code == 200
    assert validation.json()["valid"] is True, validation.json()
    db_session.expire_all()
    started_session = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.student_id == started_student.id,
    ).one()
    new_session = db_session.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.student_id == new_student.id,
    ).one()
    assert started_session.question_marks_snapshot == {
        str(questions[0].id): 2.5,
        str(questions[1].id): 3.5,
    }
    assert sum(new_session.question_marks_snapshot.values()) == 6
    assert set(started_session.selected_question_ids) != set(new_session.selected_question_ids)
