package dev.digonto.video

import org.junit.Assert.assertEquals
import org.junit.Test

class StoreTest {
    @Test
    fun streamAddressJoinsServerAndKey() {
        assertEquals("rtmps://a.rtmps.youtube.com:443/live2/abcd-1234", Platforms.address("rtmps://a.rtmps.youtube.com:443/live2", "abcd-1234"))
        assertEquals("rtmp://euc10.contribute.live-video.net/app/live_9", Platforms.address("rtmp://euc10.contribute.live-video.net/app/", " live_9 "))
        assertEquals("rtmp://my.server/live", Platforms.address("rtmp://my.server/live", ""))
    }

    @Test
    fun clockShowsMinutesAndHours() {
        assertEquals("0:07", Saved.clock(7_400))
        assertEquals("12:05", Saved.clock(725_000))
        assertEquals("1:00:01", Saved.clock(3_601_000))
    }

    @Test
    fun everyDesktopPlatformIsHere() {
        val ids = Platforms.all.map { it.id }
        for (id in listOf("youtube", "twitch", "facebook", "instagram", "tiktok", "kick", "x", "linkedin", "custom")) assert(id in ids) { id }
    }
}
