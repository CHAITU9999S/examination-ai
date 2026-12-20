import math


from sqlalchemy.orm import Session, defer
from sqlalchemy.exc import SQLAlchemyError

from app.models import (
    Exam,
    ExamQuestion,
    ExamSession,
    QuestionBank,
)
from app.question_bank_models import QuestionCollectionItem
from app.services.paper_generator import generate_paper
from app.services.exam_marks import get_question_maximum_marks, get_fallback_question_mark_bounds


# ==========================================
# HELPER FUNCTIONS
# ==========================================

def _enum_value(value):
    """Convert an enum value to its underlying string."""

    return getattr(value, "value", value)


def _paper_overlap_allowed(candidate_ids, previous_papers, maximum_overlap=0.25):
    """Check overlap using complete paper question sets, including mandatory questions.

    The denominator is the smaller complete paper, so variable paper sizes and
    questions shared by every paper are handled by the same symmetric rule.
    Integer arithmetic avoids floating-point boundary errors.
    """
    candidate = set(candidate_ids)
    if not candidate:
        return False
    for previous_ids in previous_papers:
        previous = set(previous_ids or ())
        if not previous:
            continue
        comparison_size = min(len(candidate), len(previous))
        shared_count = len(candidate.intersection(previous))
        if shared_count * 100 > comparison_size * maximum_overlap * 100 + 1e-9:
            return False
    return True


def _get_assigned_questions(
    exam: Exam,
    db: Session,
):
    """
    Retrieve only questions assigned to this examination.

    ExamQuestion is the authoritative assignment table.
    """

    questions = (
        db.query(QuestionBank)
        .options(
            defer(QuestionBank.question_image_data),
            defer(QuestionBank.expected_answer_image_data),
        )
        .join(
            ExamQuestion,
            ExamQuestion.question_id == QuestionBank.id,
        )
        .filter(
            ExamQuestion.exam_id == exam.id,
        )
        .order_by(
            ExamQuestion.question_order.asc(),
            ExamQuestion.id.asc(),
        )
        .all()
    )

    if not questions:
        raise ValueError(
            "No questions have been assigned to this examination."
        )

    return questions


def _get_question_count(
    exam: Exam,
    available_count: int,
):
    """Determine the number of questions required for the paper."""

    number = exam.total_questions

    if number is None:
        group_counts = (exam.selection_rules or {}).get("group_counts")
        number = sum(group_counts.values()) if isinstance(group_counts, dict) and group_counts else available_count

    if (
        isinstance(number, bool)
        or not isinstance(number, int)
        or number <= 0
    ):
        raise ValueError(
            "The examination must have a positive question count."
        )

    if number > available_count:
        raise ValueError(
            "Not enough assigned questions are available for this examination."
        )

    return number


def _get_selection_question_pool(
    exam: Exam,
    questions: list[QuestionBank],
):
    """Apply simple exam-wide selection filters consistently."""

    rules = exam.selection_rules or {}

    if not isinstance(rules, dict):
        raise ValueError(
            "Examination selection rules must be a dictionary."
        )

    if (
        rules.get("difficulty")
        and not rules.get("difficulty_counts")
        and not rules.get("question_type_counts")
    ):
        required_difficulty = rules["difficulty"]

        questions = [
            question
            for question in questions
            if _enum_value(question.difficulty) == required_difficulty
        ]

        if not questions:
            raise ValueError(
                "No assigned questions match the configured difficulty."
            )

    return questions


def _build_balanced_group_counts(questions, number_of_questions, total_marks=None, enforce_group_marks=True):
    """Create one fixed type/difficulty distribution for every student's paper."""
    available_by_group = {}
    marks_by_group = {}
    for question in questions:
        question_type = _enum_value(question.question_type)
        difficulty = _enum_value(question.difficulty)
        key = f"{difficulty}|{question_type}"
        available_by_group[key] = available_by_group.get(key, 0) + 1
        marks = float(question.marks or 0)
        if enforce_group_marks and key in marks_by_group and not math.isclose(marks_by_group[key], marks, rel_tol=0, abs_tol=0.0001):
            raise ValueError("Maximum marks must be equal within each question type and difficulty group.")
        marks_by_group[key] = marks

    total_available = sum(available_by_group.values())
    if number_of_questions > total_available:
        raise ValueError("Not enough eligible questions are available for this examination.")

    if total_marks is not None:
        target_cents = round(float(total_marks) * 100)
        if target_cents <= 0 or not math.isclose(target_cents / 100, float(total_marks), abs_tol=0.0001):
            raise ValueError("Total Marks must be a positive amount with at most two decimal places.")

        # Find a fixed group distribution that satisfies both the question count
        # and total marks. Every student then receives the same group counts.
        groups = sorted(available_by_group)
        states = {(0, 0): ()}
        for group in groups:
            marks_cents = round(marks_by_group[group] * 100)
            next_states = dict(states)
            for (count, amount), allocation in states.items():
                for group_count in range(1, min(available_by_group[group], number_of_questions - count) + 1):
                    new_amount = amount + marks_cents * group_count
                    new_count = count + group_count
                    if new_amount > target_cents:
                        break
                    key = (new_count, new_amount)
                    candidate = allocation + ((group, group_count),)
                    current = next_states.get(key)
                    candidate_types = {item[0].split("|", 1)[1] for item in candidate}
                    current_types = {item[0].split("|", 1)[1] for item in current or ()}
                    if current is None or (len(candidate_types), len(candidate)) > (len(current_types), len(current)):
                        next_states[key] = candidate
            states = next_states

        candidates = states.get((number_of_questions, target_cents))
        if candidates is None:
            raise ValueError(
                f"The assigned question bank cannot create a paper with exactly {number_of_questions} questions and {float(total_marks):g} total marks. Add eligible questions or adjust Total Questions/Total Marks."
            )
        selected_types = {group.split("|", 1)[1] for group, count in candidates if count > 0}
        available_types = {group.split("|", 1)[1] for group in available_by_group}
        if number_of_questions > 1 and len(available_types) > 1 and len(selected_types) < 2:
            raise ValueError(
                "The requested Total Questions and Total Marks cannot produce a paper containing more than one question type, although multiple eligible question types are available. Adjust the question count, total marks, or eligible question bank."
            )
        return dict(candidates)

    # Allocate proportionally to the available bank composition. Largest
    # remainders receive the final places, with a stable tie-break by group.
    counts = {
        group: (number_of_questions * available) // total_available
        for group, available in available_by_group.items()
    }
    remainder = number_of_questions - sum(counts.values())
    ranked_groups = sorted(
        available_by_group,
        key=lambda group: (
            -((number_of_questions * available_by_group[group]) % total_available),
            group,
        ),
    )
    for group in ranked_groups:
        if remainder <= 0:
            break
        if counts[group] < available_by_group[group]:
            counts[group] += 1
            remainder -= 1
    if remainder:
        raise ValueError("The question bank cannot provide the configured balanced question distribution.")
    return {group: count for group, count in counts.items() if count > 0}


