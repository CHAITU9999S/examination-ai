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


def test_ai_marks_follow_question_type_and_difficulty_rubric(monkeypatch):
    _mock_ai(monkeypatch, [_question(difficulty="hard", marks=2)])

    result = ai_question_generation.generate_exam_questions_from_text(
        _exam(), "A sufficiently long source passage about cells and biology."
    )

    assert result[0]["difficulty"] == "hard"
    assert result[0]["marks"] == 3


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


def test_wrong_group_questions_are_ignored_and_valid_partial_output_is_preserved(monkeypatch):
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
    result = ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")
    assert len(result) == 2
    assert all(item["question_type"] == "MCQ" and item["difficulty"] == "easy" for item in result)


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


def test_ai_marks_are_different_for_question_type_and_difficulty(monkeypatch):
    exam = _exam()
    generated = [
        _group_question("MCQ", "easy", "Recall question"),
        _group_question("short_answer", "medium", "Explain question"),
        _group_question("long_answer", "hard", "Analyze question"),
        _group_question("image_upload", "easy", "Identify image"),
    ]
    _mock_ai(monkeypatch, generated)
    result = ai_question_generation.generate_exam_questions_from_text(
        exam, "A sufficiently long source passage about cells and biology."
    )
    marks = {(item["question_type"], item["difficulty"]): item["marks"] for item in result}
    assert marks[("MCQ", "easy")] == 1
    assert marks[("short_answer", "medium")] == 3
    assert marks[("long_answer", "hard")] == 10
    assert marks[("image_upload", "easy")] == 3


def test_examiner_group_marks_override_ai_default_rubric(monkeypatch):
    exam = _exam()
    exam.selection_rules = {"marks_mode": "question_groups", "marks_by_group": {"hard|long_answer": 7.5}}
    _mock_ai(monkeypatch, [_group_question("long_answer", "hard", "Analyze the concept.")])
    result = ai_question_generation.generate_exam_questions_from_text(
        exam, "A sufficiently long source passage about cells and biology."
    )
    assert result[0]["marks"] == 7.5


def test_unconfigured_generation_requests_a_larger_pdf_question_pool(monkeypatch):
    exam = _exam()
    exam.total_questions = 20
    captured = {}
    class Completions:
        @staticmethod
        def create(**kwargs):
            captured.setdefault("prompts", []).append(kwargs["messages"][-1]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"questions": []})))])
    monkeypatch.setattr(ai_question_generation, "get_ai_api_key", lambda **kwargs: "test-key")
    monkeypatch.setattr(ai_question_generation, "get_ai_model", lambda name: "test-model")
    monkeypatch.setattr(ai_question_generation, "create_ai_client", lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=Completions())))
    result = ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")
    assert result == []
    combined_prompts = "\n".join(captured["prompts"])
    assert "Target reusable question pool: 60 questions." in combined_prompts
    assert len(captured["prompts"]) > 1


def test_unconfigured_generation_requests_equal_type_level_distribution(monkeypatch):
    exam = _exam()
    exam.total_questions = 40
    captured = {}

    class Completions:
        @staticmethod
        def create(**kwargs):
            captured.setdefault("prompts", []).append(kwargs["messages"][-1]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"questions": []})))])

    monkeypatch.setattr(ai_question_generation, "get_ai_api_key", lambda **kwargs: "test-key")
    monkeypatch.setattr(ai_question_generation, "get_ai_model", lambda name: "test-model")
    monkeypatch.setattr(ai_question_generation, "create_ai_client", lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=Completions())))
    result = ai_question_generation.generate_exam_questions_from_text(exam, "A sufficiently long source passage about cells and biology.")

    assert result == []
    combined_prompts = "\n".join(captured["prompts"])
    assert "Target reusable question pool: 120 questions." in combined_prompts
    assert '"easy|MCQ"' in combined_prompts
    assert '"hard|image_upload"' in combined_prompts
    assert len(captured["prompts"]) > 1


