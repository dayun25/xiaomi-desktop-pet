package com.xiaomi.desktoppet.engine

import org.json.JSONObject
import java.io.BufferedReader
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

data class ReleaseInfo(
    val version: String,
    val tagName: String,
    val name: String,
    val notes: String,
    val publishedAt: String,
    val downloadUrl: String,
    val pageUrl: String,
    val assetName: String = "",
    val source: String = "pages",
    val sha256: String = "",
    val fallbackDownloadUrl: String = "",
    val sizeBytes: Long = 0L,
    val mirrorUrls: List<String> = emptyList(),
)

class UpdateCancelledException(message: String = "已取消下载更新") : RuntimeException(message)

class SlowDownloadException(message: String = "当前线路速度较慢，自动切换备用镜像") : RuntimeException(message)

sealed class UpdateCheckResult {
    abstract val currentVersion: String

    data class Available(
        override val currentVersion: String,
        val release: ReleaseInfo,
    ) : UpdateCheckResult()

    data class UpToDate(
        override val currentVersion: String,
        val latestVersion: String,
    ) : UpdateCheckResult()

    data class Error(
        override val currentVersion: String,
        val message: String,
    ) : UpdateCheckResult()
}

object UpdateChecker {

    const val PAGES_BASE_URL = "https://dayun25.github.io/xiaomi-desktop-pet/"
    const val PAGES_MANIFEST_URL = "https://dayun25.github.io/xiaomi-desktop-pet/downloads/manifest.json"
    const val GITHUB_LATEST_RELEASE_URL = "https://api.github.com/repos/dayun25/xiaomi-desktop-pet/releases/latest"
    const val RELEASE_PAGE_URL = PAGES_BASE_URL

    const val AUTO_CHECK_INTERVAL_MS = 12L * 60L * 60L * 1000L
    const val DEFAULT_CONNECT_TIMEOUT_MS = 6_000
    const val DEFAULT_READ_TIMEOUT_MS = 7_000
    const val DOWNLOAD_CONNECT_TIMEOUT_MS = 15_000
    const val DOWNLOAD_READ_TIMEOUT_MS = 60_000
    const val DOWNLOAD_RETRY_ATTEMPTS = 4
    const val PROBE_TIMEOUT_MS = 3_500
    const val SLOW_SWITCH_WARMUP_MS = 4_000L
    const val SLOW_SWITCH_WINDOW_MS = 10_000L
    const val SLOW_SWITCH_MIN_BYTES_PER_SEC = 32L * 1024L

    val DEFAULT_GITHUB_PROXY_PREFIXES: List<String> = listOf(
        "https://ghfast.top/",
        "https://gh-proxy.com/",
    )

    private val VERSION_REGEX = Regex("^[vV]?\\s*(\\d+(?:\\.\\d+)*)")
    private val HEADING_PREFIX_REGEX = Regex("^#{1,6}\\s*")

    fun normalizeVersion(raw: String?): String {
        if (raw == null) return ""
        val trimmed = raw.trim()
        return if (trimmed.startsWith("v", ignoreCase = true)) {
            trimmed.substring(1).trim()
        } else {
            trimmed
        }
    }

    fun parseVersionParts(raw: String?): List<Int> {
        if (raw == null) return emptyList()
        val match = VERSION_REGEX.find(raw.trim()) ?: return emptyList()
        val group = match.groupValues.getOrNull(1).orEmpty()
        if (group.isEmpty()) return emptyList()
        return group.split('.').mapNotNull { it.toIntOrNull() }
    }

    fun compareVersions(v1: String?, v2: String?): Int {
        val p1 = parseVersionParts(v1)
        val p2 = parseVersionParts(v2)
        if (p1.isEmpty() && p2.isEmpty()) {
            return normalizeVersion(v1).compareTo(normalizeVersion(v2))
        }
        if (p1.isEmpty()) return -1
        if (p2.isEmpty()) return 1
        val maxLen = maxOf(p1.size, p2.size)
        for (i in 0 until maxLen) {
            val a = p1.getOrElse(i) { 0 }
            val b = p2.getOrElse(i) { 0 }
            if (a != b) return a.compareTo(b)
        }
        return 0
    }

    fun isNewerVersion(latest: String?, current: String?): Boolean {
        if (parseVersionParts(latest).isEmpty()) return false
        return compareVersions(latest, current) > 0
    }

    fun isSameVersion(v1: String?, v2: String?): Boolean {
        val n1 = normalizeVersion(v1)
        val n2 = normalizeVersion(v2)
        if (n1.isEmpty() || n2.isEmpty()) return false
        val p1 = parseVersionParts(n1)
        val p2 = parseVersionParts(n2)
        return if (p1.isNotEmpty() && p2.isNotEmpty()) {
            compareVersions(n1, n2) == 0
        } else {
            n1.equals(n2, ignoreCase = true)
        }
    }

    fun shouldAutoCheck(
        autoCheckEnabled: Boolean,
        lastCheckMs: Long,
        nowMs: Long,
        intervalMs: Long = AUTO_CHECK_INTERVAL_MS,
    ): Boolean {
        if (!autoCheckEnabled) return false
        if (lastCheckMs <= 0L) return true
        val elapsed = nowMs - lastCheckMs
        return elapsed >= intervalMs || elapsed < 0L
    }

    fun resolveMirrorUrl(
        rawUrl: String?,
        pagesBaseUrl: String = PAGES_BASE_URL,
    ): String? {
        val trimmed = rawUrl?.trim().orEmpty()
        if (trimmed.isEmpty()) return null
        if (trimmed.startsWith("https://", ignoreCase = true) ||
            trimmed.startsWith("http://", ignoreCase = true)
        ) {
            return trimmed
        }
        val base = pagesBaseUrl.trimEnd('/') + "/"
        val withoutDot = if (trimmed.startsWith("./")) trimmed.substring(2) else trimmed
        val relative = withoutDot.trimStart('/')
        if (relative.isEmpty()) return null
        return base + relative
    }

    fun summarizeReleaseNotes(body: String?, maxChars: Int = 420): String {
        if (body.isNullOrBlank()) return "包含最新体验优化与问题修复。"
        val lines = body.lineSequence()
            .map { it.trim() }
            .filter { it.isNotEmpty() }
            .map { HEADING_PREFIX_REGEX.replace(it, "") }
            .filter { it.isNotEmpty() }
            .toList()
        val text = lines.joinToString("\n").trim()
        if (text.isEmpty()) return "包含最新体验优化与问题修复。"
        return if (text.length > maxChars) {
            text.substring(0, maxChars - 1).trimEnd() + "…"
        } else {
            text
        }
    }

    fun parsePagesManifest(
        jsonText: String,
        pagesBaseUrl: String = PAGES_BASE_URL,
    ): ReleaseInfo? = parseReleaseJson(
        jsonText = jsonText,
        source = "pages",
        pagesBaseUrl = pagesBaseUrl,
    )

    fun parseGitHubRelease(jsonText: String): ReleaseInfo? = parseReleaseJson(
        jsonText = jsonText,
        source = "github",
        pagesBaseUrl = PAGES_BASE_URL,
    )

