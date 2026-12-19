
from datetime import date, datetime, timezone
from enum import Enum as PythonEnum

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Enum as SQLAlchemyEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    JSON,
    String,
    Text,
    UniqueConstraint,
    text,
    func,
)
from sqlalchemy.orm import relationship, synonym

from app.database import Base


# -----------------------------------------
# DATABASE ENUMERATIONS
# -----------------------------------------

class QuestionType(str, PythonEnum):
    MCQ = "MCQ"
    MULTI_SELECT = "multi_select"
    SHORT_ANSWER = "short_answer"
    LONG_ANSWER = "long_answer"
    IMAGE_UPLOAD = "image_upload"


class DifficultyLevel(str, PythonEnum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


class ExamStatus(str, PythonEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class SessionStatus(str, PythonEnum):
    NOT_STARTED = "not_started"
    IN_PROGRESS = "in_progress"
    SUBMITTED = "submitted"
    AUTO_SUBMITTED = "auto_submitted"
    EXPIRED = "expired"


class AnswerStatus(str, PythonEnum):
    NOT_ANSWERED = "not_answered"
    ANSWERED = "answered"
    PENDING_REVIEW = "pending_review"
    GRADED = "graded"


def utc_now_naive():
    """Return the current UTC time without timezone information."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# -----------------------------------------
# USERS TABLE
# -----------------------------------------

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)

    full_name = Column(String(150), nullable=False)

    email = Column(
        String(255),
        unique=True,
        nullable=False
    )

    department = Column(String(100), nullable=True)

    date_of_birth = Column(Date(), nullable=True)

    # Each profile field has its own independent three-edit allowance.
    full_name_edit_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    email_edit_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    department_edit_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    date_of_birth_edit_count = Column(Integer, nullable=False, default=0, server_default=text("0"))

    password_hash = Column(String(255), nullable=False)

    # Compatibility with existing authentication code.
    hashed_password = synonym("password_hash")

    role = Column(String(20), nullable=False)

    # Account creator is retained for audit and attribution, including after deletion.
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    created_by_user = relationship(
        "User", remote_side=[id], foreign_keys=[created_by_user_id], uselist=False
    )

    @property
    def created_by_name(self):
        return self.created_by_user.full_name if self.created_by_user else None

    @property
    def created_by_role(self):
        return self.created_by_user.role if self.created_by_user else None

    is_active = Column(
        Boolean,
        default=True,
        nullable=True
    )

    # Deleted accounts are anonymized tombstones so historical records retain
    # valid ownership and grading attribution without allowing login.
    is_deleted = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    deleted_at = Column(DateTime(), nullable=True)

    # Random identifier for the account's one currently authorized device session.
    # Rotated at every successful login; never expose this value to the UI.
    active_session_id = Column(String(64), nullable=True, index=True)
    # SHA-256 digest of the rotating account refresh token; never store the raw token.
    account_refresh_token_hash = Column(String(64), nullable=True, index=True)

    created_at = Column(
        DateTime(),
        default=utc_now_naive,
        nullable=True
    )

    created_exams = relationship(
        "Exam",
        back_populates="examiner",
        foreign_keys="Exam.created_by"
    )

    questions = relationship(
        "Question",
        back_populates="creator"
    )

    exam_sessions = relationship(
        "ExamSession",
        back_populates="student"
    )

    admin_actions = relationship(
        "AdminActivityLog",
        back_populates="actor",
        foreign_keys="AdminActivityLog.actor_user_id"
    )

    admin_targets = relationship(
        "AdminActivityLog",
        back_populates="target",
        foreign_keys="AdminActivityLog.target_user_id"
    )

    __table_args__ = (
        Index("ix_users_email", "email"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
    )


# -----------------------------------------
# QUESTION BANK TABLE
# -----------------------------------------

class Question(Base):
    __tablename__ = "question_bank"

    id = Column(Integer, primary_key=True, index=True)

    question_text = Column(Text, nullable=False)

    question_type = Column(
        SQLAlchemyEnum(
            QuestionType,
            name="question_type_enum",
            values_callable=lambda enum_cls: [
                item.value for item in enum_cls
            ],
            validate_strings=True
        ),
        nullable=False
    )

    subject = Column(String(100), nullable=True)

    difficulty = Column(String(20), nullable=True)

    expected_answer = Column(Text, nullable=True)

    model_answer_text = Column(Text, nullable=True)

    # Relative path of an optional image attached to the question prompt.
    question_image_path = Column(String(500), nullable=True)
    question_image_data = Column(LargeBinary, nullable=True)
    question_image_mime_type = Column(String(50), nullable=True)

    # Optional expected/model answer image, stored directly in PostgreSQL.
    expected_answer_image_data = Column(LargeBinary, nullable=True)
    expected_answer_image_mime_type = Column(String(50), nullable=True)

    # Compatibility with existing code using model_answer.
    model_answer = synonym("model_answer_text")

    marks = Column(Float, nullable=True)

    negative_marks = Column(Float, nullable=True)

    tags = Column(JSON, nullable=True)

    # Compatibility with existing code using keywords.
    keywords = synonym("tags")

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=True
    )

    # Independent bank copies retain their source for provenance.
    source_question_id = Column(
        Integer,
        ForeignKey("question_bank.id"),
        nullable=True,
        index=True,
    )
    source_question = relationship(
        "Question",
        remote_side="Question.id",
        foreign_keys=[source_question_id],
        uselist=False,
    )

    creator = relationship(
        "User",
        back_populates="questions"
    )

    options = relationship(
        "Option",
        back_populates="question",
        cascade="all, delete-orphan"
    )

    exam_questions = relationship(
        "ExamQuestion",
        back_populates="question"
    )

    answers = relationship(
        "Answer",
        back_populates="question"
    )


# -----------------------------------------
# QUESTION OPTIONS TABLE
# -----------------------------------------

class Option(Base):
    __tablename__ = "options"

    id = Column(Integer, primary_key=True, index=True)

    question_id = Column(
        Integer,
        ForeignKey("question_bank.id", ondelete="CASCADE"),
        nullable=False
    )

    option_text = Column(Text, nullable=False)

    is_correct = Column(Boolean, nullable=True)

    question = relationship(
        "Question",
        back_populates="options"
    )


# -----------------------------------------
# EXAMS TABLE
# -----------------------------------------

class Exam(Base):
    __tablename__ = "exams"

    id = Column(Integer, primary_key=True, index=True)

    title = Column(String(200), nullable=False)

    subject = Column(String(100), nullable=True)

    duration_minutes = Column(Integer, nullable=True)

    total_questions = Column(Integer, nullable=True)

    total_marks = Column(Float, nullable=True)

    randomize_questions = Column(Boolean, nullable=True)

    selection_rules = Column(JSON, nullable=True)

    # Compatibility with existing configuration code.
    configuration = synonym("selection_rules")

    start_time = Column(DateTime(), nullable=True)

    end_time = Column(DateTime(), nullable=True)

    # Timestamp set by the backend when the creator explicitly publishes the exam.
    published_at = Column(DateTime(), nullable=True)

    # A validation is valid only for the exact exam configuration, question pool,
    # and active student assignment set that was checked by the examiner.
    paper_validation_fingerprint = Column(String(64), nullable=True)
    paper_validation_at = Column(DateTime(), nullable=True)
    paper_validation_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # Fingerprint of the exact question/configuration snapshot used for the paper pool.
    paper_pool_fingerprint = Column(String(64), nullable=True)

    negative_marking = Column(Boolean, nullable=True)

    # Compatibility with existing code.
    negative_marking_enabled = synonym("negative_marking")

    proctoring_enabled = Column(Boolean, nullable=True)

    gaze_tracking_sensitivity = Column(Float, nullable=True)

    max_tab_switch_warnings = Column(Integer, nullable=True)

    # Per-event thresholds that trigger a reviewable examination block.
    suspicious_activity_limits = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))
    # Missing keys default to enabled for compatibility with existing exams.
    suspicious_activity_enabled = Column(JSON, nullable=False, default=dict, server_default=text("'{}'"))

    created_by = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=True
    )

    # Compatibility with existing code using examiner_id.
    examiner_id = synonym("created_by")

    examiner = relationship(
        "User",
        back_populates="created_exams",
        foreign_keys=[created_by]
    )

    exam_questions = relationship(
        "ExamQuestion",
        back_populates="exam",
        cascade="all, delete-orphan"
    )

    exam_sessions = relationship(
        "ExamSession",
        back_populates="exam"
    )


# -----------------------------------------
# EXAM QUESTIONS TABLE
# -----------------------------------------

class ExamQuestion(Base):
    __tablename__ = "exam_questions"

    id = Column(Integer, primary_key=True, index=True)

    exam_id = Column(
        Integer,
        ForeignKey("exams.id"),
        nullable=False
    )

    question_id = Column(
        Integer,
        ForeignKey("question_bank.id"),
        nullable=False
    )

    question_order = Column(Integer, nullable=True)

    # Optional per-question timer configured by the examination creator.
    question_time_limit_seconds = Column(Integer, nullable=True)

    # Mandatory questions are included in every student's randomized paper.
    is_mandatory = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    exam = relationship(
        "Exam",
        back_populates="exam_questions"
    )

    question = relationship(
        "Question",
        back_populates="exam_questions"
    )

    __table_args__ = (
        UniqueConstraint(
            "exam_id",
            "question_id"
        ),
    )


# -----------------------------------------
# EXAM SESSIONS TABLE
# -----------------------------------------

class ExamSession(Base):
    __tablename__ = "exam_sessions"

    id = Column(Integer, primary_key=True, index=True)

    exam_id = Column(
        Integer,
        ForeignKey("exams.id"),
        nullable=False
    )

    student_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    started_at = Column(DateTime(), nullable=True)

    submitted_at = Column(DateTime(), nullable=True)

    # Paper-level Examiner revision allowance; independent for each student.
    mark_revision_count = Column(Integer, nullable=False, default=0, server_default=text("0"))

    # Pausing never changes expires_at; the server deadline remains authoritative.
    is_paused = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    paused_at = Column(DateTime(), nullable=True)
    current_question_index = Column(Integer, nullable=False, default=0, server_default="0")
    # Question numbers visited by this student, persisted across reconnects.
    visited_question_ids = Column(JSON, nullable=True)

    status = Column(
        String(20),
        default=SessionStatus.NOT_STARTED.value,
        nullable=True
    )

    suspicion_score = Column(Float, nullable=True)

    # The exam clock is deliberately unset until the 17-second start window
    # is completed. Pre-start deadlines are stored independently for reload safety.
    expires_at = Column(DateTime(), nullable=True)
    prestart_stage = Column(String(20), nullable=True)
    prestart_expires_at = Column(DateTime(), nullable=True)
    summary_started_at = Column(DateTime(), nullable=True)
    start_window_expires_at = Column(DateTime(), nullable=True)
    face_capture_data = Column(LargeBinary, nullable=True)
    face_capture_mime_type = Column(String(50), nullable=True)
    face_captured_at = Column(DateTime(), nullable=True)
    final_face_capture_data = Column(LargeBinary, nullable=True)
    final_face_capture_mime_type = Column(String(50), nullable=True)
    final_face_captured_at = Column(DateTime(), nullable=True)

    last_heartbeat_at = Column(DateTime(), nullable=True)
    last_heartbeat_signals = Column(JSON, nullable=True)
    exam_token_refresh_hash = Column(String(64), nullable=True)

    selected_question_ids = Column(
        JSON,
        nullable=True
    )

    # Hidden per-session mark values are frozen with the generated question paper.
    question_marks_snapshot = Column(JSON, nullable=True)

    student = relationship(
        "User",
        back_populates="exam_sessions"
    )

    exam = relationship(
        "Exam",
        back_populates="exam_sessions"
    )

    answers = relationship(
        "Answer",
        back_populates="session",
        cascade="all, delete-orphan"
    )

    proctor_events = relationship(
        "ProctorEvent",
        back_populates="session",
        cascade="all, delete-orphan"
    )

    result = relationship(
        "Result",
        back_populates="session",
        uselist=False
    )

    __table_args__ = (
        Index(
            "uq_exam_sessions_active_student_exam",
            "exam_id",
            "student_id",
            unique=True,
            postgresql_where=text("status = 'in_progress'"),
            sqlite_where=text("status = 'in_progress'")
        ),
    )


# -----------------------------------------
# ANSWERS TABLE
# -----------------------------------------

class Answer(Base):
    __tablename__ = "answers"

    id = Column(Integer, primary_key=True, index=True)

    session_id = Column(
        Integer,
        ForeignKey("exam_sessions.id"),
        nullable=False
    )

    question_id = Column(
        Integer,
        ForeignKey("question_bank.id"),
        nullable=False
    )

    answer_text = Column(Text, nullable=True)

    # Per-student question timing and lock state.
    question_started_at = Column(DateTime(), nullable=True)
    question_elapsed_seconds = Column(Integer, nullable=False, default=0, server_default=text("0"))
    is_locked = Column(Boolean, nullable=False, default=False, server_default=text("false"))

    image_path = Column(String(500), nullable=True)
    image_data = Column(LargeBinary, nullable=True)
    thumbnail_data = Column(LargeBinary, nullable=True)
    image_mime_type = Column(String(50), nullable=True)

    # Compatibility with existing answer-handling code.
    uploaded_file_path = synonym("image_path")

    awarded_marks = Column(Float, nullable=True)

    ai_suggested_marks = Column(Float, nullable=True)

    ai_justification = Column(Text, nullable=True)

    ai_matched_points = Column(JSON, nullable=True)

    ai_missed_points = Column(JSON, nullable=True)

    ai_model = Column(String(100), nullable=True)

    ai_suggestion_generated_at = Column(DateTime(), nullable=True)

    # Final mark provenance is staff-only and is never included in student result APIs.
    evaluation_source = Column(String(20), nullable=True)
    evaluated_by_name = Column(String(150), nullable=True)
    evaluated_at = Column(DateTime(), nullable=True)

    examiner_feedback = Column(Text, nullable=True)

    image_annotations = Column(JSON, nullable=True)

    rubric_scores = Column(JSON, nullable=True)

    # Compatibility with existing evaluation code.
    marks_awarded = synonym("awarded_marks")

    session = relationship(
        "ExamSession",
        back_populates="answers"
    )

    question = relationship(
        "Question",
        back_populates="answers"
    )

    __table_args__ = (
        UniqueConstraint(
            "session_id",
            "question_id",
            name="uq_answers_session_question"
        ),
    )


# -----------------------------------------
# DURABLE AI GRADING JOB QUEUE
# -----------------------------------------

class AIGradingJob(Base):
    __tablename__ = "ai_grading_jobs"

    id = Column(Integer, primary_key=True, index=True)
    answer_id = Column(
        Integer,
        ForeignKey("answers.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    status = Column(String(20), nullable=False, default="pending", server_default="pending")
    attempts = Column(Integer, nullable=False, default=0, server_default="0")
    max_attempts = Column(Integer, nullable=False, default=5, server_default="5")
    next_attempt_at = Column(DateTime(), nullable=False, default=utc_now_naive)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive)
    updated_at = Column(DateTime(), nullable=False, default=utc_now_naive)

    answer = relationship("Answer")

    __table_args__ = (
        Index("ix_ai_grading_jobs_due", "status", "next_attempt_at"),
    )


# -----------------------------------------
# EXAM ASSIGNMENTS
# -----------------------------------------

class ExamAssignment(Base):
    __tablename__ = "exam_assignments"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    assigned_at = Column(DateTime(), nullable=False, default=utc_now_naive)
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("true"))

    __table_args__ = (
        UniqueConstraint("exam_id", "student_id", name="uq_exam_assignment_student"),
        Index("ix_exam_assignments_student_active", "student_id", "is_active"),
    )


# -----------------------------------------
# EXAM CONFIGURATION REVISION HISTORY
# -----------------------------------------

class ExamConfigurationRevision(Base):
    __tablename__ = "exam_configuration_revisions"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False)
    revision_number = Column(Integer, nullable=False)
    configuration_snapshot = Column(JSON, nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive)

    __table_args__ = (
        UniqueConstraint("exam_id", "revision_number", name="uq_exam_config_revision"),
    )


# -----------------------------------------
# QUESTION PAPER MARK SETTINGS HISTORY
# -----------------------------------------

class ExamQuestionMarksRevision(Base):
    __tablename__ = "exam_question_marks_revisions"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False)
    revision_number = Column(Integer, nullable=False)
    marks_snapshot = Column(JSON, nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive)

    __table_args__ = (
        UniqueConstraint("exam_id", "revision_number", name="uq_exam_question_marks_revision"),
    )


# -----------------------------------------
# HUMAN MARK REVISION HISTORY
# -----------------------------------------

class AnswerMarkRevision(Base):
    __tablename__ = "answer_mark_revisions"

    id = Column(Integer, primary_key=True, index=True)
    answer_id = Column(Integer, ForeignKey("answers.id"), nullable=False)
    revision_number = Column(Integer, nullable=False)
    previous_marks = Column(Float, nullable=True)
    new_marks = Column(Float, nullable=False)
    previous_feedback = Column(Text, nullable=True)
    new_feedback = Column(Text, nullable=True)
    revised_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive)

    __table_args__ = (
        UniqueConstraint("answer_id", "revision_number", name="uq_answer_mark_revision"),
    )


# -----------------------------------------
# RESULTS TABLE
# -----------------------------------------

class ExamPaperMarkRevision(Base):
    __tablename__ = "exam_paper_mark_revisions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("exam_sessions.id", ondelete="CASCADE"), nullable=False)
    revision_number = Column(Integer, nullable=False)
    revision_type = Column(String(30), nullable=False, default="examiner_revision")
    marks_snapshot = Column(JSON, nullable=False)
    changed_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive, server_default=text("CURRENT_TIMESTAMP"))

    __table_args__ = (
        UniqueConstraint("session_id", "revision_number", name="uq_exam_paper_mark_revision"),
        Index("ix_exam_paper_mark_revisions_session", "session_id"),
    )


class Result(Base):
    __tablename__ = "results"

    id = Column(Integer, primary_key=True, index=True)

    session_id = Column(
        Integer,
        ForeignKey("exam_sessions.id"),
        nullable=False,
        unique=True
    )

    total_marks = Column(Float, nullable=True)

    obtained_marks = Column(Float, nullable=True)

    # Per-question score breakdown required for result review.
    question_scores = Column(JSON, nullable=True)

    # Compatibility with existing result-handling code.
    marks_obtained = synonym("obtained_marks")

    percentage = Column(Float, nullable=True)

    # Optional grade entered by the examiner at result publication.
    # When empty, the student-facing API derives the standard letter grade.
    grade = Column(String(20), nullable=True)

    evaluated_at = Column(DateTime(), nullable=True)

    # Staff-only provenance for the completed result.
    evaluation_type = Column(String(20), nullable=True)
    evaluator_name = Column(String(300), nullable=True)

    is_published = Column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )

    published_at = Column(DateTime(), nullable=True)

    session = relationship(
        "ExamSession",
        back_populates="result"
    )


# -----------------------------------------
# PROCTOR EVENTS TABLE
# -----------------------------------------

class ProctorEvent(Base):
    __tablename__ = "proctor_events"

    id = Column(Integer, primary_key=True, index=True)

    session_id = Column(
        Integer,
        ForeignKey("exam_sessions.id"),
        nullable=False
    )

    event_type = Column(String(100), nullable=False)

    description = Column(Text, nullable=True)

    suspicion_points = Column(Float, nullable=True)

    # Running server-calculated session score immediately after this event.
    cumulative_suspicion_score = Column(
        Float,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    # Compatibility with existing proctoring code.
    suspicion_score = synonym("suspicion_points")

    created_at = Column(
        DateTime(),
        default=utc_now_naive,
        nullable=True
    )

    # Compatibility with existing code.
    recorded_at = synonym("created_at")

    snapshot_data = Column(Text, nullable=True)

    gaze_data = Column(JSON, nullable=True)

    tab_switch_count = Column(Integer, nullable=True)

    session = relationship(
        "ExamSession",
        back_populates="proctor_events"
    )


# -----------------------------------------
# ADMIN ACTIVITY LOGS TABLE
# -----------------------------------------

class AdminActivityLog(Base):
    __tablename__ = "admin_activity_logs"

    id = Column(Integer, primary_key=True, index=True)

    actor_user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=False
    )

    target_user_id = Column(
        Integer,
        ForeignKey("users.id"),
        nullable=True
    )

    action = Column(String(100), nullable=False)

    details = Column(JSON, nullable=True)

    created_at = Column(
        DateTime(),
        nullable=False,
        default=utc_now_naive,
        server_default=text("CURRENT_TIMESTAMP")
    )

    actor = relationship(
        "User",
        back_populates="admin_actions",
        foreign_keys=[actor_user_id]
    )

    target = relationship(
        "User",
        back_populates="admin_targets",
        foreign_keys=[target_user_id]
    )


# -----------------------------------------
# PLATFORM SETTINGS
# -----------------------------------------

class PlatformSetting(Base):
    __tablename__ = "platform_settings"

    setting_key = Column(String(100), primary_key=True)
    setting_value = Column(String(500), nullable=False)
    updated_by = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_at = Column(DateTime(), nullable=False, default=utc_now_naive)


# -----------------------------------------
# BACKWARD-COMPATIBILITY ALIASES
# -----------------------------------------

QuestionBank = Question



# -----------------------------------------
# ACCOUNT LOGIN HISTORY
# -----------------------------------------

class LoginHistory(Base):
    __tablename__ = "login_history"

    id = Column(Integer, primary_key=True)
    user_id = Column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    logged_in_at = Column(DateTime(), nullable=False, default=utc_now_naive, server_default=text("CURRENT_TIMESTAMP"))
    ip_address = Column(String(45), nullable=True)
    user_agent = Column(String(500), nullable=True)

    __table_args__ = (
        Index("ix_login_history_user_logged_in_at", "user_id", "logged_in_at"),
    )


# -----------------------------------------
# SUSPICIOUS-ACTIVITY EXAM BLOCK REQUESTS
# -----------------------------------------

class ExamBlockRequest(Base):
    __tablename__ = "exam_block_requests"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("exam_sessions.id"), nullable=False, index=True)
    triggering_event_id = Column(Integer, ForeignKey("proctor_events.id"), nullable=True)
    activity_type = Column(String(100), nullable=False)
    reason = Column(Text, nullable=False)
    event_details = Column(JSON, nullable=True)
    status = Column(String(30), nullable=False, default="pending", server_default="pending", index=True)
    decision_reason = Column(Text, nullable=True)
    decided_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive, server_default=text("CURRENT_TIMESTAMP"))
    decided_at = Column(DateTime(), nullable=True)

    exam = relationship("Exam")
    student = relationship("User", foreign_keys=[student_id])
    session = relationship("ExamSession")
    triggering_event = relationship("ProctorEvent")
    decider = relationship("User", foreign_keys=[decided_by])

    __table_args__ = (
        Index("ix_exam_block_requests_exam_student_status", "exam_id", "student_id", "status"),
    )


# -----------------------------------------
# PERSISTENT RANDOM EXAMINATION PAPER POOL
# -----------------------------------------

class ExamPaperPool(Base):
    __tablename__ = "exam_paper_pool"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id", ondelete="CASCADE"), nullable=False, index=True)
    signature = Column(String(64), nullable=False)
    question_ids = Column(JSON, nullable=False)
    marks_snapshot = Column(JSON, nullable=False)
    # available -> allocated -> locked; locked papers are never recycled.
    status = Column(String(20), nullable=False, default="available", server_default="available", index=True)
    allocated_student_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    allocated_session_id = Column(Integer, ForeignKey("exam_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime(), nullable=False, default=utc_now_naive, server_default=text("CURRENT_TIMESTAMP"))
    allocated_at = Column(DateTime(), nullable=True)
    locked_at = Column(DateTime(), nullable=True)

    __table_args__ = (
        UniqueConstraint("exam_id", "signature", name="uq_exam_paper_pool_exam_signature"),
        Index("ix_exam_paper_pool_exam_status", "exam_id", "status"),
    )
