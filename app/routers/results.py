from datetime import datetime, timezone
import json

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from sqlalchemy import func
from sqlalchemy.orm import Session, defer

from app.database import get_db
from app.services.exam_marks import get_question_maximum_marks
from app.dependencies import get_current_user
from app.models import Answer, Exam, ExamAssignment, ExamPaperMarkRevision, ExamSession, Option, ProctorEvent, QuestionBank, Result, User
from app.services.proctoring_service import PAUSE_EVENT_TYPES, build_pause_report
from app.services.exam_config import normalize_to_naive_utc


router = APIRouter(
    prefix="/results",
    tags=["Student Results"],
)


def _exam_attribution(session: ExamSession, exam: Exam | None, db: Session) -> dict:
    creator = db.query(User).filter(User.id == exam.created_by).first() if exam else None
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == session.exam_id,
        ExamAssignment.student_id == session.student_id,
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


def _exam_attribution_batch(pairs: list[tuple[ExamSession, Exam]], db: Session) -> dict:
    """Resolve exam creator and assignment attribution for multiple result rows."""
    pair_keys = {(exam.id, session.student_id) for session, exam in pairs}
    exam_by_id = {exam.id: exam for _, exam in pairs}
    creator_ids = {exam.created_by for _, exam in pairs if exam.created_by is not None}
    creators = {
        user.id: user for user in db.query(User).filter(
            User.id.in_(creator_ids or {-1})
        ).all()
    }
    exam_ids = {exam_id for exam_id, _ in pair_keys}
    student_ids = {student_id for _, student_id in pair_keys}
    assignments_by_pair = {}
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
        user.id: user for user in db.query(User).filter(
            User.id.in_(assigner_ids or {-1})
        ).all()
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


def _require_student_result_access(
    session: ExamSession,
    current_user: User,
    db: Session,
):
    if current_user.role != "student" or session.student_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only view your own examination results.",
        )

    result = db.query(Result).filter(
        Result.session_id == session.id,
    ).first()

    if result is None or not result.is_published:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="The result is not available yet.",
        )

    return result


def _require_published_result_for_submitted_report(session: ExamSession | None, db: Session):
    """Do not expose answer keys for submitted attempts before result publication."""
    if session is None:
        return
    is_submitted = (
        session.status in {"submitted", "auto_submitted"}
        or (session.submitted_at is not None and session.status != "expired")
    )
    if not is_submitted:
        return
    published_result = db.query(Result).filter(
        Result.session_id == session.id,
        Result.is_published.is_(True),
    ).first()
    if published_result is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The examination result is not published yet.",
        )


def _require_completed_exam_attempt(
    session: ExamSession | None,
    allow_unattempted_expired: bool = False,
):
    """Allow a paper only for completed attempts or an unattempted, expired schedule report."""
    completed_attempt = bool(
        session is not None
        and session.started_at is not None
        and session.status in {"completed", "submitted", "auto_submitted", "expired"}
    )
    expired_without_attempt = bool(
        allow_unattempted_expired
        and session is not None
        and session.started_at is None
        and session.status in {"not_started", "expired"}
    )
    if not (completed_attempt or expired_without_attempt):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The generated question paper is unavailable until the examination is completed or its schedule has expired.",
        )
    if not isinstance(session.selected_question_ids, list) or not session.selected_question_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No fixed question paper was generated for this examination report.",
        )


def _student_report_image_response(question, session, kind: str, db: Session):
    """Serve a student's own post-exam question, answer, or model-answer image."""
    if kind == "question":
        image_data = question.question_image_data
        mime_type = question.question_image_mime_type
    elif kind == "expected":
        image_data = question.expected_answer_image_data
        mime_type = question.expected_answer_image_mime_type
    elif kind == "student":
        if session is None:
            raise HTTPException(status_code=404, detail="No submitted answer image is available.")
        answer = db.query(Answer).filter(
            Answer.session_id == session.id,
            Answer.question_id == question.id,
        ).first()
        image_data = answer.image_data if answer else None
        mime_type = answer.image_mime_type if answer else None
    else:
        raise HTTPException(status_code=400, detail="Unsupported report image type.")

    if not image_data:
        raise HTTPException(status_code=404, detail="This report image is not available.")
    return Response(
        content=image_data,
        media_type=mime_type or "application/octet-stream",
        headers={"Cache-Control": "private, no-store"},
    )




