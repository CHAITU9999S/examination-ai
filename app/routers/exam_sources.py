"""Examination PDF sources and AI question generation."""

import asyncio
import hashlib
import io
import json
import os
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import require_role
from app.models import AdminActivityLog, Exam, ExamQuestion, ExamSession, Option, QuestionBank
from app.question_bank_models import ExaminerPDFQuestionBank
from app.services.ai_question_generation import generate_exam_questions_from_text
from app.services.question_validation import validate_question
from app.services.exam_config import normalize_to_naive_utc
from app.services.exam_marks import get_question_maximum_marks
from app.services.ai_provider import create_ai_client, get_ai_api_key, get_ai_model


router = APIRouter(prefix="/exams", tags=["Examination PDF Sources"])
MAX_PDF_BYTES = 15 * 1024 * 1024
ALLOWED_TYPES = {"MCQ", "multi_select", "short_answer", "long_answer", "image_upload"}
ALLOWED_DIFFICULTIES = {"easy", "medium", "hard"}


def _owned_exam(db: Session, exam_id: int, user):
    exam = db.query(Exam).filter(Exam.id == exam_id).first()
    if exam is None:
        raise HTTPException(status_code=404, detail="Examination not found.")
    if exam.created_by != user.id:
        raise HTTPException(status_code=403, detail="You can only add PDF questions to your own examinations.")
    if db.query(ExamSession.id).filter(ExamSession.exam_id == exam_id).first():
        raise HTTPException(status_code=409, detail="The examination question pool is locked after a student session has been created.")
    scheduled_start = normalize_to_naive_utc(exam.start_time)
    from datetime import datetime, timezone
    if scheduled_start is not None and datetime.now(timezone.utc).replace(tzinfo=None) >= scheduled_start:
        raise HTTPException(status_code=409, detail="The examination has started. Its question pool can no longer be changed.")
    return exam


def _ocr_pdf_pages(contents: bytes, filename: str, page_indexes: list[int]) -> dict[int, str]:
    """Extract text from scanned PDF pages using the configured vision model."""
    if not get_ai_api_key(allow_openai_fallback=True):
        raise HTTPException(
            status_code=503,
            detail=f"{filename}: OCR for scanned pages requires MENTORS_API_KEY or OPENAI_API_KEY.",
        )
    if len(page_indexes) > 80:
        raise HTTPException(status_code=413, detail=f"{filename}: OCR is limited to 80 scanned pages per PDF.")

    document = None
    try:
        import base64
        import pypdfium2 as pdfium

        document = pdfium.PdfDocument(contents)
        client = create_ai_client(allow_openai_fallback=True, timeout=90.0)
        model = get_ai_model("OPENAI_VISION_MODEL")
        extracted_pages: dict[int, str] = {}
        for page_index in page_indexes:
            page = document[page_index]
            bitmap = page.render(scale=1.6)
            image = bitmap.to_pil()
            image.thumbnail((1800, 1800))
            image_buffer = io.BytesIO()
            image.save(image_buffer, format="JPEG", quality=82, optimize=True)
            image_url = "data:image/jpeg;base64," + base64.b64encode(image_buffer.getvalue()).decode("ascii")
            response = client.chat.completions.create(
                model=model,
                temperature=0,
                max_tokens=3500,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a precise OCR engine. Transcribe visible content only. "
                            "Never solve questions, infer missing text, or invent unreadable characters."
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Transcribe all readable text from this examination source PDF page. "
                                    "Preserve headings, lists, equations, numbers, tables and answer-relevant details. "
                                    "Mark genuinely unreadable portions as [unreadable]. Return only the transcription."
                                ),
                            },
                            {"type": "image_url", "image_url": {"url": image_url}},
                        ],
                    },
                ],
            )
            extracted_pages[page_index] = (response.choices[0].message.content or "").strip()
        return extracted_pages
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(
            status_code=502,
            detail=f"{filename}: OCR could not process the scanned pages. Check the configured AI provider and try again.",
        ) from error
    finally:
        if document is not None:
            document.close()


