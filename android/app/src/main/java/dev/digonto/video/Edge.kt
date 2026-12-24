package dev.digonto.video

import android.app.Activity
import android.app.Application
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.Drawable
import android.graphics.drawable.InsetDrawable
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController

/**
 * Android 15+ draws every app edge to edge (behind the status and navigation bars).
 * This keeps the screens as they were: the content is moved inside the bars (and above the keyboard),
 * and the bar areas get the theme's bar colours. On older Android nothing changes.
 */
class DgApp : Application() {
    override fun onCreate() {
        super.onCreate()
        registerActivityLifecycleCallbacks(Edge)
    }
}

object Edge : Application.ActivityLifecycleCallbacks {
    override fun onActivityPostCreated(a: Activity, b: Bundle?) { apply(a) }

    fun apply(a: Activity) {
        if (Build.VERSION.SDK_INT < 35) return
        val content = a.findViewById<View>(android.R.id.content) ?: return
        val ta = a.obtainStyledAttributes(intArrayOf(android.R.attr.statusBarColor, android.R.attr.navigationBarColor, android.R.attr.windowBackground))
        val status = ta.getColor(0, Color.BLACK)
        val nav = ta.getColor(1, Color.BLACK)
        val bg: Drawable = ta.getDrawable(2) ?: ColorDrawable(Color.WHITE)
        ta.recycle()
        val bars = Bars(status, nav)
        a.window.decorView.background = bars
        a.window.insetsController?.setSystemBarsAppearance(
            (if (light(status)) WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS else 0) or
                (if (light(nav)) WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS else 0),
            WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS)
        content.setOnApplyWindowInsetsListener { v, ins ->
            val i = ins.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
            v.setPadding(i.left, i.top, i.right, i.bottom)
            v.background = InsetDrawable(bg.constantState?.newDrawable()?.mutate() ?: bg, i.left, i.top, i.right, i.bottom)
            bars.top = i.top
            bars.invalidateSelf()
            WindowInsets.CONSUMED
        }
        content.requestApplyInsets()
    }

    private fun light(c: Int): Boolean =
        (0.299 * Color.red(c) + 0.587 * Color.green(c) + 0.114 * Color.blue(c)) > 160 && Color.alpha(c) > 0

    /** the status bar colour on top, the navigation bar colour everywhere else (only seen around the content) */
    private class Bars(private val status: Int, private val nav: Int) : Drawable() {
        var top = 0
        private val p = Paint()
        override fun draw(c: Canvas) {
            p.color = if (Color.alpha(nav) == 0) Color.BLACK else nav
            c.drawRect(bounds, p)
            p.color = if (Color.alpha(status) == 0) Color.BLACK else status
            c.drawRect(bounds.left.toFloat(), bounds.top.toFloat(), bounds.right.toFloat(), (bounds.top + top).toFloat(), p)
        }
        override fun setAlpha(alpha: Int) {}
        override fun setColorFilter(cf: ColorFilter?) {}
        @Deprecated("Deprecated in Java")
        override fun getOpacity() = PixelFormat.OPAQUE
    }

    override fun onActivityCreated(a: Activity, b: Bundle?) {}
    override fun onActivityStarted(a: Activity) {}
    override fun onActivityResumed(a: Activity) {}
    override fun onActivityPaused(a: Activity) {}
    override fun onActivityStopped(a: Activity) {}
    override fun onActivitySaveInstanceState(a: Activity, b: Bundle) {}
    override fun onActivityDestroyed(a: Activity) {}
}