def _build_diverse_group_counts(questions, number_of_questions, reserved_questions=None):
    """Allocate optional paper slots across as many eligible types and levels as possible."""
    reserved_questions = list(reserved_questions or [])
    available_by_group = {}
    all_types = {_enum_value(question.question_type) for question in reserved_questions}
    all_difficulties = {_enum_value(question.difficulty) for question in reserved_questions}
    selected_types = set(all_types)
    selected_difficulties = set(all_difficulties)
    for question in questions:
        question_type = _enum_value(question.question_type)
        difficulty = _enum_value(question.difficulty)
        group = f"{difficulty}|{question_type}"
        available_by_group[group] = available_by_group.get(group, 0) + 1
        all_types.add(question_type)
        all_difficulties.add(difficulty)
    if number_of_questions < 0 or number_of_questions > sum(available_by_group.values()):
        raise ValueError("Not enough eligible questions are available for a balanced paper.")
    target_types = min(4, len(all_types), len(reserved_questions) + number_of_questions)
    target_difficulties = min(3, len(all_difficulties), len(reserved_questions) + number_of_questions)
    counts = {}
    for _ in range(number_of_questions):
        candidates = [g for g, n in available_by_group.items() if counts.get(g, 0) < n]
        if not candidates:
            raise ValueError("The question bank cannot provide the requested diverse paper.")
        def priority(group):
            difficulty, question_type = group.split("|", 1)
            new_type = question_type not in selected_types and len(selected_types) < target_types
            new_difficulty = difficulty not in selected_difficulties and len(selected_difficulties) < target_difficulties
            return (int(new_type) + int(new_difficulty), int(new_type), int(new_difficulty), -counts.get(group, 0), group)
        chosen = max(candidates, key=priority)
        difficulty, question_type = chosen.split("|", 1)
        counts[chosen] = counts.get(chosen, 0) + 1
        selected_types.add(question_type)
        selected_difficulties.add(difficulty)
    return {group: count for group, count in counts.items() if count > 0}

def _generate_exact_marks_selection(
    questions,
    number_of_questions,
    total_marks,
    seed,
    group_counts=None,
    marks_by_group=None,
    question_marks=None,
    randomize=True,
    reserved_questions=None,
):
    """Select an exact-size paper whose marks match while preferring broad type/level diversity."""
    import random

    target_cents = round(float(total_marks) * 100)
    if target_cents <= 0 or not math.isclose(target_cents / 100, float(total_marks), abs_tol=0.0001):
        raise ValueError("Total Marks must be a positive amount with at most two decimal places.")

    rng = random.Random(seed)
    configured_marks = marks_by_group if isinstance(marks_by_group, dict) else {}

    def effective_marks(question):
        question_type = _enum_value(question.question_type)
        difficulty = _enum_value(question.difficulty)
        group_key = f"{difficulty}|{question_type}"
        individual_marks = question_marks if isinstance(question_marks, dict) else {}
        value = (
            individual_marks.get(str(question.id), question.marks or 0)
            if individual_marks else configured_marks.get(group_key, question.marks or 0)
        )
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Maximum marks must be positive for question group {group_key}.")
        cents = round(float(value) * 100)
        if not math.isclose(cents / 100, float(value), abs_tol=0.0001):
            raise ValueError("Question marks must have at most two decimal places.")
        return cents

    if group_counts:
        if not isinstance(group_counts, dict) or sum(group_counts.values()) != number_of_questions:
            raise ValueError("Configured type/difficulty counts must equal the requested question count.")
        available_by_group = {}
        for question in questions:
            key = f"{_enum_value(question.difficulty)}|{_enum_value(question.question_type)}"
            available_by_group.setdefault(key, []).append(question)

        # Find one exact-mark subset for every required group, then combine
        # those subsets. Marks may differ between individual questions.
        combined_states = {0: ()}
        for group_key, required_count in sorted(group_counts.items()):
            if isinstance(required_count, bool) or not isinstance(required_count, int) or required_count < 0:
                raise ValueError("Configured type/difficulty counts must be non-negative whole numbers.")
            if required_count == 0:
                continue
            available = list(available_by_group.get(group_key, []))
            if required_count > len(available):
                raise ValueError(f"Not enough questions in the configured group: {group_key}.")
            if randomize:
                rng.shuffle(available)

            group_states = {(0, 0): ()}
            for question in available:
                marks_cents = effective_marks(question)
                for (count, amount), ids in list(group_states.items()):
                    if count >= required_count or amount + marks_cents > target_cents:
                        continue
                    state_key = (count + 1, amount + marks_cents)
                    if state_key not in group_states:
                        group_states[state_key] = ids + (question.id,)

            group_options = {
                amount: ids
                for (count, amount), ids in group_states.items()
                if count == required_count
            }
            if not group_options:
                raise ValueError(
                    f"The questions in {group_key} cannot supply the required {required_count} questions within the configured Total Marks."
                )

            next_combined = {}
            for previous_amount, previous_ids in combined_states.items():
                for group_amount, group_ids in group_options.items():
                    total_amount = previous_amount + group_amount
                    if total_amount <= target_cents and total_amount not in next_combined:
                        next_combined[total_amount] = previous_ids + group_ids
            combined_states = next_combined
            if not combined_states:
                break

        selected_ids = combined_states.get(target_cents)
        if selected_ids is None or len(selected_ids) != number_of_questions:
            raise ValueError(
                f"The assigned question bank cannot create a paper with exactly {number_of_questions} questions, the configured type/difficulty counts, and {target_cents / 100:g} total marks. Adjust the question marks, question counts, or Total Marks."
            )
        selected_ids = list(selected_ids)
        if randomize:
            rng.shuffle(selected_ids)
        return selected_ids

    ordered_questions = list(questions)
    if randomize:
        rng.shuffle(ordered_questions)

    reserved_questions = list(reserved_questions or [])
    question_by_id = {question.id: question for question in ordered_questions}

    def diversity_score(ids):
        chosen = reserved_questions + [question_by_id[qid] for qid in ids]
        types, difficulties, groups = {}, {}, {}
        for question in chosen:
            q_type = _enum_value(question.question_type)
            difficulty = _enum_value(question.difficulty)
            types[q_type] = types.get(q_type, 0) + 1
            difficulties[difficulty] = difficulties.get(difficulty, 0) + 1
            group = f"{difficulty}|{q_type}"
            groups[group] = groups.get(group, 0) + 1
        return (
            len(types), len(difficulties), len(groups),
            -max(types.values(), default=0),
            -max(difficulties.values(), default=0),
            -max(groups.values(), default=0),
        )

    states = {(0, 0): ()}
    for question in ordered_questions:
        marks_cents = effective_marks(question)
        for (count, amount), selected_ids in list(states.items()):
            if count >= number_of_questions or amount + marks_cents > target_cents:
                continue
            key = (count + 1, amount + marks_cents)
            candidate = selected_ids + (question.id,)
            current = states.get(key)
            if current is None or diversity_score(candidate) > diversity_score(current):
                states[key] = candidate

    selected_ids = states.get((number_of_questions, target_cents))
    if selected_ids is None:
        raise ValueError(
            f"The assigned question bank cannot create a paper with exactly "
            f"{number_of_questions} questions and {target_cents / 100:g} total marks. "
            "Add eligible questions or adjust Total Questions/Total Marks."
        )
    return list(selected_ids)


def record_generation_selection(generation_context: dict, selected_ids: list[int]) -> None:
    """Add a successfully validated paper to the in-memory generation context."""
    saved_selection = list(selected_ids)
    generation_context["previous_selections"].append(saved_selection)
    cache = generation_context.get("_paper_selection_cache")
    if cache is None:
        return
    cache["previous_paper_lists"].append(saved_selection)
    cache["used_papers"].add(frozenset(saved_selection))
    while len(cache["position_counts"]) < len(saved_selection):
        cache["position_counts"].append({})
    for index, question_id in enumerate(saved_selection):
        cache["position_counts"][index][question_id] = (
            cache["position_counts"][index].get(question_id, 0) + 1
        )
    optional_mask = 0
    for question_id in set(saved_selection):
        optional_position = cache["optional_index"].get(question_id)
        if optional_position is not None:
            optional_mask |= 1 << optional_position
            previous_count = cache["usage_counts"][question_id]
            cache["usage_histogram"][previous_count] -= 1
            if cache["usage_histogram"][previous_count] == 0:
                del cache["usage_histogram"][previous_count]
            cache["usage_counts"][question_id] = previous_count + 1
            cache["usage_histogram"][previous_count + 1] = cache["usage_histogram"].get(previous_count + 1, 0) + 1
    cache["previous_optional_masks"].append(optional_mask)


# ==========================================
# GENERATE SESSION QUESTION IDS
# ==========================================

