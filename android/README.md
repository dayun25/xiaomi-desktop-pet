# 小咪桌宠 — Android 原生全局悬浮版

基于原生 Kotlin + Android `WindowManager` 打造的轻量全局悬浮桌宠，直接复用仓库根目录的 `../assets/manifest.json` 与 `../assets/sprites/`（构建时由 Gradle 自动同步进 APK，不重复保存素材）。

## 核心特性
- **全局透明悬浮**：小咪可在手机桌面、微信、浏览器等任意应用上方自由散步、发呆、打盹与互动。
- **自然触屏手势**：
  - **单击小咪**：摸头（眯眼蹭蹭 + 飘粉红小心心）
  - **双击小咪**：随机触发真实照片彩蛋（樱桃小枕头 / 大字趴 / 翻肚皮）
  - **按住拖动**：拎起后颈跟手移动，松手自由落体回弹（高空摔落有概率触发小脾气）
  - **长按小咪**：在任意界面弹出快捷菜单（喂小鱼干/猫条、切姿势、番茄钟、喝水提醒、缩放比例、召回角落、收起）
- **状态栏常驻快捷操作**：实时显示心情/饱食/亲密度，状态栏常驻不可误收起，下拉通知栏可直接点「关闭交互 / 开启交互」「召回」（关闭交互后猫咪仅作画面悬浮，点击直接穿透不影响手机操作）。
- **分层解耦架构**：
  - `model/` + `engine/`：纯 Kotlin 状态、清单解析、行为调度与物理引擎（零 Android UI 依赖，可独立 JVM 单测）
  - `overlay/` + `ui/` + `data/`：Android 原生悬浮窗、前台服务、权限引导与主控制面板

## 获取安装包（推荐：GitHub Actions 云端自动构建）
1. 推送代码到 `feat/android-pet` 或 `main` 分支，或在 GitHub 仓库进入 **Actions → Build Android XiaoMi Floating Pet APK → Run workflow**。
2. 等待构建完成后，下载名为 `xiaomi-android-apk` 的 Artifact，解压得到 `XiaoMi-Pet-Android.apk` 直接发到手机安装即可。

## 本地编译（Android Studio / Gradle）
需要 JDK 17 + Android SDK（API 35）：
```bash
cd android
gradle testDebugUnitTest
gradle assembleRelease
```
输出的 APK 位于 `android/app/build/outputs/apk/release/`。

## 手机首次使用提示
1. 安装打开后，点击「悬浮窗权限 → 去开启」，允许「小咪桌宠」显示在其他应用上层。
2. 建议开启「通知权限」（用于番茄钟、喝水提醒与状态栏快捷按钮）。
3. 小米 / 华为 / OPPO / vivo 等国产手机建议点击「电池无限制 → 去设置」，避免息屏或切换应用后系统杀后台。
