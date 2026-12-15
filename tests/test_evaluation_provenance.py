from datetime import datetime, timedelta, timezone

from app.models import (
    AIGradingJob,
    AdminActivityLog,
    Answer,
    Exam,
    ExamSession,
    QuestionBank,
    Result,
    User,
)
from app.services.evaluation_provenance import backfill_evaluation_provenance


def test_backfill_existing_ai_examiner_and_objective_results_is_safe_and_repeatable(db_session):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    examiner = User(
        full_name="Historical Examiner",
        email="historical-examiner@example.com",
        password_hash="test-password-hash",
        role="examiner",
        is_active=True,
    )
    students = [
        User(
            full_name=f"Historical Student {index}",
            email=f"historical-student-{index}@example.com",
            password_hash="test-password-hash",
            role="student",
            is_active=True,
        )
        for index in range(1, 5)
    ]
    db_session.add_all([examiner, *students])
    db_session.commit()

    exam = Exam(
        title="Historical Evaluator Backfill",
        duration_minutes=30,
        total_questions=2,
        created_by=examiner.id,
    )
    subjective = QuestionBank(
        question_text="Explain a database.",
        question_type="short_answer",
        marks=5,
        expected_answer="An organized collection of data.",
    )
    objective = QuestionBank(
        question_text="Select the correct option.",
        question_type="MCQ",
        marks=1,
    )
    db_session.add_all([exam, subjective, objective])
    db_session.commit()

    sessions = [
        ExamSession(
            exam_id=exam.id,
            student_id=student.id,
            started_at=now - timedelta(minutes=20),
            submitted_at=now,
            status="submitted",
            selected_question_ids=[subjective.id],
        )
        for student in students[:2]
    ]
    sessions.append(ExamSession(
        exam_id=exam.id,
        student_id=students[2].id,
        started_at=now - timedelta(minutes=20),
        submitted_at=now,
        status="submitted",
        selected_question_ids=[objective.id],
    ))
    sessions.append(ExamSession(
        exam_id=exam.id,
        student_id=students[3].id,
        started_at=now - timedelta(minutes=20),
        submitted_at=now,
        status="submitted",
        selected_question_ids=[subjective.id],
    ))
    db_session.add_all(sessions)
    db_session.commit()

    examiner_approved_answer = Answer(
        session_id=sessions[0].id,
        question_id=subjective.id,
        answer_text="A database stores organized information.",
        ai_suggested_marks=4.0,
        awarded_marks=4.0,
        evaluation_source="ai",
        evaluated_by_name="ExamGuard AI",
    )
    ai_finalized_answer = Answer(
        session_id=sessions[1].id,
        question_id=subjective.id,
        answer_text="A database is an organized collection of data.",
        ai_suggested_marks=4.5,
        awarded_marks=4.5,
    )
    objective_answer = Answer(
        session_id=sessions[2].id,
        question_id=objective.id,
        answer_text="Option A",
        awarded_marks=1.0,
    )
    published_legacy_ai_answer = Answer(
        session_id=sessions[3].id,
        question_id=subjective.id,
        answer_text="A database organizes information.",
        ai_suggested_marks=4.25,
        awarded_marks=4.25,
    )
    db_session.add_all([
        examiner_approved_answer,
        ai_finalized_answer,
        objective_answer,
        published_legacy_ai_answer,
    ])
    db_session.commit()

    db_session.add_all([
        AIGradingJob(
            answer_id=examiner_approved_answer.id,
            status="completed",
            attempts=1,
            max_attempts=5,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        ),
        AIGradingJob(
            answer_id=ai_finalized_answer.id,
            status="completed",
            attempts=1,
            max_attempts=5,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        ),
        AIGradingJob(
            answer_id=published_legacy_ai_answer.id,
            status="completed",
            attempts=1,
            max_attempts=5,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        ),
        AdminActivityLog(
            actor_user_id=examiner.id,
            action="ai_suggested_marks_human_approved",
            details={
                "answer_id": examiner_approved_answer.id,
                "exam_id": exam.id,
                "approved_marks": 4.0,
            },
        ),
    ])
    results = [
        Result(
            session_id=session.id,
            total_marks=5.0 if index < 2 else 1.0,
            obtained_marks=4.0 if index == 0 else 4.5 if index == 1 else 1.0,
            percentage=80.0 if index == 0 else 90.0 if index == 1 else 100.0,
            evaluated_at=now,
            is_published=True,
        )
        for index, session in enumerate(sessions[:3])
    ]
    results.append(Result(
        session_id=sessions[3].id,
        total_marks=5.0,
        obtained_marks=4.25,
        percentage=85.0,
        evaluated_at=None,
        is_published=True,
    ))
    db_session.add_all(results)
    db_session.commit()

    original_marks = [
        examiner_approved_answer.awarded_marks,
        ai_finalized_answer.awarded_marks,
        objective_answer.awarded_marks,
        published_legacy_ai_answer.awarded_marks,
    ]

    counts = backfill_evaluation_provenance(db_session.connection())
    db_session.expire_all()

    db_session.refresh(examiner_approved_answer)
    db_session.refresh(ai_finalized_answer)
    db_session.refresh(objective_answer)
    db_session.refresh(published_legacy_ai_answer)
    for result in results:
        db_session.refresh(result)

    assert counts == {
        "results_updated": 4,
        "answers_updated": 4,
        "results_total": 4,
        "eligible_results": 4,
    }
    assert examiner_approved_answer.evaluation_source == "examiner"
    assert examiner_approved_answer.evaluated_by_name == examiner.full_name
    assert results[0].evaluation_type == "examiner"
    assert results[0].evaluator_name == examiner.full_name

    assert ai_finalized_answer.evaluation_source == "ai"
    assert ai_finalized_answer.evaluated_by_name == "ExamGuard AI"
    assert results[1].evaluation_type == "ai"
    assert results[1].evaluator_name == "ExamGuard AI"

    assert objective_answer.evaluation_source == "automatic"
    assert objective_answer.evaluated_by_name == "Automatic scoring"
    assert results[2].evaluation_type == "automatic"
    assert results[2].evaluator_name == "Automatic scoring"

    assert published_legacy_ai_answer.evaluation_source == "ai"
    assert published_legacy_ai_answer.evaluated_by_name == "ExamGuard AI"
    assert results[3].evaluation_type == "ai"
    assert results[3].evaluator_name == "ExamGuard AI"

    assert [
        examiner_approved_answer.awarded_marks,
        ai_finalized_answer.awarded_marks,
        objective_answer.awarded_marks,
        published_legacy_ai_answer.awarded_marks,
    ] == original_marks

    repeated_counts = backfill_evaluation_provenance(db_session.connection())
    assert repeated_counts == {
        "results_updated": 4,
        "answers_updated": 4,
        "results_total": 4,
        "eligible_results": 4,
    }
