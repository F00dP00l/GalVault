<div align="center">

# GalVault AI Agent Playbook (`AGENT.md`)

**让你的 AI 编程助手（Antigravity / Claude Code / Cursor / Codex / Gemini CLI 等）一键规范整理本机 + NAS 视觉小说库并部署 GalVault**  
**Turnkey Playbook for AI Coding Agents to Audit, Organize, Verify, and Deploy a Dual-End Visual Novel Library with GalVault**

[简体中文手册](#-简体中文-ai-agent-操作手册) · [English Playbook](#-english-ai-agent-playbook)

</div>

---

> [!IMPORTANT]
> **给 AI Agent 的第一条指令 / First Directive for AI Agents**  
> 在移动、重命名、解压或删除任何用户文件之前，**必须**先只读完成 **Phase 0（盘点、文件头检测与密码提取）**，并输出完整的 **Phase 1（整理方案与异常报告）**，**暂停等待用户明确确认**后再执行任何写操作。

---

## 📖 简体中文 AI Agent 操作手册

### 1. 一键复制给你的 AI Agent 的提示词

将下方提示词中的尖括号 `<...>` 替换为你自己的路径与地址，直接发送给你的 AI 助手（Antigravity、Claude Code、Cursor、Codex、Gemini CLI 等）：

```text
请先完整阅读本仓库根目录的 AGENT.md，然后严格按照其中的《核心安全铁律》和 Phase 0 ~ Phase 4 执行我的视觉小说 / Galgame 双端库整理与 GalVault 部署任务。

我的环境信息如下：
- Windows 本机游戏目录：<例如 C:\Games\VisualNovels 或 E:\VisualNovels>
- 非游戏视频/媒体迁出目录：<例如 D:\Media\Videos>
- NAS 游戏库 SMB / 挂载路径：<例如 \\<YOUR_NAS_HOST>\games 或 /mnt/tank/games>
- GalVault Web 服务目标地址：<例如 http://<YOUR_NAS_IP>:8899>
- 本机已安装的解压/转区工具（如有）：<例如 Bandizip / 7-Zip / Locale Emulator / NTLEA 路径，或留空自动检测>

强制要求：
1. 先以严格只读方式完成 Phase 0 盘点、压缩包魔数检测、.tgz 头部目录读取与解压密码抢救提取；
2. 输出 Phase 1 的完整重命名对照表、密码台账、媒体迁出清单和异常归档报告后，必须暂停等待我审核批准，严禁未经确认直接移动、重命名或删除文件；
3. 批准后再依次执行 Phase 2（引擎安全纯 ASCII 重命名）、Phase 3（逐一自动启动验活与引擎自愈）以及 Phase 4（部署 GalVault 服务端/本机助手与海报墙刮削）。
```

---

### 2. 核心安全铁律（AI Agent 不可违反的硬约束）

1. **先审计与提案，后修改（Plan-First Checkpoint）**
   - 任何写入、移动、重命名、重打包或删除操作之前，必须先完成只读盘点，向用户呈现完整的变更表与异常项并获得批准。
2. **严格隔离本机与 NAS 边界，严守磁盘空间红线**
   - **禁止跨端迁移**：不要把本机已安装的游戏私自挪到 NAS，也不要在检查完仅存于 NAS 的归档后把解压残留留在本机磁盘。
   - **空间预算与串行暂存**：任何需要临时复制或解压检查的操作，必须先校验目标盘可用空间满足 `free_space >= max(2.5 × archive_size, 15 GB)`（GalVault `agent.py` 运行时同样强制校验 `max(2.5 × archive_size, 10 GB)`）；每次仅串行处理单个归档，结束后（无论成功或报错）立即清理 `_tmp_*` 临时目录。
3. **重命名前必须先提取并持久化全部解压密码（致命陷阱！）**
   - 用户收藏的目录名或压缩包文件名中经常直接附带解压密码（如 `[密码example_pw_123]`、`解压码1234`、`_PWexample_pw_123`），或写在同目录 `.txt` / `.md` 说明文档里。
   - **在将任何目录或归档改为纯 ASCII/罗马音之前**，Agent 必须完成全量密码搜集，并探测归档加密标记，把所有密码提前写入：
     - `<GAL_ROOT>/00_Index/GAME_INDEX.md`
     - `<APP_DATA_DIR>/library_seeds.json`（参考 `server/library_seeds.example.json`，已被 `.gitignore` 忽略）
     - 以及按需在归档名保留 `_PW<token>` 后缀，或通过 `PATCH /api/items/<id>` 写入数据库 `password` 字段。
   - 严禁在清洗文件名时丢失任何一条密码！
4. **物理磁盘 100% 纯 ASCII，中文标题与封面仅限海报墙（Poster-Only Localization）**
   - 所有物理磁盘上的游戏目录名、系列目录名、归档文件名必须严格满足 `^[A-Za-z0-9_.-]+$`，从根源杜绝日系老引擎（Shift-JIS / CP932）因中文或全角路径闪退、乱码、读档失败。
   - 中文标题（`title_cn`）、日文原名（`title_jp`）和本地缓存封面（`00_Manager/covers/<id>.jpg`）仅在 GalVault 海报墙视图与 SQLite 元数据中展示；列表视图与磁盘路径始终保持原始纯 ASCII 名称。

---

### 3. 分阶段执行手册（Phase 0 ~ Phase 4）

#### Phase 0 — 只读盘点、文件头检测与密码抢救

1. **本机目录三维分类**
   - **已安装游戏**：包含 `.exe`、`.xp3`（Kirikiri）、`.pfs`（Artemis）、`.arc` / `.pac`、`<ExeStem>_Data/`（Unity）、`savedata/` 等游戏文件。
   - **非游戏纯视频/媒体目录**：仅包含 `.mp4` / `.mkv` / `.avi` / `.wmv` / `.flac` / `.mp3` 等媒体文件、不含任何游戏可执行文件或引擎资源 → 标记为待迁出至用户视频目录（如 `D:\Media\Videos`）。
   - **工具目录**：解压工具、转区工具（NTLEA / Locale Emulator）、GalVault 本机助手等 → 统一归位至 `<LOCAL_ROOT>/_Tools/`（`agent.py` 会自动忽略 `_Tools` 目录）。
2. **NAS 归档只读魔数检测与伪装后缀修正**
   - 仅读取每个归档文件前 `16` 字节魔数，禁止盲目全量解压：
     - `50 4B 03 04`（或 `50 4B 05 06` / `50 4B 07 08`）→ **ZIP**
     - `52 61 72 21 1A 07 00` / `52 61 72 21 1A 07 01 00` → **RAR4 / RAR5**
     - `37 7A BC AF 27 1C` → **7z**
     - `1F 8B` → **GZIP / `.tgz`**
   - 识别被网盘防和谐改名的伪装扩展名（例如 `.rarar` → `.rar`、`.7zz` → `.7z`、`.zi` → `.zip`，或头部实为 `7z`/`RAR` 的假 `.mp4`），将其列入 Phase 1 修复提案。
3. **`.tgz` 大合集流式文件头索引与多作归档子项透视（无需盲目全量解压）**
   - 对于数十 GB 的 `.tgz` 合集（如 `Key_Classics_Pack/001.tgz`、`002.tgz`），使用 Python 标准库 `gzip.open(..., "rb")` 仅流式读取前 `512–2048` 字节 tar 文件头，解析标准 `USTAR`、GNU `././@LongLink` 与 `PAX` 扩展头中的真实内部归档名与发售日，生成该合集目录下的 `CONTENTS_AND_PASSWORD.md` 索引缓存（GalVault `server/scanner.py` 会原生优先读取此文件）。
   - **多作大包处理建议（v1.2 定向选解 vs. 物理拆分）**：遇到包含多部独立作品的巨型压缩包（如 `Key_Classics_Pack.zip` / `.7z` / `.rar`）时，可优先利用 GalVault v1.2 的 **包内子作品透视与定向提取**（`GET /api/items/<id>/subitems` + `POST /api/install` 传入 `sub_path`）实现“按需只解压单部作品”，无需在本机释放几十 GB 临时空间；若用户明确希望按单作独立维护或在海报墙中分别展示每部子作，则可在 Phase 1 提案中建议按磁盘预算逐一拆分为纯 ASCII 单作归档后再经 `7z t` / `bz t` 校验入库。
4. **全量密码提取与加密标志验证**
   - 扫描文件名、父目录名、伴随 `.txt` / `.md` 文本中的密码模式（`密码`、`解压码`、`提取码`、`password`、`pw`、`_PW<token>`）。
   - 使用 `7z l -slt <archive>` 或 `bz l <archive>`（或解析 ZIP General Purpose Bit Flag 第 0 位）确认归档是否加密；若已加密但尚未提取到密码，在 Phase 1 报告中标红提醒用户补充。
5. **跨目录 / 跨归档错位文件排查与修复**
   - 核对分卷归档（`.part1.rar` / `.7z.001`）与引擎资源分卷（如 Artemis 引擎 `Rewrite.pfs.000`、`Rewrite.pfs.002` 缺少 `.pfs.001`）是否存在缺号或错打包进相邻压缩包的情况。
   - 如发现错位分卷：在满足磁盘预算的临时目录中补齐并重打包后，**必须先运行 `7z t <archive>` 或 `bz t <archive>` 全量完整性测试通过**，才可替换原归档。

---

#### Phase 1 — 标准目录规范与用户审批提案

在执行任何修改前，向用户展示基于以下标准结构的完整整理方案，并**暂停等待审批**：

**本机标准目录结构（示例：`C:\Games\VisualNovels`）**

```text
C:\Games\VisualNovels\
├── CLANNAD_Full_Voice\               # 单作纯 ASCII 目录
├── Steins_Gate\
├── Rewrite_Plus\
├── Key_Classics_Collection\          # 社团/系列合集（_Collection 或 _Pack 后缀可被 agent.py 自动识别）
│   ├── Little_Busters_EX\
│   └── White_Album_2\
└── _Tools\                           # 工具目录（agent.py 自动跳过）
    ├── GalVault_Agent\
    ├── NTLEA\
    └── Locale_Emulator\
```

**NAS 标准目录结构（示例：`\\<YOUR_NAS_HOST>\games` 或 `/mnt/tank/games`）**

```text
/mnt/tank/games/
├── 00_Index/
│   └── GAME_INDEX.md                 # 全库本机/NAS 对照表与密码台账
├── 00_Manager/                       # GalVault 唯一写权限目录
│   ├── server/
│   ├── app_data/                     # galvault.db + 可选 library_seeds.json
│   ├── covers/                       # 刮削封面缓存 <id>.jpg
│   └── saves/                        # (v1.2) 云端存档快照 <save_key>/*.zip
├── 01_Mega_Collections/              # 多作合集 / .tgz 社团合集
│   └── Key_Classics_Pack/
│       ├── CONTENTS_AND_PASSWORD.md
│       ├── 001.tgz
│       └── 002.tgz
├── 02_Series/                        # 系列作品归档 (<Series>/<Archive>)
│   └── Science_Adventure/
│       └── Steins_Gate.7z
├── 03_Single_Games/                  # 单作归档
│   ├── CLANNAD_Full_Voice.7z
│   └── Fate_Stay_Night_PWexample_pw_123.rar
└── 04_Tools_and_Media/               # 补丁、OST、工具等
```

**Phase 1 必须提交给用户的 4 张清单：**
1. **重命名与归类对照表**：原路径 → 目标纯 ASCII 路径 → 中文/日文元数据备注；
2. **密码台账确认表**：归档路径 → 是否加密 → 已提取密码（缺密码项高亮）；
3. **非游戏媒体迁出表**：待移动到 `D:\Media\Videos` 的纯视频目录清单；
4. **异常归档与修复计划**：伪装后缀、损坏/缺卷归档及修复方案。

---

#### Phase 2 — 引擎安全的纯 ASCII / 罗马音重命名规则

获得用户批准后执行重命名，**严格遵守以下红线**：

1. **剥离多余中文外层套娃目录**
   - 例如：`CLANNAD_Full_Voice\CLANNAD全语音汉化硬盘版\CLANNAD.exe` → 将内容上提至 `CLANNAD_Full_Voice\CLANNAD.exe`，删除空中文外层目录。
2. **严禁重命名的引擎内部绑定文件/目录（NEVER RENAME）**
   - **Unity 引擎**：`<ExeStem>_Data/` 必须与 `<ExeStem>.exe` 保持逐字节完全一致！修改任一方都会导致游戏直接无法启动。
   - **Kirikiri / Siglus / Majiro / BGI / Artemis / CatSystem2 / Yu-Ris**：**绝不重命名**游戏根目录内部的引擎数据与配置，包括但不限于：
     - `data.xp3`、`*.xp3`、`*.pfs`、`*.pfs.000`、`Rio.arc`、`Scene.pck`、`*.pac`、`*.int`、`Gameexe.dat`、`config.tjs`、`savedata/`、`plugin/`、`*.dll`。
   - **多卷压缩包主干名**：同一套分卷必须保持完全相同的文件名前缀（如 `White_Album_2.part1.rar` + `White_Album_2.part2.rar`，或 `Fate_Stay_Night.7z.001` + `Fate_Stay_Night.7z.002`）。
3. **Phase 2 完成校验**
   - 校验所有顶层游戏目录与归档名均符合正则 `^[A-Za-z0-9_.-]+$`；
   - 确认 Phase 0 搜集的每一条密码均已写入 `00_Index/GAME_INDEX.md` 和 `<APP_DATA_DIR>/library_seeds.json`。

---

#### Phase 3 — Windows 本机逐一自动启动验活与引擎自愈

对本机每一个游戏目录**按顺序逐一**进行自动化启动冒烟测试（禁止并发启动，避免全屏焦点冲突、音频抢占与 DirectX 争用）：

1. **自动化验活流程（Win32 `EnumWindows` + `#32770` 报错弹窗捕获）**
   - 以 `cwd = os.path.dirname(exe_path)` 启动候选 `.exe`，监控进程存活 `5–8` 秒。
   - 通过 `ctypes.windll.user32.EnumWindows` 遍历该进程（及其子进程）创建的顶层窗口：
     - 若发现正常渲染窗口（非 `#32770`、尺寸合理）且进程稳定存活 → 判定 **PASS**；
     - 若检测到 Win32 对话框类 **`#32770`**（常见于缺 DLL、Shift-JIS 乱码报错、资源损坏或 DRM 拦截），提取弹窗标题与子控件文本（`EnumChildWindows` + `GetWindowTextW`）记录根因；
     - 每次测试结束仅精准关闭该测试启动的 PID / 进程树，**绝不误杀用户正在运行的其他程序**。

   参考验证片段（纯 Python 标准库）：

   ```python
   import ctypes, ctypes.wintypes as wt

   user32 = ctypes.windll.user32
   WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

   def inspect_pid_windows(target_pids: set[int]) -> list[tuple[str, str]]:
       results = []
       def _cb(hwnd, _lparam):
           if not user32.IsWindowVisible(hwnd):
               return True
           pid = wt.DWORD()
           user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
           if pid.value in target_pids:
               cls_buf = ctypes.create_unicode_buffer(256)
               txt_buf = ctypes.create_unicode_buffer(512)
               user32.GetClassNameW(hwnd, cls_buf, 256)
               user32.GetWindowTextW(hwnd, txt_buf, 512)
               results.append((cls_buf.value, txt_buf.value))
           return True
       user32.EnumWindows(WNDENUMPROC(_cb), 0)
       return results  # 若出现 cls == "#32770"，立即读取其子控件静态文本排查报错
   ```

2. **四大实战根因修复与 GalVault `agent.py` 内置守护**
   - **① 可执行文件智能排序（与 `agent.py` `_rank_exe` 对齐）**：
     - 优先级由高到低：独立汉化启动器（`_chs` / `_cn` / `_gb` / `_cht` / `汉化`） > `_ai` > `*_crack.exe` > 游戏专属主程序 > 通用引擎二进制（`SiglusEngine.exe`、`cs2.exe`、`BGI.exe`、`advhd.exe`、`cmvs32.exe`、`rio.exe`） > DRM/安装壳（`PlayDRM` 的 `startup.exe`、`setup.exe`、`bootmenu.exe`、`launch.exe`）。
     - 自动排除卸载程序、运行库与修复器：`unins*`、`DXSETUP`、`vcredist`、`UnityCrashHandler`、`config`、`setting`、`patch`。
   - **② Kirikiri / Shift-JIS (`CP932`) 日区转区崩溃修复**：
     - 若在中文 Windows 下报乱码/脚本找不到文件，部署**纯 ASCII 路径**的 **NTLEA**（`ntleac.exe <full_exe_path> C932 L1041`，注意启动时必须设 `cwd = os.path.dirname(ntleac.exe)`）或 **Locale Emulator**（`LEProc.exe`，若存在 `<exe>.le.config` 则用 `LEProc.exe -run <exe>`）。
     - 在 `agent/config.json` 中配置 `le_proc_path`；也可在需要固定转区的游戏旁放置 `<exe>.le.config`，`agent.py` 会自动触发转区启动。
   - **③ Majiro 引擎 `0xC0000005` 字体缓存损坏自愈**：
     - 当游戏根目录产生 `<exe>-up.txt` 崩溃日志或报 `0xC0000005` 访问冲突时，删除 `savedata/fc_*.fcd` 损坏字体缓存，**严格保留所有 `.sav` / `.mss` 玩家存档**（`agent.py` 的 `_prelaunch_self_heal` 已内置此自愈逻辑）。
   - **④ Artemis 引擎 `.pfs` 分卷完整性校验**：
     - 启动前核对 `<stem>.pfs` 与 `<stem>.pfs.000 .. .pfs.00N` 是否连续无缺号；若缺失，回溯 Phase 0 归档定位补齐（`agent.py` 同样会在启动前自动校验并给出缺失分卷精确提示）。

---

#### Phase 4 — GalVault 双端部署与海报墙元数据/封面丰富化

1. **部署 NAS 服务端 (`server/`)**
   - 将仓库 `server/` 复制至 `<NAS_ROOT>/00_Manager/server/`，修改 `docker-compose.yml` 中的卷挂载后，在 TrueNAS SCALE / Community Edition（**Apps → Install via YAML**）或任意 Docker 主机启动。
   - **无 Docker Hub 访问场景**：在可联网机器运行：
     ```bash
     python scripts/build_offline_image.py --image library/python --tag 3.12-slim --arch amd64 --out ./image_build
     # 如需代理可追加: --proxy http://127.0.0.1:8080
     ```
     将生成的 `image_build/` 复制到 NAS 的 `00_Manager/image_build/` 并启用 `docker-compose.yml` 中的 `build:` 段离线构建。
2. **配置 Windows 本机助手 (`agent/`)、系统托盘与开机静默自启**
   - 复制 `agent/config.example.json` 为 `agent/config.json`，填写 `local_root`、`nas_smb_root`、`server_url`、`bz_path`/`sevenzip_path`、`le_proc_path`、可选 `collection_folders`、以及 `enable_tray: true`（纯 `ctypes` 原生 Windows 系统托盘图标，右键快捷打开海报墙/目录/同步）和可选 `agent_token`（开启访问锁时与服务端 `GAL_AGENT_TOKEN` 对齐）。
   - 将 `agent/start_agent_silent.vbs` 的快捷方式放入 Windows 启动目录（按 `Win+R` 输入 `shell:startup`，对应 `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`）。
   - 启动后，本机助手会主动通过出站长轮询中继桥（`/api/agent_bridge/poll`）连接 NAS 服务端，突破 Chromium 局域网 HTTP 的 PNA 限制，网页右上角指示灯变绿即表示就绪。
3. **导入种子、触发双端扫描、海报墙刮削与 v1.2 日常运维能力**
   - 将 Phase 0/2 生成的密码与标题映射写入 `<GAL_ROOT>/00_Index/GAME_INDEX.md` 及 `<APP_DATA_DIR>/library_seeds.json`。
   - 依次调用（或在网页端点击）：
     1. `POST http://<YOUR_NAS_IP>:8899/api/scan`（只读扫描 NAS 归档与 `.tgz` 头部）
     2. `POST http://127.0.0.1:18765/api/sync`（推送本机已装游戏与可执行文件清单）
     3. `POST http://<YOUR_NAS_IP>:8899/api/scrape/batch`（VNDB v2 + Bangumi v0 双源限速刮削，封面自动缓存至 `00_Manager/covers/<id>.jpg`）
   - 对未自动命中或需微调的作品，使用 `GET /api/scrape/candidates?q=<keyword>` + `POST /api/items/<id>/apply_candidate` 或 `PATCH /api/items/<id>` 精准补全。
   - **v1.2 进阶运维工作流**：
     - **双向冷归档 (`Local ⇄ NAS`)**：本机通关作品可在详情弹窗通过 `POST /api/archive_to_nas` 自动预备份存档、打包 UTF-8 ZIP 上传回 NAS，经尺寸/文件数/CRC 三重校验通过后释放本地空间并 100% 保留元数据与时长；
     - **自动时长统计与云端存档同步**：通过 GalVault 启动的游戏会自动基于 Win32 `CreateToolhelp32Snapshot` 追踪游玩时长并在退出时 SHA-256 去重备份存档至 `00_Manager/saves/`（支持随时在弹窗一键回滚恢复）；
     - **VNDB 空间查重顾问**：刮削完成后点击顶栏 `空间查重`（`GET /api/duplicates`）以只读方式审查双端并存副本、同 `vndb_id` 多版本重复项及合集包重叠；
     - **可选访问口令锁**：可在顶栏 `访问锁` 或环境变量 `GAL_PIN` 启用 PBKDF2-SHA256 访问保护。
4. **最终交付验收清单**
   - 所有本机与 NAS 物理路径 100% 纯 ASCII，所有本机游戏均完成 Phase 3 启动验活；
   - `00_Index/GAME_INDEX.md` 与 `library_seeds.json` 完整保存了全部加密归档密码；
   - 海报墙视图清晰展示中文标题与本地缓存封面，列表视图与磁盘仍保持纯 ASCII；
   - 若用户基于本仓库做了二次开发并准备提交 Git，运行 `python scripts/verify_no_pii.py --root .` 确保 `0 findings`。

---

## 📖 English AI Agent Playbook

### 1. Copy-Paste Prompt for Your AI Agent

Fill in the placeholders `<...>` below and paste the prompt directly into your AI coding agent (Antigravity, Claude Code, Cursor, Codex, Gemini CLI, etc.):

```text
Please read AGENT.md at the repository root in full, then follow its Core Safety Invariants and Phase 0 through Phase 4 to organize my dual-end Visual Novel library and deploy GalVault.

My environment:
- Windows local game folder: <e.g., C:\Games\VisualNovels or E:\VisualNovels>
- Non-game video/media destination folder: <e.g., D:\Media\Videos>
- NAS SMB / mount path: <e.g., \\<YOUR_NAS_HOST>\games or /mnt/tank/games>
- GalVault Web URL: <e.g., http://<YOUR_NAS_IP>:8899>
- Installed extractors / locale wrappers (optional): <e.g., Bandizip / 7-Zip / Locale Emulator / NTLEA paths, or leave blank to auto-detect>

Hard requirements:
1. Run Phase 0 strictly read-only first (inventory, archive magic-byte inspection, .tgz header peeking, and pre-rename password harvesting).
2. Present the complete Phase 1 proposal (rename table, password ledger, media moves, archive anomaly report) and STOP for my explicit approval before moving, renaming, or deleting any file.
3. After approval, execute Phase 2 (engine-safe ASCII/Romaji renaming), Phase 3 (sequential automated launch verification & engine self-healing), and Phase 4 (GalVault server/agent deployment & Poster Wall metadata/cover enrichment).
```

---

### 2. Core Safety Invariants (Hard Constraints)

1. **Plan-First Checkpoint**
   - Always execute Phase 0 read-only and present the complete rename/classification table + anomaly report for user confirmation before mutating any file.
2. **Strict Local-vs-NAS Boundary & Disk-Space Guard**
   - Never migrate locally installed games onto the NAS, and never leave NAS-only archives unpacked on local disk after inspection.
   - Any temporary staging or extraction MUST verify `free_space >= max(2.5 * archive_size, 15 GB)` (`agent.py` also enforces `max(2.5 * archive_size, 10 GB)` at runtime), run serially one archive at a time, and immediately delete temporary `_tmp_*` staging folders on completion or failure.
3. **Pre-Rename Password Extraction & Encryption Verification (Critical Trap)**
   - Users frequently embed extraction passwords directly inside folder/archive filenames (e.g., `[PW_example_pw_123]`, `[密码example_pw_123]`, `_PWexample_pw_123`) or companion `.txt` / `.md` notes.
   - **BEFORE renaming any archive or directory to ASCII/Romaji**, the agent MUST harvest every password, verify encryption flags in archive headers, and persist all passwords into:
     - `<GAL_ROOT>/00_Index/GAME_INDEX.md`
     - `<APP_DATA_DIR>/library_seeds.json` (modeled on `server/library_seeds.example.json`, gitignored)
     - plus optionally preserving a `_PW<token>` suffix on encrypted archives or writing the `password` field via `PATCH /api/items/<id>`.
   - Zero passwords may ever be lost during filename normalization.
4. **Poster-Only Localization**
   - All physical directories and archives MUST remain strictly pure ASCII/Romaji matching `^[A-Za-z0-9_.-]+$` so legacy Japanese/Shift-JIS (`CP932`) engines never crash on CJK or full-width paths.
   - Localized titles (`title_cn`, `title_jp`) and locally cached cover art (`00_Manager/covers/<id>.jpg`) live exclusively inside GalVault's database and Poster Wall view, while List View and disk paths stay raw ASCII.

---

### 3. Phase-by-Phase Execution Playbook

#### Phase 0 — Read-Only Inventory, Header Inspection & Password Harvesting

1. **Classify Local Folders**
   - **Installed Games**: contain `.exe`, `.xp3` (Kirikiri), `.pfs` (Artemis), `.arc` / `.pac`, `<ExeStem>_Data/` (Unity), `savedata/`, etc.
   - **Non-Game Pure Video/Media Folders**: contain only `.mp4` / `.mkv` / `.avi` / `.wmv` / `.flac` / `.mp3` with zero game executables or engine data → propose moving to the user's media directory (e.g., `D:\Media\Videos`).
   - **Utility Tools**: archive CLIs, locale wrappers (`NTLEA`, `Locale Emulator`), and the GalVault agent → keep under `<LOCAL_ROOT>/_Tools/` (ignored by `agent.py`).
2. **Inspect NAS Archives Without Full Extraction**
   - Verify magic bytes (first `16` bytes):
     - `50 4B 03 04` (or `50 4B 05 06` / `50 4B 07 08`) → **ZIP**
     - `52 61 72 21 1A 07 00` / `52 61 72 21 1A 07 01 00` → **RAR4 / RAR5**
     - `37 7A BC AF 27 1C` → **7z**
     - `1F 8B` → **GZIP / `.tgz`**
   - Flag obfuscated extensions (e.g., `.rarar` → `.rar`, `.7zz` → `.7z`, `.zi` → `.zip`, or fake `.mp4` files with a `7z`/`RAR` header) for repair in Phase 1.
3. **Stream `.tgz` Mega-Pack Tar Headers & Handle Multi-Game Archives Smartly**
   - For multi-GB `.tgz` collections (e.g., `Key_Classics_Pack/001.tgz`, `002.tgz`), stream only the first `512–2048` bytes via Python's `gzip.open(..., "rb")` to parse `USTAR`, GNU `././@LongLink`, and `PAX` headers. Record inner filenames and passwords into `CONTENTS_AND_PASSWORD.md` inside the pack folder (automatically read by `server/scanner.py`).
   - **Multi-Game Archive Recommendation (v1.2 Selective Extraction vs. Splitting)**: When encountering multi-game mega-archives (e.g., `Key_Classics_Pack.zip` / `.7z` / `.rar`), prefer GalVault v1.2's **Sub-Item Explorer & Selective Extraction** (`GET /api/items/<id>/subitems` + `POST /api/install` with `sub_path`) to pull a single title on demand without unpacking tens of gigabytes locally. Only propose physically splitting a mega-archive into standalone pure-ASCII archives in Phase 1 when the user wants every title indexed as an independent Poster Wall card (and always verify each split archive with `7z t` / `bz t` before removing the original).
4. **Harvest Passwords & Check Encryption Flags**
   - Extract password hints from filenames, parent folders, and companion `.txt` / `.md` notes.
   - Check actual encryption flags via `7z l -slt <archive>`, `bz l <archive>`, or ZIP bit-0 flags; highlight any encrypted archive missing a known password in the Phase 1 report.
5. **Detect & Repair Misplaced Cross-Folder / Cross-Archive Files**
   - Audit multi-volume archives (`.part1.rar`, `.7z.001`) and split engine archives (e.g., Artemis `Rewrite.pfs.000` and `Rewrite.pfs.002` missing `.pfs.001` because it was mistakenly packed into another folder/archive).
   - When repairing/repacking inside a space-checked temporary directory, **always run `7z t <archive>` or `bz t <archive>` to verify 100% integrity** before replacing the original archive.

---

#### Phase 1 — Standard Directory Taxonomy & User Approval Proposal

Present the proposed structure and **STOP for explicit user approval** before any mutation:

- **Local Layout (`C:\Games\VisualNovels`)**:
  - `<LOCAL_ROOT>/<Romaji_Game_Name>` (e.g., `CLANNAD_Full_Voice`, `Steins_Gate`, `Rewrite_Plus`)
  - `<LOCAL_ROOT>/<Studio_or_Series>_Collection/<SubGame_Romaji>` (e.g., `Key_Classics_Collection/Little_Busters_EX`, `Key_Classics_Collection/White_Album_2` — `_Collection` / `_Pack` suffixes are auto-detected by `agent.py`)
  - `<LOCAL_ROOT>/_Tools/` (extractors, locale wrappers, GalVault agent)
- **NAS Layout (`\\<YOUR_NAS_HOST>\games` or `/mnt/tank/games`)**:
  - `00_Index/GAME_INDEX.md`
  - `00_Manager/` (`server/`, `app_data/`, `covers/`, `saves/`)
  - `01_Mega_Collections/<Pack_Name>/` (e.g., `Key_Classics_Pack/001.tgz` + `CONTENTS_AND_PASSWORD.md`)
  - `02_Series/<Series_Name>/` (e.g., `Science_Adventure/Steins_Gate.7z`)
  - `03_Single_Games/` (e.g., `CLANNAD_Full_Voice.7z`, `Fate_Stay_Night_PWexample_pw_123.rar`)
  - `04_Tools_and_Media/`
- **Required Approval Deliverables**:
  1. Full old → new ASCII rename & classification table;
  2. Complete password ledger (highlighting any missing passwords);
  3. Non-game media move list (`D:\Media\Videos`);
  4. Archive anomaly & repair plan (obfuscated extensions, missing split volumes).

---

#### Phase 2 — Engine-Safe ASCII/Romaji Renaming Rules (What NEVER to Rename)

1. **Unwrap Redundant CJK Outer Wrapper Folders**
   - Flatten nested single-child wrapper folders (e.g., `CLANNAD_Full_Voice\中文包装目录\CLANNAD.exe` → `CLANNAD_Full_Voice\CLANNAD.exe`).
2. **Strict "NEVER RENAME" Internal Engine Blacklist**
   - **Unity**: `<ExeStem>_Data/` MUST match `<ExeStem>.exe` byte-for-byte.
   - **Kirikiri / Siglus / Majiro / BGI / Artemis / CatSystem2 / Yu-Ris**: NEVER rename internal engine archives, scripts, plugins, or save folders (`data.xp3`, `*.pfs`, `*.pfs.000`, `Rio.arc`, `Scene.pck`, `*.pac`, `Gameexe.dat`, `config.tjs`, `savedata/`, `plugin/`, `*.dll`).
   - **Multi-Volume Archives**: All parts MUST share an identical stem (`White_Album_2.part1.rar` + `White_Album_2.part2.rar`, or `Fate_Stay_Night.7z.001` + `Fate_Stay_Night.7z.002`).
3. **Post-Rename Audit**
   - Verify every top-level game folder and archive matches `^[A-Za-z0-9_.-]+$` and that every password from Phase 0 is safely persisted in `00_Index/GAME_INDEX.md` and `<APP_DATA_DIR>/library_seeds.json`.

---

#### Phase 3 — Sequential Automated Launch Verification & Engine Self-Healing (Windows)

Launch-test every local game **one by one (never concurrently)** to prevent DirectX, audio, or fullscreen focus interference:

1. **Automated Smoke-Test Harness (`EnumWindows` + `#32770` Crash/Error Detection)**
   - Spawn the top-ranked `.exe` with `cwd = os.path.dirname(exe_path)` and monitor process survival for `5–8s`.
   - Enumerate visible top-level windows belonging to the spawned PID/tree using Win32 `EnumWindows` + `GetWindowThreadProcessId` + `GetClassNameW` + `GetWindowTextW`.
   - Flag any `#32770` Win32 message box (missing DLL, Shift-JIS mojibake error, corrupted asset, DRM block) and read its child static text before terminating **only** the test process tree (never touch unrelated user apps).
2. **Battle-Tested Root-Cause Fixes & `agent.py` Safeguards**
   - **Executable Priority Ranking** (aligned with `agent.py`'s `_rank_exe`): Prefer standalone localized launchers (`_chs`, `_cn`, `_gb`, `_cht`) → `_ai` → `*_crack.exe` over generic engine runners (`SiglusEngine.exe`, `cs2.exe`, `BGI.exe`, `advhd.exe`, `cmvs32.exe`, `rio.exe`) and DRM/wrapper stubs (`PlayDRM` `startup.exe`, `setup.exe`, `bootmenu.exe`), while filtering out uninstallers/redistributables (`unins*`, `DXSETUP`, `vcredist`, `UnityCrashHandler`, `config`, `patch`).
   - **Kirikiri / Shift-JIS (`CP932`) Locale Crashes**: Deploy pure-ASCII **NTLEA** (`ntleac.exe <full_exe_path> C932 L1041` with `cwd = os.path.dirname(ntleac.exe)`) or **Locale Emulator** (`LEProc.exe`, or `LEProc.exe -run <exe>` when `<exe>.le.config` exists), and set `le_proc_path` in `agent/config.json`.
   - **Majiro Engine `0xC0000005` Corrupted Font Cache**: When a `<exe>-up.txt` crash dump or `0xC0000005` fault occurs, remove `savedata/fc_*.fcd` while strictly preserving all `.sav` / `.mss` user save files (also automated by `agent.py`'s `_prelaunch_self_heal`).
   - **Artemis Engine Split `.pfs` Sequence Validation**: Verify `<stem>.pfs` and contiguous `<stem>.pfs.000 .. .pfs.00N` have zero gaps before launching (also checked automatically by `agent.py`).

---

#### Phase 4 — GalVault Deployment & Poster-Only Metadata/Cover Enrichment

1. **Deploy the NAS Server (`server/`)**
   - Copy `server/` to `<NAS_ROOT>/00_Manager/server/`, adjust the volume mounts in `docker-compose.yml`, and deploy via TrueNAS SCALE / Community Edition (**Apps → Install via YAML**) or `docker compose up -d`.
   - If the NAS cannot reach Docker Hub, build an offline context on an internet-connected machine via `python scripts/build_offline_image.py --out ./image_build` (optionally `--proxy http://127.0.0.1:8080`), copy `image_build/` to `00_Manager/image_build/`, and enable the `build:` block in `docker-compose.yml`.
2. **Configure the Windows Agent (`agent/`), System Tray & Startup Relay Bridge**
   - Copy `agent/config.example.json` to `agent/config.json` and fill in `local_root`, `nas_smb_root`, `server_url`, extractor paths, `le_proc_path`, optional `enable_tray: true` (zero-dependency `ctypes` Win32 system tray icon), and optional `agent_token` (matching `GAL_AGENT_TOKEN` when PIN lock is enabled).
   - Add a shortcut to `agent/start_agent_silent.vbs` in Windows Startup (`shell:startup`, i.e., `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`) so the PNA-proof Outbound Long-Poll Relay Bridge connects automatically on boot.
3. **Seed Metadata, Sync, Enrich Poster Wall & Use v1.2 Operations**
   - Populate `<GAL_ROOT>/00_Index/GAME_INDEX.md` and `<APP_DATA_DIR>/library_seeds.json`.
   - Run `POST /api/scan` (NAS archive + `.tgz` header index), `POST http://127.0.0.1:18765/api/sync` (Windows local inventory), and `POST /api/scrape/batch` (VNDB v2 + Bangumi v0 scraping into `00_Manager/covers/<id>.jpg`).
   - Resolve remaining titles via `GET /api/scrape/candidates?q=<keyword>`, `POST /api/items/<id>/apply_candidate`, and `PATCH /api/items/<id>`.
   - **v1.2 Post-Deployment Capabilities**:
     - **Bidirectional Cold Archiving (`Local ⇄ NAS`)**: Archive completed local games back to NAS via `POST /api/archive_to_nas` (pre-archive save backup + hybrid UTF-8 ZIP + atomic upload + 3-stage CRC verification before optional local deletion, preserving all metadata and playtime).
     - **Auto Playtime & Cloud Save Backup/Restore**: Games launched via GalVault automatically track playtime via Win32 `CreateToolhelp32Snapshot` and auto-backup deduplicated saves to `00_Manager/saves/` on exit, with one-click rollback-protected restore.
     - **VNDB Duplicate & Space Advisor**: Run `GET /api/duplicates` (or click `空间查重` in the header) for a strictly read-only report of dual-end copies, same-VNDB multi-version clusters, and pack overlaps.
     - **Optional PBKDF2 Access PIN Lock**: Enable PIN protection via the header `访问锁` button or `GAL_PIN` env var.
4. **Final Verification**
   - Confirm physical paths are 100% ASCII, all local games pass Phase 3 launch checks, all archive passwords are recorded, and localized titles/covers appear cleanly in Poster Wall view.
   - Before committing any fork changes, run `python scripts/verify_no_pii.py --root .` and verify `0 findings`.
