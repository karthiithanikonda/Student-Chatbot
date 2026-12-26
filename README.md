# StudBot: AI study assistant

[![Tests](https://github.com/karthiithanikonda/Student-Chatbot/actions/workflows/ci.yml/badge.svg)](https://github.com/karthiithanikonda/Student-Chatbot/actions)

A web app where students ask questions on any subject and practise what they learn. It has a web interface, a Python
backend, a database, user accounts and an administration page.

![Overview: answers from your documents, quizzes, flashcards and a study planner](docs/overview.svg)

## What it does

| Feature | Details |
|---|---|
| **AI chat** | Streamed answers with formulas, tables and code. Five ways to help: any subject, hints only, exam answers, coding, friendly chat |
| **Photo questions** | Take or paste a photo of a question. Needs an AI model that reads pictures |
| **Your documents** | Upload PDF, Word, text or code files. Answers cite the passage and page |
| **Look up** | Adds matching Wikipedia articles to the question, with links. Set `CONTACT` in `.env` first, because Wikipedia can refuse apps that do not say who runs them |
| **Memory** | Remembers what students say about themselves. They can see and delete every entry |
| **Quizzes** | Made from a topic, document, note or answer, with explanations. Mistakes become flashcards |
| **Flashcards** | Spaced repetition (SM-2): each card returns when it is due |
| **Study planner** | Spreads the work for an exam over the days that are left |
| **Notes** | Save answers, write notes, summarise them |
| **Voice** | Speak a question, listen to an answer (depends on the browser) |
| **Languages** | Answers in English, Telugu, Hindi and 12 more |
| **Admin** | AI service, users, password resets, daily limits, accuracy check |

Also: light and dark theme, phone layout, chat search, export of all personal data, account deletion.

## Start on Windows

1. Install [Python 3.11 or newer](https://www.python.org/downloads/) and tick **Add python.exe to PATH**.
2. Download this repository (**Code > Download ZIP**) and unpack it.
3. Double-click **start.bat**. The first start takes a few minutes. Your browser then opens http://127.0.0.1:8010.
4. Create an account. **The first account becomes the administrator.**

On Linux or macOS, run `./start.sh`.

## Connect the AI

Open **Admin > AI service**, choose a service, paste the key and press **Test and save**.

| Service | Key | Remarks |
|---|---|---|
| Google Gemini | [aistudio.google.com/apikey](https://aistudio.google.com/apikey) | Has a free tier with limits. When the chosen model is busy, other Gemini models answer instead. Google may use free-tier content to improve its products |
| OpenAI | [platform.openai.com](https://platform.openai.com/api-keys) | Paid |
| Claude | [platform.claude.com](https://platform.claude.com/settings/keys) | Paid |
| Ollama | None | Runs on your own computer; needs a good computer and a model download |
| Other | Depends | Any service that is compatible with the OpenAI API |

The key is stored encrypted in the database and is never sent to the browser. Without an AI service, StudBot can still
calculate, search documents and look things up on Wikipedia.

**Accuracy:** AI answers can be wrong. **Admin > Accuracy** asks the connected model 60 questions with known answers
from ten subjects and shows how many were correct. The result depends on the model and covers only those questions.

Measured on 26 December 2026 with a free Gemini key: 58 of 60 marked correct. Several Gemini models answered, because
the newest one was overloaded. In the two others the explanation was right, but the last line answered the practice
question that followed; the check now asks for no practice question.

## Database

StudBot uses SQLite by default, in `data/studbot.db`. To back up, stop StudBot and copy the `data` folder. It also
contains `secret.key`, which is needed to read the saved AI key.

For PostgreSQL, copy `.env.example` to `.env` and set `DATABASE_URL`. The tables are created at the first start. Existing
data is not moved from one database to the other.

## Put it on a server

`docker-compose.yml` starts StudBot with PostgreSQL:

```sh
echo "DB_PASSWORD=choose-a-long-password" > .env
docker compose up -d --build
```

Before you open it to the public:

- Create the first account (the administrator) yourself, before anyone else can reach the site.
- Put an HTTPS proxy such as Caddy or nginx in front and set `COOKIE_SECURE=1`. The proxy must pass on the `Host` header.
- Decide under **Admin > Access** whether anyone may sign up, and set the daily limit, because AI requests can cost money.
- Run one server process. Sign-in limits are kept in memory. Behind a proxy, set `FORWARDED_ALLOW_IPS` to its address so
  that the limits see each visitor's own address.
- There is no email sending: an administrator resets forgotten passwords.

## For developers

```
app/main.py          web application and security headers
app/ai.py            AI services
app/assistant.py     instructions for the AI, memory, calculator, replies without AI
app/knowledge.py     reading documents, passage search, Wikipedia
app/accuracy.py      questions and marking for the accuracy check
app/db.py            tables
app/routers/         API routes; the full list is at /api/docs
app/static/          web interface (plain JavaScript, no build step)
tests/               automatic tests with a stand-in AI service
legacy/              the original terminal chatbot this app grew from
```

```sh
pip install -r requirements-dev.txt
pytest
ruff check .
```

## Third-party software

The web interface includes marked, DOMPurify, highlight.js, KaTeX, Lucide icons and the fonts Bricolage Grotesque and
Figtree. Their licences are in `app/static/vendor/licenses`. The Python packages in `requirements.txt` are installed
separately and have their own licences.
