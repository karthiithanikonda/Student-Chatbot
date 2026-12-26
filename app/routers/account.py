"""Sign up, sign in, profile, memory, dashboard and personal data."""

from datetime import timedelta
from zoneinfo import available_timezones

from fastapi import APIRouter, Cookie, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy.exc import IntegrityError

from .. import security
from ..ai import load_config
from ..common import DB, CurrentUser, get_setting, iso, local_date, local_today, owned, text
from ..db import (
    Card,
    Conversation,
    Deck,
    Document,
    Memory,
    Message,
    Note,
    Plan,
    Quiz,
    QuizAttempt,
    Task,
    UsageEvent,
    User,
)  # fmt: skip

router = APIRouter(prefix="/api")
Password = text(8, 128)


class SignUp(BaseModel):
    name: text(1, 80)
    email: EmailStr
    password: Password
    timezone: str = "Asia/Kolkata"


class SignIn(BaseModel):
    email: text(3, 254)
    password: text(1, 128)


class Profile(BaseModel):
    name: text(1, 80)
    bot_name: text(1, 40)
    language: text(2, 40)
    level: text(0, 80) = ""
    timezone: str

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, value):
        if value not in available_timezones():
            raise ValueError("Unknown time zone")
        return value


class PasswordChange(BaseModel):
    current: text(1, 128)
    new: Password


class PasswordCheck(BaseModel):
    password: text(1, 128)


class MemoryIn(BaseModel):
    text: text(1, 300)


def user_json(user: User) -> dict:
    fields = ("id", "name", "email", "is_admin", "bot_name", "language", "level", "timezone")
    return {field: getattr(user, field) for field in fields}


@router.get("/status")
def status(db: DB):
    return {
        "ai_ready": load_config(db).ready,
        "signup_open": get_setting(db, "signup_open", "1") == "1",
        "first_user": db.query(User.id).first() is None,
    }


@router.post("/signup", status_code=201)
def sign_up(data: SignUp, request: Request, response: Response, db: DB):
    security.signup_limiter.check(request.client.host if request.client else "")
    first = db.query(User.id).first() is None
    if not first and get_setting(db, "signup_open", "1") != "1":
        raise HTTPException(403, "New accounts are switched off. Please ask your administrator.")
    zone = data.timezone if data.timezone in available_timezones() else "Asia/Kolkata"
    user = User(
        name=data.name,
        email=data.email.lower(),
        password_hash=security.hash_password(data.password),
        is_admin=first,
        timezone=zone,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "An account with this email already exists.") from None
    security.start_session(db, response, user)
    return user_json(user)


@router.post("/signin")
def sign_in(data: SignIn, request: Request, response: Response, db: DB):
    email = data.email.lower()
    key = f"{request.client.host if request.client else ''}|{email}"
    security.login_limiter.check(key)
    user = db.query(User).filter_by(email=email).first()
    correct = security.verify_password(data.password, user.password_hash if user else security.DUMMY_HASH)
    if not user or not correct:
        raise HTTPException(401, "The email or password is not correct.")
    if not user.is_active:
        raise HTTPException(403, "This account has been switched off by an administrator.")
    security.login_limiter.reset(key)
    security.start_session(db, response, user)
    return user_json(user)


@router.post("/signout", status_code=204)
def sign_out(response: Response, db: DB, studbot_session: str | None = Cookie(None)):
    security.end_session(db, response, studbot_session)


@router.get("/me")
def me(user: CurrentUser):
    return user_json(user)


@router.put("/me")
def update_profile(data: Profile, user: CurrentUser, db: DB):
    for field, value in data.model_dump().items():
        setattr(user, field, value)
    db.commit()
    return user_json(user)


@router.post("/me/password", status_code=204)
def change_password(data: PasswordChange, response: Response, user: CurrentUser, db: DB):
    if not security.verify_password(data.current, user.password_hash):
        raise HTTPException(400, "Your current password is not correct.")
    user.password_hash = security.hash_password(data.new)
    security.end_all_sessions(db, user.id)
    security.start_session(db, response, user)


@router.post("/me/delete", status_code=204)
def delete_account(data: PasswordCheck, response: Response, user: CurrentUser, db: DB):
    if not security.verify_password(data.password, user.password_hash):
        raise HTTPException(400, "The password is not correct.")
    if (
        user.is_admin
        and db.query(User).filter_by(is_admin=True, is_active=True).count() == 1
        and db.query(User).count() > 1
    ):
        raise HTTPException(400, "You are the only administrator. Make another user an administrator first.")
    db.delete(user)
    db.commit()
    response.delete_cookie(security.COOKIE)


