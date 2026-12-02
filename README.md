# 小咪（XiaoMi）写实专属轻量桌面宠物

基于自家小猫「**小咪**」实拍照片打造的**写实照片风、纯本地离线、跨平台（Windows / macOS / Android）**轻量桌宠（桌面端 Python 3.12 + PyQt6，安卓端原生 Kotlin 全局悬浮窗），附带完整的 AI 视频生成、本地抠图补帧、自动化验收与三端打包流水线。

## 下载安装包（纯离线独立版，免环境配置）

👉 **[前往 Releases 下载页（查看全部历史版本）](https://github.com/dayun25/xiaomi-desktop-pet/releases)** · **[最新版直达（Latest）](https://github.com/dayun25/xiaomi-desktop-pet/releases/latest)**

| 适用设备 | 最新版直链（`v1.0.1`） | 体积 | 首次启动方式 |
| :--- | :--- | :---: | :--- |
| **Android 手机（全局悬浮版）** | [XiaoMi-Pet-v1.0.1-Android.apk](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.0.1/XiaoMi-Pet-v1.0.1-Android.apk) | 7.6 MB | 直接安装 → 开启「悬浮窗权限」→ 点击「召唤小咪到桌面」 |
| **Windows 电脑** | [XiaoMi-Pet-v1.0.1-Windows-x64.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.0.1/XiaoMi-Pet-v1.0.1-Windows-x64.zip) | 38.7 MB | 全部解压缩 → 双击 `小咪.exe` |
| **Mac（Apple M1–M4 芯片）** | [XiaoMi-Pet-v1.0.1-macOS-AppleSilicon.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.0.1/XiaoMi-Pet-v1.0.1-macOS-AppleSilicon.zip) | 32.4 MB | 解压 → 右键 `首次点我启动小咪.command` 点「打开」，之后拖入应用程序双击 `小咪.app` |
| **Mac（Intel 芯片）** | [XiaoMi-Pet-v1.0.1-macOS-Intel.zip](https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.0.1/XiaoMi-Pet-v1.0.1-macOS-Intel.zip) | 35.2 MB | 同上 |

## 特性一览
- **全状态写实真动画**：包含 12 个状态 / 98 帧透明序列帧（恒速防滑步真四肢行走、自然眨眼甩尾待机、眯眼歪头摸头、真实舔嘴干饭、蜷缩呼吸打盹、悬空蹬腿拎起，以及完整樱桃小枕头/大字趴/翻肚皮/飞机耳彩蛋）。
- **自然桌面 / 触屏交互**：摸头（飘小心心）、按住后颈跟手拖拽 + 松手重力落体回弹、双击随机彩蛋、桌面端右键/托盘菜单与手机端长按快捷菜单（喂食、切姿势、缩放比例、番茄钟与喝水提醒）。
- **示例素材开箱即用**：仓库内已包含完整的 `assets/manifest.json`、`assets/sprites/` 与 `assets/generated_raw/` 示例素材，桌面端与安卓端共用同一份素材，拉下来即可直接运行或重新打包。

## 目录结构
```text
├── app/                     # PyQt6 桌面宠物应用源码（Windows / macOS）
├── android/                 # 原生 Kotlin 全局悬浮桌宠工程（Android 8.0+，复用 ../assets）
├── pipeline/                # 视频生成、恒速抽帧、birefnet-general 去背与验收拼图流水线
├── scripts/package_apps.py  # Windows 独立版打包脚本（PyInstaller）
├── .github/workflows/       # macOS 双架构打包、Android APK 构建与 Pages 部署工作流
├── assets/                  # 共用素材（manifest.json / sprites / generated_raw / raw_photos）
├── tests/                   # 22 项桌面端单元测试（应用无头测试 + 素材流水线测试）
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

### 桌面多枢纽动画接口

小灰已使用 [24 fps 素材清单](assets/pets/xiaohui/manifest.json)。趴卧和枕帽之间先坐起再进入目标姿态，两个方向各 144 帧，约 6 秒。

按猫生成过渡、构建运行资产并离线校验。小灰的工作区是 `assets/pets/xiaohui/`，小咪使用 `assets/`。视频命令会调用配置的视频网关，已下载的视频默认复用。

```bash
uv run python -m pipeline.generate_videos --pet-id xiaohui --transitions-only --transition-preset multi-hub
uv run python -m pipeline.build_assets --pet-id xiaohui --format webp --fps 24 --build-transitions
uv run python -m pipeline.verify_assets assets/pets/xiaohui/manifest.json
```

- **素材协议**　v1 状态通过 `frames` 引用 PNG 序列。v2 状态可通过 `clip` 引用透明 WebP，`frame_count` 记录编码帧数，`fps` 控制播放频率，`mirror_of` 引用同一只猫的另一个状态。可选的 `face_anchor` 使用归一化坐标。
- **过渡协议**　`transitions` 以 `from->to` 为键。实体边提供 `from_state`、`to_state`、`clip` 和 `fps`。派生边通过 `reverse_of` 或 `mirror_of` 引用已有边。运行时查找姿态间的路径，缺边时使用淡化。旧猫可继续加载 v1。
- **桌面调用**　`PetManager` 向 `SocialCoordinator` 转发猫的状态、可见性、摸头、喂食和拖拽事件。共享配置中的 `state_duration_scale` 控制自主动作时长，`micro_look_enabled`、`edge_hide_enabled` 和 `social_interactions_enabled` 分别控制微动、自动贴边和社交。右键或托盘中的「贴边躲藏（工作免打扰）」可让当前猫立即贴边或返回桌面。

## 打包分发
- **Windows 独立免安装版**：`uv run python scripts/package_apps.py --win-only` → 生成 `dist/小咪桌宠-Windows.zip`
- **macOS 纯离线双架构版（M 系列 + Intel）**：在 GitHub 仓库页面打开 **Actions → Build Standalone Offline macOS XiaoMi App → Run workflow**，完成后下载对应芯片的 `.zip` Artifact。
- **Android 悬浮版 APK**：在 GitHub 仓库页面打开 **Actions → Build Android XiaoMi Floating Pet APK** 下载 Artifact，或本地执行 `cd android && gradle assembleRelease`（详见 [android/README.md](android/README.md)）。

