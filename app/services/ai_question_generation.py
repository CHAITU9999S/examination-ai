"""AI-assisted question generation from examiner-provided PDF material."""

import json
import os

from openai import OpenAI


def generate_exam_questions_from_text(exam, source_text: str) -> list[dict]:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("AI question generation is not configured. Add OPENAI_API_KEY to the backend environment.")

    rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
    group_counts = rules.get("group_counts") if isinstance(rules.get("group_counts"), dict) else None
    if group_counts:
        target_groups = {
            key: max(int(count) * 2, int(count))
            for key, count in group_counts.items()
            if int(count) > 0
        }
        pool_count = sum(target_groups.values())
    else:
        paper_count = int(exam.total_questions or 0)
        pool_count = min(max(paper_count * 2, paper_count + 5), 100)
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
PDF TEXT:
{source_text[:120000]}
"""

    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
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
