package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.engine.ReleaseInfo
import com.xiaomi.desktoppet.engine.UpdateChecker
import com.xiaomi.desktoppet.engine.UpdateDownloadManager
import com.xiaomi.desktoppet.engine.UpdateDownloadNotificationSink
import com.xiaomi.desktoppet.engine.UpdateDownloadPhase
import com.xiaomi.desktoppet.engine.UpdateDownloadSnapshot
import com.xiaomi.desktoppet.overlay.PetRuntimeBus
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class UpdateDownloadManagerTest {

    @After
    fun tearDown() {
        UpdateDownloadManager.cancelDownload()
        UpdateDownloadManager.awaitCurrentWorkerForTest(3_000L)
        UpdateDownloadManager.resetToIdle()
    }

    private fun sha256Hex(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    @Test
    fun backgroundDownloadBroadcastsProgressReplaysToLateSubscribersAndSurvivesNotificationSecurityException() {
        val tempDir = kotlin.io.path.createTempDirectory("xiaomi_dl_mgr_test").toFile()
        try {
            val payload = ByteArray(64 * 1024) { (it % 251).toByte() }
            val release = ReleaseInfo(
                version = "1.4.0",
                tagName = "v1.4.0",
                name = "v1.4.0",
                notes = "test",
                publishedAt = "",
                downloadUrl = "https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                pageUrl = UpdateChecker.RELEASE_PAGE_URL,
                assetName = "XiaoMi-Pet-v1.4.0-Android.apk",
                sha256 = sha256Hex(payload),
                sizeBytes = payload.size.toLong(),
            )

            val receivedSnapshots = CopyOnWriteArrayList<UpdateDownloadSnapshot>()
            val listener: (UpdateDownloadSnapshot) -> Unit = { receivedSnapshots.add(it) }
            PetRuntimeBus.subscribeUpdateDownload(listener)

            var notificationAttempts = 0
            val throwingSink = object : UpdateDownloadNotificationSink {
                override fun onDownloading(snapshot: UpdateDownloadSnapshot) {
                    notificationAttempts++
                    throw SecurityException("Missing POST_NOTIFICATIONS permission")
                }

                override fun onReady(snapshot: UpdateDownloadSnapshot) {
                    notificationAttempts++
                    throw SecurityException("Missing POST_NOTIFICATIONS permission")
                }

                override fun onFailed(snapshot: UpdateDownloadSnapshot) {
                    notificationAttempts++
                }

                override fun onCancel() {
                    notificationAttempts++
                }
            }

            var fakeTimeMs = 1_000L
            val started = UpdateDownloadManager.startDownloadInternal(
                release = release,
                updatesDir = tempDir,
                notificationSink = throwingSink,
                clockMs = { fakeTimeMs },
                streamDownloader = { _, dest, _, _, onProgress ->
                    val half = payload.size / 2
                    dest.writeBytes(payload.copyOfRange(0, half))
                    onProgress?.invoke(half.toLong(), payload.size.toLong())
                    fakeTimeMs += 600L
                    dest.appendBytes(payload.copyOfRange(half, payload.size))
                    onProgress?.invoke(payload.size.toLong(), payload.size.toLong())
                },
            )
            assertTrue(started)
            UpdateDownloadManager.awaitCurrentWorkerForTest(5_000L)
            PetRuntimeBus.unsubscribeUpdateDownload(listener)

            assertTrue("Expected notification calls even when SecurityException is thrown", notificationAttempts >= 2)
            assertFalse(UpdateDownloadManager.isDownloading())

            val finalSnapshot = PetRuntimeBus.updateDownloadSnapshot
            assertEquals(UpdateDownloadPhase.READY, finalSnapshot.phase)
            assertEquals("1.4.0", finalSnapshot.version)
            assertNotNull(finalSnapshot.apkPath)
            assertTrue(java.io.File(finalSnapshot.apkPath!!).isFile)

            // Late subscriber (e.g. MainActivity recreated / resumed from background) immediately gets latest snapshot
            val lateReceived = CopyOnWriteArrayList<UpdateDownloadSnapshot>()
            val lateListener: (UpdateDownloadSnapshot) -> Unit = { lateReceived.add(it) }
            PetRuntimeBus.subscribeUpdateDownload(lateListener)
            PetRuntimeBus.unsubscribeUpdateDownload(lateListener)
            assertEquals(1, lateReceived.size)
            assertEquals(UpdateDownloadPhase.READY, lateReceived.first().phase)
            assertEquals(finalSnapshot.apkPath, lateReceived.first().apkPath)

            // Verify downloading progress event had computed speed
            val downloadingWithSpeed = receivedSnapshots.any {
                it.phase == UpdateDownloadPhase.DOWNLOADING && it.speedBytesPerSec > 0L
            }
            assertTrue("Expected speedBytesPerSec > 0 during download", downloadingWithSpeed)
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test
    fun cancelDownloadStopsWorkerPublishesCancelledAndClearsNotification() {
        val tempDir = kotlin.io.path.createTempDirectory("xiaomi_dl_cancel_test").toFile()
        try {
            val release = ReleaseInfo(
                version = "1.4.0",
                tagName = "v1.4.0",
                name = "v1.4.0",
                notes = "test",
                publishedAt = "",
                downloadUrl = "https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                pageUrl = UpdateChecker.RELEASE_PAGE_URL,
                assetName = "XiaoMi-Pet-v1.4.0-Android.apk",
                sizeBytes = 10_000L,
            )

            val startedLatch = CountDownLatch(1)
            var cancelCalled = false
            val sink = object : UpdateDownloadNotificationSink {
                override fun onDownloading(snapshot: UpdateDownloadSnapshot) {}
                override fun onReady(snapshot: UpdateDownloadSnapshot) {}
                override fun onFailed(snapshot: UpdateDownloadSnapshot) {}
                override fun onCancel() {
                    cancelCalled = true
                }
            }

            assertTrue(
                UpdateDownloadManager.startDownloadInternal(
                    release = release,
                    updatesDir = tempDir,
                    notificationSink = sink,
                    streamDownloader = { _, _, _, cancelled, _ ->
                        startedLatch.countDown()
                        val deadline = System.currentTimeMillis() + 3_000L
                        while (!cancelled.get() && System.currentTimeMillis() < deadline) {
                            Thread.sleep(10L)
                        }
                        if (cancelled.get()) {
                            throw com.xiaomi.desktoppet.engine.UpdateCancelledException()
                        }
                    },
                ),
            )
            assertTrue(startedLatch.await(2, TimeUnit.SECONDS))
            UpdateDownloadManager.cancelDownload()
            UpdateDownloadManager.awaitCurrentWorkerForTest(3_000L)

            assertFalse(UpdateDownloadManager.isDownloading())
            assertTrue(cancelCalled)
            assertEquals(UpdateDownloadPhase.CANCELLED, PetRuntimeBus.updateDownloadSnapshot.phase)
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test
    fun failedDownloadPublishesErrorAndFormatsProgressText() {
        val tempDir = kotlin.io.path.createTempDirectory("xiaomi_dl_fail_test").toFile()
        try {
            val release = ReleaseInfo(
                version = "1.4.0",
                tagName = "v1.4.0",
                name = "v1.4.0",
                notes = "test",
                publishedAt = "",
                downloadUrl = "https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                pageUrl = UpdateChecker.RELEASE_PAGE_URL,
                assetName = "XiaoMi-Pet-v1.4.0-Android.apk",
            )
            var failedNotified = false
            val sink = object : UpdateDownloadNotificationSink {
                override fun onDownloading(snapshot: UpdateDownloadSnapshot) {}
                override fun onReady(snapshot: UpdateDownloadSnapshot) {}
                override fun onFailed(snapshot: UpdateDownloadSnapshot) {
                    failedNotified = true
                }
                override fun onCancel() {}
            }

            assertTrue(
                UpdateDownloadManager.startDownloadInternal(
                    release = release,
                    updatesDir = tempDir,
                    notificationSink = sink,
                    streamDownloader = { _, _, _, _, _ -> throw IOException("connection reset") },
                ),
            )
            UpdateDownloadManager.awaitCurrentWorkerForTest(3_000L)

            assertTrue(failedNotified)
            val snap = PetRuntimeBus.updateDownloadSnapshot
            assertEquals(UpdateDownloadPhase.FAILED, snap.phase)
            assertTrue(snap.errorMessage?.contains("connection reset") == true)

            val detail = UpdateDownloadManager.formatProgressDetail(
                UpdateDownloadSnapshot(
                    phase = UpdateDownloadPhase.DOWNLOADING,
                    version = "1.4.0",
                    downloadedBytes = 5L * 1024L * 1024L,
                    totalBytes = 10L * 1024L * 1024L,
                    speedBytesPerSec = 2L * 1024L * 1024L,
                ),
            )
            assertTrue(detail.contains("5.0 MB / 10.0 MB"))
            assertTrue(detail.contains("50%"))
            assertTrue(detail.contains("2.0 MB/s"))
        } finally {
            tempDir.deleteRecursively()
        }
    }
}
