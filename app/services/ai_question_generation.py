"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os

from app.services.ai_provider import create_ai_client, get_ai_api_key, get_ai_model


AI_QUESTION_MARKS = {
    "MCQ": {"easy": 1, "medium": 2, "hard": 3},
    "multi_select": {"easy": 2, "medium": 3, "hard": 4},
    "short_answer": {"easy": 2, "medium": 3, "hard": 5},
    "long_answer": {"easy": 4, "medium": 6, "hard": 10},
    "image_upload": {"easy": 3, "medium": 5, "hard": 8},
}


def _summarize_all_source_text(client, model: str, source_text: str) -> str:
    """Summarize long material in chunks so every selected PDF contributes."""
    if len(source_text) <= 100000:
        return source_text

    # Smaller source windows preserve more detail from dense, multi-chapter PDFs.
    chunks = [source_text[index:index + 30000] for index in range(0, len(source_text), 30000)]
    summaries = []
    for index, chunk in enumerate(chunks, start=1):
        response = client.chat.completions.create(
            model=model,
            temperature=0.1,
            max_tokens=2500,
            messages=[
                {"role": "system", "content": "Create comprehensive exam-ready source notes. Preserve distinct definitions, formulas, named concepts, examples, dates, procedures, exceptions, comparisons, and factual distinctions. Retain page and section labels; do not omit details merely because they seem minor. Do not add facts."},
                {"role": "user", "content": f"Summarize document section {index} faithfully:\n{chunk}"},
            ],
        )
        summaries.append(response.choices[0].message.content or "")
    combined = "\n\n".join(summaries)
    while len(combined) > 100000:
        smaller = []
        for index in range(0, len(combined), 30000):
            response = client.chat.completions.create(
                model=model,
                temperature=0.1,
                max_tokens=4000,
                messages=[
                    {"role": "system", "content": "Compress these factual source summaries while preserving all distinct examinable information. Do not add facts."},
                    {"role": "user", "content": combined[index:index + 50000]},
                ],
            )
            smaller.append(response.choices[0].message.content or "")
        combined = "\n\n".join(smaller)
    return combined


