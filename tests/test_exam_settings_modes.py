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



def test_total_marks_selects_different_marks_within_each_configured_group():
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=1),
        SimpleNamespace(id=2, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=3, question_type="MCQ", difficulty="easy", marks=3),
        SimpleNamespace(id=4, question_type="short_answer", difficulty="medium", marks=2),
        SimpleNamespace(id=5, question_type="short_answer", difficulty="medium", marks=4),
    ]

    selected = _generate_exact_marks_selection(
        questions=questions,
        number_of_questions=2,
        total_marks=5,
        seed="student-paper",
        group_counts={"easy|MCQ": 1, "medium|short_answer": 1},
        randomize=False,
    )

    selected_questions = [question for question in questions if question.id in selected]
    assert len(selected) == 2
    assert sum(question.marks for question in selected_questions) == 5
    assert sum(question.question_type == "MCQ" for question in selected_questions) == 1
    assert sum(question.question_type == "short_answer" for question in selected_questions) == 1


def test_total_marks_rejects_group_counts_without_an_exact_individual_question_combination():
    import pytest
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=1),
        SimpleNamespace(id=2, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=3, question_type="short_answer", difficulty="medium", marks=2),
        SimpleNamespace(id=4, question_type="short_answer", difficulty="medium", marks=4),
    ]

    with pytest.raises(ValueError, match="cannot create a paper"):
        _generate_exact_marks_selection(
            questions=questions,
            number_of_questions=2,
            total_marks=99,
            seed="student-paper",
            group_counts={"easy|MCQ": 1, "medium|short_answer": 1},
            randomize=False,
        )


def test_total_marks_mode_uses_exam_specific_question_mark_overrides():
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=2, question_type="MCQ", difficulty="easy", marks=3),
        SimpleNamespace(id=3, question_type="short_answer", difficulty="medium", marks=4),
    ]
    selected = _generate_exact_marks_selection(
        questions=questions,
        number_of_questions=2,
        total_marks=9,
        seed="individual-question-marks",
        question_marks={"1": 5, "2": 3},
        randomize=False,
    )

    assert selected == [1, 3]
    assert [question.marks for question in questions] == [2, 3, 4]


def test_question_bank_marks_mode_uses_original_marks_to_satisfy_exact_total():
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=2, question_type="MCQ", difficulty="easy", marks=3),
        SimpleNamespace(id=3, question_type="short_answer", difficulty="medium", marks=4),
    ]
    exam = SimpleNamespace(
        total_marks=7,
        selection_rules={"marks_mode": "question_bank"},
    )

    selected_ids = _generate_exact_marks_selection(
        questions=questions,
        number_of_questions=2,
        total_marks=exam.total_marks,
        seed="question-bank-paper",
        group_counts={"easy|MCQ": 1, "medium|short_answer": 1},
        randomize=False,
    )
    selected = [question for question in questions if question.id in selected_ids]

    assert {question.id for question in selected} == {2, 3}
    assert sum(get_question_maximum_marks(exam, question) for question in selected) == 7
    assert [question.marks for question in questions] == [2, 3, 4]
