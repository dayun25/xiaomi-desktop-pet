package com.xiaomi.desktoppet.overlay

import android.content.res.AssetManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import com.xiaomi.desktoppet.model.PetManifest
import java.io.File
import java.io.FileInputStream
import java.io.InputStream

class SpriteCache(
    private val assets: AssetManager,
) {
    private val rawCache = LruCache<String, Bitmap>(160)

    fun loadFrame(assetPath: String): Bitmap? {
        rawCache.get(assetPath)?.let { cached ->
            if (!cached.isRecycled) return cached
        }
        return try {
            openStream(assetPath).use { stream ->
                val options = BitmapFactory.Options().apply {
                    inPreferredConfig = Bitmap.Config.ARGB_8888
                }
                BitmapFactory.decodeStream(stream, null, options)?.also { bmp ->
                    rawCache.put(assetPath, bmp)
                }
            }
        } catch (_: Exception) {
            null
        }
    }

    internal fun openStream(assetPath: String): InputStream {
        if (assetPath.startsWith(PetManifest.FILE_PATH_PREFIX)) {
            val filePath = assetPath.removePrefix(PetManifest.FILE_PATH_PREFIX)
            return FileInputStream(File(filePath))
        }
        return assets.open(assetPath)
    }

    fun clear() {
        rawCache.evictAll()
    }
}
