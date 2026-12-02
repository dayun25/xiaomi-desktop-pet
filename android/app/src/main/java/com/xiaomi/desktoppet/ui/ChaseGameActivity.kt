package com.xiaomi.desktoppet.ui

import android.graphics.Typeface
import android.os.Bundle
import android.util.TypedValue
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.xiaomi.desktoppet.R
import com.xiaomi.desktoppet.data.PetPreferencesRepository
import com.xiaomi.desktoppet.model.ManifestParser
import com.xiaomi.desktoppet.model.PetManifest
import kotlin.math.roundToInt

class ChaseGameActivity : AppCompatActivity() {

    private lateinit var chaseView: ChaseGameView
    private lateinit var tvCatchCounter: TextView

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val repository = PetPreferencesRepository(this)
        val appConfig = repository.loadAppConfig()
        if (appConfig.lowDisturbanceMode) {
            Toast.makeText(
                this,
                "当前处于低打扰模式，请先关闭低打扰再玩追指尖小游戏",
                Toast.LENGTH_SHORT,
            ).show()
            finish()
            return
        }

        val manifests = ManifestParser.loadAllFromAssets(assets)
        val requestedPetId = intent.getStringExtra(EXTRA_PET_ID) ?: PetManifest.DEFAULT_PET_ID
        val chosenManifest = manifests.firstOrNull { it.petId == requestedPetId } ?: manifests.firstOrNull()
        if (chosenManifest == null) {
            Toast.makeText(this, "未找到猫咪素材", Toast.LENGTH_SHORT).show()
            finish()
            return
        }

        val scalePercent = intent.getIntExtra(
            EXTRA_SCALE_PERCENT,
            appConfig.petConfig(chosenManifest.petId, chosenManifest.defaultScalePercent).scalePercent,
        )

        val d = resources.displayMetrics.density
        fun dp(v: Int): Int = (v * d).roundToInt()

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(ContextCompat.getColor(this@ChaseGameActivity, R.color.bg_cream))
        }

        val header = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(12))
            setBackgroundColor(ContextCompat.getColor(this@ChaseGameActivity, R.color.surface_card))
            elevation = dp(2).toFloat()
        }

        val btnBack = TextView(this).apply {
            text = "← 返回"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(this@ChaseGameActivity, R.color.text_primary))
            background = ContextCompat.getDrawable(this@ChaseGameActivity, R.drawable.bg_chip_normal)
            setPadding(dp(12), dp(7), dp(12), dp(7))
            setOnClickListener {
                chaseView.cancelImmediately()
                finish()
            }
        }

        val tvTitle = TextView(this).apply {
            text = "陪${chosenManifest.petName}玩 · 追指尖"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(this@ChaseGameActivity, R.color.text_primary))
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }

        tvCatchCounter = TextView(this).apply {
            text = "抓到 0 次"
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setTypeface(null, Typeface.BOLD)
            setTextColor(ContextCompat.getColor(this@ChaseGameActivity, R.color.status_ok))
            background = ContextCompat.getDrawable(this@ChaseGameActivity, R.drawable.bg_badge_ok)
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }

        header.addView(btnBack)
        header.addView(tvTitle)
        header.addView(tvCatchCounter)
        root.addView(header)

        chaseView = ChaseGameView(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                0,
                1f,
            )
            configurePet(chosenManifest, scalePercent)
            onCatchCountChanged = { count ->
                tvCatchCounter.text = "抓到 $count 次"
            }
        }
        root.addView(chaseView)
        setContentView(root)

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                chaseView.cancelImmediately()
                finish()
            }
        })
    }

    override fun onResume() {
        super.onResume()
        if (::chaseView.isInitialized) {
            chaseView.startLoop()
        }
    }

    override fun onPause() {
        if (::chaseView.isInitialized) {
            chaseView.cancelImmediately()
        }
        super.onPause()
    }

    companion object {
        const val EXTRA_PET_ID = "pet_id"
        const val EXTRA_SCALE_PERCENT = "scale_percent"
    }
}