def _read_pdf(contents: bytes, filename: str) -> str:
    if not contents:
        raise HTTPException(status_code=400, detail=f"{filename}: the PDF is empty.")
    if len(contents) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail=f"{filename}: each PDF must be 15 MB or smaller.")
    if not contents.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail=f"{filename}: this file is not a valid PDF.")
    try:
        reader = PdfReader(io.BytesIO(contents))
        if reader.is_encrypted:
            raise HTTPException(status_code=400, detail=f"{filename}: encrypted PDFs are not supported.")
        if not reader.pages:
            raise HTTPException(status_code=400, detail=f"{filename}: the PDF contains no pages.")
        text_parts = [page.extract_text() or "" for page in reader.pages]
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail=f"{filename}: the PDF is damaged or unreadable.")

    scanned_page_indexes = [index for index, page_text in enumerate(text_parts) if len(page_text.strip()) < 30]
    if scanned_page_indexes:
        ocr_text = _ocr_pdf_pages(contents, filename, scanned_page_indexes)
        for index, page_text in ocr_text.items():
            if page_text:
                text_parts[index] = page_text

    extracted = "\n".join(
        f"PAGE {index + 1}\n{part.strip()}"
        for index, part in enumerate(text_parts)
        if part.strip()
    )
    if len(extracted.strip()) < 40:
        raise HTTPException(status_code=422, detail=f"{filename}: no readable text could be extracted, even after OCR.")
    return extracted


