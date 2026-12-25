package dev.digonto.video

import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.SeekBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.OptIn
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import androidx.media3.common.MediaItem
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import androidx.recyclerview.widget.ItemTouchHelper
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** the editor: clips in order (hold and drag), trim each one, music, a title, then Export */
@OptIn(UnstableApi::class)
class EditActivity : AppCompatActivity() {

    private val film = Film()
    private val thumbs = HashMap<Uri, Bitmap?>()
    private lateinit var list: RecyclerView
    private lateinit var info: TextView
    private lateinit var musicBtn: TextView

    private val pickClips = registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { addClips(it) }
    private val pickMusic = registerForActivityResult(ActivityResultContracts.GetContent()) { u ->
        if (u != null) { film.music = u; film.musicName = nameOf(u); refresh() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setBackgroundColor(Dg.PAPER) }
        val bar = header(tr("Edit a video"), null) { finish() }
        headerAction(bar, tr("Export")) { askExport() }
        root.addView(bar)
        info = TextView(this).apply { textSize = 13f; setTextColor(Dg.SOFT); setPadding(dp(16), dp(10), dp(16), dp(4)) }
        root.addView(info)
        list = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@EditActivity)
            adapter = ClipAdapter()
            setPadding(dp(10), 0, dp(10), dp(8)); clipToPadding = false
        }
        ItemTouchHelper(object : ItemTouchHelper.SimpleCallback(ItemTouchHelper.UP or ItemTouchHelper.DOWN, ItemTouchHelper.LEFT or ItemTouchHelper.RIGHT) {
            override fun onMove(rv: RecyclerView, a: RecyclerView.ViewHolder, b: RecyclerView.ViewHolder): Boolean {
                val f = a.bindingAdapterPosition; val t = b.bindingAdapterPosition
                if (f < 0 || t < 0) return false
                film.clips.add(t, film.clips.removeAt(f)); rv.adapter?.notifyItemMoved(f, t); return true
            }
            override fun onSwiped(vh: RecyclerView.ViewHolder, dir: Int) {
                val p = vh.bindingAdapterPosition
                if (p >= 0) { film.clips.removeAt(p); refresh() }
            }
            override fun clearView(rv: RecyclerView, vh: RecyclerView.ViewHolder) { super.clearView(rv, vh); refresh() }
        }).attachToRecyclerView(list)
        root.addView(list, LinearLayout.LayoutParams(MATCH, 0, 1f))

        val tools = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(8), dp(12), dp(16)) }
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(plainButton(tr("+ Clips")) { pickClips.launch("video/*") }.lp(0, WRAP, 1f, dp(3)))
        musicBtn = plainButton(tr("♪ Music")) { musicMenu() }
        row.addView(musicBtn.lp(0, WRAP, 1f, dp(3)))
        row.addView(plainButton(tr("T Title")) { askTitle() }.lp(0, WRAP, 1f, dp(3)))
        tools.addView(row)
        tools.addView(mainButton(tr("Export video")) { askExport() }.lp(MATCH, WRAP, 0f, dp(3)))
        root.addView(tools)
        setContentView(root)

        @Suppress("DEPRECATION")
        val given: List<Uri> = intent.getParcelableArrayListExtra<Uri>("clips") ?: emptyList()
        if (given.isNotEmpty()) addClips(given) else { refresh(); pickClips.launch("video/*") }
    }

    private fun nameOf(u: Uri): String = try {
        contentResolver.query(u, arrayOf(android.provider.OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0) else null
        } ?: "clip"
    } catch (e: Exception) { "clip" }

    private fun addClips(uris: List<Uri>) {
        if (uris.isEmpty()) { refresh(); return }
        lifecycleScope.launch {
            val added = withContext(Dispatchers.IO) {
                uris.mapNotNull { u ->
                    try {
                        val r = MediaMetadataRetriever()
                        r.setDataSource(this@EditActivity, u)
                        val dur = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
                        var w = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_WIDTH)?.toIntOrNull() ?: 0
                        var h = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_HEIGHT)?.toIntOrNull() ?: 0
                        val rot = r.extractMetadata(MediaMetadataRetriever.METADATA_KEY_VIDEO_ROTATION)?.toIntOrNull() ?: 0
                        if (rot == 90 || rot == 270) { val t = w; w = h; h = t }
                        val frame = if (Build.VERSION.SDK_INT >= 27) r.getScaledFrameAtTime(dur * 500, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 240, 240) else r.frameAtTime
                        r.release()
                        if (dur <= 0) null else { thumbs[u] = frame; Clip(u, nameOf(u), dur, w, h) }
                    } catch (e: Exception) { null }
                }
            }
            film.clips.addAll(added)
            if (added.size < uris.size) Toast.makeText(this@EditActivity, "${uris.size - added.size} file(s) are not videos this phone can read.", Toast.LENGTH_LONG).show()
            refresh()
        }
    }

    private fun refresh() {
        val n = film.clips.size
        info.text = if (n == 0) "Add clips with + Clips. Hold and drag to change the order, swipe a clip away to remove it, tap to trim."
                    else "$n clip(s) · ${Saved.clock(film.lengthMs)}" + (if (film.title.isNotBlank()) " · title: ${film.title}" else "") +
                         (if (film.music != null) " · music: ${film.musicName}" else "")
        musicBtn.text = if (film.music != null) "♪ Music ✓" else "♪ Music"
        list.adapter?.notifyDataSetChanged()
    }

    private fun musicMenu() {
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(22), dp(8), dp(22), 0) }
        box.addView(TextView(this).apply { text = if (film.music != null) "Music: ${film.musicName}" else "No music yet"; setTextColor(Dg.INK) })
        box.addView(TextView(this).apply { text = tr("Music volume"); textSize = 13f; setTextColor(Dg.SOFT); setPadding(0, dp(12), 0, 0) })
        val vol = SeekBar(this).apply { max = 100; progress = (film.musicVolume * 100).toInt() }
        box.addView(vol)
        val keep = CheckBox(this).apply { text = tr("Keep the sound of the clips"); isChecked = film.clipSound }
        box.addView(keep)
        val b = AlertDialog.Builder(this).setTitle(tr("Music")).setView(box)
            .setPositiveButton(tr("OK")) { _, _ -> film.musicVolume = vol.progress / 100f; film.clipSound = keep.isChecked; refresh() }
            .setNeutralButton(tr("Choose music…")) { _, _ -> film.musicVolume = vol.progress / 100f; film.clipSound = keep.isChecked; pickMusic.launch("audio/*") }
        if (film.music != null) b.setNegativeButton(tr("Remove music")) { _, _ -> film.music = null; refresh() }
        b.show()
    }

    private fun askTitle() {
        val e = EditText(this).apply { setText(film.title); hint = tr("e.g. My trip to Köln"); isSingleLine = true }
        AlertDialog.Builder(this).setTitle(tr("Title (first 3 seconds)"))
            .setView(FrameLayout(this).apply { setPadding(dp(22), dp(6), dp(22), 0); addView(e) })
            .setPositiveButton(tr("OK")) { _, _ -> film.title = e.text.toString().trim(); refresh() }
            .setNegativeButton(tr("No title")) { _, _ -> film.title = ""; refresh() }.show()
    }

    /** play a clip and set where it starts and ends */
    private fun trim(c: Clip) {
        val player = ExoPlayer.Builder(this).build()
        val view = PlayerView(this).apply { this.player = player; useController = true }
        player.setMediaItem(MediaItem.fromUri(c.uri)); player.prepare()
        val box = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(16), dp(8), dp(16), 0) }
        box.addView(view, LinearLayout.LayoutParams(MATCH, dp(220)))
        val sLabel = TextView(this).apply { textSize = 13f; setTextColor(Dg.SOFT) }
        val start = SeekBar(this).apply { max = 1000; progress = (c.startMs * 1000 / c.durationMs).toInt() }
        val eLabel = TextView(this).apply { textSize = 13f; setTextColor(Dg.SOFT) }
        val end = SeekBar(this).apply { max = 1000; progress = (c.endMs * 1000 / c.durationMs).toInt() }
        fun ms(s: SeekBar) = c.durationMs * s.progress / 1000
        fun labels() { sLabel.text = "Start: ${Saved.clock(ms(start))}"; eLabel.text = "End: ${Saved.clock(ms(end))}  (length ${Saved.clock((ms(end) - ms(start)).coerceAtLeast(0))})" }
        val l = object : SeekBar.OnSeekBarChangeListener {
            override fun onProgressChanged(s: SeekBar, p: Int, fromUser: Boolean) {
                if (fromUser) { if (s === start && start.progress >= end.progress) start.progress = (end.progress - 5).coerceAtLeast(0)
                                if (s === end && end.progress <= start.progress) end.progress = (start.progress + 5).coerceAtMost(1000)
                                player.seekTo(ms(s)) }
                labels()
            }
            override fun onStartTrackingTouch(s: SeekBar) { player.pause() }
            override fun onStopTrackingTouch(s: SeekBar) {}
        }
        start.setOnSeekBarChangeListener(l); end.setOnSeekBarChangeListener(l)
        box.addView(sLabel); box.addView(start); box.addView(eLabel); box.addView(end)
        labels()
        AlertDialog.Builder(this).setTitle(c.name).setView(box)
            .setPositiveButton(tr("OK")) { _, _ -> c.startMs = ms(start); c.endMs = ms(end); refresh() }
            .setNegativeButton(tr("Cancel"), null)
            .setOnDismissListener { player.release() }
            .show()
    }

    private fun askExport() {
        if (film.clips.isEmpty()) { Toast.makeText(this, tr("Add a clip first."), Toast.LENGTH_SHORT).show(); return }
        val items = arrayOf("1080p - best (bigger file)", "720p - smaller, faster")
        AlertDialog.Builder(this).setTitle(tr("Export")).setItems(items) { _, i -> film.tall = if (i == 0) 1080 else 720; export() }.show()
    }

    private fun export() {
        val bar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { max = 100; isIndeterminate = true }
        val ex = Exporter(this, film)
        val wait = AlertDialog.Builder(this).setTitle(tr("Making the video …"))
            .setView(FrameLayout(this).apply { setPadding(dp(22), dp(10), dp(22), 0); addView(bar) })
            .setNegativeButton(tr("Stop")) { _, _ -> ex.cancel() }
            .setCancelable(false).show()
        val poll = object : Runnable {
            override fun run() {
                val p = ex.percent()
                if (p >= 0) { bar.isIndeterminate = false; bar.progress = p }
                if (wait.isShowing) list.postDelayed(this, 400)
            }
        }
        list.post(poll)
        try {
            ex.start { file, error ->
                runOnUiThread {
                    wait.dismiss()
                    if (file == null) { Toast.makeText(this, "Export failed: $error", Toast.LENGTH_LONG).show(); return@runOnUiThread }
                    lifecycleScope.launch {
                        val name = Saved.stamp("Video") + ".mp4"
                        val u = withContext(Dispatchers.IO) { Saved.publish(this@EditActivity, file, name) }
                        if (u == null) { Toast.makeText(this@EditActivity, tr("The video could not be saved."), Toast.LENGTH_LONG).show(); return@launch }
                        AlertDialog.Builder(this@EditActivity).setTitle(tr("Done"))
                            .setMessage("Saved in Movies › Digonto Video as\n$name")
                            .setPositiveButton(tr("Play")) { _, _ -> startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(u, "video/mp4").addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)) }
                            .setNeutralButton(tr("Share")) { _, _ ->
                                startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("video/mp4").putExtra(Intent.EXTRA_STREAM, u)
                                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), "Share video"))
                            }
                            .setNegativeButton(tr("OK"), null).show()
                    }
                }
            }
        } catch (e: Exception) {
            wait.dismiss(); Toast.makeText(this, "Export failed: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private inner class ClipAdapter : RecyclerView.Adapter<ClipAdapter.H>() {
        inner class H(val box: LinearLayout, val img: ImageView, val title: TextView, val sub: TextView) : RecyclerView.ViewHolder(box)

        override fun getItemCount() = film.clips.size

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): H {
            val box = LinearLayout(parent.context).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(8), dp(8), dp(12), dp(8))
                background = GradientDrawable().apply { cornerRadius = dpf(12f); setColor(Dg.CARD); setStroke(dp(1), 0xFFE5DDEF.toInt()) }
                layoutParams = RecyclerView.LayoutParams(MATCH, WRAP).apply { setMargins(0, dp(4), 0, dp(4)) }
            }
            val img = ImageView(parent.context).apply { scaleType = ImageView.ScaleType.CENTER_CROP; setBackgroundColor(Dg.NIGHT) }
            box.addView(img, LinearLayout.LayoutParams(dp(96), dp(60)))
            val texts = LinearLayout(parent.context).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), 0, 0, 0) }
            val title = TextView(parent.context).apply { textSize = 15f; setTextColor(Dg.INK); maxLines = 1; ellipsize = android.text.TextUtils.TruncateAt.MIDDLE }
            val sub = TextView(parent.context).apply { textSize = 12f; setTextColor(Dg.SOFT) }
            texts.addView(title); texts.addView(sub)
            box.addView(texts, LinearLayout.LayoutParams(0, WRAP, 1f))
            box.addView(TextView(parent.context).apply { text = "✂"; textSize = 20f; setTextColor(Dg.WINE) })
            return H(box, img, title, sub)
        }

        override fun onBindViewHolder(h: H, pos: Int) {
            val c = film.clips[pos]
            h.img.setImageBitmap(thumbs[c.uri])
            h.title.text = "${pos + 1}. ${c.name}"
            h.sub.text = if (c.startMs > 0 || c.endMs < c.durationMs)
                "${Saved.clock(c.startMs)} – ${Saved.clock(c.endMs)} (of ${Saved.clock(c.durationMs)})" else "Whole clip · ${Saved.clock(c.durationMs)}"
            h.box.setOnClickListener { trim(c) }
        }
    }
}
