# Third-Party Notices & Dependency Licenses

Copyright (C) 2026 Rohan Vitthal Kadam — FinPilot AI original source code is licensed under **`AGPL-3.0-only`** (see `LICENSE`).  
Third-party libraries, fonts, runtime containers, and independently pulled local models remain under their respective licenses below. FinPilot AI does **not** bundle proprietary OS fonts, Redis binaries, or Meta Llama model weights in the repository.

---

## Backend, MCP & Reporting (Python 3.11)
| Package | Version | License | Purpose |
| :--- | :--- | :--- | :--- |
| `mcp` | `2.4.1` | MIT | Official Model Context Protocol Python SDK v2 |
| `fastapi` | `0.168.4` | MIT | HTTP API host & security middleware |
| `pydantic` / `pydantic-settings` | `2.14.4` / `2.16.4` | MIT | Request/settings schema validation |
| `SQLAlchemy` | `2.1.10` | MIT | ORM / PostgreSQL query layer |
| `psycopg` / `psycopg-binary` | `3.3.11` | LGPL-3.0-only | PostgreSQL 3 driver (dynamically imported; AGPLv3-compatible per LGPLv3 §2/§3) |
| `alembic` | `1.20.1` | MIT | Database schema & RLS migrations |
| `argon2-cffi` / `argon2-cffi-bindings` | `25.1.0` / `26.2.0` | MIT | Argon2id password hashing |
| `redis` | `6.4.0` | MIT | Shared multi-worker Redis Python client |
| `uvicorn` / `starlette` / `sse-starlette` | `0.58.0` / `1.11.2` / `4.0.1` | BSD-3-Clause | ASGI runtime & Streamable HTTP SSE |
| `reportlab` | `5.2.0` | BSD-3-Clause | Local A4 multi-page PDF report generation |
| `openpyxl` | `3.1.5` | MIT | Local 7-sheet Excel `.xlsx` report generation |
| `pillow` | `13.0.0` | MIT-CMU | Image decoding & safe upload verification |
| `rapidocr-onnxruntime` | `1.4.4` | Apache-2.0 | Local CPU receipt OCR wrapper & model pipeline |
| `onnxruntime` | `1.32.0` | MIT | CPU inference runtime for local OCR |
| `opencv-python` | `5.1.0.95` | Apache-2.0 | OCR image preprocessing dependency |
| `pyclipper` / `shapely` | `1.4.0` / `2.2.0` | MIT / BSD-3-Clause | OCR polygon detection geometry |
| `pypdfium2` | `5.16.0` | BSD-3-Clause / Apache-2.0 | Local PDF rasterization (+ bundled PDFium third-party notices in wheel) |
| `httpx` / `httpcore` | `0.29.0` / `1.0.9` | BSD-3-Clause | Local Ollama & MCP HTTP client |
| `PyJWT` | `2.15.1` | MIT | Signed bearer token verification |
| `cryptography` | `51.0.1` | Apache-2.0 OR BSD-3-Clause | Ephemeral TLS cert generation & primitives |
| `PyYAML` | `6.0.5` | MIT | Configuration & Compose validation |
| `ollama` | `0.6.5` | MIT | Local Ollama client metadata/compatibility |
| `certifi` / `tqdm` | `2026.11.20` / `4.70.2` | MPL-2.0 / MPL-2.0 AND MIT | CA bundle & progress helpers (AGPLv3-compatible per MPL-2.0 §3.3 Secondary Licenses) |

---

## Frontend (Node 20 / React 18 / Vite 6)
All `381` resolved npm packages in `frontend/package-lock.json` were verified under permissive open-source licenses (`MIT`, `MIT-0`, `ISC`, `BSD-2-Clause`, `BSD-3-Clause`, `Apache-2.0`, `0BSD`, `SIL OFL 1.1`):

| Package | Version | License | Purpose |
| :--- | :--- | :--- | :--- |
| `react` / `react-dom` | `18.3.1` | MIT | UI runtime |
| `vite` | `6.0.6` | MIT | Dev server & production bundler |
| `tailwindcss` | `3.4.17` | MIT | Utility CSS design system |
| `recharts` | `2.15.0` | MIT | Responsive financial charts |
| `lucide-react` | `0.468.0` | ISC | UI vector icon library |
| `@fontsource/inter` | `5.3.2` | SIL OFL 1.1 | Locally hosted Inter static font files (zero external CDN) |
| `vitest` / `@playwright/test` | `2.1.8` / `1.49.1` | MIT / Apache-2.0 | Automated unit & browser verification |

---

## Infrastructure Containers, Fonts & Local Model Runtime (Not Bundled in Source)
- **PostgreSQL `16.16` (`postgres:16-alpine`)**: PostgreSQL License (permissive; `AGPL-3.0-only` compatible; pulled separately via Docker Compose).
- **Redis `7.4.12` (`redis:7-alpine`)**: Source-available under **RSALv2 OR SSPLv1** (`Redis Ltd.`). Pulled separately by Docker Compose as an optional runtime service over TCP (`redis` Python client `6.4.0` itself is MIT); not bundled or linked into FinPilot AI source. If rate limiting or shared multi-worker metrics are used without Redis, the application degrades cleanly to in-memory/per-worker mode.
- **Ollama**: MIT License (installed/run separately on the user's host for local inference).
- **Meta Llama 3.2 (`llama3.2:3b`) — Built with Llama**:
  > *"Llama 3.2 is licensed under the Llama 3.2 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved."*  
  Model weights are **not** bundled or redistributed in FinPilot AI; users pull `llama3.2:3b` directly via Ollama subject to Meta's Llama 3.2 Community License and Acceptable Use Policy (including `"Built with Llama"` attribution and the 700M MAU commercial threshold).
- **PDF Typography (`₹` Symbol Rendering)**: Resolves OS-installed `Segoe UI` / `Arial` dynamically on Windows without redistributing Microsoft font files; Linux environments use open-source `DejaVu Sans` (Bitstream Vera / Arev permissive license) fallback.
