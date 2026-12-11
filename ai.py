#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Клиент OpenAI-совместимого API (RouterAI) для чата и эмбеддингов."""

import time

import requests

from config import (
    AI_CONFIG,
    AI_MAX_TOKENS,
    AI_TEMPERATURE,
    AI_TIMEOUT,
    EMBEDDING_BATCH,
    EMBEDDING_MODEL,
)


class AIError(RuntimeError):
    pass


class AIClient:
    def __init__(self, config=AI_CONFIG, embedding_model: str = EMBEDDING_MODEL):
        self.config = config
        self.embedding_model = embedding_model
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {config.api_key}",
                "Content-Type": "application/json",
            }
        )

    # ------------------------------------------------------------------ chat
    def chat(self, messages: list, max_tokens: int | None = None) -> str:
        """Возвращает текст ответа. У reasoning-моделей часть лимита уходит
        на рассуждение, поэтому при пустом content пробуем больший лимит."""
        base = max_tokens or AI_MAX_TOKENS
        last_error = None

        for attempt, budget in enumerate((base, base * 2, base * 3)):
            payload = {
                "model": self.config.model,
                "messages": messages,
                "temperature": AI_TEMPERATURE,
                "max_tokens": budget,
            }
            try:
                resp = self.session.post(
                    self.config.chat_url, json=payload, timeout=AI_TIMEOUT
                )
                if resp.status_code != 200:
                    last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if resp.status_code in (429, 500, 502, 503, 504):
                        time.sleep(2 + attempt * 3)
                        continue
                    raise AIError(last_error)

                data = resp.json()
                choice = (data.get("choices") or [{}])[0]
                message = choice.get("message") or {}
                content = (message.get("content") or "").strip()
                if content:
                    return content

                last_error = "модель вернула пустой ответ"
                # Если кончился лимит на рассуждении — повторяем с большим.
                if choice.get("finish_reason") == "length":
                    continue
                time.sleep(1)
            except requests.exceptions.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 + attempt * 2)

        raise AIError(f"Не удалось получить ответ ИИ: {last_error}")

    # ------------------------------------------------------------ embeddings
    def embed_texts(self, texts: list, input_type: str = "document") -> list:
        """Эмбеддинги для списка текстов (батчами, с повторами при 429/5xx)."""
        result = []
        for i in range(0, len(texts), EMBEDDING_BATCH):
            batch = texts[i : i + EMBEDDING_BATCH]
            result.extend(self._embed_batch(batch, input_type))
        return result

    def _embed_batch(self, batch: list, input_type: str = "document") -> list:
        last_error = None
        payload = {"model": self.embedding_model, "input": batch}
        if self.embedding_model.startswith("perplexity/"):
            payload["input_type"] = input_type
        for attempt in range(6):
            try:
                resp = self.session.post(
                    self.config.embeddings_url,
                    json=payload,
                    timeout=180,
                )
                if resp.status_code != 200:
                    last_error = f"HTTP {resp.status_code}: {resp.text[:300]}"
                    if resp.status_code in (429, 500, 502, 503, 504):
                        time.sleep(2 + attempt * 2)
                        continue
                    raise AIError(last_error)

                data = resp.json().get("data") or []
                vectors = [item.get("embedding") for item in data]
                if len(vectors) != len(batch) or any(v is None for v in vectors):
                    raise AIError("некорректный ответ сервиса эмбеддингов")
                return vectors
            except requests.exceptions.RequestException as exc:
                last_error = str(exc)
                time.sleep(2 + attempt * 2)

        raise AIError(f"Не удалось получить эмбеддинги: {last_error}")
