import json
import math
import mimetypes
import os
from datetime import datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, defer, selectinload

from app.database import get_db
from app.dependencies import get_current_user
from app.models import AdminActivityLog, Answer, AnswerMarkRevision, Exam, ExamAssignment, ExamPaperMarkRevision, ExamQuestion, ExamSession, ProctorEvent, QuestionBank, Result, User
from app.services.evaluation_service import (
    calculate_session_result,
    evaluate_objective_answers,
)
from app.services.subjective_grading import (
    approve_subjective_marks,
    generate_ai_grading_suggestion,
)
from app.services.exam_marks import get_question_maximum_marks
from app.services.proctoring_service import PAUSE_EVENT_TYPES, build_pause_report
from app.services.result_publication import maybe_publish_exam_results


router = APIRouter(
    prefix="/grading",
    tags=["Exam Grading"],
)


class RubricScore(BaseModel):
    criterion: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    max_marks: float = Field(gt=0, allow_inf_nan=False)
    awarded_marks: float = Field(ge=0, allow_inf_nan=False)


class ImageAnnotation(BaseModel):
    annotation_type: Literal["highlight", "comment"]
    x: float = Field(ge=0, le=100, allow_inf_nan=False)
    y: float = Field(ge=0, le=100, allow_inf_nan=False)
    width: float = Field(default=0, ge=0, le=100, allow_inf_nan=False)
    height: float = Field(default=0, ge=0, le=100, allow_inf_nan=False)
    text: str = Field(min_length=1, max_length=500)


class ManualGradeSubmission(BaseModel):
    awarded_marks: float = Field(
        ge=0,
        allow_inf_nan=False,
    )
    examiner_feedback: str | None = Field(default=None, max_length=5000)
    image_annotations: list[ImageAnnotation] = Field(
        default_factory=list,
        max_length=50,
    )
    rubric_scores: list[RubricScore] = Field(
        default_factory=list,
        max_length=30,
    )


class BulkGradeItem(ManualGradeSubmission):
    answer_id: int = Field(gt=0)


class BulkGradeSubmission(BaseModel):
    grades: list[BulkGradeItem] = Field(min_length=1, max_length=200)


class PublishResultRequest(BaseModel):
    grade: str | None = Field(default=None, max_length=20)


def require_examiner_or_admin(user: User):
    """Allow active examiners and administrators to view grading information."""

    role = getattr(user.role, "value", user.role)

    if not user.is_active or role not in {"examiner", "admin"}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only active examiners and administrators can access grading.",
        )


def require_active_examiner(user: User):
    """Only the active examiner role may change marks or publish results."""

    role = getattr(user.role, "value", user.role)

    if not user.is_active or role != "examiner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the examination's active Examiner can change marks or publish results.",
        )


def _exam_attribution(exam: Exam, student_id: int, db: Session) -> dict:
    creator = db.query(User).filter(User.id == exam.created_by).first()
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam.id,
        ExamAssignment.student_id == student_id,
    ).first()
    assigner = (
        db.query(User).filter(User.id == assignment.assigned_by).first()
        if assignment is not None else None
    )
    return {
        "creator_name": creator.full_name if creator else "Unknown",
        "creator_role": creator.role if creator else None,
        "assigned_by_name": assigner.full_name if assigner else "Unknown",
        "assigned_by_role": assigner.role if assigner else None,
    }


def _exam_attribution_batch(pairs: list[tuple[Exam, int]], db: Session) -> dict:
    """Resolve creator and assignment attribution for many review rows in a few queries."""
    exam_by_id = {exam.id: exam for exam, _ in pairs}
    pair_keys = {(exam.id, student_id) for exam, student_id in pairs}
    creator_ids = {exam.created_by for exam, _ in pairs if exam.created_by is not None}
    creators = {
        user.id: user for user in db.query(User).filter(User.id.in_(creator_ids or {-1})).all()
    }
    assignments_by_pair = {}
    exam_ids = {exam_id for exam_id, _ in pair_keys}
    student_ids = {student_id for _, student_id in pair_keys}
    if exam_ids and student_ids:
        assignments = db.query(ExamAssignment).filter(
            ExamAssignment.exam_id.in_(exam_ids),
            ExamAssignment.student_id.in_(student_ids),
        ).order_by(ExamAssignment.id.asc()).all()
        for assignment in assignments:
            key = (assignment.exam_id, assignment.student_id)
            if key in pair_keys:
                assignments_by_pair.setdefault(key, assignment)

    assigner_ids = {
        assignment.assigned_by
        for assignment in assignments_by_pair.values()
        if assignment.assigned_by is not None
    }
    assigners = {
        user.id: user for user in db.query(User).filter(User.id.in_(assigner_ids or {-1})).all()
    }
    output = {}
    for exam_id, student_id in pair_keys:
        exam = exam_by_id[exam_id]
        assignment = assignments_by_pair.get((exam_id, student_id))
        creator = creators.get(exam.created_by)
        assigner = assigners.get(assignment.assigned_by) if assignment else None
        output[(exam_id, student_id)] = {
            "creator_name": creator.full_name if creator else "Unknown",
            "creator_role": creator.role if creator else None,
            "assigned_by_name": assigner.full_name if assigner else "Unknown",
            "assigned_by_role": assigner.role if assigner else None,
        }
    return output


def get_visible_exam(
    exam_id: int,
    current_user: User,
    db: Session,
):
    """Find an exam that this staff member is allowed to view."""

    exam = db.query(Exam).filter(
        Exam.id == exam_id,
    ).first()

    if exam is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam not found.",
        )

    role = getattr(current_user.role, "value", current_user.role)

    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own examinations.",
        )

    return exam


def get_authorized_exam(
    exam_id: int,
    current_user: User,
    db: Session,
):
    """Find an exam this staff member is allowed to change."""

    role = getattr(current_user.role, "value", current_user.role)
    if role != "examiner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only an Examiner can change marks or publish examination results.",
        )

    exam = get_visible_exam(exam_id, current_user, db)

    if exam.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only change marks for examinations you created.",
        )

    return exam


