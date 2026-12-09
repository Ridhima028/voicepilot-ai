from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from database import engine
from models.user import User
from models.lecture import Lecture
from database import Base

from migrations import run_additive_migrations
from routers import auth, lectures
from services.storage import ensure_bucket
from config import CORS_ORIGINS, DEMO_EMAIL, DEMO_PASSWORD, YOUTUBE_IMPORT_ENABLED

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    # Adds any columns introduced after the tables were first created.
    run_additive_migrations()
    # Create the audio bucket on first boot so uploads never hit "no such bucket".
    ensure_bucket()
    yield


app = FastAPI(
    title="VoicePilot AI",
    lifespan=lifespan
)

# Only the frontend's own origin (the Vercel URL in production) may call the
# API from a browser. Auth is a Bearer token in a header, not a cookie, so
# credentials mode isn't needed.
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
    expose_headers=["Retry-After"],
)

app.include_router(auth.router)
app.include_router(lectures.router)

@app.get("/")
def home():
    return {
        "message": "Welcome to VoicePilot AI 🚀"
    }


@app.get("/config")
def public_config():
    """Feature flags the frontend needs before login. Public: no secrets here."""
    return {
        "youtube_import": YOUTUBE_IMPORT_ENABLED,
        # Public on purpose: the login page offers "Try the demo". The account
        # is read-only (dependencies.get_writable_user), so sharing it is safe.
        "demo": (
            {"email": DEMO_EMAIL, "password": DEMO_PASSWORD}
            if DEMO_EMAIL and DEMO_PASSWORD else None
        ),
    }


@app.get("/health")
def health():
    """Liveness probe — confirms the API is up and the DB is reachable."""
    from sqlalchemy import text
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        db_ok = False

    return {"status": "ok" if db_ok else "degraded", "database": db_ok}
