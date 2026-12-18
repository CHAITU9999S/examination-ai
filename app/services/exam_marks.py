"""Examination-specific maximum-mark lookup and per-session fallback allocation."""

import math


def get_question_maximum_marks(exam, question, session=None):
    """Return the saved per-session mark when present, otherwise exam configuration."""
    if session is not None and isinstance(getattr(session, "question_marks_snapshot", None), dict):
        key = str(question.id)
        if key not in session.question_marks_snapshot:
            raise ValueError(f"The saved maximum-mark snapshot is missing question {question.id}.")
        value = session.question_marks_snapshot[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"The saved maximum marks for question {question.id} are invalid.")
        return float(value)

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


def get_fallback_question_mark_bounds(question):
    """Return conservative per-question bounds for fallback mark allocation."""
    ranges = {
        "MCQ": {"easy": (1, 2), "medium": (1, 3), "hard": (2, 4)},
        "multi_select": {"easy": (1, 3), "medium": (2, 4), "hard": (3, 5)},
        "short_answer": {"easy": (1, 3), "medium": (2, 4), "hard": (4, 6)},
        "long_answer": {"easy": (3, 5), "medium": (5, 8), "hard": (8, 10)},
        "image_upload": {"easy": (2, 4), "medium": (3, 6), "hard": (5, 8)},
    }
    q_type = getattr(question.question_type, "value", question.question_type)
    difficulty = getattr(question.difficulty, "value", question.difficulty)
    bounds = ranges.get(q_type, {}).get(difficulty)
    if bounds is None:
        raise ValueError(f"No fallback mark range is defined for {difficulty} {q_type} questions.")
    return bounds


def allocate_fallback_question_marks(
    exam,
    questions,
    proposed_marks=None,
    variation_seed=None,
    fixed_marks=None,
):
    """Allocate exact per-paper marks within type/level bounds, optionally varying the allocation."""
    import random

    if exam.total_marks is None:
        raise ValueError("A configured Total Marks value is required for fallback allocation.")
    target = float(exam.total_marks)
    target_cents = round(target * 100)
    if target_cents <= 0 or not math.isclose(target_cents / 100, target, rel_tol=0, abs_tol=0.0001):
        raise ValueError("Total Marks must be positive and have at most two decimal places.")

    fixed_marks = fixed_marks if isinstance(fixed_marks, dict) else {}
    allocations = {}
    capacities = {}
    weights = {}
    bounds_by_key = {}
    rng = random.Random(str(variation_seed)) if variation_seed is not None else None

    for question in questions:
        q_type = getattr(question.question_type, "value", question.question_type)
        difficulty = getattr(question.difficulty, "value", question.difficulty)
        minimum, maximum = get_fallback_question_mark_bounds(question)
        key = str(question.id)
        bounds_by_key[key] = (minimum, maximum)
        if key in fixed_marks:
            fixed_value = fixed_marks[key]
            if (
                isinstance(fixed_value, bool)
                or not isinstance(fixed_value, (int, float))
                or not math.isfinite(fixed_value)
            ):
                raise ValueError(f"Fixed maximum marks for question {question.id} are invalid.")
            fixed_cents = round(float(fixed_value) * 100)
            if (
                not math.isclose(fixed_cents / 100, float(fixed_value), rel_tol=0, abs_tol=0.0001)
                or fixed_cents < minimum * 100
                or fixed_cents > maximum * 100
            ):
                raise ValueError(
                    f"Mandatory question {question.id} has marks outside the permitted range for its type and difficulty."
                )
            allocations[key] = fixed_cents
            capacities[key] = 0
        else:
            allocations[key] = int(minimum * 100)
            capacities[key] = int((maximum - minimum) * 100)

        type_weight = {
            "MCQ": 1.0,
            "multi_select": 1.3,
            "short_answer": 1.6,
            "long_answer": 2.2,
            "image_upload": 1.8,
        }.get(q_type, 1.0)
        difficulty_weight = {"easy": 1.0, "medium": 1.5, "hard": 2.0}.get(difficulty, 1.0)
        jitter = rng.uniform(0.55, 1.75) if rng is not None and key not in fixed_marks else 1.0
        weights[key] = type_weight * difficulty_weight * jitter

    # AI proposals remain optional. They are accepted only if every key, range,
    # fixed mandatory mark, precision, and the exact paper total are correct.
    if isinstance(proposed_marks, dict) and set(proposed_marks) == set(allocations):
        normalized = {}
        valid = True
        for key, value in proposed_marks.items():
            minimum, maximum = bounds_by_key[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                valid = False
                break
            cents = round(float(value) * 100)
            if (
                not math.isclose(cents / 100, float(value), rel_tol=0, abs_tol=0.0001)
                or cents < minimum * 100
                or cents > maximum * 100
            ):
                valid = False
                break
            if key in fixed_marks and not math.isclose(float(value), float(fixed_marks[key]), rel_tol=0, abs_tol=0.0001):
                valid = False
                break
            normalized[key] = round(cents / 100, 2)
        if valid and math.isclose(sum(normalized.values()), target, rel_tol=0, abs_tol=0.0001):
            return normalized

    remaining = target_cents - sum(allocations.values())
    maximum_capacity = sum(capacities.values())
    if remaining < 0 or remaining > maximum_capacity:
        minimum_total = sum(allocations.values()) / 100
        maximum_total = (sum(allocations.values()) + maximum_capacity) / 100
        raise ValueError(
            f"The configured Total Marks ({target:g}) cannot be allocated within the fallback question ranges. "
            f"For this paper the supported range is {minimum_total:g} to {maximum_total:g}. "
            "Add or change eligible questions, or adjust Total Marks."
        )

    # Seeded weighted water-filling creates reproducible but distinct mark
    # distributions for repeated question sets. The overall maximum never changes.
    active = {key for key in allocations if capacities[key] > 0}
    while remaining > 0 and active:
        total_weight = sum(weights[key] for key in active)
        progressed = False
        order = sorted(active, key=lambda key: (-weights[key], int(key)))
        if rng is not None:
            rng.shuffle(order)
        for key in order:
            if remaining <= 0:
                break
            share = max(1, int(remaining * weights[key] / total_weight))
            addition = min(capacities[key], share, remaining)
            if addition <= 0:
                active.discard(key)
                continue
            allocations[key] += addition
            capacities[key] -= addition
            remaining -= addition
            progressed = True
            if capacities[key] <= 0:
                active.discard(key)
        if not progressed:
            break

    if remaining != 0:
        raise ValueError("Fallback marks could not reach the exact configured Total Marks.")
    snapshot = {key: round(value / 100, 2) for key, value in allocations.items()}
    if not math.isclose(sum(snapshot.values()), target, rel_tol=0, abs_tol=0.0001):
        raise ValueError("Fallback marks do not equal the configured Total Marks.")
    return snapshot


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