@router.get("/sessions/{session_id}/face-photo")
def get_session_face_photo(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Serve the candidate's captured still photo to authorized exam staff."""
    require_examiner_or_admin(current_user)
    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()
    if session is None:
        raise HTTPException(status_code=404, detail="Examination session not found.")
    get_visible_exam(session.exam_id, current_user, db)
    if not session.face_capture_data:
        raise HTTPException(status_code=404, detail="No face capture is available for this session.")
    return Response(
        content=session.face_capture_data,
        media_type=session.face_capture_mime_type or "image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


def _validate_rubric_scores(question, rubric_scores, awarded_marks, question_maximum):
    """Validate a per-criterion rubric and ensure its total matches final marks."""
    if not rubric_scores:
        return None

    criterion_names = [item.criterion.strip().casefold() for item in rubric_scores]
    if len(criterion_names) != len(set(criterion_names)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rubric criteria must be unique.",
        )

    maximum_total = sum(float(item.max_marks) for item in rubric_scores)
    awarded_total = sum(float(item.awarded_marks) for item in rubric_scores)
    if not math.isclose(maximum_total, float(question_maximum), rel_tol=0, abs_tol=0.01):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Rubric maximum marks must add up to the question's maximum marks.",
        )

    for item in rubric_scores:
        if item.awarded_marks > item.max_marks:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Rubric marks for '{item.criterion}' exceed its maximum.",
            )

    if not math.isclose(awarded_total, float(awarded_marks), rel_tol=0, abs_tol=0.01):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The sum of rubric marks must equal the final awarded marks.",
        )

    return [item.model_dump() for item in rubric_scores]


def _record_mark_revision(
    db: Session,
    answer: Answer,
    new_marks: float,
    new_feedback: str | None,
    revised_by: int,
):
    """Record mark changes while allowing three total evaluations per answer."""

    if answer.awarded_marks is None:
        return 0

    revision_count = db.query(AnswerMarkRevision).filter(
        AnswerMarkRevision.answer_id == answer.id
    ).count()

    # The actual limit is enforced once per student's entire paper below.
    # Per-answer rows are an audit trail only and must not impose their own cap.
    db.add(AnswerMarkRevision(
        answer_id=answer.id,
        revision_number=revision_count + 1,
        previous_marks=float(answer.awarded_marks),
        new_marks=float(new_marks),
        previous_feedback=answer.examiner_feedback,
        new_feedback=new_feedback,
        revised_by=revised_by,
    ))
    db.add(AdminActivityLog(
        actor_user_id=revised_by,
        action="answer_mark_revised",
        details={
            "answer_id": answer.id,
            "revision_number": revision_count + 1,
            "previous_marks": float(answer.awarded_marks),
            "new_marks": float(new_marks),
        },
    ))
    return revision_count + 1


def _paper_marks_snapshot(db: Session, session: ExamSession) -> list[dict]:
    """Capture every question's current marks for a paper-level revision record."""
    question_ids = list(session.selected_question_ids or [])
    if not question_ids:
        question_ids = [
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.exam_id == session.exam_id
            ).order_by(ExamQuestion.question_order.asc(), ExamQuestion.id.asc()).all()
        ]
    questions = db.query(QuestionBank).filter(QuestionBank.id.in_(question_ids or [-1])).all()
    question_by_id = {question.id: question for question in questions}
    answers = db.query(Answer).filter(Answer.session_id == session.id).all()
    answer_by_question = {answer.question_id: answer for answer in answers}
    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    snapshot = []
    for question_id in question_ids:
        question = question_by_id.get(question_id)
        if question is None:
            continue
        answer = answer_by_question.get(question_id)
        snapshot.append({
            "question_id": question_id,
            "maximum_marks": get_question_maximum_marks(exam, question) if exam else None,
            "awarded_marks": float(answer.awarded_marks) if answer is not None and answer.awarded_marks is not None else None,
            "answer_id": answer.id if answer is not None else None,
        })
    return snapshot


def _assert_paper_revision_available(session: ExamSession) -> None:
    if int(session.mark_revision_count or 0) >= 3:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The three allowed mark revisions for this student's examination paper have been used.",
        )


def _record_paper_revision(
    db: Session,
    session: ExamSession,
    revised_by: int,
    revision_type: str,
) -> int:
    """Record one paper-wide revision/finalization and its complete mark snapshot."""
    _assert_paper_revision_available(session)
    revision_number = int(session.mark_revision_count or 0) + 1
    session.mark_revision_count = revision_number
    db.flush()
    db.add(ExamPaperMarkRevision(
        session_id=session.id,
        revision_number=revision_number,
        revision_type=revision_type,
        marks_snapshot=_paper_marks_snapshot(db, session),
        changed_by=revised_by,
    ))
    db.add(AdminActivityLog(
        actor_user_id=revised_by,
        action="examination_result_revised" if revision_type == "examiner_revision" else "examination_result_examiner_finalized",
        details={
            "session_id": session.id,
            "exam_id": session.exam_id,
            "revision_number": revision_number,
            "revision_type": revision_type,
        },
    ))
    return revision_number


def _complete_manual_result_update(
    db: Session,
    session: ExamSession,
    current_user: User,
    was_already_finalized: bool,
    result_payload: dict,
):
    """Apply paper-level revision accounting and trigger cohort publication."""
    if result_payload.get("status") == "evaluated":
        if was_already_finalized:
            _record_paper_revision(db, session, current_user.id, "examiner_revision")
        elif int(session.mark_revision_count or 0) == 0:
            # If the Examiner completes the paper before any AI finalization,
            # that initial Examiner finalization consumes revision one.
            _record_paper_revision(db, session, current_user.id, "examiner_initial_finalization")
        db.commit()
        maybe_publish_exam_results(db, session.exam_id)
    return result_payload


def _get_submitted_answer_context(
    answer_id: int,
    current_user: User,
    db: Session,
    allow_read_only_admin: bool = False,
):
    """Load and authorize an answer from a submitted examination."""

    answer = db.query(Answer).filter(
        Answer.id == answer_id,
    ).first()

    if answer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Answer not found.",
        )

    session = db.query(ExamSession).filter(
        ExamSession.id == answer.session_id,
    ).first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam session not found.",
        )

    if allow_read_only_admin:
        exam = get_visible_exam(session.exam_id, current_user, db)
    else:
        exam = get_authorized_exam(session.exam_id, current_user, db)

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted examination answers can be graded.",
        )

    question = db.query(QuestionBank).filter(
        QuestionBank.id == answer.question_id,
    ).first()

    if question is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Question not found.",
        )

    return answer, session, exam, question


