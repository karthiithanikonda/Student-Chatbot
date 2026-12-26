"""Conversations and streamed answers."""

import json
import logging
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import ai, assistant
from ..common import DB, CurrentUser, count_ai_use, iso, local_now, owned, text
from ..db import Conversation, Document, Memory, Message, SessionLocal, User, utcnow
from ..knowledge import search_documents, search_wikipedia

log = logging.getLogger("studbot.chat")
router = APIRouter(prefix="/api")
Mode = Literal["tutor", "guide", "exam", "code", "friend"]
MAX_MEMORIES = 60


class ChatIn(BaseModel):
    conversation_id: int | None = None
    message: text(0, 12_000) = ""
    image: str = Field("", max_length=4_000_000, pattern=r"^(data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/]+=*)?$")
    mode: Mode = "tutor"
    document_ids: list[int] = []
    look_up: bool = False
    regenerate: bool = False


class ConversationChange(BaseModel):
    title: text(1, 120) | None = None
    pinned: bool | None = None


class Feedback(BaseModel):
    value: Literal[-1, 0, 1]


def message_json(message: Message) -> dict:
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "image": message.image,
        "sources": message.sources,
        "status": message.status,
        "feedback": message.feedback,
        "created_at": iso(message.created_at),
    }


def conversation_json(chat: Conversation) -> dict:
    return {
        "id": chat.id,
        "title": chat.title,
        "mode": chat.mode,
        "pinned": chat.pinned,
        "document_ids": chat.document_ids,
        "updated_at": iso(chat.updated_at),
    }


@router.get("/conversations")
def list_conversations(user: CurrentUser, db: DB, q: str = ""):
    query = db.query(Conversation).filter_by(user_id=user.id)
    if q.strip():
        match = q.strip()[:100]
        in_messages = db.query(Message.conversation_id).filter(Message.content.icontains(match, autoescape=True))
        query = query.filter(
            Conversation.title.icontains(match, autoescape=True) | Conversation.id.in_(in_messages.scalar_subquery())
        )
    rows = query.order_by(Conversation.pinned.desc(), Conversation.updated_at.desc()).limit(200)
    return [conversation_json(chat) for chat in rows]


@router.get("/conversations/{chat_id}")
def get_conversation(chat_id: int, user: CurrentUser, db: DB):
    chat = owned(db, Conversation, chat_id, user)
    return {**conversation_json(chat), "messages": [message_json(message) for message in chat.messages]}


@router.patch("/conversations/{chat_id}")
def change_conversation(chat_id: int, data: ConversationChange, user: CurrentUser, db: DB):
    chat = owned(db, Conversation, chat_id, user)
    for field, value in data.model_dump(exclude_none=True).items():
        setattr(chat, field, value)
    db.commit()
    return conversation_json(chat)


@router.delete("/conversations/{chat_id}", status_code=204)
def delete_conversation(chat_id: int, user: CurrentUser, db: DB):
    db.delete(owned(db, Conversation, chat_id, user))
    db.commit()


@router.post("/messages/{message_id}/feedback", status_code=204)
def give_feedback(message_id: int, data: Feedback, user: CurrentUser, db: DB):
    message = db.get(Message, message_id)
    if message is None:
        raise HTTPException(404, "Not found.")
    owned(db, Conversation, message.conversation_id, user)
    message.feedback = data.value
    db.commit()


def _history(messages: list[Message], budget: int) -> list[dict]:
    """The latest messages that fit the budget, starting with one from the student."""
    kept, used = [], 0
    for message in reversed(messages):
        used += len(message.content)
        if kept and used > budget:
            break
        kept.append({"role": message.role, "content": message.content or "(no answer)", "image": message.image})
    # Photos are large, so only the two newest are sent again.
    for old in [message for message in kept if message["image"]][2:]:
        old["image"] = ""
    kept.reverse()
    while kept and kept[0]["role"] != "user":
        kept.pop(0)
    return kept


def _learn(db: Session, user: User, question: str) -> list[str]:
    """Save facts the student states. Returns what is new."""
    known = {memory.text.lower() for memory in db.query(Memory).filter_by(user_id=user.id)}
    new = [fact[:300] for fact in assistant.find_memories(question) if fact.lower() not in known]
    new = new[: max(0, MAX_MEMORIES - len(known))]
    db.add_all(Memory(user_id=user.id, text=fact) for fact in new)
    return new


def _rename(user: User, question: str) -> str | None:
    if name := assistant.new_bot_name(question):
        user.bot_name = name
        return f"Okay! From now on my name is {name}. 😊"
    if name := assistant.new_user_name(question):
        user.name = name
        return f"Nice to meet you, {name}! I'll remember your name."
    return None


