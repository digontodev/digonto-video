package dev.digonto.video

import android.content.Context
import android.graphics.Color
import android.net.Uri
import android.text.Spannable
import android.text.SpannableString
import android.text.style.AbsoluteSizeSpan
import android.text.style.BackgroundColorSpan
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import androidx.media3.common.Effect
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.audio.AudioProcessor
import androidx.media3.common.audio.ChannelMixingAudioProcessor
import androidx.media3.common.audio.ChannelMixingMatrix
import androidx.media3.common.util.UnstableApi
import androidx.media3.effect.OverlayEffect
import androidx.media3.effect.Presentation
import androidx.media3.effect.TextOverlay
import androidx.media3.effect.TextureOverlay
import androidx.media3.common.C
import androidx.media3.transformer.Composition
import androidx.media3.transformer.EditedMediaItem
import androidx.media3.transformer.EditedMediaItemSequence
import androidx.media3.transformer.Effects
import androidx.media3.transformer.ExportException
import androidx.media3.transformer.ExportResult
import androidx.media3.transformer.ProgressHolder
import androidx.media3.transformer.Transformer
import com.google.common.collect.ImmutableList
import java.io.File

/** one clip of the film: which part of the video is used */
class Clip(val uri: Uri, val name: String, val durationMs: Long, val width: Int, val height: Int) {
    var startMs = 0L
    var endMs = durationMs
    val lengthMs get() = (endMs - startMs).coerceAtLeast(0)
}

/** everything chosen in the editor */
class Film {
    val clips = ArrayList<Clip>()
    var music: Uri? = null
    var musicName = ""
    var musicVolume = 0.7f
    var clipSound = true
    var title = ""
    var tall = 1080                      // 720 or 1080 (the short side of the picture)
    val lengthMs get() = clips.sumOf { it.lengthMs }
    /** upright film when the first clip is upright */
    val upright get() = clips.firstOrNull()?.let { it.height > it.width } ?: false
}

/** makes the MP4 with Media3 Transformer (Google): cut, join, music, title - all on the phone */
@UnstableApi
class Exporter(private val ctx: Context, private val film: Film) {

    private var transformer: Transformer? = null
    private val progress = ProgressHolder()
    val out = File(ctx.cacheDir, "export.mp4")

    fun start(done: (File?, String?) -> Unit) {
        out.delete()
        val short = film.tall
        val long = short * 16 / 9
        val w = if (film.upright) short else long
        val h = if (film.upright) long else short
        val size: Effect = Presentation.createForWidthAndHeight(w, h, Presentation.LAYOUT_SCALE_TO_FIT)

        val videos = film.clips.mapIndexed { i, c ->
            val item = MediaItem.Builder().setUri(c.uri)
                .setClippingConfiguration(MediaItem.ClippingConfiguration.Builder().setStartPositionMs(c.startMs).setEndPositionMs(c.endMs).build())
                .build()
            val fx = ArrayList<Effect>()
            fx.add(size)
            if (i == 0 && film.title.isNotBlank()) fx.add(OverlayEffect(ImmutableList.of<TextureOverlay>(TitleOverlay(film.title))))
            EditedMediaItem.Builder(item)
                .setRemoveAudio(!film.clipSound)
                .setEffects(Effects(ImmutableList.of(), fx))
                .build()
        }
        val sequences = ArrayList<EditedMediaItemSequence>()
        sequences.add(if (film.clipSound) EditedMediaItemSequence.withAudioAndVideoFrom(videos) else EditedMediaItemSequence.withVideoFrom(videos))
        film.music?.let { m ->
            val music = EditedMediaItem.Builder(MediaItem.fromUri(m))
                .setRemoveVideo(true)
                .setEffects(Effects(ImmutableList.of<AudioProcessor>(volume(film.musicVolume)), ImmutableList.of()))
                .build()
            sequences.add(EditedMediaItemSequence.Builder(setOf(C.TRACK_TYPE_AUDIO)).addItem(music).setIsLooping(true).build())
        }
        val composition = Composition.Builder(sequences).build()
        val t = Transformer.Builder(ctx)
            .setVideoMimeType(MimeTypes.VIDEO_H264)
            .setAudioMimeType(MimeTypes.AUDIO_AAC)
            .addListener(object : Transformer.Listener {
                override fun onCompleted(composition: Composition, exportResult: ExportResult) { done(out, null) }
                override fun onError(composition: Composition, exportResult: ExportResult, exportException: ExportException) {
                    done(null, exportException.message ?: "Export failed")
                }
            })
            .build()
        transformer = t
        t.start(composition, out.absolutePath)
    }

    /** 0..100, or -1 when unknown */
    fun percent(): Int {
        val t = transformer ?: return -1
        return if (t.getProgress(progress) == Transformer.PROGRESS_STATE_AVAILABLE) progress.progress else -1
    }

    fun cancel() { transformer?.cancel() }

    private fun volume(v: Float): ChannelMixingAudioProcessor {
        val p = ChannelMixingAudioProcessor()
        p.putChannelMixingMatrix(ChannelMixingMatrix.createForConstantGain(1, 1).scaleBy(v))
        p.putChannelMixingMatrix(ChannelMixingMatrix.createForConstantGain(2, 2).scaleBy(v))
        return p
    }
}

/** the title on the first 3 seconds of the film */
@UnstableApi
class TitleOverlay(title: String) : TextOverlay() {
    private val text = SpannableString("  $title  ").apply {
        setSpan(ForegroundColorSpan(Color.WHITE), 0, length, Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
        setSpan(BackgroundColorSpan(0xAA1D1548.toInt()), 0, length, Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
        setSpan(AbsoluteSizeSpan(72), 0, length, Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
        setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, length, Spannable.SPAN_EXCLUSIVE_EXCLUSIVE)
    }
    private val none = SpannableString(" ")
    override fun getText(presentationTimeUs: Long): SpannableString = if (presentationTimeUs < 3_000_000) text else none
}
