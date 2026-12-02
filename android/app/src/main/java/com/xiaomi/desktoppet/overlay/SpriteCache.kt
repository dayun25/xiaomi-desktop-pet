package com.xiaomi.desktoppet.overlay

import android.content.res.AssetManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache

class SpriteCache(
    private val assets: AssetManager,
) {
    private val rawCache = LruCache<String, Bitmap>(160)

    fun loadFrame(assetPath: String): Bitmap? {
        rawCache.get(assetPath)?.let { cached ->
            if (!cached.isRecycled) return cached
        }
        return try {
            assets.open(assetPath).use { stream ->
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

    fun clear() {
        rawCache.evictAll()
    }
}
