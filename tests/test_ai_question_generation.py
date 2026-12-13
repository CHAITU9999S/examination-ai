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