def test_unconfigured_generation_preserves_valid_questions_from_concentrated_pool(monkeypatch):
    exam = _exam()
    generated = [
        _group_question("MCQ", "easy", "Easy MCQ one"),
        _group_question("MCQ", "easy", "Easy MCQ two"),
        _group_question("MCQ", "easy", "Easy MCQ three"),
    ]
    _mock_ai(monkeypatch, generated)

    result = ai_question_generation.generate_exam_questions_from_text(
        exam, "A sufficiently long source passage about cells and biology."
    )
    assert len(result) == 1
    assert result[0]["question_type"] == "MCQ" and result[0]["difficulty"] == "easy"


def test_long_source_is_summarized_in_smaller_complete_chunks():
    calls = []
    class Completions:
        @staticmethod
        def create(**kwargs):
            calls.append(kwargs["messages"][-1]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Preserved source section."))])
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    source = "PAGE 1\n" + ("first topic detail. " * 6000) + "\nPAGE 2\n" + ("second topic detail. " * 6000)
    summary = ai_question_generation._summarize_all_source_text(client, "test-model", source)
    assert len(calls) >= 2
    assert all(len(call) <= 30050 for call in calls)
    assert "Preserved source section." in summary



def test_semantic_duplicate_review_removes_same_meaning_but_keeps_related_topic_questions():
    questions = [
        {"question_text": "What is the purpose of a primary key?", "expected_answer": "Uniquely identifies each row.", "question_type": "MCQ"},
        {"question_text": "Why is a primary key used in a relational database?", "expected_answer": "Uniquely identifies each row.", "question_type": "short_answer"},
        {"question_text": "What is a foreign key used for?", "expected_answer": "It references a key in another table.", "question_type": "MCQ"},
    ]
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"duplicate_generated_indices": [1]})))])
    class Completions:
        @staticmethod
        def create(**kwargs):
            return response
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))

    result = ai_question_generation._remove_semantic_duplicates(client, "test-model", questions)

    assert [item["question_text"] for item in result] == [
        "What is the purpose of a primary key?",
        "What is a foreign key used for?",
    ]


def test_semantic_duplicate_review_compares_generated_questions_with_existing_pool():
    questions = [
        {"question_text": "Why do we use a primary key?", "expected_answer": "Uniquely identifies each row.", "question_type": "MCQ"},
        {"question_text": "What is a foreign key?", "expected_answer": "References a key in another table.", "question_type": "MCQ"},
    ]
    response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"duplicate_generated_indices": [0]})))])
    class Completions:
        @staticmethod
        def create(**kwargs):
            assert "What is the purpose of a primary key?" in kwargs["messages"][-1]["content"]
            return response
    client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))

    result = ai_question_generation._remove_semantic_duplicates(
        client, "test-model", questions,
        [{"question_text": "What is the purpose of a primary key?", "expected_answer": "Uniquely identifies each row."}],
    )

    assert [item["question_text"] for item in result] == ["What is a foreign key?"]


def test_question_generation_prompt_enforces_question_bank_relevance_and_source_grounding(monkeypatch):
    captured = []

    class Completions:
        @staticmethod
        def create(**kwargs):
            captured.append(kwargs["messages"][-1]["content"])
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps({"questions": []})))],
            )

    monkeypatch.setattr(ai_question_generation, "get_ai_api_key", lambda **kwargs: "test-key")
    monkeypatch.setattr(ai_question_generation, "get_ai_model", lambda name: "test-model")
    monkeypatch.setattr(
        ai_question_generation,
        "create_ai_client",
        lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=Completions())),
    )

    ai_question_generation.generate_exam_questions_from_text(
        _exam(),
        "Chapter 1: Cells. A cell is the basic unit of life. Chapter 2: Tissues. "
        "A tissue is a group of similar cells performing a function.",
    )

    generation_prompts = [prompt for prompt in captured if "Target reusable question pool:" in prompt]
    assert generation_prompts
    prompt = generation_prompts[0]
    assert "selected PDF Question Bank material only" in prompt
    assert "authoritative syllabus and question-bank source" in prompt
    assert "Do not use outside knowledge" in prompt
    assert "Distribute questions across the distinct examinable topics" in prompt
    assert "leave that group short" in prompt