def _report_score_summary(paper: list[dict], total_marks: float | None = None, obtained_marks: float | None = None) -> dict:
    """Calculate report totals only from marks that have actually been awarded."""
    evaluated = [
        item for item in paper
        if item.get("awarded_marks") is not None
    ]
    positive_earned = round(sum(
        max(0.0, float(item["awarded_marks"])) for item in evaluated
    ), 2)
    negative_deducted = round(sum(
        abs(min(0.0, float(item["awarded_marks"]))) for item in evaluated
    ), 2)
    correct = wrong = partial = 0
    for item in evaluated:
        awarded = float(item["awarded_marks"])
        maximum = float(item.get("maximum_marks") or 0)
        if abs(awarded - maximum) < 0.0001:
            correct += 1
        elif awarded <= 0:
            wrong += 1
        else:
            partial += 1
    return {
        "positive_marks_earned": positive_earned if evaluated else None,
        "negative_marks_deducted": negative_deducted if evaluated else None,
        "maximum_positive_marks": round(sum(float(item.get("maximum_marks") or 0) for item in paper), 2),
        "configured_negative_marks": round(sum(float(item.get("negative_marks") or 0) for item in paper), 2),
        "total_marks_obtained": obtained_marks,
        "total_marks": total_marks,
        "evaluated_questions": len(evaluated),
        "correct_questions": correct if evaluated else None,
        "wrong_questions": wrong if evaluated else None,
        "partially_correct_questions": partial if evaluated else None,
    }

def _get_percentile(db: Session, exam_id: int, obtained_marks: float):
    cohort_query = db.query(Result).join(
        ExamSession,
        Result.session_id == ExamSession.id,
    ).filter(
        ExamSession.exam_id == exam_id,
        Result.is_published.is_(True),
    )

    cohort_size = cohort_query.count()
    if cohort_size == 0:
        return 0.0

    at_or_below = cohort_query.filter(
        Result.obtained_marks <= obtained_marks,
    ).count()

    return round((at_or_below / cohort_size) * 100, 2)


def _get_cohort_distribution(db: Session, exam_id: int, current_result_id: int):
    """Return anonymized score-band counts for published results only."""
    rows = db.query(Result).join(
        ExamSession,
        Result.session_id == ExamSession.id,
    ).filter(
        ExamSession.exam_id == exam_id,
        Result.is_published.is_(True),
    ).all()

    buckets = [
        {"label": f"{index * 10}-{(index + 1) * 10}%", "count": 0}
        for index in range(10)
    ]

    current_percentage = None
    for row in rows:
        total = float(row.total_marks or 0)
        obtained = float(row.obtained_marks or 0)
        percentage = (
            max(0.0, min(100.0, obtained / total * 100))
            if total > 0
            else 0.0
        )
        bucket_index = min(9, int(percentage // 10))
        buckets[bucket_index]["count"] += 1
        if row.id == current_result_id:
            current_percentage = round(percentage, 2)

    cohort_size = len(rows)
    for bucket in buckets:
        bucket["share_percentage"] = (
            round(bucket["count"] / cohort_size * 100, 2)
            if cohort_size
            else 0.0
        )

    return {
        "cohort_size": cohort_size,
        "current_student_percentage": current_percentage,
        "score_bands": buckets,
    }


@router.get("/me")
def get_my_published_results(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """List only this student's published examination results."""

    if current_user.role != "student":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only students can access the student results dashboard.",
        )

    rows = db.query(
        Result,
        ExamSession,
        Exam,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data)
    ).join(
        ExamSession,
        Result.session_id == ExamSession.id,
    ).join(
        Exam,
        ExamSession.exam_id == Exam.id,
    ).filter(
        ExamSession.student_id == current_user.id,
        Result.is_published.is_(True),
    ).order_by(
        Result.published_at.desc(),
        Result.id.desc(),
    ).all()

    exam_ids = list({exam.id for _, _, exam, face_photo_available in rows})
    cohort_marks_by_exam: dict[int, list[float]] = {}
    if exam_ids:
        cohort_rows = db.query(
            ExamSession.exam_id,
            Result.obtained_marks,
        ).join(
            ExamSession,
            Result.session_id == ExamSession.id,
        ).filter(
            ExamSession.exam_id.in_(exam_ids),
            Result.is_published.is_(True),
        ).all()
        for cohort_exam_id, cohort_marks in cohort_rows:
            cohort_marks_by_exam.setdefault(cohort_exam_id, []).append(float(cohort_marks or 0))
    percentile_by_result_id = {}
    for result, session, exam, face_photo_available in rows:
        cohort_marks = cohort_marks_by_exam.get(exam.id, [])
        percentile_by_result_id[result.id] = (
            round(sum(1 for marks in cohort_marks if marks <= float(result.obtained_marks or 0)) / len(cohort_marks) * 100, 2)
            if cohort_marks else 0.0
        )

    return {
        "results": [
            {
                "result_id": result.id,
                "session_id": session.id,
                "exam_id": exam.id,
                "exam_title": exam.title,
                "subject": exam.subject,
                "submitted_at": session.submitted_at,
                "published_at": result.published_at,
                "total_marks": result.total_marks,
                "obtained_marks": result.obtained_marks,
                "percentage": result.percentage,
                "grade": result.grade or _letter_grade(result.percentage),
                "percentile": percentile_by_result_id.get(result.id, 0.0),
                "face_photo_url": f"/results/sessions/{session.id}/face-photo" if face_photo_available else None,
            }
            for result, session, exam, face_photo_available in rows
        ]
    }


@router.get("/sessions/{session_id}/face-photo")
def get_my_result_face_photo(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Serve a captured face photo only to the student with a published result."""
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=404, detail="Examination session not found.")
    _require_student_result_access(session, current_user, db)
    if not session.face_capture_data:
        raise HTTPException(status_code=404, detail="No face capture is available for this result.")
    return Response(
        content=session.face_capture_data,
        media_type=session.face_capture_mime_type or "image/jpeg",
        headers={"Cache-Control": "private, no-store"},
    )


@router.get("/session-status/{session_id}")
def get_my_result_session_status(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return non-sensitive status for a student's own examination session."""
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=404, detail="Examination session not found.")
    if current_user.role != "student" or session.student_id != current_user.id:
        raise HTTPException(status_code=403, detail="You can only view your own examination performance.")
    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    result = db.query(Result).filter(
        Result.session_id == session.id,
        Result.is_published.is_(True),
    ).first()
    return {
        "session_id": session.id,
        "exam_id": session.exam_id,
        "exam_title": exam.title if exam else "Examination",
        "subject": exam.subject if exam else None,
        **_exam_attribution(session, exam, db),
        "session_status": session.status,
        "submitted_at": session.submitted_at,
        "result_published": bool(result),
    }


@router.get("/exams/{exam_id}/paper/{question_id}/image/{kind}")
def get_my_ended_exam_paper_image(
    exam_id: int,
    question_id: int,
    kind: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can view their assigned question papers.")
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == current_user.id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="No active assignment was found for this examination.")
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    exam_end = normalize_to_naive_utc(exam.end_time)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if exam_end is None or now < exam_end:
        raise HTTPException(status_code=403, detail="Report images are available after the examination schedule ends.")
    session = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == current_user.id,
    ).order_by(ExamSession.id.desc()).first()
    _require_completed_exam_attempt(session)
    _require_published_result_for_submitted_report(session, db)
    selected_ids = list(session.selected_question_ids)
    if question_id not in selected_ids:
        raise HTTPException(status_code=404, detail="Question not found in your assigned paper.")
    question = db.query(QuestionBank).filter(QuestionBank.id == question_id).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    return _student_report_image_response(question, session, kind, db)


