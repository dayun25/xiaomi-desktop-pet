# 「小咪」写实专属轻量 Windows 桌宠 — 实现与多 Agent 协作方案

> **项目目标**：基于自家小猫「**小咪**」的 6 张实拍照片，打造一款**写实照片风、纯本地离线、原生中文名「小咪」**的 Windows 轻量专属桌宠应用（Python + PyQt6）。
> **协作目标**：本方案按**接口先行、目录隔离、任务 DAG** 设计，可直接通过 **Orca** 派发给多个 Agent（如 Codex、图像生成 Agent、QA Worker）并行执行。

---

## 1. 环境实测约束（所有 Worker 必读）

已在本机 `C:\workspace\Requirements\desktopPet` 实测确认：
- **Python 管理**：本机已安装 `uv 0.13.5`；系统 `python` 指向失效的 Microsoft Store 占位符。**所有命令必须通过 `uv run ...` 执行**，禁止直接调用 `python`。
- **硬件加速**：本机无 `nvidia-smi`（CPU 环境），抠图依赖固定使用 `rembg[cpu]` + `onnxruntime`（不要装 `rembg[gpu]`）。
- **PowerShell 策略**：本机禁止执行未签名 `.ps1` 脚本，不要依赖 `.venv\Scripts\Activate.ps1`，统一使用 `uv run`。
- **编码与中文名**：应用层全部采用 UTF-8，窗口标题、系统托盘、菜单、气泡提示原生显示中文「**小咪**」；内部代码、资源键名、文件名保持纯英文 ASCII。
- **Git / Worktree**：当前工作区尚未初始化 Git 仓库；若通过 Orca 使用独立 worktree/branch 派发多 Worker，需先执行 Gate 0 完成 `git init` 与初始提交。

---

## 2. 小咪外观特征锚点（视觉一致性规范）

原始参考照片已归档至 `assets/raw_photos/`：

| 归档文件 | 拍摄内容 | 主要用途 |
| :--- | :--- | :--- |
| `assets/raw_photos/01_sploot_front.jpg` | 地板正面大字趴（全貌清晰） | 外观主参考 + **实拍彩蛋（大字趴）** |
| `assets/raw_photos/02_portrait_side.jpg` | 3/4 侧脸大眼特写（胡须/前爪极清） | 脸部/胡须/前爪花纹核心参考 + 托盘头像来源 |
| `assets/raw_photos/03_desk_belly_up.jpg` | 桌边翻肚皮躺平 | 腹部花纹参考 + **实拍彩蛋（翻肚皮）** |
| `assets/raw_photos/04_bed_sitting_alert.jpg` | 床上正脸警觉坐姿 | 正脸神态与耳型参考 |
| `assets/raw_photos/05_desk_pillow_chill.jpg` | 桌垫枕樱桃小枕头歪头打盹 | **实拍彩蛋（枕枕头躺平）** / 备选打盹动作 |
| `assets/raw_photos/06_sploot_back_beans.jpg` | 地板背影大劈叉（露肉垫） | 背部花纹参考 + **小脾气/冷战背影** |

**所有 AI 生成写实姿势必须严格锁定的 5 个特征（防止生成“陌生狸花猫”）**：
1. **脸部**：圆脸狸花、黑色小鼻头、白色嘴套与细长白胡须、额头深色条纹中央带一撮明显小白毛、大圆眼（浅黄绿瞳）。
2. **右前肢（猫自身右侧，画面左侧）**：整条白腿 + **脚趾处有一小块清晰的灰褐色斑**。
3. **左前肢（猫自身左侧，画面右侧）**：狸花虎斑袖子 + **白色小手套**。
4. **胸腹与背部**：雪白胸口与肚皮；背部深灰棕狸花，上背正中偏下有一小块白色小点。
5. **尾与后爪**：深色蓬松尾尖；后脚白袜配黑肉垫。

---

## 3. 系统架构与目录归属（防并发冲突）

采用 **“素材契约解耦”** 设计：素材流水线与桌宠应用只通过 `assets/manifest.json` + `assets/sprites/` 交互，允许不同 Agent 完全并行开发。

