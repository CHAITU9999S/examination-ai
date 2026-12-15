"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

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

    def summarize_chunk(item):
        index, chunk = item
        response = client.chat.completions.create(
            model=model,
            temperature=0.1,
            max_tokens=2500,
            messages=[
                {"role": "system", "content": "Create comprehensive exam-ready source notes. Preserve distinct definitions, formulas, named concepts, examples, dates, procedures, exceptions, comparisons, and factual distinctions. Retain page and section labels; do not omit details merely because they seem minor. Do not add facts."},
                {"role": "user", "content": f"Summarize document section {index} faithfully:\n{chunk}"},
            ],
        )
        return response.choices[0].message.content or ""

    # Independent source chunks can be summarized concurrently. Keep the
    # result order stable so page and section context remains predictable.
    with ThreadPoolExecutor(max_workers=min(3, len(chunks))) as executor:
        summaries = list(executor.map(summarize_chunk, enumerate(chunks, start=1)))
    combined = "\n\n".join(summaries)
    while len(combined) > 100000:
        compression_chunks = [
            combined[index:index + 50000]
            for index in range(0, len(combined), 50000)
        ]

        def compress_chunk(item):
            index, chunk = item
            response = client.chat.completions.create(
                model=model,
                temperature=0.1,
                max_tokens=4000,
                messages=[
                    {"role": "system", "content": "Compress these factual source summaries while preserving all distinct examinable information. Do not add facts."},
                    {"role": "user", "content": f"Summary section {index}:\n{chunk}"},
                ],
            )
            return response.choices[0].message.content or ""

        with ThreadPoolExecutor(max_workers=min(3, len(compression_chunks))) as executor:
            smaller = list(executor.map(compress_chunk, enumerate(compression_chunks, start=1)))
        combined = "\n\n".join(smaller)
    return combined


def _split_question_targets(targets: dict[str, int], batch_size: int = 20) -> list[dict[str, int]]:
    """Split exact group quotas into balanced, model-sized generation batches."""
    remaining = {key: int(value) for key, value in targets.items() if int(value) > 0}
    batches = []
    while any(remaining.values()):
        batch = {}
        total = 0
        while total < batch_size:
            progressed = False
            for key in remaining:
                if remaining[key] > 0 and total < batch_size:
                    batch[key] = batch.get(key, 0) + 1
                    remaining[key] -= 1
                    total += 1
                    progressed = True
            if not progressed:
                break
        batches.append(batch)
    return batches


