package com.xiaomi.desktoppet

import com.xiaomi.desktoppet.model.ManifestParseException
import com.xiaomi.desktoppet.model.ManifestParser
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class ManifestParserTest {

    @Test
    fun discoversAndParsesBothXiaomiAndXiaohuiFromRealRepositoryAssets() {
        val assetsDirPath = System.getProperty("xiaomi.repo.assets.dir")
            ?: File("../assets").absolutePath
        val assetsDir = File(assetsDirPath)
        val entries = ManifestParser.discoverEntries(assetsDir)

        val petIds = entries.map { it.petId }
        assertTrue("Expected xiaomi in discovered pets: $petIds", "xiaomi" in petIds)
        assertTrue("Expected xiaohui in discovered pets: $petIds", "xiaohui" in petIds)

        val manifests = entries.associate { entry ->
            val file = File(assetsDir, entry.manifestPath)
            assertTrue("Expected manifest at ${file.absolutePath}", file.isFile)
            val m = ManifestParser.parse(
                jsonText = file.readText(Charsets.UTF_8),
                petId = entry.petId,
                assetPrefix = entry.assetPrefix,
            ) { fullPath -> File(assetsDir, fullPath).isFile }
            entry.petId to m
        }

        val xiaomi = manifests.getValue("xiaomi")
        assertEquals("小咪", xiaomi.petName)
        assertEquals("", xiaomi.assetPrefix)
        assertEquals(256, xiaomi.canvasWidth)
        assertEquals(256, xiaomi.canvasHeight)
        assertNotNull(xiaomi.icon)
        assertTrue("Expected >= 10 states for xiaomi", xiaomi.states.size >= 10)
        assertEquals(
            xiaomi.resolveState("walk_left").displayScale,
            xiaomi.resolveState("walk_right").displayScale,
            0.001f,
        )
        assertTrue("Expected xiaomi walk display_scale > 1.0", xiaomi.resolveState("walk_left").displayScale > 1.0f)
        assertTrue("Expected xiaomi drag display_scale > 1.0", xiaomi.resolveState("drag").displayScale > 1.0f)
        assertEquals(1.0f, xiaomi.resolveState("stand").displayScale, 0.001f)
        val xiaomiFrames = xiaomi.states.values.sumOf { it.frames.size }
        assertTrue("Expected >= 90 sprite frames for xiaomi, got $xiaomiFrames", xiaomiFrames >= 90)

        val xiaohui = manifests.getValue("xiaohui")
        assertEquals("小灰", xiaohui.petName)
        assertEquals("pets/xiaohui", xiaohui.assetPrefix)
        assertEquals(256, xiaohui.canvasWidth)
        assertEquals(256, xiaohui.canvasHeight)
        assertNotNull(xiaohui.resolveIconAssetPath())
        assertTrue(xiaohui.resolveIconAssetPath()!!.startsWith("pets/xiaohui/"))
        assertTrue("Expected >= 10 states for xiaohui", xiaohui.states.size >= 10)
        assertEquals(
            xiaohui.resolveState("walk_left").displayScale,
            xiaohui.resolveState("walk_right").displayScale,
            0.001f,
        )
        assertTrue("Expected xiaohui walk display_scale > 1.0", xiaohui.resolveState("walk_left").displayScale > 1.0f)
        assertTrue("Expected xiaohui drag display_scale > 1.0", xiaohui.resolveState("drag").displayScale > 1.0f)
        assertEquals(3, xiaomi.availableEasterStates().size)
    }

    @Test
    fun resolvesMissingStateViaFallbackChainAndDefaultsDisplayScaleToOne() {
        val minimalJson = """
            {
              "version": 1,
              "pet_name": "小咪",
              "canvas_size": [256, 256],
              "default_scale": 0.72,
              "states": {
                "stand": {
                  "label": "发呆",
                  "frames": ["sprites/stand/stand_0.png"],
                  "fps": 5.0,
                  "loop": true
                }
              }
            }
        """.trimIndent()

        val manifest = ManifestParser.parse(minimalJson)
        assertEquals("stand", manifest.resolveState("easter_pillow").name)
        assertEquals("stand", manifest.resolveState("unknown_state").name)
        assertEquals(1.0f, manifest.resolveState("stand").displayScale, 0.0001f)
    }

    @Test(expected = ManifestParseException::class)
    fun throwsFriendlyExceptionOnInvalidJson() {
        ManifestParser.parse("{not valid json")
    }
}