@router.get("/pending")
def get_all_pending_subjective_answers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List pending subjective answers for exams visible to this staff member."""
    require_examiner_or_admin(current_user)

    query = db.query(
        Answer,
        ExamSession,
        QuestionBank,
        Exam,
        Result,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data),
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).join(
        ExamSession,
        Answer.session_id == ExamSession.id,
    ).join(
        QuestionBank,
        Answer.question_id == QuestionBank.id,
    ).join(
        Exam,
        ExamSession.exam_id == Exam.id,
    ).outerjoin(
        Result,
        Result.session_id == ExamSession.id,
    ).filter(
        ExamSession.status.in_(("submitted", "auto_submitted")),
        QuestionBank.question_type.in_([
            "short_answer",
            "long_answer",
            "image_upload",
        ]),
        Answer.awarded_marks.is_(None),
    )

    query = query.filter(Exam.created_by == current_user.id)

    rows = query.order_by(
        ExamSession.submitted_at.asc(),
        Answer.id.asc(),
    ).all()

    attribution_by_pair = _exam_attribution_batch(
        [(exam, session.student_id) for answer, session, question, exam, result, face_photo_available in rows],
        db,
    )
    return {
        "total_pending": len(rows),
        "answers": [
            {
                "answer_id": answer.id,
                "session_id": session.id,
                "student_id": session.student_id,
                "exam_id": exam.id,
                "exam_title": exam.title,
                **attribution_by_pair[(exam.id, session.student_id)],
                "question_id": question.id,
                "question_text": question.question_text,
                "question_type": getattr(
                    question.question_type,
                    "value",
                    question.question_type,
                ),
                "difficulty": question.difficulty,
                "expected_answer": question.expected_answer,
                "model_answer_text": question.model_answer_text,
                "answer_text": answer.answer_text,
                "image_path": answer.image_path,
                "image_url": (
                    f"/grading/answers/{answer.id}/image"
                    if answer.image_path
                    else None
                ),
                "thumbnail_url": (
                    f"/grading/answers/{answer.id}/image?thumbnail=true"
                    if answer.image_path
                    else None
                ),
                "marks": get_question_maximum_marks(exam, question),
                "maximum_marks": get_question_maximum_marks(exam, question),
                "awarded_marks": answer.awarded_marks,
                "result_published": bool(result and result.is_published),
                "ai_suggested_marks": answer.ai_suggested_marks,
                "ai_justification": answer.ai_justification,
                "ai_matched_points": answer.ai_matched_points or [],
                "ai_missed_points": answer.ai_missed_points or [],
                "ai_model": answer.ai_model,
                "examiner_feedback": answer.examiner_feedback,
                "image_annotations": answer.image_annotations or [],
                "rubric_scores": answer.rubric_scores or [],
                "ai_suggestion_generated_at": answer.ai_suggestion_generated_at,
                "submitted_at": session.submitted_at,
                "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
            }
            for answer, session, question, exam, result, face_photo_available in rows
        ],
    }


@router.get("/exams/{exam_id}/pending")
def get_pending_subjective_answers(
    exam_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List submitted subjective answers awaiting examiner grading."""

    require_examiner_or_admin(current_user)

    exam = get_visible_exam(
        exam_id,
        current_user,
        db,
    )

    rows = db.query(
        Answer,
        ExamSession,
        QuestionBank,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data),
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).join(
        ExamSession,
        Answer.session_id == ExamSession.id,
    ).join(
        QuestionBank,
        Answer.question_id == QuestionBank.id,
    ).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.status.in_(("submitted", "auto_submitted")),
        QuestionBank.question_type.in_([
            "short_answer",
            "long_answer",
            "image_upload",
        ]),
        Answer.awarded_marks.is_(None),
    ).order_by(
        ExamSession.submitted_at.asc(),
        Answer.id.asc(),
    ).all()
    creator = db.query(User).filter(User.id == exam.created_by).first()
    attribution_by_pair = _exam_attribution_batch(
        [(exam, session.student_id) for answer, session, question, face_photo_available in rows],
        db,
    )

    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "creator_name": creator.full_name if creator else "Unknown",
        "creator_role": creator.role if creator else None,
        "total_pending": len(rows),
        "answers": [
            {
                "answer_id": answer.id,
                "session_id": session.id,
                "student_id": session.student_id,
                **attribution_by_pair[(exam.id, session.student_id)],
                "question_id": question.id,
                "question_text": question.question_text,
                "question_type": getattr(
                    question.question_type,
                    "value",
                    question.question_type,
                ),
                "answer_text": answer.answer_text,
                "image_path": answer.image_path,
                "image_url": (
                    f"/grading/answers/{answer.id}/image"
                    if answer.image_path
                    else None
                ),
                "maximum_marks": get_question_maximum_marks(exam, question),
                "model_answer": question.model_answer_text,
                "examiner_feedback": answer.examiner_feedback,
                "image_annotations": answer.image_annotations or [],
                "rubric_scores": answer.rubric_scores or [],
                "submitted_at": session.submitted_at,
                "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
            }
            for answer, session, question, face_photo_available in rows
        ],
    }


@router.get("/answers/{answer_id}/image")
def get_subjective_answer_image(
    answer_id: int,
    thumbnail: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Serve an uploaded answer image to its authorized examiner or admin."""

    require_examiner_or_admin(current_user)

    answer, session, exam, question = _get_submitted_answer_context(
        answer_id,
        current_user,
        db,
        allow_read_only_admin=True,
    )

    if not answer.image_path:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No image is attached to this answer.",
        )

    if answer.image_data:
        image_bytes = (
            answer.thumbnail_data
            if thumbnail and answer.thumbnail_data
            else answer.image_data
        )
        media_type = (
            "image/webp"
            if thumbnail and answer.thumbnail_data
            else answer.image_mime_type or "application/octet-stream"
        )
        return Response(
            content=image_bytes,
            media_type=media_type,
            headers={"Cache-Control": "private, no-store"},
        )

    if answer.image_path.startswith("neon:"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored answer image data is unavailable.",
        )

    # Backward compatibility for answer images saved on the old local filesystem.
    upload_root = Path(
        os.getenv("ANSWER_UPLOAD_DIR") or os.getenv("UPLOAD_DIRECTORY", "uploads")
    ).resolve()
    relative_path = Path(answer.image_path)

    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Answer image not found.",
        )

    image_file = (upload_root / relative_path).resolve()

    if thumbnail:
        image_file = (
            upload_root
            / "answers"
            / "thumbnails"
            / f"{image_file.stem}.webp"
        ).resolve()

    if upload_root not in image_file.parents or not image_file.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Answer image not found.",
        )

    media_type, _ = mimetypes.guess_type(image_file.name)
    if media_type not in {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/tiff",
        "image/bmp",
    }:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Stored answer image has an unsupported format.",
        )

    return FileResponse(path=image_file, media_type=media_type)



@router.post("/sessions/{session_id}/evaluate-objective")
def evaluate_session_objective_answers(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Evaluate all objective answers and calculate the current result."""

    require_active_examiner(current_user)

    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()

    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam session not found.",
        )

    get_authorized_exam(
        session.exam_id,
        current_user,
        db,
    )

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted examination sessions can be evaluated.",
        )

    try:
        objective_result = evaluate_objective_answers(
            db,
            session_id,
        )
        result = calculate_session_result(
            db,
            session_id,
        )

    except HTTPException:
        raise

    except ValueError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(error),
        )

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to evaluate the examination answers.",
        )

    return {
        "message": "Objective answer evaluation completed.",
        "session_id": session_id,
        "objective_evaluation": objective_result,
        "result": result,
        "result_ready": result.get("status") == "evaluated",
    }