@router.post("/{exam_id}/generate-from-pdf")
async def generate_questions_from_exam_pdfs(
    exam_id: int,
    pdf_bank_ids: str = Form(default="[]"),
    source_mode: str = Form(default="pdf"),
    files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    current_user=Depends(require_role("examiner")),
):
    exam = _owned_exam(db, exam_id, current_user)
    if source_mode not in {"pdf", "both"}:
        raise HTTPException(status_code=400, detail="Source mode must be PDF only or both PDF and Question Bank.")
    try:
        try:
            selected_ids = json.loads(pdf_bank_ids or "[]")
        except json.JSONDecodeError:
            raise HTTPException(status_code=400, detail="Selected PDF identifiers are invalid.")
        if not isinstance(selected_ids, list) or any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in selected_ids):
            raise HTTPException(status_code=400, detail="Selected PDF identifiers are invalid.")
        if len(selected_ids) != len(set(selected_ids)):
            raise HTTPException(status_code=400, detail="Select each PDF only once.")

        existing_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        previously_used_pdf_ids = {
            int(value) for value in (existing_rules.get("pdf_source_ids") or [])
            if str(value).isdigit()
        }
        if previously_used_pdf_ids.intersection(selected_ids):
            raise HTTPException(
                status_code=409,
                detail="This PDF has already been processed for this examination. Choose a different PDF or remove the previous source before generating again.",
            )

        saved_pdfs = []
        if selected_ids:
            saved_pdfs = db.query(ExaminerPDFQuestionBank).filter(
                ExaminerPDFQuestionBank.id.in_(selected_ids),
                ExaminerPDFQuestionBank.created_by == current_user.id,
            ).all()
            if len(saved_pdfs) != len(selected_ids):
                raise HTTPException(status_code=404, detail="One or more selected PDFs could not be found in your PDF library.")

        source_texts = []
        source_names = []
        for pdf in saved_pdfs:
            extracted_text = pdf.extracted_text
            if not extracted_text:
                extracted_text = await asyncio.to_thread(_read_pdf, pdf.file_data, pdf.original_filename)
                pdf.extracted_text = extracted_text
            source_texts.append(extracted_text)
            source_names.append(pdf.name)

        new_pdf_ids = []
        for upload in files:
            filename = (upload.filename or "uploaded.pdf").replace(chr(92), "/").split("/")[-1][:255]
            if not filename.lower().endswith(".pdf") or upload.content_type not in (None, "", "application/pdf", "application/octet-stream"):
                raise HTTPException(status_code=415, detail=f"{filename}: upload a PDF file.")
            contents = await upload.read(MAX_PDF_BYTES + 1)
            extracted = await asyncio.to_thread(_read_pdf, contents, filename)
            content_sha256 = hashlib.sha256(contents).hexdigest()
            duplicate_pdf = db.query(ExaminerPDFQuestionBank).filter(
                ExaminerPDFQuestionBank.created_by == current_user.id,
                ExaminerPDFQuestionBank.content_sha256 == content_sha256,
            ).first()
            if duplicate_pdf is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"{filename}: this PDF is already in your PDF library as '{duplicate_pdf.name}'. Select that saved PDF instead of uploading it again.",
                )
            pdf_name = Path(filename).stem[:150] or "Examination PDF"
            saved = ExaminerPDFQuestionBank(
                name=pdf_name,
                original_filename=filename,
                content_type="application/pdf",
                file_data=contents,
                content_sha256=content_sha256,
                extracted_text=extracted,
                created_by=current_user.id,
            )
            db.add(saved)
            db.flush()
            new_pdf_ids.append(saved.id)
            source_texts.append(extracted)
            source_names.append(pdf_name)

        if not source_texts:
            raise HTTPException(status_code=400, detail="Select at least one PDF or upload at least one PDF for this examination.")

        combined_text = "\n\n".join(
            f"DOCUMENT {index + 1}: {name}\n{text}"
            for index, (name, text) in enumerate(zip(source_names, source_texts))
        )
        existing = db.query(ExamQuestion).filter(ExamQuestion.exam_id == exam_id).all()
        existing_ids = {row.question_id for row in existing}
        manual_mandatory_rows = [row for row in existing if row.is_mandatory]
        manual_mandatory_count = len(manual_mandatory_rows)
        selection_rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        if selection_rules.get("mandatory_questions_enabled") or selection_rules.get("mandatory_question_count"):
            mandatory_type_constraint = selection_rules.get("mandatory_question_type")
            mandatory_difficulty_constraint = str(selection_rules.get("mandatory_question_difficulty") or "").lower()
            mandatory_marks_constraint = selection_rules.get("mandatory_question_marks")
            manual_questions = db.query(QuestionBank).filter(
                QuestionBank.id.in_([row.question_id for row in manual_mandatory_rows] or [-1])
            ).all()
            for manual_question in manual_questions:
                manual_type = getattr(manual_question.question_type, "value", manual_question.question_type)
                if mandatory_type_constraint and manual_type != mandatory_type_constraint:
                    raise HTTPException(status_code=422, detail="A manually selected mandatory question does not match the mandatory question type constraint.")
                if mandatory_difficulty_constraint and str(manual_question.difficulty or "").lower() != mandatory_difficulty_constraint:
                    raise HTTPException(status_code=422, detail="A manually selected mandatory question does not match the mandatory difficulty constraint.")
                if mandatory_marks_constraint not in (None, ""):
                    try:
                        manual_marks = get_question_maximum_marks(exam, manual_question)
                        requested_marks = float(mandatory_marks_constraint)
                    except (TypeError, ValueError):
                        raise HTTPException(status_code=422, detail="The manually selected mandatory question does not have valid marks for this examination.")
                    if abs(manual_marks - requested_marks) > 0.01:
                        raise HTTPException(status_code=422, detail="A manually selected mandatory question does not match the mandatory marks constraint. Adjust its examination marks or choose another question.")
        try:
            generated = await asyncio.to_thread(
                generate_exam_questions_from_text, exam, combined_text, manual_mandatory_count
            )
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error))
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error))
        except Exception:
            raise HTTPException(status_code=502, detail="AI question generation failed. Check the AI service configuration and try again.")

        rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        group_counts = rules.get("group_counts") if isinstance(rules.get("group_counts"), dict) else None
        allowed_groups = {key for key, count in group_counts.items() if int(count) > 0} if group_counts else None
        if allowed_groups is None and rules.get("marks_mode") == "question_groups":
            marks_groups = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
            allowed_groups = {key for key, value in marks_groups.items() if isinstance(value, (int, float)) and value > 0}
        if rules.get("difficulty") and not rules.get("difficulty_counts") and not rules.get("question_type_counts"):
            allowed_difficulty = str(rules["difficulty"]).lower()
        else:
            allowed_difficulty = None

        next_order = max((row.question_order or 0 for row in existing), default=0) + 1
        rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        mandatory_enabled = bool(rules.get("mandatory_questions_enabled") or rules.get("mandatory_question_count"))
        mandatory_requested = rules.get("mandatory_question_count")
        mandatory_requested = int(mandatory_requested) if mandatory_requested not in (None, "") else None
        mandatory_type = rules.get("mandatory_question_type")
        mandatory_difficulty = str(rules.get("mandatory_question_difficulty") or "").lower() or None
        mandatory_marks = rules.get("mandatory_question_marks")
        mandatory_created = 0
        mandatory_remaining = (
            max(0, mandatory_requested - manual_mandatory_count)
            if mandatory_requested is not None else None
        )
        existing_question_texts = {
            " ".join((row.question_text or "").casefold().split())
            for row in db.query(QuestionBank.question_text).filter(
                QuestionBank.id.in_(list(existing_ids) or [-1])
            ).all()
        }
        seen_generated_texts = set()
        created_ids = []
        for item in generated:
            if not isinstance(item, dict):
                raise HTTPException(status_code=502, detail="AI returned an invalid question.")
            q_type = str(item.get("question_type") or "")
            difficulty = str(item.get("difficulty") or "").lower()
            normalized_question_text = " ".join(str(item.get("question_text") or "").casefold().split())
            if not normalized_question_text:
                raise HTTPException(status_code=502, detail="AI returned an empty question.")
            if normalized_question_text in existing_question_texts or normalized_question_text in seen_generated_texts:
                raise HTTPException(
                    status_code=422,
                    detail="AI generated a duplicate question. No questions were saved; retry generation with a different PDF source.",
                )
            seen_generated_texts.add(normalized_question_text)
            if q_type not in ALLOWED_TYPES or difficulty not in ALLOWED_DIFFICULTIES:
                raise HTTPException(status_code=502, detail="AI returned an unsupported question type or difficulty.")
            group_key = f"{difficulty}|{q_type}"
            if allowed_groups is not None and group_key not in allowed_groups:
                raise HTTPException(status_code=502, detail="AI returned a question outside the examination's configured type/difficulty groups.")
            if allowed_difficulty and difficulty != allowed_difficulty:
                raise HTTPException(status_code=502, detail="AI returned a question outside the configured difficulty.")
            if isinstance(rules.get("difficulty_counts"), dict) and difficulty not in rules["difficulty_counts"]:
                raise HTTPException(status_code=502, detail="AI returned a question outside the configured difficulty distribution.")
            if isinstance(rules.get("question_type_counts"), dict) and q_type not in rules["question_type_counts"]:
                raise HTTPException(status_code=502, detail="AI returned a question outside the configured question-type distribution.")
            if rules.get("marks_mode") == "question_groups" and group_key not in (rules.get("marks_by_group") or {}):
                raise HTTPException(status_code=502, detail="AI returned a question without configured marks for its type/difficulty group.")
            raw_options = item.get("options") if isinstance(item.get("options"), list) else []
            if any(not isinstance(option, str) or not option.strip() for option in raw_options):
                raise HTTPException(status_code=502, detail="AI returned invalid answer options.")
            options = [option.strip() for option in raw_options]
            marks_by_group = rules.get("marks_by_group") if isinstance(rules.get("marks_by_group"), dict) else {}
            try:
                marks = float(marks_by_group.get(group_key, item.get("marks", 1)))
            except (TypeError, ValueError):
                raise HTTPException(status_code=502, detail="AI returned invalid question marks.")
            if rules.get("marks_mode") == "total" and exam.total_marks is not None:
                marks = round(float(exam.total_marks) / int(exam.total_questions), 2)
            ai_marked_mandatory = bool(item.get("is_mandatory"))
            if ai_marked_mandatory:
                if mandatory_type and q_type != mandatory_type:
                    raise HTTPException(status_code=502, detail="AI returned a mandatory question with the wrong question type.")
                if mandatory_difficulty and difficulty != mandatory_difficulty:
                    raise HTTPException(status_code=502, detail="AI returned a mandatory question with the wrong difficulty.")
                if mandatory_marks not in (None, ""):
                    try:
                        requested_marks = float(mandatory_marks)
                    except (TypeError, ValueError):
                        raise HTTPException(status_code=422, detail="Mandatory question marks must be a positive number.")
                    if requested_marks <= 0:
                        raise HTTPException(status_code=422, detail="Mandatory question marks must be a positive number.")
                    if rules.get("marks_mode") == "question_groups":
                        configured_marks = (rules.get("marks_by_group") or {}).get(group_key)
                        if configured_marks is None or abs(float(configured_marks) - requested_marks) > 0.01:
                            raise HTTPException(status_code=422, detail="Mandatory question marks must match the configured marks for its type and difficulty group.")
                    if rules.get("marks_mode") == "total" and exam.total_marks is not None:
                        configured_marks = round(float(exam.total_marks) / int(exam.total_questions), 2)
                        if abs(configured_marks - requested_marks) > 0.01:
                            raise HTTPException(status_code=422, detail="Mandatory question marks must match the per-question marks required by the examination's Total Marks setting.")
                    marks = requested_marks
            if q_type in {"short_answer", "long_answer", "image_upload"} and not str(item.get("expected_answer") or item.get("model_answer_text") or "").strip():
                raise HTTPException(status_code=502, detail="AI did not provide an expected answer for a generated subjective question.")
            try:
                validate_question(
                    q_type, item.get("question_text"), marks, options,
                    0.0, item.get("correct_option_index"), item.get("correct_option_indices"),
                )
            except ValueError as error:
                raise HTTPException(status_code=502, detail=f"AI generated an invalid question: {error}")
            question = QuestionBank(
                question_text=str(item.get("question_text") or "").strip(),
                question_type=q_type,
                subject=exam.subject or str(item.get("subject") or "General"),
                difficulty=difficulty,
                expected_answer=item.get("expected_answer"),
                model_answer_text=item.get("model_answer_text") or item.get("expected_answer"),
                marks=marks,
                negative_marks=0.0,
                tags=[str(tag).strip()[:80] for tag in (item.get("tags") or []) if isinstance(tag, str) and tag.strip()][:20],
                created_by=current_user.id,
            )
            db.add(question)
            db.flush()
            for index, option_text in enumerate(options):
                correct = (q_type == "MCQ" and index == item.get("correct_option_index")) or (
                    q_type == "multi_select" and index in (item.get("correct_option_indices") or [])
                )
                db.add(Option(question_id=question.id, option_text=str(option_text), is_correct=bool(correct)))
            is_mandatory = mandatory_enabled and ai_marked_mandatory
            if is_mandatory:
                if mandatory_requested is not None and mandatory_created >= mandatory_remaining:
                    raise HTTPException(status_code=502, detail="AI marked more mandatory questions than the remaining required count.")
                mandatory_created += 1
            db.add(ExamQuestion(
                exam_id=exam.id,
                question_id=question.id,
                question_order=next_order,
                question_time_limit_seconds=(rules.get("question_time_limits") or {}).get(group_key),
                is_mandatory=is_mandatory,
            ))
            next_order += 1
            created_ids.append(question.id)

        if mandatory_enabled:
            if mandatory_requested is not None and mandatory_created != mandatory_remaining:
                raise HTTPException(
                    status_code=422,
                    detail=f"AI generated {mandatory_created} of the {mandatory_remaining} remaining mandatory questions. Please try again or adjust the PDF source.",
                )
            if (
                mandatory_requested is None
                and manual_mandatory_count < int(exam.total_questions or 0)
                and mandatory_created < 1
            ):
                raise HTTPException(
                    status_code=422,
                    detail="AI could not identify suitable mandatory questions from the PDF. Try another source or specify the mandatory count and constraints.",
                )

        rules = dict(rules)
        if mandatory_enabled:
            # Persist the final mandatory total, including manually selected
            # Question Bank questions and any AI-generated additions.
            rules["mandatory_question_count"] = manual_mandatory_count + mandatory_created
        rules["pdf_source_ids"] = list(dict.fromkeys(list(rules.get("pdf_source_ids") or []) + selected_ids + new_pdf_ids))
        rules["question_source_mode"] = source_mode
        exam.selection_rules = rules
        db.add(AdminActivityLog(
            actor_user_id=current_user.id,
            action="ai_questions_generated_from_pdf",
            details={"exam_id": exam.id, "pdf_ids": selected_ids + new_pdf_ids, "generated_question_count": len(created_ids)},
        ))
        db.commit()
        return {
            "message": f"AI generated and added {len(created_ids)} questions to the examination pool.",
            "exam_id": exam.id,
            "generated_question_count": len(created_ids),
            "total_question_pool": len(existing_ids) + len(created_ids),
            "saved_pdf_ids": new_pdf_ids,
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise


