package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.data.InMemoryPetKeyValueStore
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.engine.UpdateCheckResult
import com.xiaomi.desktoppet.engine.UpdateChecker
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class UpdateCheckerTest {

    private val samplePagesManifest = """
        {
          "tag_name": "v1.4.0",
          "name": "小咪桌面宠物 v1.4.0",
          "published_at": "2026-12-03T08:00:00Z",
          "html_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/tag/v1.4.0",
          "body": "## 更新内容\n- 新增自动检查更新\n- 优化悬浮体验",
          "assets": [
            {
              "name": "XiaoMi-Pet-v1.4.0-Windows-x64.zip",
              "size": 45000000,
              "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip",
              "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Windows-x64.zip"
            },
            {
              "name": "XiaoMi-Pet-v1.4.0-Android.apk",
              "size": 14300000,
              "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Android.apk",
              "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Android.apk",
              "digest": "sha256:abc"
            }
          ]
        }
    """.trimIndent()

    private val sampleGitHubRelease = """
        {
          "tag_name": "v1.4.0",
          "name": "小咪桌面宠物 v1.4.0",
          "published_at": "2026-12-03T08:00:00Z",
          "html_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/tag/v1.4.0",
          "body": "GitHub API 回退说明",
          "assets": [
            {
              "name": "XiaoMi-Pet-v1.4.0-Android.apk",
              "browser_download_url": "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Android.apk"
            }
          ]
        }
    """.trimIndent()

    @Test
    fun semverComparisonAndNewerChecksHandlePrefixesAndMultiDigitParts() {
        assertEquals(listOf(1, 3, 3), UpdateChecker.parseVersionParts("v1.3.3"))
        assertEquals(listOf(1, 10, 2), UpdateChecker.parseVersionParts("1.10.2"))
        assertTrue(UpdateChecker.parseVersionParts("invalid").isEmpty())

        assertEquals(0, UpdateChecker.compareVersions("v1.3.3", "1.3.3"))
        assertEquals(0, UpdateChecker.compareVersions("1.3", "1.3.0"))
        assertTrue(UpdateChecker.compareVersions("1.10.0", "1.9.9") > 0)
        assertTrue(UpdateChecker.compareVersions("1.3.3", "1.3.4") < 0)

        assertTrue(UpdateChecker.isNewerVersion("v1.3.4", "1.3.3"))
        assertFalse(UpdateChecker.isNewerVersion("v1.3.3", "1.3.3"))
        assertFalse(UpdateChecker.isNewerVersion("1.3.2", "1.3.3"))
        assertFalse(UpdateChecker.isNewerVersion("not-semver", "1.3.3"))

        assertTrue(UpdateChecker.isSameVersion("v1.4.0", "1.4.0"))
        assertFalse(UpdateChecker.isSameVersion("1.4.0", "1.4.1"))
        assertFalse(UpdateChecker.isSameVersion("", "1.4.0"))
    }

    @Test
    fun pagesManifestResolvesRelativeMirrorUrlAndMatchesApkAsset() {
        assertEquals(
            "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
            UpdateChecker.resolveMirrorUrl("./downloads/XiaoMi-Pet-v1.4.0-Android.apk"),
        )
        assertEquals(
            "https://example.com/app.apk",
            UpdateChecker.resolveMirrorUrl("https://example.com/app.apk"),
        )
        assertNull(UpdateChecker.resolveMirrorUrl(""))

        val release = UpdateChecker.parsePagesManifest(samplePagesManifest)
        assertNotNull(release)
        release!!
        assertEquals("1.4.0", release.version)
        assertEquals("v1.4.0", release.tagName)
        assertEquals("XiaoMi-Pet-v1.4.0-Android.apk", release.assetName)
        assertEquals(
            "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
            release.downloadUrl,
        )
        assertEquals("pages", release.source)
        assertTrue(release.notes.contains("新增自动检查更新"))
    }

    @Test
    fun missingApkAssetFallsBackToReleasePageUrl() {
        val noApkJson = """
            {
              "tag_name": "v1.4.0",
              "name": "v1.4.0",
              "assets": [
                {
                  "name": "XiaoMi-Pet-v1.4.0-Windows-x64.zip",
                  "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Windows-x64.zip"
                }
              ]
            }
        """.trimIndent()

        val release = UpdateChecker.parsePagesManifest(noApkJson)
        assertNotNull(release)
        assertEquals(UpdateChecker.RELEASE_PAGE_URL, release!!.downloadUrl)
        assertEquals("", release.assetName)
    }

    @Test
    fun checkForUpdateFallsBackToGitHubApiWhenPagesFails() {
        val requestedUrls = mutableListOf<String>()
        val result = UpdateChecker.checkForUpdate(
            currentVersion = "1.3.3",
            fetcher = { url ->
                requestedUrls += url
                if (url == UpdateChecker.PAGES_MANIFEST_URL) {
                    throw IOException("pages timeout")
                }
                sampleGitHubRelease
            },
        )

        assertEquals(
            listOf(UpdateChecker.PAGES_MANIFEST_URL, UpdateChecker.GITHUB_LATEST_RELEASE_URL),
            requestedUrls,
        )
        assertTrue(result is UpdateCheckResult.Available)
        val available = result as UpdateCheckResult.Available
        assertEquals("github", available.release.source)
        assertEquals("1.4.0", available.release.version)
        assertEquals(
            "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Android.apk",
            available.release.downloadUrl,
        )
    }

    @Test
    fun checkForUpdateReturnsUpToDateAndHandlesTotalNetworkFailureSafely() {
        val upToDate = UpdateChecker.checkForUpdate(
            currentVersion = "1.4.0",
            fetcher = { samplePagesManifest },
        )
        assertTrue(upToDate is UpdateCheckResult.UpToDate)
        assertEquals("1.4.0", (upToDate as UpdateCheckResult.UpToDate).latestVersion)

        val err = UpdateChecker.checkForUpdate(
            currentVersion = "1.3.3",
            fetcher = { throw IOException("no network") },
        )
        assertTrue(err is UpdateCheckResult.Error)
        assertTrue((err as UpdateCheckResult.Error).message.contains("no network"))
    }

    @Test
    fun autoCheckThrottleAndUpdatePreferencesPersistCorrectly() {
        val now = 1_000_000_000L
        assertTrue(UpdateChecker.shouldAutoCheck(true, 0L, now))
        assertFalse(UpdateChecker.shouldAutoCheck(false, 0L, now))
        assertFalse(UpdateChecker.shouldAutoCheck(true, now - 1_000L, now))
        assertTrue(
            UpdateChecker.shouldAutoCheck(
                true,
                now - UpdateChecker.AUTO_CHECK_INTERVAL_MS,
                now,
            ),
        )

        val store = InMemoryPetKeyValueStore()
        val repo = PetPreferencesRepository(store)

        // Fresh/legacy store defaults
        val defaults = repo.loadAppConfig(listOf("xiaomi"))
        assertTrue(defaults.autoCheckUpdates)
        assertEquals("", defaults.ignoredUpdateVersion)
        assertEquals(0L, defaults.lastUpdateCheckMs)

        // Persist via saveAppConfig
        repo.saveAppConfig(
            defaults.copy(
                autoCheckUpdates = false,
                ignoredUpdateVersion = " 1.4.0 ",
                lastUpdateCheckMs = now,
            ),
        )
        val reloaded = repo.loadAppConfig(listOf("xiaomi"))
        assertFalse(reloaded.autoCheckUpdates)
        assertEquals("1.4.0", reloaded.ignoredUpdateVersion)
        assertEquals(now, reloaded.lastUpdateCheckMs)

        // Partial update via saveUpdateSettings
        repo.saveUpdateSettings(autoCheckUpdates = true, ignoredUpdateVersion = "1.5.0")
        val updated = repo.loadAppConfig(listOf("xiaomi"))
        assertTrue(updated.autoCheckUpdates)
        assertEquals("1.5.0", updated.ignoredUpdateVersion)
        assertEquals(now, updated.lastUpdateCheckMs)
    }

    @Test
    fun downloadApkFallsBackVerifiesSha256AndHandlesCancellation() {
        val tempDir = kotlin.io.path.createTempDirectory("xiaomi_apk_test").toFile()
        try {
            val payload = "FAKE-APK-BYTES-FOR-V134".toByteArray()
            val expectedSha = java.security.MessageDigest.getInstance("SHA-256")
                .digest(payload)
                .joinToString("") { "%02x".format(it) }

            val stale = java.io.File(tempDir, "old.apk").apply { writeText("stale") }
            assertTrue(stale.isFile)

            val release = com.xiaomi.desktoppet.engine.ReleaseInfo(
                version = "1.4.0",
                tagName = "v1.4.0",
                name = "v1.4.0",
                notes = "test",
                publishedAt = "",
                downloadUrl = "https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                fallbackDownloadUrl = "https://github.example/XiaoMi-Pet-v1.4.0-Android.apk",
                pageUrl = UpdateChecker.RELEASE_PAGE_URL,
                assetName = "XiaoMi-Pet-v1.4.0-Android.apk",
                sha256 = expectedSha,
                sizeBytes = payload.size.toLong(),
            )
            assertTrue(UpdateChecker.canInAppDownload(release))

            val tried = mutableListOf<String>()
            val outApk = UpdateChecker.downloadApkToFile(
                release = release,
                updatesDir = tempDir,
                streamDownloader = { url, dest, _, _, onProgress ->
                    tried += url
                    if (url.contains("pages.example")) throw IOException("mirror timeout")
                    dest.writeBytes(payload)
                    onProgress?.invoke(payload.size.toLong(), payload.size.toLong())
                },
            )
            assertEquals(listOf(release.downloadUrl, release.fallbackDownloadUrl), tried)
            assertFalse("Stale cached APK should be cleaned", stale.exists())
            assertTrue(outApk.isFile)
            assertEquals(payload.size.toLong(), outApk.length())

            // Fast-path cache reuse: calling again with same verified APK makes zero network calls
            var reusedNetworkCalls = 0
            val reusedApk = UpdateChecker.downloadApkToFile(
                release = release,
                updatesDir = tempDir,
                streamDownloader = { _, _, _, _, _ -> reusedNetworkCalls += 1 },
            )
            assertEquals(0, reusedNetworkCalls)
            assertEquals(outApk.absolutePath, reusedApk.absolutePath)

            // Partial tmp file from a timeout is preserved for Range resume across fallback URLs
            outApk.delete()
            val half = payload.size / 2
            var resumeStartOffset = -1L
            val resumedApk = UpdateChecker.downloadApkToFile(
                release = release,
                updatesDir = tempDir,
                streamDownloader = { url, dest, _, _, _ ->
                    if (url.contains("pages.example")) {
                        dest.writeBytes(payload.copyOfRange(0, half))
                        throw IOException("Read timed out")
                    }
                    resumeStartOffset = dest.length()
                    dest.appendBytes(payload.copyOfRange(half, payload.size))
                },
            )
            assertEquals(half.toLong(), resumeStartOffset)
            assertEquals(payload.size.toLong(), resumedApk.length())

            // SHA-256 mismatch must throw
            resumedApk.delete()
            var shaFailed = false
            try {
                UpdateChecker.downloadApkToFile(
                    release = release.copy(sha256 = "0".repeat(64)),
                    updatesDir = tempDir,
                    streamDownloader = { _, dest, _, _, _ -> dest.writeBytes(payload) },
                )
            } catch (exc: IllegalStateException) {
                shaFailed = exc.message?.contains("SHA-256") == true
            }
            assertTrue("Expected SHA-256 verification failure", shaFailed)

            // Cancellation must throw UpdateCancelledException
            var cancelledThrown = false
            try {
                UpdateChecker.downloadApkToFile(
                    release = release,
                    updatesDir = tempDir,
                    cancelled = java.util.concurrent.atomic.AtomicBoolean(true),
                    streamDownloader = { _, dest, _, _, _ -> dest.writeBytes(payload) },
                )
            } catch (_: com.xiaomi.desktoppet.engine.UpdateCancelledException) {
                cancelledThrown = true
            }
            assertTrue("Expected UpdateCancelledException", cancelledThrown)
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test
    fun mirrorUrlsCandidatePriorityAndTamperedMirrorSha256Fallback() {
        val ghUrl = "https://github.com/dayun25/xiaomi-desktop-pet/releases/download/v1.4.0/XiaoMi-Pet-v1.4.0-Android.apk"
        val manifestWithMirrors = """
            {
              "tag_name": "v1.4.0",
              "name": "小咪桌面宠物 v1.4.0",
              "published_at": "2026-12-03T08:00:00Z",
              "body": "多源镜像测试",
              "assets": [
                {
                  "name": "XiaoMi-Pet-v1.4.0-Android.apk",
                  "size": 14300000,
                  "mirror_url": "./downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                  "mirror_urls": [
                    "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
                    "http://insecure.example.com/ignored.apk",
                    "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
                    "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Android.apk"
                  ],
                  "browser_download_url": "$ghUrl",
                  "digest": "sha256:${"a".repeat(64)}"
                }
              ]
            }
        """.trimIndent()

        val parsed = UpdateChecker.parsePagesManifest(manifestWithMirrors)
        assertNotNull(parsed)
        parsed!!
        assertEquals(
            listOf(
                "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
                "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
            ),
            parsed.mirrorUrls,
        )

        val candidates = UpdateChecker.buildDownloadCandidates(parsed)
        assertEquals(
            listOf(
                "https://cdn1.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
                "https://cdn2.example.com/XiaoMi-Pet-v1.4.0-Android.apk",
                "https://ghfast.top/$ghUrl",
                "https://gh-proxy.com/$ghUrl",
                "https://dayun25.github.io/xiaomi-desktop-pet/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                ghUrl,
            ),
            candidates,
        )

        // Legacy manifest without mirror_urls stays compatible and still appends CN GitHub proxy candidates
        val legacy = UpdateChecker.parsePagesManifest(samplePagesManifest)!!
        assertTrue(legacy.mirrorUrls.isEmpty())
        val legacyCandidates = UpdateChecker.buildDownloadCandidates(legacy)
        assertEquals("https://ghfast.top/$ghUrl", legacyCandidates.first())
        assertEquals(legacy.downloadUrl, legacyCandidates[legacyCandidates.size - 2])
        assertEquals(legacy.fallbackDownloadUrl, legacyCandidates.last())

        // Tampered mirror #1 must be rejected & deleted, then fallback to next clean mirror
        val tempDir = kotlin.io.path.createTempDirectory("xiaomi_mirror_test").toFile()
        try {
            val goodPayload = "AUTHENTIC-APK-BYTES-V140".toByteArray()
            val goodSha = java.security.MessageDigest.getInstance("SHA-256")
                .digest(goodPayload)
                .joinToString("") { "%02x".format(it) }

            val release = com.xiaomi.desktoppet.engine.ReleaseInfo(
                version = "1.4.0",
                tagName = "v1.4.0",
                name = "v1.4.0",
                notes = "test",
                publishedAt = "",
                downloadUrl = "https://pages.example/downloads/XiaoMi-Pet-v1.4.0-Android.apk",
                fallbackDownloadUrl = ghUrl,
                pageUrl = UpdateChecker.RELEASE_PAGE_URL,
                assetName = "XiaoMi-Pet-v1.4.0-Android.apk",
                sha256 = goodSha,
                sizeBytes = goodPayload.size.toLong(),
                mirrorUrls = listOf("https://tampered.example/app.apk"),
            )

            val attempted = mutableListOf<String>()
            val outApk = UpdateChecker.downloadAndVerifyApk(
                release = release,
                updatesDir = tempDir,
                streamDownloader = { url, dest, _, _, onProgress ->
                    attempted += url
                    when {
                        url.contains("tampered.example") -> dest.writeBytes("TAMPERED-HTML".toByteArray())
                        url.contains("ghfast.top") -> throw IOException("proxy 502")
                        else -> {
                            dest.writeBytes(goodPayload)
                            onProgress?.invoke(goodPayload.size.toLong(), goodPayload.size.toLong())
                        }
                    }
                },
            )
            assertEquals(
                listOf(
                    "https://tampered.example/app.apk",
                    "https://ghfast.top/$ghUrl",
                    "https://gh-proxy.com/$ghUrl",
                ),
                attempted,
            )
            assertTrue(outApk.isFile)
            assertEquals(goodPayload.size.toLong(), outApk.length())

            // When all mirrors serve tampered payloads, bad files are cleaned up and SHA-256 error is thrown
            outApk.delete()
            var shaRejected = false
            try {
                UpdateChecker.downloadAndVerifyApk(
                    release = release,
                    updatesDir = tempDir,
                    streamDownloader = { _, dest, _, _, _ ->
                        dest.writeBytes("EVIL-TAMPERED-APK".toByteArray())
                    },
                )
            } catch (exc: IllegalStateException) {
                shaRejected = exc.message?.contains("SHA-256") == true
            }
            assertTrue("Expected SHA-256 rejection for all tampered mirrors", shaRejected)
            assertFalse(outApk.exists())
            assertFalse(java.io.File(tempDir, "${release.assetName}.tmp").exists())
        } finally {
            tempDir.deleteRecursively()
        }
    }

    @Test
    fun rankDownloadCandidatesPrefersFastestHealthyMirror() {
        val urls = listOf(
            "https://dead.example/app.apk",
            "https://slow.example/app.apk",
            "https://fast.example/app.apk",
            "https://medium.example/app.apk",
        )
        val latencies = mapOf(
            "https://dead.example/app.apk" to null,
            "https://slow.example/app.apk" to 1200L,
            "https://fast.example/app.apk" to 110L,
            "https://medium.example/app.apk" to 420L,
        )
        val ranked = UpdateChecker.rankDownloadCandidates(
            urls = urls,
            probeFn = { u, _ -> latencies[u] },
        )
        assertEquals(
            listOf(
                "https://fast.example/app.apk",
                "https://medium.example/app.apk",
                "https://slow.example/app.apk",
                "https://dead.example/app.apk",
            ),
            ranked,
        )
    }
}