def generate_exam_questions_from_text(exam, source_text: str, mandatory_already_selected: int = 0) -> list[dict]:
    if not get_ai_api_key(allow_openai_fallback=True):
        raise RuntimeError("AI question generation is not configured. Add MENTORS_API_KEY or OPENAI_API_KEY to the backend environment.")

    model = get_ai_model("OPENAI_MODEL")
    client = create_ai_client(allow_openai_fallback=True, timeout=120.0)
    source_text = _summarize_all_source_text(client, model, source_text)

    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    group_counts = rules.get("group_counts") if isinstance(rules.get("group_counts"), dict) else None
    mandatory_enabled = bool(rules.get("mandatory_questions_enabled") or rules.get("mandatory_question_count"))
    mandatory_requested = rules.get("mandatory_question_count")
    mandatory_requested = int(mandatory_requested) if mandatory_requested not in (None, "") else None
    mandatory_remaining = (
        max(0, mandatory_requested - int(mandatory_already_selected or 0))
        if mandatory_requested is not None else None
    )
    if mandatory_requested is not None and (
        mandatory_requested < 0 or mandatory_requested > int(exam.total_questions or 0)
    ):
        raise ValueError("The mandatory question count must be between zero and the configured paper size.")
    target_groups = None
    target_difficulty_counts = None
    target_type_counts = None
    if group_counts:
        target_groups = {key: int(count) * 2 for key, count in group_counts.items() if int(count) > 0}
        pool_count = sum(target_groups.values())
    elif isinstance(rules.get("difficulty_counts"), dict) and isinstance(rules.get("question_type_counts"), dict):
        target_difficulty_counts = {key: int(count) * 2 for key, count in rules["difficulty_counts"].items()}
        target_type_counts = {key: int(count) * 2 for key, count in rules["question_type_counts"].items()}
        pool_count = sum(target_difficulty_counts.values())
        if pool_count != sum(target_type_counts.values()):
            raise ValueError("The configured question-type and difficulty totals must match.")
    else:
        paper_count = int(exam.total_questions or 0)
        # Build a reusable pool without an arbitrary application-level question cap.
        pool_count = max(paper_count * 3, paper_count + 10)

    if pool_count <= 0:
        raise ValueError("The examination must have a valid question count before generating questions.")

    marks_mode = rules.get("marks_mode")
    marks_by_group = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
    marks_instruction = (
        "Use these exact marks for each type/difficulty group: " + json.dumps(marks_by_group)
        if marks_mode == "question_groups"
        else (
            "Assign marks using this rubric: " + json.dumps(AI_QUESTION_MARKS)
            + ". Marks must differ when question type or difficulty differs. Do not give every question the same marks. "
            "Hard questions must require greater reasoning or answer depth and receive the corresponding higher marks."
        )
    )
    marks_instruction += (
        " Match marks to the actual cognitive work and expected answer length. "
        "Do not make a simple recall question hard merely by assigning more marks, "
        "and do not assign low marks to a question requiring a detailed or multi-step answer."
    )

    type_names = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"]
    difficulty_names = ["easy", "medium", "hard"]
    if target_groups:
        distribution_instruction = (
            "Generate exactly this many questions in each type/difficulty group: "
            + json.dumps(target_groups)
            + ". These are strict exact counts for the generated reusable question pool. "
            "Do not substitute another question type or difficulty level."
        )
    elif target_difficulty_counts is not None and target_type_counts is not None:
        distribution_instruction = (
            "Generate exactly this many questions at each difficulty level: "
            + json.dumps(target_difficulty_counts)
            + ". Generate exactly this many questions of each question type: "
            + json.dumps(target_type_counts)
            + ". Both distributions are strict exact counts for the generated reusable question pool. "
            "Do not substitute another question type or difficulty level."
        )
    elif marks_mode == "question_groups" and marks_by_group:
        eligible_groups = [key for key, value in marks_by_group.items() if isinstance(value, (int, float)) and value > 0]
        if not eligible_groups:
            raise ValueError("Enter valid marks for at least one question type/difficulty group.")
        distribution_instruction = (
            "Generate questions only from these eligible type/difficulty groups: "
            + json.dumps(eligible_groups)
            + ". Distribute the entire generated pool as equally as possible across these groups. "
            "The counts in any two eligible groups should differ by no more than one whenever the source supports it."
        )
    else:
        selected_difficulty = str(rules["difficulty"]).lower() if rules.get("difficulty") else None
        eligible_groups = [
            f"{difficulty}|{question_type}"
            for difficulty in difficulty_names
            if selected_difficulty is None or difficulty == selected_difficulty
            for question_type in type_names
        ]
        base_count, remainder = divmod(pool_count, len(eligible_groups))
        balanced_targets = {
            key: base_count + (1 if index < remainder else 0)
            for index, key in enumerate(eligible_groups)
        }
        distribution_instruction = (
            "Generate questions across these eligible type/difficulty combinations: "
            + json.dumps(eligible_groups)
            + ". Use these balanced target counts: "
            + json.dumps(balanced_targets)
            + ". Exact equality is preferred; otherwise the counts across eligible combinations "
            "must be as close as possible, ideally differing by no more than one. "
            "Do not concentrate questions in a few combinations when the source supports the others. "
            "Keep every question relevant to the examination subject and source material. "
            "If a combination genuinely cannot be supported by the PDF, do not invent questions; "
            "distribute the remaining supported questions as evenly as possible among supported combinations."
        )
        
    if mandatory_enabled:
        if mandatory_requested is None:
            remaining_capacity = max(0, int(exam.total_questions or 0) - int(mandatory_already_selected or 0))
            if remaining_capacity:
                distribution_instruction += (
                    f" The Examiner has enabled mandatory questions but left their count unspecified. "
                    f"Choose an appropriate number from 1 up to {remaining_capacity}, "
                    "based on the examination size and source coverage. Mark those questions with is_mandatory=true; "
                    "mark all other questions false. "
                )
            else:
                distribution_instruction += " All paper positions are already manually marked mandatory. Mark every generated question is_mandatory=false. "
        elif mandatory_remaining:
            distribution_instruction += (
                f" Mark exactly {mandatory_remaining} generated questions with is_mandatory=true; "
                "mark all other generated questions false. These complete the mandatory questions already selected manually. "
            )
        else:
            distribution_instruction += " Mark every generated question is_mandatory=false because the required mandatory set is already selected manually. "

    prompt = f"""
Create original examination questions using only the factual content in the supplied PDF text.
Examination title: {exam.title}
Subject: {exam.subject or "Use the source subject"}
Every question must be directly relevant to this examination title and subject. Read and use the complete supplied source notes, including later pages, chapters, tables, worked examples, and appendices; do not focus mainly on the opening pages. Spread questions across distinct examinable topics throughout the PDF. Ignore unrelated material and ensure every answer key is directly supported by the PDF.
Generate exactly {pool_count} questions.
Supported question types: {json.dumps(type_names)}
Supported difficulty levels: {json.dumps(difficulty_names)}
{distribution_instruction}
{marks_instruction}

Return one JSON object with a "questions" array. Each item must contain:
question_text, question_type, difficulty, marks, expected_answer, model_answer_text, tags, options, correct_option_index, correct_option_indices, is_mandatory (boolean).
For MCQ, provide 4 options and one correct_option_index.
For multi_select, provide 4 or more options and a non-empty correct_option_indices array.
For short_answer and long_answer, provide expected_answer and model_answer_text; options may be an empty array.
For image_upload, describe the image/task the student must submit in question_text and provide an expected_answer description.
Do not create questions requiring facts absent from the PDF. Do not repeat questions. Keep wording clear and unambiguous.
All answer keys must be supported by the PDF. Do not include explanations outside the JSON.
Only mark questions mandatory when the examiner enabled mandatory selection. Aim for the requested mandatory count when the source supports it. If the PDF does not contain enough suitable questions, return the valid questions you can support and leave remaining mandatory positions for the examiner to fill from the question bank or manual entry. Never invent questions to reach a requested count.
PDF TEXT:
{source_text}
"""

    response = client.chat.completions.create(
        model=model,
        temperature=0.2,
        max_tokens=16000,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "You are an expert examination question setter. Follow the requested schema exactly and never invent facts."},
            {"role": "user", "content": prompt},
        ],
    )
    content = response.choices[0].message.content or "{}"
    payload = json.loads(content)
    questions = payload.get("questions")
    if not isinstance(questions, list):
        raise ValueError("The AI returned an invalid question list. Upload another PDF or add questions manually.")
    # Keep valid partial results instead of discarding the whole response.
    questions = questions[:pool_count]
    for item in questions:
        if not isinstance(item, dict) or not isinstance(item.get("is_mandatory"), bool):
            raise ValueError("AI returned an invalid mandatory-question selection. Please generate the questions again.")
        # Normalize answer-key fields to the selected type. AI sometimes
        # supplies empty option-index fields for subjective question types.
        question_type = str(item.get("question_type") or "").strip()
        if question_type == "MCQ":
            item.pop("correct_option_indices", None)
            item.pop("correct_option_indexes", None)
        elif question_type == "multi_select":
            item.pop("correct_option_index", None)
            if "correct_option_indices" not in item and isinstance(item.get("correct_option_indexes"), list):
                item["correct_option_indices"] = item["correct_option_indexes"]
            item.pop("correct_option_indexes", None)
        elif question_type in {"short_answer", "long_answer", "image_upload"}:
            item.pop("correct_option_index", None)
            item.pop("correct_option_indices", None)
            item.pop("correct_option_indexes", None)
            item["options"] = []
        # Enforce consistent marks by question type and difficulty. Explicit
        # examiner-configured group marks take precedence over the AI rubric.
        difficulty = str(item.get("difficulty") or "").strip().lower()
        group_key = f"{difficulty}|{question_type}"
        configured_group_mark = marks_by_group.get(group_key) if marks_mode == "question_groups" else None
        if isinstance(configured_group_mark, (int, float)) and not isinstance(configured_group_mark, bool) and configured_group_mark > 0:
            item["marks"] = float(configured_group_mark)
        elif question_type in AI_QUESTION_MARKS and difficulty in AI_QUESTION_MARKS[question_type]:
            item["marks"] = float(AI_QUESTION_MARKS[question_type][difficulty])
    # Never save a pool whose generated type/level distribution drifts from settings.
    if target_groups is not None:
        actual_groups = {}
        for item in questions:
            key = f'{str(item.get("difficulty") or "").lower()}|{str(item.get("question_type") or "")}'
            actual_groups[key] = actual_groups.get(key, 0) + 1
        mismatches = {key: {"required": count, "generated": actual_groups.get(key, 0)} for key, count in target_groups.items() if actual_groups.get(key, 0) != count}
        unexpected = {key: count for key, count in actual_groups.items() if key not in target_groups and count}
        if mismatches or unexpected or len(questions) != pool_count:
            raise ValueError(
                "AI did not generate the exact question type and difficulty counts configured for this examination. "
                "Please generate again or add the missing eligible questions from the Question Bank."
            )
    elif target_difficulty_counts is not None and target_type_counts is not None:
        actual_difficulties = {key: 0 for key in target_difficulty_counts}
        actual_types = {key: 0 for key in target_type_counts}
        for item in questions:
            difficulty = str(item.get("difficulty") or "").lower()
            question_type = str(item.get("question_type") or "")
            if difficulty in actual_difficulties:
                actual_difficulties[difficulty] += 1
            if question_type in actual_types:
                actual_types[question_type] += 1
        if actual_difficulties != target_difficulty_counts or actual_types != target_type_counts or len(questions) != pool_count:
            raise ValueError(
                "AI did not generate the exact question-type and difficulty distributions configured for this examination. "
                "Please generate again or add the missing eligible questions from the Question Bank."
            )
    else:
        # Check balance across every eligible combination, including empty ones.
        if questions:
            selected_difficulty = str(rules["difficulty"]).lower() if rules.get("difficulty") else None
            if marks_mode == "question_groups" and marks_by_group:
                eligible_groups = [
                    key for key, value in marks_by_group.items()
                    if isinstance(value, (int, float)) and value > 0
                ]
            else:
                eligible_groups = [
                    f"{difficulty}|{question_type}"
                    for difficulty in difficulty_names
                    if selected_difficulty is None or difficulty == selected_difficulty
                    for question_type in type_names
                ]
            actual_groups = {key: 0 for key in eligible_groups}
            for item in questions:
                difficulty = str(item.get("difficulty") or "").lower()
                question_type = str(item.get("question_type") or "")
                key = f"{difficulty}|{question_type}"
                if key not in actual_groups:
                    raise ValueError(
                        "AI generated a question outside the examination's eligible type/difficulty combinations."
                    )
                actual_groups[key] += 1
            if max(actual_groups.values()) - min(actual_groups.values()) > 1:
                raise ValueError(
                    "AI generated an unbalanced question pool. Please generate again so eligible "
                    "question type and difficulty combinations have equal or approximately equal counts."
                )

    generated_mandatory_count = sum(1 for item in questions if item["is_mandatory"])
    if mandatory_enabled:
        if mandatory_requested is not None and generated_mandatory_count > mandatory_remaining:
            raise ValueError("AI selected more mandatory questions than the examiner requested.")
        if mandatory_requested is None:
            remaining_capacity = max(0, int(exam.total_questions or 0) - int(mandatory_already_selected or 0))
            if generated_mandatory_count > remaining_capacity:
                raise ValueError("AI selected more mandatory questions than the remaining paper capacity.")
    else:
        for item in questions:
            item["is_mandatory"] = False
    return questions