@router.get("/sessions/{session_id}/questions/{question_id}/image/{kind}")
def get_my_published_result_image(
    session_id: int,
    question_id: int,
    kind: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=404, detail="Examination session not found.")
    _require_student_result_access(session, current_user, db)
    if question_id not in (session.selected_question_ids or []):
        raise HTTPException(status_code=404, detail="Question not found in your examination paper.")
    question = db.query(QuestionBank).filter(QuestionBank.id == question_id).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    return _student_report_image_response(question, session, kind, db)


@router.get("/exams/{exam_id}/paper")
def get_my_ended_exam_paper(
    exam_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return an assigned student's paper and answers only after the exam ends."""
    if current_user.role != "student":
        raise HTTPException(status_code=403, detail="Only students can view their assigned question papers.")

    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == current_user.id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="No active assignment was found for this examination.")

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")

    session = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == current_user.id,
    ).order_by(ExamSession.id.desc()).first()
    _require_completed_exam_attempt(session)
    _require_published_result_for_submitted_report(session, db)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exam_end = normalize_to_naive_utc(exam.end_time)
    if exam_end is None or now < exam_end:
        raise HTTPException(status_code=403, detail="The question paper and answers are available after the examination schedule ends.")

    try:
        selected_ids = list(session.selected_question_ids)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))
    question_rows = db.query(
        QuestionBank,
        QuestionBank.question_image_data.isnot(None).label("question_image_available"),
        QuestionBank.expected_answer_image_data.isnot(None).label("expected_answer_image_available"),
    ).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(selected_ids or [-1]),
    ).all()
    question_map = {question.id: question for question, _, _ in question_rows}
    image_flags_by_question = {
        question.id: (bool(question_image_available), bool(expected_answer_image_available))
        for question, question_image_available, expected_answer_image_available in question_rows
    }
    if len(question_map) != len(selected_ids):
        raise HTTPException(status_code=409, detail="One or more assigned questions are no longer available.")

    answers = db.query(Answer).filter(
        Answer.session_id == session.id,
    ).all() if session is not None else []
    answer_map = {answer.question_id: answer for answer in answers}
    published_result = (
        db.query(Result).filter(
            Result.session_id == session.id,
            Result.is_published.is_(True),
        ).first()
        if session is not None else None
    )
    creator = db.query(User).filter(User.id == exam.created_by).first()
    assigner = db.query(User).filter(User.id == assignment.assigned_by).first()
    option_rows = db.query(Option).filter(
        Option.question_id.in_(selected_ids or [-1])
    ).order_by(Option.question_id.asc(), Option.id.asc()).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)

    paper = []
    for question_id in selected_ids:
        question = question_map[question_id]
        options = options_by_question.get(question_id, [])
        answer = answer_map.get(question_id)
        selected_option_texts = []
        if answer is not None and getattr(question.question_type, "value", question.question_type) in {"MCQ", "multi_select"}:
            try:
                selected_option_ids = json.loads(answer.answer_text or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                selected_option_ids = []
            if isinstance(selected_option_ids, int):
                selected_option_ids = [selected_option_ids]
            if isinstance(selected_option_ids, list):
                selected_map = {option.id: option.option_text for option in options}
                for option_id in selected_option_ids:
                    try:
                        normalized_id = int(option_id)
                    except (TypeError, ValueError):
                        continue
                    if normalized_id in selected_map:
                        selected_option_texts.append(selected_map[normalized_id])
        paper.append({
            "question_id": question.id,
            "question_text": question.question_text,
            "question_type": getattr(question.question_type, "value", question.question_type),
            "maximum_marks": get_question_maximum_marks(exam, question, session=session),
            "negative_marks": float(question.negative_marks or 0),
            "awarded_marks": answer.awarded_marks if answer and published_result else None,
            "student_answer": answer.answer_text if answer else None,
            "student_selected_options": selected_option_texts,
            "correct_answer": question.expected_answer or question.model_answer_text,
            "correct_options": [option.option_text for option in options if option.is_correct],
            "options": [option.option_text for option in options],
            "question_image_available": image_flags_by_question.get(question.id, (False, False))[0],
            "question_image_url": f"/results/exams/{exam.id}/paper/{question.id}/image/question" if image_flags_by_question.get(question.id, (False, False))[0] else None,
            "expected_answer_image_available": image_flags_by_question.get(question.id, (False, False))[1],
            "expected_answer_image_url": f"/results/exams/{exam.id}/paper/{question.id}/image/expected" if image_flags_by_question.get(question.id, (False, False))[1] else None,
            "student_answer_image_url": f"/results/exams/{exam.id}/paper/{question.id}/image/student" if answer and answer.image_data else None,
        })

    total_marks = (
        float(published_result.total_marks)
        if published_result is not None and published_result.total_marks is not None
        else round(sum(item["maximum_marks"] for item in paper), 2)
    )
    obtained_marks = (
        float(published_result.obtained_marks)
        if published_result is not None and published_result.obtained_marks is not None
        else None
    )
    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "subject": exam.subject,
        "exam_details": {
            "duration_minutes": exam.duration_minutes,
            "total_questions": len(paper),
            "total_marks": total_marks,
            "negative_marking_enabled": exam.negative_marking,
            "proctoring_enabled": exam.proctoring_enabled,
            "max_tab_switch_warnings": exam.max_tab_switch_warnings,
            "start_time": exam.start_time.isoformat() if exam.start_time else None,
            "end_time": exam.end_time.isoformat() if exam.end_time else None,
            "creator_name": creator.full_name if creator else None,
            "assigned_by_name": assigner.full_name if assigner else None,
        },
        "session_id": session.id if session else None,
        "session_status": session.status if session else "not_attempted",
        "result_published": bool(published_result),
        **_report_score_summary(paper, total_marks, obtained_marks),
        "paper": paper,
    }