def _group_targets_from_margins(difficulty_counts: dict, type_counts: dict) -> dict[str, int]:
    """Build a valid type/difficulty matrix matching both configured margins."""
    remaining_difficulties = {key: int(value) for key, value in difficulty_counts.items()}
    remaining_types = {key: int(value) for key, value in type_counts.items()}
    targets = {}
    for difficulty in ("easy", "medium", "hard"):
        for question_type in ("MCQ", "multi_select", "short_answer", "long_answer", "image_upload"):
            if difficulty not in remaining_difficulties or question_type not in remaining_types:
                continue
            count = min(remaining_difficulties[difficulty], remaining_types[question_type])
            if count > 0:
                targets[f"{difficulty}|{question_type}"] = count
                remaining_difficulties[difficulty] -= count
                remaining_types[question_type] -= count
    if any(remaining_difficulties.values()) or any(remaining_types.values()):
        raise ValueError("The configured question-type and difficulty totals cannot be combined into a valid question pool.")
    return targets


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

    type_names = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"]
    difficulty_names = ["easy", "medium", "hard"]
    target_groups = None
    target_difficulty_counts = None
    target_type_counts = None

    if group_counts:
        target_groups = {key: int(count) * 2 for key, count in group_counts.items() if int(count) > 0}
        generation_group_targets = dict(target_groups)
        pool_count = sum(target_groups.values())
    elif isinstance(rules.get("difficulty_counts"), dict) and isinstance(rules.get("question_type_counts"), dict):
        target_difficulty_counts = {key: int(count) * 2 for key, count in rules["difficulty_counts"].items()}
        target_type_counts = {key: int(count) * 2 for key, count in rules["question_type_counts"].items()}
        pool_count = sum(target_difficulty_counts.values())
        if pool_count != sum(target_type_counts.values()):
            raise ValueError("The configured question-type and difficulty totals must match.")
        generation_group_targets = _group_targets_from_margins(target_difficulty_counts, target_type_counts)
    else:
        paper_count = int(exam.total_questions or 0)
        # Generate a reusable pool with no arbitrary application-level cap.
        pool_count = max(paper_count * 3, paper_count + 10)
        marks_mode = rules.get("marks_mode")
        marks_by_group = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
        if marks_mode == "question_groups":
            eligible_groups = [
                key for key, value in marks_by_group.items()
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            ]
            if not eligible_groups:
                raise ValueError("Enter valid marks for at least one question type/difficulty group.")
        else:
            selected_difficulty = str(rules["difficulty"]).lower() if rules.get("difficulty") else None
            if selected_difficulty is not None and selected_difficulty not in difficulty_names:
                raise ValueError("The configured examination difficulty is not supported.")
            eligible_groups = [
                f"{difficulty}|{question_type}"
                for difficulty in difficulty_names
                if selected_difficulty is None or difficulty == selected_difficulty
                for question_type in type_names
            ]
        base_count, remainder = divmod(pool_count, len(eligible_groups))
        generation_group_targets = {
            key: base_count + (1 if index < remainder else 0)
            for index, key in enumerate(eligible_groups)
        }

    if pool_count <= 0 or not generation_group_targets:
        raise ValueError("The examination must have a valid question count and at least one eligible question group before generating questions.")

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

    batches = _split_question_targets(generation_group_targets)
    generated_questions = []
    mandatory_to_generate = mandatory_remaining or 0
    automatic_mandatory_pending = mandatory_enabled and mandatory_requested is None
    remaining_capacity = max(0, int(exam.total_questions or 0) - int(mandatory_already_selected or 0))

    for batch_index, batch_targets in enumerate(batches):
        batch_count = sum(batch_targets.values())
        batch_distribution_instruction = (
            "For this batch, generate exactly these counts in each type/difficulty group: "
            + json.dumps(batch_targets)
            + ". Do not substitute another question type or difficulty level. "
            + f"The complete reusable pool target is {pool_count} questions across all batches."
        )
        if not mandatory_enabled:
            batch_mandatory_instruction = "Mark every generated question is_mandatory=false."
        elif automatic_mandatory_pending and batch_index == 0 and remaining_capacity > 0:
            batch_mandatory_instruction = (
                f"The Examiner enabled mandatory questions without specifying a count. In this first batch only, "
                f"choose an appropriate number from 1 up to {remaining_capacity} based on source coverage. "
                "Mark only those questions is_mandatory=true and all other questions false."
            )
            automatic_mandatory_pending = False
        elif automatic_mandatory_pending:
            batch_mandatory_instruction = "All available paper positions are already mandatory manually. Mark every generated question is_mandatory=false."
            automatic_mandatory_pending = False
        elif mandatory_to_generate > 0:
            batch_mandatory_target = min(mandatory_to_generate, batch_count)
            mandatory_to_generate -= batch_mandatory_target
            batch_mandatory_instruction = (
                f"Mark exactly {batch_mandatory_target} questions in this batch is_mandatory=true "
                "and all remaining questions false."
            )
        else:
            batch_mandatory_instruction = "Mark every generated question is_mandatory=false."

        prompt = f"""
Create original examination questions using only the factual content in the supplied PDF text.
Examination title: {exam.title}
Subject: {exam.subject or "Use the source subject"}
Every question must be directly relevant to this examination title and subject. Read and use the complete supplied source notes, including later pages, chapters, tables, worked examples, and appendices; do not focus mainly on the opening pages. Spread questions across distinct examinable topics throughout the PDF. Ignore unrelated material and ensure every answer key is directly supported by the PDF.
Target reusable question pool: {pool_count} questions. This is generation batch {batch_index + 1} of {len(batches)}.
Generate exactly {batch_count} questions in this batch.
Supported question types: {json.dumps(type_names)}
Supported difficulty levels: {json.dumps(difficulty_names)}
{batch_distribution_instruction}
{marks_instruction}
{batch_mandatory_instruction}

Return one JSON object with a "questions" array. Each item must contain:
question_text, question_type, difficulty, marks, expected_answer, model_answer_text, tags, options, correct_option_index, correct_option_indices, is_mandatory (boolean).
For MCQ, provide 4 options and one correct_option_index.
For multi_select, provide 4 or more options and a non-empty correct_option_indices array.
For short_answer and long_answer, provide expected_answer and model_answer_text; options may be an empty array.
For image_upload, describe the image/task the student must submit in question_text and provide an expected_answer description.
Do not create questions requiring facts absent from the PDF. Do not repeat questions. Keep wording clear and unambiguous.
All answer keys must be supported by the PDF. Do not include explanations outside the JSON.
If the source genuinely does not support a question in a requested group, do not invent facts or unrelated questions; return only source-supported questions and leave the group shortfall visible.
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
        try:
            payload = json.loads(content)
        except (TypeError, json.JSONDecodeError) as error:
            raise ValueError(
                f"AI question generation batch {batch_index + 1} returned incomplete or invalid JSON. "
                "Try again with a smaller source PDF or fewer questions per batch."
            ) from error
        batch_questions = payload.get("questions")
        if not isinstance(batch_questions, list):
            raise ValueError("The AI returned an invalid question list. Upload another PDF or add questions manually.")
        generated_questions.extend(batch_questions[:batch_count])

    questions = generated_questions
    for item in questions:
        if not isinstance(item, dict) or not isinstance(item.get("is_mandatory"), bool):
            raise ValueError("AI returned an invalid mandatory-question selection. Please generate the questions again.")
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
        difficulty = str(item.get("difficulty") or "").strip().lower()
        group_key = f"{difficulty}|{question_type}"
        configured_group_mark = marks_by_group.get(group_key) if marks_mode == "question_groups" else None
        if isinstance(configured_group_mark, (int, float)) and not isinstance(configured_group_mark, bool) and configured_group_mark > 0:
            item["marks"] = float(configured_group_mark)
        elif question_type in AI_QUESTION_MARKS and difficulty in AI_QUESTION_MARKS[question_type]:
            item["marks"] = float(AI_QUESTION_MARKS[question_type][difficulty])

    if target_groups is not None:
        actual_groups = {}
        for item in questions:
            key = f'{str(item.get("difficulty") or "").lower()}|{str(item.get("question_type") or "")}'
            actual_groups[key] = actual_groups.get(key, 0) + 1
        mismatches = {
            key: {"required": count, "generated": actual_groups.get(key, 0)}
            for key, count in target_groups.items()
            if actual_groups.get(key, 0) != count
        }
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
        if questions:
            selected_difficulty = str(rules["difficulty"]).lower() if rules.get("difficulty") else None
            if marks_mode == "question_groups" and marks_by_group:
                eligible_groups = [
                    key for key, value in marks_by_group.items()
                    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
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
                    raise ValueError("AI generated a question outside the examination's eligible type/difficulty combinations.")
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
