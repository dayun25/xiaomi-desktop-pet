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
    fun parsesRealRepositoryManifestAndVerifiesAllFramesExist() {
        val assetsDirPath = System.getProperty("xiaomi.repo.assets.dir")
            ?: File("../assets").absolutePath
        val assetsDir = File(assetsDirPath)
        val manifestFile = File(assetsDir, "manifest.json")
        assertTrue("Expected manifest.json at ${manifestFile.absolutePath}", manifestFile.isFile)

        val manifest = ManifestParser.parse(manifestFile.readText(Charsets.UTF_8)) { relPath ->
            File(assetsDir, relPath).isFile
        }

        assertEquals("小咪", manifest.petName)
        assertEquals(256, manifest.canvasWidth)
        assertEquals(256, manifest.canvasHeight)
        assertNotNull(manifest.icon)
        assertTrue("Expected at least 10 states", manifest.states.size >= 10)
        assertTrue(manifest.hasState("stand"))
        assertTrue(manifest.hasState("walk_left"))
        assertTrue(manifest.hasState("walk_right"))
        assertTrue(manifest.hasState("patpat"))
        assertTrue(manifest.hasState("feed"))
        assertTrue(manifest.hasState("drag"))
        assertTrue(manifest.hasState("fall"))
        assertTrue(manifest.hasState("sleep"))
        assertTrue(manifest.hasState("sulk"))
        assertEquals(3, manifest.availableEasterStates().size)

        val totalFrames = manifest.states.values.sumOf { it.frames.size }
        assertTrue("Expected >= 90 sprite frames, got $totalFrames", totalFrames >= 90)
    }

    @Test
    fun resolvesMissingStateViaFallbackChain() {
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
    }

    @Test(expected = ManifestParseException::class)
    fun throwsFriendlyExceptionOnInvalidJson() {
        ManifestParser.parse("{not valid json")
    }
}
