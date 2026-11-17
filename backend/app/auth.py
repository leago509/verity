from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import User
from .security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15

router = APIRouter(prefix="/auth", tags=["auth"])
bearer = HTTPBearer(auto_error=False)


class RegisterIn(BaseModel):
    name: str = Field(default="", max_length=100)
    email: EmailStr
    password: str = Field(min_length=8)

    @field_validator("password")
    @classmethod
    def not_too_long(cls, v: str) -> str:
        # bcrypt only uses the first 72 bytes, so reject anything longer instead of truncating
        if len(v.encode("utf-8")) > 72:
            raise ValueError("password must be at most 72 bytes")
        return v


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class UserOut(BaseModel):
    id: int
    user_id: str  # same as id, as a string (what the frontend expects)
    name: str
    email: EmailStr


class AuthOut(BaseModel):
    token: str  # what the frontend reads
    access_token: str  # same value, standard OAuth-style name (Swagger, scripts)
    token_type: str = "bearer"
    user: UserOut


def user_out(user: User) -> UserOut:
    # No name given at sign-up: fall back to the part of the email before the @
    name = user.name or user.email.split("@")[0]
    return UserOut(id=user.id, user_id=str(user.id), name=name, email=user.email)


def auth_out(user: User) -> AuthOut:
    token = create_access_token(user.id)
    return AuthOut(token=token, access_token=token, user=user_out(user))


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    """Dependency for protected endpoints: reads 'Authorization: Bearer <token>'."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None:
        raise unauthorized
    user_id = decode_access_token(creds.credentials)
    if user_id is None:
        raise unauthorized
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized
    return user


@router.post("/register", response_model=AuthOut, status_code=status.HTTP_201_CREATED)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email already registered")
    user = User(email=email, name=body.name.strip(), hashed_password=hash_password(body.password))
    db.add(user)
    db.commit()
    return auth_out(user)


@router.post("/login", response_model=AuthOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    now = datetime.now(timezone.utc)

    if user is not None and user.locked_until and _aware(user.locked_until) > now:
        minutes = int((_aware(user.locked_until) - now).total_seconds() // 60) + 1
        raise HTTPException(
            status_code=423,
            detail=f"Too many failed attempts. Try again in {minutes} minute(s).",
        )

    if user is None or not verify_password(body.password, user.hashed_password):
        if user is not None:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= MAX_FAILED_LOGINS:
                user.locked_until = now + timedelta(minutes=LOCK_MINUTES)
                user.failed_login_attempts = 0
                db.commit()
                raise HTTPException(
                    status_code=423,
                    detail=f"Too many failed attempts. Account locked for {LOCK_MINUTES} minutes.",
                )
            db.commit()
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    user.failed_login_attempts = 0
    user.locked_until = None
    db.commit()
    return auth_out(user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(user: User = Depends(get_current_user)):
    """Tokens are stateless, so the client discards its token. This confirms the session is valid."""
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user_out(user)
