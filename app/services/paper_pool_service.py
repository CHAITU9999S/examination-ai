"""Persistent generation, allocation, and lifecycle management for randomized exam papers."""
from __future__ import annotations

import hashlib
import json
import math
import random
from datetime import datetime
from threading import RLock

from sqlalchemy.orm import Session, defer

from app.models import Exam, ExamPaperPool, ExamQuestion, ExamSession, QuestionBank
from app.services.session_service import (
    generate_session_question_ids,
    prepare_session_question_generation_context,
    record_generation_selection,
)
from app.services.exam_marks import (
    allocate_fallback_question_marks,
    get_fallback_question_mark_bounds,
    get_question_maximum_marks,
)


_CAPACITY_CACHE: dict[tuple, int] = {}
_CAPACITY_CACHE_LOCK = RLock()


def paper_signature(question_ids: list[int] | tuple[int, ...]) -> str:
    """Identify a paper by its sorted question IDs, independent of order or marks."""
    canonical = ",".join(str(value) for value in sorted({int(item) for item in question_ids}))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _session_has_started(session: ExamSession) -> bool:
    return bool(
        session.started_at is not None
        or session.status not in (None, "not_started")
        or session.prestart_stage is not None
        or session.prestart_expires_at is not None
    )


def _configuration_fingerprint(exam: Exam, db: Session) -> str:
    rows = db.query(ExamQuestion, QuestionBank).options(
        defer(QuestionBank.question_image_data),
        defer(QuestionBank.expected_answer_image_data),
    ).join(
        QuestionBank, QuestionBank.id == ExamQuestion.question_id
    ).filter(ExamQuestion.exam_id == exam.id).order_by(ExamQuestion.question_id.asc()).all()
    payload = {
        "exam_id": exam.id,
        "randomize": exam.randomize_questions,
        "total_questions": exam.total_questions,
        "total_marks": exam.total_marks,
        "selection_rules": exam.selection_rules if isinstance(exam.selection_rules, dict) else {},
        "questions": [
            {
                "id": assignment.question_id,
                "order": assignment.question_order,
                "timer": assignment.question_time_limit_seconds,
                "mandatory": bool(assignment.is_mandatory),
                "type": getattr(question.question_type, "value", question.question_type),
                "difficulty": getattr(question.difficulty, "value", question.difficulty),
                "marks": question.marks,
            }
            for assignment, question in rows
        ],
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _marks_snapshot(exam: Exam, selected_ids: list[int], question_by_id: dict, mandatory_ids: set[int], seed: str) -> dict:
    selected_questions = [question_by_id[question_id] for question_id in selected_ids]
    proposed_snapshot = {
        str(question_id): get_question_maximum_marks(exam, question_by_id[question_id])
        for question_id in selected_ids
    }
    # Preserve existing configured marks when the exam has no common total
    # to allocate. Type/difficulty bounds govern variable-mark papers when a
    # common total is configured; they must not invalidate legacy fixed marks.
    if exam.total_marks is None:
        return proposed_snapshot

    # Configured marks are a starting proposal, not a reason to discard a
    # question set. Validate each proposal against its type/level bounds, then
    # allow per-paper variation to reach the common examination total.
    for question in selected_questions:
        minimum, maximum = get_fallback_question_mark_bounds(question)
        value = proposed_snapshot[str(question.id)]
        if not math.isfinite(float(value)) or float(value) < minimum or float(value) > maximum:
            raise ValueError(
                f"Configured marks for question {question.id} are outside the permitted range "
                "for its question type and difficulty."
            )

    snapshot = (
        allocate_fallback_question_marks(
            exam,
            selected_questions,
            proposed_marks=proposed_snapshot,
            variation_seed=seed,
        )
        if exam.total_marks is not None
        else proposed_snapshot
    )
    if not isinstance(snapshot, dict) or set(snapshot) != {str(value) for value in selected_ids}:
        raise ValueError("A generated paper has an invalid maximum-marks snapshot.")
    if exam.total_marks is not None and not math.isclose(
        sum(float(value) for value in snapshot.values()),
        float(exam.total_marks), rel_tol=0, abs_tol=0.0001,
    ):
        raise ValueError("A generated paper does not match the configured Total Marks.")
    return snapshot


def _candidate_generation_context(exam: Exam, db: Session, existing_sets: list[list[int]]) -> dict:
    context = prepare_session_question_generation_context(exam, db)
    context["previous_selections"] = [list(values) for values in existing_sets]
    context["preferred_total_marks"] = exam.total_marks
    return context


def _generate_candidate_sets(exam: Exam, db: Session, existing_sets: list[list[int]], persist: bool, progress_callback=None) -> tuple[list[tuple[list[int], dict]], int]:
    """Enumerate valid unique question-ID sets at configured count and permitted +/-1 counts."""
    original_total_marks = exam.total_marks
    base_context = prepare_session_question_generation_context(exam, db)
    base_count = int(exam.total_questions or 0)
    if base_count <= 0:
        rules = exam.selection_rules if isinstance(exam.selection_rules, dict) else {}
        base_count = sum(rules.get("group_counts", {}).values()) if isinstance(rules.get("group_counts"), dict) else len(base_context["questions"])
    # Evaluate smaller permitted paper sizes first. The overlap allowance
    # is based on the smaller paper in each pair, so this ordering preserves
    # valid small-paper capacity in cases where a larger paper would consume
    # every question and block all smaller alternatives.
    counts = sorted({value for value in (base_count, base_count - 1, base_count + 1) if value > 0})
    signatures = {paper_signature(values) for values in existing_sets if values}
    candidates: list[tuple[list[int], dict]] = []
    question_by_id = {question.id: question for question in base_context["questions"]}
    mandatory_ids = set(base_context.get("mandatory_ids") or ())
    reference_total_marks = float(original_total_marks) if original_total_marks is not None else None
    if reference_total_marks is None:
        for existing_ids in existing_sets:
            if existing_ids and all(question_id in question_by_id for question_id in existing_ids):
                try:
                    reference_total_marks = sum(
                        float(get_question_maximum_marks(exam, question_by_id[question_id]))
                        for question_id in existing_ids
                    )
                except (TypeError, ValueError):
                    continue
                break

    try:
        # Load the exam/question-bank context once. The previous implementation
        # re-queried and locked the same rows for every restart, even though the
        # configuration is unchanged during this read-only capacity calculation.
        # Each restart gets a shallow context copy so its mutable selection cache
        # and paper history remain isolated.
        base_generation_context = prepare_session_question_generation_context(exam, db)

        # Capacity search is a packing heuristic, not an exact maximum set-packing
        # proof. Eight independent deterministic starts retain useful diversity
        # while avoiding the 48 full combination scans that made validation slow.
        restart_count = 8
        cancelled = False
        for question_count in counts:
            best_run: list[tuple[list[int], dict]] = []
            for restart in range(restart_count):
                context = dict(base_generation_context)
                context["previous_selections"] = [
                    list(values) for values in existing_sets
                ] + [list(values) for values, _ in candidates]
                context["preferred_total_marks"] = reference_total_marks
                synthetic_student_id = (
                    2_147_000_000 + question_count * 10_000 + restart * 1_000
                )
                run_candidates: list[tuple[list[int], dict]] = []
                run_signatures = set(signatures)
                while True:
                    if progress_callback is not None and not progress_callback(len(signatures) + len(run_candidates)):
                        cancelled = True
                        break
                    try:
                        # Question-ID feasibility is evaluated independently of
                        # the original marks; the bounded allocator below enforces
                        # the common paper total and per-question type/level bounds.
                        exam.total_marks = None
                        selected_ids = generate_session_question_ids(
                            exam=exam,
                            student_id=synthetic_student_id,
                            db=db,
                            generation_context=context,
                            question_count_override=question_count,
                            record_selection=False,
                        )
                    except ValueError:
                        break

                    signature = paper_signature(selected_ids)
                    if signature in run_signatures:
                        break
                    try:
                        exam.total_marks = reference_total_marks
                        snapshot = _marks_snapshot(
                            exam, list(selected_ids), question_by_id, mandatory_ids,
                            f"paper-pool:{exam.id}:{signature}",
                        )
                    except ValueError:
                        cache = context.get("_paper_selection_cache")
                        if cache is not None:
                            cache["used_papers"].add(frozenset(selected_ids))
                        synthetic_student_id -= 1
                        continue
                    finally:
                        exam.total_marks = original_total_marks

                    candidate_total = sum(float(value) for value in snapshot.values())
                    if reference_total_marks is None:
                        reference_total_marks = candidate_total
                        context["preferred_total_marks"] = reference_total_marks
                    if not math.isclose(
                        candidate_total, reference_total_marks, rel_tol=0, abs_tol=0.0001
                    ):
                        cache = context.get("_paper_selection_cache")
                        if cache is not None:
                            cache["used_papers"].add(frozenset(selected_ids))
                        synthetic_student_id -= 1
                        continue

                    record_generation_selection(context, selected_ids)
                    run_candidates.append((list(selected_ids), snapshot))
                    run_signatures.add(signature)
                    synthetic_student_id -= 1
                    if progress_callback is not None and not progress_callback(len(signatures) + len(run_candidates)):
                        cancelled = True
                        break

                if len(run_candidates) > len(best_run):
                    best_run = run_candidates
                if cancelled:
                    break

            if cancelled:
                # The partial run is already compatible with every retained
                # candidate; expose it as a valid lower bound for target mode.
                for selected_ids, snapshot in run_candidates:
                    signature = paper_signature(selected_ids)
                    if signature not in signatures:
                        candidates.append((selected_ids, snapshot))
                        signatures.add(signature)
                break

            # Retain the best sequence for this count, then include it in the
            # overlap history used by the next count variation.
            for selected_ids, snapshot in best_run:
                signature = paper_signature(selected_ids)
                if signature not in signatures:
                    candidates.append((selected_ids, snapshot))
                    signatures.add(signature)
    finally:
        exam.total_marks = original_total_marks
    return candidates, len(signatures)


def get_cached_maximum_paper_capacity(exam: Exam, db: Session) -> int | None:
    """Return a completed capacity result without starting a calculation."""
    if exam.randomize_questions is False:
        return 1
    cache_key = (int(exam.id), _configuration_fingerprint(exam, db))
    with _CAPACITY_CACHE_LOCK:
        return _CAPACITY_CACHE.get(cache_key)


def calculate_maximum_paper_capacity(exam: Exam, db: Session, progress_callback=None) -> int:
    """Calculate maximum valid distinct paper capacity without writing papers or sessions.

    Capacity is deterministic for a given exam configuration and set of papers
    already reserved/started. Cache that result so the validation and assignment
    screens do not independently repeat the expensive combination search.
    """
    if exam.randomize_questions is False:
        return 1

    # Capacity is a property of the current question bank and exam rules,
    # not of how many students happen to be assigned or how many papers have
    # already been reserved. Existing allocations are preserved by the paper
    # pool lifecycle, but must never shrink the theoretical maximum displayed
    # during validation and student assignment.
    configuration_fingerprint = _configuration_fingerprint(exam, db)
    cache_key = (int(exam.id), configuration_fingerprint)
    # Interactive jobs must report checkpoints and honour controls; they bypass
    # the completed-result cache so a target/pause/stop never appears as a maximum.
    if progress_callback is not None:
        search_completed = True

        def tracked_checkpoint(found_count: int) -> bool:
            nonlocal search_completed
            should_continue = bool(progress_callback(found_count))
            if not should_continue:
                search_completed = False
            return should_continue

        _, capacity = _generate_candidate_sets(
            exam, db, [], persist=False, progress_callback=tracked_checkpoint
        )
        # Cache only an uninterrupted full search. A target-reached or stopped
        # count is a lower bound and must never be advertised as the maximum.
        if search_completed:
            with _CAPACITY_CACHE_LOCK:
                if len(_CAPACITY_CACHE) >= 128:
                    _CAPACITY_CACHE.clear()
                _CAPACITY_CACHE[cache_key] = capacity
        return capacity

    # Keep the lock through calculation: simultaneous page-load requests for
    # validation and assignments should share one calculation, not run two
    # exhaustive searches against the same configuration at the same time.
    with _CAPACITY_CACHE_LOCK:
        cached_capacity = _CAPACITY_CACHE.get(cache_key)
        if cached_capacity is not None:
            return cached_capacity
        _, capacity = _generate_candidate_sets(exam, db, [], persist=False)
        if len(_CAPACITY_CACHE) >= 128:
            _CAPACITY_CACHE.clear()
        _CAPACITY_CACHE[cache_key] = capacity
        return capacity


def ensure_exam_paper_pool(exam: Exam, db: Session) -> list[ExamPaperPool]:
    """Persist every valid distinct randomized paper and append candidates after question additions."""
    if exam.randomize_questions is False:
        return []
    db.query(Exam.id).filter(Exam.id == exam.id).with_for_update().first()
    pool_rows = db.query(ExamPaperPool).filter(
        ExamPaperPool.exam_id == exam.id
    ).order_by(ExamPaperPool.id.asc()).all()
    by_signature = {row.signature: row for row in pool_rows}

    # Backfill previously saved session papers before extending the pool.
    sessions = db.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.selected_question_ids.isnot(None),
    ).all()
    question_rows = db.query(QuestionBank).join(
        ExamQuestion, ExamQuestion.question_id == QuestionBank.id
    ).filter(ExamQuestion.exam_id == exam.id).all()
    question_by_id = {question.id: question for question in question_rows}
    for session in sessions:
        ids = [int(value) for value in (session.selected_question_ids or [])]
        if not ids:
            continue
        signature = paper_signature(ids)
        row = by_signature.get(signature)
        if row is None:
            snapshot = session.question_marks_snapshot
            if not isinstance(snapshot, dict) or set(snapshot) != {str(value) for value in ids}:
                snapshot = {str(value): get_question_maximum_marks(exam, question_by_id[value]) for value in ids}
            row = ExamPaperPool(
                exam_id=exam.id, signature=signature, question_ids=ids, marks_snapshot=snapshot,
                status="locked" if _session_has_started(session) else "allocated",
                allocated_student_id=session.student_id, allocated_session_id=session.id,
                allocated_at=datetime.utcnow(), locked_at=datetime.utcnow() if _session_has_started(session) else None,
            )
            db.add(row)
            by_signature[signature] = row
        elif row.allocated_student_id not in (None, session.student_id):
            if _session_has_started(session):
                raise ValueError(
                    "Two started examination sessions refer to the same randomized paper. "
                    "A started paper cannot be reassigned or duplicated."
                )
            session.selected_question_ids = None
            session.question_marks_snapshot = None
            continue
        row.allocated_student_id = session.student_id
        row.allocated_session_id = session.id
        row.status = "locked" if _session_has_started(session) else "allocated"
        row.allocated_at = row.allocated_at or datetime.utcnow()
        if row.status == "locked":
            row.locked_at = row.locked_at or datetime.utcnow()
    db.flush()

    fingerprint = _configuration_fingerprint(exam, db)
    if exam.paper_pool_fingerprint == fingerprint and by_signature:
        return db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam.id).order_by(ExamPaperPool.id.asc()).all()

    existing_sets = [list(row.question_ids or []) for row in by_signature.values()]
    candidates, _ = _generate_candidate_sets(exam, db, existing_sets, persist=False)
    for ids, snapshot in candidates:
        signature = paper_signature(ids)
        if signature in by_signature:
            continue
        row = ExamPaperPool(
            exam_id=exam.id, signature=signature, question_ids=ids,
            marks_snapshot=snapshot, status="available",
        )
        db.add(row)
        by_signature[signature] = row
    if not by_signature:
        raise ValueError("No valid randomized examination papers could be generated from the assigned question bank.")
    exam.paper_pool_fingerprint = fingerprint
    db.flush()
    return db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam.id).order_by(ExamPaperPool.id.asc()).all()


