import hashlib
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Response, status
from pydantic import BaseModel, Field, ValidationError
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer, selectinload

from app.database import get_db
from app.dependencies import require_role
from app.models import Question, Option, ExamQuestion, ExamSession, Answer, Exam, User, AdminActivityLog
from app.question_bank_models import QuestionCollection, QuestionCollectionItem, ExaminerPDFQuestionBank
from app.schemas import QuestionCreate
from app.services.question_validation import validate_question
from app.services.ocr_service import validate_image_bytes
from app.services.exam_config import normalize_to_naive_utc


router = APIRouter(prefix="/question-banks", tags=["Question Banks"])


class QuestionBankCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    subject: str | None = Field(default=None, max_length=100)


class ExamQuestionSelection(BaseModel):
    question_ids: list[int] = Field(default_factory=list)


def _get_bank(db: Session, bank_id: int):
    bank = db.query(QuestionCollection).filter(QuestionCollection.id == bank_id).first()
    if bank is None:
        raise HTTPException(status_code=404, detail="Question bank not found.")
    return bank


def _get_owned_bank(db: Session, bank_id: int, user_id: int):
    bank = db.query(QuestionCollection).filter(
        QuestionCollection.id == bank_id,
        QuestionCollection.created_by == user_id,
    ).first()
    if bank is None:
        raise HTTPException(status_code=404, detail="Question bank not found.")
    return bank


def _ensure_exam_bank_not_started(exam: Exam, db: Session):
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    if scheduled_start is not None and now_utc >= scheduled_start:
        raise HTTPException(
            status_code=409,
            detail="The examination has started. Its question bank can no longer be changed.",
        )
    if db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam.id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first() is not None:
        raise HTTPException(status_code=409, detail="A student examination session has started. Its question bank can no longer be changed.")
    for session in db.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.started_at.is_(None),
        ExamSession.status == "not_started",
    ).all():
        session.selected_question_ids = None


