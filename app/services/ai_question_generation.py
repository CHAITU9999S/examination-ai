"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os

from app.services.ai_provider import create_ai_client, get_ai_api_key, get_ai_model


def _summarize_all_source_text(client, model: str, source_text: str) -> str:
    """Summarize long material in chunks so every selected PDF contributes."""
    if len(source_text) <= 100000:
        return source_text

    chunks = [source_text[index:index + 50000] for index in range(0, len(source_text), 50000)]
    summaries = []
    for index, chunk in enumerate(chunks, start=1):
        response = client.chat.completions.create(
            model=model,
            temperature=0.1,
            max_tokens=2500,
            messages=[
                {"role": "system", "content": "Summarize source material for examination question writing. Preserve definitions, formulas, named concepts, examples, dates, and factual distinctions. Do not add facts."},
                {"role": "user", "content": f"Summarize document section {index} faithfully:\\n{chunk}"},
            ],
        )
        summaries.append(response.choices[0].message.content or "")
    combined = "\\n\\n".join(summaries)
    while len(combined) > 100000:
        smaller = []
        for index in range(0, len(combined), 50000):
            response = client.chat.completions.create(
                model=model,
                temperature=0.1,
                max_tokens=2500,
                messages=[
                    {"role": "system", "content": "Compress these factual source summaries while preserving all distinct examinable information. Do not add facts."},
                    {"role": "user", "content": combined[index:index + 50000]},
                ],
            )
            smaller.append(response.choices[0].message.content or "")
        combined = "\\n\\n".join(smaller)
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
    mandatory_type = rules.get("mandatory_question_type")
    mandatory_difficulty = str(rules.get("mandatory_question_difficulty") or "").lower() or None
    mandatory_marks = rules.get("mandatory_question_marks")
    mandatory_remaining = (
        max(0, mandatory_requested - int(mandatory_already_selected or 0))
        if mandatory_requested is not None else None
    )
    if mandatory_requested is not None and (
        mandatory_requested < 0 or mandatory_requested > int(exam.total_questions or 0)
    ):
        raise ValueError("The mandatory question count must be between zero and the configured paper size.")
    if mandatory_type and mandatory_type not in {"MCQ", "multi_select", "short_answer", "long_answer", "image_upload"}:
        raise ValueError("The mandatory question type is invalid.")
    if mandatory_difficulty and mandatory_difficulty not in {"easy", "medium", "hard"}:
        raise ValueError("The mandatory difficulty is invalid.")
    if mandatory_marks not in (None, ""):
        try:
            mandatory_marks = float(mandatory_marks)
        except (TypeError, ValueError):
            raise ValueError("Mandatory question marks must be a positive number.")
        if mandatory_marks <= 0:
            raise ValueError("Mandatory question marks must be a positive number.")

    if group_counts:
        target_groups = {
            key: max(int(count) * 2, int(count))
            for key, count in group_counts.items()
            if int(count) > 0
        }
        pool_count = sum(target_groups.values())
    else:
        paper_count = int(exam.total_questions or 0)
        pool_count = max(paper_count, min(max(paper_count * 2, paper_count + 5), 100))
        target_groups = None

    if pool_count <= 0:
        raise ValueError("The examination must have a valid question count before generating questions.")

    marks_mode = rules.get("marks_mode")
    marks_by_group = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
    marks_instruction = (
        "Use these exact marks for each type/difficulty group: " + json.dumps(marks_by_group)
        if marks_mode == "question_groups"
        else "Choose appropriate positive marks for each question. Use at most two decimal places."
    )
    if exam.total_marks is not None and marks_mode == "total":
        per_question = float(exam.total_marks) / int(exam.total_questions)
        if round(per_question, 2) != per_question:
            raise ValueError("Total Marks must divide into a per-question mark value with at most two decimal places for AI-generated papers.")
        marks_instruction = f"Every generated question must have exactly {per_question:g} marks so each student's paper can reach the configured Total Marks."

    type_names = ["MCQ", "multi_select", "short_answer", "long_answer", "image_upload"]
    difficulty_names = ["easy", "medium", "hard"]
    if target_groups:
        distribution_instruction = (
            "Generate exactly this many questions in each type/difficulty group: "
            + json.dumps(target_groups)
            + ". The counts represent a reusable question pool, not one student's paper."
        )
    elif marks_mode == "question_groups" and marks_by_group:
        eligible_groups = [key for key, value in marks_by_group.items() if isinstance(value, (int, float)) and value > 0]
        if not eligible_groups:
            raise ValueError("Enter valid marks for at least one question type/difficulty group.")
        distribution_instruction = (
            "Generate questions only from these eligible type/difficulty groups: "
            + json.dumps(eligible_groups)
            + ". Distribute the requested question pool as evenly as possible across these groups."
        )
    else:
        distribution_instruction = (
            "Choose a balanced and appropriate mix of the supported question types "
            "and difficulty levels. Include multiple levels and types where the source permits."
        )
        if rules.get("difficulty"):
            distribution_instruction += " Use only difficulty: " + str(rules["difficulty"]) + "."
        if isinstance(rules.get("difficulty_counts"), dict):
            distribution_instruction += " Respect this difficulty distribution as eligibility guidance: " + json.dumps(rules["difficulty_counts"]) + "."
        if isinstance(rules.get("question_type_counts"), dict):
            distribution_instruction += " Respect these question types as eligibility guidance: " + json.dumps(rules["question_type_counts"]) + "."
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
        if mandatory_type:
            distribution_instruction += f" Mandatory questions must use question_type={mandatory_type}. "
        if mandatory_difficulty:
            distribution_instruction += f" Mandatory questions must use difficulty={mandatory_difficulty}. "
        if mandatory_marks is not None:
            distribution_instruction += f" Mandatory questions must have exactly {mandatory_marks:g} marks. "

    prompt = f"""
Create original examination questions using only the factual content in the supplied PDF text.
Examination title: {exam.title}
Subject: {exam.subject or "Use the source subject"}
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
Only mark a question mandatory when it satisfies every specified mandatory constraint. Respect the requested mandatory count exactly when one is specified. Never mark an unrequested question mandatory.
PDF TEXT:
{source_text}
"""

    response = client.chat.completions.create(
        model=model,
        temperature=0.2,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "You are an expert examination question setter. Follow the requested schema exactly and never invent facts."},
            {"role": "user", "content": prompt},
        ],
    )
    content = response.choices[0].message.content or "{}"
    payload = json.loads(content)
    questions = payload.get("questions")
    if not isinstance(questions, list) or len(questions) != pool_count:
        raise ValueError(f"The AI returned an incomplete question pool. Expected {pool_count} questions; received {len(questions) if isinstance(questions, list) else 0}. Try again or use a shorter PDF.")
    for item in questions:
        if not isinstance(item, dict) or not isinstance(item.get("is_mandatory"), bool):
            raise ValueError("AI returned an invalid mandatory-question selection. Please generate the questions again.")
    generated_mandatory_count = sum(1 for item in questions if item["is_mandatory"])
    if mandatory_enabled:
        if mandatory_requested is not None and generated_mandatory_count != mandatory_remaining:
            raise ValueError(
                f"AI selected {generated_mandatory_count} generated mandatory questions; "
                f"{mandatory_remaining} are required after preserving manually selected questions."
            )
        if mandatory_requested is None:
            remaining_capacity = max(0, int(exam.total_questions or 0) - int(mandatory_already_selected or 0))
            if generated_mandatory_count > remaining_capacity:
                raise ValueError("AI selected more mandatory questions than the remaining paper capacity.")
            if remaining_capacity and generated_mandatory_count < 1:
                raise ValueError("AI did not select any generated mandatory questions. Please generate again.")
        for item in questions:
            if item["is_mandatory"]:
                if mandatory_type and item.get("question_type") != mandatory_type:
                    raise ValueError("AI selected a mandatory question with the wrong question type.")
                if mandatory_difficulty and str(item.get("difficulty") or "").lower() != mandatory_difficulty:
                    raise ValueError("AI selected a mandatory question with the wrong difficulty.")
                if mandatory_marks is not None and round(float(item.get("marks") or 0), 2) != round(float(mandatory_marks), 2):
                    raise ValueError("AI selected a mandatory question with the wrong marks.")
    else:
        for item in questions:
            item["is_mandatory"] = False
    return questions
