#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
База знаний: извлечение текста из PDF/DOCX/XLSX/текстовых файлов,
нарезка на фрагменты, эмбеддинги, хранение в SQLite и гибридный поиск.
"""

import hashlib
import html
import io
import math
import re
import sqlite3
import threading
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from ai import AIError
from config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    DB_PATH,
    MAX_CONTEXT_CHUNKS_PER_DOC,
    MAX_TEXT_CHARS,
    MAX_ZIP_FILES,
    MAX_ZIP_TOTAL_BYTES,
    LEXICAL_WEIGHT,
    RETRIEVAL_TOP_K,
    SEMANTIC_WEIGHT,
    SUPPORTED_EXTS,
)

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def display_dt(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return iso


def display_date(iso: str | None) -> str:
    if not iso:
        return "—"
    try:
        return datetime.fromisoformat(iso).strftime("%d.%m.%Y")
    except ValueError:
        return iso


def clean_text(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    text = text.replace("\u200b", "").replace("\ufeff", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_title(filename: str) -> str:
    name = Path(filename).name
    stem = Path(name).stem
    guard = 0
    while Path(stem).suffix.lower() in SUPPORTED_EXTS and guard < 5:
        stem = Path(stem).stem
        guard += 1
    stem = stem.replace("_", " ")
    stem = re.sub(r"\s+", " ", stem).strip(" ._-")
    return stem or name


# ---------------------------------------------------------------------------
# Извлечение текста
# ---------------------------------------------------------------------------
def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml = zf.read("word/document.xml")
    root = ET.fromstring(xml)
    lines = []
    for p in root.iter(f"{{{W_NS}}}p"):
        buf = []
        for node in p.iter():
            tag = node.tag
            if tag == f"{{{W_NS}}}t" and node.text:
                buf.append(node.text)
            elif tag == f"{{{W_NS}}}tab":
                buf.append("\t")
            elif tag in (f"{{{W_NS}}}br", f"{{{W_NS}}}cr"):
                buf.append("\n")
        line = "".join(buf).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _xlsx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.iter(f"{{{S_NS}}}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{S_NS}}}t")))

        sheet_titles = {}
        rel_targets = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rroot = ET.fromstring(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rroot.iter(f"{{{REL_NS}}}Relationship"):
                rel_targets[rel.get("Id")] = rel.get("Target")
        if "xl/workbook.xml" in names:
            wroot = ET.fromstring(zf.read("xl/workbook.xml"))
            for sheet in wroot.iter(f"{{{S_NS}}}sheet"):
                rid = sheet.get(f"{{{R_NS}}}id")
                target = rel_targets.get(rid, "")
                if target:
                    target = target.lstrip("/")
                    if not target.startswith("xl/"):
                        target = "xl/" + target
                    sheet_titles[target] = sheet.get("name") or "Лист"

        parts = []
        for name in sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
            title = sheet_titles.get(name, Path(name).stem)
            try:
                root = ET.fromstring(zf.read(name))
            except ET.ParseError:
                continue
            rows = []
            for row in root.iter(f"{{{S_NS}}}row"):
                cells = []
                for cell in row.iter(f"{{{S_NS}}}c"):
                    ctype = cell.get("t")
                    value = ""
                    if ctype == "s":
                        v = cell.find(f"{{{S_NS}}}v")
                        if v is not None and v.text and v.text.isdigit():
                            idx = int(v.text)
                            if 0 <= idx < len(shared):
                                value = shared[idx]
                    elif ctype == "inlineStr":
                        value = "".join(t.text or "" for t in cell.iter(f"{{{S_NS}}}t"))
                    else:
                        v = cell.find(f"{{{S_NS}}}v")
                        value = v.text if v is not None and v.text else ""
                    if value.strip():
                        cells.append(value.strip())
                if cells:
                    rows.append(" | ".join(cells))
            if rows:
                parts.append(f"[Лист: {title}]\n" + "\n".join(rows))
        return "\n\n".join(parts)


def _html_text(data: bytes) -> str:
    raw = data.decode("utf-8", errors="ignore")
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        return soup.get_text("\n")
    except Exception:
        text = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
        return html.unescape(re.sub(r"<[^>]+>", " ", text))


def extract_segments(filename: str, data: bytes) -> tuple[list[tuple[str, str]], int]:
    """Возвращает [(location, text)] и число страниц (0, если неизвестно)."""
    ext = Path(filename).suffix.lower()

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = len(reader.pages)
        segments = []
        for i, page in enumerate(reader.pages, start=1):
            try:
                text = clean_text(page.extract_text() or "")
            except Exception:
                text = ""
            if len(text) >= 10:
                segments.append((f"стр. {i}", text))
        if not segments:
            raise ValueError("в PDF нет текстового слоя (возможно, это скан)")
        return segments, pages

    if ext == ".docx":
        text = clean_text(_docx_text(data))
        return ([("", text)] if text else []), 0

    if ext == ".xlsx":
        text = clean_text(_xlsx_text(data))
        return ([("", text)] if text else []), 0

    if ext in (".html", ".htm"):
        text = clean_text(_html_text(data))
        return ([("", text)] if text else []), 0

    # txt / md / csv / xml / json
    for enc in ("utf-8-sig", "utf-8", "cp1251", "koi8-r"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", errors="ignore")
    text = clean_text(text)
    return ([("", text)] if text else []), 0


def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    text = clean_text(text)
    if not text:
        return []
    if len(text) <= size:
        return [text]

    chunks = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + size, n)
        if end < n:
            window_start = max(start + size // 2, end - 400)
            candidates = [
                text.rfind("\n\n", window_start, end),
                text.rfind("\n", window_start, end),
                text.rfind(". ", window_start, end),
                text.rfind("; ", window_start, end),
            ]
            cut = max(candidates)
            if cut > start + size // 2:
                end = cut + 1
        chunk = text[start:end].strip()
        if len(chunk) >= 20:
            chunks.append(chunk)
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


# ---------------------------------------------------------------------------
# Токенизация и лексический поиск
# ---------------------------------------------------------------------------
_RU_SUFFIXES = (
    "иями", "ями", "ами", "ыми", "ими", "ого", "его", "ому", "ему", "ыми",
    "ей", "ой", "ый", "ий", "ая", "ое", "ые", "их", "ых", "ую", "юю", "ем",
    "ом", "ам", "ям", "ах", "ях", "ов", "ев", "ию", "ия", "ью", "ии", "ей",
    "а", "я", "ы", "и", "у", "ю", "е", "о", "ь",
)


def _stem(word: str) -> str:
    if len(word) <= 5:
        return word
    for suffix in _RU_SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


_STOPWORDS = {
    "и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "как", "а", "то",
    "все", "она", "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за",
    "бы", "по", "только", "ее", "мне", "было", "вот", "от", "меня", "еще",
    "нет", "о", "об", "из", "ему", "теперь", "когда", "даже", "ну", "вдруг",
    "ли", "если", "уже", "или", "ни", "быть", "был", "него", "до", "вас",
    "нибудь", "опять", "уж", "вам", "ведь", "там", "потом", "себя", "ничего",
    "ей", "может", "они", "тут", "где", "есть", "надо", "ней", "для", "мы",
    "тебя", "их", "чем", "была", "сам", "чтоб", "без", "будто", "чего", "раз",
    "тоже", "себе", "под", "будет", "ж", "тогда", "кто", "этот", "того",
    "потому", "этого", "какой", "совсем", "ним", "здесь", "этом", "один",
    "почти", "мой", "тем", "чтобы", "нее", "были", "куда", "зачем", "всех",
    "никогда", "можно", "при", "наконец", "два", "другой", "хоть", "после",
    "над", "больше", "тот", "через", "эти", "нас", "про", "всего", "них",
    "какая", "много", "разве", "три", "эту", "моя", "впрочем", "хорошо",
    "свою", "этой", "перед", "иногда", "лучше", "чуть", "том", "нельзя",
    "такой", "им", "более", "всегда", "конечно", "всю", "между", "это",
    "какие", "каким", "каких", "какую", "каков", "который", "которая",
    "которые", "которых", "которым", "пожалуйста", "расскажи", "скажи",
    "подскажи", "нужно", "нужен", "нужна", "нужны", "должен", "должна",
    "должно", "должны", "является", "касается", "отношении", "течение",
    "соответствии", "the", "and", "for", "with", "from", "this", "that",
    "are", "was", "were", "can", "how", "what", "why", "when", "where",
}


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[а-яёa-z0-9]{2,}", (text or "").lower())
    return [_stem(w) for w in words if w not in _STOPWORDS]


# ---------------------------------------------------------------------------
# База знаний
# ---------------------------------------------------------------------------
class KnowledgeBase:
    def __init__(self, ai, db_path: Path = DB_PATH):
        self.ai = ai
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()
        self._cache_lock = threading.RLock()
        self._cache_version = None
        self._index = None

    # ------------------------------------------------------------- schema
    def _init_schema(self):
        with self._lock:
            self.conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_key TEXT NOT NULL UNIQUE,
                    rel_path TEXT,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size INTEGER NOT NULL,
                    pages INTEGER DEFAULT 0,
                    chars INTEGER DEFAULT 0,
                    chunk_count INTEGER DEFAULT 0,
                    source TEXT DEFAULT 'upload',
                    added_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    location TEXT DEFAULT '',
                    text TEXT NOT NULL,
                    embedding BLOB
                );
                CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )
            self.conn.commit()

    def _get_meta(self, key: str, default=None):
        with self._lock:
            row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def _set_meta(self, key: str, value: str):
        with self._lock:
            self.conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.conn.commit()

    def _touch(self):
        self._set_meta("kb_updated_at", now_iso())
        version = int(self._get_meta("kb_version", "0") or 0) + 1
        self._set_meta("kb_version", str(version))

    # -------------------------------------------------------------- status
    def status(self) -> dict:
        with self._lock:
            docs = self.conn.execute("SELECT COUNT(*) AS c FROM documents").fetchone()["c"]
            chunks = self.conn.execute("SELECT COUNT(*) AS c FROM chunks").fetchone()["c"]
            cats = self.conn.execute(
                "SELECT COUNT(DISTINCT category) AS c FROM documents"
            ).fetchone()["c"]
            last = self.conn.execute("SELECT MAX(updated_at) AS m FROM documents").fetchone()["m"]
        updated = self._get_meta("kb_updated_at") or last
        return {
            "documents": docs,
            "chunks": chunks,
            "categories": cats,
            "updated_at": updated,
            "updated_display": display_dt(updated),
        }

    def is_empty(self) -> bool:
        return self.status()["documents"] == 0

    def list_documents(self) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT title, category, filename, chunk_count, added_at, updated_at "
                "FROM documents ORDER BY added_at DESC, category, title"
            ).fetchall()
        return [dict(r) for r in rows]

    def latest_documents(self, limit: int = 5) -> list[dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT title, category, updated_at FROM documents "
                "ORDER BY updated_at DESC, id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------- ingest
    def ingest_file(
        self,
        filename: str,
        data: bytes,
        rel_path: str | None = None,
        category: str | None = None,
        source: str = "upload",
    ) -> dict:
        results = self._ingest_files(
            [(filename, data, rel_path, category, source)]
        )
        if any(r["status"] in ("added", "updated") for r in results):
            self._touch()
        return results[0]

    def ingest_zip(self, data: bytes, source: str = "upload") -> list[dict]:
        if len(data) > 400 * 1024 * 1024:
            raise ValueError("архив слишком большой")
        entries = []
        total = 0
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > MAX_ZIP_FILES:
                raise ValueError(f"в архиве больше {MAX_ZIP_FILES} файлов")
            for info in infos:
                name = info.filename.replace("\\", "/")
                if name.startswith("__MACOSX/") or "/." in name or name.startswith("."):
                    continue
                ext = Path(name).suffix.lower()
                if ext not in SUPPORTED_EXTS:
                    continue
                total += info.file_size
                if total > MAX_ZIP_TOTAL_BYTES:
                    raise ValueError("распакованный архив превышает допустимый размер")
                entries.append((Path(name).name, zf.read(info), name, None, source))

        if not entries:
            raise ValueError("в архиве нет поддерживаемых документов")

        results = self._ingest_files(entries)
        if any(r["status"] in ("added", "updated") for r in results):
            self._touch()
        return results

    def _ingest_files(self, entries: list[tuple]) -> list[dict]:
        prepared = []
        for filename, data, rel_path, category, source in entries:
            item = self._prepare_document(filename, data, rel_path, category, source)
            prepared.append(item)

        # Эмбеддинги считаем одним пакетом по всем документам — так меньше
        # запросов к API при загрузке архива с десятками файлов.
        ok_items = [item for item in prepared if not item.get("skip")]
        all_texts = []
        slices = []
        for item in ok_items:
            start = len(all_texts)
            all_texts.extend(
                self._embedding_text(item["title"], item["category"], c["text"])
                for c in item["chunks"]
            )
            slices.append((start, len(all_texts)))

        all_vectors = None
        try:
            all_vectors = self.ai.embed_texts(all_texts)
        except AIError as exc:
            print(f"⚠️ Эмбеддинги недоступны ({exc}); документы будут доступны через лексический поиск")

        if all_vectors:
            for item, (start, end) in zip(ok_items, slices):
                for idx, chunk in enumerate(item["chunks"]):
                    vec = np.asarray(all_vectors[start + idx], dtype=np.float32)
                    norm = float(np.linalg.norm(vec))
                    if norm > 0:
                        vec = vec / norm
                    chunk["embedding"] = vec.tobytes()
        else:
            for item in ok_items:
                for chunk in item["chunks"]:
                    chunk["embedding"] = None

        results = []
        with self._lock:
            try:
                for item in prepared:
                    if item.get("skip"):
                        results.append(
                            {
                                "title": item["title"],
                                "category": item["category"],
                                "status": "skipped",
                                "reason": item["skip"],
                                "chunks": 0,
                            }
                        )
                        continue
                    result = self._store_document(item)
                    results.append(result)
                    mark = "✅" if result["status"] in ("added", "updated") else "⏭"
                    print(f"   {mark} {item['category']} / {item['title']} — "
                          f"{result['chunks']} фрагм.")
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

        self.invalidate_cache()
        return results

    def _prepare_document(self, filename, data, rel_path, category, source) -> dict:
        filename = Path(filename).name
        ext = Path(filename).suffix.lower()
        title = clean_title(filename)

        if ext not in SUPPORTED_EXTS:
            return {"title": title, "category": category or "—", "skip": f"формат {ext or 'без расширения'} не поддерживается", "chunks": []}

        if not data:
            return {"title": title, "category": category or "—", "skip": "пустой файл", "chunks": []}

        if category is None:
            if rel_path and "/" in rel_path:
                category = rel_path.split("/", 1)[0]
            elif rel_path:
                category = "Архив"
            else:
                category = "Загруженные документы"

        rel_path = rel_path or f"upload/{filename}"
        doc_key = rel_path
        try:
            segments, pages = extract_segments(filename, data)
        except Exception as exc:
            return {"title": title, "category": category, "skip": f"не удалось прочитать: {exc}", "chunks": []}

        all_chunks = []
        total_chars = 0
        for location, text in segments:
            total_chars += len(text)
            if total_chars > MAX_TEXT_CHARS:
                break
            for part in chunk_text(text):
                all_chunks.append({"text": part, "location": location})

        if not all_chunks:
            return {"title": title, "category": category, "skip": "не удалось извлечь текст", "chunks": []}

        return {
            "doc_key": doc_key,
            "rel_path": rel_path,
            "title": title,
            "category": category,
            "filename": filename,
            "ext": ext,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "pages": pages,
            "chars": total_chars,
            "chunks": all_chunks,
            "source": source,
            "skip": None,
        }

    def _store_document(self, item: dict) -> dict:
        now = now_iso()
        row = self.conn.execute(
            "SELECT id, added_at FROM documents WHERE doc_key=?", (item["doc_key"],)
        ).fetchone()
        if not row and item["category"] == "Загруженные документы":
            row = self.conn.execute(
                "SELECT id, added_at FROM documents WHERE category=? AND filename=?",
                (item["category"], item["filename"]),
            ).fetchone()

        if row:
            doc_id = row["id"]
            self.conn.execute(
                "UPDATE documents SET doc_key=?, rel_path=?, title=?, category=?, filename=?, "
                "ext=?, sha256=?, size=?, pages=?, chars=?, chunk_count=?, source=?, updated_at=? "
                "WHERE id=?",
                (
                    item["doc_key"], item["rel_path"], item["title"], item["category"],
                    item["filename"], item["ext"], item["sha256"], item["size"],
                    item["pages"], item["chars"], len(item["chunks"]), item["source"],
                    now, doc_id,
                ),
            )
            self.conn.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
            status = "updated"
        else:
            cur = self.conn.execute(
                "INSERT INTO documents(doc_key, rel_path, title, category, filename, ext, "
                "sha256, size, pages, chars, chunk_count, source, added_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    item["doc_key"], item["rel_path"], item["title"], item["category"],
                    item["filename"], item["ext"], item["sha256"], item["size"],
                    item["pages"], item["chars"], len(item["chunks"]), item["source"],
                    now, now,
                ),
            )
            doc_id = cur.lastrowid
            status = "added"

        self.conn.executemany(
            "INSERT INTO chunks(doc_id, chunk_index, location, text, embedding) VALUES(?,?,?,?,?)",
            [
                (doc_id, i, chunk.get("location", ""), chunk["text"], chunk.get("embedding"))
                for i, chunk in enumerate(item["chunks"])
            ],
        )
        return {
            "title": item["title"],
            "category": item["category"],
            "status": status,
            "reason": "",
            "chunks": len(item["chunks"]),
        }

    def reindex_embeddings(self, batch_note=None) -> int:
        """Пересчитывает эмбеддинги для всех фрагментов (после смены модели)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, doc_id, text FROM chunks ORDER BY doc_id, chunk_index"
            ).fetchall()
            doc_titles = {
                r["id"]: (r["title"], r["category"])
                for r in self.conn.execute("SELECT id, title, category FROM documents")
            }
        updated = 0
        for i in range(0, len(rows), 48):
            batch = rows[i : i + 48]
            texts = [
                self._embedding_text(
                    doc_titles.get(r["doc_id"], ("", ""))[0],
                    doc_titles.get(r["doc_id"], ("", ""))[1],
                    r["text"],
                )
                for r in batch
            ]
            vectors = self.ai.embed_texts(texts)
            with self._lock:
                for row, vector in zip(batch, vectors):
                    vec = np.asarray(vector, dtype=np.float32)
                    norm = float(np.linalg.norm(vec))
                    if norm > 0:
                        vec = vec / norm
                    self.conn.execute(
                        "UPDATE chunks SET embedding=? WHERE id=?",
                        (vec.tobytes(), row["id"]),
                    )
                self.conn.commit()
            updated += len(batch)
            if batch_note:
                batch_note(updated, len(rows))
        self.invalidate_cache()
        self._touch()
        return updated

    @staticmethod
    def _embedding_text(title: str, category: str, text: str) -> str:
        return f"{title}\n{category}\n{text}"[:6000]

    # ------------------------------------------------------------- search
    def _version(self) -> str:
        return self._get_meta("kb_version", "0") or "0"

    def invalidate_cache(self):
        with self._cache_lock:
            self._cache_version = None
            self._index = None

    def _load_index(self):
        version = self._version()
        with self._cache_lock:
            if self._index is not None and self._cache_version == version:
                return self._index

            with self._lock:
                rows = self.conn.execute(
                    "SELECT c.id, c.doc_id, c.chunk_index, c.location, c.text, c.embedding, "
                    "d.title, d.category FROM chunks c JOIN documents d ON d.id=c.doc_id "
                    "ORDER BY c.id"
                ).fetchall()

            vectors, vector_positions = [], []
            metas = []
            token_lists = []
            for i, row in enumerate(rows):
                metas.append(
                    {
                        "chunk_id": row["id"],
                        "doc_id": row["doc_id"],
                        "title": row["title"],
                        "category": row["category"],
                        "location": row["location"] or "",
                        "text": row["text"],
                    }
                )
                token_lists.append(tokenize(row["text"] + " " + row["title"]))
                if row["embedding"]:
                    vectors.append(np.frombuffer(row["embedding"], dtype=np.float32))
                    vector_positions.append(i)

            matrix = np.vstack(vectors) if vectors else None
            if matrix is not None and len({v.shape[0] for v in vectors}) > 1:
                print("⚠️ В базе смешаны эмбеддинги разной размерности; "
                      "используется лексический поиск. Выполните reindex.")
                matrix = None

            df = {}
            for tokens in token_lists:
                for term in set(tokens):
                    df[term] = df.get(term, 0) + 1
            avgdl = (sum(len(t) for t in token_lists) / len(token_lists)) if token_lists else 0

            self._index = {
                "metas": metas,
                "tokens": token_lists,
                "matrix": matrix,
                "vector_positions": vector_positions,
                "df": df,
                "avgdl": avgdl,
                "n": len(metas),
            }
            self._cache_version = version
            return self._index

    def _lexical_scores(self, query_tokens: list) -> np.ndarray:
        index = self._load_index()
        n = index["n"]
        scores = np.zeros(n, dtype=np.float32)
        if not query_tokens or n == 0:
            return scores
        df = index["df"]
        tokens = index["tokens"]
        avgdl = index["avgdl"] or 1.0
        k1, b = 1.5, 0.75
        q_terms = set(query_tokens)
        idf = {
            term: math.log(1 + (n - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
            for term in q_terms
        }
        for i, doc_tokens in enumerate(tokens):
            if not doc_tokens:
                continue
            dl = len(doc_tokens)
            tf = {}
            for t in doc_tokens:
                if t in q_terms:
                    tf[t] = tf.get(t, 0) + 1
            if not tf:
                continue
            score = 0.0
            for term, freq in tf.items():
                denom = freq + k1 * (1 - b + b * dl / avgdl)
                score += idf[term] * freq * (k1 + 1) / denom
            scores[i] = score
        return scores

    def search(self, query: str, top_k: int = RETRIEVAL_TOP_K) -> list[dict]:
        if not query.strip():
            return []
        index = self._load_index()
        if index["n"] == 0:
            return []

        q_tokens = tokenize(query)
        lex = self._lexical_scores(q_tokens)
        lex_max = float(lex.max()) if len(lex) else 0.0
        if lex_max > 0:
            lex_norm = lex / lex_max
        else:
            lex_norm = np.zeros_like(lex)

        sem = None
        if index["matrix"] is not None:
            try:
                q_vec = np.asarray(
                    self.ai.embed_texts([query], input_type="query")[0],
                    dtype=np.float32,
                )
                norm = float(np.linalg.norm(q_vec))
                if norm > 0:
                    q_vec /= norm
                sem = np.full(index["n"], -1.0, dtype=np.float32)
                sims = index["matrix"] @ q_vec
                for pos, sim in zip(index["vector_positions"], sims):
                    sem[pos] = sim
            except Exception as exc:
                print(f"⚠️ Ошибка эмбеддинга запроса: {exc}")
                sem = None

        title_tokens = [set(tokenize(m["title"])) for m in index["metas"]]
        if sem is not None:
            final = SEMANTIC_WEIGHT * np.maximum(sem, 0) + LEXICAL_WEIGHT * lex_norm
            for i, ttokens in enumerate(title_tokens):
                if ttokens and set(q_tokens) & ttokens:
                    final[i] += 0.04
            threshold = 0.12
        else:
            final = lex_norm
            threshold = 0.01

        order = np.argsort(final)[::-1]
        selected = []
        per_doc = {}
        for idx in order:
            score = float(final[idx])
            if score < threshold:
                break
            meta = index["metas"][int(idx)]
            if per_doc.get(meta["doc_id"], 0) >= MAX_CONTEXT_CHUNKS_PER_DOC:
                continue
            item = dict(meta)
            item["score"] = round(score, 4)
            selected.append(item)
            per_doc[meta["doc_id"]] = per_doc.get(meta["doc_id"], 0) + 1
            if len(selected) >= top_k:
                break
        return selected


# ---------------------------------------------------------------------------
# Загрузка из файловой системы (CLI)
# ---------------------------------------------------------------------------
def ingest_path(kb: KnowledgeBase, path: str | Path, source: str = "cli") -> list[dict]:
    path = Path(path)
    results = []
    if path.is_dir():
        for file in sorted(path.rglob("*")):
            if not file.is_file() or file.suffix.lower() not in SUPPORTED_EXTS:
                continue
            rel = file.relative_to(path).as_posix()
            results.append(
                kb.ingest_file(file.name, file.read_bytes(), rel_path=rel, source=source)
            )
        return results

    if path.suffix.lower() == ".zip":
        return kb.ingest_zip(path.read_bytes(), source=source)

    if path.suffix.lower() in SUPPORTED_EXTS:
        return [kb.ingest_file(path.name, path.read_bytes(), source=source)]

    raise ValueError(f"Неподдерживаемый файл: {path}")
