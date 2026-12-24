package com.anlikceviri.app

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Cihaz ici ayarlar, dil cifti bazli cevrimdisi ceviri/tanim onbellegi ve gomulu sozluk.
 */
class LocalStore(private val context: Context) {

    private val prefs = context.getSharedPreferences("anlik_ceviri_prefs", Context.MODE_PRIVATE)
    private val cachePrefs = context.getSharedPreferences("anlik_ceviri_cache", Context.MODE_PRIVATE)

    @Volatile
    private var glossaryCache: Map<String, String>? = null

    var srcLang: String
        get() = prefs.getString("src_lang", "auto") ?: "auto"
        set(value) = prefs.edit().putString("src_lang", value).apply()

    var tgtLang: String
        get() = prefs.getString("tgt_lang", "tr") ?: "tr"
        set(value) = prefs.edit().putString("tgt_lang", value).apply()

    var lastForeignLang: String
        get() = prefs.getString("last_foreign_lang", "en") ?: "en"
        set(value) = prefs.edit().putString("last_foreign_lang", value).apply()

    /**
     * "similar" -> yakin/benzer terimlerde otomatik (varsayilan)
     * "always"  -> her kisa kelimede otomatik
     * "manual"  -> sadece 📖 Tanim dugmesine basinca
     */
    var defMode: String
        get() {
            val saved = prefs.getString("def_mode", null)
            if (saved in setOf("similar", "always", "manual")) {
                return saved!!
            }
            // v1.0 ayarindan otomatik gecis
            val legacyAuto = prefs.getBoolean("auto_def_similar", true)
            return if (legacyAuto) "similar" else "manual"
        }
        set(value) {
            val valid = if (value in setOf("similar", "always", "manual")) value else "similar"
            prefs.edit()
                .putString("def_mode", valid)
                .putBoolean("auto_def_similar", valid != "manual")
                .apply()
        }

    var autoShowDefinitionForSimilar: Boolean
        get() = defMode != "manual"
        set(value) {
            defMode = if (value) "similar" else "manual"
        }

    fun saveTranslation(source: String, srcLang: String, tgtLang: String, result: TranslationResult) {
        if (!result.ok) return
        val key = normalizeKey("tr:${srcLang.lowercase()}->${tgtLang.lowercase()}", source)
        val json = JSONObject().apply {
            put("translated", result.translated)
            put("detected", result.detectedLang)
            put("target", result.targetLang)
            put("alternatives", JSONArray(result.alternatives))
            put("gtxDefs", JSONArray(result.gtxDefs))
        }
        cachePrefs.edit().putString(key, json.toString()).apply()
    }

    fun getCachedTranslation(source: String, srcLang: String, tgtLang: String): TranslationResult? {
        val key = normalizeKey("tr:${srcLang.lowercase()}->${tgtLang.lowercase()}", source)
        val raw = cachePrefs.getString(key, null) ?: return null
        return try {
            val obj = JSONObject(raw)
            val alts = mutableListOf<String>()
            val altArr = obj.optJSONArray("alternatives")
            if (altArr != null) {
                for (i in 0 until altArr.length()) {
                    val v = altArr.optString(i).trim()
                    if (v.isNotEmpty()) alts.add(v)
                }
            }
            val defs = mutableListOf<String>()
            val defArr = obj.optJSONArray("gtxDefs")
            if (defArr != null) {
                for (i in 0 until defArr.length()) {
                    val v = defArr.optString(i).trim()
                    if (v.isNotEmpty()) defs.add(v)
                }
            }
            TranslationResult(
                ok = true,
                translated = obj.optString("translated"),
                detectedLang = obj.optString("detected"),
                targetLang = obj.optString("target", tgtLang),
                alternatives = alts,
                gtxDefs = defs,
                sourceMode = "Önbellek (Çevrimdışı)"
            )
        } catch (_: Exception) {
            null
        }
    }

    fun saveDefinition(term: String, definition: String) {
        if (definition.isBlank()) return
        cachePrefs.edit().putString(normalizeKey("def", term), definition).apply()
    }

    fun getCachedDefinition(term: String): String? {
        return cachePrefs.getString(normalizeKey("def", term), null)?.takeIf { it.isNotBlank() }
    }

    fun lookupOfflineGlossary(term: String): String? {
        val map = getOrLoadGlossary()
        val key = term.trim().lowercase().trim('.', ',', ';', ':', '!', '?', '"', '\'', '(', ')')
        return map[key]
    }

    private fun getOrLoadGlossary(): Map<String, String> {
        glossaryCache?.let { return it }
        synchronized(this) {
            glossaryCache?.let { return it }
            val loaded = mutableMapOf<String, String>()
            try {
                val text = context.assets.open("offline_glossary.json")
                    .bufferedReader(Charsets.UTF_8)
                    .use { it.readText() }
                val obj = JSONObject(text)
                val keys = obj.keys()
                while (keys.hasNext()) {
                    val k = keys.next()
                    loaded[k.trim().lowercase()] = obj.optString(k).trim()
                }
            } catch (_: Exception) {
                // Glossary optional fallback
            }
            glossaryCache = loaded
            return loaded
        }
    }

    private fun normalizeKey(prefix: String, text: String): String {
        val clean = text.trim().lowercase().replace(Regex("\\s+"), " ")
        return "$prefix:$clean"
    }
}
