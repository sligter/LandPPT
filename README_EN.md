<div align="center">

<img src="https://img.pub/p/e810c5680509b4f051a5.png" width="128" alt="LandPPT Logo" />

# LandPPT

An LLM-powered presentation platform: turn a topic or uploaded document into editable HTML / SVG slides, with speech scripts, per-slide narration, video export, and multi-format output.

[![GitHub stars](https://img.shields.io/github/stars/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/network)
[![GitHub issues](https://img.shields.io/github/issues/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/issues)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg?style=flat-square)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104+-green.svg?style=flat-square)](https://fastapi.tiangolo.com)
[![Docker](https://img.shields.io/badge/docker-supported-blue.svg?style=flat-square)](https://hub.docker.com/r/bradleylzh/landppt)

[简体中文](README.md) · **English** · Version `0.6.0`

[Documentation](http://landppt-doc.52yyds.top/docs) · [Docker Hub](https://hub.docker.com/r/bradleylzh/landppt) · [Issues](https://github.com/sligter/LandPPT/issues) · [Discussions](https://github.com/sligter/LandPPT/discussions) · [Deployment Guide](deploy/README.md)

</div>

## ❤️ Sponsors

This project is supported by <a href="https://a6api.ai/?auth=register&aff=SiOW">A6API (A6 Token Exchange)</a> · **[Want to appear here?](mailto:ai@yydsapp.com)**

<details open>
<summary>Show details</summary>

<table>
  <tr>
    <td width="300"><a href="https://a6api.ai/?auth=register&aff=SiOW"><img src="assets/sponsors/a6api.jpg" alt="A6API (A6 Token Exchange)" width="280"></a></td>
    <td>
      <strong>AI Token Trading Platform · The Pinduoduo of Tokens</strong><br>
      🛒 <strong>10,000+ providers bidding, compare in one place</strong>: GPT multipliers as low as 0.01, with smart routing that picks fast, cost-effective channels — one Key unlocks models across the network<br>
      🛡 <strong>Authentic channels, tenfold compensation for fakes</strong>: Strict checks against diluted, counterfeit, and misreported tokens. Low prices without compromising quality<br>
      🎁 <strong>10 million free Tokens every day</strong>: Automatically refreshed daily; invite 1 friend to register and get another 10 million, never expiring
    </td>
  </tr>
</table>

</details>

## Screenshots

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/home.png" alt="Landing Page" />
      <br /><sub>Landing Page</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/dashboard.png" alt="Home Dashboard & Recent Projects" />
      <br /><sub>Home Dashboard & Recent Projects</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/editor.png" alt="Slide Editor: Ancient Rome" />
      <br /><sub>Slide Editor & AI Assistant (Example 1)</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/editor-2.png" alt="Slide Editor: Jacket Theme" />
      <br /><sub>Slide Editor & AI Assistant (Example 2)</sub>
    </td>
  </tr>
</table>

<details>
<summary>More examples (Speech Script / Export)</summary>

<p align="center">
  <img src="https://img.pub/p/c53b752e0a6833c0ee87.png" alt="Speech Script Example" />
  <br /><sub>Speech Script Generation</sub>
</p>
<p align="center">
  <img src="https://img.pub/p/62694101810bfa472db9.png" alt="Export Example" />
  <br /><sub>Export Result</sub>
</p>

</details>

## Features

- **Document Parsing & Deep Research**: Supports `.pdf`, `.docx`, `.xlsx`, `.pptx`, `.md`, `.txt`, `.jpg`, `.jpeg`, and `.png` (Office files are parsed via MarkItDown and require editable text; legacy `.doc` / `.xls` / `.ppt` are not supported). Integrates Tavily and SearXNG for web retrieval and summarization.
- **Dual Generation Modes**:
  - *Standard Mode (HTML)*: Requirements → editable outline → task tracking → parallel HTML slide generation, with global master templates, scenario templates, and sidebar AI editing.
  - *Quick Mode (SVG Template Packages)*: Generates structured content matched to reusable SVG template layouts. Supports built-in packages, package import, AI creation, and `.pptx` / `.potx` / `.ppsx` import (*visual replica* or *preserve original background*, up to 50 MB / 40 slides per import).
- **Multi-Provider & Role-Based Routing**: Supports OpenAI, Anthropic Claude, Google Gemini, Azure OpenAI, Ollama, and OpenAI-compatible endpoints (DeepSeek, Moonshot, Qwen, etc.). Assign different models per role (outline, slides, editing, templates, speech scripts).
- **Image Sources**: Combines local gallery, Pixabay / Unsplash, and AI generation (OpenAI DALL·E, Gemini, SiliconFlow, Pollinations). Disabled by default (`ENABLE_IMAGE_SERVICE=true` to enable).
- **Scripts, Narration & Video**: Generates speech scripts (DOCX / Markdown / speaker notes), per-slide audio via Edge-TTS, Fish Audio, or ComfyUI Qwen3-TD, and 1080p (30/60fps) MP4 videos with optional subtitles via `ffmpeg`. Public share links support narration audio and subtitles.
- **Auth & Multi-Tenant Runtime**: Username/email login, GitHub / Linux Do OAuth, email verification, registration rate limiting, Cloudflare Turnstile, and optional credits. PDF, PPTX, and video exports run asynchronously via a background Worker.
- **Automation Interfaces**: Built-in Streamable HTTP MCP server, OpenAI-compatible endpoints (`/v1/chat/completions`, `/v1/completions`, `/v1/models`), and API-key-authenticated REST APIs.

### PPTX & Other Export Formats

Alongside PDF, HTML, images, DOCX, and Markdown, LandPPT provides five PPTX export modes:

| Export Mode | Slide Type | Characteristics | Extra Dependency |
| :--- | :--- | :--- | :--- |
| Client-side PPTX (Beta) | HTML | Converted in browser; text and supported shapes remain editable | None |
| SVG Native-Object PPTX | SVG | Converts text and shapes into native PowerPoint objects | None |
| SVG Vector-Fidelity PPTX | SVG | One full SVG layer per slide for higher visual fidelity | None |
| Image-based PPTX | All | Server-side screenshots; best layout fidelity, non-editable elements | None |
| Standard PPTX (legacy) | HTML | Shown only when enabled by an admin with a license | `APRYSE_LICENSE_KEY` |

## Quick Start

### Prerequisites

- Python 3.11+ (local source install)
- Node.js 22.12+ (building frontend assets from source)
- SQLite 3 (local default; no external DB required)
- `ffmpeg` (required for narrated video export)
- Docker & Docker Compose (optional)

### Option 1: Local with `uv`

```bash
git clone https://github.com/sligter/LandPPT.git
cd LandPPT

# Build Ant Design frontend assets
npm ci --prefix frontend
npm run build --prefix frontend

# Install Python dependencies
uv sync --extra dev

# Create config (set at least one AI provider API key)
cp .env.example .env

# Start server (defaults to http://localhost:8000, SQLite + memory cache)
uv run python run.py
```

<details>
<summary>Install with pip (without uv)</summary>

```bash
git clone https://github.com/sligter/LandPPT.git
cd LandPPT

python -m venv venv
# Windows: venv\Scripts\activate
# macOS / Linux: source venv/bin/activate

npm ci --prefix frontend
npm run build --prefix frontend
pip install -e .
cp .env.example .env
python run.py
```

</details>

### Option 2: Docker Compose (Recommended for Production)

`docker-compose.yml` starts `landppt` (Web), `worker`, PostgreSQL, Valkey, RustFS (with auto-bucket `rustfs-init`), and `pptx-renderer`:

```bash
cp .env.example .env
# Before starting in production, set at least: AI API Key, SECRET_KEY, POSTGRES_PASSWORD

docker compose up -d
docker compose logs -f landppt
```

- Web UI: `http://localhost:8000` (override with `LANDPPT_PORT`)
- API Docs: `http://localhost:8000/docs`
- Health Check: `http://localhost:8000/health`
- RustFS Console: `http://localhost:9001` (still accepts legacy `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD`)

> Production Compose disables automatic admin bootstrapping by default. For initial setup, set `LANDPPT_BOOTSTRAP_ADMIN_ENABLED=true` with your chosen credentials, then change the password or disable it afterward.

### Option 3: Single Docker Container

```bash
# Prepare .env in the current directory first (at least one AI API key)
docker pull bradleylzh/landppt:latest

docker run -d \
  --name landppt \
  -p 8000:8000 \
  -v $(pwd)/.env:/app/.env \
  -v landppt_data:/app/data \
  -v landppt_uploads:/app/uploads \
  -v landppt_reports:/app/research_reports \
  -v landppt_cache:/app/temp \
  -v landppt_lib:/app/lib \
  bradleylzh/landppt:latest
```

### Option 4: Railway One-Click Deploy

[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/deploy/landppt-ai-presentations)

Deploys the official `bradleylzh/landppt` image with PostgreSQL in single-node mode and persists files in `/app/data`. Random `SECRET_KEY` and admin password (`LANDPPT_BOOTSTRAP_ADMIN_PASSWORD`) are generated on deploy.

<details>
<summary>Development hot reload, frontend dev, and UI regression tests</summary>

```bash
cp .env.example .env
npm ci --prefix frontend
npm run build --prefix frontend
docker compose -f docker-compose-dev.yaml up -d --build
```

- The dev stack mounts local source with hot reload and bootstraps `admin` / `admin123` (local testing only).
- Frontend source lives in `frontend/` and builds into `src/landppt/web/static/antd/`. Run `npm run dev --prefix frontend` for watch builds.
- Install Chromium before running the isolated UI regression suite:

```bash
uv run --extra dev python -m playwright install chromium
uv run --extra dev pytest tests/test_app_ui.py tests/test_antd_ui.py tests/test_antd_projects_ui.py tests/test_antd_account_ui.py tests/test_antd_admin_ui.py tests/test_antd_admin_management_ui.py tests/test_antd_community_ui.py tests/test_antd_images_ui.py tests/test_antd_templates_ui.py tests/test_antd_creation_research_ui.py tests/test_antd_home_generator_ui.py tests/test_antd_presentation_ui.py tests/test_antd_todo_ui.py tests/test_antd_editor_ui.py tests/test_antd_remaining_ui.py tests/test_template_package_workspace_ui.py -q
```

</details>

### Database Migrations

Migrations run automatically on startup by default (disable with `LANDPPT_AUTO_MIGRATE_ON_STARTUP=false`). For multi-node deployments sharing one database or when upgrading to template packages (migration `019`, which adds `template_kind` to existing templates and creates package version tables), run migrations explicitly before starting the new version:

```bash
uv run python -m landppt.cli migrate
# Compose:
# docker compose exec landppt python -m landppt.cli migrate
```

See [deploy/README.md](deploy/README.md#helm-and-argo-cd) for Helm and Argo CD shared storage, renderer isolation, and migration Job configuration.

## Configuration

See [`.env.example`](.env.example) for all variables and `src/landppt/core/config.py` for definitions.

### Minimal (Local)

```env
DEFAULT_AI_PROVIDER=openai
OPENAI_API_KEY=your_openai_api_key_here
# Or use ANTHROPIC_API_KEY / GOOGLE_API_KEY / local Ollama

HOST=0.0.0.0
PORT=8000
```

### Required for Production

```env
SECRET_KEY=replace-with-long-random-string
POSTGRES_PASSWORD=replace-with-strong-password

LANDPPT_BOOTSTRAP_ADMIN_ENABLED=false
# Enable temporarily for initial deployment with custom credentials:
# LANDPPT_BOOTSTRAP_ADMIN_USERNAME=
# LANDPPT_BOOTSTRAP_ADMIN_PASSWORD=

LANDPPT_API_KEY=replace-with-strong-random-key
# Multiple keys: LANDPPT_API_KEYS=admin:prod-key,robot:n8n-key

# Production database and cache
# DATABASE_URL=postgresql://landppt:password@localhost:5432/landppt
# CACHE_BACKEND=valkey
# VALKEY_URL=valkey://localhost:6379
```

### Common Optional Settings

```env
# Role-based model routing
OUTLINE_MODEL_NAME=gpt-4o-mini
SLIDE_GENERATION_MODEL_NAME=gpt-4o
SPEECH_SCRIPT_MODEL_NAME=gpt-4o-mini

# Deep research
TAVILY_API_KEY=
# SEARXNG_HOST=http://localhost:8888
# RESEARCH_PROVIDER=tavily   # tavily | searxng | both

# Image service (disabled by default)
ENABLE_IMAGE_SERVICE=true
PIXABAY_API_KEY=
UNSPLASH_ACCESS_KEY=
SILICONFLOW_API_KEY=

# TTS narration (optional)
# FISH_AUDIO_API_KEY=
# FISH_AUDIO_MODEL_ID=s2.1-pro-free
# FISH_AUDIO_REFERENCE_ID=
# COMFYUI_BASE_URL=http://127.0.0.1:8188
# COMFYUI_TTS_WORKFLOW_PATH=tests/Qwen3-TD-TTS.json

# Auth / OAuth / Credits / Legacy PPTX export
# ENABLE_USER_REGISTRATION=true
# GITHUB_OAUTH_ENABLED=false
# ENABLE_CREDITS_SYSTEM=false
# APRYSE_LICENSE_KEY=
```

## Dependencies & Scope

| Capability | Required Dependency | Notes |
| :--- | :--- | :--- |
| Basic generation (outline / HTML PPT) | At least one AI provider key | Local Ollama works offline |
| Deep research | `TAVILY_API_KEY` or SearXNG | Optional |
| Web / AI images | `ENABLE_IMAGE_SERVICE=true` + provider key | Disabled by default |
| Template packages from PPTX | LibreOffice `pptx-renderer` + template model | Included in Compose; visual replica requires vision input |
| Narrated video export (MP4) | `ffmpeg` | Optional ComfyUI / Fish Audio TTS |
| Legacy Standard PPTX export | `APRYSE_LICENSE_KEY` (commercial license) | Disabled by default; not needed for client-side export |
| Production multi-user & async jobs | PostgreSQL + Valkey + RustFS + Worker | Recommended via `docker-compose.yml` |

## MCP & Automation

After signing in, create a key under `Profile → API Keys` (`/auth/profile#apikeys`), then copy the `Bearer ` header value from `Profile → MCP Config` (`/auth/profile#mcp`). Add it to any Streamable HTTP MCP client:

| Field | Value |
| :--- | :--- |
| Server Name | `LandPPT` |
| Type | Streamable HTTP (connect via URL) |
| URL | `http://127.0.0.1:8000/mcp` |
| Header | `Authorization: Bearer <API Key>` (or `X-API-Key: <API Key>`) |

Key tools and behavior:

- **Generation flow**: `landppt_create_project` → `landppt_generate` (`outline`, `free_template`, `slides`; skip `free_template` when using a template package) → `landppt_confirm_template` → `landppt_get_task`.
- **Export files**: Call `landppt_export` with `project_id` and `format`. Use `pptx_client` for editable PowerPoint from saved HTML slides: it runs the editor's conversion engine in server-side Chromium and does not require Apryse. Use `html` for an HTML ZIP. The existing `pdf` and legacy standard `pptx` formats are unchanged.
- **Download files**: Poll `landppt_get_task(task_id)`. Once completed, use the same account's API key or browser session to open the returned `download_url`. For a login-free download of an `html` or `pptx_client` export, call `landppt_get_download(task_id, confirm=true)`. Anyone holding the URL can download that one file for 15 minutes. Issuing a new URL invalidates the previous one.
- **Discover other operations**: `landppt_search` / `landppt_describe` / `landppt_call` expose editing, images, scripts, TTS, and more (4 MiB MCP request limit; use web/REST for large uploads).
- **Permissions & safety**: Keys inherit account permissions (MP4 video export and unattended pipelines require admin rights). Destructive or public actions (delete project, restore version, create public share link) require `confirm=true`.
- **Remote hosts & Helm**: Only localhost hosts are allowed by default. For remote access, serve over HTTPS and set `LANDPPT_MCP_HOSTS=ppt.example.com` (comma-separated; include non-standard ports). Set `LANDPPT_ENABLE_MCP=false` to disable MCP; Helm disables MCP by default.

## Project Structure

```text
LandPPT/
├── src/
│   ├── landppt/          # FastAPI app (api / web / services / database / core)
│   └── summeryanyfile/   # Document parsing & summarization workflows
├── frontend/             # Ant Design + Vite frontend source
├── assets/screenshots/   # README preview screenshots
├── deploy/               # Deployment notes & ops configs
├── helm/                 # Helm chart
├── docs/                 # Feature-specific configuration docs
├── tests/                # Unit & UI regression tests
├── docker-compose.yml    # Production stack (Web + Worker + PG + Valkey + RustFS + Renderer)
└── docker-compose-dev.yaml
```

## FAQ

**Image URLs still point to `localhost:8000` behind a reverse proxy?**  
Open `https://your-domain.com/ai-config`, set `BASE_URL` under Application Config to your public domain, and save. See [docs/base_url_configuration.md](docs/base_url_configuration.md).

**Template list or template-package endpoints return 500 after upgrading?**  
Check application and migration Job logs to confirm migration `019` has completed. If not, run it manually as shown in [Database Migrations](#database-migrations).

**Does Quick Mode require a separate Jev setup?**  
No. Layout selection works with your existing AI model or built-in rules. To use a dedicated decision model, configure protocol, endpoint URL, model, and key under System Config → Decision Model Config.

**How do I enable PPTX template-package rendering for source or single-container installs?**  
Run [docker-compose-pptx-renderer.yaml](docker-compose-pptx-renderer.yaml) separately, point `LANDPPT_PPTX_RENDER_SPOOL` at the same shared directory, and align container user permissions. The renderer exposes no HTTP port.

**How do I configure Fish Audio narration?**  
Enter your API key under Generation Parameters → TTS → Fish Audio, then select Fish Audio in the editor narration tool or unattended settings (default model `s2.1-pro-free`; voice ID is optional).

## Contributing & Sponsorship

Bug reports and pull requests are welcome via [Issues](https://github.com/sligter/LandPPT/issues). Follow Conventional Commits (e.g., `feat(outline): ...` / `fix(web): ...`):

1. Fork the repository and create a branch (`git checkout -b feat/your-feature`)
2. Make your changes and run the relevant `pytest` tests
3. Open a Pull Request with verification commands (include screenshots for UI/template changes)

For sponsorship inquiries, email [ai@yydsapp.com](mailto:ai@yydsapp.com) or reach out in [Discussions](https://github.com/sligter/LandPPT/discussions).

## License

Licensed under the [Apache License 2.0](LICENSE). Optional Apryse standard PPTX export is governed by its own commercial license terms; confirm compliance before enabling it.

<details>
<summary>Star History</summary>

[![Star History Chart](https://api.star-history.com/svg?repos=sligter/LandPPT&type=Date)](https://www.star-history.com/#sligter/LandPPT&Date)

</details>
