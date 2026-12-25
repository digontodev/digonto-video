package dev.digonto.video

import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AppCompatActivity

/** Digonto Video on the phone: edit a video, go live, or make a podcast */
class MainActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        root.addView(header(tr("Digonto Video"), "Edit, go live, podcast", null))
        val col = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(18), dp(18), dp(18), dp(24)) }
        col.addView(card("Edit a video", "Put clips together, trim them, add music and a title, export MP4") {
            startActivity(Intent(this, EditActivity::class.java))
        })
        col.addView(card("Go live", "YouTube, Twitch, Facebook, Instagram, TikTok, Kick … - record at the same time, your logo in the corner") {
            startActivity(Intent(this, LiveActivity::class.java).putExtra("mode", "live"))
        })
        col.addView(card("Podcast", "Record (and go live if you like) with the camera, or sound only with a cover picture. Pause any time.") {
            startActivity(Intent(this, LiveActivity::class.java).putExtra("mode", "podcast"))
        })
        col.addView(TextView(this).apply {
            text = tr("Videos are saved in Movies › Digonto Video, sound-only podcasts in Podcasts › Digonto Video.\n") +
                   "A Bluetooth or USB microphone is used by itself when it is connected.\n" +
                   "Version ${packageManager.getPackageInfo(packageName, 0).versionName} · digonto.dev"
            textSize = 12f; gravity = Gravity.CENTER; setTextColor(Dg.SOFT); setPadding(0, dp(24), 0, 0)
        })
        root.addView(ScrollView(this).apply { addView(col) }, LinearLayout.LayoutParams(MATCH, 0, 1f))
        setContentView(root)
        if (savedInstanceState == null) Splash.show(this, tr("Digonto Video"))
        handle(intent)
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); handle(intent) }

    /** videos shared from the gallery go straight into the editor */
    @Suppress("DEPRECATION")
    private fun handle(i: Intent?) {
        val list: List<Uri> = when (i?.action) {
            Intent.ACTION_SEND -> listOfNotNull(if (Build.VERSION.SDK_INT >= 33) i.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java) else i.getParcelableExtra(Intent.EXTRA_STREAM))
            Intent.ACTION_SEND_MULTIPLE -> (if (Build.VERSION.SDK_INT >= 33) i.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java) else i.getParcelableArrayListExtra<Uri>(Intent.EXTRA_STREAM)) ?: emptyList()
            else -> emptyList()
        }
        if (list.isNotEmpty()) {
            startActivity(Intent(this, EditActivity::class.java).putParcelableArrayListExtra("clips", ArrayList(list)).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
            i?.action = null
        }
    }

    private fun card(title: String, about: String, go: () -> Unit) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(16), dp(16), dp(16), dp(16))
        background = GradientDrawable().apply { cornerRadius = dpf(16f); setColor(Dg.CARD); setStroke(dp(1), 0xFFE5DDEF.toInt()) }
        addView(TextView(this@MainActivity).apply {
            text = title; textSize = 18f; setTextColor(Dg.WINE); setTypeface(typeface, Typeface.BOLD)
        })
        addView(TextView(this@MainActivity).apply { text = about; textSize = 13f; setTextColor(Dg.SOFT); setPadding(0, dp(4), 0, 0) })
        setOnClickListener { go() }
        layoutParams = LinearLayout.LayoutParams(MATCH, WRAP).apply { bottomMargin = dp(12) }
    }
}
