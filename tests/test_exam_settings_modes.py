from types import SimpleNamespace

from app.services.exam_marks import get_question_maximum_marks
from app.services.paper_generator import generate_paper


def test_exam_group_marks_override_question_bank_marks_without_mutating_question():
    exam = SimpleNamespace(selection_rules={"marks_by_group": {"easy|MCQ": 2.5}})
    question = SimpleNamespace(question_type="MCQ", difficulty="easy", marks=1)
    assert get_question_maximum_marks(exam, question) == 2.5
    assert question.marks == 1


def test_existing_exams_without_group_mark_settings_keep_question_bank_marks():
    exam = SimpleNamespace(selection_rules={})
    question = SimpleNamespace(question_type="MCQ", difficulty="easy", marks=3)
    assert get_question_maximum_marks(exam, question) == 3


def test_disabled_randomization_preserves_question_bank_order_within_group():
    question_details = {i: {"question_type": "MCQ", "difficulty": "easy"} for i in (1, 2, 3)}
    selected = generate_paper(
        question_ids=[1, 2, 3], student_id=10, exam_id=20, number_of_questions=2,
        question_details=question_details, group_counts={"easy|MCQ": 2}, randomize=False,
    )
    assert selected == [1, 2]

def test_exam_group_marks_do_not_depend_on_question_bank_mark_consistency():
    from app.services.session_service import _build_balanced_group_counts

    questions = [
        SimpleNamespace(question_type="MCQ", difficulty="easy", marks=1),
        SimpleNamespace(question_type="MCQ", difficulty="easy", marks=5),
        SimpleNamespace(question_type="short_answer", difficulty="medium", marks=2),
    ]

    distribution = _build_balanced_group_counts(
        questions, 2, enforce_group_marks=False
    )

    assert sum(distribution.values()) == 2
