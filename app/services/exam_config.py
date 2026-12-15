
import math
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

INDIA_TIME_ZONE = ZoneInfo("Asia/Kolkata")


# -----------------------------------------
# VALID CONFIGURATION VALUES
# -----------------------------------------

VALID_DIFFICULTIES = {
    "easy",
    "medium",
    "hard"
}

VALID_QUESTION_TYPES = {
    "MCQ",
    "multi_select",
    "short_answer",
    "long_answer",
    "image_upload"
}


# -----------------------------------------
# DATETIME NORMALIZATION
# -----------------------------------------

def normalize_to_naive_utc(value):
    """
    Normalize a datetime already stored or represented as UTC.

    Database DateTime columns use naive UTC values. Treating those values as
    IST would shift deadlines by 5 hours 30 minutes and expire active sessions.
    """

    if value is None:
        return None

    if not isinstance(value, datetime):
        raise ValueError("Schedule values must be valid datetimes")

    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)

    return value.astimezone(timezone.utc).replace(tzinfo=None)


def normalize_schedule_input_to_naive_utc(value):
    """
    Convert an API schedule input to naive UTC for database storage.

    Explicit offsets are preserved. Timezone-naive schedule inputs are
    interpreted as India Standard Time (Asia/Kolkata).
    """

    if value is None:
        return None

    if not isinstance(value, datetime):
        raise ValueError("Schedule values must be valid datetimes")

    if value.tzinfo is None:
        value = value.replace(tzinfo=INDIA_TIME_ZONE)

    return value.astimezone(timezone.utc).replace(tzinfo=None)


# -----------------------------------------
# DISTRIBUTION VALIDATION
# -----------------------------------------

def validate_distribution(
    distribution,
    allowed_values,
    total_questions,
    field_name
):
    """Validate question difficulty or type distributions."""

    if not isinstance(distribution, dict) or not distribution:
        raise ValueError(
            f"{field_name} must be a non-empty dictionary"
        )

    if (
        isinstance(total_questions, bool)
        or not isinstance(total_questions, int)
        or total_questions <= 0
    ):
        raise ValueError(
            "Total questions must be a positive integer "
            "when using distributions"
        )

    for key, count in distribution.items():

        if key not in allowed_values:
            raise ValueError(
                f"Invalid {field_name} value: {key}"
            )

        if (
            isinstance(count, bool)
            or not isinstance(count, int)
        ):
            raise ValueError(
                f"Counts in {field_name} must be integers"
            )

        if count < 0:
            raise ValueError(
                f"Counts in {field_name} cannot be negative"
            )

    if sum(distribution.values()) != total_questions:
        raise ValueError(
            f"{field_name} counts must equal total_questions"
        )


# -----------------------------------------
# EXAM CONFIGURATION VALIDATION
# -----------------------------------------