@router.get("/me/export")
def export_data(user: CurrentUser, db: DB):
    """Everything the app stores about this student, as one JSON file."""

    def mine(model):
        return db.query(model).filter_by(user_id=user.id).order_by(model.id)

    return {
        "profile": user_json(user),
        "memories": [memory.text for memory in mine(Memory)],
        "conversations": [
            {
                "title": chat.title,
                "created_at": iso(chat.created_at),
                "messages": [
                    {"role": m.role, "content": m.content, "photo": m.image, "at": iso(m.created_at)}
                    for m in chat.messages
                ],
            }
            for chat in mine(Conversation)
        ],
        "notes": [{"title": note.title, "content": note.content} for note in mine(Note)],
        "documents": [document.name for document in mine(Document)],
        "quizzes": [
            {
                "title": quiz.title,
                "questions": quiz.questions,
                "attempts": [{"score": a.score, "total": a.total, "at": iso(a.created_at)} for a in quiz.attempts],
            }
            for quiz in mine(Quiz)
        ],
        "decks": [
            {"title": deck.title, "cards": [{"front": c.front, "back": c.back} for c in deck.cards]}
            for deck in mine(Deck)
        ],
        "plans": [
            {"title": plan.title, "tasks": [{"title": t.title, "due": str(t.due), "done": t.done} for t in plan.tasks]}
            for plan in mine(Plan)
        ],
    }


@router.get("/memories")
def list_memories(user: CurrentUser, db: DB):
    return [{"id": m.id, "text": m.text} for m in db.query(Memory).filter_by(user_id=user.id).order_by(Memory.id)]


@router.post("/memories", status_code=201)
def add_memory(data: MemoryIn, user: CurrentUser, db: DB):
    memory = Memory(user_id=user.id, text=data.text)
    db.add(memory)
    db.commit()
    return {"id": memory.id, "text": memory.text}


@router.delete("/memories/{memory_id}", status_code=204)
def delete_memory(memory_id: int, user: CurrentUser, db: DB):
    db.delete(owned(db, Memory, memory_id, user))
    db.commit()


@router.get("/dashboard")
def dashboard(user: CurrentUser, db: DB):
    today = local_today(user)
    moments = [row[0] for row in db.query(UsageEvent.created_at).filter_by(user_id=user.id)]
    attempts = (
        db.query(QuizAttempt, Quiz.title).join(Quiz).filter(Quiz.user_id == user.id).order_by(QuizAttempt.id).all()
    )
    moments += [attempt.created_at for attempt, _ in attempts]
    per_day: dict = {}
    for moment in moments:
        day = local_date(moment, user)
        per_day[day] = per_day.get(day, 0) + 1

    # A streak survives until the end of the day after the last activity.
    day = today if today in per_day else today - timedelta(days=1)
    streak = 0
    while day in per_day:
        streak, day = streak + 1, day - timedelta(days=1)

    tasks = (
        db.query(Task, Plan.title).join(Plan).filter(Plan.user_id == user.id, Task.done.is_(False), Task.due <= today)
    )
    due_cards = db.query(Card).join(Deck).filter(Deck.user_id == user.id, (Card.due.is_(None)) | (Card.due <= today))
    questions = db.query(Message).join(Conversation).filter(Conversation.user_id == user.id, Message.role == "user")
    total = sum(attempt.total for attempt, _ in attempts)
    return {
        "streak": streak,
        "questions": questions.count(),
        "documents": db.query(Document).filter_by(user_id=user.id).count(),
        "due_cards": due_cards.count(),
        "quiz_average": round(100 * sum(attempt.score for attempt, _ in attempts) / total) if total else None,
        "activity": [
            {"date": str(today - timedelta(days=back)), "count": per_day.get(today - timedelta(days=back), 0)}
            for back in range(13, -1, -1)
        ],
        "tasks": [
            {"id": task.id, "title": task.title, "minutes": task.minutes, "due": str(task.due), "plan": title,
             "late": task.due < today}
            for task, title in tasks.order_by(Task.due, Task.id).limit(8)
        ],
        "recent_quizzes": [
            {"title": title, "score": attempt.score, "total": attempt.total, "at": iso(attempt.created_at)}
            for attempt, title in attempts[-5:][::-1]
        ],
    }  # fmt: skip
