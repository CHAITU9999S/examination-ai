
import json
from datetime import datetime

from sqlalchemy import and_, or_
from fastapi import HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models import (
    AdminActivityLog,
    AIGradingJob,
    Answer,
    AnswerMarkRevision,
    Exam,
    ExamQuestion,
    ExamSession,
    Option,
    QuestionBank,
    Result,
    User,
)
from app.services.subjective_grading import auto_generate_ai_suggestions
from app.services.exam_marks import get_question_maximum_marks, get_question_negative_marks
from app.services.result_publication import maybe_publish_exam_results


# ==========================================
# QUESTION TYPES
# ==========================================

OBJECTIVE_QUESTION_TYPES = {
    "MCQ",
    "multi_select",
}

SUBJECTIVE_QUESTION_TYPES = {
    "short_answer",
    "long_answer",
    "image_upload",
}


# ==========================================
# HELPERS
# ==========================================

def _value(value):
    """Convert an enum value to its underlying value."""

    return getattr(value, "value", value)


def _get_session_or_404(
    db: Session,
    session_id: int,
):
    """Retrieve an examination session."""

    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination session not found.",
        )

    return session


def _get_session_question_ids(
    db: Session,
    session: ExamSession,
):
    """Retrieve the exact questions selected for this session."""

    if session.selected_question_ids is not None:
        question_ids = session.selected_question_ids

        if (
            not isinstance(question_ids, list)
            or not question_ids
            or any(
                isinstance(question_id, bool)
                or not isinstance(question_id, int)
                or question_id <= 0
                for question_id in question_ids
            )
            or len(question_ids) != len(set(question_ids))
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The saved examination question selection is invalid.",
            )

        return question_ids

    # Compatibility fallback for sessions created before
    # selected_question_ids was populated.
    assignments = db.query(ExamQuestion).filter(
        ExamQuestion.exam_id == session.exam_id,
    ).order_by(
        ExamQuestion.question_order.asc(),
        ExamQuestion.id.asc(),
    ).all()

    if not assignments:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No questions are assigned to this examination.",
        )

    return [
        assignment.question_id
        for assignment in assignments
    ]


def _parse_selected_option_ids(answer_text):
    """Safely parse objective answers stored as JSON option IDs."""

    if not isinstance(answer_text, str):
        return None

    try:
        selected_ids = json.loads(answer_text)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(selected_ids, list) or not selected_ids:
        return None

    if any(
        isinstance(option_id, bool)
        or not isinstance(option_id, int)
        or option_id <= 0
        for option_id in selected_ids
    ):
        return None

    if len(selected_ids) != len(set(selected_ids)):
        return None

    return selected_ids


# ==========================================
# OBJECTIVE ANSWER EVALUATION
# ==========================================

def evaluate_objective_answer(
    db: Session,
    question: QuestionBank,
    answer: Answer | None,
    exam: Exam | None = None,
    options: list[Option] | None = None,
    session: ExamSession | None = None,
):
    """
    Automatically evaluate one MCQ or multi-select answer.

    Correct answers receive full marks.
    Incorrect answers receive negative marks when configured.
    Unanswered questions receive zero marks.
    """

    question_type = _value(question.question_type)

    if question_type not in OBJECTIVE_QUESTION_TYPES:
        raise ValueError(
            "Only MCQ and multi-select questions can be "
            "automatically evaluated."
        )

    if answer is None or not (answer.answer_text and answer.answer_text.strip()):
        return 0.0

    if session is None:
        session = db.query(ExamSession).filter(
            ExamSession.id == answer.session_id,
        ).first()
    if exam is None:
        exam = (
            db.query(Exam).filter(Exam.id == session.exam_id).first()
            if session is not None else None
        )

    negative_marks = get_question_negative_marks(exam, question)

    selected_ids = _parse_selected_option_ids(
        answer.answer_text,
    )

    if selected_ids is None:
        return -negative_marks

    if options is None:
        options = db.query(Option).filter(
            Option.question_id == question.id,
        ).all()

    if not options:
        raise ValueError(
            f"Question {question.id} has no answer options."
        )

    valid_option_ids = {
        option.id
        for option in options
    }

    correct_option_ids = {
        option.id
        for option in options
        if option.is_correct
    }

    if not correct_option_ids:
        raise ValueError(
            f"Question {question.id} has no correct option configured."
        )

    if not set(selected_ids).issubset(valid_option_ids):
        is_correct = False

    elif question_type == "MCQ":
        is_correct = (
            len(selected_ids) == 1
            and set(selected_ids) == correct_option_ids
        )

    else:
        is_correct = (
            set(selected_ids) == correct_option_ids
        )

    if is_correct:
        return get_question_maximum_marks(exam, question, session=session)

    return -negative_marks


