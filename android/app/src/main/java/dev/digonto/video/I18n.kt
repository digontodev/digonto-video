package dev.digonto.video

import android.content.res.Resources
import org.json.JSONObject

/** the app's texts in the phone's language (English when there is no translation) */
object I18n {
    val map: Map<String, String> by lazy {
        val lang = Resources.getSystem().configuration.locales[0].language
        try {
            val s = I18n::class.java.getResourceAsStream("/i18n/$lang.json")?.bufferedReader()?.readText() ?: return@lazy emptyMap()
            val o = JSONObject(s)
            o.keys().asSequence().associateWith { o.getString(it) }
        } catch (e: Exception) { emptyMap() }
    }
}

fun tr(s: String): String = I18n.map[s] ?: s
