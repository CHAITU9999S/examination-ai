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



def test_total_marks_selects_questions_using_their_question_bank_marks():
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=2, question_type="short_answer", difficulty="medium", marks=3),
        SimpleNamespace(id=3, question_type="long_answer", difficulty="hard", marks=4),
    ]

    selected = _generate_exact_marks_selection(
        questions, 2, 5, seed="exam-student", randomize=True
    )

    assert len(selected) == 2
    assert sum(question.marks for question in questions if question.id in selected) == 5


def test_total_marks_respects_configured_type_and_difficulty_counts():
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=2, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=3, question_type="short_answer", difficulty="medium", marks=3),
        SimpleNamespace(id=4, question_type="short_answer", difficulty="medium", marks=3),
    ]

    selected = _generate_exact_marks_selection(
        questions,
        2,
        5,
        seed="exam-student",
        group_counts={"easy|MCQ": 1, "medium|short_answer": 1},
        randomize=True,
    )

    assert len(selected) == 2
    assert sum(question.marks for question in questions if question.id in selected) == 5


def test_total_marks_rejects_question_bank_that_cannot_reach_the_target():
    import pytest
    from app.services.session_service import _generate_exact_marks_selection

    questions = [
        SimpleNamespace(id=1, question_type="MCQ", difficulty="easy", marks=2),
        SimpleNamespace(id=2, question_type="short_answer", difficulty="medium", marks=3),
    ]

    with pytest.raises(ValueError, match="cannot create a paper"):
        _generate_exact_marks_selection(
            questions, 2, 6, seed="exam-student", randomize=True
        )


def test_exact_total_marks_selection_prefers_maximum_type_and_level_diversity():
    from app.services.session_service import _generate_exact_marks_selection

    question_types = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"]
    difficulties = ["easy", "medium", "hard"]
    questions = []
    question_id = 1
    for difficulty in difficulties:
        for question_type in question_types:
            questions.append(SimpleNamespace(
                id=question_id,
                question_type=question_type,
                difficulty=difficulty,
                marks=1,
            ))
            question_id += 1

    selected_ids = _generate_exact_marks_selection(
        questions, 8, 8, seed="diverse-exact-marks", randomize=True
    )
    selected = [question for question in questions if question.id in selected_ids]

    assert len(selected_ids) == 8
    assert len({question.question_type for question in selected}) >= 4
    assert len({question.difficulty for question in selected}) == 3
