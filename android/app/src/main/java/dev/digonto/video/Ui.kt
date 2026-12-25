package dev.digonto.video

import android.app.Activity
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView

/** the Digonto look (Dusk colours, glass header, rose-amber main buttons), built in code */
object Dg {
    /** true when the phone is in dark mode: colours below follow it */
    val dark get() = (android.content.res.Resources.getSystem().configuration.uiMode and android.content.res.Configuration.UI_MODE_NIGHT_MASK) == android.content.res.Configuration.UI_MODE_NIGHT_YES
    const val WINE_FIXED = 0xFF8A2150.toInt()
    /** cards and bars: white in light mode, dark plum in dark mode */
    val CARD get() = if (dark) 0xFF221A36.toInt() else 0xFFFFFFFF.toInt()
    const val NIGHT = 0xFF1D1548.toInt()
    const val PLUM = 0xFF4A1F6E.toInt()
    val WINE get() = if (dark) 0xFFFF8FA8.toInt() else 0xFF8A2150.toInt()
    val INK get() = if (dark) 0xFFF3EEFA.toInt() else 0xFF1B1040.toInt()
    val SOFT get() = if (dark) 0xFFA99FC4.toInt() else 0xFF8A7FA6.toInt()
    val PAPER get() = if (dark) 0xFF17112B.toInt() else 0xFFF6F2FA.toInt()
    val LINE get() = if (dark) 0xFF3D3156.toInt() else 0xFFD0C4E1.toInt()
    const val ROSE = 0xFFFF6F8E.toInt()
    const val AMBER = 0xFFFFB05A.toInt()
    const val ACCENT = 0xFFC2395C.toInt()
    val DEEP get() = if (dark) 0xFFFFFFFF.toInt() else 0xFF2A1241.toInt()
}

fun Context.dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()
fun Context.dpf(v: Float): Float = v * resources.displayMetrics.density

/** the top bar: Dusk gradient, the app icon (or a back arrow), title and a line under it */
fun Activity.header(title: String, subtitle: String?, onBack: (() -> Unit)?): LinearLayout {
    val bar = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setPadding(dp(14), dp(14), dp(10), dp(14))
        background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(Dg.NIGHT, Dg.PLUM, Dg.WINE_FIXED))
    }
    if (onBack != null) {
        bar.addView(TextView(this).apply {
            text = "‹"
            textSize = 30f
            setTextColor(Color.WHITE)
            setPadding(dp(4), 0, dp(14), dp(4))
            contentDescription = tr("Back")
            setOnClickListener { onBack() }
        })
    } else {
        bar.addView(ImageView(this).apply {
            setImageResource(R.mipmap.ic_launcher)
            layoutParams = LinearLayout.LayoutParams(dp(40), dp(40)).apply { marginEnd = dp(12) }
        })
    }
    val texts = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    texts.addView(TextView(this).apply {
        text = title
        textSize = 20f
        setTypeface(typeface, Typeface.BOLD)
        setTextColor(Color.WHITE)
        maxLines = 1
        ellipsize = android.text.TextUtils.TruncateAt.MIDDLE
    })
    if (subtitle != null) texts.addView(TextView(this).apply {
        text = subtitle
        textSize = 13f
        setTextColor(0xFFE9D5EE.toInt())
    })
    bar.addView(texts, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
    return bar
}

/** a small white glass button for the header */
fun Activity.headerAction(bar: LinearLayout, label: String, onClick: () -> Unit): TextView {
    val t = TextView(this).apply {
        text = label
        textSize = 14f
        setTextColor(Color.WHITE)
        setPadding(dp(12), dp(7), dp(12), dp(7))
        background = GradientDrawable().apply {
            cornerRadius = dpf(16f)
            setColor(0x33FFFFFF)
            setStroke(dp(1), 0x66FFFFFF)
        }
        setOnClickListener { onClick() }
    }
    bar.addView(t, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { marginStart = dp(6) })
    return t
}

fun Context.mainButton(label: String, onClick: () -> Unit): Button = Button(this).apply {
    text = label
    isAllCaps = false
    textSize = 16f
    setTypeface(typeface, Typeface.BOLD)
    setTextColor(Color.WHITE)
    stateListAnimator = null
    background = GradientDrawable(GradientDrawable.Orientation.LEFT_RIGHT, intArrayOf(Dg.ROSE, Dg.AMBER)).apply { cornerRadius = dpf(14f) }
    setPadding(dp(18), dp(14), dp(18), dp(14))
    setOnClickListener { onClick() }
}

fun Context.plainButton(label: String, onClick: () -> Unit): Button = Button(this).apply {
    text = label
    isAllCaps = false
    textSize = 15f
    setTextColor(Dg.INK)
    stateListAnimator = null
    background = GradientDrawable().apply {
        cornerRadius = dpf(14f)
        setColor(Dg.CARD)
        setStroke(dp(1), Dg.LINE)
    }
    setPadding(dp(16), dp(12), dp(16), dp(12))
    setOnClickListener { onClick() }
}

/** a round glass button on the dark camera / review bars */
fun Context.glassButton(label: String, onClick: () -> Unit): TextView = TextView(this).apply {
    text = label
    textSize = 14f
    gravity = Gravity.CENTER
    setTextColor(Color.WHITE)
    setPadding(dp(14), dp(9), dp(14), dp(9))
    background = GradientDrawable().apply {
        cornerRadius = dpf(20f)
        setColor(0x33FFFFFF)
        setStroke(dp(1), 0x55FFFFFF)
    }
    setOnClickListener { onClick() }
}

fun View.lp(w: Int, h: Int, weight: Float = 0f, margin: Int = 0): View {
    layoutParams = LinearLayout.LayoutParams(w, h, weight).apply { setMargins(margin, margin, margin, margin) }
    return this
}

const val MATCH = ViewGroup.LayoutParams.MATCH_PARENT
const val WRAP = ViewGroup.LayoutParams.WRAP_CONTENT