```text
desktopPet/
├── PLAN.md                      # 本方案文档（只读基准）
├── pyproject.toml               # uv 项目配置与依赖（Gate 0 创建，Worker 按需声明）
├── start_xiaomi.bat             # 一键启动（调试可见日志）
├── start_xiaomi.vbs             # 无黑窗双击启动（日常使用）
├── assets/
│   ├── raw_photos/              # [只读] 用户原始 6 张实拍图
│   ├── generated_raw/           # [Track A 产出] AI 生成的写实平视单帧底图
│   ├── sprites/                 # [Track B 产出] 最终透明 256×256 PNG 序列帧 + contact_sheet.png
│   │   ├── stand/               # stand_0.png ... stand_5.png
│   │   ├── walk_left/           # walk_left_0.png ... walk_left_3.png
│   │   ├── walk_right/          # walk_right_0.png ... walk_right_3.png
│   │   ├── patpat/              # patpat_0.png ... patpat_3.png
│   │   ├── sleep/               # sleep_0.png ... sleep_5.png
│   │   ├── drag/                # drag_0.png ... drag_2.png
│   │   ├── fall/                # fall_0.png ... fall_1.png
│   │   ├── feed/                # feed_0.png ... feed_3.png
│   │   ├── sulk/                # sulk_0.png ... sulk_1.png
│   │   ├── easter_sploot/       # 实拍彩蛋：大字趴微动帧
│   │   ├── easter_belly/        # 实拍彩蛋：翻肚皮微动帧
│   │   ├── easter_pillow/       # 实拍彩蛋：枕小枕头微动帧
│   │   └── icon.png             # 托盘与窗口头像（小咪圆脸透明图）
│   └── manifest.json            # [核心契约] 动作帧清单、帧率、锚点、移动速度
├── pipeline/                    # [Track B 独占] 本地抠图、对齐、补帧与校验脚本
│   ├── __init__.py
│   ├── build_assets.py          # rembg(birefnet-general) 去背 + 底部对齐 + 微动补帧
│   ├── make_placeholders.py     # 生成开发占位序列帧（供 Track C 提前开发与测试）
│   └── verify_assets.py         # 校验透明通道、尺寸、对齐、生成预览拼图 contact_sheet.png
├── app/                         # [Track C 独占] 「小咪」专属 PyQt6 轻量桌宠
│   ├── __init__.py
│   ├── main.py                  # 应用入口、单实例锁、异常日志
│   ├── config.py                # 常量、路径解析、用户偏好持久化（data/config.json）
│   ├── models.py                # 宠物状态机、数值（饱食/心情/亲密）、manifest 加载
│   ├── behaviors.py             # 自主行为调度、彩蛋触发、中文气泡台词库
│   ├── pet_window.py            # 透明无边框置顶窗体、动画循环、拖拽/重力落体、摸头特效
│   └── tray_and_tools.py        # 系统托盘「小咪」、右键菜单、轻量番茄钟/喝水提醒
├── tests/                       # [各 Track 对应测试文件互不冲突]
│   ├── test_pipeline.py         # Track B 负责
│   └── test_app.py              # Track C 负责（QT_QPA_PLATFORM=offscreen 无头测试）
└── data/                        # 运行期持久化（gitignore）：state.json / config.json / app.log
```

---

## 4. 核心接口契约：`assets/manifest.json`

Track B 必须产出、Track C 必须消费以下 JSON 结构（版本 `1`）：