    fun parseReleaseJson(
        jsonText: String,
        source: String,
        pagesBaseUrl: String = PAGES_BASE_URL,
    ): ReleaseInfo? {
        val root = try {
            JSONObject(jsonText)
        } catch (_: Exception) {
            return null
        }

        val tagName = root.safeString("tag_name").trim()
        if (parseVersionParts(tagName).isEmpty()) return null

        val version = normalizeVersion(tagName)
        val name = root.safeString("name").trim().ifEmpty { "v$version" }
        val publishedAt = root.safeString("published_at").trim()
        val notes = summarizeReleaseNotes(root.safeString("body"))

        var matchedUrl = ""
        var matchedAssetName = ""
        var matchedSha256 = ""
        var matchedFallbackUrl = ""
        var matchedSizeBytes = 0L
        var matchedMirrorUrls: List<String> = emptyList()
        val assets = root.optJSONArray("assets")
        if (assets != null) {
            for (i in 0 until assets.length()) {
                val item = assets.optJSONObject(i) ?: continue
                val assetName = item.safeString("name").trim()
                if (!assetName.endsWith(".apk", ignoreCase = true)) continue
                val mirrorUrl = resolveMirrorUrl(item.safeString("mirror_url"), pagesBaseUrl)
                val browserUrl = item.safeString("browser_download_url").trim()
                    .takeIf { it.startsWith("https://", ignoreCase = true) || it.startsWith("http://", ignoreCase = true) }
                val candidate = mirrorUrl ?: browserUrl
                if (!candidate.isNullOrBlank()) {
                    matchedUrl = candidate
                    matchedAssetName = assetName
                    matchedSha256 = normalizeSha256(item.safeString("digest"))
                    matchedFallbackUrl = if (mirrorUrl != null && !browserUrl.isNullOrBlank() && browserUrl != mirrorUrl) {
                        browserUrl
                    } else {
                        ""
                    }
                    matchedSizeBytes = item.optLong("size", 0L).coerceAtLeast(0L)
                    matchedMirrorUrls = parseMirrorUrls(item.optJSONArray("mirror_urls"))
                    break
                }
            }
        }

        val downloadUrl = matchedUrl.ifEmpty { RELEASE_PAGE_URL }
        return ReleaseInfo(
            version = version,
            tagName = tagName,
            name = name,
            notes = notes,
            publishedAt = publishedAt,
            downloadUrl = downloadUrl,
            pageUrl = RELEASE_PAGE_URL,
            assetName = matchedAssetName,
            source = source,
            sha256 = matchedSha256,
            fallbackDownloadUrl = matchedFallbackUrl,
            sizeBytes = matchedSizeBytes,
            mirrorUrls = matchedMirrorUrls,
        )
    }

    fun checkForUpdate(
        currentVersion: String,
        fetcher: (String) -> String = ::httpGetText,
        pagesManifestUrl: String = PAGES_MANIFEST_URL,
        githubApiUrl: String = GITHUB_LATEST_RELEASE_URL,
        pagesBaseUrl: String = PAGES_BASE_URL,
    ): UpdateCheckResult {
        val cleanCurrent = normalizeVersion(currentVersion).ifEmpty { currentVersion.trim() }
        var lastError = ""
        var release: ReleaseInfo? = null

        val sources = listOf(
            "pages" to pagesManifestUrl,
            "github" to githubApiUrl,
        )
        for ((sourceName, url) in sources) {
            try {
                val raw = fetcher(url)
                val parsed = parseReleaseJson(
                    jsonText = raw,
                    source = sourceName,
                    pagesBaseUrl = pagesBaseUrl,
                )
                if (parsed != null) {
                    release = parsed
                    break
                }
                lastError = "$sourceName 更新清单格式无效"
            } catch (exc: Exception) {
                lastError = exc.message?.takeIf { it.isNotBlank() } ?: exc.javaClass.simpleName
            }
        }

        if (release == null) {
            return UpdateCheckResult.Error(
                currentVersion = cleanCurrent,
                message = lastError.ifBlank { "无法连接更新服务器" },
            )
        }

        return if (isNewerVersion(release.version, cleanCurrent)) {
            UpdateCheckResult.Available(
                currentVersion = cleanCurrent,
                release = release,
            )
        } else {
            UpdateCheckResult.UpToDate(
                currentVersion = cleanCurrent,
                latestVersion = release.version,
            )
        }
    }

