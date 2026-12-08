import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone

from jose import jwt, JWTError

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    JWT_SECRET_KEY,
    JWT_ALGORITHM,
    create_access_token,
    create_account_refresh_token,
    hash_account_refresh_token,
    hash_password,
    verify_password,
)
from app.database import get_db
from app.models import ExamSession, LoginHistory, User
from app.schemas import (
    InitialAdminBootstrapRequest,
    LoginRequest,
    MessageResponse,
    RefreshTokenRequest,
    StudentRegister,
    TokenResponse,
    UserResponse,
    UserRole,
)


router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


# -----------------------------------------
# REUSABLE ADMIN CREATION WITH SERVER SECRET
# -----------------------------------------

@router.post(
    "/bootstrap-admin",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
def create_admin_with_setup_secret(
    admin_data: InitialAdminBootstrapRequest,
    setup_token: str | None = Header(
        default=None,
        alias="X-Admin-Bootstrap-Token"
    ),
    db: Session = Depends(get_db)
):
    """
    Create an Admin without a user login.

    This endpoint can create additional Admin accounts at any time.
    It is enabled only when ADMIN_BOOTSTRAP_SECRET is configured on
    the backend and every request supplies the matching secret header.
    """

    configured_token = os.getenv("ADMIN_BOOTSTRAP_SECRET")

    # Keep the endpoint unavailable unless a strong server-side secret exists.
    if not configured_token:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Not found."
        )

    if len(configured_token) < 32:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Admin creation is not securely configured."
        )

    if not setup_token or not hmac.compare_digest(
        setup_token,
        configured_token
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid Admin creation token."
        )

    normalized_email = str(admin_data.email).strip().lower()

    existing_user = db.query(User).filter(
        func.lower(User.email) == normalized_email
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    new_admin = User(
        full_name=admin_data.full_name.strip(),
        email=normalized_email,
        password_hash=hash_password(admin_data.password),
        role=UserRole.ADMIN.value,
        is_active=True,
    )

    try:
        db.add(new_admin)
        db.commit()
        db.refresh(new_admin)
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    return new_admin


# -----------------------------------------
# STUDENT PUBLIC REGISTRATION
# -----------------------------------------

@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED
)
def register_student(
    student_data: StudentRegister,
    db: Session = Depends(get_db)
):
    """
    Allow public registration for Students only.
    Admin and Examiner accounts must be created by an Admin.
    """

    normalized_email = str(student_data.email).strip().lower()

    existing_user = db.query(User).filter(
        func.lower(User.email) == normalized_email
    ).first()

    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    new_student = User(
        full_name=student_data.full_name,
        email=normalized_email,
        password_hash=hash_password(student_data.password),
        role=UserRole.STUDENT.value,
        is_active=True
    )

    try:
        db.add(new_student)
        db.commit()
        db.refresh(new_student)

    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists."
        )

    return new_student


# -----------------------------------------
# USER LOGIN
# -----------------------------------------

@router.post(
    "/login",
    response_model=TokenResponse
)
def login(
    login_data: LoginRequest,
    request: Request,
    db: Session = Depends(get_db)
):
    """
    Allow Students, Examiners and Admins to log in.
    """

    normalized_email = str(login_data.email).strip().lower()

    user = db.query(User).filter(
        func.lower(User.email) == normalized_email
    ).first()

    if user is None or not verify_password(
        login_data.password,
        user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive. Contact an Admin."
        )

    # Keep the hash that was verified so a concurrent password change can be
    # detected after acquiring the row lock without hashing the password twice.
    verified_password_hash = user.password_hash

    # Serialize concurrent logins for this account. On PostgreSQL, the row
    # lock ensures the last committed login is the only active device.
    user = db.query(User).filter(
        User.id == user.id
    ).with_for_update().populate_existing().one()

    # Re-check account state and password after acquiring the lock so an
    # account deactivation or password change racing with login is respected.
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account is inactive. Contact an Admin."
        )

    if user.password_hash != verified_password_hash:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
            headers={"WWW-Authenticate": "Bearer"}
        )

    if user.active_session_id:
        # A valid password on a second device must not silently replace the
        # currently active device. Return a short-lived signed takeover ticket;
        # the current session remains valid until the user explicitly confirms.
        latest_login = db.query(LoginHistory).filter(
            LoginHistory.user_id == user.id,
        ).order_by(LoginHistory.logged_in_at.desc(), LoginHistory.id.desc()).first()
        takeover_payload = {
            "sub": str(user.id),
            "active_session_id": user.active_session_id,
            "token_type": "session_termination",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
        }
        takeover_token = jwt.encode(takeover_payload, JWT_SECRET_KEY, algorithm=JWT_ALGORITHM)
        user_agent = latest_login.user_agent if latest_login else None
        client_ip = latest_login.ip_address if latest_login else None
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "ACTIVE_SESSION_EXISTS",
                "message": "This account is already signed in on another device.",
                "device": user_agent or "Previously signed-in device",
                "ip_address": client_ip,
                "logged_in_at": latest_login.logged_in_at.isoformat() if latest_login and latest_login.logged_in_at else None,
                "takeover_token": takeover_token,
            },
        )

    active_session_id = secrets.token_urlsafe(32)
    refresh_token = create_account_refresh_token()
    user.active_session_id = active_session_id
    user.account_refresh_token_hash = hash_account_refresh_token(refresh_token)

    # Exam papers and saved answers remain untouched. Only credentials issued
    # to the previous device are revoked; a new device can resume the same
    # in-progress exam and receive fresh exam credentials.
    db.query(ExamSession).filter(
        ExamSession.student_id == user.id,
        ExamSession.status == "in_progress",
    ).update(
        {ExamSession.exam_token_refresh_hash: None},
        synchronize_session=False,
    )
    # Render and other trusted reverse proxies provide the original client
    # address in X-Forwarded-For. Keep the first client entry for display.
    forwarded_for = request.headers.get("x-forwarded-for")
    client_ip = (
        forwarded_for.split(",")[0].strip()
        if forwarded_for
        else request.client.host if request.client else None
    )
    user_agent = request.headers.get("user-agent")
    db.add(LoginHistory(
        user_id=user.id,
        ip_address=client_ip[:45] if client_ip else None,
        user_agent=user_agent[:500] if user_agent else None,
    ))
    db.commit()

    access_token = create_access_token(
        data={
            "sub": str(user.id),
            "auth_session_id": active_session_id,
        }
    )

    return TokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user={
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "department": user.department,
            "role": user.role,
            "is_active": user.is_active,
        },
    )


