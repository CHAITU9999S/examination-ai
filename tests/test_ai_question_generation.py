import json
from types import SimpleNamespace

from app.services import ai_question_generation


def _client_with_questions(questions):
    content = json.dumps({"questions": questions})
    message = SimpleNamespace(content=content)
    choice = SimpleNamespace(message=message)
    response = SimpleNamespace(choices=[choice])

    class Completions:
        @staticmethod
        def create(**kwargs):
            return response

    return SimpleNamespace(chat=SimpleNamespace(completions=Completions()))


def _exam():
    return SimpleNamespace(
        title="Source-based test",
        subject="Science",
        total_questions=2,
        total_marks=None,
        selection_rules={},
    )


def _question(difficulty="easy", marks=1):
    return {
        "question_text": "What is a cell?",
        "question_type": "MCQ",
        "difficulty": difficulty,
        "marks": marks,
        "expected_answer": "A basic unit of life",
        "model_answer_text": "A basic unit of life",
        "tags": ["biology"],
        "options": ["A", "B", "C", "D"],
        "correct_option_index": 0,
        "correct_option_indices": [],
        "is_mandatory": False,
    }


def _mock_ai(monkeypatch, questions):
    monkeypatch.setattr(ai_question_generation, "get_ai_api_key", lambda **kwargs: "test-key")
    monkeypatch.setattr(ai_question_generation, "get_ai_model", lambda name: "test-model")
    monkeypatch.setattr(
        ai_question_generation,
        "create_ai_client",
        lambda **kwargs: _client_with_questions(questions),
    )


def test_partial_question_pool_is_returned_instead_of_rejected(monkeypatch):
    _mock_ai(monkeypatch, [_question()])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert len(result) == 1
    assert result[0]["question_text"] == "What is a cell?"


def test_empty_question_pool_is_returned_for_examiner_choice(monkeypatch):
    _mock_ai(monkeypatch, [])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert result == []


def test_low_mark_question_is_not_left_as_hard_in_unrestricted_mode(monkeypatch):
    _mock_ai(monkeypatch, [_question(difficulty="hard", marks=2)])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert result[0]["difficulty"] == "medium"


def test_subjective_questions_drop_ai_option_index_fields(monkeypatch):
    question = {
        "question_text": "Explain the role of chlorophyll.",
        "question_type": "short_answer",
        "difficulty": "easy",
        "marks": 2,
        "expected_answer": "It absorbs light energy for photosynthesis.",
        "model_answer_text": "It absorbs light energy for photosynthesis.",
        "tags": ["biology"],
        "options": ["unused"],
        "correct_option_index": None,
        "correct_option_indices": [],
        "is_mandatory": False,
    }
    _mock_ai(monkeypatch, [question])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert result[0]["options"] == []
    assert "correct_option_index" not in result[0]
    assert "correct_option_indices" not in result[0]


def test_mcq_questions_drop_empty_multi_select_index_field(monkeypatch):
    question = _question()
    question["correct_option_indices"] = []
    _mock_ai(monkeypatch, [question])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert result[0]["correct_option_index"] == 0
    assert "correct_option_indices" not in result[0]


def _group_question(question_type, difficulty, text):
    question = _question(difficulty=difficulty)
    question.update({"question_text": text, "question_type": question_type, "difficulty": difficulty, "is_mandatory": False})
    if question_type == "short_answer":
        question["options"] = []
        question.pop("correct_option_index", None)
        question["expected_answer"] = "A supported answer."
        question["model_answer_text"] = "A supported answer."
    return question


def test_generation_requires_exact_configured_type_difficulty_group_counts(monkeypatch):
    exam = _exam()
    exam.total_questions = 2
    exam.selection_rules = {"group_counts": {"easy|MCQ": 1, "hard|short_answer": 1}}
    generated = [
        _group_question("MCQ", "easy", "Easy MCQ one"),
        _group_question("MCQ", "easy", "Easy MCQ two"),
        _group_question("short_answer", "hard", "Hard short answer one"),
        _group_question("short_answer", "hard", "Hard short answer two"),
    ]
    _mock_ai(monkeypatch, generated)
    result = ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")
    assert len(result) == 4
    assert sum(item["question_type"] == "MCQ" and item["difficulty"] == "easy" for item in result) == 2
    assert sum(item["question_type"] == "short_answer" and item["difficulty"] == "hard" for item in result) == 2


def test_generation_rejects_wrong_type_difficulty_group_counts(monkeypatch):
    import pytest
    exam = _exam()
    exam.total_questions = 2
    exam.selection_rules = {"group_counts": {"easy|MCQ": 1, "hard|short_answer": 1}}
    generated = [
        _group_question("MCQ", "easy", "Easy MCQ one"),
        _group_question("MCQ", "easy", "Easy MCQ two"),
        _group_question("short_answer", "medium", "Wrong level one"),
        _group_question("short_answer", "medium", "Wrong level two"),
    ]
    _mock_ai(monkeypatch, generated)
    with pytest.raises(ValueError, match="exact question type and difficulty counts"):
        ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")


def test_generation_enforces_legacy_type_and_difficulty_distributions(monkeypatch):
    exam = _exam()
    exam.total_questions = 2
    exam.selection_rules = {
        "difficulty_counts": {"easy": 1, "hard": 1},
        "question_type_counts": {"MCQ": 1, "short_answer": 1},
    }
    generated = [
        _group_question("MCQ", "easy", "Easy MCQ one"),
        _group_question("MCQ", "easy", "Easy MCQ two"),
        _group_question("short_answer", "hard", "Hard short answer one"),
        _group_question("short_answer", "hard", "Hard short answer two"),
    ]
    _mock_ai(monkeypatch, generated)
    result = ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")
    assert len(result) == 4
