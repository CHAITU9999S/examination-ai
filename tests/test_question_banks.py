from datetime import datetime, timedelta

from app.auth import create_access_token
from app.models import AdminActivityLog, Exam, ExamQuestion, QuestionBank, User
from app.question_bank_models import QuestionCollection, QuestionCollectionItem


def create_user(db, role, email):
    user = User(
        full_name=f"Question Bank {role.title()}",
        email=email,
        password_hash="test-password-hash",
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def auth_headers(user):
    token = create_access_token({"sub": str(user.id)})
    return {"Authorization": f"Bearer {token}"}


def add_bank_with_questions(db, owner, name, subject, question_specs):
    bank = QuestionCollection(
        name=name,
        subject=subject,
        description="Test bank",
        created_by=owner.id,
    )
    db.add(bank)
    db.flush()

    for text, question_type, difficulty, marks in question_specs:
        question = QuestionBank(
            question_text=text,
            question_type=question_type,
            subject=subject,
            difficulty=difficulty,
            marks=marks,
            negative_marks=0,
            created_by=owner.id,
        )
        db.add(question)
        db.flush()
        db.add(QuestionCollectionItem(collection_id=bank.id, question_id=question.id))

    db.commit()
    db.refresh(bank)
    return bank


def test_browse_returns_all_creators_and_complete_question_bank_summary(client, db_session):
    admin = create_user(db_session, "admin", "bank_summary_admin@test.com")
    examiner = create_user(db_session, "examiner", "bank_summary_examiner@test.com")
    admin_bank = add_bank_with_questions(
        db_session,
        admin,
        "Admin Mathematics",
        "Mathematics",
        [
            ("Addition", "MCQ", "easy", 2),
            ("Algebra", "long_answer", "hard", 5),
        ],
    )
    examiner_bank = add_bank_with_questions(
        db_session,
        examiner,
        "Examiner Science",
        "Science",
        [("Physics", "short_answer", "medium", 3)],
    )

    response = client.get("/question-banks/browse", headers=auth_headers(examiner))

    assert response.status_code == 200
    banks = response.json()
    assert {bank["id"] for bank in banks} == {admin_bank.id, examiner_bank.id}

    admin_summary = next(bank for bank in banks if bank["id"] == admin_bank.id)
    assert admin_summary["created_by_name"] == admin.full_name
    assert admin_summary["created_by_role"] == "admin"
    assert admin_summary["subject"] == "Mathematics"
    assert admin_summary["question_count"] == 2
    assert admin_summary["maximum_marks"] == 7
    assert admin_summary["question_types"] == {"MCQ": 1, "long_answer": 1}
    assert admin_summary["difficulty_counts"] == {"easy": 1, "hard": 1}
    assert admin_summary["created_at"] is not None


def test_manage_question_banks_returns_only_signed_in_users_banks(client, db_session):
    admin = create_user(db_session, "admin", "bank_owner_admin@test.com")
    examiner = create_user(db_session, "examiner", "bank_owner_examiner@test.com")
    admin_bank = add_bank_with_questions(db_session, admin, "Admin Bank", "Math", [])
    add_bank_with_questions(db_session, examiner, "Examiner Bank", "Science", [])

    response = client.get("/question-banks/", headers=auth_headers(admin))

    assert response.status_code == 200
    assert [bank["id"] for bank in response.json()] == [admin_bank.id]


def test_examiner_can_read_questions_from_another_examiners_bank(client, db_session):
    owner = create_user(db_session, "examiner", "bank_read_owner@test.com")
    other_examiner = create_user(db_session, "examiner", "bank_read_other@test.com")
    bank = add_bank_with_questions(
        db_session,
        owner,
        "Shared Read-Only Bank",
        "Science",
        [("What is gravity?", "short_answer", "easy", 2)],
    )

    response = client.get(
        f"/question-banks/{bank.id}/questions",
        headers=auth_headers(other_examiner),
    )

    assert response.status_code == 200
    assert len(response.json()) == 1
    assert response.json()[0]["question_text"] == "What is gravity?"


def test_creator_cannot_edit_another_users_question_bank(client, db_session):
    owner = create_user(db_session, "examiner", "bank_edit_owner@test.com")
    other_examiner = create_user(db_session, "examiner", "bank_edit_other@test.com")
    bank = add_bank_with_questions(db_session, owner, "Owned Bank", "Math", [])

    response = client.patch(
        f"/question-banks/{bank.id}",
        json={"name": "Changed by another user", "subject": "Math", "description": None},
        headers=auth_headers(other_examiner),
    )

    assert response.status_code == 404
    db_session.refresh(bank)
    assert bank.name == "Owned Bank"



def test_new_question_bank_questions_can_be_added_after_exam_start(client, db_session):
    creator = create_user(db_session, "examiner", "bank_copy_after_start@test.com")
    exam = Exam(
        title="Started Destination Exam",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        start_time=datetime.utcnow() - timedelta(minutes=1),
        created_by=creator.id,
    )
    bank = QuestionCollection(
        name="Source Questions",
        subject="Science",
        created_by=creator.id,
    )
    db_session.add_all([exam, bank])
    db_session.flush()
    question = QuestionBank(
        question_text="Source question",
        question_type="MCQ",
        subject="Science",
        difficulty="easy",
        marks=1,
        created_by=creator.id,
    )
    db_session.add(question)
    db_session.flush()
    db_session.add(QuestionCollectionItem(
        collection_id=bank.id,
        question_id=question.id,
    ))
    db_session.commit()

    response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [question.id]},
        headers=auth_headers(creator),
    )

    assert response.status_code == 201
    assert response.json()["question_count"] == 1
    copied_questions = db_session.query(ExamQuestion).filter(
        ExamQuestion.exam_id == exam.id
    ).all()
    assert len(copied_questions) == 1
    assert copied_questions[0].question_order == 1