    fun httpGetText(
        url: String,
        connectTimeoutMs: Int = DEFAULT_CONNECT_TIMEOUT_MS,
        readTimeoutMs: Int = DEFAULT_READ_TIMEOUT_MS,
    ): String {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = connectTimeoutMs
            readTimeout = readTimeoutMs
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "XiaoMi-Desktop-Pet-Android")
            setRequestProperty("Accept", "application/json")
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                throw IllegalStateException("HTTP $code")
            }
            BufferedReader(InputStreamReader(conn.inputStream, StandardCharsets.UTF_8)).use { reader ->
                return reader.readText()
            }
        } finally {
            conn.disconnect()
        }
    }

    fun normalizeSha256(raw: String?): String {
        val trimmed = raw?.trim()?.lowercase().orEmpty()
        val hex = if (trimmed.startsWith("sha256:")) trimmed.substring(7).trim() else trimmed
        return if (hex.length == 64 && hex.all { it in '0'..'9' || it in 'a'..'f' }) hex else ""
    }

    fun computeFileSha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        val buffer = ByteArray(32 * 1024)
        FileInputStream(file).use { input ->
            while (true) {
                val read = input.read(buffer)
                if (read <= 0) break
                digest.update(buffer, 0, read)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    fun verifyFileSha256(file: File, expectedDigest: String?): Boolean {
        val expected = normalizeSha256(expectedDigest)
        if (expected.isEmpty()) return true
        val actual = computeFileSha256(file)
        return MessageDigest.isEqual(
            actual.toByteArray(StandardCharsets.US_ASCII),
            expected.toByteArray(StandardCharsets.US_ASCII),
        )
    }

    fun canInAppDownload(release: ReleaseInfo): Boolean {
        val url = release.downloadUrl.trim().lowercase()
        val name = release.assetName.trim().lowercase()
        return url.endsWith(".apk") || name.endsWith(".apk")
    }

    fun buildDownloadCandidates(release: ReleaseInfo): List<String> {
        val candidates = ArrayList<String>()
        val seen = HashSet<String>()

        fun addCandidate(rawUrl: String?, requireHttps: Boolean = false) {
            val cleaned = rawUrl?.trim().orEmpty()
            if (cleaned.isEmpty()) return
            val valid = if (requireHttps) {
                cleaned.startsWith("https://", ignoreCase = true)
            } else {
                cleaned.startsWith("https://", ignoreCase = true) ||
                    cleaned.startsWith("http://", ignoreCase = true)
            }
            if (valid && seen.add(cleaned)) {
                candidates.add(cleaned)
            }
        }

        for (mirror in release.mirrorUrls) {
            addCandidate(mirror, requireHttps = true)
        }

        val githubUrl = listOf(release.fallbackDownloadUrl, release.downloadUrl)
            .map { it.trim() }
            .firstOrNull { it.startsWith("https://github.com/", ignoreCase = true) }
        if (!githubUrl.isNullOrBlank()) {
            for (prefix in DEFAULT_GITHUB_PROXY_PREFIXES) {
                addCandidate("${prefix.trimEnd('/')}/$githubUrl", requireHttps = true)
            }
        }

        addCandidate(release.downloadUrl)
        addCandidate(release.fallbackDownloadUrl)
        return candidates
    }

    private fun probeSingleUrlLatencyMs(url: String, timeoutMs: Int = PROBE_TIMEOUT_MS): Long? {
        val started = System.nanoTime()
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(url).openConnection() as HttpURLConnection).apply {
                requestMethod = "HEAD"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                instanceFollowRedirects = true
                setRequestProperty("User-Agent", "XiaoMi-Desktop-Pet-Android")
                setRequestProperty("Accept", "*/*")
            }
            val code = conn.responseCode
            if (code in 200..399) {
                ((System.nanoTime() - started) / 1_000_000L).coerceAtLeast(1L)
            } else {
                null
            }
        } catch (_: Exception) {
            null
        } finally {
            conn?.disconnect()
        }
    }

    fun rankDownloadCandidates(
        urls: List<String>,
        timeoutMs: Int = PROBE_TIMEOUT_MS,
        cancelled: AtomicBoolean = AtomicBoolean(false),
        probeFn: ((String, Int) -> Long?)? = null,
    ): List<String> {
        if (urls.size <= 1 || cancelled.get()) return urls
        val prober = probeFn ?: ::probeSingleUrlLatencyMs
        val executor = Executors.newFixedThreadPool(urls.size.coerceAtMost(6))
        val latencies = HashMap<String, Long>()
        try {
            val futures = LinkedHashMap<String, Future<Long?>>()
            for (u in urls) {
                futures[u] = executor.submit<Long?> { prober(u, timeoutMs) }
            }
            val deadlineNs = System.nanoTime() + (timeoutMs.toLong() + 1_500L) * 1_000_000L
            for ((u, future) in futures) {
                val remainMs = ((deadlineNs - System.nanoTime()) / 1_000_000L).coerceAtLeast(1L)
                val lat = try {
                    future.get(remainMs, TimeUnit.MILLISECONDS)
                } catch (_: Exception) {
                    future.cancel(true)
                    null
                }
                if (lat != null && lat >= 0L) {
                    latencies[u] = lat
                }
            }
        } finally {
            executor.shutdownNow()
        }
        val healthy = urls.filter { it in latencies }.sortedBy { latencies[it] }
        val fallback = urls.filter { it !in latencies }
        return healthy + fallback
    }

    fun downloadAndVerifyApk(
        release: ReleaseInfo,
        updatesDir: File,
        cancelled: AtomicBoolean = AtomicBoolean(false),
        onProgress: ((downloadedBytes: Long, totalBytes: Long) -> Unit)? = null,
        streamDownloader: ((url: String, destFile: File, expectedSize: Long, cancelled: AtomicBoolean, onProgress: ((Long, Long) -> Unit)?) -> Unit)? = null,
    ): File = downloadApkToFile(
        release = release,
        updatesDir = updatesDir,
        cancelled = cancelled,
        onProgress = onProgress,
        streamDownloader = streamDownloader,
    )

    fun downloadApkToFile(
        release: ReleaseInfo,
        updatesDir: File,
        cancelled: AtomicBoolean = AtomicBoolean(false),
        onProgress: ((downloadedBytes: Long, totalBytes: Long) -> Unit)? = null,
        streamDownloader: ((url: String, destFile: File, expectedSize: Long, cancelled: AtomicBoolean, onProgress: ((Long, Long) -> Unit)?) -> Unit)? = null,
    ): File {
        if (!updatesDir.exists()) {
            updatesDir.mkdirs()
        }
        val rawName = File(release.assetName.ifBlank { "XiaoMi-Pet-v${release.version}-Android.apk" }).name
        val safeName = if (rawName.endsWith(".apk", ignoreCase = true)) rawName else "XiaoMi-Pet-v${release.version}-Android.apk"
        val destFile = File(updatesDir, safeName)
        val tmpFile = File(updatesDir, "$safeName.tmp")

        // Clean older APKs / temp files belonging to other versions, but preserve current version's resumable .tmp!
        updatesDir.listFiles()?.forEach { existing ->
            if (existing.isFile &&
                existing.name != safeName &&
                existing.name != "$safeName.tmp" &&
                (existing.name.endsWith(".apk") || existing.name.endsWith(".tmp"))
            ) {
                existing.delete()
            }
        }

        // Fast path: if this exact version APK is already downloaded & SHA-256 verified, reuse it immediately!
        if (destFile.isFile && destFile.length() > 0L &&
            release.sha256.isNotBlank() &&
            verifyFileSha256(destFile, release.sha256)
        ) {
            onProgress?.invoke(destFile.length(), destFile.length())
            return destFile
        }

        var urls = buildDownloadCandidates(release)
        if (urls.isEmpty()) {
            throw IllegalStateException("未找到可用的 APK 下载地址")
        }
        if (streamDownloader == null && urls.size > 1) {
            urls = rankDownloadCandidates(urls, cancelled = cancelled)
        }

        val maxRounds = if (streamDownloader != null) 1 else DOWNLOAD_RETRY_ATTEMPTS
        var lastError: Exception? = null
        var shaMismatchError: IllegalStateException? = null
        val blacklisted = HashSet<String>()

        for (round in 1..maxRounds) {
            val roundUrls = urls.filter { it !in blacklisted }
            if (roundUrls.isEmpty()) break
            for ((idx, url) in roundUrls.withIndex()) {
                if (cancelled.get()) {
                    tmpFile.delete()
                    throw UpdateCancelledException()
                }
                val hadPartialBefore = tmpFile.isFile && tmpFile.length() > 0L
                val hasBackup = (idx + 1 < roundUrls.size) || (round < maxRounds && roundUrls.size > 1)
                try {
                    if (streamDownloader != null) {
                        streamDownloader(url, tmpFile, release.sizeBytes, cancelled, onProgress)
                    } else {
                        httpDownloadToFile(
                            url = url,
                            destFile = tmpFile,
                            expectedSize = release.sizeBytes,
                            cancelled = cancelled,
                            onProgress = onProgress,
                            allowSlowSwitch = hasBackup && round == 1,
                        )
                    }
                } catch (exc: UpdateCancelledException) {
                    tmpFile.delete()
                    throw exc
                } catch (exc: SlowDownloadException) {
                    lastError = exc
                    continue
                } catch (exc: Exception) {
                    lastError = exc
                    if (hasBackup && !cancelled.get()) {
                        try {
                            Thread.sleep(300L)
                        } catch (_: InterruptedException) {
                            break
                        }
                    }
                    continue
                }

                if (!tmpFile.isFile || tmpFile.length() <= 0L) {
                    tmpFile.delete()
                    lastError = IllegalStateException("下载内容为空")
                    blacklisted.add(url)
                    continue
                }

                if (verifyFileSha256(tmpFile, release.sha256)) {
                    destFile.delete()
                    if (!tmpFile.renameTo(destFile)) {
                        tmpFile.copyTo(destFile, overwrite = true)
                        tmpFile.delete()
                    }
                    return destFile
                }

                // Mandatory SHA-256 enforcement: delete corrupt/tampered file and move to next candidate.
                tmpFile.delete()
                val mismatch = IllegalStateException("安装包 SHA-256 校验失败，已取消安装以保障安全。")
                shaMismatchError = mismatch
                lastError = mismatch
                if (!hadPartialBefore) {
                    blacklisted.add(url)
                }
                continue
            }
            if (round < maxRounds && !cancelled.get()) {
                try {
                    Thread.sleep(800L)
                } catch (_: InterruptedException) {
                    break
                }
            }
        }

        if (shaMismatchError != null && (lastError === shaMismatchError || lastError == null)) {
            throw shaMismatchError
        }
        throw IllegalStateException("下载安装包失败：${lastError?.message ?: "网络异常"}（再次点击可断点续传）")
    }

    fun httpDownloadToFile(
        url: String,
        destFile: File,
        expectedSize: Long = 0L,
        cancelled: AtomicBoolean = AtomicBoolean(false),
        onProgress: ((downloadedBytes: Long, totalBytes: Long) -> Unit)? = null,
        allowSlowSwitch: Boolean = false,
    ) {
        var existingBytes = if (destFile.isFile) destFile.length() else 0L
        if (expectedSize > 0L && existingBytes == expectedSize) {
            onProgress?.invoke(existingBytes, expectedSize)
            return
        }
        if (expectedSize > 0L && existingBytes > expectedSize) {
            destFile.delete()
            existingBytes = 0L
        }

        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = DOWNLOAD_CONNECT_TIMEOUT_MS
            readTimeout = DOWNLOAD_READ_TIMEOUT_MS
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "XiaoMi-Desktop-Pet-Android")
            setRequestProperty("Accept", "*/*")
            if (existingBytes > 0L) {
                setRequestProperty("Range", "bytes=$existingBytes-")
            }
        }
        try {
            val code = conn.responseCode
            if (code == 416 && existingBytes > 0L) {
                if (expectedSize > 0L && existingBytes == expectedSize) {
                    onProgress?.invoke(existingBytes, expectedSize)
                    return
                }
                destFile.delete()
                throw IllegalStateException("HTTP 416")
            }
            if (code !in 200..299) {
                throw IllegalStateException("HTTP $code")
            }
            val resumed = code == HttpURLConnection.HTTP_PARTIAL && existingBytes > 0L
            val startOffset = if (resumed) existingBytes else 0L
            val headerLen = conn.contentLengthLong
            val totalFromRange = parseContentRangeTotal(conn.getHeaderField("Content-Range"))
            val total = when {
                totalFromRange > 0L -> totalFromRange
                headerLen > 0L -> startOffset + headerLen
                expectedSize > 0L -> expectedSize
                else -> 0L
            }
            var downloaded = startOffset
            onProgress?.invoke(downloaded, total)
            val buffer = ByteArray(32 * 1024)
            val startedMs = System.currentTimeMillis()
            var windowStartMs = startedMs
            var windowBytes = 0L
            conn.inputStream.use { input ->
                FileOutputStream(destFile, resumed).use { output ->
                    while (true) {
                        if (cancelled.get()) {
                            throw UpdateCancelledException()
                        }
                        val read = input.read(buffer)
                        if (read <= 0) break
                        output.write(buffer, 0, read)
                        downloaded += read
                        onProgress?.invoke(downloaded, total)
                        if (allowSlowSwitch) {
                            val nowMs = System.currentTimeMillis()
                            if (nowMs - startedMs >= SLOW_SWITCH_WARMUP_MS) {
                                windowBytes += read
                                val elapsedMs = nowMs - windowStartMs
                                if (elapsedMs >= SLOW_SWITCH_WINDOW_MS) {
                                    val bps = (windowBytes * 1000L) / elapsedMs.coerceAtLeast(1L)
                                    if (bps < SLOW_SWITCH_MIN_BYTES_PER_SEC) {
                                        output.flush()
                                        throw SlowDownloadException(
                                            "当前线路速度较慢（${bps / 1024} KB/s），自动切换备用镜像",
                                        )
                                    }
                                    windowStartMs = nowMs
                                    windowBytes = 0L
                                }
                            } else {
                                windowStartMs = nowMs
                                windowBytes = 0L
                            }
                        }
                    }
                    output.flush()
                }
            }
            if (downloaded <= 0L) {
                throw IllegalStateException("下载内容为空")
            }
            if (total > 0L && downloaded < total) {
                throw IllegalStateException("连接提前中断（已下载 $downloaded / $total 字节）")
            }
        } finally {
            conn.disconnect()
        }
    }

    private fun parseContentRangeTotal(header: String?): Long {
        if (header.isNullOrBlank()) return 0L
        val slash = header.lastIndexOf('/')
        if (slash < 0 || slash + 1 >= header.length) return 0L
        return header.substring(slash + 1).trim().toLongOrNull() ?: 0L
    }

    private fun parseMirrorUrls(array: org.json.JSONArray?): List<String> {
        if (array == null) return emptyList()
        val seen = HashSet<String>()
        val result = ArrayList<String>(array.length())
        for (i in 0 until array.length()) {
            val raw = if (array.isNull(i)) "" else array.optString(i, "")
            val cleaned = raw.trim()
            if (cleaned.startsWith("https://", ignoreCase = true) && seen.add(cleaned)) {
                result.add(cleaned)
            }
        }
        return result
    }

    private fun JSONObject.safeString(key: String): String {
        return if (!has(key) || isNull(key)) "" else optString(key, "")
    }
}
