import io
import json
from datetime import date, timedelta

import fake_ai
import pytest
from conftest import PASSWORD
from docx import Document as Word
from fastapi.testclient import TestClient

from app import accuracy, ai, assistant, knowledge, security
from app.db import SessionLocal, Setting
from app.main import app


def ask(client, message="", **extra):
    response = client.post("/api/chat", json={"message": message, **extra})
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.split("\n\n") if line]


def text_of(events):
    return "".join(event["text"] for event in events if event["type"] == "delta")


def upload(client, name, data):
    return client.post("/api/documents", files={"file": (name, data)})


NOTES = (
    "Photosynthesis happens in the chloroplast. " * 30
    + "\n\nThe mitochondrion releases energy in respiration.\n\n"
    + "Osmosis moves water across a membrane. " * 40
)


# ------------------------------------------------------------------ accounts


def test_first_user_is_admin_and_later_ones_are_not(admin, student):
    assert admin.get("/api/me").json()["is_admin"] is True
    assert student.get("/api/me").json()["is_admin"] is False
    assert student.get("/api/admin/users").status_code == 403


def test_sign_in_and_out(admin):
    admin.post("/api/signout")
    assert admin.get("/api/me").status_code == 401
    assert admin.post("/api/signin", json={"email": "asha@example.com", "password": "nope"}).status_code == 401
    assert admin.post("/api/signin", json={"email": "ASHA@example.com", "password": PASSWORD}).status_code == 200
    assert admin.get("/api/me").status_code == 200


def test_duplicate_email_short_password_and_bad_email_are_refused(admin):
    client = TestClient(app)
    new = {"name": "B", "email": "asha@example.com", "password": PASSWORD}
    assert client.post("/api/signup", json=new).status_code == 409
    assert client.post("/api/signup", json={**new, "email": "b@example.com", "password": "short"}).status_code == 422
    assert client.post("/api/signup", json={**new, "email": "nonsense"}).status_code == 422


