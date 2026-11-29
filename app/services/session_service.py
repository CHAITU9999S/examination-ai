import math


from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from app.models import (
    Exam,
    ExamQuestion,
    ExamSession,
    QuestionBank,
)
from app.services.paper_generator import generate_paper


# ==========================================
# HELPER FUNCTIONS
# ==========================================

def _enum_value(value):
    """Convert an enum value to its underlying string."""

    return getattr(value, "value", value)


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

def _generate_exact_marks_selection(
    questions,
    number_of_questions,
    total_marks,
    seed,
    group_counts=None,
    marks_by_group=None,
    randomize=True,
):
    """Select an exact-size paper whose effective question marks equal Total Marks."""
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
        value = configured_marks.get(group_key, question.marks or 0)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"Maximum marks must be positive for question group {group_key}.")
        cents = round(float(value) * 100)
        if not math.isclose(cents / 100, float(value), abs_tol=0.0001):
            raise ValueError("Question marks must have at most two decimal places.")
        return cents

    if group_counts:
        if sum(group_counts.values()) != number_of_questions:
            raise ValueError("Configured type/difficulty counts must equal the requested question count.")
        available_by_group = {}
        for question in questions:
            key = f"{_enum_value(question.difficulty)}|{_enum_value(question.question_type)}"
            available_by_group.setdefault(key, []).append(question)

        selected = []
        configured_total = 0
        for group_key, required_count in group_counts.items():
            if required_count <= 0:
                continue
            available = list(available_by_group.get(group_key, []))
            if required_count > len(available):
                raise ValueError(f"Not enough questions in the configured group: {group_key}.")
            group_marks = {effective_marks(question) for question in available}
            if len(group_marks) != 1:
                raise ValueError(f"Maximum marks must be equal within the {group_key} question group.")
            configured_total += next(iter(group_marks)) * required_count
            if randomize:
                rng.shuffle(available)
            selected.extend(available[:required_count])

        if configured_total != target_cents:
            raise ValueError(
                f"The selected question groups total {configured_total / 100:g} marks, "
                f"not the configured Total Marks of {target_cents / 100:g}."
            )
        selected_ids = [question.id for question in selected]
        if randomize:
            rng.shuffle(selected_ids)
        return selected_ids

    ordered_questions = list(questions)
    if randomize:
        rng.shuffle(ordered_questions)

    type_names = sorted({_enum_value(question.question_type) for question in ordered_questions})
    type_bits = {name: 1 << index for index, name in enumerate(type_names)}
    states = {(0, 0, 0): ()}

    for question in ordered_questions:
        marks_cents = effective_marks(question)
        bit = type_bits[_enum_value(question.question_type)]
        for (count, amount, type_mask), selected_ids in list(states.items()):
            if count >= number_of_questions or amount + marks_cents > target_cents:
                continue
            key = (count + 1, amount + marks_cents, type_mask | bit)
            if key not in states:
                states[key] = selected_ids + (question.id,)

    candidates = [
        (mask, ids)
        for (count, amount, mask), ids in states.items()
        if count == number_of_questions and amount == target_cents
    ]
    if not candidates:
        raise ValueError(
            f"The assigned question bank cannot create a paper with exactly "
            f"{number_of_questions} questions and {target_cents / 100:g} total marks. "
            "Add eligible questions or adjust Total Questions/Total Marks."
        )

    best_type_count = max(mask.bit_count() for mask, _ in candidates)
    if number_of_questions > 1 and len(type_names) > 1 and best_type_count < 2:
        raise ValueError(
            "The requested Total Questions and Total Marks cannot produce a paper "
            "containing more than one question type, although multiple eligible "
            "question types are available. Adjust the question count, total marks, "
            "or eligible question bank."
        )
    diverse_candidates = [ids for mask, ids in candidates if mask.bit_count() == best_type_count]
    return list(rng.choice(diverse_candidates))

# ==========================================
# GENERATE SESSION QUESTION IDS
# ==========================================