@router.get("/exams/{exam_id}/students/{student_id}/paper")
def get_admin_student_assigned_paper(
    exam_id: int,
    student_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return a student's assigned paper and answers for Admin performance review."""
    role = getattr(current_user.role, "value", current_user.role)
    if not current_user.is_active or role not in {"admin", "examiner"}:
        raise HTTPException(status_code=403, detail="Only active exam staff can view student performance reports.")

    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student_id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="This examination is not actively assigned to the selected student.")

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view reports only for examinations you created.")
    exam_end = normalize_to_naive_utc(exam.end_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    # Admin can inspect a submitted student's internal evaluation immediately;
    # student-facing publication restrictions remain enforced by the student APIs.

    session = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student_id,
    ).order_by(ExamSession.id.desc()).first()
    _require_completed_exam_attempt(session, allow_unattempted_expired=True)
    # A session that never started is reportable only after the scheduled
    # availability window has actually ended, regardless of its prestart state.
    if session.started_at is None and (
        exam_end is None or now_utc < exam_end
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The generated question paper is unavailable until the student completes the examination or its schedule expires.",
        )
    try:
        selected_ids = list(session.selected_question_ids)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error))

    question_rows = db.query(
        QuestionBank,
        QuestionBank.question_image_data.isnot(None).label("question_image_available"),
        QuestionBank.expected_answer_image_data.isnot(None).label("expected_answer_image_available"),
    ).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(selected_ids or [-1]),
    ).all()
    question_map = {question.id: question for question, _, _ in question_rows}
    image_flags_by_question = {
        question.id: (bool(question_image_available), bool(expected_answer_image_available))
        for question, question_image_available, expected_answer_image_available in question_rows
    }
    if len(question_map) != len(selected_ids):
        raise HTTPException(status_code=409, detail="One or more questions in the assigned paper are no longer available.")

    answers = db.query(Answer).filter(
        Answer.session_id == session.id,
    ).all() if session is not None else []
    answer_map = {answer.question_id: answer for answer in answers}
    result = db.query(Result).filter(
        Result.session_id == session.id,
    ).first() if session is not None else None
    paper_revisions = db.query(ExamPaperMarkRevision).filter(
        ExamPaperMarkRevision.session_id == session.id
    ).order_by(ExamPaperMarkRevision.revision_number.asc()).all() if session is not None else []
    pause_events = db.query(ProctorEvent).filter(
        ProctorEvent.session_id == session.id,
        ProctorEvent.event_type.in_(PAUSE_EVENT_TYPES),
    ).order_by(ProctorEvent.created_at.asc(), ProctorEvent.id.asc()).all()
    pause_report = build_pause_report(session, pause_events)

    option_rows = db.query(Option).filter(
        Option.question_id.in_(selected_ids or [-1])
    ).order_by(Option.question_id.asc(), Option.id.asc()).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)

    paper = []
    for order, question_id in enumerate(selected_ids, start=1):
        question = question_map[question_id]
        options = options_by_question.get(question_id, [])
        answer = answer_map.get(question_id)
        selected_option_texts = []
        if answer is not None and getattr(question.question_type, "value", question.question_type) in {"MCQ", "multi_select"}:
            try:
                selected_option_ids = json.loads(answer.answer_text or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                selected_option_ids = []
            if isinstance(selected_option_ids, int):
                selected_option_ids = [selected_option_ids]
            if isinstance(selected_option_ids, list):
                selected_map = {option.id: option.option_text for option in options}
                for option_id in selected_option_ids:
                    try:
                        normalized_id = int(option_id)
                    except (TypeError, ValueError):
                        continue
                    if normalized_id in selected_map:
                        selected_option_texts.append(selected_map[normalized_id])

        paper.append({
            "question_id": question.id,
            "question_order": order,
            "question_text": question.question_text,
            "question_type": getattr(question.question_type, "value", question.question_type),
            "difficulty": question.difficulty,
            "maximum_marks": get_question_maximum_marks(exam, question, session=session),
            "negative_marks": float(question.negative_marks or 0),
            "awarded_marks": float(answer.awarded_marks) if answer is not None and answer.awarded_marks is not None else None,
            "ai_suggested_marks": float(answer.ai_suggested_marks) if answer is not None and answer.ai_suggested_marks is not None else None,
            "ai_justification": answer.ai_justification if answer is not None else None,
            "ai_matched_points": answer.ai_matched_points if answer is not None else None,
            "ai_missed_points": answer.ai_missed_points if answer is not None else None,
            "examiner_feedback": answer.examiner_feedback if answer is not None else None,
            "rubric_scores": answer.rubric_scores if answer is not None else None,
            "student_answer": answer.answer_text if answer is not None else None,
            "student_selected_options": selected_option_texts,
            "correct_answer": question.expected_answer or question.model_answer_text,
            "correct_options": [option.option_text for option in options if option.is_correct],
            "options": [option.option_text for option in options],
            "question_image_available": image_flags_by_question.get(question.id, (False, False))[0],
            "question_image_url": f"/results/exams/{exam.id}/students/{student_id}/paper/{question.id}/image/question" if image_flags_by_question.get(question.id, (False, False))[0] else None,
            "expected_answer_image_available": image_flags_by_question.get(question.id, (False, False))[1],
            "expected_answer_image_url": f"/results/exams/{exam.id}/students/{student_id}/paper/{question.id}/image/expected" if image_flags_by_question.get(question.id, (False, False))[1] else None,
            "student_answer_image_available": bool(answer and answer.image_data),
            "student_answer_image_url": f"/results/exams/{exam.id}/students/{student_id}/paper/{question.id}/image/student" if answer and answer.image_data else None,
        })

    calculated_total = round(sum(item["maximum_marks"] for item in paper), 2)
    obtained_marks = float(result.obtained_marks) if result and result.obtained_marks is not None else None
    total_marks = float(result.total_marks) if result and result.total_marks is not None else calculated_total
    creator = db.query(User).filter(User.id == exam.created_by).first()
    assigner = db.query(User).filter(User.id == assignment.assigned_by).first()
    report_session_status = (
        "expired"
        if session.status == "not_started"
        and exam_end is not None
        and now_utc >= exam_end
        else session.status
    )
    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "subject": exam.subject,
        "student_id": student_id,
        "exam_details": {
            "duration_minutes": exam.duration_minutes,
            "total_questions": len(paper),
            "total_marks": total_marks,
            "negative_marking_enabled": exam.negative_marking,
            "proctoring_enabled": exam.proctoring_enabled,
            "max_tab_switch_warnings": exam.max_tab_switch_warnings,
            "start_time": exam.start_time.isoformat() if exam.start_time else None,
            "end_time": exam.end_time.isoformat() if exam.end_time else None,
            "creator_name": creator.full_name if creator else None,
            "assigned_by_name": assigner.full_name if assigner else None,
        },
        "session_id": session.id if session else None,
        "session_status": report_session_status,
        "pause_report": pause_report,
        "paper_is_preview": False,
        "result_published": bool(result and result.is_published),
        "result_ready": bool(result and result.evaluated_at is not None),
        "evaluated_at": result.evaluated_at if result else None,
        "mark_revision_count": int(session.mark_revision_count or 0) if session is not None else 0,
        "mark_revisions_remaining": max(0, 3 - int(session.mark_revision_count or 0)) if session is not None else 3,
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
        "obtained_marks": obtained_marks,
        "total_marks": total_marks,
        "percentage": float(result.percentage) if result and result.percentage is not None else None,
        "grade": (result.grade or _letter_grade(result.percentage)) if result and result.evaluated_at is not None else None,
        **_report_score_summary(paper, total_marks, obtained_marks),
        "paper": paper,
    }