def generate_session_question_ids(
    exam: Exam,
    student_id: int,
    db: Session,
    generation_context: dict | None = None,
    question_count_override: int | None = None,
    record_selection: bool = True,
):
    """
    Generate a deterministic question paper for one student.

    The same student and examination receive the same selection
    when the same available questions and configuration are used.
    """

    # This function also contains deterministic local imports later in the
    # selection pipeline; initialize the module here before ordering uses it.
    import random

    if not isinstance(student_id, int) or isinstance(student_id, bool):
        raise ValueError("Student ID must be a valid integer.")

    if student_id <= 0:
        raise ValueError("Student ID must be positive.")

    # Serialize allocation per exam so simultaneous starts cannot choose the same
    # previously-unused paper from the same assigned question pool. Bulk assignment
    # prepares this context once and reuses it for each selected student.
    if generation_context is None:
        db.query(Exam.id).filter(Exam.id == exam.id).with_for_update().first()
        questions = _get_assigned_questions(exam, db)
    else:
        questions = generation_context["questions"]

    rules = exam.selection_rules or {}

    if not isinstance(rules, dict):
        raise ValueError(
            "Examination selection rules must be a dictionary."
        )

    questions = _get_selection_question_pool(
        exam,
        questions,
    )

    configured_question_count = _get_question_count(
        exam,
        len(questions),
    )
    question_count = configured_question_count if question_count_override is None else question_count_override
    if (
        isinstance(question_count, bool)
        or not isinstance(question_count, int)
        or question_count < max(1, configured_question_count - 1)
        or question_count > configured_question_count + 1
    ):
        raise ValueError("Generated paper question count may vary by at most one from the configured count.")

    mandatory_feature_enabled = bool(rules.get("mandatory_questions_enabled")) and bool(exam.randomize_questions)
    if mandatory_feature_enabled:
        if generation_context is None:
            mandatory_ids = {
                row[0] for row in db.query(ExamQuestion.question_id).filter(
                    ExamQuestion.exam_id == exam.id,
                    ExamQuestion.is_mandatory.is_(True),
                ).all()
            }
        else:
            mandatory_ids = generation_context["mandatory_ids"]
    else:
        mandatory_ids = set()
    mandatory_questions = [question for question in questions if question.id in mandatory_ids]
    configured_mandatory_count = rules.get("mandatory_question_count") if mandatory_feature_enabled else None
    if configured_mandatory_count not in (None, ""):
        required_mandatory_count = int(configured_mandatory_count)
    elif mandatory_feature_enabled:
        # In Question Bank-only exams the Examiner chooses the mandatory
        # questions manually, so their selected count becomes the final count.
        required_mandatory_count = len(mandatory_questions)
        if required_mandatory_count < 1:
            raise ValueError("Select at least one mandatory Question Bank question before students start.")
    else:
        required_mandatory_count = 0
    if len(mandatory_questions) != required_mandatory_count:
        raise ValueError(f"Select exactly {required_mandatory_count} mandatory question(s) before students start.")
    if len(mandatory_questions) > question_count:
        raise ValueError("The number of mandatory questions cannot exceed the configured paper size.")

    optional_questions = [question for question in questions if question.id not in mandatory_ids]
    remaining_count = question_count - len(mandatory_questions)
    if remaining_count > len(optional_questions):
        raise ValueError("Not enough non-mandatory questions are available to complete every student's paper.")

    question_ids = [question.id for question in questions]
    optional_question_ids = [question.id for question in optional_questions]

    question_details = {
        question.id: {
            "difficulty": _enum_value(question.difficulty),
            "question_type": _enum_value(question.question_type),
        }
        for question in questions
    }
    optional_question_details = {
        question.id: question_details[question.id] for question in optional_questions
    }

    difficulty_counts = rules.get("difficulty_counts")
    question_type_counts = rules.get("question_type_counts")

    # Mandatory questions are reserved for every student. Random selection
    # applies only to the remaining places in the paper.
    mandatory_marks = 0.0
    individual_marks = rules.get("question_marks") if isinstance(rules.get("question_marks"), dict) else {}
    configured_marks = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
    mandatory_counts = {}
    for question in mandatory_questions:
        q_type = _enum_value(question.question_type)
        difficulty = _enum_value(question.difficulty)
        group_key = f"{difficulty}|{q_type}"
        mandatory_counts[group_key] = mandatory_counts.get(group_key, 0) + 1
        mark_value = (
            individual_marks.get(str(question.id), question.marks or 0)
            if individual_marks else configured_marks.get(group_key, question.marks or 0)
        )
        mandatory_marks += float(mark_value)

    requested_group_counts = rules.get("group_counts")
    remaining_group_counts = None
    remaining_difficulty_counts = None
    remaining_type_counts = None
    if not requested_group_counts:
        if isinstance(difficulty_counts, dict):
            remaining_difficulty_counts = dict(difficulty_counts)
            for question in mandatory_questions:
                difficulty = _enum_value(question.difficulty)
                if difficulty not in remaining_difficulty_counts or remaining_difficulty_counts[difficulty] <= 0:
                    raise ValueError("A mandatory question is outside the configured difficulty distribution.")
                remaining_difficulty_counts[difficulty] -= 1
        if isinstance(question_type_counts, dict):
            remaining_type_counts = dict(question_type_counts)
            for question in mandatory_questions:
                question_type = _enum_value(question.question_type)
                if question_type not in remaining_type_counts or remaining_type_counts[question_type] <= 0:
                    raise ValueError("A mandatory question is outside the configured question-type distribution.")
                remaining_type_counts[question_type] -= 1
    if requested_group_counts:
        remaining_group_counts = {}
        for group, required in requested_group_counts.items():
            left = int(required) - mandatory_counts.get(group, 0)
            if left < 0:
                raise ValueError("Mandatory questions exceed the configured count for " + group + ".")
            remaining_group_counts[group] = left
        if sum(remaining_group_counts.values()) != remaining_count:
            raise ValueError("Mandatory questions do not match the configured type/difficulty question counts.")

    elif (
        not isinstance(difficulty_counts, dict)
        and not isinstance(question_type_counts, dict)
        and not rules.get("difficulty")
        and exam.total_marks is None
        and not (
            generation_context is not None
            and generation_context.get("preferred_total_marks") is not None
        )
    ):
        eligible_optional_questions = optional_questions
        if rules.get("marks_mode") == "question_groups":
            eligible_marks_groups = {
                key for key, value in (rules.get("marks_by_group") or {}).items()
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            }
            eligible_optional_questions = [
                question for question in optional_questions
                if f"{_enum_value(question.difficulty)}|{_enum_value(question.question_type)}" in eligible_marks_groups
            ]
        remaining_group_counts = _build_diverse_group_counts(
            eligible_optional_questions,
            remaining_count,
            reserved_questions=mandatory_questions,
        )

    # Give each student a different question set whenever the pool allows it.
    # When question-order randomization is disabled, retain the exam's configured
    # order within each student's unique selection.
    if generation_context is None:
        previous_selections = db.query(
            ExamSession.selected_question_ids,
        ).filter(
            ExamSession.exam_id == exam.id,
            ExamSession.selected_question_ids.isnot(None),
        ).all()
        # Compare against all previously generated sizes, not only papers
        # matching this candidate's question count.
        previous_paper_lists = [
            selection[0] for selection in previous_selections
            if isinstance(selection[0], list) and selection[0]
        ]
        used_papers = {frozenset(paper) for paper in previous_paper_lists}
        cache = None
    else:
        cache = generation_context.get("_paper_selection_cache")
        if cache is None:
            # Keep every prior paper size in the comparison history. Question-count
            # variation must not let a 7-question paper bypass overlap checks
            # against an 8- or 9-question paper.
            previous_paper_lists = [
                selection for selection in generation_context["previous_selections"]
                if isinstance(selection, list) and selection
            ]
            used_papers = {frozenset(paper) for paper in previous_paper_lists}
        else:
            previous_paper_lists = cache["previous_paper_lists"]
            used_papers = cache["used_papers"]
        previous_selections = []

    # Cache paper-comparison structures across all students in one bulk
    # assignment. This avoids repeatedly scanning every earlier paper for
    # every candidate generated for every student.
    if generation_context is not None:
        cache = generation_context.get("_paper_selection_cache")
        if cache is None:
            optional_index = {question_id: index for index, question_id in enumerate(optional_question_ids)}
            position_counts = [dict() for _ in range(question_count)]
            previous_optional_masks = []
            usage_counts_cache = {question_id: 0 for question_id in optional_question_ids}
            for paper in previous_paper_lists:
                for index, question_id in enumerate(paper[:question_count]):
                    position_counts[index][question_id] = position_counts[index].get(question_id, 0) + 1
                mask = 0
                for question_id in set(paper):
                    if question_id in optional_index:
                        mask |= 1 << optional_index[question_id]
                        usage_counts_cache[question_id] += 1
                previous_optional_masks.append(mask)
            cache = {
                "previous_paper_lists": previous_paper_lists,
                "used_papers": used_papers,
                "position_counts": position_counts,
                "optional_index": optional_index,
                "previous_optional_masks": previous_optional_masks,
                "usage_counts": usage_counts_cache,
                "usage_histogram": {},
            }
            for usage_count in usage_counts_cache.values():
                cache["usage_histogram"][usage_count] = cache["usage_histogram"].get(usage_count, 0) + 1
            generation_context["_paper_selection_cache"] = cache
        previous_paper_lists = cache["previous_paper_lists"]
        used_papers = cache["used_papers"]
        position_counts = cache["position_counts"]
        previous_optional_masks = cache["previous_optional_masks"]
        optional_index = cache["optional_index"]
    else:
        position_counts = [dict() for _ in range(question_count)]
        for paper in previous_paper_lists:
            for index, question_id in enumerate(paper[:question_count]):
                position_counts[index][question_id] = position_counts[index].get(question_id, 0) + 1
        optional_index = {question_id: index for index, question_id in enumerate(optional_question_ids)}
        previous_optional_masks = []
        for paper in previous_paper_lists:
            mask = 0
            for question_id in set(paper):
                if question_id in optional_index:
                    mask |= 1 << optional_index[question_id]
            previous_optional_masks.append(mask)

    # With no explicit type/difficulty counts, select the configured total
    # from the complete eligible question pool. Do not invent a balanced
    # distribution: the creator did not request one.
    group_counts = rules.get("group_counts")

    total_combinations = math.comb(len(optional_question_ids), remaining_count) if remaining_count else 1
    if remaining_group_counts is not None:
        available_by_group = {}
        for question_id in optional_question_ids:
            details = optional_question_details.get(question_id) or {}
            key = f"{_enum_value(details.get('difficulty'))}|{_enum_value(details.get('question_type'))}"
            available_by_group[key] = available_by_group.get(key, 0) + 1
        total_combinations = 1
        for group, required in remaining_group_counts.items():
            available = available_by_group.get(group, 0)
            if required > available:
                total_combinations = 0
                break
            total_combinations *= math.comb(available, required)

    def build_candidate(seed_salt):
        if remaining_count == 0:
            if exam.total_marks is not None and not math.isclose(mandatory_marks, float(exam.total_marks), rel_tol=0, abs_tol=0.0001):
                raise ValueError("Mandatory question marks do not equal the configured Total Marks.")
            optional_ids = []
        elif exam.total_marks is not None:
            optional_ids = _generate_exact_marks_selection(
                questions=optional_questions,
                number_of_questions=remaining_count,
                total_marks=float(exam.total_marks) - mandatory_marks,
                seed=f"{exam.id}-{student_id}-{seed_salt}",
                group_counts=remaining_group_counts,
                marks_by_group=rules.get("marks_by_group"),
                question_marks=rules.get("question_marks"),
                randomize=exam.randomize_questions is not False,
                reserved_questions=mandatory_questions if remaining_group_counts is None else None,
            )
        else:
            optional_ids = generate_paper(
                question_ids=optional_question_ids,
                student_id=student_id,
                exam_id=exam.id,
                number_of_questions=remaining_count,
                question_details=optional_question_details,
                difficulty_counts=None if remaining_group_counts is not None else remaining_difficulty_counts,
                question_type_counts=None if remaining_group_counts is not None else remaining_type_counts,
                group_counts=remaining_group_counts,
                randomize=exam.randomize_questions is not False,
                seed_salt=seed_salt,
            )
        combined = [question.id for question in mandatory_questions] + optional_ids
        if exam.randomize_questions is not False:
            import random
            best_order = None
            best_collisions = None
            # Try permutations of the complete paper. Prefer an ordering where
            # shared questions occupy different positions from every earlier
            # student's paper, including common mandatory questions.
            for order_seed in range(16 if generation_context is not None else 64):
                ordered = list(combined)
                random.Random(f"{exam.id}-{student_id}-{seed_salt}-order-{order_seed}").shuffle(ordered)
                # Question-count variation can make a candidate longer than
                # the position cache created by the first paper. Extend it
                # before scoring so every position participates safely.
                while len(position_counts) < len(ordered):
                    position_counts.append({})
                collisions = sum(
                    position_counts[index].get(question_id, 0)
                    for index, question_id in enumerate(ordered)
                )
                if best_collisions is None or collisions < best_collisions:
                    best_order = ordered
                    best_collisions = collisions
                if collisions == 0:
                    break
            combined = best_order or combined
        return combined

    selected_ids = None
    if exam.randomize_questions is False:
        selected_ids = build_candidate(0)
    elif remaining_count == 0:
        selected_ids = build_candidate(0)
        if frozenset(selected_ids) in used_papers:
            raise ValueError(
                "The assigned question pool cannot create a different question paper for every student. "
                "At least one non-mandatory question must differ between student papers."
            )
    else:
        # Balance question exposure across students. Mandatory questions are
        # excluded because they intentionally appear in every paper.
        if generation_context is not None:
            usage_counts = cache["usage_counts"]
            usage_histogram = cache["usage_histogram"]
        else:
            usage_counts = {question_id: 0 for question_id in optional_question_ids}
            for selection, in previous_selections:
                if not isinstance(selection, list):
                    continue
                for question_id in set(selection):
                    if question_id in usage_counts:
                        usage_counts[question_id] += 1
            usage_histogram = {}
            for usage_count in usage_counts.values():
                usage_histogram[usage_count] = usage_histogram.get(usage_count, 0) + 1

        # Enumerate valid question-ID combinations instead of relying on random
        # sampling. Small and medium pools are exhausted exactly, so capacity
        # validation cannot miss a valid combination by chance.
        import random
        from itertools import combinations, islice, product

        tie_breaker = random.Random(
            f"{exam.id}-common-paper"
            if exam.randomize_questions is False
            else f"{exam.id}-{student_id}-balanced-paper"
        )
        shuffled_optional_ids = list(optional_question_ids)
        tie_breaker.shuffle(shuffled_optional_ids)

        optional_question_by_id = {question.id: question for question in optional_questions}

        def candidate_diversity_score(optional_ids):
            chosen = list(mandatory_questions) + [
                optional_question_by_id[question_id] for question_id in optional_ids
            ]
            types, difficulties, groups = {}, {}, {}
            for question in chosen:
                question_type = _enum_value(question.question_type)
                difficulty = _enum_value(question.difficulty)
                types[question_type] = types.get(question_type, 0) + 1
                difficulties[difficulty] = difficulties.get(difficulty, 0) + 1
                group = f"{difficulty}|{question_type}"
                groups[group] = groups.get(group, 0) + 1
            return (
                len(types), len(difficulties), len(groups),
                -max(types.values(), default=0),
                -max(difficulties.values(), default=0),
                -max(groups.values(), default=0),
            )

        def effective_mark_cents(question_id):
            question = optional_question_by_id[question_id]
            question_type = _enum_value(question.question_type)
            difficulty = _enum_value(question.difficulty)
            group_key = f"{difficulty}|{question_type}"
            individual = rules.get("question_marks") if isinstance(rules.get("question_marks"), dict) else {}
            grouped = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
            value = (
                individual.get(str(question_id), question.marks or 0)
                if individual else grouped.get(group_key, question.marks or 0)
            )
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"Maximum marks must be positive for question {question_id}.")
            cents = round(float(value) * 100)
            if not math.isclose(cents / 100, float(value), rel_tol=0, abs_tol=0.0001):
                raise ValueError("Question marks must have at most two decimal places.")
            return cents

        if remaining_group_counts is not None:
            grouped_optional_ids = {}
            for question_id in shuffled_optional_ids:
                details = optional_question_details[question_id]
                key = f"{_enum_value(details.get('difficulty'))}|{_enum_value(details.get('question_type'))}"
                grouped_optional_ids.setdefault(key, []).append(question_id)
            group_option_sets = []
            raw_capacity = 1
            for group_key, required_count in sorted(remaining_group_counts.items()):
                if required_count <= 0:
                    continue
                available_ids = grouped_optional_ids.get(group_key, [])
                if required_count > len(available_ids):
                    group_option_sets = []
                    raw_capacity = 0
                    break
                # Do not materialize a potentially enormous combinations
                # list during the interactive capacity estimate. Keep only a
                # bounded prefix for the heuristic; normal allocation remains
                # exhaustive when no capacity limit is present.
                capacity_option_limit = (
                    generation_context.get("capacity_search_candidate_limit")
                    if generation_context is not None else None
                )
                if isinstance(capacity_option_limit, int) and capacity_option_limit > 0:
                    options_for_group = list(islice(
                        combinations(available_ids, required_count),
                        capacity_option_limit,
                    ))
                else:
                    options_for_group = list(combinations(available_ids, required_count))
                raw_capacity *= math.comb(len(available_ids), required_count)
                group_option_sets.append(options_for_group)
            if not group_option_sets and remaining_count == 0:
                candidate_combinations = [()]
            elif not group_option_sets:
                candidate_combinations = []
            else:
                candidate_combinations = (
                    tuple(question_id for group_option in grouped_selection for question_id in group_option)
                    for grouped_selection in product(*group_option_sets)
                )
        else:
            raw_capacity = math.comb(len(shuffled_optional_ids), remaining_count)
            candidate_combinations = combinations(shuffled_optional_ids, remaining_count)

        # Search the full mathematical space when necessary. The first 100k
        # combinations provide a balancing window, not a hard capacity limit.
        scan_limit = int(raw_capacity) if raw_capacity is not None else 0
        # Capacity estimation is an interactive heuristic, not the actual
        # student-paper allocator. Bound its per-paper scan so large banks do
        # not force every candidate request to traverse millions of subsets.
        # The normal student allocation path has no capacity limit and remains
        # exhaustive, preserving its existing selection guarantees.
        capacity_scan_limit = (
            generation_context.get("capacity_search_candidate_limit")
            if generation_context is not None else None
        )
        if isinstance(capacity_scan_limit, int) and capacity_scan_limit > 0:
            scan_limit = min(scan_limit, capacity_scan_limit)
        valid_candidates_seen = 0
        scanned_candidates = 0
        best_score = None
        best_candidates = []
        preferred_total_marks = (
            generation_context.get("preferred_total_marks")
            if generation_context is not None and generation_context.get("preferred_total_marks") is not None
            else exam.total_marks
        )
        target_optional_marks = (
            round((float(preferred_total_marks) - mandatory_marks) * 100)
            if preferred_total_marks is not None else None
        )
        enforce_exact_marks = False  # Individual marks may be adjusted within configured bounds to reach Total Marks.
        preflight_candidate = build_candidate(0)
        preflight_candidate_is_unused = frozenset(preflight_candidate) not in used_papers
        maximum_allowed_overlap = 0.25  # Prefer zero overlap; relax only as needed, up to 25%.
        preflight_overlap_allowed = _paper_overlap_allowed(
            preflight_candidate,
            previous_paper_lists,
            maximum_allowed_overlap,
        )
        preflight_candidate_is_unused = preflight_candidate_is_unused and preflight_overlap_allowed
        preflight_optional_ids = [
            question_id for question_id in preflight_candidate
            if question_id not in mandatory_ids
        ]
        preflight_candidate_is_exact = (
            target_optional_marks is None
            or sum(effective_mark_cents(question_id) for question_id in preflight_optional_ids)
            == target_optional_marks
        )

        for optional_ids in candidate_combinations:
            scanned_candidates += 1
            if scanned_candidates > scan_limit:
                break
            optional_ids = list(optional_ids)
            candidate_optional_set = set(optional_ids)

            # Enforce the configured type/difficulty distribution for every
            # candidate, including independent type and difficulty margins.
            candidate_difficulties = {}
            candidate_types = {}
            for question_id in optional_ids:
                details = optional_question_details[question_id]
                difficulty = _enum_value(details.get("difficulty"))
                question_type = _enum_value(details.get("question_type"))
                candidate_difficulties[difficulty] = candidate_difficulties.get(difficulty, 0) + 1
                candidate_types[question_type] = candidate_types.get(question_type, 0) + 1
            if remaining_difficulty_counts is not None and any(
                candidate_difficulties.get(key, 0) != value
                for key, value in remaining_difficulty_counts.items()
            ):
                continue
            if remaining_type_counts is not None and any(
                candidate_types.get(key, 0) != value
                for key, value in remaining_type_counts.items()
            ):
                continue

            candidate_marks = sum(effective_mark_cents(question_id) for question_id in optional_ids)
            exact_marks_match = (
                target_optional_marks is None
                or candidate_marks == target_optional_marks
            )
            if enforce_exact_marks and not exact_marks_match:
                continue

            if target_optional_marks is not None and not exact_marks_match:
                # A non-exact question combination is eligible only when the
                # configured paper total can be reached within each question's
                # type/difficulty mark range. Mandatory marks remain fixed.
                mandatory_ranges_valid = True
                for mandatory_question in mandatory_questions:
                    minimum, maximum = get_fallback_question_mark_bounds(mandatory_question)
                    mandatory_value = (
                        individual_marks.get(str(mandatory_question.id))
                        if individual_marks else configured_marks.get(
                            f"{_enum_value(mandatory_question.difficulty)}|{_enum_value(mandatory_question.question_type)}",
                            mandatory_question.marks or 0,
                        )
                    )
                    if (
                        isinstance(mandatory_value, bool)
                        or not isinstance(mandatory_value, (int, float))
                        or not math.isfinite(mandatory_value)
                        or mandatory_value < minimum
                        or mandatory_value > maximum
                    ):
                        mandatory_ranges_valid = False
                        break
                optional_minimum = 0
                optional_maximum = 0
                for question_id in optional_ids:
                    question = optional_question_by_id[question_id]
                    minimum, maximum = get_fallback_question_mark_bounds(question)
                    optional_minimum += minimum * 100
                    optional_maximum += maximum * 100
                if (
                    not mandatory_ranges_valid
                    or target_optional_marks < optional_minimum
                    or target_optional_marks > optional_maximum
                ):
                    continue

            valid_candidates_seen += 1
            candidate = [question.id for question in mandatory_questions] + optional_ids
            if exam.randomize_questions is not False:
                random.Random(
                    f"{exam.id}-{student_id}-paper-order-{tuple(sorted(candidate))}"
                ).shuffle(candidate)

            candidate_key = frozenset(candidate)
            if candidate_key in used_papers:
                continue

            if previous_paper_lists:
                candidate_overlap = 0.0
                candidate_set = set(candidate)
                for previous_ids in previous_paper_lists:
                    previous_set = set(previous_ids or ())
                    if not previous_set:
                        continue
                    comparison_size = min(len(candidate_set), len(previous_set))
                    shared_count = len(candidate_set.intersection(previous_set))
                    pair_overlap = shared_count / comparison_size if comparison_size else 0.0
                    candidate_overlap = max(candidate_overlap, pair_overlap)
                if candidate_overlap > maximum_allowed_overlap + 1e-12:
                    continue
                overlap_step = int(math.ceil(max(0.0, candidate_overlap - 1e-10) / 0.05))
                minimum_dissimilarity = 1.0 - candidate_overlap
            else:
                overlap_step = 0
                minimum_dissimilarity = 1.0

            while len(position_counts) < len(candidate):
                position_counts.append({})
            position_collisions = sum(
                position_counts[index].get(question_id, 0)
                for index, question_id in enumerate(candidate)
            )

            if generation_context is not None:
                usage_counts = cache["usage_counts"]
                usage_histogram = cache["usage_histogram"]
            else:
                usage_counts = {question_id: 0 for question_id in optional_question_ids}
                for previous_paper in previous_paper_lists:
                    for question_id in set(previous_paper):
                        if question_id in usage_counts:
                            usage_counts[question_id] += 1
                usage_histogram = {}
                for usage_count in usage_counts.values():
                    usage_histogram[usage_count] = usage_histogram.get(usage_count, 0) + 1

            candidate_optional_ids = [question_id for question_id in candidate if question_id in usage_counts]
            projected_histogram = dict(usage_histogram)
            for question_id in candidate_optional_ids:
                previous_count = usage_counts[question_id]
                projected_histogram[previous_count] -= 1
                if projected_histogram[previous_count] == 0:
                    del projected_histogram[previous_count]
                projected_histogram[previous_count + 1] = projected_histogram.get(previous_count + 1, 0) + 1
            exposure_score = tuple(
                (count, projected_histogram[count])
                for count in sorted(projected_histogram, reverse=True)
            )

            diversity_score = candidate_diversity_score(optional_ids)
            score = (
                overlap_step,
                0 if exact_marks_match else 1,
                tuple(-value for value in diversity_score),
                -minimum_dissimilarity,
                position_collisions,
                exposure_score,
            )
            if best_score is None or score < best_score:
                best_score = score
                best_candidates = [candidate]
            elif score == best_score:
                if len(best_candidates) < 256:
                    best_candidates.append(candidate)
                elif tie_breaker.random() < 0.05:
                    best_candidates[tie_breaker.randrange(len(best_candidates))] = candidate

            # Scan the complete mathematical combination space. A fixed scan
            # cutoff silently under-reports the question bank's real capacity
            # and can prevent valid papers beyond the first 100,000 combinations
            # from ever entering the persistent pool.

        if best_candidates:
            selected_ids = best_candidates[tie_breaker.randrange(len(best_candidates))]
        elif preflight_candidate_is_unused and preflight_candidate_is_exact:
            selected_ids = preflight_candidate
        elif target_optional_marks is not None and valid_candidates_seen == 0:
            raise ValueError(
                f"The assigned question bank cannot create a paper with exactly "
                f"{question_count} questions and {float(preferred_total_marks):g} total marks. "
                "The available question combinations do not satisfy the configured maximum marks."
            )
        elif valid_candidates_seen == 0:
            raise ValueError(
                "The assigned questions cannot satisfy the configured question-type and difficulty distribution."
            )
        # Otherwise every mathematically valid question-ID combination was
        # already used by another student. The caller may then use the
        # explicitly permitted per-question marks fallback.

    if selected_ids is None:
        # Reusing individual questions across students is acceptable, but
        # assigning an identical complete question set is never allowed. If
        # every question is mandatory, there is no non-mandatory question that
        # can distinguish another student's randomized paper.
        if exam.randomize_questions is not False:
            raise ValueError(
                "The assigned question pool cannot create a different question paper for every student. "
                "Add more non-mandatory questions so students do not receive identical papers."
            )
        selected_ids = build_candidate(10000)

    # Question selection and question ordering are separate controls. Apply
    # the configured ordering to the selected set in both randomized and
    # common-paper examinations.
    ordering = str(rules.get("question_ordering") or "question_bank_order").strip().casefold().replace("-", "_").replace(" ", "_")
    supported_orderings = {
        "question_bank_order", "question_bank_order_random",
        "type_wise_order", "type_wise_order_random",
        "level_wise_order", "level_wise_order_random",
        "type_first_then_level", "type_first_then_level_random",
        "level_first_then_type", "level_first_then_type_random",
        "fully_random_order", "manual_order",
    }
    if ordering not in supported_orderings:
        raise ValueError("Choose a supported question ordering method.")

    bank_order = {question_id: index for index, question_id in enumerate(question_ids)}
    question_source_ids = {
        question.id: (question.source_question_id or question.id)
        for question in questions
    }
    source_ids = list(set(question_source_ids.values()))
    bank_rows = db.query(
        QuestionCollectionItem.question_id,
        QuestionCollectionItem.collection_id,
    ).filter(
        QuestionCollectionItem.question_id.in_(source_ids or [-1])
    ).order_by(
        QuestionCollectionItem.collection_id.asc(),
    ).all()
    bank_by_source = {}
    for source_id, collection_id in bank_rows:
        bank_by_source.setdefault(source_id, collection_id)
    bank_by_question = {
        question_id: bank_by_source.get(source_id, 0)
        for question_id, source_id in question_source_ids.items()
    }

    type_rank = {
        "MCQ": 0, "multi_select": 1, "short_answer": 2,
        "long_answer": 3, "image_upload": 4,
    }
    level_rank = {"easy": 0, "medium": 1, "hard": 2}
    ordering_student_key = (
        "common-paper"
        if exam.randomize_questions is False
        else str(student_id)
    )
    rng = random.Random(f"{exam.id}:{ordering_student_key}:question-order:{ordering}")

    def randomize_groups(groups):
        ordered = []
        for group_key in sorted(groups):
            group_values = list(groups[group_key])
            rng.shuffle(group_values)
            ordered.extend(group_values)
        return ordered

    if ordering == "manual_order":
        manual_order = rules.get("manual_question_order")
        if not isinstance(manual_order, dict):
            raise ValueError("Manual question ordering requires a serial number for every question.")
        serials = []
        for question_id in selected_ids:
            serial = manual_order.get(str(question_id), manual_order.get(question_id))
            if isinstance(serial, bool) or not isinstance(serial, int) or serial < 1:
                raise ValueError(f"Assign a positive manual serial number to question {question_id}.")
            serials.append((serial, question_id))
        if len({serial for serial, _ in serials}) != len(serials):
            raise ValueError("Manual question serial numbers must be unique.")
        selected_ids = [question_id for _, question_id in sorted(serials)]
    elif ordering == "fully_random_order":
        rng.shuffle(selected_ids)
    elif ordering == "question_bank_order":
        selected_ids.sort(key=lambda question_id: (bank_by_question.get(question_id, 0), bank_order[question_id]))
    elif ordering == "question_bank_order_random":
        grouped = {}
        for question_id in selected_ids:
            grouped.setdefault(bank_by_question.get(question_id, 0), []).append(question_id)
        selected_ids = randomize_groups(grouped)
    elif ordering.startswith("type_wise"):
        grouped = {}
        for question_id in selected_ids:
            question_type = str(question_details[question_id]["question_type"])
            grouped.setdefault((type_rank.get(question_type, 99), question_type), []).append(question_id)
        if ordering.endswith("_random"):
            selected_ids = randomize_groups(grouped)
        else:
            selected_ids = [question_id for key in sorted(grouped) for question_id in sorted(grouped[key], key=lambda qid: bank_order[qid])]
    elif ordering.startswith("level_wise"):
        grouped = {}
        for question_id in selected_ids:
            level = str(question_details[question_id]["difficulty"]).casefold()
            grouped.setdefault((level_rank.get(level, 99), level), []).append(question_id)
        if ordering.endswith("_random"):
            selected_ids = randomize_groups(grouped)
        else:
            selected_ids = [question_id for key in sorted(grouped) for question_id in sorted(grouped[key], key=lambda qid: bank_order[qid])]
    elif ordering.startswith("type_first_then_level"):
        grouped = {}
        for question_id in selected_ids:
            q_type = str(question_details[question_id]["question_type"])
            level = str(question_details[question_id]["difficulty"]).casefold()
            grouped.setdefault((type_rank.get(q_type, 99), q_type, level_rank.get(level, 99), level), []).append(question_id)
        if ordering.endswith("_random"):
            selected_ids = randomize_groups(grouped)
        else:
            selected_ids = [question_id for key in sorted(grouped) for question_id in sorted(grouped[key], key=lambda qid: bank_order[qid])]
    elif ordering.startswith("level_first_then_type"):
        grouped = {}
        for question_id in selected_ids:
            q_type = str(question_details[question_id]["question_type"])
            level = str(question_details[question_id]["difficulty"]).casefold()
            grouped.setdefault((level_rank.get(level, 99), level, type_rank.get(q_type, 99), q_type), []).append(question_id)
        if ordering.endswith("_random"):
            selected_ids = randomize_groups(grouped)
        else:
            selected_ids = [question_id for key in sorted(grouped) for question_id in sorted(grouped[key], key=lambda qid: bank_order[qid])]

    # If question-group timers are enabled, every question in the generated
    # paper must have a timer. Reject an incomplete timer configuration before
    # assigning or starting a student paper, rather than failing at exam entry.
    question_time_limits = rules.get("question_time_limits") or {}
    if question_time_limits:
        missing_timer_groups = set()
        for question_id in selected_ids:
            details = question_details[question_id]
            group_key = f"{_enum_value(details.get('difficulty'))}|{_enum_value(details.get('question_type'))}"
            seconds = question_time_limits.get(group_key)
            if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 1 or seconds > 7200:
                missing_timer_groups.add(group_key)
        if missing_timer_groups:
            raise ValueError(
                "Configure a valid question-group time limit for every question in the selected paper: "
                + ", ".join(sorted(missing_timer_groups))
                + "."
            )

    # When both timer modes are enabled, the individual limits for the
    # generated paper must fit inside its overall examination duration.
    if exam.duration_minutes is not None:
        assignment_timers = (
            generation_context["assignment_timers"]
            if generation_context is not None
            else dict(
                db.query(
                    ExamQuestion.question_id,
                    ExamQuestion.question_time_limit_seconds,
                ).filter(
                    ExamQuestion.exam_id == exam.id,
                    ExamQuestion.question_id.in_(selected_ids),
                ).all()
            )
        )
        total_question_time_seconds = 0
        for question_id in selected_ids:
            details = question_details[question_id]
            group_key = f"{_enum_value(details.get('difficulty'))}|{_enum_value(details.get('question_type'))}"
            seconds = assignment_timers.get(question_id)
            if seconds is None:
                seconds = question_time_limits.get(group_key)
            if seconds is not None:
                if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 1 or seconds > 7200:
                    raise ValueError(f"Invalid individual time limit for question group {group_key}.")
                total_question_time_seconds += seconds

        overall_duration_seconds = exam.duration_minutes * 60
        if total_question_time_seconds > overall_duration_seconds:
            raise ValueError(
                f"The total individual question time ({total_question_time_seconds} seconds) "
                f"exceeds the overall examination duration ({overall_duration_seconds} seconds). "
                "Increase the overall duration or reduce the question time limits."
            )

    marks_by_group = rules.get("marks_by_group")
    if marks_by_group is not None:
        for question_id in selected_ids:
            details = question_details[question_id]
            group_key = f"{_enum_value(details.get('difficulty'))}|{_enum_value(details.get('question_type'))}"
            value = marks_by_group.get(group_key) if isinstance(marks_by_group, dict) else None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"Maximum marks must be configured in Examination Settings for {group_key}.")

    if len(selected_ids) != question_count:
        raise ValueError(
            "Generated question count does not match the examination configuration."
        )

    if generation_context is not None and record_selection:
        record_generation_selection(generation_context, selected_ids)

    return selected_ids