@router.post("/", status_code=status.HTTP_201_CREATED)
def create_question_bank(
    data: QuestionBankCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    if not data.name.strip():
        raise HTTPException(status_code=400, detail="Enter a question bank name.")
    bank = QuestionCollection(
        name=data.name.strip(),
        description=data.description,
        subject=data.subject,
        created_by=current_user.id,
    )
    db.add(bank)
    db.flush()
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_bank_created", details={"bank_id": bank.id, "bank_name": bank.name}))
    db.commit()
    db.refresh(bank)
    return {"message": "Question bank created.", "bank_id": bank.id}


def _serialize_question_banks(db: Session, bank_owner_rows):
    """Serialize many question banks with one shared question-summary query."""
    rows = list(bank_owner_rows)
    bank_ids = [bank.id for bank, _ in rows]
    stats_by_bank = {}
    question_rows = db.query(
        QuestionCollectionItem.collection_id,
        Question.question_type,
        Question.difficulty,
        Question.marks,
    ).join(
        Question, Question.id == QuestionCollectionItem.question_id
    ).filter(
        QuestionCollectionItem.collection_id.in_(bank_ids or [-1])
    ).all()

    for bank_id, question_type, difficulty, marks in question_rows:
        stats = stats_by_bank.setdefault(bank_id, {
            "question_count": 0,
            "question_types": {},
            "difficulty_counts": {},
            "question_type_difficulty_counts": {},
            "maximum_marks": 0.0,
        })
        type_name = getattr(question_type, "value", question_type)
        level = (difficulty or "unspecified").casefold()
        stats["question_count"] += 1
        stats["question_types"][type_name] = stats["question_types"].get(type_name, 0) + 1
        stats["difficulty_counts"][level] = stats["difficulty_counts"].get(level, 0) + 1
        type_counts = stats["question_type_difficulty_counts"].setdefault(type_name, {})
        type_counts[level] = type_counts.get(level, 0) + 1
        stats["maximum_marks"] += float(marks or 0)

    serialized = []
    for bank, owner in rows:
        stats = stats_by_bank.get(bank.id, {
            "question_count": 0,
            "question_types": {},
            "difficulty_counts": {},
            "question_type_difficulty_counts": {},
            "maximum_marks": 0.0,
        })
        serialized.append({
            "id": bank.id,
            "name": bank.name,
            "description": bank.description,
            "subject": bank.subject,
            "question_count": stats["question_count"],
            "question_types": stats["question_types"],
            "difficulty_counts": stats["difficulty_counts"],
            "question_type_difficulty_counts": stats["question_type_difficulty_counts"],
            "maximum_marks": stats["maximum_marks"],
            "created_by": owner.id if owner else bank.created_by,
            "created_by_name": owner.full_name if owner else "Deleted user",
            "created_by_role": owner.role if owner else "unknown",
            "created_at": bank.created_at,
        })
    return serialized


@router.get("/browse")
def browse_question_banks(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin", "examiner")),
):
    """Show every Admin and Examiner question bank in read-only browsing."""
    rows = db.query(QuestionCollection, User).outerjoin(
        User, User.id == QuestionCollection.created_by
    ).order_by(QuestionCollection.created_at.desc(), QuestionCollection.id.desc()).all()
    return _serialize_question_banks(db, rows)


@router.get("/")
def list_question_banks(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin", "examiner")),
):
    """Return only the signed-in creator's question banks for management."""
    banks = db.query(QuestionCollection).filter(
        QuestionCollection.created_by == current_user.id
    ).order_by(QuestionCollection.created_at.desc(), QuestionCollection.id.desc()).all()
    return _serialize_question_banks(db, [(bank, current_user) for bank in banks])




@router.get("/pdf")
def list_examiner_pdf_question_banks(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """List only PDF question-bank files uploaded by the signed-in examiner."""
    rows = db.query(
        ExaminerPDFQuestionBank.id,
        ExaminerPDFQuestionBank.name,
        ExaminerPDFQuestionBank.original_filename,
        ExaminerPDFQuestionBank.created_at,
        func.length(ExaminerPDFQuestionBank.file_data).label("size_bytes"),
    ).filter(
        ExaminerPDFQuestionBank.created_by == current_user.id
    ).order_by(
        ExaminerPDFQuestionBank.created_at.desc(),
        ExaminerPDFQuestionBank.id.desc(),
    ).all()
    return [{
        "id": row.id,
        "name": row.name,
        "original_filename": row.original_filename,
        "created_at": row.created_at,
        "size_bytes": int(row.size_bytes or 0),
    } for row in rows]


@router.get("/pdf/browse")
def browse_all_pdf_question_banks(
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin", "examiner")),
):
    """Allow Admins and Examiners to browse every uploaded PDF for examination sources."""
    rows = db.query(
        ExaminerPDFQuestionBank.id,
        ExaminerPDFQuestionBank.name,
        ExaminerPDFQuestionBank.original_filename,
        ExaminerPDFQuestionBank.created_at,
        func.length(ExaminerPDFQuestionBank.file_data).label("size_bytes"),
        ExaminerPDFQuestionBank.created_by,
        User,
    ).outerjoin(
        User, User.id == ExaminerPDFQuestionBank.created_by
    ).order_by(
        ExaminerPDFQuestionBank.created_at.desc(),
        ExaminerPDFQuestionBank.id.desc(),
    ).all()
    return [{
        "id": bank_id,
        "name": bank_name,
        "original_filename": original_filename,
        "created_at": created_at,
        "size_bytes": int(size_bytes or 0),
        "created_by": created_by,
        "created_by_name": owner.full_name if owner else "Deleted account",
    } for bank_id, bank_name, original_filename, created_at, size_bytes, created_by, owner in rows]


@router.get("/pdf/{pdf_bank_id}/view")
def view_pdf_question_bank_as_admin(
    pdf_bank_id: int,
    db: Session = Depends(get_db),
    current_admin=Depends(require_role("admin")),
):
    """Stream an uploaded PDF for Admin viewing only; no edit or delete operation is exposed."""
    row = db.query(ExaminerPDFQuestionBank).filter(
        ExaminerPDFQuestionBank.id == pdf_bank_id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="PDF question bank not found.")
    safe_filename = row.original_filename.replace('"', "").replace(chr(13), "").replace(chr(10), "")
    return Response(
        content=row.file_data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_filename}"'},
    )


@router.post("/pdf", status_code=status.HTTP_201_CREATED)
async def upload_examiner_pdf_question_bank(
    name: str = Form(..., min_length=1, max_length=150),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Save a named PDF upload, owned by the signed-in examiner."""
    clean_name = name.strip()
    if not clean_name:
        raise HTTPException(status_code=400, detail="Enter a name for this PDF question bank.")
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail="Upload a PDF file.")
    if file.content_type not in {"application/pdf", "application/octet-stream"}:
        raise HTTPException(status_code=415, detail="The uploaded file must be a PDF.")
    contents = await file.read(15 * 1024 * 1024 + 1)
    if not contents:
        raise HTTPException(status_code=400, detail="The selected PDF file is empty.")
    if len(contents) > 15 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="PDF files must be 15 MB or smaller.")
    if not contents.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="The selected file is not a valid PDF.")

    # Check that the file is a readable PDF, not merely a renamed file with a PDF header.
    try:
        pdf_reader = PdfReader(io.BytesIO(contents), strict=False)
        if pdf_reader.is_encrypted:
            raise HTTPException(status_code=400, detail="Password-protected PDFs are not supported. Upload an unlocked PDF.")
        if len(pdf_reader.pages) < 1:
            raise HTTPException(status_code=400, detail="The PDF must contain at least one page.")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="The PDF is damaged or cannot be opened. Upload a valid, readable PDF.")

    original_filename = file.filename.replace(chr(92), "/").split("/")[-1][:255]
    content_sha256 = hashlib.sha256(contents).hexdigest()
    duplicate_pdf = db.query(ExaminerPDFQuestionBank).filter(
        ExaminerPDFQuestionBank.created_by == current_user.id,
        ExaminerPDFQuestionBank.content_sha256 == content_sha256,
    ).first()
    if duplicate_pdf is not None:
        raise HTTPException(
            status_code=409,
            detail=f"This PDF is already saved as '{duplicate_pdf.name}'. Open your PDF library and use the existing file.",
        )

    row = ExaminerPDFQuestionBank(
        name=clean_name,
        original_filename=original_filename,
        content_type="application/pdf",
        file_data=contents,
        content_sha256=content_sha256,
        created_by=current_user.id,
    )
    db.add(row)
    db.flush()
    db.add(AdminActivityLog(
        actor_user_id=current_user.id,
        action="pdf_question_bank_uploaded",
        details={"pdf_bank_id": row.id, "pdf_bank_name": row.name, "filename": original_filename},
    ))
    db.commit()
    db.refresh(row)
    return {"message": "PDF question bank uploaded.", "pdf_bank_id": row.id}


@router.get("/pdf/{pdf_bank_id}/download")
def download_examiner_pdf_question_bank(
    pdf_bank_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    row = db.query(ExaminerPDFQuestionBank).filter(
        ExaminerPDFQuestionBank.id == pdf_bank_id,
        ExaminerPDFQuestionBank.created_by == current_user.id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="PDF question bank not found.")
    safe_filename = row.original_filename.replace('"', "").replace(chr(13), "").replace(chr(10), "")
    return Response(
        content=row.file_data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}"'},
    )


@router.delete("/pdf/{pdf_bank_id}")
def delete_examiner_pdf_question_bank(
    pdf_bank_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    row = db.query(ExaminerPDFQuestionBank).filter(
        ExaminerPDFQuestionBank.id == pdf_bank_id,
        ExaminerPDFQuestionBank.created_by == current_user.id,
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="PDF question bank not found.")
    db.add(AdminActivityLog(
        actor_user_id=current_user.id,
        action="pdf_question_bank_deleted",
        details={"pdf_bank_id": row.id, "pdf_bank_name": row.name},
    ))
    db.delete(row)
    db.commit()
    return {"message": "PDF question bank deleted."}


@router.patch("/{bank_id}")
def update_question_bank(
    bank_id: int,
    data: QuestionBankCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    if not data.name.strip():
        raise HTTPException(status_code=400, detail="Enter a question bank name.")
    bank.name = data.name.strip()
    bank.description = data.description
    bank.subject = data.subject
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_bank_updated", details={"bank_id": bank.id, "bank_name": bank.name}))
    db.commit()
    return {"message": "Question bank updated."}


@router.delete("/{bank_id}")
def delete_question_bank(
    bank_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    question_ids = [
        row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
            QuestionCollectionItem.collection_id == bank.id
        ).all()
    ]
    db.query(QuestionCollectionItem).filter(
        QuestionCollectionItem.collection_id == bank.id
    ).delete(synchronize_session=False)

    unique_question_ids = list(set(question_ids))
    questions_by_id = {
        question.id: question
        for question in db.query(Question).options(
            selectinload(Question.options)
        ).filter(Question.id.in_(unique_question_ids or [-1])).all()
    }
    collection_question_ids = {
        row[0] for row in db.query(QuestionCollectionItem.question_id).filter(
            QuestionCollectionItem.question_id.in_(unique_question_ids or [-1])
        ).distinct().all()
    }
    linked_rows_by_question = {}
    linked_rows = db.query(ExamQuestion).filter(
        ExamQuestion.question_id.in_(unique_question_ids or [-1])
    ).all()
    for linked_row in linked_rows:
        linked_rows_by_question.setdefault(linked_row.question_id, []).append(linked_row)
    linked_exam_ids = {row.exam_id for row in linked_rows}
    exams_with_sessions = {
        row[0] for row in db.query(ExamSession.exam_id).filter(
            ExamSession.exam_id.in_(linked_exam_ids or {-1})
        ).distinct().all()
    }
    answered_question_ids = {
        row[0] for row in db.query(Answer.question_id).filter(
            Answer.question_id.in_(unique_question_ids or [-1])
        ).distinct().all()
    }

    removable_question_ids = []
    for question_id in unique_question_ids:
        question = questions_by_id.get(question_id)
        if question is None or question.created_by != current_user.id:
            continue
        if question_id in collection_question_ids:
            continue

        can_remove = True
        for linked_row in linked_rows_by_question.get(question_id, []):
            if linked_row.exam_id in exams_with_sessions:
                can_remove = False
                break
            linked_row.question_id = _copy_question_for_exam(
                db, question, current_user.id
            ).id

        if not can_remove or question_id in answered_question_ids:
            continue
        removable_question_ids.append(question_id)

    if removable_question_ids:
        db.query(Question).filter(
            Question.source_question_id.in_(removable_question_ids)
        ).update({Question.source_question_id: None}, synchronize_session=False)
        for question_id in removable_question_ids:
            question = questions_by_id.get(question_id)
            if question is not None:
                db.delete(question)

    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_bank_deleted", details={"bank_id": bank.id, "bank_name": bank.name}))
    db.delete(bank)
    db.commit()
    return {"message": "Question bank deleted. Questions used in other banks, examinations, or student records were kept."}


@router.get("/{bank_id}/questions")
def list_bank_questions(
    bank_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("admin", "examiner")),
):
    # Examiners may preview questions from any bank for read-only examination selection.
    # Editing and deletion routes continue to enforce bank ownership.
    bank = _get_bank(db, bank_id)
    rows = db.query(
        QuestionCollectionItem,
        Question,
        (Question.question_image_data.isnot(None) | Question.question_image_path.isnot(None)).label("question_image_available"),
        Question.expected_answer_image_data.isnot(None).label("expected_answer_image_available"),
    ).options(
        defer(Question.question_image_data),
        defer(Question.expected_answer_image_data),
    ).join(
        Question, Question.id == QuestionCollectionItem.question_id
    ).filter(QuestionCollectionItem.collection_id == bank.id).order_by(
        QuestionCollectionItem.id
    ).all()

    question_ids = [question.id for _, question, _, _ in rows]
    option_rows = db.query(Option).filter(
        Option.question_id.in_(question_ids or [-1])
    ).order_by(Option.question_id.asc(), Option.id.asc()).all()
    options_by_question = {}
    for option in option_rows:
        options_by_question.setdefault(option.question_id, []).append(option)

    result = []
    for item, question, question_image_available, expected_answer_image_available in rows:
        options = options_by_question.get(question.id, [])
        result.append({
            "id": question.id,
            "source_question_id": question.source_question_id,
            "question_text": question.question_text,
            "question_type": getattr(question.question_type, "value", question.question_type),
            "subject": question.subject,
            "difficulty": question.difficulty,
            "expected_answer": question.expected_answer,
            "model_answer_text": question.model_answer_text,
            "marks": question.marks,
            "negative_marks": question.negative_marks,
            "tags": question.tags or [],
            "question_image_available": bool(question_image_available),
            "expected_answer_image_available": bool(expected_answer_image_available),
            "options": [
                {"id": option.id, "option_text": option.option_text, "is_correct": option.is_correct}
                for option in options
            ],
        })
    return result


@router.post("/select-for-exam/{exam_id}", status_code=status.HTTP_201_CREATED)
def copy_selected_bank_questions_to_exam(
    exam_id: int,
    data: ExamQuestionSelection,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Copy selected questions from any staff question banks into an exam."""
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can change its questions.")
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    post_start_addition = db.query(ExamSession.id).filter(
        ExamSession.exam_id == exam.id,
        (ExamSession.started_at.isnot(None)) | (ExamSession.status != "not_started"),
    ).first() is not None or (
        scheduled_start is not None and now_utc >= scheduled_start
    )
    if exam.published_at is not None and not post_start_addition:
        raise HTTPException(status_code=409, detail="Unpublish the examination before changing its question bank.")
    question_ids = data.question_ids
    if len(question_ids) != len(set(question_ids)):
        raise HTTPException(status_code=400, detail="Choose each question only once.")
    bank_question_ids = {row[0] for row in db.query(QuestionCollectionItem.question_id).filter(QuestionCollectionItem.question_id.in_(question_ids)).distinct().all()}
    if bank_question_ids != set(question_ids):
        raise HTTPException(status_code=400, detail="Some selected questions are not in a question bank.")
    source_rows = db.query(Question).filter(Question.id.in_(question_ids)).all()
    source_by_id = {question.id: question for question in source_rows}
    if len(source_by_id) != len(question_ids):
        raise HTTPException(status_code=404, detail="One or more selected questions could not be found.")
    selected_questions = [source_by_id[question_id] for question_id in question_ids]
    selected_source_ids = [
        question.source_question_id or question.id
        for question in selected_questions
    ]
    if len(selected_source_ids) != len(set(selected_source_ids)):
        raise HTTPException(
            status_code=400,
            detail="The same original question cannot be added more than once to one examination.",
        )
    # Imported questions must belong to a type/difficulty group allowed by
    # the exam configuration. A positive configured count makes the group
    # eligible; the pool may contain more questions than the required count.
    rules = exam.selection_rules or {}
    if not isinstance(rules, dict):
        raise HTTPException(status_code=400, detail="The examination question-level configuration is invalid.")

    def is_eligible_for_exam(question):
        question_type = getattr(question.question_type, "value", question.question_type)
        difficulty = (question.difficulty or "").casefold()
        if "group_counts" in rules:
            group_counts = rules.get("group_counts") or {}
            return isinstance(group_counts, dict) and group_counts.get(f"{difficulty}|{question_type}", 0) > 0
        if "difficulty" in rules and difficulty != rules["difficulty"]:
            return False
        difficulty_counts = rules.get("difficulty_counts")
        if difficulty_counts is not None and difficulty_counts.get(difficulty, 0) <= 0:
            return False
        type_counts = rules.get("question_type_counts")
        if type_counts is not None and type_counts.get(question_type, 0) <= 0:
            return False
        return True

    ineligible = [
        question for question in selected_questions
        if not is_eligible_for_exam(question)
    ]
    if ineligible:
        invalid_groups = sorted({
            f"{(question.difficulty or 'unspecified').casefold()}|{getattr(question.question_type, 'value', question.question_type)}"
            for question in ineligible
        })
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Every selected question must match a question type and difficulty level configured for this examination.",
                "ineligible_groups": invalid_groups,
            },
        )

    # Add to the existing examination pool; never remove questions already added.
    existing_assignments = db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).all()
    existing_question_ids = {row.question_id for row in existing_assignments}
    existing_source_ids = {
        row[0] for row in db.query(Question.source_question_id).filter(
            Question.id.in_(existing_question_ids),
            Question.source_question_id.isnot(None),
        ).all()
    } if existing_question_ids else set()
    # Include destination question IDs as well as their original source IDs.
    # This also blocks selecting a second copied version of the same source.
    existing_source_ids.update(existing_question_ids)
    # A source question is unique only within this destination examination.
    # Its original question-bank record remains reusable in other examinations.
    questions_to_add = [
        question for question in selected_questions
        if (question.source_question_id or question.id) not in existing_source_ids
    ]
    next_order = max((row.question_order or 0 for row in existing_assignments), default=0) + 1
    # Keep each imported question's original bank marks unless this exam
    # explicitly assigns marks by type/difficulty. Individual exam overrides
    # are stored in exam.selection_rules, never written back to the source bank.
    try:
        for order, source in enumerate(questions_to_add, start=next_order):
            source_type = getattr(source.question_type, "value", source.question_type)
            group_key = f"{(source.difficulty or 'unspecified').casefold()}|{source_type}"
            configured_group_marks = rules.get("marks_by_group") or {}
            effective_marks = (
                configured_group_marks.get(group_key, float(source.marks or 1.0))
                if isinstance(configured_group_marks, dict) and group_key in configured_group_marks
                else float(source.marks or 1.0)
            )
            copied = Question(
                question_text=source.question_text, question_type=source.question_type,
                subject=source.subject, difficulty=source.difficulty,
                expected_answer=source.expected_answer, model_answer_text=source.model_answer_text,
                question_image_path=source.question_image_path,
                question_image_data=source.question_image_data,
                question_image_mime_type=source.question_image_mime_type,
                expected_answer_image_data=source.expected_answer_image_data,
                expected_answer_image_mime_type=source.expected_answer_image_mime_type,
                marks=effective_marks,
                negative_marks=float(source.negative_marks or 0) if exam.negative_marking else 0.0,
                tags=list(source.tags or []), created_by=current_user.id,
                source_question_id=source.source_question_id or source.id,
            )
            db.add(copied)
            db.flush()
            for option in source.options:
                db.add(Option(question_id=copied.id, option_text=option.option_text, is_correct=option.is_correct))
            configured_time_limits = rules.get("question_time_limits", {})
            source_type = getattr(source.question_type, "value", source.question_type)
            timer_group = f"{source.difficulty}|{source_type}"
            db.add(ExamQuestion(
                exam_id=exam.id,
                question_id=copied.id,
                question_order=order,
                question_time_limit_seconds=configured_time_limits.get(timer_group),
            ))
        source_rules = dict(rules)
        if source_rules.get("question_source_mode") == "both" or source_rules.get("pdf_source_ids"):
            source_rules["question_source_mode"] = "both"
        else:
            source_rules["question_source_mode"] = "bank"
        exam.selection_rules = source_rules
        db.flush()
        if post_start_addition and questions_to_add:
            from app.routers.exams import _reallocate_unstarted_assigned_papers
            try:
                _reallocate_unstarted_assigned_papers(exam, db)
            except ValueError as error:
                raise HTTPException(status_code=409, detail=str(error)) from error
        db.add(AdminActivityLog(actor_user_id=current_user.id, action="exam_questions_copied_from_banks", details={"exam_id": exam.id, "source_question_ids": [question.id for question in questions_to_add], "question_count": len(questions_to_add)}))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return {
        "message": (
            f"{len(questions_to_add)} question(s) added. Started papers were preserved and unstarted papers were reallocated."
            if post_start_addition and questions_to_add else
            f"{len(questions_to_add)} question(s) added to this examination."
            if questions_to_add else
            "All selected questions are already present in this examination."
        ),
        "exam_id": exam.id,
        "question_count": len(questions_to_add),
        "total_question_count": len(existing_assignments) + len(questions_to_add),
    }