# ==========================================
# EVALUATE ALL OBJECTIVE ANSWERS
# ==========================================

def evaluate_objective_answers(
    db: Session,
    session_id: int,
):
    """
    Evaluate every objective question in a submitted session.

    Missing objective answers receive zero marks.
    """

    session = _get_session_or_404(
        db,
        session_id,
    )

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted examination sessions can be evaluated.",
        )

    question_ids = _get_session_question_ids(
        db,
        session,
    )

    questions = db.query(QuestionBank).filter(
        QuestionBank.id.in_(question_ids),
    ).all()

    question_map = {
        question.id: question
        for question in questions
    }

    if len(question_map) != len(question_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="One or more examination questions could not be found.",
        )

    answers = db.query(Answer).filter(
        Answer.session_id == session_id,
        Answer.question_id.in_(question_ids),
    ).all()

    answer_map = {
        answer.question_id: answer
        for answer in answers
    }
    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    objective_question_ids = [
        question_id for question_id in question_ids
        if question_map.get(question_id) is not None
        and _value(question_map[question_id].question_type) in OBJECTIVE_QUESTION_TYPES
    ]
    option_rows = db.query(Option).filter(
        Option.question_id.in_(objective_question_ids or {-1})
    ).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)

    evaluated_count = 0

    try:
        for question_id in question_ids:
            question = question_map[question_id]

            if _value(question.question_type) not in OBJECTIVE_QUESTION_TYPES:
                continue

            answer = answer_map.get(question_id)

            awarded_marks = evaluate_objective_answer(


                db,


                question,


                answer,


                exam=exam,


                options=options_by_question.get(question_id, []),
                session=session,
            )

            if answer is not None:
                answer.awarded_marks = awarded_marks

            evaluated_count += 1

        db.commit()

        return {
            "session_id": session_id,
            "evaluated_objective_questions": evaluated_count,
            "message": "Objective answers evaluated successfully.",
        }

    except (ValueError, SQLAlchemyError):
        db.rollback()
        raise


# ==========================================
# RESULT CALCULATION
# ==========================================