```json
{
  "version": 1,
  "pet_name": "小咪",
  "canvas_size": [256, 256],
  "default_scale": 0.72,
  "icon": "sprites/icon.png",
  "states": {
    "stand": {
      "label": "发呆",
      "frames": ["sprites/stand/stand_0.png", "..."],
      "fps": 4.0,
      "loop": true,
      "anchor_offset": [0, 0],
      "move_vx": 0.0
    },
    "walk_left": {
      "label": "向左散步",
      "frames": ["sprites/walk_left/walk_left_0.png", "..."],
      "fps": 6.0,
      "loop": true,
      "anchor_offset": [0, 0],
      "move_vx": -45.0
    },
    "walk_right": {
      "label": "向右散步",
      "frames": ["sprites/walk_right/walk_right_0.png", "..."],
      "fps": 6.0,
      "loop": true,
      "anchor_offset": [0, 0],
      "move_vx": 45.0
    },
    "patpat": {
      "label": "摸头享受",
      "frames": ["..."],
      "fps": 6.5,
      "loop": false,
      "repeat": 2,
      "anchor_offset": [0, 0],
      "move_vx": 0.0
    },
    "sleep": { "label": "打盹", "frames": ["..."], "fps": 2.5, "loop": true, "anchor_offset": [0, 4], "move_vx": 0.0 },
    "drag": { "label": "被拎起", "frames": ["..."], "fps": 5.0, "loop": true, "anchor_offset": [0, 0], "move_vx": 0.0 },
    "fall": { "label": "下落", "frames": ["..."], "fps": 6.0, "loop": true, "anchor_offset": [0, 0], "move_vx": 0.0 },
    "feed": { "label": "干饭", "frames": ["..."], "fps": 5.0, "loop": false, "repeat": 2, "anchor_offset": [0, 0], "move_vx": 0.0 },
    "sulk": { "label": "小脾气", "frames": ["..."], "fps": 3.0, "loop": false, "repeat": 2, "anchor_offset": [0, 0], "move_vx": 0.0 },
    "easter_sploot": { "label": "大字趴", "frames": ["..."], "fps": 3.0, "loop": true, "anchor_offset": [0, 6], "move_vx": 0.0 },
    "easter_belly": { "label": "翻肚皮", "frames": ["..."], "fps": 3.0, "loop": true, "anchor_offset": [0, 6], "move_vx": 0.0 },
    "easter_pillow": { "label": "枕小枕头", "frames": ["..."], "fps": 2.5, "loop": true, "anchor_offset": [0, 6], "move_vx": 0.0 }
  }
}
```

**契约约束**：
- `frames` 路径均相对于 `assets/` 目录，使用 POSIX 斜杠 `/`。
- 所有 PNG 为 `RGBA` 模式、`256×256` 尺寸、非透明主体**水平居中且底边贴近画布底缘（距底 4px）**，下方自带极淡的接触投影（soft ground shadow，仅在接地动作添加，`drag`/`fall` 不加投影），让写实猫咪在任意深浅桌面壁纸上都不发飘。
- 缺失某个可选彩蛋状态时，App 自动优雅降级为 `stand` 或 `sleep`，不得崩溃。

---

## 5. 功能规格（精简实用，不做冗余）

### 5.1 核心交互体验（Track C）
1. **无边框透明置顶窗体**：支持任务栏上方自动贴地（`availableGeometry()`）、多屏安全边界、DPI 缩放适配。
2. **自然物理与手势**：
   - **左键短按 / 抚摸**：切换 `patpat`，飘起小心心/「呼噜噜~」软萌气泡，增加心情与亲密度。
   - **左键按住拖拽**：切换 `drag`，随鼠标移动；松手后进入 `fall` 做重力加速下落，落地自动贴合任务栏顶部并触发轻微回弹（高度跌落太狠时偶尔切 2 秒 `sulk` 小脾气）。
   - **双击小咪**：随机触发一个专属实拍彩蛋（大字趴 / 翻肚皮 / 枕樱桃枕头）或俏皮台词。
3. **自主生命感调度**：
   - 默认待机呼吸，定时随机切换：左右散步（遇屏幕边缘自动转身）、打盹睡觉、枕小枕头、大字趴、翻肚皮。
   - 轻量养成状态（持久化到 `data/state.json`）：饱食度 / 心情 / 亲密度（不会频繁打扰或惩罚，仅影响台词与嗜睡倾向）。
4. **右键菜单 & 系统托盘「小咪」**：
   - 喂小鱼干 / 喂猫条（触发 `feed` + 开心气泡）
   - 手动切姿势（发呆 / 散步 / 睡觉 / 枕小枕头 / 大字趴 / 翻肚皮 / 背影冷战）
   - 陪伴小工具：轻量**番茄钟（25/5 分钟）**与**久坐喝水提醒**（到点小咪弹出气泡提醒，不弹窗抢焦点）
   - 显示设置：缩放比例（`0.5x / 0.72x / 0.9x / 1.1x`）、始终置顶开关、把小咪召回主屏角落、退出。

### 5.2 素材抠图与微动补帧规范（Track B）
- **抠图引擎**：`rembg.new_session("birefnet-general")`（CPU 模式）；对毛发与浅背景易留白边的照片支持 `--alpha-matting` 参数精细处理（并对边缘像素做轻量去白边色溢抑制 / edge decontaminate）。
- **微动补帧策略**：
  - `stand`（6 帧）：底边锚定，纵向 `[1.00, 1.012, 1.022, 1.016, 1.007, 1.00]` 呼吸微动。
  - `patpat`（4 帧）：压扁回弹（纵 `[1.00, 0.92, 0.96, 1.00]`、横 `[1.00, 1.05, 1.02, 1.00]`）。
  - `sleep` / `easter_*`（6 帧）：慢呼吸（纵向幅度 `1.015`）+ 极细微呼吸起伏。
  - `walk_left` / `walk_right`（各 4 帧）：按源图朝向镜像生成双方向，加垂直小碎步位移 `[0, -5, 0, -3]px` + 微倾角 `[0°, 2.5°, 0°, -2.5°]`。
  - `drag`（3 帧）：顶部锚定轻微左右摇摆 `[-4°, 0°, 4°]`。
  - `fall`（2 帧）：轻微纵向拉长 `1.04` 模拟失重。
  - `feed`（4 帧）：低头轻点缩放 + 轻晃模拟干饭。
  - `sulk`（2 帧）：轻微抖动/定格。
- **验收预览产物**：每次构建自动生成 `assets/sprites/contact_sheet.png`（同时在**深灰棋盘格 + 纯黑 + 纯白**三种背景条上展示所有动作首帧），一眼揪出白边、残缺、对齐偏差或朝向错误。

---

## 6. 多 Agent 任务 DAG（适配 Orca 派发）

```mermaid
flowchart TD
    G0["Gate 0: 仓库骨架初始化<br/>(协调者)<br/>git init + pyproject.toml + 契约固化"]
    TA["Track A: AI 写实姿势生成<br/>(图像生成 Agent)<br/>参考 raw_photos/ 生成 7 组平视写实底图"]
    HG["人工验收 Gate<br/>(用户确认样图: 像不像小咪)"]
    TB["Track B: 素材抠图与补帧流水线<br/>(Orca Worker / Codex #1)<br/>pipeline/ + test_pipeline.py"]
    TC["Track C: 「小咪」专属 PyQt6 桌宠<br/>(Orca Worker / Codex #2)<br/>app/ + start 脚本 + test_app.py"]
    TD["Track D: 全量集成与桌面验收<br/>(协调者 / QA Worker #3)<br/>跑真实抠图 + 联调 + 边缘/朝向微调"]

    G0 --> TA
    G0 --> TB
    G0 --> TC
    TA --> HG
    HG --> TD
    TB --> TD
    TC --> TD
```

### 角色分工与文件锁（零合并冲突）

| 任务阶段 | 建议执行者 | 独占修改目录/文件 | 禁止触碰 | 验收标准（Exit Gate） |
| :--- | :--- | :--- | :--- | :--- |
| **Gate 0** | 主协调者 | `.gitignore`, `pyproject.toml`, `assets/manifest.json`(占位) | `app/`, `pipeline/` 实现细节 | `git status` 干净，`uv sync` 成功 |
| **Track A** | 图像生成 Agent | `assets/generated_raw/*.png` | 所有代码文件 | 7 张平视写实动作图 + **用户点头确认像小咪** |
| **Track B** | **Orca → Codex #1** | `pipeline/**`, `tests/test_pipeline.py` | `app/**`, `assets/raw_photos/**` | `uv run pytest tests/test_pipeline.py` 全绿；能用占位/样例图产出合法 `manifest.json` 与 `contact_sheet.png` |
| **Track C** | **Orca → Codex #2** | `app/**`, `tests/test_app.py`, `start_xiaomi.bat`, `start_xiaomi.vbs` | `pipeline/**`, `assets/raw_photos/**` | `QT_QPA_PLATFORM=offscreen uv run pytest tests/test_app.py` 全绿；用占位素材可启动并跑通全部状态/交互单测 |
| **Track D** | 协调者 / Codex #3 | 集成联调、参数微调（`scale`、`anchor_offset`、朝向、alpha matting） | — | `uv run python -m pipeline.build_assets` 成功 → `contact_sheet.png` 边缘干净 → 启动实测拖拽/摸头/散步/彩蛋全部正常 |

---

## 7. Orca 派发任务卡（可直接下发给 Codex 等 Worker）

> 当 Gate 0 完成后，可通过 Orca 的 `orchestration` 流程将下方两个核心工程任务卡并行派发给 Codex Worker（Track A 的写实生图同步由图像生成能力完成并给用户确认）。

### 任务卡 B（派给 Codex #1：素材抠图与补帧流水线）
- **目标**：实现 `pipeline/build_assets.py`、`pipeline/make_placeholders.py`、`pipeline/verify_assets.py` 及 `tests/test_pipeline.py`。
- **必须遵循**：
  1. 严格读取 `PLAN.md` 第 4 节 `manifest.json` 契约与第 5.2 节补帧规范。
  2. 使用 `uv run`（禁止系统 `python`）；`rembg[cpu]` 模型固定为 `birefnet-general`，支持单图 `--alpha-matting` 覆盖配置与轻度边缘去白边（decontaminate）。
  3. 自动从 `assets/generated_raw/` 读取 AI 写实底图（`stand/walk/patpat/sleep/drag/fall/feed/sulk`），从 `assets/raw_photos/` 读取实拍彩蛋（`01_sploot_front.jpg` → `easter_sploot`、`03_desk_belly_up.jpg` → `easter_belly`、`05_desk_pillow_chill.jpg` → `easter_pillow`、`06_sploot_back_beans.jpg` → 备选 `sulk`、`02_portrait_side.jpg` → 裁圆生成 `icon.png`）。
  4. 为接地动作底部添加柔和半透明接触阴影；`walk_left` / `walk_right` 支持通过配置指定源图初始朝向（`left` 或 `right`）避免倒走。
  5. `make_placeholders.py` 不依赖 `rembg` 网络权重，1 秒内生成全套合法占位 PNG + `manifest.json`，便于离线测试与 Track C 联调。
  6. `verify_assets.py` 校验全部帧尺寸、Alpha 非空、底边锚定误差、JSON 合法性，并生成深/浅/棋盘三背景对比图 `assets/sprites/contact_sheet.png`。
- **验收命令**：`uv run pytest tests/test_pipeline.py` 且 `uv run python -m pipeline.make_placeholders --out assets && uv run python -m pipeline.verify_assets assets/manifest.json` 全部通过。

### 任务卡 C（派给 Codex #2：「小咪」专属 PyQt6 轻量桌宠）
- **目标**：实现 `app/**`、`tests/test_app.py`、`start_xiaomi.bat`、`start_xiaomi.vbs`。
- **必须遵循**：
  1. 严格遵循 `PLAN.md` 第 4 节 `manifest.json` 契约与第 5.1 节交互规格；原生中文名「**小咪**」。
  2. 不依赖 Track B 的真实素材：通过读取 `assets/manifest.json` 动态加载任意合法帧包（测试中自建临时 mini PNG 夹具或调用 `assets/manifest.json` 占位包）。
  3. Windows 透明无边框置顶窗体（`FramelessWindowHint | WindowStaysOnTopHint | Tool` + `WA_TranslucentBackground`），正确处理高 DPI 缩放、任务栏贴地边界、防多开单实例锁（`QLocalServer` / lock file）。
  4. 实现：左键摸头（防误判拖拽，移动阈值区分点击与拖拽）+ 心形/文字浮效、拖拽拎起 + 重力落体回弹、自主随机散步/打盹/实拍彩蛋、喂小鱼干、右键菜单、托盘图标、轻量番茄钟与喝水气泡提醒、`data/state.json` & `data/config.json` 持久化。
  5. 代码简洁模块化、无多余依赖（仅 `PyQt6` + 标准库）。