def generate_session_question_ids(
    exam: Exam,
    student_id: int,
    db: Session,
):
    """
    Generate a deterministic question paper for one student.

    The same student and examination receive the same selection
    when the same available questions and configuration are used.
    """

    if not isinstance(student_id, int) or isinstance(student_id, bool):
        raise ValueError("Student ID must be a valid integer.")

    if student_id <= 0:
        raise ValueError("Student ID must be positive.")

    questions = _get_assigned_questions(
        exam,
        db,
    )

    # Enforce one maximum-mark value for each type/difficulty group
    # at paper-generation time, not only in the creator interface.
    marks_by_group = {}
    for question in questions:
        group = (
            _enum_value(question.question_type),
            _enum_value(question.difficulty),
        )
        marks = float(question.marks or 0)
        if not (isinstance(exam.selection_rules, dict) and exam.selection_rules.get("marks_by_group") is not None) and group in marks_by_group and not math.isclose(
            marks_by_group[group], marks, rel_tol=0, abs_tol=0.0001
        ):
            raise ValueError(
                "Maximum marks must be equal within each question type and difficulty group."
            )
        marks_by_group[group] = marks

    rules = exam.selection_rules or {}

    if not isinstance(rules, dict):
        raise ValueError(
            "Examination selection rules must be a dictionary."
        )

    configured_groups = rules.get("group_counts")
    if configured_groups and exam.total_marks is not None:
        missing_groups = [
            group for group, count in configured_groups.items()
            if count > 0 and (
                group.split("|", 1)[1],
                group.split("|", 1)[0],
            ) not in marks_by_group
        ]
        if missing_groups:
            raise ValueError(
                "The assigned question bank does not contain every configured question group."
            )
        configured_maximum = sum(
            marks_by_group[(group.split("|", 1)[1], group.split("|", 1)[0])] * count
            for group, count in configured_groups.items()
        )
        if not math.isclose(
            configured_maximum,
            float(exam.total_marks),
            rel_tol=0,
            abs_tol=0.0001,
        ):
            raise ValueError(
                f"Total Marks ({exam.total_marks:g}) does not match the configured question-group marks ({configured_maximum:g})."
            )

    questions = _get_selection_question_pool(
        exam,
        questions,
    )

    question_count = _get_question_count(
        exam,
        len(questions),
    )

    question_ids = [
        question.id
        for question in questions
    ]

    question_details = {
        question.id: {
            "difficulty": _enum_value(question.difficulty),
            "question_type": _enum_value(question.question_type),
        }
        for question in questions
    }

    difficulty_counts = rules.get("difficulty_counts")
    question_type_counts = rules.get("question_type_counts")

    # Give each student a different question set whenever the pool allows it.
    # When question-order randomization is disabled, retain the exam's configured
    # order within each student's unique selection.
    previous_selections = db.query(
        ExamSession.selected_question_ids,
    ).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.selected_question_ids.isnot(None),
    ).all()

    used_papers = {
        frozenset(selection[0])
        for selection in previous_selections
        if isinstance(selection[0], list)
        and len(selection[0]) == question_count
    }

    # With no explicit type/difficulty counts, select the configured total
    # from the complete eligible question pool. Do not invent a balanced
    # distribution: the creator did not request one.
    group_counts = rules.get("group_counts")

    total_combinations = math.comb(len(question_ids), question_count)
    if group_counts:
        available_by_group = {}
        for question_id in question_ids:
            details = question_details.get(question_id) or {}
            difficulty = _enum_value(details.get("difficulty"))
            question_type = _enum_value(details.get("question_type"))
            key = f"{difficulty}|{question_type}"
            available_by_group[key] = available_by_group.get(key, 0) + 1
        total_combinations = 1
        for group, required in group_counts.items():
            available = available_by_group.get(group, 0)
            if required > available:
                total_combinations = 0
                break
            total_combinations *= math.comb(available, required)

    def build_candidate(seed_salt):
        if exam.total_marks is not None:
            return _generate_exact_marks_selection(
                questions=questions,
                number_of_questions=question_count,
                total_marks=exam.total_marks,
                seed=f"{exam.id}-{student_id}-{seed_salt}",
                group_counts=group_counts,
                marks_by_group=rules.get("marks_by_group"),
                randomize=exam.randomize_questions is not False,
            )
        return generate_paper(
            question_ids=question_ids,
            student_id=student_id,
            exam_id=exam.id,
            number_of_questions=question_count,
            question_details=question_details,
            difficulty_counts=difficulty_counts,
            question_type_counts=question_type_counts,
            group_counts=group_counts,
            randomize=exam.randomize_questions is not False,
            seed_salt=seed_salt,
        )

    selected_ids = None
    # Try many deterministic seeds to find an unused valid paper.
    seed_range = (
        range(1)
        if exam.randomize_questions is False
        else range(10000) if total_combinations > len(used_papers) else range(0)
    )
    for seed_salt in seed_range:
        candidate = build_candidate(seed_salt)
        if frozenset(candidate) not in used_papers:
            selected_ids = candidate
            break

    if selected_ids is None:
        # All valid combinations have been used (or the deterministic search
        # could not find another). Do not block an otherwise eligible student.
        selected_ids = build_candidate(10000)

    if exam.randomize_questions is False:
        question_order = {question_id: index for index, question_id in enumerate(question_ids)}
        selected_ids.sort(key=lambda question_id: question_order[question_id])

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
        assignment_timers = dict(
            db.query(
                ExamQuestion.question_id,
                ExamQuestion.question_time_limit_seconds,
            ).filter(
                ExamQuestion.exam_id == exam.id,
                ExamQuestion.question_id.in_(selected_ids),
            ).all()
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

    return selected_ids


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

            if len(saved_ids) != expected_count:
                raise ValueError(
                    "Saved question selection does not match "
                    "the examination question count."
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

        if len(selected_ids) != expected_count:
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
