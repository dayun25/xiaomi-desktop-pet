package com.xiaomi.desktoppet.engine

import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.nio.charset.StandardCharsets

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
)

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

    private fun JSONObject.safeString(key: String): String {
        return if (!has(key) || isNull(key)) "" else optString(key, "")
    }
}
