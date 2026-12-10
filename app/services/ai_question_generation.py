"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os

from openai import OpenAI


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


def generate_exam_questions_from_text(exam, source_text: str) -> list[dict]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("AI question generation is not configured. Add OPENAI_API_KEY to the backend environment.")

    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    client = OpenAI(api_key=api_key)
    source_text = _summarize_all_source_text(client, model, source_text)

    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    group_counts = rules.get("group_counts") if isinstance(rules.get("group_counts"), dict) else None
    mandatory_count = int(rules.get("mandatory_question_count") or (1 if rules.get("mandatory_questions_enabled") else 0))
    mandatory_type = rules.get("mandatory_question_type")
    mandatory_difficulty = str(rules.get("mandatory_question_difficulty") or "").lower()
    mandatory_group = f"{mandatory_difficulty}|{mandatory_type}" if mandatory_count else None
    if mandatory_count < 0 or mandatory_count > int(exam.total_questions or 0):
        raise ValueError("The mandatory question count must be between zero and the configured paper size.")
    if mandatory_count and (mandatory_type not in {"MCQ", "multi_select", "short_answer", "long_answer", "image_upload"} or mandatory_difficulty not in {"easy", "medium", "hard"}):
        raise ValueError("Choose a valid mandatory question type and difficulty before generating AI questions.")
    if mandatory_count:
        if rules.get("difficulty") and str(rules["difficulty"]).lower() != mandatory_difficulty:
            raise ValueError("The mandatory difficulty conflicts with the examination's overall difficulty setting.")
        difficulty_counts = rules.get("difficulty_counts") if isinstance(rules.get("difficulty_counts"), dict) else {}
        if difficulty_counts and int(difficulty_counts.get(mandatory_difficulty, 0)) < mandatory_count:
            raise ValueError("The configured difficulty distribution does not reserve enough places for the mandatory questions.")
        type_counts = rules.get("question_type_counts") if isinstance(rules.get("question_type_counts"), dict) else {}
        if type_counts and int(type_counts.get(mandatory_type, 0)) < mandatory_count:
            raise ValueError("The configured question-type distribution does not reserve enough places for the mandatory questions.")
        if rules.get("marks_mode") == "question_groups":
            eligible_marks_groups = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
            if mandatory_group not in eligible_marks_groups:
                raise ValueError("The mandatory question type and difficulty must have configured marks in the examination settings.")

    if group_counts:
        configured_mandatory_group_count = int(group_counts.get(mandatory_group, 0)) if mandatory_count else 0
        if mandatory_count and configured_mandatory_group_count < mandatory_count:
            raise ValueError(
                f"The examination question distribution must reserve at least {mandatory_count} question(s) for {mandatory_group}. Increase that group's count before generating AI questions."
            )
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
    if mandatory_count:
        distribution_instruction += (
            f" Include at least {mandatory_count} distinct questions in the mandatory group "
            f"{mandatory_group}. These questions must be suitable as the fixed mandatory questions "
            "that every student receives. The backend will reserve exactly the configured count."
        )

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
question_text, question_type, difficulty, marks, expected_answer, model_answer_text, tags, options, correct_option_index, correct_option_indices.
For MCQ, provide 4 options and one correct_option_index.
For multi_select, provide 4 or more options and a non-empty correct_option_indices array.
For short_answer and long_answer, provide expected_answer and model_answer_text; options may be an empty array.
For image_upload, describe the image/task the student must submit in question_text and provide an expected_answer description.
Do not create questions requiring facts absent from the PDF. Do not repeat questions. Keep wording clear and unambiguous.
All answer keys must be supported by the PDF. Do not include explanations outside the JSON.
For the mandatory group, generate at least the requested number of distinct questions with the exact configured type and difficulty. Do not substitute another type or difficulty.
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
    return questions