def test_admin_cannot_create_question_bank_but_examiner_creation_is_logged(client, db_session):
    admin = create_user(db_session, "admin", "bank_creation_log_admin@test.com")
    admin_response = client.post(
        "/question-banks/",
        json={"name": "Admin Must Not Create", "subject": "Mathematics", "description": "Read-only admin"},
        headers=auth_headers(admin),
    )
    assert admin_response.status_code == 403
    assert db_session.query(QuestionCollection).filter(
        QuestionCollection.name == "Admin Must Not Create"
    ).count() == 0

    examiner = create_user(db_session, "examiner", "bank_creation_log_examiner@test.com")
    response = client.post(
        "/question-banks/",
        json={"name": "Logged Bank", "subject": "Mathematics", "description": "Audit test"},
        headers=auth_headers(examiner),
    )
    assert response.status_code == 201
    bank_id = response.json()["bank_id"]
    log = db_session.query(AdminActivityLog).filter(
        AdminActivityLog.actor_user_id == examiner.id,
        AdminActivityLog.action == "question_bank_created",
    ).one()
    assert log.details["bank_id"] == bank_id
    assert log.details["bank_name"] == "Logged Bank"

def test_questions_can_be_added_once_per_exam_and_reused_in_other_exams(client, db_session):
    creator = create_user(db_session, "examiner", "bank_reuse_across_exams@test.com")
    bank = add_bank_with_questions(
        db_session,
        creator,
        "Reusable Science Questions",
        "Science",
        [
            ("Question one", "MCQ", "easy", 1),
            ("Question two", "short_answer", "medium", 2),
        ],
    )
    source_ids = [
        row[0] for row in db_session.query(QuestionCollectionItem.question_id)
        .filter(QuestionCollectionItem.collection_id == bank.id)
        .order_by(QuestionCollectionItem.id)
        .all()
    ]
    first_exam = Exam(
        title="First Destination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        selection_rules={},
        created_by=creator.id,
    )
    second_exam = Exam(
        title="Second Destination",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        selection_rules={},
        created_by=creator.id,
    )
    db_session.add_all([first_exam, second_exam])
    db_session.commit()

    first_add = client.post(
        f"/question-banks/select-for-exam/{first_exam.id}",
        json={"question_ids": source_ids},
        headers=auth_headers(creator),
    )
    assert first_add.status_code == 201
    assert first_add.json()["question_count"] == 2
    assert first_add.json()["total_question_count"] == 2

    duplicate_add = client.post(
        f"/question-banks/select-for-exam/{first_exam.id}",
        json={"question_ids": [source_ids[0]]},
        headers=auth_headers(creator),
    )
    assert duplicate_add.status_code == 201
    assert duplicate_add.json()["question_count"] == 0
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == first_exam.id).count() == 2

    reuse_in_another_exam = client.post(
        f"/question-banks/select-for-exam/{second_exam.id}",
        json={"question_ids": [source_ids[0]]},
        headers=auth_headers(creator),
    )
    assert reuse_in_another_exam.status_code == 201
    assert reuse_in_another_exam.json()["question_count"] == 1
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == second_exam.id).count() == 1


