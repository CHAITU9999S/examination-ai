"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

from app.services.ai_provider import create_ai_client, get_ai_api_key, get_ai_model
from app.services.exam_marks import get_fallback_question_mark_bounds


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



def _retry_missing_group_questions(client, model: str, source_text: str, targets: dict[str, int], initial: list[dict], marks_instruction: str) -> list[dict]:
    """Keep valid generated questions and retry only missing type/difficulty quotas."""
    accepted = []
    counts = {key: 0 for key in targets}
    seen_texts = set()

    def add_if_needed(item):
        if not isinstance(item, dict):
            return False
        question_type = str(item.get("question_type") or "").strip()
        difficulty = str(item.get("difficulty") or "").strip().lower()
        group_key = f"{difficulty}|{question_type}"
        question_text = " ".join(str(item.get("question_text") or "").casefold().split())
        if group_key not in targets or counts[group_key] >= int(targets[group_key]) or not question_text:
            return False
        if question_text in seen_texts:
            return False
        item["is_mandatory"] = item.get("is_mandatory") if isinstance(item.get("is_mandatory"), bool) else False
        accepted.append(item)
        counts[group_key] += 1
        seen_texts.add(question_text)
        return True

    for item in initial:
        add_if_needed(item)

    # Retry only the short groups. Keep earlier valid questions even if later
    # model responses are incomplete, malformed, duplicated, or misclassified.
    for _ in range(3):
        missing = {key: int(target) - counts[key] for key, target in targets.items() if counts[key] < int(target)}
        if not missing:
            break
        missing_total = sum(missing.values())
        prompt = f"""
Generate ONLY the missing examination questions listed below from the supplied PDF source.
Generate exactly these remaining counts by type and difficulty: {json.dumps(missing)}.
Do not substitute a different type or difficulty. Each question must be distinct, relevant to the examination subject, and factually supported by the source.
{marks_instruction}
Return one JSON object containing a "questions" array. Each question must contain:
question_text, question_type, difficulty, marks, expected_answer, model_answer_text, tags, options, correct_option_index, correct_option_indices, is_mandatory.
For MCQ use four options and one correct_option_index. For multi_select use at least four options and a non-empty correct_option_indices array. For subjective questions include an expected answer and use an empty options array.
Do not repeat any question. Do not invent facts. Return only JSON.
Missing question count: {missing_total}.
PDF SOURCE:
{source_text}
"""
        try:
            response = client.chat.completions.create(
                model=model,
                temperature=0.2,
                max_tokens=16000,
                response_format={"type": "json_object"},
                messages=[
                    {"role": "system", "content": "You are an expert examination question setter. Follow every requested group count exactly and never invent facts."},
                    {"role": "user", "content": prompt},
                ],
            )
            payload = json.loads(response.choices[0].message.content or "{}")
        except Exception:
            continue
        batch = payload.get("questions") if isinstance(payload, dict) else None
        if isinstance(batch, list):
            for item in batch:
                add_if_needed(item)
    return accepted


def _remove_semantic_duplicates(client, model: str, questions: list[dict], existing_questions: list[dict] | None = None) -> list[dict]:
    """Remove only questions that test the same thing and expect the same answer."""
    if not questions:
        return questions

    existing = []
    for item in (existing_questions or [])[:300]:
        if not isinstance(item, dict):
            continue
        question_text = str(item.get("question_text") or "").strip()
        if question_text:
            existing.append({
                "question": question_text[:500],
                "expected_answer": str(item.get("expected_answer") or item.get("model_answer_text") or "")[:400],
                "type": str(item.get("question_type") or ""),
            })

    generated = [{
        "index": index,
        "question": str(item.get("question_text") or "")[:500],
        "expected_answer": str(item.get("expected_answer") or item.get("model_answer_text") or "")[:400],
        "type": str(item.get("question_type") or ""),
    } for index, item in enumerate(questions)]

    prompt = f"""
Identify only true semantic duplicates among the generated examination questions, including duplicates of existing questions.
A generated question is a duplicate ONLY when it asks essentially the same question / requires the same central response as another generated or existing question, even if the wording is paraphrased or rearranged. Use both question meaning and expected answer.
- Same subject, chapter, concept, keyword, or topic is NOT enough to call something a duplicate.
- Accept questions about the same topic when they ask for different information, use a different task, test a different skill, or require a materially different answer.
- Reject paraphrases that ask the same thing and expect essentially the same answer.
- Do not reject merely because two questions share words or answer facts.
- When uncertain, keep both questions rather than deleting a valid question.
- If two generated questions duplicate each other, keep the earlier index and mark only the later one as duplicate.
- Return JSON only: {{"duplicate_generated_indices": [integer, ...]}}. Indexes refer only to the generated list.

EXISTING QUESTIONS:
{json.dumps(existing, ensure_ascii=False)}

GENERATED QUESTIONS:
{json.dumps(generated, ensure_ascii=False)}
"""
    try:
        response = client.chat.completions.create(
            model=model,
            temperature=0,
            max_tokens=3000,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are a conservative semantic duplicate reviewer for examination questions. Preserve valid questions; remove only questions with the same underlying task and expected answer."},
                {"role": "user", "content": prompt},
            ],
        )
        result = json.loads(response.choices[0].message.content or "{}")
        duplicate_indices = result.get("duplicate_generated_indices", [])
        if not isinstance(duplicate_indices, list):
            return questions
        duplicates = {
            index for index in duplicate_indices
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(questions)
        }
        return [item for index, item in enumerate(questions) if index not in duplicates]
    except Exception:
        # A review outage must not discard otherwise valid generated content.
        return questions