@router.get("/exams/{exam_id}/students/{student_id}/paper/{question_id}/image/{kind}")
def get_admin_student_paper_image(
    exam_id: int,
    student_id: int,
    question_id: int,
    kind: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    role = getattr(current_user.role, "value", current_user.role)
    if not current_user.is_active or role not in {"admin", "examiner"}:
        raise HTTPException(status_code=403, detail="Only active exam staff can view student performance reports.")
    assignment = db.query(ExamAssignment).filter(
        ExamAssignment.exam_id == exam_id,
        ExamAssignment.student_id == student_id,
        ExamAssignment.is_active.is_(True),
    ).first()
    if assignment is None:
        raise HTTPException(status_code=404, detail="This examination is not actively assigned to the selected student.")
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view reports only for examinations you created.")
    exam_end = normalize_to_naive_utc(exam.end_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    session = db.query(ExamSession).filter(
        ExamSession.exam_id == exam_id,
        ExamSession.student_id == student_id,
    ).order_by(ExamSession.id.desc()).first()
    _require_completed_exam_attempt(session, allow_unattempted_expired=True)
    if session.started_at is None and (
        exam_end is None or now_utc < exam_end
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="The generated question paper is unavailable until the student completes the examination or its schedule expires.",
        )
    selected_ids = list(session.selected_question_ids)
    if question_id not in selected_ids:
        raise HTTPException(status_code=404, detail="Question not found in this student's assigned paper.")
    question = db.query(QuestionBank).filter(QuestionBank.id == question_id).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    return _student_report_image_response(question, session, kind, db)


@router.get("/{session_id}")
def get_my_result_details(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return published score details and examiner feedback to the owner."""

    session_row = db.query(
        ExamSession,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data)
    ).filter(
        ExamSession.id == session_id,
    ).first()

    if session_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Examination session not found.",
        )

    session, face_photo_available = session_row
    result = _require_student_result_access(
        session,
        current_user,
        db,
    )

    exam = db.query(Exam).filter(Exam.id == session.exam_id).first()
    answers = db.query(Answer).filter(
        Answer.session_id == session.id,
    ).all()
    answer_map = {answer.question_id: answer for answer in answers}

    question_ids = [
        item.get("question_id")
        for item in (result.question_scores or [])
        if isinstance(item, dict) and item.get("question_id") is not None
    ]
    question_rows = db.query(
        QuestionBank,
        QuestionBank.question_image_data.isnot(None).label("question_image_available"),
        QuestionBank.expected_answer_image_data.isnot(None).label("expected_answer_image_available"),
    ).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).filter(
        QuestionBank.id.in_(question_ids or [-1]),
    ).all()
    question_map = {question.id: question for question, _, _ in question_rows}
    image_flags_by_question = {
        question.id: (bool(question_image_available), bool(expected_answer_image_available))
        for question, question_image_available, expected_answer_image_available in question_rows
    }
    option_rows_by_question = {}
    if question_ids:
        option_rows = db.query(
            Option.id, Option.question_id, Option.option_text, Option.is_correct
        ).filter(
            Option.question_id.in_(question_ids)
        ).order_by(
            Option.question_id.asc(), Option.id.asc()
        ).all()
        for option_id, option_question_id, option_text, is_correct in option_rows:
            option_rows_by_question.setdefault(option_question_id, []).append(
                (option_id, option_text, is_correct)
            )

    question_results = []
    for score in result.question_scores or []:
        if not isinstance(score, dict):
            continue

        question_id = score.get("question_id")
        question = question_map.get(question_id)
        answer = answer_map.get(question_id)
        maximum = float(score.get("maximum_marks") or 0)
        awarded = float(score.get("awarded_marks") or 0)

        if score.get("status") == "unanswered":
            outcome = "unanswered"
        elif awarded >= maximum:
            outcome = "correct"
        elif awarded <= 0:
            outcome = "incorrect"
        else:
            outcome = "partial"

        option_rows = option_rows_by_question.get(question_id, []) if question is not None else []
        correct_options = [
            option_text for _, option_text, is_correct in option_rows if is_correct
        ]
        student_selected_options = []
        if answer is not None and question is not None and getattr(question.question_type, "value", question.question_type) in {"MCQ", "multi_select"}:
            try:
                selected_option_ids = json.loads(answer.answer_text or "[]")
            except (TypeError, ValueError, json.JSONDecodeError):
                selected_option_ids = []
            if isinstance(selected_option_ids, int):
                selected_option_ids = [selected_option_ids]
            if isinstance(selected_option_ids, list):
                normalized_option_ids = []
                for option_id in selected_option_ids:
                    try:
                        normalized_option_ids.append(int(option_id))
                    except (TypeError, ValueError):
                        continue
                selected_option_map = {
                    option_id: option_text for option_id, option_text, _ in option_rows
                }
                student_selected_options = [
                    selected_option_map[option_id]
                    for option_id in normalized_option_ids
                    if option_id in selected_option_map
                ]
        question_results.append({
            **score,
            "negative_marks": float(question.negative_marks or 0) if question else 0.0,
            "question_text": question.question_text if question else None,
            "student_answer": answer.answer_text if answer else None,
            "student_selected_options": student_selected_options,
            "options": [item[1] for item in option_rows],
            "correct_answer": (
                (question.expected_answer or question.model_answer_text)
                if question else None
            ),
            "correct_options": correct_options,
            "question_image_url": f"/results/sessions/{session.id}/questions/{question.id}/image/question" if question and image_flags_by_question.get(question.id, (False, False))[0] else None,
            "expected_answer_image_url": f"/results/sessions/{session.id}/questions/{question.id}/image/expected" if question and image_flags_by_question.get(question.id, (False, False))[1] else None,
            "student_answer_image_url": f"/results/sessions/{session.id}/questions/{question.id}/image/student" if answer and answer.image_data else None,
            "outcome": outcome,
            "examiner_feedback": (
                answer.examiner_feedback if answer else None
            ),
            "image_annotations": (
                answer.image_annotations if answer else None
            ),
            "rubric_scores": (
                answer.rubric_scores if answer else None
            ),
        })

    percentile = _get_percentile(
        db,
        session.exam_id,
        float(result.obtained_marks or 0),
    )
    evaluated_questions = [item for item in question_results if item.get("awarded_marks") is not None]
    positive_marks_earned = round(sum(max(0.0, float(item["awarded_marks"])) for item in evaluated_questions), 2)
    negative_marks_deducted = round(sum(abs(min(0.0, float(item["awarded_marks"]))) for item in evaluated_questions), 2)
    correct_questions = sum(1 for item in question_results if item["outcome"] == "correct")
    wrong_questions = sum(1 for item in question_results if item["outcome"] == "incorrect")
    partially_correct_questions = sum(1 for item in question_results if item["outcome"] == "partial")
    unanswered_questions = sum(1 for item in question_results if item["outcome"] == "unanswered")
    creator = db.query(User).filter(User.id == exam.created_by).first() if exam else None

    return {
        "result_id": result.id,
        "session_id": session.id,
        "exam_id": session.exam_id,
        "exam_title": exam.title if exam else None,
        "subject": exam.subject if exam else None,
        "exam_details": {
            "duration_minutes": exam.duration_minutes if exam else None,
            "total_questions": len(question_results),
            "total_marks": float(result.total_marks) if result.total_marks is not None else None,
            "negative_marking_enabled": exam.negative_marking if exam else None,
            "proctoring_enabled": exam.proctoring_enabled if exam else None,
            "max_tab_switch_warnings": exam.max_tab_switch_warnings if exam else None,
            "start_time": exam.start_time.isoformat() if exam and exam.start_time else None,
            "end_time": exam.end_time.isoformat() if exam and exam.end_time else None,
            "creator_name": creator.full_name if creator else None,
        },
        **_exam_attribution(session, exam, db),
        "positive_marks_earned": positive_marks_earned,
        "negative_marks_deducted": negative_marks_deducted,
        "maximum_positive_marks": round(sum(float(item.get("maximum_marks") or 0) for item in question_results), 2),
        "configured_negative_marks": round(sum(float(item.get("negative_marks") or 0) for item in question_results), 2),
        "evaluated_questions": len(evaluated_questions),
        "correct_questions": correct_questions,
        "wrong_questions": wrong_questions,
        "partially_correct_questions": partially_correct_questions,
        "unanswered_questions": unanswered_questions,
        "submitted_at": session.submitted_at,
        "published_at": result.published_at,
        "last_updated_at": result.evaluated_at,
        "face_photo_url": f"/results/sessions/{session.id}/face-photo" if face_photo_available else None,
        "total_marks": result.total_marks,
        "obtained_marks": result.obtained_marks,
        "percentage": result.percentage,
        "grade": result.grade or _letter_grade(result.percentage),
        "percentile": percentile,
        "cohort_distribution": _get_cohort_distribution(
            db,
            session.exam_id,
            result.id,
        ),
        "question_results": question_results,
    }


def _letter_grade(percentage):
    score = float(percentage or 0)
    if score >= 90:
        return "A+"
    if score >= 80:
        return "A"
    if score >= 70:
        return "B"
    if score >= 60:
        return "C"
    if score >= 50:
        return "D"
    return "F"


@router.get("/exams/{exam_id}")
def get_exam_results_for_staff(
    exam_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return student-by-student result status for the exam owner or Admin."""
    role = getattr(current_user.role, "value", current_user.role)
    if not current_user.is_active or role not in {"admin", "examiner"}:
        raise HTTPException(status_code=403, detail="Only active exam staff can view examination results.")

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Exam not found.")
    if role == "examiner" and exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="You can view results only for examinations you created.")

    rows = db.query(
        ExamSession,
        User,
        Result,
        ExamSession.face_capture_data.isnot(None).label("face_photo_available"),
    ).options(
        defer(ExamSession.face_capture_data)
    ).join(
        User, User.id == ExamSession.student_id
    ).outerjoin(
        Result, Result.session_id == ExamSession.id
    ).filter(
        ExamSession.exam_id == exam_id
    ).order_by(
        ExamSession.submitted_at.desc(),
        ExamSession.id.desc(),
    ).all()
    attribution_by_pair = _exam_attribution_batch(
        [(session, exam) for session, student, result, face_photo_available in rows],
        db,
    )
    creator = db.query(User).filter(User.id == exam.created_by).first()

    return {
        "exam_id": exam.id,
        "exam_title": exam.title,
        "creator_name": creator.full_name if creator else "Unknown",
        "total_students": len(rows),
        "results": [
            {
                "session_id": session.id,
                "student_id": student.id,
                "student_name": student.full_name,
                **attribution_by_pair[(exam.id, session.student_id)],
                "session_status": session.status,
                "submitted_at": session.submitted_at,
                "face_photo_available": bool(face_photo_available),
                "face_photo_url": f"/grading/sessions/{session.id}/face-photo" if face_photo_available else None,
                "result_published": bool(result and result.is_published),
                "result_ready": bool(result and result.evaluated_at is not None),
                "evaluated_at": result.evaluated_at if result else None,
                "mark_revision_count": int(session.mark_revision_count or 0),
                "mark_revisions_remaining": max(0, 3 - int(session.mark_revision_count or 0)),
                "total_marks": result.total_marks if result else None,
                "obtained_marks": result.obtained_marks if result else None,
                "percentage": result.percentage if result else None,
                "grade": (result.grade or _letter_grade(result.percentage)) if result and result.evaluated_at is not None else None,
            }
            for session, student, result, face_photo_available in rows
        ],
    }


@router.get("/staff/history")
def get_staff_result_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Return historical examination performance visible to this staff member."""
    role = getattr(current_user.role, "value", current_user.role)
    if not current_user.is_active or role not in {"admin", "examiner"}:
        raise HTTPException(status_code=403, detail="Only active exam staff can view result history.")

    query = db.query(Result, ExamSession, Exam, User).options(
        defer(ExamSession.face_capture_data)
    ).join(
        ExamSession, Result.session_id == ExamSession.id
    ).join(
        Exam, Exam.id == ExamSession.exam_id
    ).join(
        User, User.id == ExamSession.student_id
    )
    if role == "examiner":
        query = query.filter(Exam.created_by == current_user.id)

    rows = query.order_by(
        ExamSession.submitted_at.desc(),
        Result.id.desc(),
    ).limit(1000).all()
    attribution_by_pair = _exam_attribution_batch(
        [(session, exam) for result, session, exam, student in rows],
        db,
    )

    return {
        "total": len(rows),
        "results": [
            {
                "result_id": result.id,
                "session_id": session.id,
                "exam_id": exam.id,
                "exam_title": exam.title,
                **attribution_by_pair[(exam.id, session.student_id)],
                "student_id": student.id,
                "student_name": student.full_name,
                "submitted_at": session.submitted_at,
                "published": bool(result.is_published),
                "result_ready": bool(result.evaluated_at is not None or result.is_published or result.evaluation_type is not None),
                "evaluated_at": result.evaluated_at,
                "mark_revision_count": int(session.mark_revision_count or 0),
                "mark_revisions_remaining": max(0, 3 - int(session.mark_revision_count or 0)),
                "total_marks": result.total_marks,
                "obtained_marks": result.obtained_marks,
                "percentage": result.percentage,
                "grade": (result.grade or _letter_grade(result.percentage)) if result.percentage is not None else None,
                "evaluation_type": result.evaluation_type if (result.evaluated_at is not None or result.is_published or result.evaluation_type is not None) else None,
                "evaluator_name": result.evaluator_name if (result.evaluated_at is not None or result.is_published or result.evaluation_type is not None) else None,
            }
            for result, session, exam, student in rows
        ],
    }