def test_question_bank_selection_allows_extra_pool_questions_but_enforces_group_counts(client, db_session):
    creator = create_user(db_session, "examiner", "bank_group_selection@test.com")
    bank = add_bank_with_questions(
        db_session,
        creator,
        "Configured Group Questions",
        "Science",
        [
            ("Eligible one", "MCQ", "easy", 1),
            ("Eligible two", "MCQ", "easy", 1),
            ("Ineligible", "long_answer", "hard", 3),
        ],
    )
    source_questions = db_session.query(QuestionBank).join(
        QuestionCollectionItem,
        QuestionCollectionItem.question_id == QuestionBank.id,
    ).filter(
        QuestionCollectionItem.collection_id == bank.id,
    ).order_by(QuestionBank.id.asc()).all()
    exam = Exam(
        title="One Easy MCQ Paper",
        subject="Science",
        duration_minutes=30,
        total_questions=1,
        selection_rules={"group_counts": {"easy|MCQ": 1}},
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    add_eligible_questions = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [source_questions[0].id, source_questions[1].id]},
        headers=auth_headers(creator),
    )
    assert add_eligible_questions.status_code == 201
    assert add_eligible_questions.json()["question_count"] == 2
    assert add_eligible_questions.json()["total_question_count"] == 2

    reject_ineligible_question = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [source_questions[2].id]},
        headers=auth_headers(creator),
    )
    assert reject_ineligible_question.status_code == 400
    assert "question type and difficulty" in reject_ineligible_question.json()["detail"]["message"]
    assert db_session.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).count() == 2

def test_question_bank_selection_does_not_require_matching_exam_subject(client, db_session):
    creator = create_user(db_session, "examiner", "bank_subject_independent@test.com")
    bank = add_bank_with_questions(
        db_session,
        creator,
        "Science Question Bank",
        "Science",
        [("A science question", "MCQ", "easy", 1)],
    )
    source_id = db_session.query(QuestionCollectionItem.question_id).filter(
        QuestionCollectionItem.collection_id == bank.id,
    ).scalar()
    exam = Exam(
        title="Mathematics Examination",
        subject="Mathematics",
        duration_minutes=30,
        total_questions=1,
        selection_rules={},
        created_by=creator.id,
    )
    db_session.add(exam)
    db_session.commit()

    response = client.post(
        f"/question-banks/select-for-exam/{exam.id}",
        json={"question_ids": [source_id]},
        headers=auth_headers(creator),
    )

    assert response.status_code == 201
    assert response.json()["question_count"] == 1
    copied = db_session.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id,
    ).filter(ExamQuestion.exam_id == exam.id).one()
    assert copied.subject == "Science"

