"""
Creates the public demo account and one fully processed sample lecture, so
visitors see real results the moment they click "Try the demo".

    docker compose --env-file .env.prod -f docker-compose.prod.yml \
        exec backend python -m scripts.seed_demo

Safe to run again: an existing demo user keeps its id (its password is reset
to DEMO_PASSWORD), and the sample lecture is only created if it's missing.

The sample (seed/demo_lecture.json + .m4a) was produced once by running a
text-to-speech lecture through the real pipeline (Whisper + the LLM study
pack). Seeding just loads it: no Whisper, no LLM calls, no cost.
"""

import json
import sys
from datetime import datetime
from pathlib import Path

from config import DEMO_EMAIL, DEMO_PASSWORD
from database import Base, SessionLocal, engine
from migrations import run_additive_migrations
from models.lecture import Lecture, set_status, set_study_pack_status
from models.user import User
from services import storage
from utils.security import hash_password

SEED_DIR = Path(__file__).resolve().parent.parent / "seed"
FIXTURE = SEED_DIR / "demo_lecture.json"
AUDIO = SEED_DIR / "demo_lecture.m4a"


def seed() -> str:
    if not DEMO_EMAIL or not DEMO_PASSWORD:
        raise SystemExit("Set DEMO_EMAIL and DEMO_PASSWORD (see .env.prod.example) first.")

    # Works on a brand-new database too.
    Base.metadata.create_all(bind=engine)
    run_additive_migrations()
    storage.ensure_bucket()

    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == DEMO_EMAIL).first()
        if user is None:
            user = User(username="demo", email=DEMO_EMAIL, hashed_password=hash_password(DEMO_PASSWORD))
            db.add(user)
            db.commit()
            db.refresh(user)
            print(f"Created demo user {DEMO_EMAIL} (id {user.id})")
        else:
            user.hashed_password = hash_password(DEMO_PASSWORD)
            db.commit()
            print(f"Demo user {DEMO_EMAIL} exists (id {user.id}); password synced with DEMO_PASSWORD")

        existing = (
            db.query(Lecture)
            .filter(Lecture.user_id == user.id, Lecture.title == data["title"])
            .first()
        )
        if existing:
            return f"Sample lecture already present (id {existing.id}); nothing to do."

        object_key = f"audio/{user.id}/demo-sample.m4a"
        storage.upload_file(str(AUDIO), object_key, "audio/mp4")

        lecture = Lecture(user_id=user.id, audio_path=object_key, progress=100, **data)
        lecture.created_at = datetime.utcnow()
        set_status(lecture, "completed")
        set_study_pack_status(lecture, "ready")
        db.add(lecture)
        db.commit()
        return f"Created sample lecture '{data['title']}' (id {lecture.id})."
    finally:
        db.close()


if __name__ == "__main__":
    print(seed())
    sys.exit(0)
