#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Конфигурация ИИ-бота VK Teams по внутренним документам ИБ ООО «РТ МИС».

Секреты не хранятся в коде:
  * токен VK Teams задаётся переменной окружения VK_TEAMS_TOKEN
    (значение по умолчанию — токен, выданный для этого бота);
  * ключ и адрес ИИ берутся из конфигурации OpenCode (opencode.json / opencode.jsonc)
    либо из переменных окружения INFOSEC_AI_KEY / INFOSEC_AI_URL / INFOSEC_AI_MODEL.
"""

import json
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("INFOSEC_DATA_DIR", BASE_DIR / "data"))
DB_PATH = Path(os.environ.get("INFOSEC_DB_PATH", DATA_DIR / "knowledge_base.sqlite3"))

DEPARTMENT = "Департамент информационной безопасности ООО «РТ МИС»"
DEPARTMENT_GENITIVE = "Департамента информационной безопасности ООО «РТ МИС»"
BOT_NAME = "ИИ-помощник по документам ИБ"

# --- VK Teams ---------------------------------------------------------------
# Токен бота выдаётся в VK Teams и передаётся только через окружение.
# Никогда не коммитьте реальный токен в репозиторий.
VK_TEAMS_TOKEN = os.environ.get("VK_TEAMS_TOKEN", "").strip()
VK_TEAMS_API_URL = os.environ.get(
    "VK_TEAMS_API_URL", "https://myteam.mail.ru/bot/v1"
).rstrip("/")

# Если список не пуст — загружать/обновлять базу могут только эти userId.
# Пример: INFOSEC_ADMIN_IDS=123456,789012
ADMIN_IDS = {
    x.strip()
    for x in os.environ.get("INFOSEC_ADMIN_IDS", "").split(",")
    if x.strip()
}

# --- Ограничения загрузки ----------------------------------------------------
MAX_UPLOAD_BYTES = int(os.environ.get("INFOSEC_MAX_UPLOAD_MB", "100")) * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = int(os.environ.get("INFOSEC_MAX_ZIP_MB", "400")) * 1024 * 1024
MAX_ZIP_FILES = int(os.environ.get("INFOSEC_MAX_ZIP_FILES", "500"))
MAX_TEXT_CHARS = int(os.environ.get("INFOSEC_MAX_TEXT_CHARS", "8000000"))

SUPPORTED_EXTS = {".pdf", ".docx", ".xlsx", ".txt", ".md", ".csv", ".html", ".htm", ".xml", ".json"}
ARCHIVE_EXTS = {".zip"}

# --- Поиск / RAG -------------------------------------------------------------
CHUNK_SIZE = 1200
CHUNK_OVERLAP = 200
RETRIEVAL_TOP_K = 12
MAX_CONTEXT_CHUNKS_PER_DOC = 4
SEMANTIC_WEIGHT = 0.7
LEXICAL_WEIGHT = 0.3
EMBEDDING_MODEL = os.environ.get(
    "INFOSEC_EMBEDDING_MODEL", "perplexity/pplx-embed-v2-context-0.6b"
)
EMBEDDING_BATCH = int(os.environ.get("INFOSEC_EMBEDDING_BATCH", "32"))

# Параметры генерации. Модель — reasoning-модель, поэтому лимит должен быть
# заметно больше длины ответа: часть токенов уходит в рассуждение.
AI_MAX_TOKENS = int(os.environ.get("INFOSEC_AI_MAX_TOKENS", "4096"))
AI_TEMPERATURE = float(os.environ.get("INFOSEC_AI_TEMPERATURE", "0.15"))
AI_TIMEOUT = int(os.environ.get("INFOSEC_AI_TIMEOUT", "180"))

VK_TEXT_CHUNK_SIZE = 3800


class AIConfig:
    def __init__(self, base_url: str, api_key: str, model: str):
        base_url = base_url.rstrip("/")
        if base_url.endswith("/chat/completions"):
            base_url = base_url[: -len("/chat/completions")]
        self.base_url = base_url
        self.api_key = api_key
        self.model = model

    @property
    def chat_url(self) -> str:
        return f"{self.base_url}/chat/completions"

    @property
    def embeddings_url(self) -> str:
        return f"{self.base_url}/embeddings"


def _strip_jsonc(text: str) -> str:
    """Убирает // и /* */ комментарии и висячие запятые из JSONC."""
    out = []
    i = 0
    n = len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    cleaned = "".join(out)
    cleaned = re.sub(r",(\s*[}\]])", r"\1", cleaned)
    return cleaned


def _find_opencode_config() -> Path | None:
    candidates = []
    env_path = os.environ.get("OPENCODE_CONFIG")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates += [
        Path.home() / ".config" / "opencode" / "opencode.jsonc",
        Path.home() / ".config" / "opencode" / "opencode.json",
        BASE_DIR / "opencode.jsonc",
        BASE_DIR / "opencode.json",
    ]
    for p in candidates:
        if p.is_file():
            return p
    return None


def load_ai_config() -> AIConfig:
    """Ключ ИИ: переменные окружения -> конфигурация OpenCode."""
    env_key = os.environ.get("INFOSEC_AI_KEY")
    env_url = os.environ.get("INFOSEC_AI_URL")
    env_model = os.environ.get("INFOSEC_AI_MODEL")
    if env_key and env_url:
        return AIConfig(env_url, env_key, env_model or "deepseek/deepseek-v4.1-flash-1017")

    cfg_path = _find_opencode_config()
    if not cfg_path:
        raise RuntimeError(
            "Не найден opencode.json/opencode.jsonc и не заданы INFOSEC_AI_KEY/INFOSEC_AI_URL"
        )

    raw = cfg_path.read_text(encoding="utf-8")
    data = json.loads(_strip_jsonc(raw))

    # Какая модель выбрана по умолчанию: "provider/model-id"
    default_model = data.get("model") or ""
    provider_id, _, model_id = default_model.partition("/")
    providers = data.get("providers") or {}

    chosen = None
    if provider_id in providers:
        chosen = (provider_id, providers[provider_id], model_id)
    else:
        for pid, pcfg in providers.items():
            settings = pcfg.get("settings") or {}
            if settings.get("apiKey") and settings.get("baseURL"):
                chosen = (pid, pcfg, None)
                break

    if not chosen:
        raise RuntimeError(f"В {cfg_path} не найден провайдер ИИ с apiKey/baseURL")

    pid, pcfg, mid = chosen
    settings = pcfg.get("settings") or {}
    base_url = env_url or settings.get("baseURL")
    api_key = env_key or settings.get("apiKey")
    if not base_url or not api_key:
        raise RuntimeError(f"В {cfg_path} у провайдера {pid} нет baseURL/apiKey")

    if not mid:
        models = list((pcfg.get("models") or {}).keys())
        mid = models[0] if models else "deepseek/deepseek-v4.1-flash-1017"

    return AIConfig(base_url, api_key, env_model or mid)


AI_CONFIG = load_ai_config()
