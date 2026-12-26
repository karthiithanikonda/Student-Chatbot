"""Reading uploaded documents, finding the right passages, and looking things up on Wikipedia."""

import io
import logging
import math
import re
import unicodedata
import zipfile
from collections import Counter

import httpx
from docx import Document as WordDocument
from pypdf import PdfReader
from sqlalchemy.orm import Session

from .config import CONTACT
from .db import Chunk, Document

log = logging.getLogger("studbot.knowledge")

TEXT_TYPES = {
    ".txt", ".md", ".csv", ".json", ".py", ".java", ".c", ".cpp", ".h", ".cs", ".js", ".ts", ".html", ".css", ".sql",
}  # fmt: skip
ALLOWED_TYPES = TEXT_TYPES | {".pdf", ".docx"}
MAX_PAGES = 600
MAX_CHARACTERS = 2_000_000
CHUNK_SIZE, CHUNK_OVERLAP = 1100, 150


class DocumentError(Exception):
    """The file cannot be used; the message is shown to the student."""


def read_document(name: str, data: bytes) -> list[tuple[int, str]]:
    """Return (page number, text) pairs. The page is 0 when the format has no pages."""
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix not in ALLOWED_TYPES:
        raise DocumentError("This file type is not supported. Use PDF, Word (.docx), text or code files.")
    try:
        if suffix == ".pdf":
            pages = _read_pdf(data)
        elif suffix == ".docx":
            pages = [(0, _read_docx(data))]
        else:
            pages = [(0, _decode(data))]
    except DocumentError:
        raise
    except Exception as error:
        log.info("Could not read %s: %r", suffix, error)
        raise DocumentError("This file could not be opened. It may be damaged or protected.") from error

    # PostgreSQL does not accept NUL characters in text.
    pages = [(number, text.replace("\x00", "").strip()) for number, text in pages]
    pages = [(number, text) for number, text in pages if text]
    if not pages:
        raise DocumentError("No readable text was found. Scanned pages and photos are not supported.")
    if sum(len(text) for _, text in pages) > MAX_CHARACTERS:
        raise DocumentError("This document is too long. Please split it into smaller files.")
    return pages


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _read_pdf(data: bytes) -> list[tuple[int, str]]:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError("This PDF is protected with a password. Remove the password and upload it again.")
    if len(reader.pages) > MAX_PAGES:
        raise DocumentError(f"This PDF has more than {MAX_PAGES} pages. Please split it.")
    return [(number, page.extract_text() or "") for number, page in enumerate(reader.pages, 1)]


def _read_docx(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > 200 * 1024 * 1024:
            raise DocumentError("This Word file is too large.")
    document = WordDocument(io.BytesIO(data))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        parts += [" | ".join(cell.text for cell in row.cells) for row in table.rows]
    return "\n".join(parts)


def split_text(text: str) -> list[str]:
    """Cut text into overlapping pieces, at a paragraph or sentence end where possible."""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    pieces, start = [], 0
    while start < len(text):
        end = min(start + CHUNK_SIZE, len(text))
        if end < len(text):
            window = text[start:end]
            cut = max(window.rfind("\n\n"), window.rfind(". "), window.rfind("\n"), window.rfind("। "))
            if cut > CHUNK_SIZE // 2:
                end = start + cut + 1
        pieces.append(text[start:end].strip())
        if end == len(text):
            break
        start = end - CHUNK_OVERLAP
    return [piece for piece in pieces if piece]


STOPWORDS = set(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "do",
        "does",
        "explain",
        "for",
        "from",
        "give",
        "has",
        "have",
        "how",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "please",
        "should",
        "tell",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "to",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "about",
        "document",
        "file",
        "notes",
    ]
)


def words(text: str) -> list[str]:
    """Lower-case words. Combining marks are kept, so Telugu and Hindi words stay whole."""
    kept = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in text.lower())
    found = [word for word in kept.split() if word not in STOPWORDS]
    return [word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word for word in found]


def _as_source(chunk: Chunk, name: str) -> dict:
    return {"kind": "document", "title": name, "page": chunk.page, "text": chunk.text, "document_id": chunk.document_id}


def search_documents(
    db: Session, user_id: int, document_ids: list[int], query: str, limit: int = 6, overview: bool = True
) -> list[dict]:
    """The passages that match best (BM25). With overview, fall back to passages spread over the text."""
    rows = (
        db.query(Chunk, Document.name)
        .join(Document)
        .filter(Document.user_id == user_id, Document.id.in_(document_ids or [0]))
        .order_by(Chunk.id)
        .all()
    )
    if not rows:
        return []
    query_words = set(words(query))
    counts = [Counter(words(chunk.text)) for chunk, _ in rows]
    average = sum(sum(count.values()) for count in counts) / len(counts) or 1
    frequency = {word: sum(word in count for count in counts) for word in query_words}

    scored = []
    for index, count in enumerate(counts):
        length = sum(count.values())
        score = 0.0
        for word in query_words:
            if hits := count[word]:
                rarity = math.log(1 + (len(rows) - frequency[word] + 0.5) / (frequency[word] + 0.5))
                score += rarity * hits * 2.5 / (hits + 1.5 * (0.25 + 0.75 * length / average))
        if score > 0:
            scored.append((score, index))
    best = sorted(index for _, index in sorted(scored, reverse=True)[:limit])
    wants_overview = re.search(r"\b(summar|overview|main points|key points|whole|entire)", query.lower())
    if overview and (not best or wants_overview):
        return spread(rows, max(limit, 10))
    return [_as_source(*rows[index]) for index in best]


def spread(rows, limit: int) -> list[dict]:
    step = max(1, len(rows) / limit)
    picked = sorted({int(i * step) for i in range(limit) if int(i * step) < len(rows)})
    return [_as_source(*rows[index]) for index in picked]


def document_text(db: Session, user_id: int, document_id: int, topic: str, limit: int = 14) -> str:
    """Material for a quiz or flashcards: the passages on a topic, or a spread over the document."""
    if topic:
        sources = search_documents(db, user_id, [document_id], topic, limit)
    else:
        rows = (
            db.query(Chunk, Document.name)
            .join(Document)
            .filter(Document.user_id == user_id, Document.id == document_id)
            .order_by(Chunk.id)
            .all()
        )
        sources = spread(rows, limit) if rows else []
    return "\n\n".join(source["text"] for source in sources)


async def search_wikipedia(query: str, limit: int = 3) -> list[dict]:
    """Short introductions of matching Wikipedia articles. Returns nothing when Wikipedia is not reachable."""
    params = {
        "action": "query", "format": "json", "formatversion": "2", "generator": "search",
        "gsrsearch": " ".join(words(query)[:20]) or query[:200], "gsrlimit": str(limit),
        "prop": "extracts|info", "exintro": "1", "explaintext": "1", "exchars": "1200", "exlimit": "max",
        "inprop": "url",
    }  # fmt: skip
    agent = f"StudBot/1.0 ({CONTACT or 'study assistant'}) httpx/{httpx.__version__}"
    try:
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": agent}) as client:
            response = await client.get("https://en.wikipedia.org/w/api.php", params=params)
            response.raise_for_status()
            pages = response.json().get("query", {}).get("pages", [])
    except (httpx.HTTPError, ValueError) as error:
        log.info("Wikipedia lookup failed: %r", error)
        return []
    return [
        {"kind": "web", "title": page["title"], "url": page["fullurl"], "text": page["extract"]}
        for page in sorted(pages, key=lambda page: page.get("index", 0))
        if page.get("extract")
    ]