def _copy_question_for_exam(db: Session, source: Question, user_id: int):
    copied = Question(
        question_text=source.question_text,
        question_type=source.question_type,
        subject=source.subject,
        difficulty=source.difficulty,
        expected_answer=source.expected_answer,
        model_answer_text=source.model_answer_text,
        question_image_path=source.question_image_path,
        question_image_data=source.question_image_data,
        question_image_mime_type=source.question_image_mime_type,
        expected_answer_image_data=source.expected_answer_image_data,
        expected_answer_image_mime_type=source.expected_answer_image_mime_type,
        marks=source.marks,
        negative_marks=source.negative_marks,
        tags=list(source.tags or []),
        created_by=user_id,
        source_question_id=None,
    )
    db.add(copied)
    db.flush()
    for option in source.options:
        db.add(Option(question_id=copied.id, option_text=option.option_text, is_correct=option.is_correct))
    return copied


@router.post("/{bank_id}/questions/with-images", status_code=status.HTTP_201_CREATED)
async def add_question_to_bank_with_images(
    bank_id: int,
    question_data: str = Form(...),
    question_image: UploadFile | None = File(default=None),
    expected_answer_image: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    """Create a bank question and store its optional images in PostgreSQL."""

    bank = _get_owned_bank(db, bank_id, current_user.id)
    try:
        data = QuestionCreate.model_validate_json(question_data)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=str(error))

    async def read_image(upload: UploadFile | None):
        if upload is None:
            return None, None
        image_bytes = await upload.read(10 * 1024 * 1024 + 1)
        try:
            validate_image_bytes(image_bytes)
            image_format = Image.open(io.BytesIO(image_bytes)).format
        except HTTPException:
            raise
        except (OSError, ValueError):
            raise HTTPException(status_code=400, detail="Upload a valid image file.")
        mime_types = {
            "JPEG": "image/jpeg",
            "PNG": "image/png",
            "WEBP": "image/webp",
            "TIFF": "image/tiff",
            "BMP": "image/bmp",
        }
        media_type = mime_types.get(image_format)
        if media_type is None:
            raise HTTPException(status_code=415, detail="Supported image formats are JPEG, PNG, WEBP, TIFF and BMP.")
        return image_bytes, media_type

    prompt_image_data, prompt_image_mime = await read_image(question_image)
    expected_image_data, expected_image_mime = await read_image(expected_answer_image)

    question_type = getattr(data.question_type, "value", data.question_type)
    options = data.options or []
    try:
        validate_question(
            question_type,
            data.question_text or "",
            data.marks,
            options,
            data.negative_marks,
            data.correct_option_index,
            data.correct_option_indices,
            has_question_image=bool(prompt_image_data),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    if bank.subject and (data.subject or "").casefold() != bank.subject.casefold():
        raise HTTPException(status_code=400, detail="The question subject must match this question bank.")

    tags = list(data.tags or [])
    if data.topic and data.topic not in tags:
        tags.append(data.topic)

    question = Question(
        question_text=(data.question_text or "").strip(),
        question_type=question_type,
        subject=data.subject,
        difficulty=data.difficulty.value,
        expected_answer=data.expected_answer,
        model_answer_text=data.model_answer_text,
        question_image_path=f"neon:{prompt_image_mime}" if prompt_image_data else None,
        question_image_data=prompt_image_data,
        question_image_mime_type=prompt_image_mime,
        expected_answer_image_data=expected_image_data,
        expected_answer_image_mime_type=expected_image_mime,
        marks=data.marks,
        negative_marks=data.negative_marks,
        tags=tags,
        created_by=current_user.id,
    )
    try:
        db.add(question)
        db.flush()
        for index, option_text in enumerate(options):
            is_correct = (
                question_type == "MCQ" and index == data.correct_option_index
            ) or (
                question_type == "multi_select" and index in (data.correct_option_indices or [])
            )
            db.add(Option(question_id=question.id, option_text=option_text, is_correct=is_correct))
        db.add(QuestionCollectionItem(collection_id=bank.id, question_id=question.id))
        db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_added_to_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question.id}))
        db.commit()
        db.refresh(question)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="The question could not be saved.")
    return {
        "message": "Question added to the question bank.",
        "question_id": question.id,
        "question_image_available": bool(prompt_image_data),
        "expected_answer_image_available": bool(expected_image_data),
        "storage": "neon_postgresql",
    }