def allocate_exam_papers_to_students(exam: Exam, db: Session, student_ids: list[int]) -> dict:
    """Allocate one unique stored paper per active student, preserving saved/started papers."""
    student_ids = list(dict.fromkeys(int(value) for value in student_ids))
    if not student_ids:
        return {"generated": 0, "allocated": 0, "remaining": 0}
    pool_rows = ensure_exam_paper_pool(exam, db)
    sessions = db.query(ExamSession).filter(
        ExamSession.exam_id == exam.id,
        ExamSession.student_id.in_(student_ids),
    ).order_by(ExamSession.id.asc()).all()
    session_by_student = {}
    for session in sessions:
        session_by_student.setdefault(session.student_id, session)
    for student_id in student_ids:
        if student_id not in session_by_student:
            session = ExamSession(exam_id=exam.id, student_id=student_id, status="not_started", selected_question_ids=None, visited_question_ids=[])
            db.add(session)
            db.flush()
            session_by_student[student_id] = session

    rows_by_signature = {row.signature: row for row in pool_rows}
    pending = []
    for student_id in student_ids:
        session = session_by_student[student_id]
        ids = list(session.selected_question_ids or [])
        if not ids:
            reserved = next((row for row in pool_rows if row.allocated_student_id == student_id and row.status in {"allocated", "locked"}), None)
            if reserved is None:
                pending.append(student_id)
                continue
            # Reassignment restores the same student's previously reserved paper.
            session.selected_question_ids = list(reserved.question_ids or [])
            session.question_marks_snapshot = dict(reserved.marks_snapshot or {})
            session.visited_question_ids = session.visited_question_ids or []
            reserved.allocated_session_id = session.id
            reserved.status = "locked" if _session_has_started(session) else "allocated"
            if reserved.status == "locked":
                reserved.locked_at = reserved.locked_at or datetime.utcnow()
            continue
        row = rows_by_signature.get(paper_signature(ids))
        if row is None:
            raise ValueError("A saved student paper is missing from the persistent paper pool; it cannot be safely reassigned.")
        if row.allocated_student_id not in (None, student_id):
            raise ValueError("A saved randomized paper is already allocated to another student.")
        row.allocated_student_id = student_id
        row.allocated_session_id = session.id
        row.status = "locked" if _session_has_started(session) else "allocated"
        row.allocated_at = row.allocated_at or datetime.utcnow()
        if row.status == "locked":
            row.locked_at = row.locked_at or datetime.utcnow()

    available = [row for row in pool_rows if row.status == "available" and row.allocated_student_id is None]
    random.SystemRandom().shuffle(available)
    if len(available) < len(pending):
        raise ValueError("No random papers available. All generated random examination papers have already been allocated. You cannot assign this examination to another student.")
    for student_id, row in zip(pending, available):
        session = session_by_student[student_id]
        row.status = "allocated"
        row.allocated_student_id = student_id
        row.allocated_session_id = session.id
        row.allocated_at = datetime.utcnow()
        session.selected_question_ids = list(row.question_ids)
        session.question_marks_snapshot = dict(row.marks_snapshot or {})
        session.visited_question_ids = session.visited_question_ids or []
    db.flush()
    refreshed = db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam.id).all()
    return {
        "generated": len(refreshed),
        "allocated": sum(1 for row in refreshed if row.status in {"allocated", "locked"}),
        "remaining": sum(1 for row in refreshed if row.status == "available"),
    }


def release_unstarted_paper_allocations(exam_id: int, db: Session, student_ids: list[int] | None = None) -> int:
    """Return unstarted allocations to the pool; started papers become permanently locked."""
    query = db.query(ExamPaperPool).filter(ExamPaperPool.exam_id == exam_id, ExamPaperPool.status == "allocated")
    if student_ids is not None:
        query = query.filter(ExamPaperPool.allocated_student_id.in_(student_ids or [-1]))
    released = 0
    for row in query.all():
        session = db.query(ExamSession).filter(ExamSession.id == row.allocated_session_id).first() if row.allocated_session_id else None
        if session is not None and _session_has_started(session):
            row.status = "locked"
            row.locked_at = row.locked_at or datetime.utcnow()
            continue
        row.status = "available"
        row.allocated_student_id = None
        row.allocated_session_id = None
        row.allocated_at = None
        released += 1
    db.flush()
    return released
