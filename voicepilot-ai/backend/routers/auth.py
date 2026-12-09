from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from config import RATE_LIMIT_LOGINS_PER_MINUTE, RATE_LIMIT_SIGNUPS_PER_HOUR
from database import get_db
from schemas.user import UserSignup, UserResponse
from services.auth_services import create_user
from schemas.user import UserLogin
from services.auth_services import login_user
from services.rate_limit import check_rate_limit

router = APIRouter(
    prefix="/auth",
    tags=["Authentication"]
)


def _client_ip(request: Request) -> str:
    # The real visitor IP: uvicorn runs with --proxy-headers behind Caddy.
    return request.client.host if request.client else "unknown"


@router.post(
    "/signup",
    response_model=UserResponse
)
def signup(
    user: UserSignup,
    request: Request,
    db: Session = Depends(get_db)
):
    # Per IP: there is no user yet to count against.
    check_rate_limit(
        "signups", f"ip:{_client_ip(request)}", RATE_LIMIT_SIGNUPS_PER_HOUR, 60 * 60,
        "Too many sign-ups from your network.",
    )
    try:
        return create_user(user, db)

    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

@router.post("/login")
def login(
    user: UserLogin,
    request: Request,
    db: Session = Depends(get_db)
):
    # Slows down password guessing.
    check_rate_limit(
        "logins", f"ip:{_client_ip(request)}", RATE_LIMIT_LOGINS_PER_MINUTE, 60,
        "Too many login attempts.",
    )
    try:
        return login_user(user, db)

    except Exception as e:
        raise HTTPException(
            status_code=400,
            detail=str(e)
        )