def calculate_session_result(
    db: Session,
    session_id: int,
):
    """
    Calculate and save the final examination result.

    Result finalization waits until every answered subjective
    question has received marks.

    Unanswered questions receive zero marks.
    """

    session = _get_session_or_404(
        db,
        session_id,
    )

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The examination must be submitted before result calculation.",
        )

    question_ids = _get_session_question_ids(
        db,
        session,
    )

    questions = db.query(QuestionBank).filter(
        QuestionBank.id.in_(question_ids),
    ).all()

    question_map = {
        question.id: question
        for question in questions
    }

    if len(question_map) != len(question_ids):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="One or more examination questions could not be found.",
        )

    answers = db.query(Answer).filter(
        Answer.session_id == session_id,
        Answer.question_id.in_(question_ids),
    ).all()

    answer_map = {
        answer.question_id: answer
        for answer in answers
    }
    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    if exam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Examination not found.")
    objective_question_ids = [
        question_id for question_id in question_ids
        if question_map.get(question_id) is not None
        and _value(question_map[question_id].question_type) in OBJECTIVE_QUESTION_TYPES
    ]
    option_rows = db.query(Option).filter(
        Option.question_id.in_(objective_question_ids or {-1})
    ).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)

    # Persist zero-mark rows for questions the student left unanswered.
    # Every question then has a finalized mark and can appear consistently
    # in Examiner/Admin reports and in the student's published paper.
    for question_id in question_ids:
        if question_id not in answer_map:
            unanswered = Answer(
                session_id=session_id,
                question_id=question_id,
                awarded_marks=0.0,
            )
            db.add(unanswered)
            answer_map[question_id] = unanswered

    pending_subjective = []

    try:
        # Calculate objective answers first.
        for question_id in question_ids:
            question = question_map[question_id]
            question_type = _value(question.question_type)

            if question_type in OBJECTIVE_QUESTION_TYPES:
                answer = answer_map.get(question_id)

                awarded_marks = evaluate_objective_answer(


                    db,


                    question,


                    answer,


                    exam=exam,


                    options=options_by_question.get(question_id, []),
                session=session,
            )

                if answer is not None:
                    answer.awarded_marks = awarded_marks
                    if answer.evaluation_source is None:
                        answer.evaluation_source = "automatic"
                        answer.evaluated_by_name = "Automatic scoring"
                        answer.evaluated_at = datetime.utcnow()

            elif question_type in SUBJECTIVE_QUESTION_TYPES:
                answer = answer_map.get(question_id)

                # Timer-only answer rows are still unanswered. They must
                # receive zero rather than blocking result publication.
                has_response = bool(
                    answer is not None
                    and (
                        (answer.answer_text and answer.answer_text.strip())
                        or answer.image_data
                    )
                )
                if answer is not None and not has_response:
                    answer.awarded_marks = 0.0
                elif has_response and answer.awarded_marks is None:
                    pending_subjective.append(question_id)

            else:
                raise ValueError(
                    f"Unsupported question type: {question_type}"
                )

        # Do not publish an incomplete result.
        if pending_subjective:
            db.commit()

            return {
                "session_id": session_id,
                "status": "pending_subjective_grading",
                "pending_question_ids": pending_subjective,
                "message": (
                    "Some subjective answers still require grading."
                ),
            }

        # Total marks include the configured maximum for every selected question.
        total_marks = sum(
            get_question_maximum_marks(exam, question_map[question_id], session=session)
            for question_id in question_ids
        )

        # Unanswered questions contribute zero.
        obtained_marks = sum(
            float(answer_map[question_id].awarded_marks or 0)
            for question_id in question_ids
            if question_id in answer_map
        )

        percentage = (
            (obtained_marks / total_marks) * 100
            if total_marks > 0
            else 0.0
        )

        # Persist the complete per-question breakdown with the final result.
        question_scores = []
        for question_id in question_ids:
            question = question_map[question_id]
            answer = answer_map.get(question_id)
            question_type = _value(question.question_type)
            if answer is None:
                grading_status = "unanswered"
                awarded = 0.0
            else:
                awarded = float(answer.awarded_marks or 0)
                grading_status = (
                    "graded"
                    if question_type in SUBJECTIVE_QUESTION_TYPES
                    else "evaluated"
                )

            question_scores.append({
                "question_id": question_id,
                "question_type": question_type,
                "maximum_marks": get_question_maximum_marks(exam, question, session=session),
                "awarded_marks": awarded,
                "status": grading_status,
            })

        # Resolve legacy human grading from the audit trail before considering
        # AI mark equality. An Examiner may approve the exact AI-suggested mark;
        # equal numbers alone must never be mistaken for AI-finalized marks.
        session_answers = [
            answer for answer in answer_map.values()
            if answer is not None and answer.awarded_marks is not None
        ]
        answer_ids = [answer.id for answer in session_answers]
        manual_names_by_answer = {}
        manual_answer_ids = set()
        if answer_ids:
            single_answer_actions = (
                "subjective_answer_marked",
                "ai_suggested_marks_human_approved",
            )
            manual_logs = db.query(AdminActivityLog).filter(
                AdminActivityLog.action.in_((*single_answer_actions, "subjective_answers_bulk_graded")),
                or_(
                    and_(
                        AdminActivityLog.action.in_(single_answer_actions),
                        AdminActivityLog.details["answer_id"].as_integer().in_(answer_ids),
                    ),
                    and_(
                        AdminActivityLog.action == "subjective_answers_bulk_graded",
                        AdminActivityLog.details["session_id"].as_integer() == session_id,
                    ),
                ),
            ).all()
            actor_ids = {log.actor_user_id for log in manual_logs}
            revisions = db.query(AnswerMarkRevision).filter(
                AnswerMarkRevision.answer_id.in_(answer_ids),
            ).all()
            actor_ids.update(revision.revised_by for revision in revisions)
            actors = {
                user.id: user
                for user in db.query(User).filter(User.id.in_(actor_ids or {-1})).all()
            }

            def record_manual_evidence(answer_id, actor_id):
                actor = actors.get(actor_id)
                if actor is None or _value(actor.role) != "examiner":
                    return
                manual_answer_ids.add(answer_id)
                name = (actor.full_name or "").strip()
                if name:
                    manual_names_by_answer.setdefault(answer_id, set()).add(name)

            for log in manual_logs:
                details = log.details if isinstance(log.details, dict) else {}
                if log.action == "subjective_answers_bulk_graded":
                    logged_answer_ids = details.get("answer_ids") or []
                else:
                    logged_answer_ids = [details.get("answer_id")]
                for logged_answer_id in logged_answer_ids:
                    try:
                        logged_answer_id = int(logged_answer_id)
                    except (TypeError, ValueError):
                        continue
                    if logged_answer_id in answer_ids:
                        record_manual_evidence(logged_answer_id, log.actor_user_id)
            for revision in revisions:
                record_manual_evidence(revision.answer_id, revision.revised_by)

        completed_ai_answer_ids = {
            job.answer_id
            for job in db.query(AIGradingJob).filter(
                AIGradingJob.answer_id.in_(answer_ids or {-1}),
                AIGradingJob.status == "completed",
            ).all()
        }

        sources = set()
        examiner_names = set()
        unattributed_subjective = False
        for question_id in question_ids:
            answer = answer_map.get(question_id)
            if answer is None or answer.awarded_marks is None:
                continue
            question_type = _value(question_map[question_id].question_type)
            has_response = bool(
                (answer.answer_text and answer.answer_text.strip())
                or answer.image_data
                or answer.image_path
            )

            if question_type in OBJECTIVE_QUESTION_TYPES:
                source = "automatic"
                evaluator_name = "Automatic scoring"
            else:
                manual = (
                    answer.id in manual_answer_ids
                    or answer.evaluation_source == "examiner"
                    or answer.examiner_feedback is not None
                    or answer.rubric_scores is not None
                    or answer.image_annotations is not None
                )
                if manual:
                    source = "examiner"
                    names = manual_names_by_answer.get(answer.id) or set()
                    if answer.evaluated_by_name and answer.evaluation_source == "examiner":
                        names.add(answer.evaluated_by_name)
                    evaluator_name = ", ".join(sorted(names)) if names else (
                        answer.evaluated_by_name or "Examiner"
                    )
                else:
                    ai_marks_match = (
                        answer.ai_suggested_marks is not None
                        and abs(float(answer.ai_suggested_marks) - float(answer.awarded_marks)) < 0.0001
                    )
                    ai_finalized = (
                        has_response
                        and ai_marks_match
                        and (
                            answer.id in completed_ai_answer_ids
                            or answer.evaluation_source == "ai"
                        )
                    )
                    if ai_finalized:
                        source = "ai"
                        evaluator_name = "ExamGuard AI"
                    else:
                        source = None
                        evaluator_name = None
                        if has_response:
                            unattributed_subjective = True

            if source:
                answer.evaluation_source = source
                answer.evaluated_by_name = evaluator_name
                answer.evaluated_at = answer.evaluated_at or datetime.utcnow()
                sources.add(source)
                if source == "examiner":
                    examiner_names.update(
                        name.strip() for name in evaluator_name.split(",") if name.strip()
                    )

        if "ai" in sources and "examiner" in sources:
            evaluation_type = "mixed"
            evaluator_name = "ExamGuard AI + " + ", ".join(sorted(examiner_names or {"Examiner"}))
        elif "examiner" in sources:
            evaluation_type = "examiner"
            evaluator_name = ", ".join(sorted(examiner_names or {"Examiner"}))
        elif "ai" in sources and not unattributed_subjective:
            evaluation_type = "ai"
            evaluator_name = "ExamGuard AI"
        elif sources == {"automatic"}:
            evaluation_type = "automatic"
            evaluator_name = "Automatic scoring"
        else:
            evaluation_type = "unknown"
            evaluator_name = "Not recorded"

        result = db.query(Result).filter(
            Result.session_id == session_id,
        ).with_for_update().first()

        if result is None:
            result = Result(
                session_id=session_id,
                total_marks=total_marks,
                obtained_marks=obtained_marks,
                percentage=percentage,
                question_scores=question_scores,
                evaluated_at=datetime.utcnow(),
                evaluation_type=evaluation_type,
                evaluator_name=evaluator_name,
            )

            db.add(result)

        else:
            result.total_marks = total_marks
            result.obtained_marks = obtained_marks
            result.percentage = percentage
            result.question_scores = question_scores
            result.evaluated_at = datetime.utcnow()
            result.evaluation_type = evaluation_type
            result.evaluator_name = evaluator_name

        db.commit()
        db.refresh(result)

        return {
            "session_id": session_id,
            "status": "evaluated",
            "total_marks": result.total_marks,
            "obtained_marks": result.obtained_marks,
            "percentage": result.percentage,
            "question_scores": result.question_scores,
            "message": "Examination result calculated successfully.",
        }

    except (ValueError, SQLAlchemyError):
        db.rollback()
        raise


# ==========================================
# COMPLETE EVALUATION WORKFLOW
# ==========================================

def evaluate_exam_session(
    db: Session,
    session_id: int,
):
    """
    Run objective evaluation followed by result calculation.
    """

    objective_result = evaluate_objective_answers(
        db,
        session_id,
    )

    ai_grading = auto_generate_ai_suggestions(
        db,
        session_id,
    )

    result = calculate_session_result(
        db,
        session_id,
    )

    session = _get_session_or_404(db, session_id)
    publication = maybe_publish_exam_results(db, session.exam_id)

    return {
        "objective_evaluation": objective_result,
        "ai_grading": ai_grading,
        "result": result,
        "publication": publication,
    }
