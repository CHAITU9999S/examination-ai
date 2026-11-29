from types import SimpleNamespace

from app.services.session_service import _build_balanced_group_counts


def _question(question_type, difficulty, marks):
    return SimpleNamespace(
        question_type=question_type,
        difficulty=difficulty,
        marks=marks,
    )


def test_total_question_mode_uses_same_proportional_group_distribution():
    questions = [
        _question("MCQ", "easy", 1),
        _question("MCQ", "easy", 1),
        _question("MCQ", "medium", 2),
        _question("MCQ", "medium", 2),
        _question("long_answer", "hard", 3),
        _question("long_answer", "hard", 3),
    ]

    distribution = _build_balanced_group_counts(questions, 3)

    assert distribution == {
        "easy|MCQ": 1,
        "medium|MCQ": 1,
        "hard|long_answer": 1,
    }
    assert sum(distribution.values()) == 3


def test_total_marks_mode_finds_one_fixed_distribution_for_all_students():
    questions = [
        _question("MCQ", "easy", 1),
        _question("MCQ", "easy", 1),
        _question("MCQ", "medium", 2),
        _question("MCQ", "medium", 2),
        _question("long_answer", "hard", 3),
        _question("long_answer", "hard", 3),
    ]

    distribution = _build_balanced_group_counts(questions, 3, total_marks=6)

    assert distribution == {
        "easy|MCQ": 1,
        "medium|MCQ": 1,
        "hard|long_answer": 1,
    }
    assert sum(distribution.values()) == 3


def test_total_marks_mode_rejects_a_bank_without_an_exact_common_distribution():
    questions = [
        _question("MCQ", "easy", 1),
        _question("MCQ", "easy", 1),
        _question("long_answer", "hard", 3),
        _question("long_answer", "hard", 3),
    ]

    try:
        _build_balanced_group_counts(questions, 2, total_marks=5)
    except ValueError as error:
        assert "cannot create a paper" in str(error)
    else:
        raise AssertionError("An impossible common question/marks distribution was accepted.")
