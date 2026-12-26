"""Helpers shared by the API routes."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, TypeVar
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException
from pydantic import StringConstraints
from sqlalchemy.orm import Session

from .ai import AIConfig, load_config
from .db import Setting, UsageEvent, User, get_db, utcnow
from .security import current_user

DB = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]


def text(minimum: int, maximum: int):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=minimum, max_length=maximum)]


Row = TypeVar("Row")


def owned(db: Session, model: type[Row], row_id: int, user: User) -> Row:
    """Load a row, but only if it belongs to this user."""
    row = db.get(model, row_id)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "Not found.")
    return row


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds") + "Z"


def _zone(user: User):
    try:
        return ZoneInfo(user.timezone)
    except (KeyError, ValueError, OSError):
        return UTC


def local_now(user: User) -> datetime:
    return datetime.now(_zone(user))


def local_today(user: User) -> date:
    return local_now(user).date()


def local_date(moment: datetime, user: User) -> date:
    return moment.replace(tzinfo=UTC).astimezone(_zone(user)).date()


def get_setting(db: Session, key: str, default: str) -> str:
    row = db.get(Setting, key)
    return row.value if row and row.value else default


def set_setting(db: Session, key: str, value: str) -> None:
    db.merge(Setting(key=key, value=value))


def count_ai_use(db: Session, user: User, kind: str) -> None:
    """Record one AI request, or refuse it when today's limit is used up."""
    limit = int(get_setting(db, "daily_limit", "200"))
    used = (
        db.query(UsageEvent).filter(UsageEvent.user_id == user.id, UsageEvent.created_at > utcnow() - timedelta(days=1))
    ).count()
    if limit and used >= limit:
        raise HTTPException(429, f"You have used your {limit} AI requests for the last 24 hours.")
    db.add(UsageEvent(user_id=user.id, kind=kind))
    db.commit()


def require_ai(db: DB) -> AIConfig:
    config = load_config(db)
    if not config.ready:
        raise HTTPException(503, "No AI service is connected yet. An administrator can add one under Admin.")
    return config


AI = Annotated[AIConfig, Depends(require_ai)]
