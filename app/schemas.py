from datetime import date, datetime
import math
from enum import Enum
from typing import Any

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    model_validator,
)


# ==========================================
# USER ROLES
# ==========================================

class UserRole(str, Enum):
    STUDENT = "student"
    EXAMINER = "examiner"
    ADMIN = "admin"


# ==========================================
# QUESTION ENUMERATIONS
# ==========================================

class QuestionTypeSchema(str, Enum):
    MCQ = "MCQ"
    MULTI_SELECT = "multi_select"
    SHORT_ANSWER = "short_answer"
    LONG_ANSWER = "long_answer"
    IMAGE_UPLOAD = "image_upload"

    @classmethod
    def _missing_(cls, value):
        # Accept older lowercase MCQ requests.
        if isinstance(value, str) and value.lower() == "mcq":
            return cls.MCQ
        return None


class DifficultyLevelSchema(str, Enum):
    EASY = "easy"
    MEDIUM = "medium"
    HARD = "hard"


# ==========================================
# COMMON BASE SCHEMA
# ==========================================

class BaseSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ==========================================
# STUDENT REGISTRATION
# ==========================================

class StudentRegister(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


# ==========================================
# ONE-TIME INITIAL ADMIN BOOTSTRAP
# ==========================================

class InitialAdminBootstrapRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


# ==========================================
# LOGIN
# ==========================================

class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


# ==========================================
# TOKEN RESPONSE
# ==========================================

class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"
    expires_in: int
    user: dict[str, Any]


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=32, max_length=256)


# ==========================================
# USER RESPONSE
# ==========================================

class UserResponse(BaseSchema):
    id: int
    full_name: str
    email: EmailStr
    department: str | None = None
    role: UserRole
    is_active: bool | None = True
    created_by_user_id: int | None = None
    created_by_name: str | None = None
    created_by_role: str | None = None


class UserProfileResponse(UserResponse):
    date_of_birth: date | None = None
    full_name_edit_count: int = 0
    email_edit_count: int = 0
    department_edit_count: int = 0
    date_of_birth_edit_count: int = 0


# ==========================================
# ADMIN USER CREATION
# ==========================================

class AdminUserCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: EmailStr
    department: str | None = Field(default=None, max_length=100)
    password: str = Field(min_length=8, max_length=128)
    role: UserRole


# ==========================================
# USER ACCOUNT STATUS
# ==========================================

class UserStatusUpdate(BaseModel):
    is_active: bool


# ==========================================
# PASSWORD CHANGE
# ==========================================

class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# ==========================================
# CURRENT USER PROFILE UPDATE
# ==========================================

class UserProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: EmailStr | None = None
    department: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None


class LoginHistoryResponse(BaseSchema):
    id: int
    logged_in_at: datetime
    ip_address: str | None = None
    user_agent: str | None = None


# ==========================================
# QUESTION CREATION
# ==========================================

class QuestionCreate(BaseModel):
    question_text: str | None = Field(default=None)

    question_type: QuestionTypeSchema

    subject: str = Field(min_length=1, max_length=100)

    # Retained for compatibility with older API clients.
    # The current database has no separate topic column.
    topic: str | None = Field(default=None, max_length=150)

    difficulty: DifficultyLevelSchema

    options: list[str] | None = None

    expected_answer: str | None = None

    model_answer_text: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "model_answer_text",
            "model_answer"
        )
    )

    tags: list[str] | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "tags",
            "keywords"
        )
    )

    marks: float = Field(gt=0, allow_inf_nan=False)

    negative_marks: float = Field(
        default=0.0,
        ge=0,
        allow_inf_nan=False
    )

    correct_option_index: int | None = Field(
        default=None,
        ge=0
    )

    correct_option_indices: list[int] | None = None

    @property
    def model_answer(self):
        return self.model_answer_text

    @property
    def keywords(self):
        return self.tags


# ==========================================
# EXAM CREATION
# ==========================================

class ExamCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)

    subject: str | None = Field(
        default=None,
        max_length=100
    )

    duration_minutes: int | None = Field(default=None, gt=0)

    total_questions: int | None = Field(default=None, gt=0)

    total_marks: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    randomize_questions: bool = True

    selection_rules: dict[str, Any] | None = None

    start_time: datetime | None = None

    end_time: datetime | None = None

    negative_marking: bool = False

    proctoring_enabled: bool = False

    gaze_tracking_sensitivity: float = Field(
        default=0.5,
        ge=0,
        le=1,
        allow_inf_nan=False
    )

    max_tab_switch_warnings: int = Field(
        default=3,
        ge=0
    )

    suspicious_activity_limits: dict[str, int] = Field(default_factory=dict)
    suspicious_activity_enabled: dict[str, bool] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_schedule_times(self):
        selection_rules = self.selection_rules or {}
        group_counts = selection_rules.get("group_counts")
        question_time_limits = selection_rules.get("question_time_limits") or {}
        if group_counts is not None and (
            not isinstance(group_counts, dict)
            or not group_counts
            or any(
                isinstance(value, bool) or not isinstance(value, int) or value < 0
                for value in group_counts.values()
            )
        ):
            raise ValueError("Type/difficulty question counts must be non-negative whole numbers.")
        if self.duration_minutes is None and not question_time_limits:
            raise ValueError(
                "Configure an overall examination time, question-group time limits, or both."
            )
        if self.total_questions is None and not group_counts:
            raise ValueError(
                "Enter a total question count or configure counts by question type and difficulty."
            )
        if group_counts:
            configured_count = sum(group_counts.values())
            if self.total_questions is not None and configured_count != self.total_questions:
                raise ValueError("Type/difficulty question counts must equal Total Questions.")
            if configured_count <= 0:
                raise ValueError("Configure at least one question in the type/difficulty groups.")
        marks_by_group = selection_rules.get("marks_by_group")
        if marks_by_group is not None and self.total_marks is not None:
            raise ValueError("Choose either total examination marks or marks by question type/difficulty, not both.")
        if marks_by_group is not None:
            allowed_groups = {f"{difficulty}|{question_type}" for difficulty in ("easy", "medium", "hard") for question_type in ("MCQ", "multi_select", "short_answer", "long_answer", "image_upload")}
            if not isinstance(marks_by_group, dict) or not marks_by_group or set(marks_by_group) - allowed_groups:
                raise ValueError("Marks by type/difficulty must be a non-empty map of valid question groups.")
            if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 for value in marks_by_group.values()):
                raise ValueError("Maximum marks for each configured question group must be positive.")
        if self.total_marks is not None and self.total_questions is None and not group_counts:
            raise ValueError("Total Questions is required when validating Total Marks.")
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError(
                "Enter both examination schedule times, or leave both empty."
            )
        allowed_suspicious_types = {
            "face_not_detected", "multiple_faces", "gaze_away",
            "suspicious_movement", "tab_switch", "window_blur",
            "webcam_error", "fullscreen_exit", "context_menu_attempt",
            "copy_attempt", "cut_attempt", "paste_attempt", "text_selection_attempt",
        }
        if set(self.suspicious_activity_limits) - allowed_suspicious_types:
            raise ValueError("Suspicious-activity limits contain an unsupported event type.")
        if any(
            isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 100
            for value in self.suspicious_activity_limits.values()
        ):
            raise ValueError("Suspicious-activity limits must be whole numbers from 0 to 100.")
        if set(self.suspicious_activity_enabled) - allowed_suspicious_types:
            raise ValueError("Suspicious-activity settings contain an unsupported event type.")
        if any(not isinstance(value, bool) for value in self.suspicious_activity_enabled.values()):
            raise ValueError("Each suspicious-activity setting must be true or false.")
        return self


class ExamScheduleUpdate(BaseModel):
    start_time: datetime
    end_time: datetime


# ==========================================
# GENERAL MESSAGE RESPONSE
# ==========================================

class MessageResponse(BaseModel):
    message: str


class ExaminerStudentUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: EmailStr | None = None
    department: str | None = Field(default=None, max_length=100)
    date_of_birth: date | None = None
