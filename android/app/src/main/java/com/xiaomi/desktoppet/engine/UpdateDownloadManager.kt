package com.xiaomi.desktoppet.engine

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import androidx.core.app.NotificationCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.overlay.PetRuntimeBus
import com.xiaomi.desktoppet.ui.MainActivity
import java.io.File
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

enum class UpdateDownloadPhase {
    IDLE,
    DOWNLOADING,
    READY,
    FAILED,
    CANCELLED,
}

data class UpdateDownloadSnapshot(
    val phase: UpdateDownloadPhase = UpdateDownloadPhase.IDLE,
    val version: String = "",
    val downloadedBytes: Long = 0L,
    val totalBytes: Long = 0L,
    val speedBytesPerSec: Long = 0L,
    val apkPath: String? = null,
    val errorMessage: String? = null,
) {
    val progressPercent: Int
        get() = if (totalBytes > 0L) {
            ((downloadedBytes * 100L) / totalBytes).toInt().coerceIn(0, 100)
        } else {
            -1
        }

    val isActive: Boolean
        get() = phase == UpdateDownloadPhase.DOWNLOADING
}

internal interface UpdateDownloadNotificationSink {
    fun onDownloading(snapshot: UpdateDownloadSnapshot)
    fun onReady(snapshot: UpdateDownloadSnapshot)
    fun onFailed(snapshot: UpdateDownloadSnapshot)
    fun onCancel()
}

object UpdateDownloadManager {

    const val CHANNEL_UPDATE_DOWNLOAD = "xiaomi_pet_update_download"
    const val NOTIFICATION_ID = 1099
    const val EXTRA_INSTALL_APK_PATH = "com.xiaomi.desktoppet.extra.INSTALL_APK_PATH"
    const val EXTRA_OPEN_UPDATE_CARD = "com.xiaomi.desktoppet.extra.OPEN_UPDATE_CARD"

    private const val BUS_THROTTLE_MS = 150L
    private const val NOTIFICATION_THROTTLE_MS = 500L
    private const val SPEED_WINDOW_MS = 500L

    private val downloading = AtomicBoolean(false)

    @Volatile
    private var activeCancelFlag: AtomicBoolean? = null

    @Volatile
    private var activeNotificationSink: UpdateDownloadNotificationSink? = null

    @Volatile
    private var activeWorkerThread: Thread? = null

    val currentSnapshot: UpdateDownloadSnapshot
        get() = PetRuntimeBus.updateDownloadSnapshot

    fun isDownloading(): Boolean = downloading.get()

    fun startDownload(context: Context, release: ReleaseInfo): Boolean {
        val appContext = context.applicationContext
        val updatesDir = File(appContext.cacheDir, "updates")
        val sink = AndroidNotificationSink(appContext)
        return startDownloadInternal(
            release = release,
            updatesDir = updatesDir,
            notificationSink = sink,
        )
    }

    fun cancelDownload(context: Context? = null) {
        activeCancelFlag?.set(true)
        safeInvokeNotification { activeNotificationSink?.onCancel() }
        if (context != null) {
            cancelSystemNotification(context.applicationContext)
        }
        if (!downloading.get()) {
            val prev = PetRuntimeBus.updateDownloadSnapshot
            if (prev.phase == UpdateDownloadPhase.DOWNLOADING) {
                PetRuntimeBus.publishUpdateDownload(
                    UpdateDownloadSnapshot(
                        phase = UpdateDownloadPhase.CANCELLED,
                        version = prev.version,
                    ),
                )
            }
        }
    }

    fun dismissNotification(context: Context? = null) {
        safeInvokeNotification { activeNotificationSink?.onCancel() }
        if (context != null) {
            cancelSystemNotification(context.applicationContext)
        }
    }

    fun resetToIdle(context: Context? = null) {
        if (downloading.get()) return
        dismissNotification(context)
        PetRuntimeBus.publishUpdateDownload(UpdateDownloadSnapshot())
    }

    fun formatProgressDetail(snapshot: UpdateDownloadSnapshot): String {
        val speedSuffix = formatSpeed(snapshot.speedBytesPerSec).let { if (it.isEmpty()) "" else " · $it" }
        if (snapshot.downloadedBytes <= 0L) {
            return "正在连接更新服务器…"
        }
        val dlMb = formatMegabytes(snapshot.downloadedBytes)
        return if (snapshot.totalBytes > 0L) {
            val pct = snapshot.progressPercent.coerceIn(0, 99)
            val totMb = formatMegabytes(snapshot.totalBytes)
            "已下载 $dlMb / $totMb ($pct%)$speedSuffix"
        } else {
            "已下载 $dlMb$speedSuffix"
        }
    }

    fun formatSpeed(speedBytesPerSec: Long): String = when {
        speedBytesPerSec >= 1024L * 1024L ->
            String.format(Locale.US, "%.1f MB/s", speedBytesPerSec / (1024.0 * 1024.0))
        speedBytesPerSec >= 1024L ->
            String.format(Locale.US, "%.0f KB/s", speedBytesPerSec / 1024.0)
        else -> ""
    }