def prepare_session_question_generation_context(exam: Exam, db: Session) -> dict:
    """Load shared exam question data once for a batch of student paper allocations."""
    db.query(Exam.id).filter(Exam.id == exam.id).with_for_update().first()
    questions = _get_selection_question_pool(exam, _get_assigned_questions(exam, db))
    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    mandatory_feature_enabled = bool(rules.get("mandatory_questions_enabled")) and bool(exam.randomize_questions)
    mandatory_ids = set()
    if mandatory_feature_enabled:
        mandatory_ids = {
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.exam_id == exam.id,
                ExamQuestion.is_mandatory.is_(True),
            ).all()
        }
    previous_selections = [
        row[0] for row in db.query(ExamSession.selected_question_ids).filter(
            ExamSession.exam_id == exam.id,
            ExamSession.selected_question_ids.isnot(None),
        ).all()
    ]
    assignment_timers = {}
    if exam.duration_minutes is not None:
        assignment_timers = dict(
            db.query(
                ExamQuestion.question_id,
                ExamQuestion.question_time_limit_seconds,
            ).filter(
                ExamQuestion.exam_id == exam.id
            ).all()
        )
    return {
        "questions": questions,
        "mandatory_ids": mandatory_ids,
        "previous_selections": previous_selections,
        "assignment_timers": assignment_timers,
    }