@router.patch("/{bank_id}/questions/{question_id}")
def update_bank_question(
    bank_id: int,
    question_id: int,
    data: QuestionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    question = db.query(Question).join(
        QuestionCollectionItem, QuestionCollectionItem.question_id == Question.id
    ).filter(
        QuestionCollectionItem.collection_id == bank.id,
        Question.id == question_id,
        Question.created_by == current_user.id,
    ).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found in your question bank.")

    question_type = getattr(data.question_type, "value", data.question_type)
    options = data.options or []
    try:
        validate_question(question_type, data.question_text, data.marks, options,
            data.negative_marks, data.correct_option_index, data.correct_option_indices,
            has_question_image=bool(question.question_image_path))
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))
    if bank.subject and (data.subject or "").casefold() != bank.subject.casefold():
        raise HTTPException(status_code=400, detail="The question subject must match this question bank.")

    # Older examinations may still point directly to a bank question. Give
    # those examinations their own copy before changing the original question.
    linked_rows = db.query(ExamQuestion).filter(ExamQuestion.question_id == question.id).all()
    linked_exam_ids = {row[0] for row in db.query(ExamSession.exam_id).filter(
        ExamSession.exam_id.in_({linked_row.exam_id for linked_row in linked_rows} or {-1})
    ).distinct().all()}
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    for linked_row in linked_rows:
        linked_exam = db.query(Exam).filter(Exam.id == linked_row.exam_id).first()
        scheduled_start = normalize_to_naive_utc(linked_exam.start_time) if linked_exam else None
        schedule_has_started = scheduled_start is not None and now_utc >= scheduled_start
        if linked_row.exam_id in linked_exam_ids or schedule_has_started:
            raise HTTPException(status_code=409, detail="This question is used by an examination that already has student sessions and cannot be changed safely.")
        linked_row.question_id = _copy_question_for_exam(db, question, current_user.id).id

    tags = list(data.tags or [])
    if data.topic and data.topic not in tags:
        tags.append(data.topic)
    question.question_text = (data.question_text or "").strip()
    question.question_type = question_type
    question.subject = data.subject
    question.difficulty = data.difficulty.value
    question.expected_answer = data.expected_answer
    question.model_answer_text = data.model_answer_text
    question.marks = data.marks
    question.negative_marks = data.negative_marks
    question.tags = tags
    db.query(Option).filter(Option.question_id == question.id).delete(synchronize_session=False)
    for index, option_text in enumerate(options):
        correct = (question_type == "MCQ" and index == data.correct_option_index) or (question_type == "multi_select" and index in (data.correct_option_indices or []))
        db.add(Option(question_id=question.id, option_text=option_text, is_correct=correct))
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_updated_in_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question.id}))
    db.commit()
    return {"message": "Question updated in your question bank.", "question_id": question.id}