def _event(kind: str, **data) -> str:
    return f"data: {json.dumps({'type': kind, **data}, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def chat(data: ChatIn, user: CurrentUser, db: DB):
    config = ai.load_config(db)
    data.message = data.message or ("Please explain or solve what is in this photo." if data.image else "")
    if data.conversation_id:
        conversation = owned(db, Conversation, data.conversation_id, user)
    elif data.regenerate or not data.message:
        raise HTTPException(400, "Please write a message.")
    else:
        title = " ".join(data.message.split())
        conversation = Conversation(user_id=user.id, title=title[:57] + "..." if len(title) > 60 else title)

    if data.regenerate:
        messages = list(conversation.messages)
        if messages and messages[-1].role == "assistant":
            conversation.messages.remove(messages[-1])
        if not conversation.messages:
            raise HTTPException(400, "There is nothing to answer again.")
        question = conversation.messages[-1].content
    elif not data.message:
        raise HTTPException(400, "Please write a message.")
    else:
        question = data.message

    count_ai_use(db, user, "chat")
    if not data.regenerate:
        db.add(conversation)
        conversation.messages.append(Message(role="user", content=question, image=data.image))
    allowed = db.query(Document.id).filter(Document.user_id == user.id, Document.id.in_(data.document_ids or [0]))
    conversation.document_ids = [row[0] for row in allowed]
    conversation.mode = data.mode
    conversation.updated_at = utcnow()
    learned = [] if data.regenerate else _learn(db, user, question)
    fixed_reply = None if data.regenerate else _rename(user, question)
    db.commit()

    memories = [memory.text for memory in db.query(Memory).filter_by(user_id=user.id).order_by(Memory.id)]
    sources = search_documents(db, user.id, conversation.document_ids, question, overview=config.ready)
    has_image = bool(conversation.messages[-1].image)
    chat_id, title, question_id = conversation.id, conversation.title, conversation.messages[-1].id
    history = _history(conversation.messages, config.history_chars) if config.ready else []
    now = local_now(user)
    profile = {"name": user.name, "bot_name": user.bot_name}

    async def answer():
        nonlocal sources
        reply, status = "", "stopped"
        saved = False

        def save() -> int | None:
            """Uses its own database session, because the request's one may be closed when a student presses Stop."""
            with SessionLocal() as own:
                if not reply.strip() or own.get(Conversation, chat_id) is None:
                    return None
                short = [{**source, "text": source["text"][:700]} for source in sources]
                message = Message(
                    conversation_id=chat_id, role="assistant", content=reply, sources=short, status=status
                )
                own.add(message)
                own.commit()
                return message.id

        try:
            yield _event("start", conversation_id=chat_id, title=title, message_id=question_id, learned=learned,
                         profile=profile)  # fmt: skip
            calculation = assistant.calculate(question)
            if data.look_up and not fixed_reply:
                found = await search_wikipedia(question)
                sources = sources + found
                if not found:
                    yield _event("notice", message="Nothing came back from Wikipedia, so this answer does not use it.")
            if sources:
                yield _event("sources", sources=[{**source, "text": source["text"][:700]} for source in sources])

            if fixed_reply:
                reply = fixed_reply
                yield _event("delta", text=reply)
            elif not config.ready and has_image:
                reply = "I need an AI service to read photos, and none is connected yet."
                yield _event("delta", text=reply)
            elif not config.ready:
                reply = (
                    f"**{calculation}**"
                    if calculation
                    else assistant.basic_reply(user, question, sources, memories, now, data.look_up)
                )
                yield _event("delta", text=reply)
            else:
                history[-1]["content"] = assistant.with_material(question, sources, calculation)
                system = assistant.build_system(user, data.mode, memories, now)
                async for piece in ai.stream(config, system, history):
                    reply += piece
                    yield _event("delta", text=piece)
                if not reply.strip():
                    raise ai.AIError("The AI service returned an empty answer. Please try again.")
            status = "done"
            saved = True
            yield _event("done", message_id=save())
        except ai.AIError as error:
            status, saved = "error", True
            yield _event("error", message=str(error), message_id=save())
        except Exception:
            log.exception("Chat failed")
            status, saved = "error", True
            yield _event("error", message="Something went wrong. Please try again.", message_id=save())
        finally:
            # Reached without saving only when the student stops the answer or closes the page.
            if not saved:
                save()

    return StreamingResponse(
        answer(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )
