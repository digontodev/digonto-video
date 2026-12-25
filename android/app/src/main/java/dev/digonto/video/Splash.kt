package dev.digonto.video

import android.animation.ValueAnimator
import android.app.Activity
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.RenderEffect
import android.graphics.Shader
import android.graphics.Typeface
import android.os.Build
import android.view.View
import android.view.ViewGroup
import android.view.animation.DecelerateInterpolator
import android.widget.FrameLayout
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin

/**
 * The Digonto opening, like the Suite installer: the sun rises over the water, the Digonto banner
 * (English and Bangla) fades in, then the picture slides down and the app's screen comes out of the blur.
 * A tap skips it.
 */
object Splash {
    fun show(activity: Activity, title: String) {
        val host = activity.findViewById<FrameLayout>(android.R.id.content) ?: return
        val content = host.getChildAt(0)
        val v = SplashView(activity, title)
        host.addView(v, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        blur(content, 28f)
        // driven by the display's frame clock, not by ValueAnimator: phones with "animations off" in the
        // developer or accessibility settings play ValueAnimators in 0 ms, and the opening was never seen
        val start = android.os.SystemClock.uptimeMillis()
        var leaving = false
        var leaveStart = 0L
        val tick = object : Runnable {
            override fun run() {
                val now = android.os.SystemClock.uptimeMillis()
                if (!leaving) {
                    v.t = (now - start) / 1000f
                    v.invalidate()
                    if (v.t >= 2.1f) { leaving = true; leaveStart = now }
                }
                if (leaving) {
                    val k = min(1f, (now - leaveStart) / 520f)
                    val e = 1f - (1f - k) * (1f - k)                 // slows down at the end
                    val h = max(1, host.height).toFloat()
                    v.translationY = h * 0.35f * e                   // the picture goes down …
                    v.alpha = 1f - e
                    blur(v, 24f * e)
                    blur(content, 28f * (1f - e))                    // … and the app comes out of the blur
                    if (k >= 1f) { host.removeView(v); blur(content, 0f); return }
                }
                v.postOnAnimation(this)
            }
        }
        v.setOnClickListener { if (!leaving) { leaving = true; leaveStart = android.os.SystemClock.uptimeMillis() } }
        v.postOnAnimation(tick)
    }

    private fun blur(view: View?, r: Float) {
        if (view == null || Build.VERSION.SDK_INT < 31) return
        view.setRenderEffect(if (r < 0.5f) null else RenderEffect.createBlurEffect(r, r, Shader.TileMode.CLAMP))
    }
}

class SplashView(ctx: android.content.Context, private val title: String) : View(ctx) {
    var t = 0f
    var anim: ValueAnimator? = null
    private val d = resources.displayMetrics.density
    private val banner = BitmapFactory.decodeResource(resources, R.drawable.digonto_banner)
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val img = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG)
    private val text = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = 0xFFFFFFFF.toInt(); textAlign = Paint.Align.CENTER; textSize = 32 * d
        setShadowLayer(8 * d, 0f, 2 * d, 0x99000000.toInt())
        typeface = Typeface.create(Typeface.DEFAULT, Typeface.BOLD)
    }
    private val night = 0xFF1D1548.toInt(); private val plum = 0xFF4A1F6E.toInt(); private val wine = 0xFF8A2150.toInt()
    private val amber = 0xFFFFB05A.toInt(); private val pink = 0xFFFF6F8E.toInt()
    private val path = Path()

    init { isClickable = true }

    override fun onDraw(c: Canvas) {
        // the desktop Digonto horizon (sshkit/horizon.py), with the sun rising during the opening
        val w = width.toFloat(); val h = height.toFloat()
        val horizon = h * 0.64f
        val u = h / 800f
        p.shader = LinearGradient(0f, 0f, 0f, h, intArrayOf(night, plum, wine), floatArrayOf(0f, 0.6f, 1f), Shader.TileMode.CLAMP)
        c.drawRect(0f, 0f, w, h, p)
        p.shader = LinearGradient(0f, horizon, 0f, h, argb(255, 110, 30, 90), night, Shader.TileMode.CLAMP)
        c.drawRect(0f, horizon, w, h, p)
        val r = 70 * u
        val lift = min(1f, t / 1.5f)
        val ease = lift * lift * (3 - 2 * lift)
        val sx = w / 2
        val sy = horizon + r - ease * (r + 120 * u)
        // the sun's glow
        if (ease > 0.01f) {
            p.shader = RadialGradient(sx, sy, 420 * u, intArrayOf(argb((150 * ease).toInt(), 255, 176, 90), argb(0, 255, 111, 142)), null, Shader.TileMode.CLAMP)
            c.drawRect(0f, 0f, w, h, p)
        }
        // the sun, above the water only
        c.save(); c.clipRect(0f, 0f, w, horizon)
        p.shader = LinearGradient(0f, sy - r, 0f, sy + r, amber, pink, Shader.TileMode.CLAMP)
        c.drawCircle(sx, sy, r, p)
        c.restore()
        p.shader = null
        // stars, brighter while the sun is down
        for (i in 0 until 70) {
            val x = ((i * 89) % 400) / 400f * w
            val y = ((i * 53) % 97) / 97f * horizon * 0.75f + 6 * d
            val a = ((70 + 70 * sin(t * 1.6f + i)) * (1.15f - ease)).toInt().coerceIn(0, 255)
            p.color = argb(a, 255, 255, 255)
            c.drawCircle(x, y, (if (i % 5 == 0) 1.7f else 1.1f) * max(d, u), p)
        }
        // horizon line and moving waves
        p.style = Paint.Style.STROKE
        p.strokeWidth = max(1.5f * d, 2 * u); p.color = argb(220, 255, 190, 130)
        c.drawLine(0f, horizon, w, horizon, p)
        p.strokeWidth = 1.2f * d
        for (k in 0 until 9) {
            val y = horizon + (10 + k * k * 5.5f) * u
            val amp = (1.5f + k * 0.7f) * u
            path.reset(); path.moveTo(0f, y)
            var x = 0f
            while (x <= w + 16 * d) { path.lineTo(x, y + amp * sin(x / ((30f + k * 6) * u) + t * (0.9f + k * 0.2f) * 2.4f + k)); x += 8 * d }
            p.color = argb(max(10, 80 - k * 8), 255, 160, 120)
            c.drawPath(path, p)
        }
        p.style = Paint.Style.FILL
        // the sun's reflection
        val vis = ((horizon - (sy - r)) / (2 * r)).coerceIn(0f, 1f)
        for (k in 0 until 12) {
            val rw = (r * 1.6f - k * 8 * u) + 8 * u * sin(t * 2.4f * 2 + k * 1.7f)
            if (rw <= 4) continue
            p.color = argb(((150 - k * 11) * vis).toInt().coerceIn(0, 255), 255, 180, 110)
            val yy = horizon + (6 + k * (7 + k * 0.9f)) * u
            val cx = sx + 4 * u * sin(t * 1.6f * 2 + k)
            c.drawRoundRect(RectF(cx - rw / 2, yy, cx + rw / 2, yy + 3 * u), 1.5f * d, 1.5f * d, p)
        }
        // the Digonto banner (logo, "Digonto", "দিগন্ত") and the app's name, big and white on the water
        val fade = ((t - 0.6f) / 0.7f).coerceIn(0f, 1f)
        if (fade > 0f && banner != null) {
            val bw = min(w * 0.78f, 320 * d)
            val bh = banner.height * bw / banner.width
            img.alpha = (255 * fade).toInt()
            val top = h * 0.2f + (1 - fade) * 14 * d
            c.drawBitmap(banner, null, RectF((w - bw) / 2, top, (w + bw) / 2, top + bh), img)
            text.alpha = (255 * fade).toInt()
            c.drawText(title, w / 2, h * 0.87f, text)
        }
    }

    private fun argb(a: Int, r: Int, g: Int, b: Int) = (a.coerceIn(0, 255) shl 24) or (r shl 16) or (g shl 8) or b
}