@router.delete("/{bank_id}/questions/{question_id}/delete")
def delete_bank_question(
    bank_id: int,
    question_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    question = db.query(Question).join(
        QuestionCollectionItem, QuestionCollectionItem.question_id == Question.id
    ).filter(
        QuestionCollectionItem.collection_id == bank.id,
        Question.id == question_id,
        Question.created_by == current_user.id,
    ).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found in your question bank.")
    if db.query(Answer.id).filter(Answer.question_id == question.id).first():
        raise HTTPException(status_code=409, detail="This question is linked to student answers and cannot be deleted.")

    linked_rows = db.query(ExamQuestion).filter(ExamQuestion.question_id == question.id).all()
    linked_exam_ids = {row[0] for row in db.query(ExamSession.exam_id).filter(
        ExamSession.exam_id.in_({linked_row.exam_id for linked_row in linked_rows} or {-1})
    ).distinct().all()}
    for linked_row in linked_rows:
        if linked_row.exam_id in linked_exam_ids:
            raise HTTPException(status_code=409, detail="This question is used by an examination that already has student sessions and cannot be deleted safely.")
        linked_row.question_id = _copy_question_for_exam(db, question, current_user.id).id

    # Older snapshots may keep a source reference. The copied question stays
    # unchanged, while the original can be deleted from the question banks.
    db.query(Question).filter(Question.source_question_id == question.id).update(
        {Question.source_question_id: None}, synchronize_session=False
    )
    db.query(QuestionCollectionItem).filter(
        QuestionCollectionItem.question_id == question.id
    ).delete(synchronize_session=False)
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_deleted_from_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question.id}))
    db.delete(question)
    db.commit()
    return {"message": "Question deleted from your question banks. Existing examination copies were kept."}


