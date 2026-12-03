package com.xiaomi.desktoppet.engine

enum class ForegroundSceneMode {
    NORMAL,
    HIDE_COMPLETELY,
}

data class ForegroundSceneState(
    val mode: ForegroundSceneMode = ForegroundSceneMode.NORMAL,
    val packageName: String = "",
    val className: String = "",
    val reason: String = "",
)

/**
 * Classifies foreground Android Activities / operational screens (photo & video pickers, camera,
 * QR scanners, file choosers, media editors, payment/auth dialogs, immersive fullscreen) using
 * ONLY package & Activity class names (zero content/text inspection).
 *
 * Policy:
 * - Soft keyboard typing is handled separately by [KeyboardAvoidanceController] (side-edge dodge).
 * - Other focused operational screens return [ForegroundSceneMode.HIDE_COMPLETELY] so floating cats
 *   vanish cleanly and never block bottom buttons like "原图 / 发送 / 预览 / 拍照".
 */
object ForegroundSceneClassifier {

    private val IGNORED_PACKAGES = setOf(
        "com.xiaomi.desktoppet",
        "android.inputmethodservice",
    )

    private val TRANSIENT_CLASS_PREFIXES = listOf(
        "android.widget.",
        "android.view.",
        "android.inputmethodservice.",
        "androidx.appcompat.widget.",
        "com.google.android.material.",
    )

    private val ALWAYS_HIDE_CLASS_TOKENS = listOf(
        // Photo / Video / Album pickers & media browsers (WeChat AlbumPreviewUI, Android PhotoPicker, etc.)
        "albumpreview",
        "imagepreview",
        "mediapreview",
        "photopicker",
        "imagepicker",
        "mediapicker",
        "selectphoto",
        "choosephoto",
        "pickphoto",
        "galleryui",
        "galleryactivity",
        "albumactivity",
        "snsbrowse",
        "snsupload",
        "imagegallery",
        "videopreview",
        "pickmedia",
        "mediaselect",
        "photoselect",
        // Camera, video capture & QR scanners
        "sightcapture",
        "cameraactivity",
        "captureactivity",
        "recordvideo",
        "basescanui",
        "scanui",
        "scanneractivity",
        "qrcode",
        "barcode",
        // File pickers & system share/chooser sheets
        "documentsactivity",
        "filepicker",
        "filechooser",
        "fileselect",
        "choosefile",
        "resolveractivity",
        "chooseractivity",
        // Image / video editors & croppers
        "cropimage",
        "imagecrop",
        "photoedit",
        "editimage",
        "videoedit",
        "mediaedit",
        // Payment, cashier, biometric & system security/permission prompts
        "walletpay",
        "payui",
        "cashier",
        "remittance",
        "biometric",
        "confirmdevicecredential",
        "grantpermissions",
        "permissionactivity",
        "keyguard",
        "lockscreen",
        // Fullscreen video / live players
        "videoplayer",
        "fullscreenvideo",
        "fullscreenplayer",
    )

    private val ALWAYS_HIDE_PACKAGES = setOf(
        "com.android.camera",
        "com.android.camera2",
        "com.miui.gallery",
        "com.miui.camera",
        "com.huawei.camera",
        "com.huawei.photos",
        "com.oppo.camera",
        "com.coloros.gallery3d",
        "com.vivo.gallery",
        "com.android.gallery3d",
        "com.google.android.apps.photos",
        "com.google.android.providers.media.module",
        "com.android.documentsui",
        "com.google.android.documentsui",
    )

    private val CLASS_PATH_HINTS = listOf(
        ".gallery.",
        ".camera.",
        ".scanner.",
        ".photopicker.",
        ".filepicker.",
        ".mmsight.",
        ".wallet.",
        ".pay.",
    )

    /**
     * Returns false for non-page transient UI elements (Toasts, PopupWindows, our own overlay)
     * so they do not overwrite the tracked foreground Activity state.
     */
    fun isTrackableWindowEvent(packageName: String?, className: String?): Boolean {
        val pkg = packageName?.trim().orEmpty()
        val cls = className?.trim().orEmpty()
        if (pkg.isEmpty() || cls.isEmpty()) return false
        if (pkg in IGNORED_PACKAGES) return false
        if (pkg.contains("inputmethod", ignoreCase = true) || pkg.contains("keyboard", ignoreCase = true)) {
            return false
        }
        val lowerCls = cls.lowercase()
        if (TRANSIENT_CLASS_PREFIXES.any { lowerCls.startsWith(it) }) {
            return false
        }
        if (lowerCls == "android.app.dialog" || lowerCls == "android.app.alertdialog") {
            return false
        }
        // SystemUI transient overlays (volume slider, notification shade) except lockscreen/permission
        if (pkg == "com.android.systemui" && !lowerCls.contains("keyguard") && !lowerCls.contains("lock")) {
            return false
        }
        return true
    }

    fun classify(
        packageName: String?,
        className: String?,
        isImmersiveFullscreen: Boolean = false,
    ): ForegroundSceneState {
        val pkg = packageName?.trim().orEmpty()
        val cls = className?.trim().orEmpty()
        val lowerPkg = pkg.lowercase()
        val lowerCls = cls.lowercase()

        if (pkg in IGNORED_PACKAGES) {
            return ForegroundSceneState(ForegroundSceneMode.NORMAL, pkg, cls, "own_app")
        }

        if (isImmersiveFullscreen) {
            return ForegroundSceneState(
                mode = ForegroundSceneMode.HIDE_COMPLETELY,
                packageName = pkg,
                className = cls,
                reason = "immersive_fullscreen",
            )
        }

        if (lowerPkg in ALWAYS_HIDE_PACKAGES) {
            return ForegroundSceneState(
                mode = ForegroundSceneMode.HIDE_COMPLETELY,
                packageName = pkg,
                className = cls,
                reason = "operational_package:$lowerPkg",
            )
        }

        val matchedToken = ALWAYS_HIDE_CLASS_TOKENS.firstOrNull { lowerCls.contains(it) }
        if (matchedToken != null) {
            return ForegroundSceneState(
                mode = ForegroundSceneMode.HIDE_COMPLETELY,
                packageName = pkg,
                className = cls,
                reason = "activity_token:$matchedToken",
            )
        }

        val matchedPath = CLASS_PATH_HINTS.firstOrNull { lowerCls.contains(it) }
        if (matchedPath != null) {
            return ForegroundSceneState(
                mode = ForegroundSceneMode.HIDE_COMPLETELY,
                packageName = pkg,
                className = cls,
                reason = "activity_path:$matchedPath",
            )
        }

        return ForegroundSceneState(
            mode = ForegroundSceneMode.NORMAL,
            packageName = pkg,
            className = cls,
            reason = "normal",
        )
    }
}