@router.get("/exams/{exam_id}/review-groups")
def get_examiner_review_groups(
    exam_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return submitted subjective answers grouped by question."""
    pending = get_pending_subjective_answers(
        exam_id=exam_id,
        current_user=current_user,
        db=db,
    )
    groups = {}
    for answer in pending["answers"]:
        question_id = answer["question_id"]
        group = groups.setdefault(
            question_id,
            {
                "question_id": question_id,
                "question_text": answer["question_text"],
                "question_type": answer["question_type"],
                "maximum_marks": answer["maximum_marks"],
                "answers": [],
            },
        )
        group["answers"].append(answer)

    return {
        "exam_id": exam_id,
        "exam_title": pending["exam_title"],
        "total_pending": pending["total_pending"],
        "question_groups": list(groups.values()),
    }


@router.post("/answers/{answer_id}/grade")
def grade_subjective_answer(
    answer_id: int,
    submission: ManualGradeSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save examiner-awarded marks for a submitted subjective answer."""

    require_active_examiner(current_user)

    answer, session, exam, question = _get_submitted_answer_context(
        answer_id,
        current_user,
        db,
    )

    existing_result = db.query(Result).filter(
        Result.session_id == session.id,
    ).first()
    was_already_finalized = bool(existing_result and existing_result.evaluated_at is not None)
    if was_already_finalized:
        _assert_paper_revision_available(session)

    question_type = getattr(
        question.question_type,
        "value",
        question.question_type,
    )

    if submission.image_annotations and question_type != "image_upload":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image annotations are allowed only for image answers.",
        )

    maximum_marks = get_question_maximum_marks(exam, question)

    if not math.isfinite(maximum_marks) or maximum_marks < 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Question maximum marks are invalid.",
        )

    if submission.awarded_marks > maximum_marks:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Marks cannot exceed {maximum_marks}.",
        )

    try:
        locked_answer = db.query(Answer).filter(
            Answer.id == answer_id,
        ).with_for_update().first()

        if locked_answer is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Answer not found.",
            )

        revision_number = _record_mark_revision(
            db,
            locked_answer,
            submission.awarded_marks,
            submission.examiner_feedback,
            current_user.id,
        )
        locked_answer.awarded_marks = float(
            submission.awarded_marks
        )
        locked_answer.evaluation_source = "examiner"
        locked_answer.evaluated_by_name = current_user.full_name
        locked_answer.evaluated_at = datetime.utcnow()
        locked_answer.examiner_feedback = submission.examiner_feedback
        locked_answer.image_annotations = (
            [annotation.model_dump() for annotation in submission.image_annotations]
            if submission.image_annotations
            else None
        )
        locked_answer.rubric_scores = _validate_rubric_scores(
            question,
            submission.rubric_scores,
            submission.awarded_marks,
            get_question_maximum_marks(exam, question),
        )
        db.add(AdminActivityLog(
            actor_user_id=current_user.id,
            action="subjective_answer_marked",
            details={
                "answer_id": answer_id,
                "exam_id": exam.id,
                "question_id": question.id,
                "revision_number": revision_number,
                "awarded_marks": float(submission.awarded_marks),
            },
        ))
        db.commit()

        result = calculate_session_result(
            db,
            session.id,
        )
        result = _complete_manual_result_update(
            db, session, current_user, was_already_finalized, result
        )

    except HTTPException:
        db.rollback()
        raise

    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save the awarded marks.",
        )

    return {
        "message": "Answer graded successfully.",
        "answer_id": answer_id,
        "session_id": session.id,
        "question_id": question.id,
        "awarded_marks": submission.awarded_marks,
        "maximum_marks": maximum_marks,
        "result": result,
        "result_ready": result.get("status") == "evaluated",
    }


