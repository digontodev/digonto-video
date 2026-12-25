package dev.digonto.video

import android.Manifest
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.SurfaceHolder
import android.view.SurfaceView
import android.view.View
import android.view.WindowManager
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import com.pedro.common.ConnectChecker
import com.pedro.encoder.input.gl.render.filters.`object`.ImageFilterRender
import com.pedro.encoder.input.sources.audio.MicrophoneSource
import com.pedro.encoder.input.sources.video.BitmapSource
import com.pedro.encoder.input.sources.video.Camera2Source
import com.pedro.encoder.utils.gl.TranslateTo
import com.pedro.library.base.recording.RecordController
import com.pedro.library.generic.GenericStream
import java.io.File

/**
 * Live and podcast: the phone camera (or only the microphone with a cover picture) goes live on YouTube,
 * Twitch, Facebook … and/or is recorded. A Bluetooth or USB microphone is used by itself when connected.
 */
class LiveActivity : AppCompatActivity(), ConnectChecker {

    private lateinit var stream: GenericStream
    private lateinit var surface: SurfaceView
    private lateinit var liveBtn: TextView
    private lateinit var recBtn: TextView
    private lateinit var pauseBtn: TextView
    private lateinit var micBtn: TextView
    private lateinit var lightBtn: TextView
    private lateinit var shapeBtn: TextView
    private lateinit var soundBtn: TextView
    private lateinit var status: TextView
    private lateinit var where: TextView
    private var podcast = false
    private var upright = true
    private var soundOnly = false
    private var light = false
    private var logo: Bitmap? = null
    private var recFile: File? = null
    private var recAudioOnly = false
    private var paused = false
    private var liveSince = 0L
    private var recSince = 0L
    private var kbps = 0L
    private var prepared = false
    private val ui = Handler(Looper.getMainLooper())