    fun formatMegabytes(bytes: Long): String {
        val mb = bytes.coerceAtLeast(0L) / (1024.0 * 1024.0)
        return String.format(Locale.US, "%.1f MB", mb)
    }

    internal fun startDownloadInternal(
        release: ReleaseInfo,
        updatesDir: File,
        notificationSink: UpdateDownloadNotificationSink,
        streamDownloader: ((url: String, destFile: File, expectedSize: Long, cancelled: AtomicBoolean, onProgress: ((Long, Long) -> Unit)?) -> Unit)? = null,
        clockMs: () -> Long = System::currentTimeMillis,
    ): Boolean {
        if (!downloading.compareAndSet(false, true)) {
            return false
        }
        val cancelFlag = AtomicBoolean(false)
        activeCancelFlag = cancelFlag
        activeNotificationSink = notificationSink

        val initial = UpdateDownloadSnapshot(
            phase = UpdateDownloadPhase.DOWNLOADING,
            version = release.version,
            downloadedBytes = 0L,
            totalBytes = release.sizeBytes.coerceAtLeast(0L),
            speedBytesPerSec = 0L,
        )
        PetRuntimeBus.publishUpdateDownload(initial)
        safeInvokeNotification { notificationSink.onDownloading(initial) }

        val worker = Thread(
            {
                var lastBusEmitMs = 0L
                var lastNotifEmitMs = 0L
                var speedWindowStartMs = clockMs()
                var speedWindowStartBytes = -1L
                var smoothedBps = 0.0
                try {
                    val apkFile = UpdateChecker.downloadAndVerifyApk(
                        release = release,
                        updatesDir = updatesDir,
                        cancelled = cancelFlag,
                        onProgress = { downloaded, total ->
                            val now = clockMs()
                            if (speedWindowStartBytes < 0L || downloaded < speedWindowStartBytes) {
                                speedWindowStartBytes = downloaded
                                speedWindowStartMs = now
                            }
                            val elapsedMs = now - speedWindowStartMs
                            if (elapsedMs >= SPEED_WINDOW_MS) {
                                val instBps = ((downloaded - speedWindowStartBytes) * 1000.0) / elapsedMs
                                smoothedBps = if (smoothedBps <= 0.0) {
                                    instBps
                                } else {
                                    smoothedBps * 0.65 + instBps * 0.35
                                }
                                speedWindowStartBytes = downloaded
                                speedWindowStartMs = now
                            }

                            val snapshot = UpdateDownloadSnapshot(
                                phase = UpdateDownloadPhase.DOWNLOADING,
                                version = release.version,
                                downloadedBytes = downloaded.coerceAtLeast(0L),
                                totalBytes = total.coerceAtLeast(0L),
                                speedBytesPerSec = smoothedBps.toLong().coerceAtLeast(0L),
                            )

                            val reachedEnd = total > 0L && downloaded >= total
                            if (reachedEnd || now - lastBusEmitMs >= BUS_THROTTLE_MS) {
                                lastBusEmitMs = now
                                PetRuntimeBus.publishUpdateDownload(snapshot)
                            }
                            if (reachedEnd || now - lastNotifEmitMs >= NOTIFICATION_THROTTLE_MS) {
                                lastNotifEmitMs = now
                                safeInvokeNotification { notificationSink.onDownloading(snapshot) }
                            }
                        },
                        streamDownloader = streamDownloader,
                    )

                    val finalSize = apkFile.length().coerceAtLeast(0L)
                    val readySnapshot = UpdateDownloadSnapshot(
                        phase = UpdateDownloadPhase.READY,
                        version = release.version,
                        downloadedBytes = finalSize,
                        totalBytes = finalSize,
                        speedBytesPerSec = 0L,
                        apkPath = apkFile.absolutePath,
                    )
                    downloading.set(false)
                    activeCancelFlag = null
                    PetRuntimeBus.publishUpdateDownload(readySnapshot)
                    safeInvokeNotification { notificationSink.onReady(readySnapshot) }
                } catch (_: UpdateCancelledException) {
                    val cancelledSnapshot = UpdateDownloadSnapshot(
                        phase = UpdateDownloadPhase.CANCELLED,
                        version = release.version,
                    )
                    downloading.set(false)
                    activeCancelFlag = null
                    PetRuntimeBus.publishUpdateDownload(cancelledSnapshot)
                    safeInvokeNotification { notificationSink.onCancel() }
                } catch (exc: Exception) {
                    val errMsg = exc.message?.takeIf { it.isNotBlank() } ?: exc.javaClass.simpleName
                    val failedSnapshot = UpdateDownloadSnapshot(
                        phase = UpdateDownloadPhase.FAILED,
                        version = release.version,
                        errorMessage = errMsg,
                    )
                    downloading.set(false)
                    activeCancelFlag = null
                    PetRuntimeBus.publishUpdateDownload(failedSnapshot)
                    safeInvokeNotification { notificationSink.onFailed(failedSnapshot) }
                }
            },
            "xiaomi-apk-bg-download",
        )
        activeWorkerThread = worker
        worker.start()
        return true
    }