@router.get("/exams/{exam_id}/review-summaries")
def get_exam_review_summaries(
    exam_id: int,
    session_ids: list[int] = Query(default=[]),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return only the evaluation summary fields needed by an examination roster."""
    require_examiner_or_admin(current_user)
    exam = get_visible_exam(exam_id, current_user, db)
    requested_ids = list(dict.fromkeys(session_ids))
    if len(requested_ids) > 500:
        raise HTTPException(status_code=400, detail="A maximum of 500 examination sessions can be summarized at once.")
    if not requested_ids:
        return {"reviews": {}}

    sessions = db.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.id.in_(requested_ids),
    ).all()
    if len(sessions) != len(requested_ids):
        raise HTTPException(status_code=404, detail="One or more examination sessions were not found for this examination.")

    default_question_ids = [
        row[0] for row in db.query(ExamQuestion.question_id).filter(
            ExamQuestion.exam_id == exam.id
        ).order_by(ExamQuestion.question_order.asc(), ExamQuestion.id.asc()).all()
    ]
    ordered_ids_by_session = {
        session.id: list(session.selected_question_ids or []) or default_question_ids
        for session in sessions
    }
    all_question_ids = {
        question_id
        for ordered_ids in ordered_ids_by_session.values()
        for question_id in ordered_ids
    }
    questions_by_id = {
        question.id: question
        for question in db.query(QuestionBank).filter(
            QuestionBank.id.in_(all_question_ids or {-1})
        ).all()
    }

    answers_by_session_question = {}
    answer_ids = []
    answer_rows = db.query(Answer).filter(
        Answer.session_id.in_(requested_ids)
    ).all()
    for answer in answer_rows:
        answers_by_session_question[(answer.session_id, answer.question_id)] = answer
        answer_ids.append(answer.id)

    revisions_by_answer = {}
    if answer_ids:
        revisions = db.query(AnswerMarkRevision).filter(
            AnswerMarkRevision.answer_id.in_(answer_ids)
        ).order_by(
            AnswerMarkRevision.answer_id.asc(),
            AnswerMarkRevision.revision_number.asc(),
        ).all()
        for revision in revisions:
            revisions_by_answer.setdefault(revision.answer_id, []).append(revision)

    reviews = {}
    for session in sessions:
        review_items = []
        for order, question_id in enumerate(ordered_ids_by_session[session.id], start=1):
            question = questions_by_id.get(question_id)
            if question is None:
                continue
            answer = answers_by_session_question.get((session.id, question_id))
            revisions = revisions_by_answer.get(answer.id, []) if answer is not None else []
            current_marks = answer.awarded_marks if answer is not None else None
            evaluation_count = (1 + len(revisions)) if current_marks is not None else 0
            question_type = getattr(question.question_type, "value", question.question_type)
            evaluation_history = (
                [{
                    "evaluation_number": 1,
                    "marks": revisions[0].previous_marks,
                    "created_at": revisions[0].created_at,
                }] + [{
                    "evaluation_number": revision.revision_number + 1,
                    "marks": revision.new_marks,
                    "created_at": revision.created_at,
                } for revision in revisions]
                if revisions else (
                    [{"evaluation_number": 1, "marks": current_marks, "created_at": None}]
                    if answer is not None and current_marks is not None else []
                )
            )
            review_items.append({
                "question_order": order,
                "answer_id": answer.id if answer is not None else None,
                "evaluation_count": min(evaluation_count, 3),
                "awarded_marks": current_marks,
                "maximum_marks": get_question_maximum_marks(exam, question),
                "evaluation_history": evaluation_history,
                "is_objective": question_type in {"MCQ", "multi_select"},
            })
        reviews[str(session.student_id)] = {"questions": review_items}

    return {"reviews": reviews}


@router.get("/sessions/{session_id}/review")
def get_session_answer_review(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return a student's complete paper in the exact delivered question order."""
    require_examiner_or_admin(current_user)
    session_row = db.query(
        ExamSession,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data)
    ).filter(ExamSession.id == session_id).first()
    if session_row is None:
        raise HTTPException(status_code=404, detail="Exam session not found.")
    session, face_photo_available = session_row
    exam = get_visible_exam(session.exam_id, current_user, db)
    student = db.query(User).filter(User.id == session.student_id).first()
    result = db.query(Result).filter(Result.session_id == session.id).first()

    ordered_ids = list(session.selected_question_ids or [])
    if not ordered_ids:
        ordered_ids = [
            row[0] for row in db.query(ExamQuestion.question_id).filter(
                ExamQuestion.exam_id == exam.id
            ).order_by(ExamQuestion.question_order.asc(), ExamQuestion.id.asc()).all()
        ]
    question_rows = db.query(
        QuestionBank,
        (QuestionBank.question_image_data.isnot(None) | QuestionBank.question_image_path.isnot(None)).label("question_image_available"),
        QuestionBank.expected_answer_image_data.isnot(None).label("expected_answer_image_available"),
    ).options(
        selectinload(QuestionBank.options),
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(ordered_ids or [-1])
    ).all()
    question_by_id = {question.id: question for question, _, _ in question_rows}
    image_flags_by_question = {
        question.id: (bool(question_image_available), bool(expected_answer_image_available))
        for question, question_image_available, expected_answer_image_available in question_rows
    }
    answers = db.query(Answer).filter(Answer.session_id == session.id).all()
    answer_by_question = {answer.question_id: answer for answer in answers}
    answer_ids = [answer.id for answer in answers]
    revisions_by_answer: dict[int, list[AnswerMarkRevision]] = {}
    if answer_ids:
        all_revisions = db.query(AnswerMarkRevision).filter(
            AnswerMarkRevision.answer_id.in_(answer_ids)
        ).order_by(
            AnswerMarkRevision.answer_id.asc(),
            AnswerMarkRevision.revision_number.asc(),
        ).all()
        for revision in all_revisions:
            revisions_by_answer.setdefault(revision.answer_id, []).append(revision)

    review_items = []
    for order, question_id in enumerate(ordered_ids, start=1):
        question = question_by_id.get(question_id)
        if question is None:
            continue
        answer = answer_by_question.get(question_id)
        revisions = revisions_by_answer.get(answer.id, []) if answer is not None else []
        current_marks = answer.awarded_marks if answer is not None else None
        evaluation_count = (1 + len(revisions)) if current_marks is not None else 0
        question_type_value = getattr(question.question_type, "value", question.question_type)
        selected_options = []
        if answer is not None and question_type_value in {"MCQ", "multi_select"}:
            try:
                selected_option_ids = json.loads(answer.answer_text or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                selected_option_ids = []
            if isinstance(selected_option_ids, int):
                selected_option_ids = [selected_option_ids]
            if isinstance(selected_option_ids, list):
                option_by_id = {option.id: option for option in question.options}
                selected_options = [
                    option_by_id[option_id].option_text
                    for option_id in selected_option_ids
                    if option_id in option_by_id
                ]
        review_items.append({
            "question_id": question.id,
            "question_order": order,
            "question_text": question.question_text,
            "question_image_url": f"/questions/{question.id}/image" if image_flags_by_question.get(question.id, (False, False))[0] else None,
            "expected_answer_image_url": f"/questions/{question.id}/expected-answer-image" if image_flags_by_question.get(question.id, (False, False))[1] else None,
            "question_type": question_type_value,
            "difficulty": question.difficulty,
            "maximum_marks": get_question_maximum_marks(exam, question),
            "negative_marks": question.negative_marks,
            "expected_answer": question.expected_answer,
            "model_answer_text": question.model_answer_text,
            "options": [
                {"id": option.id, "option_text": option.option_text, "is_correct": bool(option.is_correct)}
                for option in question.options
            ],
            "answer_id": answer.id if answer is not None else None,
            "answer_text": answer.answer_text if answer is not None else None,
            "selected_options": selected_options,
            "answer_image_url": f"/grading/answers/{answer.id}/image" if answer is not None and (answer.image_data or answer.image_path) else None,
            "ai_suggested_marks": answer.ai_suggested_marks if answer is not None else None,
            "ai_justification": answer.ai_justification if answer is not None else None,
            "ai_matched_points": (answer.ai_matched_points or []) if answer is not None else [],
            "ai_missed_points": (answer.ai_missed_points or []) if answer is not None else [],
            "awarded_marks": current_marks,
            "evaluation_count": min(evaluation_count, 3),
            "evaluation_history": [
                {
                    "evaluation_number": 1,
                    "marks": revisions[0].previous_marks,
                    "created_at": revisions[0].created_at,
                }
            ] + [
                {
                    "evaluation_number": revision.revision_number + 1,
                    "marks": revision.new_marks,
                    "created_at": revision.created_at,
                }
                for revision in revisions
            ] if revisions else (
                [{"evaluation_number": 1, "marks": current_marks, "created_at": None}]
                if answer is not None and current_marks is not None else []
            ),
            "examiner_feedback": answer.examiner_feedback if answer is not None else None,
            "is_objective": getattr(question.question_type, "value", question.question_type) in {"MCQ", "multi_select"},
        })

    evaluated_items = [
        item for item in review_items if item["awarded_marks"] is not None
    ]
    positive_marks_earned = round(sum(
        max(0.0, float(item["awarded_marks"])) for item in evaluated_items
    ), 2)
    negative_marks_deducted = round(sum(
        abs(min(0.0, float(item["awarded_marks"]))) for item in evaluated_items
    ), 2)
    correct_questions = wrong_questions = partially_correct_questions = 0
    for item in evaluated_items:
        awarded = float(item["awarded_marks"])
        maximum = float(item["maximum_marks"] or 0)
        if abs(awarded - maximum) < 0.0001:
            correct_questions += 1
        elif awarded <= 0:
            wrong_questions += 1
        else:
            partially_correct_questions += 1
    total_marks = (
        float(result.total_marks)
        if result is not None and result.total_marks is not None
        else round(sum(float(item["maximum_marks"] or 0) for item in review_items), 2)
    )
    creator = db.query(User).filter(User.id == exam.created_by).first()
    paper_revisions = db.query(ExamPaperMarkRevision).filter(
        ExamPaperMarkRevision.session_id == session.id
    ).order_by(ExamPaperMarkRevision.revision_number.asc()).all()
    return {
        "session_id": session.id,
        "mark_revision_count": int(session.mark_revision_count or 0),
        "mark_revisions_remaining": max(0, 3 - int(session.mark_revision_count or 0)),
        "mark_revision_history": [
            {
                "revision_number": item.revision_number,
                "revision_type": item.revision_type,
                "marks_snapshot": item.marks_snapshot,
                "changed_by": item.changed_by,
                "created_at": item.created_at,
            }
            for item in paper_revisions
        ],
        "exam_id": exam.id,
        "exam_title": exam.title,
        "subject": exam.subject,
        "exam_details": {
            "duration_minutes": exam.duration_minutes,
            "total_questions": len(review_items),
            "total_marks": total_marks,
            "negative_marking_enabled": exam.negative_marking,
            "proctoring_enabled": exam.proctoring_enabled,
            "max_tab_switch_warnings": exam.max_tab_switch_warnings,
            "start_time": exam.start_time.isoformat() if exam.start_time else None,
            "end_time": exam.end_time.isoformat() if exam.end_time else None,
            "creator_name": creator.full_name if creator else None,
        },
        "positive_marks_earned": positive_marks_earned if evaluated_items else None,
        "negative_marks_deducted": negative_marks_deducted if evaluated_items else None,
        "maximum_positive_marks": total_marks,
        "configured_negative_marks": round(sum(float(item["negative_marks"] or 0) for item in review_items), 2),
        "evaluated_questions": len(evaluated_items),
        "correct_questions": correct_questions if evaluated_items else None,
        "wrong_questions": wrong_questions if evaluated_items else None,
        "partially_correct_questions": partially_correct_questions if evaluated_items else None,
        **_exam_attribution(exam, session.student_id, db),
        "student_id": student.id if student else session.student_id,
        "student_name": student.full_name if student else "Unknown student",
        "department": student.department if student else None,
        "session_status": session.status,
        "started_at": session.started_at,
        "submitted_at": session.submitted_at,
        "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
        "result_published": bool(result and result.is_published),
        "result_ready": bool(result and result.evaluated_at is not None),
        "result_evaluated_at": result.evaluated_at if result else None,
        "result_obtained_marks": result.obtained_marks if result else None,
        "result_total_marks": result.total_marks if result else None,
        "result_grade": (result.grade or ("A+" if float(result.percentage or 0) >= 90 else "A" if float(result.percentage or 0) >= 80 else "B" if float(result.percentage or 0) >= 70 else "C" if float(result.percentage or 0) >= 60 else "D" if float(result.percentage or 0) >= 50 else "F")) if result and result.evaluated_at is not None else None,
        "questions": review_items,
    }


@router.get("/sessions")
def list_submitted_sessions_for_review(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List candidate progress and submitted sessions visible to this examiner or Admin."""
    require_examiner_or_admin(current_user)

    query = db.query(
        ExamSession,
        Exam,
        User,
        Result,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data)
    ).join(
        Exam,
        ExamSession.exam_id == Exam.id,
    ).join(
        User,
        ExamSession.student_id == User.id,
    ).outerjoin(
        Result,
        Result.session_id == ExamSession.id,
    ).filter(
        ExamSession.status.in_(("not_started", "in_progress", "submitted", "auto_submitted", "expired")),
    )

    role = getattr(current_user.role, "value", current_user.role)
    if role == "examiner":
        query = query.filter(Exam.created_by == current_user.id)

    rows = query.order_by(
        ExamSession.submitted_at.desc(),
        ExamSession.id.desc(),
    ).all()

    attribution_by_pair = _exam_attribution_batch(
        [(exam, session.student_id) for session, exam, student, result, face_photo_available in rows],
        db,
    )
    session_ids = [session.id for session, _, _, _, _ in rows]
    pause_events_by_session = {}
    if session_ids:
        pause_events = db.query(ProctorEvent).filter(
            ProctorEvent.session_id.in_(session_ids),
            ProctorEvent.event_type.in_(PAUSE_EVENT_TYPES),
        ).order_by(ProctorEvent.created_at.asc(), ProctorEvent.id.asc()).all()
        for event in pause_events:
            pause_events_by_session.setdefault(event.session_id, []).append(event)

    return {
        "sessions": [
            {
                "session_id": session.id,
                "exam_id": exam.id,
                "exam_title": exam.title,
                **attribution_by_pair[(exam.id, session.student_id)],
                "student_id": student.id,
                "student_name": student.full_name,
                "session_status": session.status,
                "pause_report": build_pause_report(session, pause_events_by_session.get(session.id, [])),
                "can_manage": role == "admin" or exam.created_by == current_user.id,
                "submitted_at": session.submitted_at,
                "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
                "result_ready": bool(result is not None and (result.evaluated_at is not None or result.is_published or result.evaluation_type is not None)),
                "mark_revision_count": int(session.mark_revision_count or 0),
                "mark_revisions_remaining": max(0, 3 - int(session.mark_revision_count or 0)),
                "is_published": bool(result.is_published) if result else False,
                "obtained_marks": result.obtained_marks if result else None,
                "total_marks": result.total_marks if result else None,
                "percentage": result.percentage if result else None,
                "evaluation_type": result.evaluation_type if result and (result.evaluated_at is not None or result.is_published or result.evaluation_type is not None) else None,
                "evaluator_name": result.evaluator_name if result and (result.evaluated_at is not None or result.is_published or result.evaluation_type is not None) else None,
            }
            for session, exam, student, result, face_photo_available in rows
        ]
    }


@router.post("/sessions/{session_id}/bulk-grade")
def bulk_grade_session_answers(
    session_id: int,
    submission: BulkGradeSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save a validated batch of examiner marks and feedback."""

    require_active_examiner(current_user)
    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam session not found.",
        )
    exam = get_authorized_exam(session.exam_id, current_user, db)

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted examination sessions can be graded.",
        )

    existing_result = db.query(Result).filter(
        Result.session_id == session_id,
    ).first()
    was_already_finalized = bool(existing_result and existing_result.evaluated_at is not None)
    if was_already_finalized:
        _assert_paper_revision_available(session)

    answer_ids = [item.answer_id for item in submission.grades]
    if len(answer_ids) != len(set(answer_ids)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="An answer can appear only once in a bulk grading request.",
        )

    try:
        locked_answers = db.query(Answer).filter(
            Answer.id.in_(answer_ids or [-1]),
            Answer.session_id == session_id,
        ).with_for_update().all()
        answers_by_id = {answer.id: answer for answer in locked_answers}
        question_ids = {answer.question_id for answer in locked_answers}
        questions_by_id = {
            question.id: question
            for question in db.query(QuestionBank).filter(
                QuestionBank.id.in_(question_ids or {-1})
            ).all()
        }

        for item in submission.grades:
            answer = answers_by_id.get(item.answer_id)
            if answer is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Answer {item.answer_id} does not belong to this session.",
                )

            question = questions_by_id.get(answer.question_id)
            if question is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Question for answer {item.answer_id} was not found.",
                )

            question_type = getattr(
                question.question_type,
                "value",
                question.question_type,
            )
            maximum_marks = get_question_maximum_marks(exam, question)
            if item.awarded_marks > maximum_marks:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Answer {item.answer_id}: marks cannot exceed {maximum_marks}.",
                )
            if item.image_annotations and question_type != "image_upload":
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Image annotations are allowed only for image answers.",
                )

            _record_mark_revision(
                db,
                answer,
                item.awarded_marks,
                item.examiner_feedback,
                current_user.id,
            )
            answer.awarded_marks = float(item.awarded_marks)
            answer.evaluation_source = "examiner"
            answer.evaluated_by_name = current_user.full_name
            answer.evaluated_at = datetime.utcnow()
            answer.examiner_feedback = item.examiner_feedback
            answer.image_annotations = (
                [annotation.model_dump() for annotation in item.image_annotations]
                if item.image_annotations
                else None
            )
            answer.rubric_scores = _validate_rubric_scores(
                question,
                item.rubric_scores,
                item.awarded_marks,
                get_question_maximum_marks(exam, question),
            )

        db.add(AdminActivityLog(
            actor_user_id=current_user.id,
            action="subjective_answers_bulk_graded",
            details={
                "session_id": session_id,
                "answer_ids": answer_ids,
            },
        ))
        db.commit()
        result = calculate_session_result(db, session_id)
        result = _complete_manual_result_update(
            db, session, current_user, was_already_finalized, result
        )
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to save bulk grading.",
        )

    return {
        "message": "Bulk grading saved successfully.",
        "session_id": session_id,
        "graded_answer_count": len(submission.grades),
        "result": result,
        "result_ready": result.get("status") == "evaluated",
    }


