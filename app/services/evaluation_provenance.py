"""Backfill staff-only evaluator provenance for previously finalized results."""

from __future__ import annotations

import json
import math
from collections import defaultdict

import sqlalchemy as sa


MANUAL_ACTIONS = {
    "subjective_answer_marked",
    "subjective_answers_bulk_graded",
    "ai_suggested_marks_human_approved",
}
OBJECTIVE_TYPES = {"MCQ", "multi_select"}


def _as_mapping(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, dict) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _integer(value):
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _same_marks(left, right):
    try:
        return math.isclose(float(left), float(right), rel_tol=0, abs_tol=0.0001)
    except (TypeError, ValueError):
        return False


def backfill_evaluation_provenance(connection):
    """Populate provenance using persisted AI jobs and Examiner audit records.

    This intentionally does not alter any marks, totals, percentages, grades,
    publication state, or student-facing data. It is safe to run repeatedly.
    """
    metadata = sa.MetaData()
    results = sa.Table("results", metadata, autoload_with=connection)
    sessions = sa.Table("exam_sessions", metadata, autoload_with=connection)
    answers = sa.Table("answers", metadata, autoload_with=connection)
    questions = sa.Table("question_bank", metadata, autoload_with=connection)
    jobs = sa.Table("ai_grading_jobs", metadata, autoload_with=connection)
    logs = sa.Table("admin_activity_logs", metadata, autoload_with=connection)
    revisions = sa.Table("answer_mark_revisions", metadata, autoload_with=connection)
    users = sa.Table("users", metadata, autoload_with=connection)

    total_results = connection.execute(
        sa.select(sa.func.count()).select_from(results)
    ).scalar_one()
    result_rows = connection.execute(
        sa.select(results.c.id, results.c.session_id, results.c.evaluated_at)
        .select_from(results.join(sessions, sessions.c.id == results.c.session_id))
        .where(
            sa.or_(
                results.c.evaluated_at.is_not(None),
                results.c.is_published.is_(True),
                sa.and_(
                    results.c.total_marks.is_not(None),
                    results.c.obtained_marks.is_not(None),
                    sessions.c.status.in_(("submitted", "auto_submitted", "completed")),
                ),
            )
        )
    ).mappings().all()
    if not result_rows:
        return {
            "results_updated": 0,
            "answers_updated": 0,
            "results_total": int(total_results or 0),
            "eligible_results": 0,
        }

    session_ids = [row["session_id"] for row in result_rows]
    result_by_session = {row["session_id"]: row for row in result_rows}
    answer_rows = []
    for offset in range(0, len(session_ids), 500):
        batch = session_ids[offset:offset + 500]
        query = (
            sa.select(
                answers.c.id.label("answer_id"),
                answers.c.session_id,
                answers.c.awarded_marks,
                answers.c.ai_suggested_marks,
                answers.c.evaluation_source,
                answers.c.evaluated_by_name,
                answers.c.evaluated_at,
                answers.c.answer_text,
                answers.c.image_data.is_not(None).label("has_image_data"),
                answers.c.image_path,
                answers.c.examiner_feedback,
                answers.c.image_annotations,
                answers.c.rubric_scores,
                questions.c.question_type,
                jobs.c.status.label("ai_job_status"),
                jobs.c.updated_at.label("ai_job_updated_at"),
            )
            .select_from(
                answers.join(questions, questions.c.id == answers.c.question_id)
                .outerjoin(jobs, jobs.c.answer_id == answers.c.id)
            )
            .where(answers.c.session_id.in_(batch))
            .where(answers.c.awarded_marks.is_not(None))
        )
        answer_rows.extend(connection.execute(query).mappings().all())

    answer_ids = [row["answer_id"] for row in answer_rows]
    if not answer_ids:
        answer_ids = []

    user_rows = connection.execute(
        sa.select(users.c.id, users.c.full_name, users.c.role)
    ).mappings().all()
    user_by_id = {row["id"]: row for row in user_rows}

    manual_names = defaultdict(set)
    manual_evidence = set()
    for row in connection.execute(
        sa.select(logs.c.actor_user_id, logs.c.action, logs.c.details, logs.c.created_at)
        .where(logs.c.action.in_(list(MANUAL_ACTIONS)))
    ).mappings().all():
        details = _as_mapping(row["details"])
        ids = []
        if row["action"] == "subjective_answers_bulk_graded":
            ids = [_integer(value) for value in (details.get("answer_ids") or [])]
        else:
            ids = [_integer(details.get("answer_id"))]
        actor = user_by_id.get(row["actor_user_id"])
        if not actor or str(actor["role"]).lower() != "examiner":
            continue
        name = (actor["full_name"] or "").strip()
        for answer_id in ids:
            if answer_id in answer_ids:
                manual_evidence.add(answer_id)
                if name:
                    manual_names[answer_id].add(name)

    for offset in range(0, len(answer_ids), 500):
        batch = answer_ids[offset:offset + 500]
        for row in connection.execute(
            sa.select(revisions.c.answer_id, revisions.c.revised_by)
            .where(revisions.c.answer_id.in_(batch))
        ).mappings().all():
            actor = user_by_id.get(row["revised_by"])
            if actor and str(actor["role"]).lower() == "examiner":
                manual_evidence.add(row["answer_id"])
                name = (actor["full_name"] or "").strip()
                if name:
                    manual_names[row["answer_id"]].add(name)

    answers_to_update = []
    sources_by_session = defaultdict(set)
    examiner_names_by_session = defaultdict(set)
    unattributed_subjective_by_session = defaultdict(bool)

    for row in answer_rows:
        answer_id = row["answer_id"]
        session_id = row["session_id"]
        question_type = str(row["question_type"])
        has_response = bool(
            (row["answer_text"] and row["answer_text"].strip())
            or row["has_image_data"]
            or row["image_path"]
        )
        current_source = row["evaluation_source"]
        current_name = (row["evaluated_by_name"] or "").strip()
        manual = (
            answer_id in manual_evidence
            or current_source == "examiner"
            or row["examiner_feedback"] is not None
            or row["image_annotations"] is not None
            or row["rubric_scores"] is not None
        )

        if question_type in OBJECTIVE_TYPES:
            source = "automatic"
            evaluator_name = "Automatic scoring"
        elif manual:
            source = "examiner"
            names = manual_names.get(answer_id) or set()
            if current_source == "examiner" and current_name:
                names.add(current_name)
            evaluator_name = ", ".join(sorted(names)) if names else (current_name or "Examiner")
        else:
            ai_marks_match = _same_marks(row["ai_suggested_marks"], row["awarded_marks"])
            ai_evidence = (
                ai_marks_match
                and (
                    row["ai_job_status"] == "completed"
                    or current_source == "ai"
                )
            )
            if has_response and ai_evidence:
                source = "ai"
                evaluator_name = "ExamGuard AI"
            elif current_source in {"ai", "examiner", "automatic"}:
                source = current_source
                evaluator_name = current_name or (
                    "ExamGuard AI" if source == "ai"
                    else "Automatic scoring" if source == "automatic"
                    else "Examiner"
                )
            else:
                source = None
                evaluator_name = None
                if has_response:
                    unattributed_subjective_by_session[session_id] = True

        if source:
            sources_by_session[session_id].add(source)
            if source == "examiner" and evaluator_name:
                examiner_names_by_session[session_id].update(
                    name.strip() for name in evaluator_name.split(",") if name.strip()
                )
            answers_to_update.append({
                "_answer_id": answer_id,
                "_evaluation_source": source,
                "_evaluated_by_name": evaluator_name,
                "_evaluated_at": row["evaluated_at"] or result_by_session[session_id]["evaluated_at"],
            })

    if answers_to_update:
        connection.execute(
            sa.update(answers)
            .where(answers.c.id == sa.bindparam("_answer_id"))
            .values(
                evaluation_source=sa.bindparam("_evaluation_source"),
                evaluated_by_name=sa.bindparam("_evaluated_by_name"),
                evaluated_at=sa.bindparam("_evaluated_at"),
            ),
            answers_to_update,
        )

    results_to_update = []
    for session_id, result_row in result_by_session.items():
        sources = sources_by_session.get(session_id, set())
        names = sorted(examiner_names_by_session.get(session_id, set()))
        if sources == {"ai", "examiner"} or {"ai", "examiner"}.issubset(sources):
            evaluation_type = "mixed"
            evaluator_name = "ExamGuard AI + " + ", ".join(names or ["Examiner"])
        elif "examiner" in sources and "ai" not in sources:
            evaluation_type = "examiner"
            evaluator_name = ", ".join(names or ["Examiner"])
        elif "ai" in sources and "examiner" not in sources:
            if unattributed_subjective_by_session.get(session_id):
                evaluation_type = "unknown"
                evaluator_name = "Not recorded"
            else:
                evaluation_type = "ai"
                evaluator_name = "ExamGuard AI"
        elif sources == {"automatic"}:
            evaluation_type = "automatic"
            evaluator_name = "Automatic scoring"
        else:
            evaluation_type = "unknown"
            evaluator_name = "Not recorded"
        results_to_update.append({
            "_result_id": result_row["id"],
            "_evaluation_type": evaluation_type,
            "_evaluator_name": evaluator_name,
        })

    if results_to_update:
        connection.execute(
            sa.update(results)
            .where(results.c.id == sa.bindparam("_result_id"))
            .values(
                evaluation_type=sa.bindparam("_evaluation_type"),
                evaluator_name=sa.bindparam("_evaluator_name"),
            ),
            results_to_update,
        )

    return {
        "results_updated": len(results_to_update),
        "answers_updated": len(answers_to_update),
        "results_total": int(total_results or 0),
        "eligible_results": len(result_rows),
    }