@router.post("/{bank_id}/questions", status_code=status.HTTP_201_CREATED)
def add_question_to_bank(
    bank_id: int,
    data: QuestionCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    question_type = getattr(data.question_type, "value", data.question_type)
    options = data.options or []
    try:
        validate_question(
            question_type, data.question_text, data.marks, options,
            data.negative_marks, data.correct_option_index,
            data.correct_option_indices,
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))

    if bank.subject and (data.subject or "").casefold() != bank.subject.casefold():
        raise HTTPException(status_code=400, detail="The question subject must match this question bank.")

    tags = list(data.tags or [])
    if data.topic and data.topic not in tags:
        tags.append(data.topic)

    question = Question(
        question_text=data.question_text,
        question_type=question_type,
        subject=data.subject,
        difficulty=data.difficulty.value,
        expected_answer=data.expected_answer,
        model_answer_text=data.model_answer_text,
        marks=data.marks,
        negative_marks=data.negative_marks,
        tags=tags,
        created_by=current_user.id,
    )
    try:
        db.add(question)
        db.flush()
        for index, option_text in enumerate(options):
            correct = (
                question_type == "MCQ" and index == data.correct_option_index
            ) or (
                question_type == "multi_select" and index in (data.correct_option_indices or [])
            )
            db.add(Option(question_id=question.id, option_text=option_text, is_correct=correct))
        db.add(QuestionCollectionItem(collection_id=bank.id, question_id=question.id))
        db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_added_to_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question.id}))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="The question could not be saved.")
    return {"message": "Question added to the question bank.", "question_id": question.id}