@router.post("/refresh", response_model=TokenResponse)
def refresh_account_access_token(
    token_data: RefreshTokenRequest,
    db: Session = Depends(get_db),
):
    """Rotate a normal account refresh token and issue a fresh short-lived access token."""
    try:
        presented_hash = hash_account_refresh_token(token_data.refresh_token)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your login session has expired. Please sign in again.")

    user = db.query(User).filter(
        User.account_refresh_token_hash == presented_hash
    ).with_for_update().first()

    if user is None or not user.is_active or user.is_deleted or not user.active_session_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your login session has expired. Please sign in again.")

    # Rotate under the account row lock: a refresh token can be used only once.
    replacement_refresh_token = create_account_refresh_token()
    user.account_refresh_token_hash = hash_account_refresh_token(replacement_refresh_token)
    db.commit()

    access_token = create_access_token(data={
        "sub": str(user.id),
        "auth_session_id": user.active_session_id,
    })
    return TokenResponse(
        access_token=access_token,
        refresh_token=replacement_refresh_token,
        token_type="bearer",
        expires_in=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user={
            "id": user.id,
            "full_name": user.full_name,
            "email": user.email,
            "department": user.department,
            "role": user.role,
            "is_active": user.is_active,
        },
    )


@router.post("/terminate-session", response_model=MessageResponse)
def terminate_existing_account_session(
    payload: dict,
    db: Session = Depends(get_db),
):
    """Explicitly revoke the active device after a second login was confirmed."""
    takeover_token = payload.get("takeover_token") if isinstance(payload, dict) else None
    if not isinstance(takeover_token, str) or not takeover_token:
        raise HTTPException(status_code=400, detail="A valid session termination request is required.")
    try:
        claims = jwt.decode(takeover_token, JWT_SECRET_KEY, algorithms=[JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=401, detail="The termination request expired. Please sign in again.")
    if claims.get("token_type") != "session_termination":
        raise HTTPException(status_code=401, detail="Invalid session termination request.")
    try:
        user_id = int(claims.get("sub"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid session termination request.")
    expected_session_id = claims.get("active_session_id")
    user = db.query(User).filter(User.id == user_id).with_for_update().first()
    if user is None or not user.is_active or not isinstance(expected_session_id, str):
        raise HTTPException(status_code=401, detail="The active session could not be verified.")
    if not user.active_session_id or not hmac.compare_digest(user.active_session_id, expected_session_id):
        raise HTTPException(status_code=409, detail="The previous session has already ended or a newer session is active. Please sign in again.")
    user.active_session_id = None
    user.account_refresh_token_hash = None
    db.commit()
    return MessageResponse(message="The previous device session was terminated. You can now sign in again.")


@router.post("/logout", response_model=MessageResponse)
def logout_account(
    token_data: RefreshTokenRequest,
    db: Session = Depends(get_db),
):
    """Revoke the current account session using its refresh token."""
    try:
        presented_hash = hash_account_refresh_token(token_data.refresh_token)
    except ValueError:
        presented_hash = None

    if presented_hash:
        user = db.query(User).filter(
            User.account_refresh_token_hash == presented_hash
        ).with_for_update().first()
        if user is not None:
            user.account_refresh_token_hash = None
            user.active_session_id = None
            db.commit()

    return MessageResponse(message="You have been logged out successfully.")
