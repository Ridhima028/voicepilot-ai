"""
Production safety: rate limits, the read-only demo account, friendly LLM
provider errors, and CORS. No Redis, database or network: all faked.
"""

import os
from datetime import datetime
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite://")

import httpx  # noqa: E402
import pytest  # noqa: E402
import redis  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import dependencies  # noqa: E402
import main  # noqa: E402
from database import get_db  # noqa: E402
from dependencies import get_current_user  # noqa: E402
from models.lecture import Lecture  # noqa: E402
from routers import auth as auth_router  # noqa: E402
from routers import lectures as lectures_router  # noqa: E402
from services import llm_service, rate_limit  # noqa: E402

DEMO = "demo@voicepilot.app"


class FakeRedis:
    """Just enough of redis-py for the limiter: incrby + expire."""

    def __init__(self):
        self.store, self.ttl = {}, {}

    def incrby(self, key, amount):
        self.store[key] = self.store.get(key, 0) + amount
        return self.store[key]

    def expire(self, key, seconds):
        self.ttl[key] = seconds


class BrokenRedis:
    def incrby(self, key, amount):
        raise redis.ConnectionError("redis is down")


@pytest.fixture
def limiter_on(monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_ENABLED", True)
    fake = FakeRedis()
    monkeypatch.setattr(rate_limit, "_redis", lambda: fake)
    return fake


# --------------------------------------------------------------------------
# check_rate_limit
# --------------------------------------------------------------------------

def call(limit=3, cost=1, now=1_000_000.0):
    rate_limit.check_rate_limit("uploads", "user:7", limit, 86400, "Daily limit reached.", cost=cost, now=now)


def test_allows_up_to_the_limit_then_429(limiter_on):
    for _ in range(3):
        call()
    with pytest.raises(HTTPException) as exc:
        call()
    assert exc.value.status_code == 429
    assert exc.value.detail.startswith("Daily limit reached. Try again in")
    assert int(exc.value.headers["Retry-After"]) > 0


def test_key_expires_with_its_window(limiter_on):
    call()
    (key, ttl), = limiter_on.ttl.items()
    assert key.startswith("rl:uploads:user:7:") and ttl == 86400


def test_retry_after_points_to_window_end(limiter_on):
    now = 86400 * 100 + 86400 - 599   # 599 s before the day window ends
    for _ in range(3):
        call(now=now)
    with pytest.raises(HTTPException) as exc:
        call(now=now)
    assert exc.value.headers["Retry-After"] == "600"   # +1 s safety margin
    assert "10 minutes" in exc.value.detail


def test_new_window_resets_the_count(limiter_on):
    for _ in range(3):
        call(now=86400 * 100)
    call(now=86400 * 101)   # next day: allowed again


def test_cost_counts_multiple_items(limiter_on):
    call(limit=20, cost=7)
    call(limit=20, cost=7)
    with pytest.raises(HTTPException):
        call(limit=20, cost=7)   # 21 > 20


def test_fails_open_when_redis_is_down(monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(rate_limit, "_redis", lambda: BrokenRedis())
    for _ in range(10):
        call()   # never raises


def test_disabled_is_a_no_op(monkeypatch):
    monkeypatch.setattr(rate_limit, "RATE_LIMIT_ENABLED", False)
    monkeypatch.setattr(rate_limit, "_redis", lambda: BrokenRedis())
    for _ in range(10):
        call()


# --------------------------------------------------------------------------
# Login / signup limits (per IP), through the real app
# --------------------------------------------------------------------------

def test_login_attempts_are_limited_per_ip(limiter_on, monkeypatch):
    monkeypatch.setattr(auth_router, "RATE_LIMIT_LOGINS_PER_MINUTE", 3)

    def wrong_password(user, db):
        raise Exception("Invalid Email or Password")

    monkeypatch.setattr(auth_router, "login_user", wrong_password)
    main.app.dependency_overrides[get_db] = lambda: None
    try:
        http = TestClient(main.app)
        body = {"email": "x@example.com", "password": "nope"}
        codes = [http.post("/auth/login", json=body).status_code for _ in range(4)]
    finally:
        main.app.dependency_overrides.clear()

    assert codes == [400, 400, 400, 429]


# --------------------------------------------------------------------------
# Read-only demo account
# --------------------------------------------------------------------------

def test_demo_user_cannot_write(monkeypatch):
    monkeypatch.setattr(dependencies, "DEMO_EMAIL", DEMO)
    with pytest.raises(HTTPException) as exc:
        dependencies.get_writable_user(SimpleNamespace(email="Demo@VoicePilot.app"))
    assert exc.value.status_code == 403
    assert "read-only demo" in exc.value.detail


def test_normal_user_can_write(monkeypatch):
    monkeypatch.setattr(dependencies, "DEMO_EMAIL", DEMO)
    user = SimpleNamespace(email="student@example.com")
    assert dependencies.get_writable_user(user) is user


class FakeQuery:
    def __init__(self, obj):
        self.obj = obj

    def filter(self, *a, **k):
        return self

    def first(self):
        return self.obj


class FakeSession:
    def __init__(self, lecture):
        self.lecture = lecture

    def query(self, model):
        return FakeQuery(self.lecture)

    def commit(self):
        pass

    def refresh(self, obj):
        pass


def demo_lecture():
    return Lecture(
        id=1, user_id=9, title="Sample", audio_path="audio/9/s.m4a", status="completed",
        transcript="text", created_at=datetime.utcnow(), summary="existing summary",
    )


@pytest.fixture
def demo_client(monkeypatch):
    monkeypatch.setattr(dependencies, "DEMO_EMAIL", DEMO)
    main.app.dependency_overrides[get_db] = lambda: FakeSession(demo_lecture())
    main.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=9, email=DEMO)
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


@pytest.mark.parametrize("method,path", [
    ("post", "/lectures/1/summary?regenerate=true"),
    ("post", "/lectures/1/study-pack"),
    ("post", "/lectures/1/retry"),
    ("delete", "/lectures/1"),
    ("post", "/lectures/from-youtube"),
])
def test_demo_account_writes_get_403(demo_client, method, path):
    kwargs = {"json": {"url": "https://youtu.be/jNQXAC9IVRw"}} if "youtube" in path else {}
    res = getattr(demo_client, method)(path, **kwargs)
    assert res.status_code == 403
    assert "read-only demo" in res.json()["detail"]


def test_demo_account_can_read(demo_client):
    res = demo_client.get("/lectures/1")
    assert res.status_code == 200
    assert res.json()["summary"] == "existing summary"


def test_config_shares_demo_login(monkeypatch):
    monkeypatch.setattr(main, "DEMO_EMAIL", DEMO)
    monkeypatch.setattr(main, "DEMO_PASSWORD", "public-demo-pass")
    assert TestClient(main.app).get("/config").json()["demo"] == {
        "email": DEMO, "password": "public-demo-pass",
    }


def test_config_without_demo(monkeypatch):
    monkeypatch.setattr(main, "DEMO_EMAIL", None)
    assert TestClient(main.app).get("/config").json()["demo"] is None


# --------------------------------------------------------------------------
# AI generation: daily limit + friendly provider errors
# --------------------------------------------------------------------------

@pytest.fixture
def owner_client(monkeypatch):
    lecture = demo_lecture()
    lecture.summary = None
    main.app.dependency_overrides[get_db] = lambda: FakeSession(lecture)
    main.app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=9, email="student@example.com")
    yield TestClient(main.app)
    main.app.dependency_overrides.clear()


