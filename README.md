# 🛡️ Infosec Knowledge Copilot for VK Teams

[![Python Version](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![RAG: Hybrid Search](https://img.shields.io/badge/RAG-embeddings%20%2B%20BM25-6f42c1.svg)](#-how-it-works)
[![VK Teams](https://img.shields.io/badge/VK%20Teams-Bot%20API-0077ff.svg)](https://myteam.mail.ru/)

**Infosec Knowledge Copilot** is an internal RAG assistant for **VK Teams**, built for the Information Security Department. It ingests the company's internal infosec policies and regulations (PDF, DOCX, XLSX, HTML and more), keeps a local vector index, and answers employee questions strictly from those documents — with a link to the source document and page.

The bot introduces itself on behalf of the department, reports how many documents are indexed and when the knowledge base was last updated, and lets authorised users extend or refresh the base right in the chat — with a single file or a ZIP archive.

---

## ✨ Features

- **🏷️ Department greeting with live KB status**: a fixed welcome message plus the number of documents, chunks and the last update date.
- **📭 Empty-base onboarding**: if no documents are indexed, the bot says so and offers to upload a file or an archive, with a **Cancel** button.
- **📤 In-chat ingestion**: upload a single document or a ZIP archive using buttons or a regular attachment. Supported formats: PDF, DOCX, XLSX, TXT, MD, CSV, HTML, XML, JSON and ZIP.
- **♻️ Idempotent updates**: re-uploading a document with the same path (ZIP) or name (single file) replaces the previous version instead of duplicating it.
- **🔍 Hybrid retrieval**: cosine similarity over embeddings combined with BM25 lexical scoring, so both semantic and exact-term questions work.
- **📚 Source-cited answers**: the LLM receives only the retrieved fragments and must cite the document and page. If the answer is not in the base, the bot says so and refers the user to the Information Security Department.
- **🗂️ Document browser**: the **📚 View documents** button and `/docs` show a paginated list of every indexed document with its category and upload date (and update date for revised documents).
- **🔐 Access control**: uploading and updating the knowledge base can be restricted to a list of VK Teams user IDs.
- **📨 VK Teams-native UX**: long polling, inline keyboards, FSM-style upload states, background indexing and automatic splitting of long answers.
- **🧰 CLI tooling**: bulk ingestion, status checks and embedding re-indexing without touching the chat.

---

## 🚀 Quick Start

### 1. Prerequisites

- Python 3.10+
- A VK Teams bot token (issued by your VK Teams administrator)
- An OpenAI-compatible AI API with chat and embeddings endpoints (the default setup uses [RouterAI](https://routerai.ru/))
- Internal documents to index

### 2. Installation

```bash
git clone https://github.com/bret99/vk-teams-infosec-rag-bot.git
cd vk-teams-infosec-rag-bot
python3 -m pip install -r requirements.txt
```

### 3. Configuration

All secrets are read from the environment; nothing sensitive is stored in the repository. Copy the example file and fill in your values:

```bash
cp .env.example .env
```

At minimum, set the bot token and the AI credentials:

```dotenv
VK_TEAMS_TOKEN=001.xxx.yyy:zzz                       # VK Teams bot token
INFOSEC_AI_KEY=sk-...                                # AI API key
INFOSEC_AI_URL=https://routerai.ru/api/v1            # OpenAI-compatible base URL
INFOSEC_AI_MODEL=deepseek/deepseek-v4.1-flash-1017
```

`run.sh` loads `.env` automatically. If you start `bot.py` directly, export the
same variables in your shell or provide them through the systemd
`EnvironmentFile`.

If `INFOSEC_AI_KEY` / `INFOSEC_AI_URL` are not set, the bot reads the default provider from `~/.config/opencode/opencode.jsonc` (or `opencode.json`), so an existing OpenCode setup works without extra configuration.

To allow only specific administrators to upload documents:

```bash
export INFOSEC_ADMIN_IDS="1011866267,123456789"
```

An empty list means every user is allowed to upload.

### 4. Load the knowledge base

Put the documents into the base from the command line:

```bash
python3 ingest.py /path/to/archive.zip     # bulk import from a ZIP
python3 ingest.py /path/to/folder          # import a directory
python3 ingest.py /path/to/document.pdf    # import a single file
python3 ingest.py --status                 # show document/chunk counts
```

Or simply start the bot with an empty base and upload the archive through the chat.

### 5. Run the bot

```bash
python3 bot.py
```

or:

```bash
./run.sh
```

On startup the bot prints the AI model, the number of indexed documents/chunks and the last update date, then starts long polling.

### 6. Run as a service

```bash
sudo cp infosec-doc-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now infosec-doc-bot
sudo journalctl -u infosec-doc-bot -f
```

Adjust `WorkingDirectory`, `ExecStart` and `EnvironmentFile` in the unit to match your installation.

---

## 🛠️ Usage Example

1. Open a conversation with the bot in **VK Teams**.
2. Send `/start` — the bot greets the user on behalf of the Information Security Department and reports the state of the knowledge base.
3. If the base is empty, press **📄 Upload document** or **🗂 Upload archive** and attach the file. Press **❌ Cancel** to abort.
4. Ask a question in plain text (for example, about password policy, incident response or access control).
5. The bot answers using only the indexed fragments and lists the source documents and pages.
6. Press **📚 View documents** (or send `/docs`) to browse the indexed documents with their upload dates.

### Commands and buttons

| Action | How to invoke |
| :--- | :--- |
| Greeting and KB status | `/start` |
| KB status | `/status` or **📊 KB status** |
| List indexed documents | `/docs` or **📚 View documents** |
| Help | `/help` or **❓ Help** |
| Upload one document | **📄 Upload document** |
| Upload an archive | **🗂 Upload archive** |
| Cancel upload | **❌ Cancel** or `/cancel` |
| Ask a question | Send any text message |

> The in-chat interface is in Russian, since it is used by russian employees. Command aliases such as `start`, `help`, `status`, `docs` and `cancel` also work.

---

## ⚙️ Configuration

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `VK_TEAMS_TOKEN` | VK Teams bot token | **required** |
| `VK_TEAMS_API_URL` | VK Teams Bot API base URL | `https://myteam.mail.ru/bot/v1` |
| `INFOSEC_ADMIN_IDS` | Comma-separated user IDs allowed to upload | empty = everyone |
| `INFOSEC_AI_KEY` | AI API key | from OpenCode config |
| `INFOSEC_AI_URL` | AI API base URL | from OpenCode config |
| `INFOSEC_AI_MODEL` | Chat model | OpenCode default model |
| `INFOSEC_EMBEDDING_MODEL` | Embedding model | `perplexity/pplx-embed-v2-context-0.6b` |
| `INFOSEC_DATA_DIR` | Data directory | `./data` |
| `INFOSEC_DB_PATH` | SQLite database path | `./data/knowledge_base.sqlite3` |
| `INFOSEC_MAX_UPLOAD_MB` | Maximum size of a single upload | `100` |
| `INFOSEC_MAX_ZIP_MB` | Maximum unpacked ZIP size | `400` |
| `INFOSEC_AI_MAX_TOKENS` | Answer token budget | `4096` |
| `INFOSEC_AI_TEMPERATURE` | Generation temperature | `0.15` |

Retrieval, chunking and generation constants live in `config.py`:

| Constant | Value | Meaning |
| :--- | :--- | :--- |
| `CHUNK_SIZE` | `1200` | Characters per chunk |
| `CHUNK_OVERLAP` | `200` | Overlap between chunks |
| `RETRIEVAL_TOP_K` | `12` | Fragments passed to the LLM |
| `MAX_CONTEXT_CHUNKS_PER_DOC` | `4` | Cap per document to keep sources diverse |
| `SEMANTIC_WEIGHT` | `0.7` | Embedding score weight |
| `LEXICAL_WEIGHT` | `0.3` | BM25 score weight |

---

## 🔍 How It Works

```
document ──▶ text extraction ──▶ cleaning ──▶ chunking (1200 / 200)
         ──▶ embeddings ──▶ SQLite (text + vectors + metadata)
                                        │
question ──▶ embeddings ──▶ hybrid search (cosine + BM25) ──▶ top-12 chunks
         ──▶ prompt with context ──▶ LLM ──▶ answer + sources (document, page)
```

- **Extraction**: `pypdf` for PDF, native OOXML parsing for DOCX/XLSX, BeautifulSoup for HTML, plain text for TXT/MD/CSV/XML/JSON. ZIP archives are unpacked and filtered by extension and size.
- **Chunking**: documents are split into overlapping fragments so a paragraph is never cut in half at retrieval time.
- **Storage**: a single SQLite file keeps documents, chunks, embeddings and metadata (`meta` table with the last successful indexing timestamp).
- **Retrieval**: semantic and lexical scores are normalised and blended, with a per-document cap to avoid one large file dominating the context.
- **Answering**: the system prompt forbids using outside knowledge, requires the answer to be grounded in the supplied fragments, and asks the model to cite the document and page. The bot appends the source list after the answer.
- **Grounding**: if the retrieved context does not contain the answer, the bot explicitly says the information was not found and suggests contacting the Information Security Department.

---

## 🧩 Project Layout

```
bot.py                     VK Teams long polling, buttons, states, greeting, RAG answers
kb.py                      text extraction, chunking, SQLite, embeddings, hybrid search
ai.py                      OpenAI-compatible client (chat + embeddings)
config.py                  settings, AI credentials discovery from OpenCode
ingest.py                  CLI for bulk ingestion and re-indexing
requirements.txt           Python dependencies
run.sh                     convenience launcher
infosec-doc-bot.service    systemd unit
.env.example               environment variable template
data/                      SQLite knowledge base (not committed)
```

---

## 📥 Command-Line Ingestion

```bash
# ZIP archive (recommended for bulk updates)
python3 ingest.py /path/to/archive.zip

# directory with documents
python3 ingest.py /path/to/folder

# single document
python3 ingest.py /path/to/document.pdf

# knowledge base status
python3 ingest.py --status

# recompute embeddings (required after changing the embedding model)
python3 ingest.py --reindex
```

---

## ⚠️ Limitations

- Scanned PDFs without a text layer are not indexed — OCR is required first.
- Legacy `.doc` and `.xls` files are not supported; save them as `.docx` / `.xlsx`.
- Original files are not stored: the base keeps extracted text, metadata and embeddings. Keep the source documents for re-indexing.
- Changing the embedding model requires `python3 ingest.py --reindex`, otherwise old and new vectors are incompatible.
- AI answers may contain inaccuracies; for legally significant decisions, verify the original document using the cited source.

---

## 🔒 Security Notes

- The repository contains **no** bot tokens, API keys or internal documents. Configure everything through environment variables or an untracked `.env` file.
- `data/`, `bot.log`, archives and local configuration are excluded by `.gitignore`.
- Restrict uploads with `INFOSEC_ADMIN_IDS` if the bot is available to a wide audience.
- The knowledge base may contain confidential internal policies — store it on a controlled host and back it up accordingly.

---

## 💎 Support the Project

If this tool helps protect your infrastructure, consider supporting the developer!

### Crypto Wallets
| Asset | Network | Address |
| :--- | :--- | :--- |
| **BTC** | Bitcoin | `bc1qjwl80sv06xj2yhumn6k6xemchryem923wwts5x` |
| **USDT / ETH** | Ethereum (ERC20) | `0xc01b996c7b08ccfad463f27e54f1e74e6ac6f9ff` |
| **USDT / SOL** | Solana | `D7a5CdLaDwkKehnH82y6VJEF3hADWuupuhWCXecHvEnt` |
| **TON** | TON Network | `UQBhPLwdFiJdh6sZ96sZfxrxD9Lu6NFtaUecWeoHSM-EPc0P` |
| **LTC** | Litecoin | `ltc1qkm58ks5kuc64rjwd74sfalc5xsn7h6sr4vt45w` |
| **SOL** | Solana | `D7a5CdLaDwkKehnH82y6VJEF3hADWuupuhWCXecHvEnt` |

---

## 📜 License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.
