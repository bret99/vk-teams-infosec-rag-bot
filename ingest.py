#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Загрузка документов в базу знаний бота.

Примеры:
  python3 ingest.py /path/to/archive.zip
  python3 ingest.py /path/to/folder
  python3 ingest.py /path/to/document.pdf
  python3 ingest.py --reindex          # пересчитать эмбеддинги
  python3 ingest.py --status
"""

import argparse
from pathlib import Path

from ai import AIClient
from config import AI_CONFIG, DB_PATH
from kb import KnowledgeBase, ingest_path


def main():
    parser = argparse.ArgumentParser(description="Загрузка документов в базу знаний ИБ-бота")
    parser.add_argument("paths", nargs="*", help="файлы, папки или ZIP-архивы")
    parser.add_argument("--reindex", action="store_true", help="пересчитать эмбеддинги всех фрагментов")
    parser.add_argument("--status", action="store_true", help="показать состояние базы")
    args = parser.parse_args()

    ai = AIClient(AI_CONFIG)
    kb = KnowledgeBase(ai)
    st = kb.status()
    print(f"База знаний: {DB_PATH}")
    print(f"До загрузки: {st['documents']} документов, {st['chunks']} фрагментов, "
          f"обновлена {st['updated_display']}")

    if args.reindex:
        print("Пересчитываю эмбеддинги…")
        total = kb.reindex_embeddings(
            batch_note=lambda done, all_: print(f"  {done}/{all_}…", end="\r", flush=True)
        )
        print(f"\n✅ Обновлено эмбеддингов: {total}")
        return

    if args.status or not args.paths:
        print(f"📚 Документов: {st['documents']}")
        print(f"🧩 Фрагментов: {st['chunks']}")
        print(f"🗂 Категорий: {st['categories']}")
        print(f"🕓 Последнее обновление: {st['updated_display']}")
        return

    for raw in args.paths:
        path = Path(raw)
        if not path.exists():
            print(f"❌ Не найдено: {path}")
            continue
        print(f"\n📥 Загружаю: {path}")
        try:
            results = ingest_path(kb, path, source="cli")
        except Exception as exc:
            print(f"❌ Ошибка: {exc}")
            continue

        added = sum(1 for r in results if r["status"] == "added")
        updated = sum(1 for r in results if r["status"] == "updated")
        skipped = [r for r in results if r["status"] == "skipped"]
        print(f"✅ Добавлено: {added}, обновлено: {updated}, пропущено: {len(skipped)}")
        for r in skipped[:20]:
            print(f"   ⏭ {r['title']}: {r['reason']}")

    st = kb.status()
    print(f"\n📚 Итого: {st['documents']} документов, {st['chunks']} фрагментов")
    print(f"🕓 Последнее обновление: {st['updated_display']}")


if __name__ == "__main__":
    main()