@router.post("/sessions/{session_id}/publish")
def publish_session_result(
    session_id: int,
    submission: PublishResultRequest = Body(default=PublishResultRequest()),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Publish a complete result so the student can view it."""

    require_active_examiner(current_user)
    session = db.query(ExamSession).filter(
        ExamSession.id == session_id,
    ).first()
    if session is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Exam session not found.",
        )
    exam = get_authorized_exam(session.exam_id, current_user, db)

    if session.status not in {"submitted", "auto_submitted"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only submitted examination sessions can be published.",
        )

    integrity_decision = (session.last_heartbeat_signals or {}).get("integrity_decision")
    if isinstance(integrity_decision, dict) and integrity_decision.get("decision") == "disqualify":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This examination session was disqualified after proctoring review. Its result cannot be published.",
        )

    try:
        calculated = calculate_session_result(db, session_id)
    except HTTPException:
        raise
    except (ValueError, SQLAlchemyError):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The result could not be finalized.",
        )

    if calculated.get("status") != "evaluated":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Grade all subjective answers before publishing this result.",
        )

    result = db.query(Result).filter(
        Result.session_id == session_id,
    ).with_for_update().first()
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The final result record was not created.",
        )

    custom_grade = (submission.grade or "").strip()
    if custom_grade:
        result.grade = custom_grade
        db.commit()

    # Publication is a cohort event: never publish one student ahead of
    # the other eligible students in the same examination.
    publication = maybe_publish_exam_results(db, exam.id)
    db.refresh(result)

    return {
        "message": (
            "Results published to the eligible student group."
            if result.is_published
            else "Evaluation is complete. Student publication is waiting for the cohort conditions."
        ),
        "session_id": session_id,
        "published": result.is_published,
        "published_at": result.published_at,
        "publication": publication,
        "result": calculated,
    }


@router.post("/answers/{answer_id}/ai-suggestion")
def create_ai_grading_suggestion(
    answer_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generate an AI suggestion without saving or approving marks."""

    require_active_examiner(current_user)

    return generate_ai_grading_suggestion(
        db=db,
        answer_id=answer_id,
        current_user=current_user,
    )


@router.post("/answers/{answer_id}/approve-ai")
def approve_ai_grading_suggestion(
    answer_id: int,
    submission: ManualGradeSubmission,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Save examiner-approved marks after AI-assisted review."""

    require_active_examiner(current_user)

    answer, session, exam, question = _get_submitted_answer_context(
        answer_id,
        current_user,
        db,
    )

    existing_result = db.query(Result).filter(
        Result.session_id == session.id,
    ).first()
    was_already_finalized = bool(existing_result and existing_result.evaluated_at is not None)
    if was_already_finalized:
        _assert_paper_revision_available(session)

    question_type = getattr(
        question.question_type,
        "value",
        question.question_type,
    )

    if question_type not in {
        "short_answer",
        "long_answer",
        "image_upload",
    }:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AI-assisted approval requires written or OCR-extracted answer text.",
        )

    locked_answer = db.query(Answer).filter(
        Answer.id == answer_id,
    ).with_for_update().first()
    if locked_answer is None:
        raise HTTPException(status_code=404, detail="Answer not found.")

    revision_number = _record_mark_revision(
        db,
        locked_answer,
        submission.awarded_marks,
        submission.examiner_feedback,
        current_user.id,
    )
    approval = approve_subjective_marks(
        db=db,
        answer_id=answer_id,
        awarded_marks=submission.awarded_marks,
        current_user=current_user,
    )
    # The Examiner makes the final decision even when the AI suggestion is used.
    locked_answer.evaluation_source = "examiner"
    locked_answer.evaluated_by_name = current_user.full_name
    locked_answer.evaluated_at = datetime.utcnow()
    locked_answer.examiner_feedback = submission.examiner_feedback
    locked_answer.image_annotations = (
        [annotation.model_dump() for annotation in submission.image_annotations]
        if submission.image_annotations else None
    )
    locked_answer.rubric_scores = _validate_rubric_scores(
        question,
        submission.rubric_scores,
        submission.awarded_marks,
        get_question_maximum_marks(exam, question),
    )
    db.add(AdminActivityLog(
        actor_user_id=current_user.id,
        action="ai_suggested_marks_human_approved",
        details={
            "answer_id": answer_id,
            "exam_id": exam.id,
            "approved_marks": float(submission.awarded_marks),
            "revision_number": revision_number,
        },
    ))
    db.commit()

    result = calculate_session_result(
        db,
        session.id,
    )
    result = _complete_manual_result_update(
        db, session, current_user, was_already_finalized, result
    )

    return {
        **approval,
        "result": result,
        "result_ready": result.get("status") == "evaluated",
    }


@router.get("/answers/{answer_id}/mark-revisions")
def get_answer_mark_revisions(
    answer_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return the student's paper-wide revision count and complete snapshots."""
    require_examiner_or_admin(current_user)
    answer, session, exam, question = _get_submitted_answer_context(
        answer_id,
        current_user,
        db,
        allow_read_only_admin=True,
    )
    revisions = db.query(ExamPaperMarkRevision).filter(
        ExamPaperMarkRevision.session_id == session.id
    ).order_by(ExamPaperMarkRevision.revision_number.asc()).all()
    used = int(session.mark_revision_count or 0)
    return {
        "answer_id": answer.id,
        "session_id": session.id,
        "exam_id": exam.id,
        "question_id": question.id,
        "maximum_marks": get_question_maximum_marks(exam, question),
        "current_final_marks": answer.awarded_marks,
        "revision_limit": 3,
        "revisions_used": used,
        "revisions_remaining": max(0, 3 - used),
        "history": [
            {
                "revision_number": item.revision_number,
                "revision_type": item.revision_type,
                "marks_snapshot": item.marks_snapshot,
                "revised_by": item.changed_by,
                "created_at": item.created_at,
            }
            for item in revisions
        ],
    }


@router.get("/graded")
def get_previously_graded_subjective_answers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List previously graded subjective answers so staff can use allowed revisions."""
    require_examiner_or_admin(current_user)
    query = db.query(
        Answer, ExamSession, QuestionBank, Exam, User, Result,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data),
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).join(
        ExamSession, Answer.session_id == ExamSession.id
    ).join(
        QuestionBank, Answer.question_id == QuestionBank.id
    ).join(
        Exam, Exam.id == ExamSession.exam_id
    ).join(
        User, User.id == ExamSession.student_id
    ).outerjoin(
        Result, Result.session_id == ExamSession.id
    ).filter(
        ExamSession.status.in_(("submitted", "auto_submitted")),
        QuestionBank.question_type.in_(["short_answer", "long_answer", "image_upload"]),
        Answer.awarded_marks.isnot(None),
    )
    query = query.filter(Exam.created_by == current_user.id)

    rows = query.order_by(
        ExamSession.submitted_at.desc(),
        Answer.id.desc(),
    ).limit(1000).all()

    attribution_by_pair = _exam_attribution_batch(
        [(exam, session.student_id) for answer, session, question, exam, student, result, face_photo_available in rows],
        db,
    )
    return {
        "total_graded": len(rows),
        "answers": [
            {
                "answer_id": answer.id,
                "session_id": session.id,
                "student_id": student.id,
                "student_name": student.full_name,
                "exam_id": exam.id,
                "exam_title": exam.title,
                **attribution_by_pair[(exam.id, session.student_id)],
                "question_id": question.id,
                "question_text": question.question_text,
                "question_type": getattr(question.question_type, "value", question.question_type),
                "difficulty": question.difficulty,
                "expected_answer": question.expected_answer,
                "model_answer_text": question.model_answer_text,
                "answer_text": answer.answer_text,
                "image_path": answer.image_path,
                "marks": get_question_maximum_marks(exam, question),
                "awarded_marks": answer.awarded_marks,
                "result_published": bool(result.is_published) if result is not None else False,
                "ai_suggested_marks": answer.ai_suggested_marks,
                "ai_justification": answer.ai_justification,
                "ai_matched_points": answer.ai_matched_points or [],
                "ai_missed_points": answer.ai_missed_points or [],
                "ai_model": answer.ai_model,
                "examiner_feedback": answer.examiner_feedback,
                "image_annotations": answer.image_annotations or [],
                "rubric_scores": answer.rubric_scores or [],
                "submitted_at": session.submitted_at,
                "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
            }
            for answer, session, question, exam, student, result, face_photo_available in rows
        ],
    }
