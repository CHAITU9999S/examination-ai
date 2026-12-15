
import pytest
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.services.exam_config import validate_exam_config


def test_valid_exam_config():
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    end = start + timedelta(hours=2)

    assert validate_exam_config(60, start, end) is True


def test_rejects_zero_duration():
    with pytest.raises(ValueError):
        validate_exam_config(0)


def test_rejects_invalid_time_range():
    start = datetime.now(timezone.utc) + timedelta(hours=3)
    end = start - timedelta(hours=1)

    with pytest.raises(ValueError):
        validate_exam_config(60, start, end)


def test_rejects_past_start_time():
    start = datetime.now(timezone.utc) - timedelta(hours=1)

    with pytest.raises(ValueError):
        validate_exam_config(60, start)


def test_rejects_negative_duration():
    with pytest.raises(ValueError):
        validate_exam_config(-10)


def test_rejects_past_end_time():
    end = datetime.now(timezone.utc) - timedelta(hours=1)

    with pytest.raises(ValueError):
        validate_exam_config(60, end_time=end)


def test_accepts_mixed_timezone_representations():
    start = datetime.now(timezone.utc) + timedelta(hours=1)

    # Naive schedule values are interpreted as India Standard Time.
    end = (
        datetime.now(timezone.utc) + timedelta(hours=2)
    ).astimezone(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)

    assert validate_exam_config(60, start, end) is True


def test_valid_distribution_rules():
    rules = {
        "difficulty_counts": {
            "easy": 2,
            "medium": 1,
            "hard": 1
        },
        "question_type_counts": {
            "MCQ": 2,
            "short_answer": 1,
            "long_answer": 1
        }
    }

    assert validate_exam_config(
        60,
        selection_rules=rules,
        total_questions=4
    ) is True


def test_rejects_missing_question_type_distribution():
    rules = {
        "difficulty_counts": {
            "Easy": 2,
            "Medium": 2
        }
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            60,
            selection_rules=rules,
            total_questions=4
        )


def test_rejects_missing_difficulty_distribution():
    rules = {
        "question_type_counts": {
            "MCQ": 4
        }
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            60,
            selection_rules=rules,
            total_questions=4
        )


def test_accepts_mandatory_question_selection_flag():
    rules = {"mandatory_questions_enabled": True, "marks_mode": "question_bank"}

    assert validate_exam_config(60, selection_rules=rules, total_questions=5) is True


def test_accepts_mandatory_question_count_within_paper_size():
    rules = {"mandatory_questions_enabled": True, "mandatory_question_count": 3}
    assert validate_exam_config(60, selection_rules=rules, total_questions=5) is True


def test_rejects_mandatory_question_count_above_paper_size():
    rules = {"mandatory_questions_enabled": True, "mandatory_question_count": 6}
    with pytest.raises(ValueError, match="mandatory_question_count"):
        validate_exam_config(60, selection_rules=rules, total_questions=5)


def test_rejects_non_boolean_mandatory_question_selection_flag():
    with pytest.raises(ValueError, match="mandatory_questions_enabled must be true or false"):
        validate_exam_config(
            60,
            selection_rules={"mandatory_questions_enabled": "yes"},
            total_questions=5,
        )


def test_accepts_legacy_difficulty_distribution_and_instructions():
    rules = {
        "difficulty_distribution": {"easy": 2, "medium": 1, "hard": 1},
        "instructions": ["Read carefully."],
        "exam_instructions": "No external resources.",
    }
    assert validate_exam_config(60, selection_rules=rules, total_questions=4) is True


def test_rejects_schedule_less_than_one_second_in_future():
    start = datetime.now(timezone.utc) + timedelta(milliseconds=100)
    end = start + timedelta(hours=1)
    with pytest.raises(ValueError, match="at least one second"):
        validate_exam_config(60, start, end)


def test_rejects_unknown_selection_rule():
    rules = {
        "difficulty": "Easy",
        "random_selection": True
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            60,
            selection_rules=rules
        )


def test_rejects_conflicting_difficulty_rules():
    rules = {
        "difficulty": "Easy",
        "difficulty_counts": {
            "Easy": 4
        },
        "question_type_counts": {
            "MCQ": 4
        }
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            60,
            selection_rules=rules,
            total_questions=4
        )


def test_rejects_distribution_with_wrong_total():
    rules = {
        "difficulty_counts": {
            "Easy": 2,
            "Medium": 1
        },
        "question_type_counts": {
            "MCQ": 3
        }
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            60,
            selection_rules=rules,
            total_questions=4
)
        



def test_allows_question_group_timers_without_overall_duration():
    rules = {
        "question_time_limits": {
            "easy|MCQ": 45,
            "hard|long_answer": 180,
        }
    }

    assert validate_exam_config(
        None,
        selection_rules=rules,
        total_questions=3,
    ) is True


def test_allows_group_counts_to_define_total_questions_and_marks():
    rules = {
        "group_counts": {
            "easy|MCQ": 2,
            "hard|long_answer": 1,
        },
        "question_time_limits": {
            "easy|MCQ": 45,
            "hard|long_answer": 180,
        },
    }

    assert validate_exam_config(
        None,
        selection_rules=rules,
        total_questions=None,
    ) is True


def test_rejects_missing_overall_and_question_group_timers():
    with pytest.raises(ValueError):
        validate_exam_config(None)


def test_rejects_invalid_question_group_timer():
    rules = {
        "question_time_limits": {
            "easy|MCQ": 0,
        }
    }

    with pytest.raises(ValueError):
        validate_exam_config(
            None,
            selection_rules=rules,
            total_questions=1,
        )

@pytest.mark.parametrize(
    "marks_mode",
    ["total", "question_groups", "question_bank"],
)
def test_accepts_supported_marks_modes_with_question_group_counts(marks_mode):
    rules = {
        "marks_mode": marks_mode,
        "group_counts": {
            "easy|MCQ": 1,
            "medium|short_answer": 1,
        },
    }

    assert validate_exam_config(
        20,
        selection_rules=rules,
        total_questions=2,
    ) is True


def test_rejects_unknown_marks_mode():
    rules = {
        "marks_mode": "unsupported_mode",
        "group_counts": {"easy|MCQ": 1},
    }

    with pytest.raises(ValueError, match="Invalid marks_mode"):
        validate_exam_config(
            20,
            selection_rules=rules,
            total_questions=1,
        )


@pytest.mark.parametrize("source_mode", ["pdf", "bank", "both"])
def test_allows_persisted_question_source_metadata(source_mode):
    rules = {
        "question_source_mode": source_mode,
        "pdf_source_ids": [12, 34],
    }

    assert validate_exam_config(
        60,
        selection_rules=rules,
        total_questions=2,
    ) is True


def test_rejects_invalid_question_source_mode():
    with pytest.raises(ValueError, match="question_source_mode"):
        validate_exam_config(
            60,
            selection_rules={"question_source_mode": "unknown"},
            total_questions=2,
        )


def test_rejects_invalid_or_duplicate_pdf_source_ids():
    for source_ids in ([1, 0], [1, True], [1, 1], "12"):
        with pytest.raises(ValueError, match="pdf_source_ids"):
            validate_exam_config(
                60,
                selection_rules={"pdf_source_ids": source_ids},
                total_questions=2,
            )