    internal fun awaitCurrentWorkerForTest(timeoutMs: Long = 5_000L) {
        try {
            activeWorkerThread?.join(timeoutMs)
        } catch (_: InterruptedException) {
        }
    }

    private fun safeInvokeNotification(action: () -> Unit) {
        try {
            action()
        } catch (_: SecurityException) {
            // Android 13+ without POST_NOTIFICATIONS permission: ignore safely so download continues.
        } catch (_: Throwable) {
        }
    }

    private fun cancelSystemNotification(appContext: Context) {
        safeInvokeNotification {
            val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            nm?.cancel(NOTIFICATION_ID)
        }
    }

    private class AndroidNotificationSink(
        private val appContext: Context,
    ) : UpdateDownloadNotificationSink {

        private val notificationManager: NotificationManager?
            get() = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager

        private fun ensureChannel(nm: NotificationManager) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val existing = nm.getNotificationChannel(CHANNEL_UPDATE_DOWNLOAD)
                if (existing == null) {
                    val channel = NotificationChannel(
                        CHANNEL_UPDATE_DOWNLOAD,
                        "应用更新下载",
                        NotificationManager.IMPORTANCE_LOW,
                    ).apply {
                        description = "显示小咪新版本安装包后台下载进度"
                        setShowBadge(false)
                        enableVibration(false)
                        setSound(null, null)
                    }
                    nm.createNotificationChannel(channel)
                }
            }
        }

        private fun buildReturnIntent(apkPath: String?): PendingIntent {
            val intent = Intent(appContext, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or
                    Intent.FLAG_ACTIVITY_CLEAR_TOP or
                    Intent.FLAG_ACTIVITY_NEW_TASK
                putExtra(EXTRA_OPEN_UPDATE_CARD, true)
                if (!apkPath.isNullOrBlank()) {
                    putExtra(EXTRA_INSTALL_APK_PATH, apkPath)
                }
            }
            val requestCode = if (apkPath.isNullOrBlank()) 410 else 411
            return PendingIntent.getActivity(
                appContext,
                requestCode,
                intent,
                PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
            )
        }

        override fun onDownloading(snapshot: UpdateDownloadSnapshot) {
            val nm = notificationManager ?: return
            ensureChannel(nm)
            val indeterminate = snapshot.totalBytes <= 0L
            val progress = if (indeterminate) 0 else snapshot.progressPercent.coerceIn(0, 99)
            val notif = NotificationCompat.Builder(appContext, CHANNEL_UPDATE_DOWNLOAD)
                .setSmallIcon(R.drawable.ic_pet_notification)
                .setContentTitle("正在下载小咪 v${snapshot.version}")
                .setContentText(formatProgressDetail(snapshot))
                .setProgress(if (indeterminate) 0 else 100, progress, indeterminate)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setSilent(true)
                .setAutoCancel(false)
                .setContentIntent(buildReturnIntent(apkPath = null))
                .build()
            nm.notify(NOTIFICATION_ID, notif)
        }

        override fun onReady(snapshot: UpdateDownloadSnapshot) {
            val nm = notificationManager ?: return
            ensureChannel(nm)
            val notif = NotificationCompat.Builder(appContext, CHANNEL_UPDATE_DOWNLOAD)
                .setSmallIcon(R.drawable.ic_pet_notification)
                .setContentTitle("下载完成，点击安装 v${snapshot.version}")
                .setContentText("安装包已通过 SHA-256 校验，点击返回应用安装")
                .setProgress(0, 0, false)
                .setOngoing(false)
                .setSilent(true)
                .setAutoCancel(true)
                .setContentIntent(buildReturnIntent(apkPath = snapshot.apkPath))
                .build()
            nm.notify(NOTIFICATION_ID, notif)
        }

        override fun onFailed(snapshot: UpdateDownloadSnapshot) {
            val nm = notificationManager ?: return
            ensureChannel(nm)
            val notif = NotificationCompat.Builder(appContext, CHANNEL_UPDATE_DOWNLOAD)
                .setSmallIcon(R.drawable.ic_pet_notification)
                .setContentTitle("小咪 v${snapshot.version} 下载失败")
                .setContentText(snapshot.errorMessage ?: "网络异常，点击返回应用重试")
                .setProgress(0, 0, false)
                .setOngoing(false)
                .setSilent(true)
                .setAutoCancel(true)
                .setContentIntent(buildReturnIntent(apkPath = null))
                .build()
            nm.notify(NOTIFICATION_ID, notif)
        }

        override fun onCancel() {
            notificationManager?.cancel(NOTIFICATION_ID)
        }
    }
}