    private val askPerms = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        if (r.values.all { it }) setUp() else {
            Toast.makeText(this, tr("Digonto Video needs the camera and microphone for this."), Toast.LENGTH_LONG).show(); finish()
        }
    }
    private val pickLogo = registerForActivityResult(ActivityResultContracts.GetContent()) { u -> if (u != null) setLogo(u) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        podcast = intent.getStringExtra("mode") == "podcast"
        val prefs = getSharedPreferences("digonto-video-live", 0)
        upright = prefs.getBoolean(if (podcast) "podcast-upright" else "upright", !podcast)
        requestedOrientation = if (upright) ActivityInfo.SCREEN_ORIENTATION_PORTRAIT else ActivityInfo.SCREEN_ORIENTATION_LANDSCAPE
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        val root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        surface = SurfaceView(this)
        root.addView(surface, FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER))

        // top: close, where it goes, picture shape
        val top = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(12), dp(12), dp(12), dp(8)) }
        top.addView(glassButton("✕") { finish() })
        top.addView(View(this).lp(dp(8), 1))
        where = glassButton("") { chooseWhere() }
        top.addView(where, LinearLayout.LayoutParams(0, WRAP, 1f))
        root.addView(top, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.TOP))
        status = TextView(this).apply {
            textSize = 13f; setTextColor(Color.WHITE); setPadding(dp(12), dp(5), dp(12), dp(5))
            background = GradientDrawable().apply { cornerRadius = dpf(14f); setColor(0x88000000.toInt()) }
            text = if (podcast) "Podcast · ready" else "Ready"
        }
        root.addView(status, FrameLayout.LayoutParams(WRAP, WRAP, Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply { topMargin = dp(66) })

        // tools row
        val tools = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(8), 0, dp(8), 0) }
        fun add(v: View) { tools.addView(v); tools.addView(View(this).lp(dp(6), 1)) }
        add(glassButton(tr("Camera ⟲")) { switchCamera() })
        micBtn = glassButton(tr("Mic: on")) { toggleMic() }; add(micBtn)
        lightBtn = glassButton(tr("Light: off")) { toggleLight() }; add(lightBtn)
        add(glassButton(tr("Logo")) { logoMenu() })
        shapeBtn = glassButton("") { toggleShape() }; add(shapeBtn)
        soundBtn = glassButton(tr("Sound only: off")) { toggleSoundOnly() }
        if (podcast) add(soundBtn)
        val scroller = HorizontalScrollView(this).apply { isHorizontalScrollBarEnabled = false; addView(tools) }

        // bottom: record, live, pause
        val bottom = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(16), dp(10), dp(16), dp(22)) }
        recBtn = glassButton(tr("● Record")) { toggleRecord() }
        pauseBtn = glassButton(tr("Pause")) { togglePause() }.apply { visibility = View.GONE }
        liveBtn = TextView(this).apply {
            text = tr("Go live"); textSize = 17f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(dp(26), dp(14), dp(26), dp(14))
            background = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { cornerRadius = dpf(26f) }
            setOnClickListener { toggleLive() }
        }
        bottom.addView(recBtn, LinearLayout.LayoutParams(0, WRAP, 1f))
        bottom.addView(liveBtn, LinearLayout.LayoutParams(WRAP, WRAP).apply { marginStart = dp(10); marginEnd = dp(10) })
        bottom.addView(pauseBtn, LinearLayout.LayoutParams(0, WRAP, 1f))
        val pad = View(this); bottom.addView(pad, LinearLayout.LayoutParams(0, 1, if (podcast) 0f else 1f))
        val lower = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(0x66000000) }
        lower.addView(scroller, LinearLayout.LayoutParams(MATCH, WRAP).apply { topMargin = dp(10) })
        lower.addView(bottom)
        root.addView(lower, FrameLayout.LayoutParams(MATCH, WRAP, Gravity.BOTTOM))
        setContentView(root)
        refreshButtons()

        val need = arrayOf(Manifest.permission.CAMERA, Manifest.permission.RECORD_AUDIO)
        if (need.all { ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED }) setUp() else askPerms.launch(need)
    }

    private fun setUp() {
        stream = GenericStream(this, this).apply { getGlInterface().autoHandleOrientation = true }
        stream.getStreamClient().setReTries(5)
        prepare()
        surface.holder.addCallback(object : SurfaceHolder.Callback {
            override fun surfaceCreated(h: SurfaceHolder) { if (prepared && !stream.isOnPreview) stream.startPreview(surface) }
            override fun surfaceChanged(h: SurfaceHolder, f: Int, w: Int, hh: Int) { stream.getGlInterface().setPreviewResolution(w, hh) }
            override fun surfaceDestroyed(h: SurfaceHolder) { if (stream.isOnPreview) stream.stopPreview() }
        })
        if (surface.holder.surface?.isValid == true && prepared) stream.startPreview(surface)
        tick()
    }

    /** 720p, upright (TikTok, Reels, Shorts) or wide (YouTube, Twitch) */
    private fun prepare() {
        prepared = try {
            stream.prepareVideo(1280, 720, 3_000_000, rotation = if (upright) 90 else 0) &&
                stream.prepareAudio(44100, true, 128_000, echoCanceler = podcast, noiseSuppressor = podcast)
        } catch (e: Exception) { false }
        if (!prepared) { Toast.makeText(this, tr("The camera or microphone could not start."), Toast.LENGTH_LONG).show() }
        applyLogo()
    }

    override fun onDestroy() {
        super.onDestroy()
        ui.removeCallbacksAndMessages(null)
        if (::stream.isInitialized) {
            if (stream.isRecording) finishRecording()
            if (stream.isStreaming) stream.stopStream()
            stream.release()
        }
    }

    // ---------------------------------------------------------------- where it goes
    private fun chooseWhere(then: (() -> Unit)? = null) {
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(22), dp(6), dp(22), 0) }
        val names = Platforms.all.map { it.name }
        val spin = Spinner(this).apply { adapter = ArrayAdapter(this@LiveActivity, android.R.layout.simple_spinner_dropdown_item, names) }
        val server = EditText(this).apply { hint = tr("Server (rtmp:// or rtmps://)"); isSingleLine = true; textSize = 14f }
        val key = EditText(this).apply { hint = tr("Stream key"); isSingleLine = true; inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD }
        val help = TextView(this).apply { textSize = 12f; setTextColor(Dg.SOFT); setPadding(0, dp(8), 0, 0) }
        box.addView(spin); box.addView(server); box.addView(key); box.addView(help)
        fun fill(p: Platform) { server.setText(Platforms.server(this, p)); key.setText(Platforms.key(this, p)); help.text = p.help }
        val cur = Platforms.chosen(this)
        spin.setSelection(Platforms.all.indexOf(cur))
        fill(cur)
        spin.onItemSelectedListener = object : android.widget.AdapterView.OnItemSelectedListener {
            override fun onItemSelected(a: android.widget.AdapterView<*>?, v: View?, pos: Int, id: Long) { fill(Platforms.all[pos]) }
            override fun onNothingSelected(a: android.widget.AdapterView<*>?) {}
        }
        AlertDialog.Builder(this).setTitle(tr("Where to go live")).setView(box)
            .setPositiveButton(if (then != null) "Go live" else "Save") { _, _ ->
                Platforms.save(this, Platforms.all[spin.selectedItemPosition], server.text.toString(), key.text.toString())
                refreshButtons(); then?.invoke()
            }
            .setNeutralButton(tr("Open page")) { _, _ ->
                val p = Platforms.all[spin.selectedItemPosition]
                Platforms.save(this, p, server.text.toString(), key.text.toString())
                if (p.page.isNotEmpty()) startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(p.page)))
            }
            .setNegativeButton(tr("Cancel"), null).show()
    }

    private fun toggleLive() {
        if (!prepared) return
        if (stream.isStreaming) {
            stream.stopStream(); liveSince = 0; refreshButtons(); return
        }
        val p = Platforms.chosen(this)
        val server = Platforms.server(this, p); val key = Platforms.key(this, p)
        if (server.isBlank() || !(server.startsWith("rtmp://") || server.startsWith("rtmps://") || server.startsWith("srt://"))) { chooseWhere { toggleLive() }; return }
        stream.startStream(Platforms.address(server, key))
        status.text = "Connecting to ${p.name} …"
        refreshButtons()
    }

    // ---------------------------------------------------------------- record (video, or sound only in podcasts)
    private fun toggleRecord() {
        if (!prepared) return
        if (stream.isRecording) { finishRecording(); return }
        recAudioOnly = podcast && soundOnly
        val dir = getExternalFilesDir(null) ?: filesDir
        val f = File(dir, Saved.stamp(if (podcast) "Podcast" else "Video") + if (recAudioOnly) ".m4a" else ".mp4")
        recFile = f
        paused = false
        val tracks = if (recAudioOnly) RecordController.RecordTracks.AUDIO else RecordController.RecordTracks.ALL
        stream.startRecord(f.absolutePath, tracks) { s ->
            runOnUiThread { if (s == RecordController.Status.RECORDING && recSince == 0L) recSince = System.currentTimeMillis(); refreshButtons() }
        }
        recSince = System.currentTimeMillis()
        refreshButtons()
    }

    private fun togglePause() {
        if (!stream.isRecording) return
        if (paused) stream.resumeRecord() else stream.pauseRecord()
        paused = !paused
        refreshButtons()
    }

    private fun finishRecording() {
        stream.stopRecord()
        recSince = 0; paused = false
        val f = recFile ?: return
        recFile = null
        Thread {
            Thread.sleep(400)
            val u = Saved.publish(this, f, f.name, recAudioOnly)
            runOnUiThread {
                Toast.makeText(this, if (u != null) "Saved in ${if (recAudioOnly) "Podcasts" else "Movies"} › Digonto Video" else "The recording could not be saved.", Toast.LENGTH_LONG).show()
                if (!isFinishing) refreshButtons()
            }
        }.start()
    }

    // ---------------------------------------------------------------- tools
    private fun switchCamera() { (stream.videoSource as? Camera2Source)?.switchCamera() }

    private fun toggleMic() {
        val mic = stream.audioSource as? MicrophoneSource ?: return
        if (mic.isMuted()) mic.unMute() else mic.mute()
        refreshButtons()
    }

    private fun toggleLight() {
        val cam = stream.videoSource as? Camera2Source ?: return
        try { if (light) cam.disableLantern() else cam.enableLantern(); light = !light } catch (e: Exception) {
            Toast.makeText(this, tr("This camera has no light."), Toast.LENGTH_SHORT).show()
        }
        refreshButtons()
    }

    private fun toggleShape() {
        if (stream.isStreaming || stream.isRecording) { Toast.makeText(this, tr("Stop first, then change the picture shape."), Toast.LENGTH_SHORT).show(); return }
        upright = !upright
        getSharedPreferences("digonto-video-live", 0).edit().putBoolean(if (podcast) "podcast-upright" else "upright", upright).apply()
        stream.release()
        recreate()
    }

    /** podcast without camera: the microphone with a cover picture (your logo or the Digonto one) */
    private fun toggleSoundOnly() {
        if (stream.isRecording) { Toast.makeText(this, tr("Stop the recording first."), Toast.LENGTH_SHORT).show(); return }
        soundOnly = !soundOnly
        stream.changeVideoSource(if (soundOnly) BitmapSource(cover()) else Camera2Source(this))
        refreshButtons()
    }

    private fun cover(): Bitmap {
        val w = if (upright) 720 else 1280; val h = if (upright) 1280 else 720
        val b = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        val c = Canvas(b)
        c.drawPaint(Paint().apply { shader = LinearGradient(0f, 0f, w.toFloat(), h.toFloat(), intArrayOf(Dg.NIGHT, Dg.PLUM, Dg.WINE_FIXED), null, Shader.TileMode.CLAMP) })
        val icon = logo ?: BitmapFactory.decodeResource(resources, R.drawable.podcast_cover)
        if (icon != null) {
            val s = minOf(w, h) * 0.45f / maxOf(icon.width, icon.height)
            val iw = icon.width * s; val ih = icon.height * s
            c.drawBitmap(icon, null, android.graphics.RectF((w - iw) / 2, (h - ih) / 2 - h * 0.05f, (w + iw) / 2, (h + ih) / 2 - h * 0.05f), Paint(Paint.FILTER_BITMAP_FLAG))
        }
        c.drawText("● LIVE PODCAST", w / 2f, h * 0.78f, Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE; textSize = minOf(w, h) * 0.06f; textAlign = Paint.Align.CENTER; isFakeBoldText = true
        })
        return b
    }

    private fun logoMenu() {
        val items = if (logo == null) arrayOf("Choose a picture (PNG with see-through background is best)") else arrayOf("Choose another picture", "Remove the logo")
        AlertDialog.Builder(this).setTitle(tr("Logo in the corner")).setItems(items) { _, i ->
            if (i == 0) pickLogo.launch("image/*") else { logo = null; getSharedPreferences("digonto-video-live", 0).edit().remove("logo").apply(); applyLogo() }
        }.show()
    }

    private fun setLogo(u: Uri) {
        val b = try { contentResolver.openInputStream(u)?.use { BitmapFactory.decodeStream(it) } } catch (e: Exception) { null }
        if (b == null) { Toast.makeText(this, tr("That picture can't be read."), Toast.LENGTH_SHORT).show(); return }
        logo = b
        try { File(filesDir, "logo.png").outputStream().use { b.compress(Bitmap.CompressFormat.PNG, 100, it) } } catch (e: Exception) { }
        getSharedPreferences("digonto-video-live", 0).edit().putBoolean("logo", true).apply()
        applyLogo()
        if (soundOnly) stream.changeVideoSource(BitmapSource(cover()))
    }

    private fun applyLogo() {
        if (!::stream.isInitialized) return
        if (logo == null && getSharedPreferences("digonto-video-live", 0).getBoolean("logo", false)) {
            logo = BitmapFactory.decodeFile(File(filesDir, "logo.png").path)
        }
        val gl = stream.getGlInterface()
        gl.clearFilters()
        val b = logo ?: return
        val f = ImageFilterRender()
        f.setImage(b)
        val outW = if (upright) 720f else 1280f; val outH = if (upright) 1280f else 720f
        val wPct = if (upright) 28f else 16f
        f.setScale(wPct, wPct * (b.height.toFloat() / b.width) * (outW / outH))
        f.setPosition(TranslateTo.TOP_RIGHT)
        gl.addFilter(f)
    }

    // ---------------------------------------------------------------- state on screen
    private fun refreshButtons() {
        if (!::where.isInitialized) return
        val p = Platforms.chosen(this)
        where.text = "Live to: ${p.name} ▾"
        shapeBtn.text = if (upright) "Upright ▯" else "Wide ▭"
        soundBtn.text = if (soundOnly) "Sound only: on" else "Sound only: off"
        lightBtn.text = if (light) "Light: on" else "Light: off"
        val live = ::stream.isInitialized && stream.isStreaming
        val rec = ::stream.isInitialized && stream.isRecording
        micBtn.text = if (::stream.isInitialized && (stream.audioSource as? MicrophoneSource)?.isMuted() == true) "Mic: off" else "Mic: on"
        liveBtn.text = if (live) "■ Stop live" else "Go live"
        recBtn.text = if (rec) "■ Stop" else "● Record"
        pauseBtn.visibility = if (podcast && rec) View.VISIBLE else if (podcast) View.INVISIBLE else View.GONE
        pauseBtn.text = if (paused) "Go on" else "Pause"
    }

    private fun tick() {
        val now = System.currentTimeMillis()
        val parts = ArrayList<String>()
        if (::stream.isInitialized && stream.isStreaming && liveSince > 0) parts.add("● LIVE ${Saved.clock(now - liveSince)}" + if (kbps > 0) " · ${kbps} kb/s" else "")
        if (::stream.isInitialized && stream.isRecording) parts.add((if (paused) "❚❚ " else "● REC ") + Saved.clock(now - recSince))
        if (parts.isNotEmpty()) status.text = parts.joinToString("   ")
        else if (!(::stream.isInitialized && stream.isStreaming)) status.text = if (podcast) (if (soundOnly) "Podcast · sound only" else "Podcast · ready") else "Ready"
        ui.postDelayed({ tick() }, 1000)
    }

    // ---------------------------------------------------------------- live connection (called from the network thread)
    override fun onConnectionStarted(url: String) {}
    override fun onConnectionSuccess() { runOnUiThread { liveSince = System.currentTimeMillis(); refreshButtons(); Toast.makeText(this, tr("You are live"), Toast.LENGTH_SHORT).show() } }
    override fun onConnectionFailed(reason: String) {
        runOnUiThread {
            if (stream.getStreamClient().reTry(4000, reason, null)) { status.text = tr("Connection lost - trying again …"); return@runOnUiThread }
            stream.stopStream(); liveSince = 0; refreshButtons()
            AlertDialog.Builder(this).setTitle(tr("Could not go live")).setMessage("$reason\n\nCheck the server address and stream key.")
                .setPositiveButton(tr("Check settings")) { _, _ -> chooseWhere() }.setNegativeButton(tr("OK"), null).show()
        }
    }
    override fun onDisconnect() { runOnUiThread { liveSince = 0; refreshButtons() } }
    override fun onAuthError() { runOnUiThread { stream.stopStream(); refreshButtons(); Toast.makeText(this, tr("The stream key was not accepted."), Toast.LENGTH_LONG).show() } }
    override fun onAuthSuccess() {}
    override fun onNewBitrate(bitrate: Long) { kbps = bitrate / 1000 }
}