@router.post("/{bank_id}/questions/{question_id}")
def add_existing_question_to_bank(
    bank_id: int,
    question_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    question = db.query(Question).filter(
        Question.id == question_id,
        Question.created_by == current_user.id,
    ).first()
    if question is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    if bank.subject and question.subject and bank.subject.casefold() != question.subject.casefold():
        raise HTTPException(status_code=400, detail="The question subject must match this question bank.")
    if db.query(QuestionCollectionItem.id).filter_by(collection_id=bank.id, question_id=question.id).first():
        raise HTTPException(status_code=409, detail="This question is already in the question bank.")
    db.add(QuestionCollectionItem(collection_id=bank.id, question_id=question.id))
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_added_to_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question.id}))
    db.commit()
    return {"message": "Question added to the question bank."}


@router.delete("/{bank_id}/questions/{question_id}")
def remove_question_from_bank(
    bank_id: int,
    question_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    item = db.query(QuestionCollectionItem).filter_by(
        collection_id=bank.id, question_id=question_id
    ).first()
    if item is None:
        raise HTTPException(status_code=404, detail="Question is not in this bank.")
    db.add(AdminActivityLog(actor_user_id=current_user.id, action="question_removed_from_bank", details={"bank_id": bank.id, "bank_name": bank.name, "question_id": question_id}))
    db.delete(item)
    db.commit()
    return {"message": "Question removed from this bank. The saved question was kept."}


@router.post("/{bank_id}/use-in-exam/{exam_id}")
def use_bank_questions_in_exam(
    bank_id: int,
    exam_id: int,
    question_ids: list[int],
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    bank = _get_owned_bank(db, bank_id, current_user.id)
    from app.models import Exam

    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="Only the examination creator can change its questions.")
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam.id).first():
        raise HTTPException(status_code=409, detail="Questions cannot change after a student exam session has been created.")
    if not question_ids or len(question_ids) != len(set(question_ids)):
        raise HTTPException(status_code=400, detail="Choose one or more different questions.")
    if len(question_ids) < exam.total_questions:
        raise HTTPException(status_code=400, detail="Choose at least the examination question count.")
    items = db.query(QuestionCollectionItem).filter(
        QuestionCollectionItem.collection_id == bank.id,
        QuestionCollectionItem.question_id.in_(question_ids),
    ).all()
    if len(items) != len(question_ids):
        raise HTTPException(status_code=400, detail="Some selected questions are not in this question bank.")
    source_questions = db.query(Question).filter(
        Question.id.in_(question_ids),
        Question.created_by == current_user.id,
    ).all()
    if len(source_questions) != len(question_ids):
        raise HTTPException(status_code=403, detail="You can use only questions you created.")
    source_identity_ids = [question.source_question_id or question.id for question in source_questions]
    if len(source_identity_ids) != len(set(source_identity_ids)):
        raise HTTPException(status_code=400, detail="The same original question cannot be added more than once to one examination.")

    db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam.id).delete(synchronize_session=False)
    for order, source in enumerate(source_questions, start=1):
        copied = Question(
            question_text=source.question_text,
            question_type=source.question_type,
            subject=source.subject,
            difficulty=source.difficulty,
            expected_answer=source.expected_answer,
            model_answer_text=source.model_answer_text,
            question_image_path=source.question_image_path,
            question_image_data=source.question_image_data,
            question_image_mime_type=source.question_image_mime_type,
            expected_answer_image_data=source.expected_answer_image_data,
            expected_answer_image_mime_type=source.expected_answer_image_mime_type,
            marks=source.marks,
            negative_marks=source.negative_marks,
            tags=source.tags,
            created_by=current_user.id,
            source_question_id=source.source_question_id or source.id,
        )
        db.add(copied)
        db.flush()
        for option in source.options:
            db.add(Option(question_id=copied.id, option_text=option.option_text, is_correct=option.is_correct))
        configured_time_limits = (exam.selection_rules or {}).get("question_time_limits", {})
        source_type = getattr(source.question_type, "value", source.question_type)
        timer_group = f"{source.difficulty}|{source_type}"
        db.add(ExamQuestion(
            exam_id=exam.id,
            question_id=copied.id,
            question_order=order,
            question_time_limit_seconds=configured_time_limits.get(timer_group),
        ))
    db.commit()
    return {"message": "Selected questions were copied into the examination.", "exam_id": exam.id, "question_count": len(source_questions)}