# ==========================================
# GET OR CREATE SAVED SESSION QUESTION IDS
# ==========================================

def get_or_create_session_question_ids(
    session: ExamSession,
    exam: Exam,
    db: Session,
):
    """
    Return the saved question selection for a session.

    If no selection exists, generate it once and save it.

    Reconnecting to an existing session must never generate
    a different question paper.
    """

    if session.exam_id != exam.id:
        raise ValueError(
            "The examination does not match the session."
        )

    if session.student_id <= 0:
        raise ValueError(
            "Invalid student ID in examination session."
        )

    try:
        assigned_questions = _get_assigned_questions(
            exam,
            db,
        )

        selection_pool = _get_selection_question_pool(
            exam,
            assigned_questions,
        )

        selection_pool_ids = {
            question.id
            for question in selection_pool
        }

        expected_count = _get_question_count(
            exam,
            len(selection_pool_ids),
        )

        saved_ids = session.selected_question_ids

        # Reuse an existing selection.
        if saved_ids is not None:

            if not isinstance(saved_ids, list):
                raise ValueError(
                    "Saved session question selection is invalid."
                )

            if any(
                isinstance(question_id, bool)
                or not isinstance(question_id, int)
                for question_id in saved_ids
            ):
                raise ValueError(
                    "Saved question IDs must be integers."
                )

            if len(saved_ids) != len(set(saved_ids)):
                raise ValueError(
                    "Saved session contains duplicate question IDs."
                )

            allowed_counts = {expected_count}
            if exam.randomize_questions is not False:
                allowed_counts.update(
                    count for count in (expected_count - 1, expected_count + 1)
                    if count > 0
                )
            if len(saved_ids) not in allowed_counts:
                raise ValueError(
                    "Saved question selection does not match "
                    "the permitted examination question-count range."
                )

            if not set(saved_ids).issubset(selection_pool_ids):
                raise ValueError(
                    "Saved session contains questions outside the "
                    "configured examination selection."
                )

            return saved_ids

        # Generate a selection only when no saved selection exists.
        selected_ids = generate_session_question_ids(
            exam=exam,
            student_id=session.student_id,
            db=db,
        )

        allowed_counts = {expected_count}
        if exam.randomize_questions is not False:
            allowed_counts.update(
                count for count in (expected_count - 1, expected_count + 1)
                if count > 0
            )
        if len(selected_ids) not in allowed_counts:
            raise ValueError(
                "Generated question selection has an invalid count."
            )

        # Save the selection for future reconnects.
        session.selected_question_ids = selected_ids

        db.commit()
        db.refresh(session)

        return session.selected_question_ids

    except (ValueError, TypeError):
        db.rollback()
        raise

    except SQLAlchemyError:
        db.rollback()
        raise
