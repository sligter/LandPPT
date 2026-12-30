<div align="center">

<img src="https://img.pub/p/e810c5680509b4f051a5.png" width="128" alt="LandPPT Logo" />

# LandPPT

基于大语言模型的演示文稿生成平台：输入主题或上传文档，生成可编辑的 HTML / SVG 幻灯片，并支持演讲稿、逐页配音、讲解视频与多格式导出。

[![GitHub stars](https://img.shields.io/github/stars/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/stargazers)
[![GitHub forks](https://img.shields.io/github/forks/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/network)
[![GitHub issues](https://img.shields.io/github/issues/sligter/LandPPT?style=flat-square)](https://github.com/sligter/LandPPT/issues)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg?style=flat-square)](https://www.python.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.104+-green.svg?style=flat-square)](https://fastapi.tiangolo.com)
[![Docker](https://img.shields.io/badge/docker-supported-blue.svg?style=flat-square)](https://hub.docker.com/r/bradleylzh/landppt)

**简体中文** · [English](README_EN.md) · 当前版本 `0.6.0`

<!-- Keep these links. Translations will automatically update with the README. -->
[Deutsch](https://zdoc.app/de/sligter/LandPPT) | 
[Español](https://zdoc.app/es/sligter/LandPPT) | 
[Français](https://zdoc.app/fr/sligter/LandPPT) | 
[日本語](https://zdoc.app/ja/sligter/LandPPT) | 
[한국어](https://zdoc.app/ko/sligter/LandPPT) | 
[Português](https://zdoc.app/pt/sligter/LandPPT) | 
[Русский](https://zdoc.app/ru/sligter/LandPPT)

[文档](http://landppt-doc.52yyds.top/docs) · [Docker Hub](https://hub.docker.com/r/bradleylzh/landppt) · [Issues](https://github.com/sligter/LandPPT/issues) · [Discussions](https://github.com/sligter/LandPPT/discussions) · [部署指南](deploy/README.md)

</div>

## ❤️ 赞助

本项目由 <a href="https://a6api.ai/?auth=register&aff=SiOW">A6API（A6 Token 交易所）</a> 赞助支持 · **[想出现在这里？](mailto:ai@yydsapp.com)**

<details open>
<summary>点击收起</summary>

<table>
  <tr>
    <td width="300"><a href="https://a6api.ai/?auth=register&aff=SiOW"><img src="assets/sponsors/a6api.jpg" alt="A6API（A6 Token 交易所）" width="280"></a></td>
    <td>
      <strong>AI Token 交易平台 · Token界拼多多</strong><br>
      🛒 <strong>万家竞价，一站比价</strong>：GPT 倍率低至 0.01，智能路由自动挑又快又省的渠道，一个 Key 用全网模型<br>
      🛡 <strong>保真渠道，假一赔十</strong>：严查掺水、假冒和 Token 虚标，价格低，品质不打折<br>
      🎁 <strong>每天免费 1000 万 Token</strong>：每天自动刷新，天天能用；每邀请 1 位好友注册，再送 1000 万，永不过期
    </td>
  </tr>
</table>

</details>

## 界面预览

<table>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/home.png" alt="产品介绍页" />
      <br /><sub>产品介绍页</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/dashboard.png" alt="创作首页与最近项目" />
      <br /><sub>创作首页与最近项目</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center">
      <img src="assets/screenshots/editor.png" alt="编辑工作区：古罗马主题" />
      <br /><sub>编辑工作区与 AI 助手（示例一）</sub>
    </td>
    <td width="50%" align="center">
      <img src="assets/screenshots/editor-2.png" alt="编辑工作区：夹克主题" />
      <br /><sub>编辑工作区与 AI 助手（示例二）</sub>
    </td>
  </tr>
</table>

<details>
<summary>查看更多示例（讲稿生成 / 导出效果）</summary>

<p align="center">
  <img src="https://img.pub/p/c53b752e0a6833c0ee87.png" alt="讲稿生成示例" />
  <br /><sub>讲稿生成</sub>
</p>
<p align="center">
  <img src="https://img.pub/p/62694101810bfa472db9.png" alt="导出效果示例" />
  <br /><sub>导出效果</sub>
</p>

</details>

## 主要功能

- **多格式文档解析与研究**：支持 `.pdf`、`.docx`、`.xlsx`、`.pptx`、`.md`、`.txt`、`.jpg`、`.jpeg`、`.png`（Office 文件基于 MarkItDown 解析，需包含可编辑文字；不支持 `.doc` / `.xls` / `.ppt`）。支持 Tavily 与 SearXNG 检索并摘要网页信息。
- **双模式幻灯片生成**：
  - *标准模式（HTML）*：需求确认 → 大纲编辑 → 任务追踪 → 并行生成 HTML 幻灯片，支持全局主模板、场景模板与 AI 侧边栏对话编辑。
  - *快速模式（SVG 模板包）*：AI 生成结构化内容后匹配可复用模板包版式并填充 SVG 组件；支持内置包、导入包、从 `.pptx` / `.potx` / `.ppsx` 创建（“视觉复刻”或“保留原稿底图”，单文件上限 50 MB / 40 页）以及 AI 创建。
- **多模型与按角色路由**：支持 OpenAI、Anthropic Claude、Google Gemini、Azure OpenAI、Ollama 以及兼容 OpenAI 协议的接口（DeepSeek、Moonshot、Qwen 等）。可为大纲、幻灯片、编辑、模板、讲稿分别指定模型。
- **多源配图**：整合本地图库、Pixabay / Unsplash 与 AI 生图（OpenAI DALL·E、Gemini、SiliconFlow、Pollinations），默认关闭（`ENABLE_IMAGE_SERVICE=true` 开启）。
- **演讲稿、配音与讲解视频**：生成 DOCX / Markdown / PPT 备注讲稿；支持 Edge-TTS、Fish Audio 与 ComfyUI Qwen3-TD 逐页配音，通过 `ffmpeg` 导出 1080p（30/60fps）MP4 视频及字幕；公开分享页支持播放音频与字幕。
- **账号与多租户部署**：支持用户名/邮箱登录、GitHub / Linux Do OAuth、邮件验证、注册限流、Cloudflare Turnstile 及可选积分系统。后台任务（PDF / PPTX / 视频）支持 Worker 异步执行。
- **自动化接入**：内置 Streamable HTTP MCP 服务、OpenAI 兼容接口（`/v1/chat/completions`、`/v1/completions`、`/v1/models`）与 API Key 鉴权的 REST API。

### PPTX 与其他导出方式

除 PDF、HTML、图片、DOCX 和 Markdown 外，PPTX 支持以下 5 种导出方式：

| 导出方式 | 适用页面 | 特点 | 额外依赖 |
| :--- | :--- | :--- | :--- |
| 客户端导出 PPTX（Beta） | HTML 页 | 浏览器内转换，文字和支持的图形可编辑 | 无 |
| SVG 原生对象 PPTX | SVG 页 | 文字和图形转为 PowerPoint 原生对象 | 无 |
| SVG 矢量保真 PPTX | SVG 页 | 每页一个完整 SVG 图层，保真度更高 | 无 |
| 图片型 PPTX | 全部 | 服务端截图，复杂版式保真最好，页内不可编辑 | 无 |
| 标准 PPTX（旧方式） | HTML 页 | 仅在管理员启用并配置许可后显示 | `APRYSE_LICENSE_KEY` |

## 快速开始

### 环境要求

- Python 3.11+（本地源码运行）
- Node.js 22.12+（本地源码构建前端资源时必需）
- SQLite 3（本地默认，无需外部数据库）
- `ffmpeg`（导出讲解视频时必需）
- Docker & Docker Compose（容器部署可选）

### 方式一：本地运行（uv）

```bash
git clone https://github.com/sligter/LandPPT.git
cd LandPPT

# 编译 Ant Design 前端资源
npm ci --prefix frontend
npm run build --prefix frontend

# 安装 Python 依赖
uv sync --extra dev

# 初始化配置（至少填写一个 AI 提供商的 API Key）
cp .env.example .env

# 启动服务（默认 http://localhost:8000，SQLite + 内存缓存）
uv run python run.py
```

<details>
<summary>使用 pip 安装（无 uv）</summary>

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

### 方式二：Docker Compose（生产推荐）

`docker-compose.yml` 会编排 `landppt`（Web）、`worker`、PostgreSQL、Valkey、RustFS（含自动建桶 `rustfs-init`）及 `pptx-renderer`：

```bash
cp .env.example .env
# 生产启动前至少修改：AI API Key、SECRET_KEY、POSTGRES_PASSWORD

docker compose up -d
docker compose logs -f landppt
```

- Web 界面：`http://localhost:8000`（可通过 `LANDPPT_PORT` 修改）
- API 文档：`http://localhost:8000/docs`
- 健康检查：`http://localhost:8000/health`
- RustFS 控制台：`http://localhost:9001`（兼容旧变量 `MINIO_ROOT_USER` / `MINIO_ROOT_PASSWORD`）

> 生产编排默认关闭管理员自动初始化；首次部署请设置 `LANDPPT_BOOTSTRAP_ADMIN_ENABLED=true` 及对应账号密码，登录后及时修改或关闭。

### 方式三：Docker 单容器

```bash
# 先在当前目录准备 .env（至少包含 AI API Key）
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

### 方式四：Railway 一键部署

[![Deploy on Railway](https://railway.com/button.svg)](https://railway.com/deploy/landppt-ai-presentations)

使用官方 `bradleylzh/landppt` 镜像与 PostgreSQL 单节点部署，文件保存在 `/app/data` 持久化卷。每次部署自动生成随机 `SECRET_KEY` 和管理员密码（见环境变量 `LANDPPT_BOOTSTRAP_ADMIN_PASSWORD`）。

<details>
<summary>开发热重载、前端调试与 UI 回归测试</summary>

```bash
cp .env.example .env
npm ci --prefix frontend
npm run build --prefix frontend
docker compose -f docker-compose-dev.yaml up -d --build
```

- 开发编排挂载本地源码并启用热重载，默认初始化账号 `admin` / `admin123`（仅限本地使用）。
- 前端源码位于 `frontend/`，编译输出到 `src/landppt/web/static/antd/`；开发时可运行 `npm run dev --prefix frontend` 监听编译。
- 运行隔离 UI 回归测试前先安装 Chromium：

```bash
uv run --extra dev python -m playwright install chromium
uv run --extra dev pytest tests/test_app_ui.py tests/test_antd_ui.py tests/test_antd_projects_ui.py tests/test_antd_account_ui.py tests/test_antd_admin_ui.py tests/test_antd_admin_management_ui.py tests/test_antd_community_ui.py tests/test_antd_images_ui.py tests/test_antd_templates_ui.py tests/test_antd_creation_research_ui.py tests/test_antd_home_generator_ui.py tests/test_antd_presentation_ui.py tests/test_antd_todo_ui.py tests/test_antd_editor_ui.py tests/test_antd_remaining_ui.py tests/test_template_package_workspace_ui.py -q
```

</details>

### 数据库迁移

默认启动时自动检测并执行迁移（可通过 `LANDPPT_AUTO_MIGRATE_ON_STARTUP=false` 关闭）。多节点共享数据库或从旧版本升级到模板包功能（迁移 `019`，为旧模板补充 `template_kind` 等字段并新建版本表）时，建议在启动新版本前单独执行一次迁移：

```bash
uv run python -m landppt.cli migrate
# Compose 环境：
# docker compose exec landppt python -m landppt.cli migrate
```

Helm 与 Argo CD 的共享存储、渲染器隔离及迁移 Job 说明见 [deploy/README.md](deploy/README.md#helm-and-argo-cd)。

## 配置说明

完整环境变量见 [`.env.example`](.env.example)，源码定义见 `src/landppt/core/config.py`。

### 最小配置（本地）

```env
DEFAULT_AI_PROVIDER=openai
OPENAI_API_KEY=your_openai_api_key_here
# 也可改用 ANTHROPIC_API_KEY / GOOGLE_API_KEY / 本地 Ollama

HOST=0.0.0.0
PORT=8000
```

### 生产必改项

```env
SECRET_KEY=replace-with-long-random-string
POSTGRES_PASSWORD=replace-with-strong-password

LANDPPT_BOOTSTRAP_ADMIN_ENABLED=false
# 首次部署可临时设为 true 并指定管理员账号密码
# LANDPPT_BOOTSTRAP_ADMIN_USERNAME=
# LANDPPT_BOOTSTRAP_ADMIN_PASSWORD=

LANDPPT_API_KEY=replace-with-strong-random-key
# 多密钥格式：LANDPPT_API_KEYS=admin:prod-key,robot:n8n-key

# 生产数据库与缓存
# DATABASE_URL=postgresql://landppt:password@localhost:5432/landppt
# CACHE_BACKEND=valkey
# VALKEY_URL=valkey://localhost:6379
```

### 常用可选配置

```env
# 按角色分配模型
OUTLINE_MODEL_NAME=gpt-4o-mini
SLIDE_GENERATION_MODEL_NAME=gpt-4o
SPEECH_SCRIPT_MODEL_NAME=gpt-4o-mini

# 深度研究
TAVILY_API_KEY=
# SEARXNG_HOST=http://localhost:8888
# RESEARCH_PROVIDER=tavily   # tavily | searxng | both

# 图像服务（默认关闭）
ENABLE_IMAGE_SERVICE=true
PIXABAY_API_KEY=
UNSPLASH_ACCESS_KEY=
SILICONFLOW_API_KEY=

# TTS 配音（可选）
# FISH_AUDIO_API_KEY=
# FISH_AUDIO_MODEL_ID=s2.1-pro-free
# FISH_AUDIO_REFERENCE_ID=
# COMFYUI_BASE_URL=http://127.0.0.1:8188
# COMFYUI_TTS_WORKFLOW_PATH=tests/Qwen3-TD-TTS.json

# 账号 / OAuth / 积分 / 旧版 PPTX 导出
# ENABLE_USER_REGISTRATION=true
# GITHUB_OAUTH_ENABLED=false
# ENABLE_CREDITS_SYSTEM=false
# APRYSE_LICENSE_KEY=
```

## 依赖与能力边界

| 功能 | 必需依赖 | 备注 |
| :--- | :--- | :--- |
| 基础生成（大纲 / HTML PPT） | 至少一个 AI Provider Key | 也可接入本地 Ollama 离线推理 |
| 深度研究 | `TAVILY_API_KEY` 或 SearXNG | 可选 |
| 网络 / AI 配图 | `ENABLE_IMAGE_SERVICE=true` + 对应 Key | 默认关闭 |
| 从 PPTX 创建模板包 | LibreOffice `pptx-renderer` + 模板模型 | Compose 已内置；视觉复刻需多模态图片输入模型 |
| 讲解视频导出（MP4） | `ffmpeg` | 可选 ComfyUI / Fish Audio TTS |
| 旧版标准 PPTX 导出 | `APRYSE_LICENSE_KEY`（商业许可） | 默认关闭，客户端导出不依赖此项 |
| 生产多用户与异步任务 | PostgreSQL + Valkey + RustFS + Worker | 推荐使用 `docker-compose.yml` |

## MCP 与自动化接入

登录 LandPPT 后，在 `个人资料 → API Key`（`/auth/profile#apikeys`）新建密钥，并在 `个人资料 → MCP 配置`（`/auth/profile#mcp`）复制带 `Bearer ` 前缀的请求头值。在支持 Streamable HTTP 的智能体中填写：

| 字段 | 值 |
| :--- | :--- |
| 服务器名称 | `LandPPT` |
| 类型 | Streamable HTTP（连接到 URL） |
| URL | `http://127.0.0.1:8000/mcp` |
| 请求头 | `Authorization: Bearer <API Key>`（或 `X-API-Key: <API Key>`） |

常用工具与行为：

- **生成流程**：`landppt_create_project` → `landppt_generate`（依次 `outline`、`free_template`、`slides`；已选模板包的项目跳过 `free_template`）→ `landppt_confirm_template` → `landppt_get_task`。
- **导出文件**：调用 `landppt_export`，传入 `project_id` 和 `format`。`pptx_client` 在服务端 Chromium 中运行编辑器的转换引擎，把已保存的 HTML 幻灯片导出为可编辑 PPTX，无需 Apryse；`html` 导出 HTML ZIP。`pdf` 和旧版标准 `pptx` 的用法不变。
- **下载文件**：用 `landppt_get_task(task_id)` 查询进度。任务完成后，`download_url` 可用同一账号的 API Key 或浏览器登录会话下载。需要免登录下载时，对 `html` 或 `pptx_client` 任务调用 `landppt_get_download(task_id, confirm=true)`。链接 15 分钟内有效，持有链接即可下载这一个文件；重新签发会使旧链接失效。
- **检索其他操作**：`landppt_search` / `landppt_describe` / `landppt_call` 可调用编辑、配图、讲稿、配音等接口（MCP 单次请求上限 4 MiB，大文件请使用网页或 REST 上传）。
- **权限与安全**：密钥继承账号权限（导出 MP4 与无人值守流程需要管理员权限）。删除项目、恢复版本、生成公开分享链接需传 `confirm=true`。
- **远程访问与 Helm**：默认仅接受本机 Host；远程部署请配置 HTTPS 并设置 `LANDPPT_MCP_HOSTS=ppt.example.com`（多域名逗号分隔，非标准端口需包含端口）。设置 `LANDPPT_ENABLE_MCP=false` 可关闭 MCP；Helm 默认关闭 MCP。

## 项目结构

```text
LandPPT/
├── src/
│   ├── landppt/          # FastAPI 主应用（api / web / services / database / core）
│   └── summeryanyfile/   # 文档解析与摘要工作流
├── frontend/             # Ant Design + Vite 前端源码
├── assets/screenshots/   # README 预览截图
├── deploy/               # 部署说明与运维配置
├── helm/                 # Helm Chart
├── docs/                 # 专项配置文档
├── tests/                # 单元与 UI 回归测试
├── docker-compose.yml    # 生产编排（Web + Worker + PG + Valkey + RustFS + Renderer）
└── docker-compose-dev.yaml
```

## 常见问题

**反向代理后图片链接仍指向 `localhost:8000`？**  
打开 `https://your-domain.com/ai-config`，在「应用配置 → 基础 URL (`BASE_URL`)」填写对外域名并保存。详见 [docs/base_url_configuration.md](docs/base_url_configuration.md)。

**升级后模板列表或模板包接口报 500？**  
检查应用日志和迁移 Job 日志，确认迁移 `019` 已完成；未完成请按 [数据库迁移](#数据库迁移) 手动执行。

**快速模式需要单独配置 Jev 吗？**  
不需要，默认可用现有 AI 模型或规则选择版式。如需独立决策模型，可在「系统配置 → 决策模型配置」中填写协议、端点 URL、模型和密钥并测试连接。

**源码或单容器部署如何启用 PPTX 模板包渲染？**  
需另行启动 [docker-compose-pptx-renderer.yaml](docker-compose-pptx-renderer.yaml)，让应用的 `LANDPPT_PPTX_RENDER_SPOOL` 指向与渲染器相同的共享目录，并确保容器用户读写权限一致。渲染器无需暴露 HTTP 端口。

**Fish Audio 讲解音频怎么配置？**  
在「生成参数 → TTS 语音合成 → Fish Audio」填写 API Key，再于编辑器讲解工具或无人值守设置中选择 Fish Audio（默认模型 `s2.1-pro-free`，音色 ID 可留空）。

## 贡献与赞助

欢迎通过 [Issues](https://github.com/sligter/LandPPT/issues) 反馈问题或提交 Pull Request（请遵循 Conventional Commits，如 `feat(outline): ...` / `fix(web): ...`）：

1. Fork 本仓库并创建分支（`git checkout -b feat/your-feature`）
2. 提交修改并运行相关 pytest 测试
3. 发起 Pull Request，附上验证命令；涉及 UI 或模板变更请附截图

如有赞助意向，请联系 [ai@yydsapp.com](mailto:ai@yydsapp.com) 或在 [Discussions](https://github.com/sligter/LandPPT/discussions) 交流。

[Linux Do](https://linux.do/) — 由开发者组成、面向开发者的社区。

## 许可证

本项目基于 [Apache License 2.0](LICENSE) 开源。可选的 Apryse 标准 PPTX 导出遵循其自身商业许可条款，启用前请自行确认合规。

<details>
<summary>Star History</summary>

[![Star History Chart](https://api.star-history.com/svg?repos=sligter/LandPPT&type=Date)](https://www.star-history.com/#sligter/LandPPT&Date)

</details>
