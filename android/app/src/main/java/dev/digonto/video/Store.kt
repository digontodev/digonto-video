package dev.digonto.video

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import java.io.File

/** where you can go live: the same list as the desktop Live studio */
class Platform(val id: String, val name: String, val url: String, val page: String, val help: String)

object Platforms {
    val all = listOf(
        Platform("youtube", "YouTube", "rtmps://a.rtmps.youtube.com:443/live2", "https://studio.youtube.com",
            "YouTube Studio > Create > Go live > Stream: copy the stream key."),
        Platform("twitch", "Twitch", "rtmp://euc10.contribute.live-video.net/app/", "https://dashboard.twitch.tv/settings/stream",
            "Creator dashboard > Settings > Stream: copy the primary stream key."),
        Platform("facebook", "Facebook", "rtmps://rtmp-api.facebook.com:443/rtmp/", "https://www.facebook.com/live/producer",
            "Live Producer > Go live > Streaming software: copy the stream key."),
        Platform("instagram", "Instagram", "", "https://www.instagram.com/",
            "Instagram (professional account) on a computer: Create > Live video: copy the stream URL and key. They change each time."),
        Platform("tiktok", "TikTok", "", "https://livecenter.tiktok.com/producer",
            "TikTok LIVE Center > Producer: copy the server URL and stream key (accounts with streaming-software access)."),
        Platform("kick", "Kick", "", "https://kick.com/", "Creator dashboard > Channel > Stream URL and Key: copy both."),
        Platform("x", "X (Twitter)", "", "https://studio.x.com/producer", "Media Studio > Producer > Sources: copy the RTMP URL and key."),
        Platform("linkedin", "LinkedIn", "", "https://www.linkedin.com/", "Create a Live event with 'Streaming tool', copy the stream URL and key."),
        Platform("custom", "Other (RTMP)", "", "", "Any RTMP or RTMPS server: paste its address and key.")
    )

    fun byId(id: String?) = all.firstOrNull { it.id == id } ?: all[0]

    /** stream addresses and keys stay on this phone, in the app's private settings */
    private fun prefs(ctx: Context) = ctx.getSharedPreferences("digonto-video-live", 0)

    fun chosen(ctx: Context): Platform = byId(prefs(ctx).getString("platform", "youtube"))
    fun server(ctx: Context, p: Platform): String = prefs(ctx).getString("url-${p.id}", null) ?: p.url
    fun key(ctx: Context, p: Platform): String = prefs(ctx).getString("key-${p.id}", "") ?: ""

    fun save(ctx: Context, p: Platform, server: String, key: String) {
        prefs(ctx).edit().putString("platform", p.id).putString("url-${p.id}", server.trim()).putString("key-${p.id}", key.trim()).apply()
    }

    /** server + key -> the address to stream to */
    fun address(server: String, key: String): String {
        val s = server.trim()
        val k = key.trim()
        if (k.isEmpty()) return s
        return if (s.endsWith("/")) s + k else "$s/$k"
    }
}

object Saved {
    /** copy a finished file into Movies › Digonto Video (videos) or Podcasts › Digonto Video (sound only) */
    fun publish(ctx: Context, f: File, name: String, audioOnly: Boolean = false): Uri? {
        val v = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, if (audioOnly) "audio/mp4" else "video/mp4")
            put(MediaStore.MediaColumns.RELATIVE_PATH, (if (audioOnly) Environment.DIRECTORY_PODCASTS else Environment.DIRECTORY_MOVIES) + "/Digonto Video")
        }
        val coll = if (audioOnly) MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                   else MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
        val u = ctx.contentResolver.insert(coll, v) ?: return null
        return try {
            ctx.contentResolver.openOutputStream(u)?.use { o -> f.inputStream().use { it.copyTo(o) } }
            f.delete()
            u
        } catch (e: Exception) {
            ctx.contentResolver.delete(u, null, null); null
        }
    }

    fun stamp(prefix: String): String =
        prefix + " " + java.text.SimpleDateFormat("yyyy-MM-dd HH.mm.ss", java.util.Locale.ROOT).format(java.util.Date())

    fun clock(ms: Long): String {
        val s = ms / 1000
        return if (s >= 3600) String.format(java.util.Locale.ROOT, "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60)
               else String.format(java.util.Locale.ROOT, "%d:%02d", s / 60, s % 60)
    }
}
