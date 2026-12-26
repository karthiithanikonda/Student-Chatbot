"""Administration: AI service, users and limits."""

import asyncio
import json
import secrets
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func

from .. import accuracy, ai, assistant, security
from ..common import AI, DB, get_setting, iso, local_now, set_setting, text
from ..db import Conversation, Document, Message, Quiz, SessionLocal, Setting, UsageEvent, User, utcnow

router = APIRouter(prefix="/api/admin", dependencies=[Depends(security.admin_user)])
Admin = Annotated[User, Depends(security.admin_user)]


class AISettings(BaseModel):
    provider: Literal["gemini", "openai", "anthropic", "ollama", "custom"]
    model: text(0, 120) = ""
    base_url: text(0, 300) = ""
    api_key: text(0, 2000) | None = None  # None keeps the saved key


class AppSettings(BaseModel):
    signup_open: bool
    daily_limit: int = Field(ge=0, le=100_000)


class UserChange(BaseModel):
    is_active: bool | None = None
    is_admin: bool | None = None


def merged(db, data: AISettings) -> ai.AIConfig:
    """The settings in the form, with the saved key when the form leaves it out."""
    saved, info = ai.load_config(db), ai.PROVIDERS[data.provider]
    if data.base_url and not data.base_url.startswith(("http://", "https://")):
        raise HTTPException(400, "The address must start with http:// or https://")
    base_url = data.base_url or info.base_url
    key = data.api_key and ai.clean_key(data.provider, data.api_key)
    if key and not (key.isascii() and key.isprintable() and " " not in key):
        raise HTTPException(400, "This does not look like an API key. Copy only the key itself, with no other words.")
    if key is None:
        # A saved key is only ever sent to the service it was entered for.
        same = saved.provider == data.provider and saved.base_url == base_url
        key = saved.api_key if same else ""
    return ai.AIConfig(data.provider, key, data.model or info.model, base_url)


@router.get("/ai")
def get_ai(db: DB):
    config = ai.load_config(db)
    return {
        "provider": config.provider,
        "model": config.model,
        "base_url": config.base_url,
        "has_key": bool(config.api_key),
        "ready": config.ready,
        "providers": [
            {"id": key, "label": p.label, "model": p.model, "base_url": p.base_url, "needs_key": p.needs_key,
             "key_url": p.key_url}
            for key, p in ai.PROVIDERS.items()
        ],
    }  # fmt: skip


@router.put("/ai")
async def save_ai(data: AISettings, db: DB):
    """Try the service first, and do not save settings that it refuses."""
    config = merged(db, data)
    if not config.ready:
        raise HTTPException(400, "Please fill in the API key, model and address that this service needs.")
    warning, used = "", []
    try:
        reply = await ai.complete(
            config, "Reply with one short sentence.", "Say hello to a student.", patience=20, used=used
        )
        if not reply.strip():
            raise ai.AIError("The service answered, but with no text. Try another model.")
        if used[-1] != config.model:
            warning = f"{config.model} is busy right now, so {used[-1]} answered."
    except ai.AIError as error:
        explained = f"{error} The service said: {error.detail}" if error.detail else str(error)
        # A busy service or a used-up limit says nothing against the settings, so they are kept.
        if error.status != 429 and (error.status or 0) < 500:
            raise ai.AIError(explained) from error
        reply, warning = "", explained
    values = {
        "ai_provider": config.provider,
        "ai_model": config.model,
        "ai_base_url": config.base_url,
        "ai_key": security.encrypt(config.api_key),
    }
    for key, value in values.items():
        set_setting(db, key, value)
    db.commit()
    return {"reply": reply.strip()[:300], "warning": warning}


@router.post("/ai/models")
async def available_models(data: AISettings, db: DB):
    return await ai.list_models(merged(db, data))


@router.delete("/ai", status_code=204)
def disconnect_ai(db: DB):
    db.query(Setting).filter(Setting.key.like("ai_%")).delete()
    db.commit()


@router.get("/accuracy")
def last_accuracy(db: DB):
    return json.loads(get_setting(db, "accuracy", "null"))