def test_password_guessing_is_slowed_down(admin):
    client = TestClient(app)
    guess = {"email": "asha@example.com", "password": "wrong"}
    codes = [client.post("/api/signin", json=guess).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_changes_from_other_websites_are_refused(admin):
    response = admin.post("/api/notes", json={"title": "x"}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert admin.post("/api/notes", json={"title": "x"}, headers={"Origin": "http://testserver"}).status_code == 201


def test_password_change_signs_out_other_devices(admin):
    other = TestClient(app)
    other.post("/api/signin", json={"email": "asha@example.com", "password": PASSWORD})
    assert admin.post("/api/me/password", json={"current": "bad", "new": "new-password-1"}).status_code == 400
    assert admin.post("/api/me/password", json={"current": PASSWORD, "new": "new-password-1"}).status_code == 204
    assert admin.get("/api/me").status_code == 200
    assert other.get("/api/me").status_code == 401


def test_profile_export_and_account_deletion(admin, student):
    profile = {
        "name": "Ravi K",
        "bot_name": "Abhi",
        "language": "Telugu",
        "level": "B.Tech",
        "timezone": "Asia/Kolkata",
    }
    assert student.put("/api/me", json=profile).json()["bot_name"] == "Abhi"
    assert student.put("/api/me", json={**profile, "timezone": "Mars/Base"}).status_code == 422
    ask(student, "What is 2 plus 2?")
    upload(student, "a.txt", NOTES.encode())
    exported = student.get("/api/me/export").json()
    assert exported["conversations"][0]["messages"][1]["content"] == "**2 + 2 = 4**"
    assert exported["documents"] == ["a.txt"]
    assert admin.post("/api/me/delete", json={"password": PASSWORD}).status_code == 400  # the only administrator
    assert student.post("/api/me/delete", json={"password": "bad"}).status_code == 400
    assert student.post("/api/me/delete", json={"password": PASSWORD}).status_code == 204
    assert admin.get("/api/admin/overview").json()["messages"] == 0


# ---------------------------------------------------------------------- chat


def test_chat_without_ai_is_honest_and_still_useful(student):
    assert text_of(ask(student, "What is 30 into 2?")) == "**30 * 2 = 60**"
    assert "none is connected" in text_of(ask(student, "Explain gravity"))
    assert text_of(ask(student, "what is my name?")) == "Your name is Ravi."


def test_streamed_answer_is_saved_with_history(student, with_ai):
    events = ask(student, "Explain photosynthesis")
    assert [events[0]["type"], events[-1]["type"]] == ["start", "done"]
    chat_id = events[0]["conversation_id"]
    ask(student, "And why?", conversation_id=chat_id, mode="guide")
    sent = fake_ai.requests[-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert "Guide the student" in sent[0]["content"]
    chat = student.get(f"/api/conversations/{chat_id}").json()
    assert [m["status"] for m in chat["messages"]] == ["done"] * 4
    assert chat["messages"][1]["content"] == text_of(events)


def test_answer_again_replaces_the_last_answer(student, with_ai):
    chat_id = ask(student, "Explain photosynthesis")[0]["conversation_id"]
    ask(student, conversation_id=chat_id, regenerate=True)
    assert len(student.get(f"/api/conversations/{chat_id}").json()["messages"]) == 2


def test_memory_is_learned_and_used(student, with_ai):
    events = ask(student, "Hi, I study computer science and my goal is to become an AI engineer")
    assert events[0]["learned"] == ["Studies computer science", "Goal: become an AI engineer"]
    assert "Goal: become an AI engineer" in fake_ai.requests[-1]["messages"][0]["content"]
    assert "Okay! From now on my name is Jarvis" in text_of(ask(student, "Your name is Jarvis"))
    assert student.get("/api/me").json()["bot_name"] == "Jarvis"
    memories = student.get("/api/memories").json()
    assert student.delete(f"/api/memories/{memories[0]['id']}").status_code == 204
    assert len(student.get("/api/memories").json()) == 1


def test_answers_use_the_right_document_passage(student, with_ai):
    document = upload(student, "bio.txt", NOTES.encode()).json()
    events = ask(student, "What does the mitochondrion do?", document_ids=[document["id"]])
    sources = next(event for event in events if event["type"] == "sources")["sources"]
    assert "releases energy" in sources[0]["text"]
    assert "releases energy" in fake_ai.requests[-1]["messages"][-1]["content"]
    # The student's question is stored without the added material.
    chat = student.get(f"/api/conversations/{events[0]['conversation_id']}").json()
    assert chat["messages"][0]["content"] == "What does the mitochondrion do?"


def test_failed_wikipedia_lookup_is_reported(student, with_ai, monkeypatch):
    async def nothing(_query):
        return []

    monkeypatch.setattr("app.routers.chat.search_wikipedia", nothing)
    events = ask(student, "gravity", look_up=True)
    assert "notice" in [event["type"] for event in events] and events[-1]["type"] == "done"


def test_wikipedia_lookup_is_cited(student, with_ai, monkeypatch):
    async def found(_query):
        return [
            {"kind": "web", "title": "Gravity", "url": "https://en.wikipedia.org/wiki/Gravity", "text": "Attraction."}
        ]

    monkeypatch.setattr("app.routers.chat.search_wikipedia", found)
    events = ask(student, "What is gravity?", look_up=True)
    assert events[1]["sources"][0]["title"] == "Gravity"
    assert "Attraction." in fake_ai.requests[-1]["messages"][-1]["content"]


def test_photo_questions(student, with_ai):
    photo = "data:image/png;base64,iVBORw0KGgo="
    events = ask(student, "", image=photo)
    chat = student.get(f"/api/conversations/{events[0]['conversation_id']}").json()
    assert chat["messages"][0]["image"] == photo
    assert fake_ai.requests[-1]["messages"][-1]["content"][0]["image_url"]["url"] == photo
    for bad in ("https://example.com/a.png", "data:text/html;base64,AAAA", "data:image/svg+xml;base64,AAAA"):
        assert student.post("/api/chat", json={"message": "x", "image": bad}).status_code == 422
    claude = ai._with_images([{"role": "user", "content": "x", "image": photo}], "anthropic")[0]["content"][0]
    assert claude["source"] == {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}


def test_photo_without_ai(student):
    assert "read photos" in text_of(ask(student, "2+2", image="data:image/png;base64,iVBORw0KGgo="))


def test_search_pin_rename_delete_and_feedback(student, with_ai):
    first = ask(student, "Explain photosynthesis")
    ask(student, "100% sure?")
    chat_id = first[0]["conversation_id"]
    assert len(student.get("/api/conversations?q=100%25").json()) == 1
    student.patch(f"/api/conversations/{chat_id}", json={"pinned": True, "title": "Plants"})
    assert student.get("/api/conversations").json()[0]["title"] == "Plants"
    assert student.post(f"/api/messages/{first[-1]['message_id']}/feedback", json={"value": 1}).status_code == 204
    assert student.delete(f"/api/conversations/{chat_id}").status_code == 204
    assert student.get(f"/api/conversations/{chat_id}").status_code == 404


def test_ai_failure_is_explained(student, admin, with_ai):
    with SessionLocal() as db:
        db.merge(Setting(key="ai_key", value=security.encrypt("wrong")))
        db.commit()
    events = ask(student, "Hello there friend, explain gravity")
    assert events[-1]["type"] == "error" and "API key" in events[-1]["message"]


def test_daily_limit(student, admin):
    admin.put("/api/admin/settings", json={"signup_open": False, "daily_limit": 2})
    ask(student, "2+2")
    ask(student, "2+3")
    assert student.post("/api/chat", json={"message": "2+4"}).status_code == 429
    response = TestClient(app).post("/api/signup", json={"name": "C", "email": "c@example.com", "password": PASSWORD})
    assert response.status_code == 403


# ------------------------------------------------------------ study material


def test_document_types(student):
    word = Word()
    word.add_paragraph("Ohm's law relates voltage and current.")
    buffer = io.BytesIO()
    word.save(buffer)
    assert upload(student, "law.docx", buffer.getvalue()).status_code == 201
    assert upload(student, "tel.txt", "కిరణజన్య సంయోగక్రియ ఆకులలో జరుగుతుంది".encode()).status_code == 201
    for name, data in [("x.exe", b"MZ"), ("x.pdf", b"not a pdf"), ("x.docx", b"PK"), ("empty.txt", b"  ")]:
        assert upload(student, name, data).status_code == 400, name
    assert upload(student, "big.txt", b"a" * (15 * 1024 * 1024 + 1)).status_code == 413


def test_pdf_pages_are_kept(student):
    # A minimal two-page PDF written by hand.
    parts = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R 4 0 R]/Count 2>>"]
    for content in (5, 6):
        parts.append(
            b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 300]/Contents %d 0 R/Resources<</Font<</F 7 0 R>>>>>>"
            % content
        )
    for words in (b"Inertia keeps things moving", b"Entropy never decreases"):
        stream = b"BT /F 12 Tf 20 200 Td (%s) Tj ET" % words
        parts.append(b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream))
    parts.append(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
    data, offsets = b"%PDF-1.4\n", []
    for number, part in enumerate(parts, 1):
        offsets.append(len(data))
        data += b"%d 0 obj%s endobj\n" % (number, part)
    start = len(data)
    data += b"xref\n0 8\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer<</Size 8/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start
    document = upload(student, "physics.pdf", data)
    assert document.json()["pages"] == 2, document.text
    events = ask(student, "entropy", document_ids=[document.json()["id"]])
    assert events[1]["sources"][0]["page"] == 2


def test_quiz_from_creation_to_mistakes(student, with_ai):
    fake_ai.behaviour["broken_json"] = 1  # the first answer is unusable, so the app must ask again
    quiz = student.post("/api/quizzes", json={"topic": "water", "count": 3}).json()
    assert quiz["count"] == 3 and len(fake_ai.requests) == 2
    shown = student.get(f"/api/quizzes/{quiz['id']}").json()
    assert "answer" not in shown["questions"][0]
    assert student.post(f"/api/quizzes/{quiz['id']}/attempts", json={"answers": [0]}).status_code == 400
    result = student.post(f"/api/quizzes/{quiz['id']}/attempts", json={"answers": [0, 1, None]}).json()
    assert (result["score"], result["total"]) == (1, 3)
    deck = student.post(f"/api/quizzes/{quiz['id']}/mistakes").json()
    assert deck["count"] == 2
    assert student.get("/api/dashboard").json()["quiz_average"] == 33


def test_unusable_ai_json_gives_a_clear_error(student, with_ai):
    fake_ai.behaviour["broken_json"] = 2
    response = student.post("/api/quizzes", json={"topic": "water"})
    assert response.status_code == 502 and "try again" in response.json()["detail"]


def test_flashcards_come_back_later(student, with_ai):
    deck = student.post("/api/decks/generate", json={"topic": "cells"}).json()
    assert (deck["count"], deck["due"]) == (2, 2)
    card = student.get(f"/api/decks/{deck['id']}").json()["cards"][0]
    due = [student.post(f"/api/cards/{card['id']}/review", json={"rating": "good"}).json()["due"] for _ in range(3)]
    gaps = [(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(due, due[1:], strict=False)]
    assert gaps == [5, 9]  # after 1, 6 and 15 days
    again = student.post(f"/api/cards/{card['id']}/review", json={"rating": "again"}).json()["due"]
    assert date.fromisoformat(again) == date.fromisoformat(due[0]) - timedelta(days=1)


def test_plan_stays_inside_the_dates_and_time(student, with_ai):
    end = date.today() + timedelta(days=5)
    plan = student.post(
        "/api/plans/generate", json={"goal": "Exam", "end_date": str(end), "minutes_per_day": 60}
    ).json()
    assert plan["tasks"][0]["minutes"] == 60
    assert plan["tasks"][1]["due"] == str(end)
    task = plan["tasks"][0]["id"]
    assert len(student.get("/api/dashboard").json()["tasks"]) == 1
    student.patch(f"/api/tasks/{task}", json={"done": True})
    assert student.get("/api/dashboard").json()["tasks"] == []
    far = str(date.today() + timedelta(days=400))
    assert student.post("/api/plans/generate", json={"goal": "Exam", "end_date": far}).status_code == 400


def test_notes(student, with_ai):
    note = student.post("/api/notes", json={"title": "A", "content": "x" * 300}).json()
    assert student.put(f"/api/notes/{note['id']}", json={"title": "B", "content": "y" * 300}).json()["title"] == "B"
    assert student.post(f"/api/notes/{note['id']}/summary").json()["summary"]
    assert student.delete(f"/api/notes/{note['id']}").status_code == 204


def test_generating_without_ai_or_subject_is_refused(student, admin):
    assert student.post("/api/quizzes", json={"topic": "x"}).status_code == 503


def test_students_cannot_reach_each_others_data(student, admin, with_ai):
    chat_id = ask(admin, "Private question")[0]["conversation_id"]
    message = admin.get(f"/api/conversations/{chat_id}").json()["messages"][1]["id"]
    document = upload(admin, "a.txt", NOTES.encode()).json()["id"]
    quiz = admin.post("/api/quizzes", json={"topic": "x"}).json()["id"]
    admin.post(f"/api/quizzes/{quiz}/attempts", json={"answers": [1, 1, 1]})
    deck = admin.post("/api/decks/generate", json={"topic": "x"}).json()["id"]
    card = admin.get(f"/api/decks/{deck}").json()["cards"][0]["id"]
    plan = admin.post("/api/plans", json={"title": "p"}).json()["id"]
    task = admin.post(f"/api/plans/{plan}/tasks", json={"title": "t", "due": "2030-01-01"}).json()["id"]
    note = admin.post("/api/notes", json={"title": "n"}).json()["id"]
    memory = admin.post("/api/memories", json={"text": "m"}).json()["id"]
    attempts = [
        ("GET", f"/conversations/{chat_id}", None), ("PATCH", f"/conversations/{chat_id}", {"title": "x"}),
        ("DELETE", f"/conversations/{chat_id}", None), ("POST", "/chat", {"message": "x", "conversation_id": chat_id}),
        ("POST", f"/messages/{message}/feedback", {"value": 1}), ("DELETE", f"/documents/{document}", None),
        ("POST", "/quizzes", {"document_id": document}), ("GET", f"/quizzes/{quiz}", None),
        ("POST", f"/quizzes/{quiz}/attempts", {"answers": [0, 0, 0]}), ("POST", f"/quizzes/{quiz}/mistakes", None),
        ("DELETE", f"/quizzes/{quiz}", None), ("GET", f"/decks/{deck}", None), ("DELETE", f"/decks/{deck}", None),
        ("POST", f"/decks/{deck}/cards", {"front": "a", "back": "b"}), ("DELETE", f"/cards/{card}", None),
        ("POST", f"/cards/{card}/review", {"rating": "good"}), ("DELETE", f"/plans/{plan}", None),
        ("POST", f"/plans/{plan}/tasks", {"title": "t", "due": "2030-01-01"}), ("PATCH", f"/tasks/{task}", {"done": True}),
        ("DELETE", f"/tasks/{task}", None), ("PUT", f"/notes/{note}", {"title": "x"}), ("DELETE", f"/notes/{note}", None),
        ("POST", f"/notes/{note}/summary", None), ("DELETE", f"/memories/{memory}", None),
    ]  # fmt: skip
    for method, path, body in attempts:
        assert student.request(method, f"/api{path}", json=body).status_code == 404, (method, path)
    # Another student's document is silently left out of a chat.
    events = ask(student, "chloroplast", document_ids=[document])
    assert not any(event["type"] == "sources" for event in events)
    assert student.get("/api/conversations?q=Private").json() == []


# ------------------------------------------------------------ administration


def test_ai_key_is_encrypted_and_never_shown(admin, with_ai, ai_url):
    assert "k-secret" not in admin.get("/api/admin/ai").text
    with SessionLocal() as db:
        assert "k-secret" not in db.get(Setting, "ai_key").value
    # The saved key is kept for the same service, but not sent to a different address.
    same = {"provider": "custom", "model": "fake-1", "base_url": ai_url}
    assert admin.put("/api/admin/ai", json=same).status_code == 200
    bad = admin.put("/api/admin/ai", json={**same, "api_key": "wrong"})
    assert bad.status_code == 502 and admin.get("/api/admin/ai").json()["ready"]
    assert admin.post("/api/admin/ai/models", json=same).json() == ["fake-1"]


def test_a_pasted_key_is_cleaned():
    key = "AIza" + "b-_4567890" * 3 + "abcde"
    for pasted in (key, f'"{key}"', f"my gemini key: {key}\nkeep it safe", f"\u201c{key}\u201d"):
        assert ai.clean_key("gemini", pasted) == key
    assert ai.clean_key("gemini", " AQ.Ab8-x_y.z ") == "AQ.Ab8-x_y.z"
    assert ai.clean_key("openai", " 'sk-1'\n") == "sk-1"


def test_saving_a_key_explains_problems(admin, ai_url, monkeypatch):
    settings = {"provider": "custom", "model": "fake-1", "base_url": ai_url}
    words = admin.put("/api/admin/ai", json={**settings, "api_key": "my key is \u201ck\u201d ok"})
    assert words.status_code == 400 and "only the key" in words.json()["detail"]
    refused = admin.put("/api/admin/ai", json={**settings, "api_key": "wrong"})
    assert refused.status_code == 502 and "bad key" in refused.json()["detail"]
    assert not admin.get("/api/admin/ai").json()["ready"]

    async def busy(*_args, **_options):
        raise ai.AIError("Busy.", 503, "overloaded")

    # A good key must not be lost because the service is busy at that moment.
    monkeypatch.setattr(ai, "complete", busy)
    saved = admin.put("/api/admin/ai", json={**settings, "api_key": "k-secret"})
    assert saved.status_code == 200 and "overloaded" in saved.json()["warning"]
    assert admin.get("/api/admin/ai").json()["ready"]


def test_a_busy_model_is_replaced_by_a_backup(admin, ai_url):
    main, *backups = models = [ai.PROVIDERS["gemini"].model, *ai.PROVIDERS["gemini"].backups]
    settings = {"provider": "gemini", "base_url": ai_url, "api_key": "k"}
    fake_ai.behaviour["busy"] = models[:2]
    saved = admin.put("/api/admin/ai", json=settings).json()
    assert saved["reply"] and models[2] in saved["warning"]
    # The busy models are left alone for a while, so the next student does not wait for them.
    fake_ai.requests.clear()
    assert ask(admin, "hello there")[-1]["type"] == "done"
    assert [request["model"] for request in fake_ai.requests] == [models[2]]
    # With every model busy, the key is still saved and the student is told what happened.
    fake_ai.behaviour["busy"] = models
    saved = admin.put("/api/admin/ai", json=settings).json()
    assert not saved["reply"] and "high demand" in saved["warning"]
    assert ask(admin, "hello again")[-1]["type"] == "error"


def test_a_silent_model_is_replaced_in_time(admin, ai_url, monkeypatch):
    main, backup, *_ = [ai.PROVIDERS["gemini"].model, *ai.PROVIDERS["gemini"].backups]
    admin.put("/api/admin/ai", json={"provider": "gemini", "base_url": ai_url, "api_key": "k"})
    fake_ai.requests.clear()
    fake_ai.behaviour["silent"] = [main]
    attempts = ai._attempts
    monkeypatch.setattr(ai, "_attempts", lambda config, _patience: attempts(config, 0.3))
    assert ask(admin, "hello there")[-1]["type"] == "done"
    assert [request["model"] for request in fake_ai.requests] == [main, backup]


def test_user_administration(admin, student):
    ravi = admin.get("/api/admin/users").json()[1]["id"]
    assert admin.patch("/api/admin/users/1", json={"is_admin": False}).status_code == 400
    password = admin.post(f"/api/admin/users/{ravi}/reset-password").json()["password"]
    assert student.get("/api/me").status_code == 401
    assert student.post("/api/signin", json={"email": "ravi@example.com", "password": password}).status_code == 200
    admin.patch(f"/api/admin/users/{ravi}", json={"is_active": False})
    assert student.get("/api/me").status_code == 401
    assert student.post("/api/signin", json={"email": "ravi@example.com", "password": password}).status_code == 403


def test_accuracy_check_counts_only_what_is_right(admin, student, with_ai, monkeypatch):
    replies = {"derivative": "It is 23.\nANSWER: **23**", "larger root": "ANSWER: 3", "integral": "no final line"}

    async def fake(_config, _system, prompt, **_options):
        for word, reply in replies.items():
            if word in prompt:
                return reply
        raise ai.AIError("down")

    async def no_wait(_seconds):
        return None

    monkeypatch.setattr("app.routers.admin.ai.complete", fake)
    monkeypatch.setattr("app.routers.admin.asyncio.sleep", no_wait)
    assert student.post("/api/admin/accuracy").status_code == 403
    lines = [json.loads(line) for line in admin.post("/api/admin/accuracy").text.splitlines()]
    result = lines[-1]["result"]
    assert (result["correct"], result["answered"], result["failed"]) == (1, 3, len(accuracy.QUESTIONS) - 3)
    assert admin.get("/api/admin/accuracy").json() == result


@pytest.mark.parametrize(
    ("reply", "accepted", "right"),
    [
        ("Steps\n**ANSWER: 23**", ["23"], True),
        ("ANSWER: $\\frac{1}{9}$", ["1/9"], True),
        ("ANSWER: 0.1111", ["1/9"], True),
        ("ANSWER: 96 m", ["96"], True),
        ("ANSWER: x = 0.5", ["0.5"], True),
        ("ANSWER: Rs. 55,000", ["55000"], True),
        ("ANSWER: +7", ["7"], True),
        ("ANSWER: -7", ["7"], False),
        ("ANSWER: $O(\\log n)$", ["o(log n)"], True),
        ("ANSWER: O(n log n)", ["o(log n)"], False),
        ("ANSWER: $sp^3$", ["sp3"], True),
        ("ANSWER: The Pacific Ocean.", ["the pacific ocean"], True),
        ("ANSWER: 75^\\circ", ["75"], True),
        ("ANSWER: Hydrogen gas (H₂)", ["hydrogen", "hydrogen gas"], True),
        ("ANSWER: not hydrogen", ["hydrogen"], False),
        ("It is 23", ["23"], False),
    ],
)
def test_marking(reply, accepted, right):
    assert accuracy.is_correct(accuracy.final_answer(reply), accepted) is right


# --------------------------------------------------------------- small parts


@pytest.mark.parametrize(
    ("text", "result"),
    [
        ("What is 30 into 2?", "30 * 2 = 60"),
        ("0.1 + 0.2", "0.1 + 0.2 = 0.3"),
        ("calculate 1,00,000 / 4", "100000 / 4 = 25000"),
        ("2^10", "2**10 = 1024"),
        ("5/0", None),
        ("9**9**9", None),
        ("I was born in 2005", None),
        ("2026-12-26", None),
        ("explain 2 + 2", None),
    ],
)
def test_calculator(text, result):
    assert assistant.calculate(text) == result


def test_memory_rules_do_not_misread_feelings():
    assert assistant.find_memories("I am tired and I'm bored") == []
    assert assistant.new_user_name("I am tired") == ""
    assert assistant.new_user_name("My name is Karthik, nice to meet you") == "Karthik"


def test_words_keep_telugu_whole():
    assert knowledge.words("కిరణజన్య సంయోగక్రియ") == ["కిరణజన్య", "సంయోగక్రియ"]


def test_page_and_health():
    client = TestClient(app)
    page = client.get("/")
    assert "StudBot" in page.text and "script-src 'self'" in page.headers["content-security-policy"]
    assert client.get("/static/js/main.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/api/health").json()["status"] == "ok"
