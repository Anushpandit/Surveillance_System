"""FastAPI dependencies for bearer authentication and admin authorization."""

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from backend.auth.crud import get_user_by_username
from backend.auth.models import UserModel, UserRole
from backend.auth.security import decode_access_token
from backend.database.database import get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")


def _credentials_error() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _resolve_user_from_token(token: str | None, db: Session) -> UserModel:
    """Validate a raw JWT string and return the active user."""
    error = _credentials_error()
    if not token:
        raise error
    payload = decode_access_token(token)
    if payload is None:
        raise error
    username = payload.get("sub")
    if username is None:
        raise error
    user = get_user_by_username(db, username)
    if user is None or not user.is_active:
        raise error
    return user


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> UserModel:
    """Resolve and validate the active user from a bearer token."""
    return _resolve_user_from_token(token, db)


def get_current_user_media(
    request: Request,
    db: Session = Depends(get_db),
) -> UserModel:
    """Authenticate media/streaming routes.

    ``<img>``/``<video>`` tags cannot send Authorization headers, so these
    routes additionally accept the token as ``?access_token=`` or ``?token=``
    query parameter. JSON API routes must keep using the header-only
    ``get_current_user``.
    """
    header = request.headers.get("Authorization", "")
    token = header[7:] if header.startswith("Bearer ") else None
    if not token:
        token = (
            request.query_params.get("access_token")
            or request.query_params.get("token")
        )
    return _resolve_user_from_token(token, db)


def require_admin(
    current_user: UserModel = Depends(get_current_user),
) -> UserModel:
    """Require the authenticated user to have the admin role."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This action requires admin privileges",
        )
    return current_user