def generate_exam_questions_from_text(
    exam,
    source_text: str,
    mandatory_already_selected: int = 0,
    existing_questions: list[dict] | None = None,
) -> list[dict]:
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
        # Even small examinations need at least one question for every eligible
        # type/difficulty combination; otherwise early combinations consume the
        # entire pool and later combinations are silently excluded.
        pool_count = max(paper_count * 3, paper_count + 10, len(eligible_groups))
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
Do not create questions requiring facts absent from the PDF. Do not create semantic duplicates: a paraphrase that asks the same thing and expects essentially the same answer is a duplicate even when wording differs. Questions about the same topic are allowed when they ask different things or require materially different answers. Compare meaning and expected answer, not just shared topic or keywords. Keep wording clear and unambiguous.
All answer keys must be supported by the PDF. Do not include explanations outside the JSON.
If the source genuinely does not support a question in a requested group, do not invent facts or unrelated questions; return only source-supported questions and leave the group shortfall visible.
PDF TEXT:
{source_text}
"""

        try:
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
        except Exception:
            # A failed or malformed batch must not discard questions returned
            # by earlier batches. The targeted retry below will fill its gaps.
            payload = {}
        batch_questions = payload.get("questions") if isinstance(payload, dict) else None
        if isinstance(batch_questions, list):
            generated_questions.extend(batch_questions[:batch_count])

    generated_questions = _retry_missing_group_questions(
        client, model, source_text, generation_group_targets, generated_questions, marks_instruction
    )
    questions = [item for item in generated_questions if isinstance(item, dict)]
    for item in questions:
        if not isinstance(item.get("is_mandatory"), bool):
            item["is_mandatory"] = False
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

    # Validate the effective marks (including examiner group overrides) against
    # the type/level rubric before AI-generated questions enter the question bank.
    range_checked_questions = []
    for item in questions:
        question_type = str(item.get("question_type") or "").strip()
        difficulty = str(item.get("difficulty") or "").strip().lower()
        try:
            minimum_marks, maximum_marks = get_fallback_question_mark_bounds(
                type("QuestionMarkProfile", (), {
                    "question_type": question_type,
                    "difficulty": difficulty,
                })()
            )
            raw_marks = item.get("marks")
            if isinstance(raw_marks, bool):
                continue
            marks = float(raw_marks)
        except (TypeError, ValueError):
            continue
        if not minimum_marks <= marks <= maximum_marks:
            continue
        range_checked_questions.append(item)
    questions = range_checked_questions

    # Keep only eligible, non-duplicate questions and never exceed a group's target.
    filtered_questions = []
    accepted_counts = {key: 0 for key in generation_group_targets}
    accepted_texts = set()
    for item in questions:
        question_type = str(item.get("question_type") or "").strip()
        difficulty = str(item.get("difficulty") or "").strip().lower()
        group_key = f"{difficulty}|{question_type}"
        normalized_text = " ".join(str(item.get("question_text") or "").casefold().split())
        if group_key not in generation_group_targets or not normalized_text:
            continue
        if accepted_counts[group_key] >= int(generation_group_targets[group_key]):
            continue
        if normalized_text in accepted_texts:
            continue
        accepted_counts[group_key] += 1
        accepted_texts.add(normalized_text)
        filtered_questions.append(item)
    questions = filtered_questions
    questions = _remove_semantic_duplicates(client, model, questions, existing_questions)

    # For an explicit mandatory count, the application—not the model—enforces
    # the exact requested number. For an automatic count, retain the model's
    # choices but never exceed the remaining paper capacity.
    if not mandatory_enabled:
        for item in questions:
            item["is_mandatory"] = False
    elif mandatory_requested is not None:
        for index, item in enumerate(questions):
            item["is_mandatory"] = index < int(mandatory_remaining or 0)
    else:
        mandatory_left = max(0, int(exam.total_questions or 0) - int(mandatory_already_selected or 0))
        mandatory_seen = 0
        for item in questions:
            requested_flag = bool(item.get("is_mandatory"))
            item["is_mandatory"] = requested_flag and mandatory_seen < mandatory_left
            if item["is_mandatory"]:
                mandatory_seen += 1

    return questions
