from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from config import DEMO_EMAIL
from database import get_db
from models.user import User
from utils.security import decode_access_token

# Shows a padlock + "Bearer token" field in Swagger's Authorize button.
bearer_scheme = HTTPBearer()


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:

    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    payload = decode_access_token(credentials.credentials)
    if payload is None:
        raise credentials_error

    email = payload.get("sub")
    if email is None:
        raise credentials_error

    user = db.query(User).filter(User.email == email).first()
    if user is None:
        raise credentials_error

    return user


def get_writable_user(current_user: User = Depends(get_current_user)) -> User:
    """
    Like get_current_user, for endpoints that change data or spend money
    (upload, generate, retry, delete). The public demo account is read-only:
    visitors can explore its sample lecture but not modify it.
    """
    if DEMO_EMAIL and current_user.email.lower() == DEMO_EMAIL:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "This is a read-only demo account. Create your own free account "
                "to upload lectures and generate study material."
            ),
        )
    return current_user