@router.post("/accuracy")
async def check_accuracy(admin: Admin, config: AI):
    """Ask every test question the way a student's question is asked, and stream the progress as JSON lines."""
    system = assistant.build_system(admin, "tutor", [], local_now(admin))
    slots = asyncio.Semaphore(3)
    used = []

    async def ask(question: str) -> str:
        prompt = assistant.with_material(question, [], assistant.calculate(question)) + accuracy.INSTRUCTION
        for wait in (20, 40, 0):  # free plans allow only a few requests a minute
            try:
                async with slots:
                    return await ai.complete(config, system, prompt, used=used)
            except ai.AIError:
                if not wait:
                    raise
                await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    async def check(item):
        subject, question, accepted = item
        try:
            got = accuracy.final_answer(await ask(question))
        except ai.AIError:
            return None
        return {
            "question": f"{subject}: {question}",
            "expected": accepted[0],
            "got": got[:200],
            "ok": accuracy.is_correct(got, accepted),
        }

    async def progress():
        tasks = [asyncio.create_task(check(item)) for item in accuracy.QUESTIONS]
        results = []
        try:
            for finished in asyncio.as_completed(tasks):
                results.append(await finished)
                correct = sum(bool(result and result["ok"]) for result in results)
                yield json.dumps({"done": len(results), "total": len(tasks), "correct": correct}) + "\n"
        finally:
            for task in tasks:
                task.cancel()
        answered = [result for result in results if result]
        summary = {
            "model": ", ".join(sorted(set(used))) or config.model,
            "at": iso(utcnow()),
            "answered": len(answered),
            "correct": sum(result["ok"] for result in answered),
            "failed": len(results) - len(answered),
            "wrong": [result for result in answered if not result["ok"]],
        }
        with SessionLocal() as db:
            set_setting(db, "accuracy", json.dumps(summary))
            db.commit()
        yield json.dumps({"result": summary}) + "\n"

    return StreamingResponse(progress(), media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})


@router.get("/overview")
def overview(db: DB):
    recent = utcnow() - timedelta(days=7)
    recent_events = db.query(UsageEvent).filter(UsageEvent.created_at > recent)
    return {
        "users": db.query(User).count(),
        "active_users": recent_events.with_entities(func.count(func.distinct(UsageEvent.user_id))).scalar(),
        "ai_requests": recent_events.count(),
        "conversations": db.query(Conversation).count(),
        "messages": db.query(Message).count(),
        "documents": db.query(Document).count(),
        "quizzes": db.query(Quiz).count(),
        "liked": db.query(Message).filter_by(feedback=1).count(),
        "disliked": db.query(Message).filter_by(feedback=-1).count(),
        "signup_open": get_setting(db, "signup_open", "1") == "1",
        "daily_limit": int(get_setting(db, "daily_limit", "200")),
    }


@router.put("/settings", status_code=204)
def save_settings(data: AppSettings, db: DB):
    set_setting(db, "signup_open", "1" if data.signup_open else "0")
    set_setting(db, "daily_limit", str(data.daily_limit))
    db.commit()


@router.get("/users")
def list_users(db: DB):
    counts = dict(db.query(UsageEvent.user_id, func.count()).group_by(UsageEvent.user_id).all())
    return [
        {
            "id": user.id, "name": user.name, "email": user.email, "is_admin": user.is_admin,
            "is_active": user.is_active, "requests": counts.get(user.id, 0), "created_at": iso(user.created_at),
        }
        for user in db.query(User).order_by(User.id)
    ]  # fmt: skip


def other_user(db, user_id: int, admin: User) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(404, "Not found.")
    if user.id == admin.id:
        raise HTTPException(400, "You cannot change your own account here.")
    return user


@router.patch("/users/{user_id}", status_code=204)
def change_user(user_id: int, data: UserChange, admin: Admin, db: DB):
    user = other_user(db, user_id, admin)
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(user, field, value)
    if not user.is_active:
        security.end_all_sessions(db, user.id)
    db.commit()


@router.post("/users/{user_id}/reset-password")
def reset_password(user_id: int, admin: Admin, db: DB):
    """Set a temporary password that the administrator hands to the student."""
    user = other_user(db, user_id, admin)
    password = secrets.token_urlsafe(9)
    user.password_hash = security.hash_password(password)
    security.end_all_sessions(db, user.id)
    db.commit()
    return {"password": password}
