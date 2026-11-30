"""Examination-specific maximum-mark lookup helpers."""

import math


def get_question_maximum_marks(exam, question):
    """Return this examination's mark value without changing shared question-bank data."""
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    marks_by_group = rules.get("marks_by_group")
    question_type = getattr(question.question_type, "value", question.question_type)
    difficulty = getattr(question.difficulty, "value", question.difficulty)
    key = f"{difficulty}|{question_type}"
    if marks_by_group is not None:
        value = marks_by_group.get(key) if isinstance(marks_by_group, dict) else None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Maximum marks must be configured in Examination Settings for {key}.")
        return float(value)
    individual_marks = rules.get("question_marks")
    if rules.get("marks_mode") == "total" and isinstance(individual_marks, dict):
        value = individual_marks.get(str(question.id))
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"Invalid individual maximum marks for question {question.id}.")
            return float(value)
    return float(question.marks or 0)


def get_question_negative_marks(exam, question):
    """Return this exam's penalty without mutating shared question-bank data."""
    if exam is None or not exam.negative_marking:
        return 0.0
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    overrides = rules.get("negative_marks_by_question")
    if isinstance(overrides, dict):
        value = overrides.get(str(question.id))
        if value is not None:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError(f"Invalid negative marks for question {question.id}.")
            return float(value)
    return float(question.negative_marks or 0)