- **验收命令**：`QT_QPA_PLATFORM=offscreen uv run pytest tests/test_app.py` 全绿，且无头实例化 `PetWindow` + 遍历切换全部状态无报错。

### 任务卡 A（图像生成 Agent：写实底图生成清单）
基于 `assets/raw_photos/` 中 6 张照片严格锁定第 2 节 5 大外观特征，统一**平视视角、柔和自然室内漫射光、纯浅灰/纯绿单色无缝背景（便于完美去背，与白毛有对比度）、全身完整无裁切**，生成 7 张高分辨率写实照片：
1. `stand.png`：正面平视端坐，双前爪并拢，大圆眼乖巧看镜头（清晰露出右白腿棕脚趾 + 左狸花袖白手套）。
2. `walk.png`：纯侧面（头朝右）平视迈步全身照，四肢自然跨步、尾巴微翘。
3. `patpat.png`：正面平视端坐，眯起眼睛歪头享受被摸头的可爱表情。
4. `sleep.png`：平视侧面蜷缩闭眼熟睡团成毛球，尾巴搭在身前。
5. `drag.png`：正面平视悬空被拎起姿势，后腿自然垂下、前爪微张、呆萌圆眼。
6. `fall.png`：正面平视空中伸展四爪准备落地姿势，耳朵微向后。
7. `feed.png`：正面微俯端坐，开心伸出小粉舌舔嘴（刚吃完小鱼干神态）。

---

## 8. 依赖清单与 API / 密钥策略

### 8.1 依赖清单（`pyproject.toml` 规划）

为避免日常运行桌宠时被 AI 抠图库拖慢，使用 `uv` 依赖分组隔离：
- **核心运行依赖**（双击启动「小咪」仅需此组，极轻极快）：
  - `PyQt6`
- **素材构建可选组 `[project.optional-dependencies].pipeline`**（仅重做素材时按需运行）：
  - `rembg[cpu]`
  - `onnxruntime`
  - `pillow`
  - `numpy`
- **开发测试组 `[dependency-groups].dev`**：
  - `pytest`

### 8.2 本地能力 vs 云端 API 策略

遵循 **“能零配置本地/内置跑通就先跑，卡瓶颈再切 API，绝不把 Key 写进仓库”** 原则：
- **Track A（写实姿势生图）**：本机无独显无法本地跑生图模型；优先使用当前会话内置的 `image-generator` 零 Key 试跑样图。若对小咪花纹还原度不够满意，再切换云端图生图 API（届时向用户索要对应 Key，写入本地 `.env`）。
- **Track B（精细抠图）**：总共约 11 张静态底图，CPU 跑 `rembg[cpu]`（`birefnet-general`）通常 1～2 分钟可一次性完成；若本机下载模型权重受网络阻塞，则切换云端抠图 API 兜底（如 `REMOVE_BG_API_KEY`）。
- **Track C（桌宠本体）**：100% 本地运行，无需任何 Key；若后续启用「和小咪 AI 聊天」扩展，统一走 OpenAI 兼容环境变量（`XIAOMI_LLM_API_KEY` / `XIAOMI_LLM_BASE_URL` / `XIAOMI_LLM_MODEL`）。
- **密钥安全**：`.gitignore` 必须包含 `.env`，所有 Worker 禁止在代码、日志或提交记录中硬编码任何 API Key。

---

## 9. 下一步行动建议

你可以直接告诉我选哪种推进节奏：
1. **立即启动 Gate 0 + 并行派发**：我先初始化 Git 与项目骨架，同步用 Orca 把 **Track B / Track C 派给 Codex Worker 并行开发**，同时由我驱动 **Track A** 先出小咪写实样图给你把关长相。
2. **先审后干**：如果你对上面任何功能、动作清单、花纹描述或派发拆分有修改意见，告诉我改完 `PLAN.md` 再开工。
