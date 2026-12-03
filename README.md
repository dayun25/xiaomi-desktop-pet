# 小咪（XiaoMi）写实专属轻量桌面宠物

基于自家小猫「**小咪**」实拍照片打造的**写实照片风、纯本地离线、跨平台（Windows / macOS / Android）**轻量桌宠（桌面端 Python 3.12 + PyQt6，安卓端原生 Kotlin 全局悬浮窗），附带完整的 AI 视频生成、本地抠图补帧、自动化验收与三端打包流水线。

## 下载安装包（纯离线独立版，免环境配置）

👉 **[前往 Releases 下载页（查看全部历史版本）](https://github.com/dayun25/xiaomi-desktop-pet/releases)** · **[最新版直达（Latest）](https://github.com/dayun25/xiaomi-desktop-pet/releases/latest)**

| 适用设备 | 最新版直链（`v1.3.3`） | 体积 | 首次启动 / 升级方式 |
| :--- | :--- | :---: | :--- |
| **Android 手机（双猫悬浮版）** | [XiaoMi-Pet-v1.3.3-Android.apk](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.3.3/XiaoMi-Pet-v1.3.3-Android.apk) | 14.3 MB | 直接安装（与历史版本同签名，可直接覆盖更新保留数据）→ 开启「悬浮窗权限」→ 召唤小咪与小灰；常驻状态栏支持一键切换触摸穿透（不可交互），可选开启无障碍支持打字侧边避让与选图页自动隐藏 |
| **Windows 电脑** | [XiaoMi-Pet-v1.3.3-Windows-x64.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.3.3/XiaoMi-Pet-v1.3.3-Windows-x64.zip) | 45.0 MB | 全部解压缩 → 双击 `小咪.exe` |
| **Mac（Apple M1–M4 芯片）** | [XiaoMi-Pet-v1.3.3-macOS-AppleSilicon.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.3.3/XiaoMi-Pet-v1.3.3-macOS-AppleSilicon.zip) | 38.6 MB | 解压 → 右键 `首次点我启动小咪.command` 点「打开」，之后拖入应用程序双击 `小咪.app` |
| **Mac（Intel 芯片）** | [XiaoMi-Pet-v1.3.3-macOS-Intel.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.3.3/XiaoMi-Pet-v1.3.3-macOS-Intel.zip) | 41.6 MB | 同上 |

> 💡 无法直连 GitHub 时，请直接访问 [发布页（同源镜像直链）](https://dayun25.github.io/xiaomi-desktop-pet/) 下载全部四端安装包。

## 特性一览
- **双猫同屏与写实真动画**：Windows / macOS / Android 三端同步内置「小咪 + 小灰」实拍低帧率 PNG 动画与姿态倍率校准，保留自然悬垂比例。
- **单猫分钟级自主节奏 & 双猫体型自适应互动**：7 种日常社交互动（结伴散步、喂食围观/蹭饭、贴贴互相舔毛、挨着一起睡、吃醋生闷气、追跑玩耍、捉迷藏），任意 1%–200% 体型组合自动对齐触碰锚点、水平镜像朝向并轻度重叠；两猫体型相近（0.85–1.15）时更可触发「并排干饭 / 互相舔毛 / 扑腾打闹」实拍同框合体彩蛋（托盘与 Android 主页均支持一键触发）。
- **追鼠标 / 追指尖小游戏**：桌面端右键「陪它玩 → 追鼠标」，二维爪尖判定、真爪遮挡箭头与 Windows 前台短时按住（`Esc`/失焦立即松爪）；Android 端提供应用内触控追指尖游戏区。
- **三端统一「体型调整」、顶边/贴边躲藏、打字避让键盘与低打扰模式**：每只猫独立 0%–200%（步长 1%）体型调节、贴边半藏/角落休息/手机端拖至顶边 180° 倒挂躲藏与双通道打字自动避开键盘、以及一键「低打扰模式」让猫咪静息归边。
- **示例素材开箱即用**：仓库内已包含完整的 `assets/`（小咪）与 `assets/pets/xiaohui/`（小灰）素材，三端共用同一份资源，拉下来即可运行或重新打包。

## 目录结构
```text
├── app/                     # PyQt6 桌面宠物应用源码（Windows / macOS）
├── android/                 # 原生 Kotlin 全局悬浮桌宠工程（Android 8.0+，复用 ../assets）
├── pipeline/                # 视频生成、恒速抽帧、birefnet-general 去背与验收拼图流水线
├── scripts/package_apps.py  # Windows 独立版打包脚本（PyInstaller）
├── .github/workflows/       # macOS 双架构打包、Android APK 构建与 Pages 部署工作流
├── assets/                  # 共用素材（小咪/小灰各 17 组状态 + assets/duo/ 3 组双猫同框彩蛋）
├── tests/                   # 184 项桌面端单元测试与端到端集成测试（另有 Android 45 项 JVM 单测）
├── start_xiaomi.vbs / .bat  # Windows 开发态一键启动
└── PLAN.md                  # 架构设计与实现文档
```

## 快速运行（开发态）
依赖 [`uv`](https://docs.astral.sh/uv/)（Python 3.12 自动管理）：

```bash
# 安装运行与测试依赖
uv sync

# 启动小咪桌面宠物
uv run python -m app.main

# 运行全部单元测试
QT_QPA_PLATFORM=offscreen uv run pytest
```

## 重新构建素材（可选）
需要本地抠图环境（`rembg[cpu]` + `birefnet-general`）与 `ffmpeg`：

```bash
uv sync --extra pipeline
uv run python -m pipeline.build_assets --walk-facing right
```

如需通过首尾帧视频网关重新生成动作视频，复制 `.env.example` 为 `.env` 填入对应变量后执行：

```bash
uv run python -m pipeline.generate_videos --states stand,patpat,feed,sleep,drag
```

## 打包分发
- **Windows 独立免安装版**：`uv run python scripts/package_apps.py --win-only` → 生成 `dist/小咪桌宠-Windows.zip`
- **macOS 纯离线双架构版（M 系列 + Intel）**：在 GitHub 仓库页面打开 **Actions → Build Standalone Offline macOS XiaoMi App → Run workflow**，完成后下载对应芯片的 `.zip` Artifact。
- **Android 悬浮版 APK**：在 GitHub 仓库页面打开 **Actions → Build Android XiaoMi Floating Pet APK** 下载 Artifact，或本地执行 `cd android && gradle assembleRelease`（详见 [android/README.md](android/README.md)）。