def test_ai_limit_returns_429(owner_client, limiter_on, monkeypatch):
    monkeypatch.setattr(lectures_router, "RATE_LIMIT_AI_PER_DAY", 1)

    async def fake_summary(transcript):
        return "a summary"

    monkeypatch.setattr(lectures_router, "generate_summary", fake_summary)
    assert owner_client.post("/lectures/1/summary?regenerate=true").status_code == 200
    res = owner_client.post("/lectures/1/summary?regenerate=true")
    assert res.status_code == 429
    assert "AI generations" in res.json()["detail"]


def test_provider_busy_becomes_503_with_retry_after(owner_client, monkeypatch):
    async def busy(transcript):
        raise llm_service.LLMUnavailableError(llm_service.LLM_BUSY_MESSAGE)

    monkeypatch.setattr(lectures_router, "generate_summary", busy)
    res = owner_client.post("/lectures/1/summary")
    assert res.status_code == 503
    assert res.headers["Retry-After"] == "60"
    assert "busy" in res.json()["detail"]


@pytest.fixture
def openrouter(monkeypatch):
    monkeypatch.setattr(llm_service, "QWEN_API_KEY", "test-key")
    calls = []

    def reply(status):
        async def fake_post(self, url, headers=None, json=None, **kw):
            calls.append(status)
            return httpx.Response(status, text="provider says no", request=httpx.Request("POST", url))
        monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    async def no_sleep(seconds):
        pass

    monkeypatch.setattr(llm_service.asyncio, "sleep", no_sleep)
    return reply, calls


def test_openrouter_429_after_retries_is_friendly(openrouter):
    import asyncio
    reply, calls = openrouter
    reply(429)
    with pytest.raises(llm_service.LLMUnavailableError, match="busy"):
        asyncio.run(llm_service.generate_summary("text"))
    assert len(calls) == 3   # retried first


def test_openrouter_402_fails_fast_with_credit_message(openrouter):
    import asyncio
    reply, calls = openrouter
    reply(402)
    with pytest.raises(llm_service.LLMUnavailableError, match="out of credit"):
        asyncio.run(llm_service.generate_summary("text"))
    assert len(calls) == 1   # no point retrying


# --------------------------------------------------------------------------
# CORS
# --------------------------------------------------------------------------

def test_cors_allows_only_configured_origin():
    import config
    allowed = config.CORS_ORIGINS[0]
    http = TestClient(main.app)
    ok = http.options("/health", headers={"Origin": allowed, "Access-Control-Request-Method": "GET"})
    bad = http.options("/health", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == allowed
    assert "access-control-allow-origin" not in bad.headers
