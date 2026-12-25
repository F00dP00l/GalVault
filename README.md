<div align="center">

# GalVault

**双端视觉小说 / Galgame 海报墙与本地联动管理系统**  
**Dual-End Visual Novel Poster Wall & Windows Local Launcher for NAS**

![Zero Dependencies](https://img.shields.io/badge/Python%20Dependencies-0%20(100%25%20Stdlib)-10b981)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-38bdf8)
![Docker & TrueNAS](https://img.shields.io/badge/TrueNAS%2024.10%2F25.04%2B-Ready-6366f1)
![Version 1.2](https://img.shields.io/badge/Release-v1.2-a855f7)
![License: MIT](https://img.shields.io/badge/License-MIT-f59e0b)

![GalVault Poster Wall Preview](./docs/poster_wall_preview.svg)

[简体中文](#-简体中文) · [English](#-english) · [🤖 AI Agent 自动整理手册 (`AGENT.md`)](./AGENT.md)

</div>

---

## 📖 简体中文

**GalVault** 是一套专为 **NAS（如 TrueNAS SCALE / Community Edition 24.10 & 25.04+、群晖、Unraid 或任意 Docker 主机）+ Windows PC** 设计的双端视觉小说 / Galgame 收藏管理与启动系统。

- **零第三方依赖**：服务端与 Windows 本机助手均采用 **100% 纯 Python 3.10+ 标准库** 编写，前端为纯原生 HTML5 / CSS3 / ES6，无任何 `pip`、`npm` 或外部 CDN 依赖，冷启动耗时 `< 0.5s`。
- **对游戏库严格只读**：服务端仅在 `00_Manager/` 目录内读写 SQLite 数据库与封面缓存，对所有归档目录严格只读。

> [!TIP]
> **🤖 想让你的 AI Agent 自动帮你完成全库整理与部署？**  
> 本仓库内置了完整的 [**`AGENT.md`（AI Agent 实战操作手册与一键提示词）**](./AGENT.md)。你可以直接将其交给 **Antigravity、Claude Code、Cursor、Codex、Gemini CLI** 等任意 AI 编程助手，让它按规范完成：只读盘点与压缩包魔数检测、**重命名前全量解压密码抢救**、引擎安全纯 ASCII 目录整理、Windows 逐一启动验活与自愈，以及 GalVault 双端部署与海报墙刮削（支持先审批方案再动文件）。

### ✨ 核心特性

- **双端统一视图（NAS 归档 + 本机已装）**：自动合并匹配 NAS 归档包与 Windows 本地已解压目录，清晰标注 `本机` / `NAS` / `双端` 状态、体积与可执行文件列表。
- **`.tgz` 大合集深度只读索引**：直接流式读取 `.tgz` 压缩包前 `512~2048` 字节的 GNU/USTAR/PAX tar 文件头，无需解压即可索引合集内每部作品的发售日、原始文件名与解压密码。
- **VNDB v2 + Bangumi v0 双源元数据刮削**：自动清洗版本号与后缀、优先匹配日文/中文标题、简介、社团、标签与评分，并将封面原子化缓存至本地；支持后台限速批量刮削与弹窗手动搜词纠错。
- **封面防社死模糊模式 (SFW Mode)**：一键全局高斯模糊，按住 `Alt` 悬停可临时清晰预览，弹窗内支持单张临时切换。
- **突破 Chromium PNA 限制的长轮询中继桥 (Long-Poll Relay Bridge)**：当通过局域网 HTTP (`http://<YOUR_NAS_IP>:8899`) 或手机/平板访问网页端时，Windows 本机助手主动与服务端建立出站长轮询通道，无需 HTTPS 证书即可实现远程一键启动、打开目录、同步清单与拉取解压。
- **Windows 本机智能解压与引擎自愈**：
  - 串行解压队列（Bandizip CLI / 7-Zip CLI / 系统内置 `tar.exe` 自动回退），自动校验 `max(2.5×归档大小, 10 GB)` 磁盘余量；
  - 强制纯 ASCII 英文目录名并自动剥离多余嵌套文件夹，彻底避免中文路径导致的引擎闪退；
  - **启动前自愈**：自动检测 Majiro 引擎崩溃日志并清理损坏的 `savedata/fc_*.fcd` 字体缓存（保留全部用户存档）；自动校验 Artemis 引擎 `.pfs.000` 连续分卷完整性；
  - **日区转区集成**：支持 Locale Emulator (`LEProc.exe`) 与 NTLEA (`ntleac.exe`) 一键转区启动。
- **🆕 v1.2 双向冷归档（`Local ⇄ NAS`）**：支持在网页端将本地通关或暂不游玩的作品一键打包为 UTF-8 ZIP 并原子上传回 NAS（预压缩引擎资源直存、文本/脚本快速压缩），归档前自动备份存档，经**尺寸 + 文件数 + CRC 解压三重校验**全部通过后才可选释放本机 SSD 空间，100% 保留元数据、游玩时长与云存档。
- **🆕 v1.2 自动游玩时长统计与云端存档同步**：Windows 助手通过零开销 Win32 `CreateToolhelp32Snapshot` 进程监控自动累计每部作品的游玩时长并切换 `未玩 → 游玩中`；退出时自动扫描游戏目录、`%APPDATA%\RenPy` 与 `AppData\LocalLow` 进行 SHA-256 去重云存档备份（NAS `00_Manager/saves/` 保留最近 15 个快照），一键恢复前自动创建 `_save_rollback.zip` 本地回滚点。
- **🆕 v1.2 多作合集包内透视与单部定向解压**：支持直接透视多作合集压缩包（`.zip`/`.tgz` 服务端原生解析，`.rar`/`.7z` 自动委托本机助手 CLI 解析）内的子目录与内层归档，无需解开整个大包即可一键仅提取目标单作至纯 ASCII 目录。
- **🆕 v1.2 VNDB 跨合集空间查重顾问（`空间查重`）**：严格只读分析三类空间占用——双端并存副本（可安全释放本机空间）、相同 `vndb_id` 多版本重复项、以及大合集包重叠关系，直观展示预计可回收 GB 与定位入口。
- **🆕 v1.2 可选 PBKDF2 访问口令锁与原生 Windows 系统托盘**：支持在网页端或通过 `GAL_PIN` 启用基于 PBKDF2-SHA256 的访问锁（含防爆破限速与 `X-Agent-Token` 助手鉴权）；Windows 助手内置纯 `ctypes` 零依赖系统托盘图标，悬停显示在线状态、磁盘余量与当前任务进度，右键快捷打开海报墙/本地目录/立即同步。

### 🏗️ 系统架构

```mermaid
flowchart LR
    Browser["浏览器 (PC / 手机 / 平板)<br/>http://&lt;YOUR_NAS_IP&gt;:8899"]
    subgraph NAS["NAS / Docker 容器 (python:3.12-slim)"]
        Server["server.py<br/>HTTP 服务 + Long-Poll Relay"]
        DB["SQLite (galvault.db)<br/>+ covers/ 封面缓存"]
        Scanner["scanner.py<br/>只读归档 & .tgz 头索引"]
        Scraper["scraper.py<br/>VNDB v2 + Bangumi v0"]
        Server --> DB
        Server --> Scanner
        Server --> Scraper
    end
    subgraph WinPC["Windows PC 本机"]
        Agent["agent.py (127.0.0.1:18765)<br/>主动出站长轮询 Relay Bridge"]
        Tools["Bandizip / 7-Zip / tar.exe<br/>LEProc / NTLEA · 引擎自愈"]
        LocalLib["本地游戏库<br/>C:\\Games\\VisualNovels"]
        Agent --> Tools
        Agent --> LocalLib
    end

    Browser <-->|"HTTP REST / SSE-like Poll"| Server
    Agent <-->|"Outbound Long-Poll<br/>/api/agent_bridge/*"| Server
    Agent -.->|"SMB 只读拉取归档<br/>\\\\nas.local\\games"| NAS
```

### 📂 推荐目录结构

NAS 游戏库（例如挂载在 `/mnt/tank/games`，容器内映射为 `/data/library`）：

```text
/mnt/tank/games/
├── 00_Index/                      # (可选) 手动索引与密码表
│   └── GAME_INDEX.md
├── 00_Manager/                    # GalVault 运行目录（仅此目录需写权限）
│   ├── server/                    # 复制本仓库 server/ 目录至此
│   ├── app_data/                  # 自动生成 galvault.db；可放置 library_seeds.json
│   ├── covers/                    # 自动缓存刮削封面 <id>.jpg
│   └── saves/                     # (v1.2) 自动云端存档快照 <save_key>/*.zip
├── 01_Mega_Collections/           # 多作合集 / .tgz 社团合集包
│   └── Key_Classics_Pack/
│       ├── CONTENTS_AND_PASSWORD.md  # (可选) 合集内容与密码缓存
│       ├── 001.tgz
│       └── 002.tgz
├── 02_Series/                     # 系列归档 (<SeriesName>/<Archive>)
│   └── Science_Adventure/
│       └── Steins_Gate.7z
├── 03_Single_Games/               # 单作压缩包
│   ├── CLANNAD_Full_Voice.7z
│   └── Rewrite_Plus.rar
└── 04_Tools_and_Media/            # (可选) 补丁、OST、工具等
```

### 🚀 快速部署指南

#### 1. 在 TrueNAS SCALE / Community Edition (24.10 / 25.04+) 上通过 YAML 部署

1. 将本仓库中的 `server/` 目录复制到 NAS 上的 `/mnt/tank/games/00_Manager/server/`（请将 `/mnt/tank/games` 替换为你实际的存储池路径）。
2. 登录 TrueNAS Web 后台 → **Apps** → **Discover Apps** → 右上角 **Install via YAML**（或 **Custom App**）。
3. **Application Name** 填写 `galvault`，粘贴根目录的 [docker-compose.yml](./docker-compose.yml) 并修改两处卷挂载路径：

```yaml
services:
  galvault:
    image: python:3.12-slim
    container_name: galvault
    restart: unless-stopped
    working_dir: /data/library/00_Manager/server
    command: ["python3", "-u", "server.py"]
    ports:
      - "8899:8899"
    environment:
      - TZ=Asia/Shanghai
      - GAL_ROOT=/data/library
      - GAL_APP_DATA=/app_data
      - GAL_COVERS_DIR=/data/library/00_Manager/covers
      - GAL_PORT=8899
    volumes:
      - /mnt/tank/games:/data/library
      - /mnt/tank/games/00_Manager/app_data:/app_data
```

4. 点击 **Save** 启动，浏览器访问 `http://<YOUR_NAS_IP>:8899` 即可使用。

#### 2. 离线 Docker 镜像构建（当 NAS 无法访问 Docker Hub 时）

如果你的 NAS 处于受限网络环境，无法直接拉取 `python:3.12-slim`，可以在任意一台可联网（或配置了代理）的电脑上运行内置脚本生成离线构建上下文：

```bash
python scripts/build_offline_image.py \
  --image library/python \
  --tag 3.12-slim \
  --arch amd64 \
  --out ./image_build
  # 如需代理可追加: --proxy http://127.0.0.1:8080
```

将生成的 `image_build/`（包含 `rootfs.tar` 与 `Dockerfile`）复制到 NAS 的 `/mnt/tank/games/00_Manager/image_build/`，随后取消 `docker-compose.yml` 中 `build:` 段的注释即可完全离线构建启动。

#### 3. 配置 Windows 本机助手 (`agent/`)

1. 将 `agent/` 目录复制到 Windows 电脑任意位置（需 Python 3.10+）。
2. 复制 `agent/config.example.json` 为 `agent/config.json`（首次运行 `agent.py` 时若不存在也会自动生成），按实际环境修改：

```json
{
  "host": "127.0.0.1",
  "port": 18765,
  "local_root": "C:\\Games\\VisualNovels",
  "nas_smb_root": "\\\\nas.local\\games",
  "server_url": "http://nas.local:8899",
  "bz_path": "C:\\Program Files\\Bandizip\\bz.exe",
  "sevenzip_path": "C:\\Program Files\\7-Zip\\7z.exe",
  "le_proc_path": "",
  "collection_folders": [],
  "agent_token": "",
  "enable_tray": true
}
```

3. 运行方式：
   - 调试/查看日志：双击 `agent/start_agent.bat`
   - 静默后台运行（无黑框，可加入 `shell:startup` 开机自启）：双击 `agent/start_agent_silent.vbs`
4. 助手启动后会自动扫描本地游戏库并同步到 NAS，网页端右上角指示灯会变为绿色 **“本机助手在线”**。

#### 4. 可选：自定义元数据种子与解压密码

为了保证代码仓库清洁与隐私安全，GalVault 不硬编码任何个人合集或密码。你可以通过以下任意方式在运行时注入：

- **JSON 配置文件（推荐）**：参考 `server/library_seeds.example.json`，在 `<APP_DATA_DIR>/library_seeds.json`（或 `packs_config.json`）中配置合集社团、本地子作品标题映射及归档密码（该文件已被 `.gitignore` 忽略）。
- **Markdown 索引文件**：在 `<GAL_ROOT>/00_Index/GAME_INDEX.md` 或各合集包内的 `CONTENTS_AND_PASSWORD.md` 中维护表格与密码。
- **文件名自动识别**：归档名包含 `_PW<密码>` 时自动提取。

### ⚙️ 环境变量说明

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `GAL_ROOT` | `/data/library` | NAS 游戏库根目录（容器内路径） |
| `GAL_APP_DATA` | `<GAL_ROOT>/00_Manager/app_data` | SQLite 数据库与可选 `library_seeds.json` 目录 |
| `GAL_COVERS_DIR` | `<GAL_ROOT>/00_Manager/covers` | 刮削封面本地缓存目录 |
| `GAL_SAVES_DIR` | `<GAL_ROOT>/00_Manager/saves` | 云端存档快照目录 (v1.2) |
| `GAL_SEEDS_FILE` | *(空)* | 可选：自定义种子/密码 JSON 文件的绝对路径 |
| `GAL_PORT` | `8899` | Web 服务监听端口 |
| `GAL_PIN` | *(空)* | 可选：初始访问口令（也可在网页端随时设置/清除，PBKDF2-SHA256 哈希存储） |
| `GAL_AGENT_TOKEN` | *(空)* | 可选：开启访问锁时用于校验本机助手 `X-Agent-Token` 的共享密钥 |
| `AUTO_SCAN_ON_BOOT` | `0` | 设为 `1` 时每次启动自动执行一次增量 NAS 扫描 |
| `HTTP_PROXY` / `HTTPS_PROXY` | *(空)* | 可选：供 VNDB / Bangumi 元数据刮削使用的代理 |

### 🔌 REST API 一览

#### 服务端 API (`:8899`)
- `GET /api/stats` — 获取库统计信息（总数、本机/NAS 数量与占用 GB、刮削进度）
- `GET /api/items` — 多条件搜索与筛选（支持 `q`, `location`, `item_type`, `play_status`, `favorite`, `scraped`, `parent_pack`, `sort`）
- `GET /api/items/<id>` — 获取单个条目完整详情
- `PATCH /api/items/<id>` — 更新标题、社团、密码、收藏、游玩状态或个人备注
- `POST /api/scan` — 触发只读 NAS 归档与 `.tgz` 深度扫描
- `POST /api/local/sync` — 接收 Windows 本机助手上传的本地库存清单并与 NAS 条目自动关联
- `POST /api/items/<id>/scrape` — 自动刮削单个作品（VNDB v2 + Bangumi v0）
- `GET /api/scrape/candidates?q=<keyword>` — 并行检索 VNDB 与 Bangumi 候选词条
- `POST /api/items/<id>/apply_candidate` — 应用手动选中的候选词条并下载封面
- `POST /api/scrape/batch` / `GET /api/scrape/status` / `POST /api/scrape/stop` — 后台限速批量刮削控制
- `GET /api/duplicates` — 只读空间查重报告（双端副本 / VNDB 同作多版本 / 合集包重叠）
- `GET|POST /api/items/<id>/subitems` — 透视多作合集压缩包内子作品列表
- `GET /api/items/<id>/saves` & `POST /api/saves/notify` — 查询/同步作品云端存档快照
- `POST /api/playtime/record` — 记录本机游玩时长并自动流转游玩状态
- `POST /api/archive/complete` — 记录 `Local → NAS` 冷归档完成状态并保留元数据
- `GET /api/auth/status` / `POST /api/auth/unlock` / `POST /api/auth/set_pin` / `POST /api/auth/logout` — PBKDF2 访问口令锁管理
- `POST /api/admin/reload` — 平滑热重载服务端进程
- `POST /api/agent_bridge/poll` & `/api/agent_bridge/result` — 本机助手出站长轮询桥接通道
- `GET|POST /api/agent_relay/api/*` — 浏览器同源中继控制通道

#### 本机助手 API (`127.0.0.1:18765` 或经 `/api/agent_relay`)
- `GET /api/ping` — 健康检查、版本号、路径、正在运行的游戏与目标盘剩余空间
- `GET /api/local` — 扫描本机游戏目录（不写入服务端）
- `GET /api/tasks` — 查询近期串行拉取/解压/冷归档任务进度
- `POST /api/sync` — 扫描本机并推送至 NAS 服务端
- `POST /api/launch` — 一键启动游戏（支持自愈、转区与退出后自动记时/备份存档）
- `POST /api/open_dir` — 在 Windows 资源管理器中打开游戏目录
- `POST /api/install` — 加入串行拉取与解压队列（支持 `sub_path` 单作定向提取与 ASCII 路径校验）
- `POST /api/archive_to_nas` — 加入 `Local → NAS` 冷归档队列（预备份存档 + 打包上传 + 三重校验）
- `POST /api/list_archive` — 解析压缩包或本地合集目录内的子作品结构
- `POST /api/saves/backup` & `POST /api/saves/restore` — 手动备份/一键恢复云端存档（恢复前自动生成本地回滚点）

### 🔒 隐私与开源安全自检

在提交代码或二次开发前，可运行内置审计脚本检查是否存在意外泄露的配置文件、数据库、日志或私网 IP：

```bash
python scripts/verify_no_pii.py --root .
# 如需校验个人敏感词，请将词表保存在仓库外部路径：
python scripts/verify_no_pii.py --root . --blocklist-file /path/outside/repo/my_blocklist.txt
```

---

## 📖 English

**GalVault** is a self-hosted, **zero-dependency** visual novel library manager and dual-end poster wall built for **NAS (TrueNAS SCALE / Community Edition 24.10 & 25.04+, Synology, Unraid, or any Docker host) + Windows PC**.

> [!TIP]
> **🤖 Want your AI Agent to organize your entire library & deploy GalVault automatically?**  
> Hand [**`AGENT.md` (AI Agent Playbook & Copy-Paste Prompt)**](./AGENT.md) directly to **Antigravity, Claude Code, Cursor, Codex, or Gemini CLI**. It guides your agent step-by-step through read-only auditing, pre-rename archive password harvesting, engine-safe pure-ASCII normalization, sequential Windows launch verification & self-healing, and full GalVault deployment — with a mandatory approval checkpoint before any file is moved or renamed.

### ✨ Key Highlights

- **100% Python 3.10+ Standard Library**: Zero third-party `pip` or `npm` packages on both Server and Windows Agent. Boots in under 0.5 seconds on official `python:3.12-slim`.
- **Strictly Read-Only Against Game Archives**: Only writes SQLite (`galvault.db`) and cover caches inside `00_Manager/`.
- **Deep `.tgz` Archive Indexing**: Peeks the first `512–2048` bytes of GNU/USTAR/PAX tar headers inside `.tgz` mega-packs without extracting gigabytes of archives.
- **Dual Metadata Scraping (VNDB Kana API v2 + Bangumi API v0)**: Automatic query cleaning, bilingual metadata merging, rate-limited background batch scraping, and interactive manual matching.
- **SFW Privacy Blur**: One-click global cover blur with `Alt`-hover temporary peek.
- **PNA-Proof Long-Poll Agent Relay Bridge**: Bypass Chromium's Private Network Access restrictions on LAN HTTP origins (`http://<YOUR_NAS_IP>:8899`) and control your Windows PC from any LAN browser, phone, or tablet.
- **Smart Windows Helper Agent**:
  - Automatic structural collection folder detection (`_Collection`, `_Pack`, `collection_folders`, or multi-subgame directory layout);
  - Serial pull & extract queue supporting **Bandizip CLI (`bz.exe`)**, **7-Zip CLI (`7z.exe`)**, and Windows built-in **`tar.exe`** with disk-space safety checks and pure-ASCII folder enforcement;
  - Pre-launch self-healing (Majiro corrupted font-cache cleanup on crash dump + Artemis `.pfs` split-volume verification);
  - Built-in **Locale Emulator (`LEProc.exe`)** and **NTLEA (`ntleac.exe`)** launch integration.
- **🆕 v1.2 Bidirectional `Local ⇄ NAS` Cold Archiving**: Pack finished local games into UTF-8 ZIP archives (hybrid `ZIP_STORED` for precompressed engine assets + `ZIP_DEFLATED` for scripts/text), auto-backup saves beforehand, upload atomically to NAS, run a **3-stage integrity check** (size, file count, CRC test), and optionally reclaim local SSD space while keeping 100% of metadata, playtime, and cloud saves.
- **🆕 v1.2 Auto Playtime Tracking & Cloud Save Backup/Restore**: Zero-overhead Win32 `CreateToolhelp32Snapshot` process monitoring automatically records playtime and updates `unplayed → playing`. On game exit, saves across game folders, `%APPDATA%\RenPy`, and `AppData\LocalLow` are SHA-256 deduplicated and backed up to `00_Manager/saves/` (up to 15 snapshots), with an automatic pre-restore `_save_rollback.zip` safety point.
- **🆕 v1.2 Multi-Game Archive Sub-Item Explorer & Selective Extraction**: Inspect multi-game archives (`.zip`/`.tgz` natively on Server, `.rar`/`.7z` via Windows Agent CLI) and selectively extract a single sub-game into a clean ASCII folder without unpacking the entire mega-pack.
- **🆕 v1.2 VNDB Duplicate & Space Advisor**: Strictly read-only audit surfacing dual-end copies, multi-version clusters sharing the same `vndb_id`, and overlapping collection packs with reclaimable GB estimates.
- **🆕 v1.2 Optional PBKDF2 PIN Lock & Native Win32 System Tray Icon**: Protect your library with a PBKDF2-SHA256 Access PIN (with rate limiting and `X-Agent-Token` agent auth) and manage the Windows Agent from a zero-dependency `ctypes` system tray icon with live tooltip and quick menu.

### 🚀 Quick Start

1. **Deploy the NAS Server**:
   Copy `server/` to `/mnt/tank/games/00_Manager/server/` on your NAS, adjust the volume paths in `docker-compose.yml`, and launch via TrueNAS **Apps → Install via YAML** or `docker compose up -d`.
2. **Offline Docker Build (Optional)**:
   If your NAS cannot access Docker Hub, run `python scripts/build_offline_image.py --out ./image_build` on an internet-connected machine, copy `image_build/` to your NAS, and uncomment the `build:` block in `docker-compose.yml`.
3. **Start the Windows Local Agent**:
   Copy `agent/config.example.json` to `agent/config.json`, configure `local_root`, `nas_smb_root`, and `server_url`, then run `agent/start_agent.bat` (or `agent/start_agent_silent.vbs` for silent background startup).
4. **Optional Seeds & Archive Passwords**:
   Copy `server/library_seeds.example.json` to `<APP_DATA_DIR>/library_seeds.json` (gitignored) to define optional pack metadata, local sub-game title mappings, or archive passwords.

### 📄 License

Released under the [MIT License](./LICENSE).