def validate_exam_config(
    duration_minutes,
    start_time=None,
    end_time=None,
    selection_rules=None,
    total_questions=0,
    gaze_tracking_sensitivity=None,
    max_tab_switch_warnings=None
):
    """
    Validate exam duration, schedule, question selection
    rules and proctoring configuration.
    """

    # -------------------------------------
    # EXAM DURATION
    # -------------------------------------

    if duration_minutes is not None and (
        isinstance(duration_minutes, bool)
        or not isinstance(duration_minutes, int)
        or duration_minutes <= 0
    ):
        raise ValueError("Duration must be a positive integer when provided")

    question_time_limits = (
        selection_rules.get("question_time_limits", {})
        if isinstance(selection_rules, dict) else {}
    )
    if duration_minutes is None and not question_time_limits:
        raise ValueError(
            "Configure an overall examination duration or at least one question-group time limit."
        )

    # -------------------------------------
    # EXAM SCHEDULE
    # -------------------------------------

    normalized_start = normalize_schedule_input_to_naive_utc(start_time)
    normalized_end = normalize_schedule_input_to_naive_utc(end_time)

    if (normalized_start is None) != (normalized_end is None):
        raise ValueError("Set both examination start and end times, or leave both empty.")

    if normalized_start and normalized_end:
        if normalized_end <= normalized_start:
            raise ValueError(
                "End time must be after start time"
            )

    now = datetime.now(timezone.utc).replace(
        tzinfo=None
    )

    minimum_schedule_time = now + timedelta(seconds=1)
    if normalized_start and normalized_start < minimum_schedule_time:
        raise ValueError(
            "Start time must be at least one second in the future."
        )

    if normalized_end and normalized_end < minimum_schedule_time:
        raise ValueError(
            "End time must be at least one second in the future."
        )

    # -------------------------------------
    # TOTAL QUESTION COUNT
    # -------------------------------------

    if total_questions is not None and (
        isinstance(total_questions, bool)
        or not isinstance(total_questions, int)
        or total_questions < 0
    ):
        raise ValueError("Total questions must be a non-negative integer when provided")

    # -------------------------------------
    # QUESTION SELECTION RULES
    # -------------------------------------

    if selection_rules is not None:

        if not isinstance(selection_rules, dict):
            raise ValueError(
                "Selection rules must be a dictionary"
            )

        allowed_keys = {
            "difficulty",
            "difficulty_counts",
            "question_type_counts",
            "group_counts",
            "question_time_limits",
            "marks_by_group",
            "marks_mode",
            "question_marks",
            "negative_marks_by_question",
            "mandatory_questions_enabled",
            "mandatory_question_count",
            # Supported legacy fields retained by older examination forms.
            "difficulty_distribution",
            "instructions",
            "exam_instructions",
            "mandatory_question_type",
            "mandatory_question_difficulty",
            "mandatory_question_marks",
            # Source-library metadata persisted by PDF and bank selection flows.
            "question_source_mode",
            "pdf_source_ids",
        }

        unknown_keys = sorted(set(selection_rules) - allowed_keys)
        if unknown_keys:
            raise ValueError(
                "Unknown selection rule(s): " + ", ".join(unknown_keys)
            )

        # These source-selection fields are persisted by the PDF and shared
        # question-bank workflows. They are metadata, not paper-selection
        # constraints, but must be accepted whenever the exam is saved.
        source_mode = selection_rules.get("question_source_mode")
        if source_mode is not None and source_mode not in {"pdf", "bank", "both"}:
            raise ValueError("question_source_mode must be pdf, bank or both.")

        pdf_source_ids = selection_rules.get("pdf_source_ids")
        if pdf_source_ids is not None:
            if not isinstance(pdf_source_ids, list) or any(
                isinstance(value, bool)
                or not isinstance(value, int)
                or value <= 0
                for value in pdf_source_ids
            ):
                raise ValueError("pdf_source_ids must be a list of positive integer identifiers.")
            if len(pdf_source_ids) != len(set(pdf_source_ids)):
                raise ValueError("pdf_source_ids cannot contain duplicate identifiers.")

        for instruction_key in ("instructions", "exam_instructions"):
            instruction_value = selection_rules.get(instruction_key)
            if instruction_value is not None and not (
                isinstance(instruction_value, str)
                or (
                    isinstance(instruction_value, list)
                    and all(isinstance(item, str) for item in instruction_value)
                )
            ):
                raise ValueError(f"{instruction_key} must be text or a list of text values.")

        if "difficulty_distribution" in selection_rules:
            validate_distribution(
                selection_rules["difficulty_distribution"],
                VALID_DIFFICULTIES,
                total_questions,
                "difficulty_distribution",
            )

        if "mandatory_questions_enabled" in selection_rules and not isinstance(selection_rules["mandatory_questions_enabled"], bool):
            raise ValueError("mandatory_questions_enabled must be true or false.")
        mandatory_question_count = selection_rules.get("mandatory_question_count", 0)
        if (
            isinstance(mandatory_question_count, bool)
            or not isinstance(mandatory_question_count, int)
            or mandatory_question_count < 0
            or (total_questions is not None and mandatory_question_count > total_questions)
        ):
            raise ValueError("mandatory_question_count must be a whole number between zero and the total number of examination questions.")
        if mandatory_question_count > 0 and not selection_rules.get("mandatory_questions_enabled", False):
            raise ValueError("Enable mandatory question selection when a mandatory question count is configured.")

        marks_mode = selection_rules.get("marks_mode")
        if marks_mode is not None and marks_mode not in {
            "total",
            "question_groups",
            "question_bank",
        }:
            raise ValueError(
                "Invalid marks_mode. Use total, question_groups or question_bank."
            )

        has_difficulty_counts = (
            "difficulty_counts" in selection_rules
        )

        has_type_counts = (
            "question_type_counts" in selection_rules
        )
        has_group_counts = "group_counts" in selection_rules

        if has_group_counts:
            if has_difficulty_counts or has_type_counts or "difficulty" in selection_rules:
                raise ValueError(
                    "Use group_counts alone for exact type-by-difficulty selection."
                )
            group_counts = selection_rules["group_counts"]
            if not isinstance(group_counts, dict) or not group_counts:
                raise ValueError("group_counts must be a non-empty dictionary.")
            allowed_groups = {
                f"{difficulty}|{question_type}"
                for difficulty in VALID_DIFFICULTIES
                for question_type in VALID_QUESTION_TYPES
            }
            for group, count in group_counts.items():
                if group not in allowed_groups:
                    raise ValueError(f"Invalid question type/difficulty group: {group}")
                if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                    raise ValueError("group_counts values must be non-negative integers.")
            configured_total = sum(group_counts.values())
            if configured_total <= 0:
                raise ValueError("group_counts must configure at least one question.")
            if total_questions is not None and configured_total != total_questions:
                raise ValueError("group_counts must add up to total_questions.")
            total_questions = configured_total

        for map_name, minimum in (
            ("question_marks", 0.01),
            ("negative_marks_by_question", 0),
        ):
            configured_values = selection_rules.get(map_name)
            if configured_values is not None:
                if not isinstance(configured_values, dict):
                    raise ValueError(f"{map_name} must be a dictionary.")
                for question_id, value in configured_values.items():
                    if (
                        not str(question_id).isdigit()
                        or isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                        or value < minimum
                    ):
                        raise ValueError(f"{map_name} contains an invalid value.")

        marks_by_group = selection_rules.get("marks_by_group")
        if marks_by_group is not None:
            allowed_groups = {
                f"{difficulty}|{question_type}"
                for difficulty in VALID_DIFFICULTIES
                for question_type in VALID_QUESTION_TYPES
            }
            if not isinstance(marks_by_group, dict) or not marks_by_group:
                raise ValueError("marks_by_group must be a non-empty dictionary.")
            for group, marks in marks_by_group.items():
                if group not in allowed_groups:
                    raise ValueError(f"Invalid maximum-marks question group: {group}")
                if (
                    isinstance(marks, bool)
                    or not isinstance(marks, (int, float))
                    or not math.isfinite(marks)
                    or marks <= 0
                ):
                    raise ValueError("Maximum marks for each question group must be a positive finite number.")

        question_time_limits = selection_rules.get("question_time_limits", {})
        if question_time_limits:
            if not isinstance(question_time_limits, dict):
                raise ValueError("question_time_limits must be a dictionary.")
            allowed_groups = {
                f"{difficulty}|{question_type}"
                for difficulty in VALID_DIFFICULTIES
                for question_type in VALID_QUESTION_TYPES
            }
            for group, seconds in question_time_limits.items():
                if group not in allowed_groups:
                    raise ValueError(f"Invalid question timer group: {group}")
                if (
                    isinstance(seconds, bool)
                    or not isinstance(seconds, int)
                    or seconds < 1
                    or seconds > 7200
                ):
                    raise ValueError("Question-group time limits must be whole seconds between 1 and 7200.")

        if duration_minutes is None and not question_time_limits:
            raise ValueError("At least one examination timer must be configured.")

        # Both distributions must be configured together.
        if has_difficulty_counts != has_type_counts:
            raise ValueError(
                "Both difficulty_counts and "
                "question_type_counts are required"
            )

        # Single difficulty selection.
        if "difficulty" in selection_rules:

            difficulty = selection_rules["difficulty"]

            if difficulty not in VALID_DIFFICULTIES:
                raise ValueError(
                    "Invalid difficulty. Use easy, medium or hard."
                )

            if has_difficulty_counts:
                raise ValueError(
                    "Use either difficulty or distribution rules, "
                    "not both"
                )

        # Distribution-based selection.
        if has_difficulty_counts:

            validate_distribution(
                selection_rules["difficulty_counts"],
                VALID_DIFFICULTIES,
                total_questions,
                "difficulty_counts"
            )

            validate_distribution(
                selection_rules["question_type_counts"],
                VALID_QUESTION_TYPES,
                total_questions,
                "question_type_counts"
            )

    # -------------------------------------
    # PROCTORING SENSITIVITY
    # -------------------------------------

    if gaze_tracking_sensitivity is not None:

        if (
            isinstance(gaze_tracking_sensitivity, bool)
            or not isinstance(
                gaze_tracking_sensitivity,
                (int, float)
            )
            or not math.isfinite(gaze_tracking_sensitivity)
            or not 0 <= gaze_tracking_sensitivity <= 1
        ):
            raise ValueError(
                "Gaze tracking sensitivity must be between 0 and 1"
            )

    # -------------------------------------
    # MAXIMUM TAB-SWITCH WARNINGS
    # -------------------------------------

    if max_tab_switch_warnings is not None:

        if (
            isinstance(max_tab_switch_warnings, bool)
            or not isinstance(max_tab_switch_warnings, int)
            or max_tab_switch_warnings < 0
        ):
            raise ValueError(
                "Maximum tab-switch warnings must be "
                "a non-negative integer"
            )

    return True
    
