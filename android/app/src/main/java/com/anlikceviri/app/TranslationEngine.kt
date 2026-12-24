package com.anlikceviri.app

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import com.google.mlkit.common.model.DownloadConditions
import com.google.mlkit.common.model.RemoteModelManager
import com.google.mlkit.nl.translate.TranslateLanguage
import com.google.mlkit.nl.translate.TranslateRemoteModel
import com.google.mlkit.nl.translate.Translation
import com.google.mlkit.nl.translate.TranslatorOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import kotlin.coroutines.resume
import kotlin.math.max

data class TranslationResult(
    val ok: Boolean,
    val translated: String,
    val detectedLang: String = "",
    val targetLang: String = "tr",
    val alternatives: List<String> = emptyList(),
    val gtxDefs: List<String> = emptyList(),
    val sourceMode: String = ""
)

object TermSimilarity {
    private val trMap = mapOf(
        'ç' to 'c', 'Ç' to 'c',
        'ğ' to 'g', 'Ğ' to 'g',
        'ı' to 'i', 'İ' to 'i', 'I' to 'i',
        'ö' to 'o', 'Ö' to 'o',
        'ş' to 's', 'Ş' to 's',
        'ü' to 'u', 'Ü' to 'u'
    )

    private fun normalize(s: String): String {
        val sb = StringBuilder()
        for (ch in s.lowercase()) {
            val mapped = trMap[ch] ?: ch
            if (mapped.isLetterOrDigit() || mapped.isWhitespace()) {
                sb.append(mapped)
            }
        }
        return sb.toString().trim().replace(Regex("\\s+"), " ")
    }

    fun isShortTerm(text: String): Boolean {
        val clean = text.trim().replace(Regex("\\s+"), " ")
        if (clean.isEmpty()) return false
        return clean.length <= 40 && clean.split(" ").size in 1..3
    }

    fun isSimilarTerm(source: String, translated: String): Boolean {
        val src = source.trim().replace(Regex("\\s+"), " ")
        val tr = translated.trim().replace(Regex("\\s+"), " ")
        if (src.isEmpty() || tr.isEmpty()) return false
        if (!isShortTerm(src)) return false

        val nSrc = normalize(src)
        val nTr = normalize(tr)
        if (nSrc.isEmpty() || nTr.isEmpty()) return false
        if (nSrc == nTr) return true

        val maxLen = max(nSrc.length, nTr.length)
        val dist = levenshtein(nSrc, nTr)
        val ratio = 1.0 - (dist.toDouble() / maxLen.toDouble())
        return ratio >= 0.62
    }

    private fun levenshtein(a: String, b: String): Int {
        val dp = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            var prev = dp[0]
            dp[0] = i
            for (j in 1..b.length) {
                val temp = dp[j]
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                dp[j] = minOf(dp[j] + 1, dp[j - 1] + 1, prev + cost)
                prev = temp
            }
        }
        return dp[b.length]
    }
}

object TranslationEngine {

    val SUPPORTED_LANGS: List<Pair<String, String>> = listOf(
        "auto" to "Otomatik",
        "tr" to "Türkçe",
        "en" to "İngilizce",
        "de" to "Almanca",
        "fr" to "Fransızca",
        "es" to "İspanyolca",
        "it" to "İtalyanca",
        "ru" to "Rusça",
        "ja" to "Japonca",
        "ar" to "Arapça"
    )

    val TARGET_LANGS: List<Pair<String, String>> = SUPPORTED_LANGS.filter { it.first != "auto" }

    private val posTrMap = mapOf(
        "noun" to "isim",
        "verb" to "fiil",
        "adjective" to "sıfat",
        "adverb" to "zarf",
        "pronoun" to "zamir",
        "preposition" to "edat",
        "conjunction" to "bağlaç",
        "interjection" to "ünlem",
        "abbreviation" to "kısaltma"
    )

    val langNames = mapOf(
        "auto" to "Oto",
        "en" to "İngilizce",
        "tr" to "Türkçe",
        "de" to "Almanca",
        "fr" to "Fransızca",
        "es" to "İspanyolca",
        "it" to "İtalyanca",
        "pt" to "Portekizce",
        "ru" to "Rusça",
        "ja" to "Japonca",
        "ko" to "Korece",
        "zh-cn" to "Çince",
        "zh-tw" to "Çince",
        "ar" to "Arapça",
        "nl" to "Felemenkçe"
    )

    fun toMlKitLang(code: String): String? = when (code.trim().lowercase().substringBefore("-")) {
        "tr" -> TranslateLanguage.TURKISH
        "en" -> TranslateLanguage.ENGLISH
        "de" -> TranslateLanguage.GERMAN
        "fr" -> TranslateLanguage.FRENCH
        "es" -> TranslateLanguage.SPANISH
        "it" -> TranslateLanguage.ITALIAN
        "ru" -> TranslateLanguage.RUSSIAN
        "ja" -> TranslateLanguage.JAPANESE
        "ar" -> TranslateLanguage.ARABIC
        else -> null
    }

    fun isOnline(context: Context): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val net = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(net) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
    }

    suspend fun isOfflineLangDownloaded(code: String): Boolean = suspendCancellableCoroutine { cont ->
        val mlCode = toMlKitLang(code)
        if (mlCode == null) {
            cont.resume(false)
            return@suspendCancellableCoroutine
        }
        val model = TranslateRemoteModel.Builder(mlCode).build()
        RemoteModelManager.getInstance().isModelDownloaded(model)
            .addOnSuccessListener { downloaded -> cont.resume(downloaded) }
            .addOnFailureListener { cont.resume(false) }
    }

    suspend fun downloadOfflinePair(
        srcCode: String,
        tgtCode: String,
        onResult: (Boolean, String) -> Unit
    ) {
        val neededCodes = linkedSetOf<String>()
        if (srcCode == "auto") {
            neededCodes.add("en")
            neededCodes.add("tr")
            neededCodes.add(tgtCode)
        } else {
            neededCodes.add(srcCode)
            neededCodes.add(tgtCode)
        }

        val mlCodes = neededCodes.mapNotNull { code -> toMlKitLang(code)?.let { code to it } }
        if (mlCodes.size < 2) {
            onResult(false, "Bu dil çifti için çevrimdışı model bulunamadı.")
            return
        }

        val conditions = DownloadConditions.Builder().build()
        val manager = RemoteModelManager.getInstance()
        val failed = mutableListOf<String>()

        for ((code, mlCode) in mlCodes) {
            val ok = suspendCancellableCoroutine<Boolean> { cont ->
                val model = TranslateRemoteModel.Builder(mlCode).build()
                manager.download(model, conditions)
                    .addOnSuccessListener { cont.resume(true) }
                    .addOnFailureListener { cont.resume(false) }
            }
            if (!ok) {
                failed.add(langNames[code] ?: code.uppercase())
            }
        }

        if (failed.isEmpty()) {
            val label = neededCodes.joinToString(" ↔ ") { (langNames[it] ?: it.uppercase()) }
            onResult(true, "Çevrimdışı paket hazır: $label")
        } else {
            onResult(false, "İndirilemeyen dil(ler): ${failed.joinToString(", ")}")
        }
    }

    suspend fun deleteOfflineLang(code: String, onResult: (Boolean, String) -> Unit) {
        val mlCode = toMlKitLang(code)
        if (mlCode == null) {
            onResult(false, "Geçersiz dil kodu.")
            return
        }
        val model = TranslateRemoteModel.Builder(mlCode).build()
        suspendCancellableCoroutine<Unit> { cont ->
            RemoteModelManager.getInstance().deleteDownloadedModel(model)
                .addOnSuccessListener {
                    onResult(true, "${langNames[code] ?: code.uppercase()} çevrimdışı modeli silindi.")
                    cont.resume(Unit)
                }
                .addOnFailureListener { err ->
                    onResult(false, "Silinemedi: ${err.localizedMessage ?: "Hata"}")
                    cont.resume(Unit)
                }
        }
    }

    suspend fun translate(
        context: Context,
        store: LocalStore,
        text: String,
        srcLang: String = "auto",
        tgtLang: String = "tr"
    ): TranslationResult = withContext(Dispatchers.IO) {
        val cleaned = text.trim().replace(Regex("\\s+"), " ")
        if (cleaned.isEmpty()) {
            return@withContext TranslationResult(false, "Çevrilecek metin bulunamadı.", targetLang = tgtLang)
        }

        val sl = srcLang.ifBlank { "auto" }.lowercase()
        val tl = tgtLang.ifBlank { "tr" }.lowercase()

        // 1) İnternet varsa Google GTX (zengin sonuç: ana çeviri + alternatifler + tanımlar)
        if (isOnline(context)) {
            val gtxResult = translateViaGtx(cleaned, sl, tl)
            if (gtxResult != null && gtxResult.ok) {
                store.saveTranslation(cleaned, sl, tl, gtxResult)
                return@withContext gtxResult
            }
        }

        // 2) Çevrimdışı önbellek (daha önce bu dil çiftinde çevrilmişse anında döner)
        store.getCachedTranslation(cleaned, sl, tl)?.let { return@withContext it }

        // 3) Çevrimdışı ML Kit (iki dilin modeli de indirilmişse)
        val mlSrcCode = if (sl == "auto") "en" else sl
        val mlSrc = toMlKitLang(mlSrcCode)
        val mlTgt = toMlKitLang(tl)
        if (mlSrc != null && mlTgt != null && mlSrc != mlTgt) {
            val srcReady = isOfflineLangDownloaded(mlSrcCode)
            val tgtReady = isOfflineLangDownloaded(tl)
            if (srcReady && tgtReady) {
                val mlResult = translateViaMlKit(cleaned, mlSrcCode, mlSrc, tl, mlTgt)
                if (mlResult != null && mlResult.ok) {
                    store.saveTranslation(cleaned, sl, tl, mlResult)
                    return@withContext mlResult
                }
            }
        }

        // 4) Gömülü sözlükte doğrudan karşılık varsa
        store.lookupOfflineGlossary(cleaned)?.let { glossary ->
            return@withContext TranslationResult(
                ok = true,
                translated = cleaned,
                detectedLang = mlSrcCode,
                targetLang = tl,
                sourceMode = "Yerel Sözlük (Çevrimdışı)",
                gtxDefs = listOf(glossary)
            )
        }

        val srcLabel = langNames[mlSrcCode] ?: mlSrcCode.uppercase()
        val tgtLabel = langNames[tl] ?: tl.uppercase()
        TranslationResult(
            ok = false,
            translated = "İnternet yok ve $srcLabel ↔ $tgtLabel çevrimdışı modeli henüz indirilmemiş. " +
                "Anlık Çeviri uygulamasını açıp ilgili çevrimdışı paketi indirebilirsin.",
            targetLang = tl
        )
    }

    suspend fun fetchDefinition(
        context: Context,
        store: LocalStore,
        term: String,
        translated: String,
        srcLang: String,
        tgtLang: String = "tr",
        gtxDefs: List<String> = emptyList()
    ): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val cleanTerm = term.trim()
        val cleanTr = translated.trim()
        val sl = srcLang.trim().lowercase()
        val tl = tgtLang.trim().lowercase().ifEmpty { "tr" }

        // 1) Önbellek
        store.getCachedDefinition(cleanTerm)?.let { return@withContext true to it }

        // 2) Gömülü çevrimdışı teknik sözlük
        val offlineHit = store.lookupOfflineGlossary(cleanTerm)
            ?: store.lookupOfflineGlossary(cleanTr)
        if (offlineHit != null && !isOnline(context)) {
            return@withContext true to offlineHit
        }

        // 3) İnternet varsa: TR Vikipedi -> Free Dictionary API -> GTX tanımları -> DE/Kaynak/EN Vikipedi
        if (isOnline(context)) {
            val trOrder = if (sl.startsWith("tr")) listOf(cleanTerm, cleanTr) else listOf(cleanTr, cleanTerm)
            val seenTr = mutableSetOf<String>()
            for (candidate in trOrder) {
                val key = candidate.lowercase()
                if (key.isEmpty() || !seenTr.add(key)) continue
                val wikiTr = fetchWikiSummary(candidate, "tr")
                if (!wikiTr.isNullOrBlank()) {
                    store.saveDefinition(cleanTerm, wikiTr)
                    return@withContext true to wikiTr
                }
            }

            val enCandidate = when {
                tl.startsWith("en") && cleanTr.split(" ").size <= 2 -> cleanTr
                (sl.isEmpty() || sl.startsWith("en")) && cleanTerm.split(" ").size <= 2 -> cleanTerm
                else -> ""
            }
            if (enCandidate.isNotEmpty()) {
                val dictText = fetchFreeDictionary(enCandidate)
                if (!dictText.isNullOrBlank()) {
                    store.saveDefinition(cleanTerm, dictText)
                    return@withContext true to dictText
                }
            }

            if (gtxDefs.isNotEmpty()) {
                val lines = gtxDefs.take(2).mapNotNull { raw ->
                    translateBasicGtx(raw, sl.ifEmpty { "auto" }, "tr").ifBlank { raw }
                }
                if (lines.isNotEmpty()) {
                    val joined = lines.joinToString("\n")
                    store.saveDefinition(cleanTerm, joined)
                    return@withContext true to joined
                }
            }

            val foreignAttempts = mutableListOf<Pair<String, String>>()
            if (sl.startsWith("de")) {
                foreignAttempts.add(cleanTerm to "de")
            } else if (tl.startsWith("de")) {
                foreignAttempts.add(cleanTr to "de")
            }
            if (sl.isNotEmpty() && sl !in setOf("auto", "tr", "de", "en")) {
                foreignAttempts.add(cleanTerm to sl.substringBefore("-"))
            } else if (tl !in setOf("tr", "de", "en")) {
                foreignAttempts.add(cleanTr to tl.substringBefore("-"))
            }
            foreignAttempts.add((if (tl.startsWith("en")) cleanTr else cleanTerm) to "en")

            val seenForeign = mutableSetOf<String>()
            for ((cand, wikiLang) in foreignAttempts) {
                val key = "$wikiLang:${cand.lowercase()}"
                if (cand.isBlank() || !seenForeign.add(key)) continue
                val fSummary = fetchWikiSummary(cand, wikiLang)
                if (!fSummary.isNullOrBlank()) {
                    val trSummary = translateBasicGtx(fSummary, wikiLang, "tr").ifBlank { fSummary }
                    store.saveDefinition(cleanTerm, trSummary)
                    return@withContext true to trSummary
                }
            }
        }

        // 4) İnternetten bulunamadıysa gömülü sözlük yedeği
        if (offlineHit != null) {
            return@withContext true to offlineHit
        }

        false to if (isOnline(context)) {
            "Bu ifade için sözlük tanımı bulunamadı."
        } else {
            "İnternet yok. Daha önce bakılan kelimeler ve temel teknik terimler çevrimdışı açılır."
        }
    }

    private fun translateViaGtx(cleaned: String, sl: String, tl: String): TranslationResult? {
        return try {
            val encoded = URLEncoder.encode(cleaned, "UTF-8")
            val urlStr = "https://translate.googleapis.com/translate_a/single" +
                "?client=gtx&sl=$sl&tl=$tl&dt=t&dt=bd&dt=md&q=$encoded"
            val raw = httpGet(urlStr, timeoutMs = 5500) ?: return null
            val root = JSONArray(raw)

            val segs = root.optJSONArray(0)
            val sb = StringBuilder()
            if (segs != null) {
                for (i in 0 until segs.length()) {
                    val seg = segs.optJSONArray(i)
                    if (seg != null) sb.append(seg.optString(0))
                }
            }
            val translated = sb.toString().trim()
            if (translated.isEmpty()) return null

            var detected = root.optString(2, "").lowercase()
            if (detected.isEmpty() && sl != "auto") {
                detected = sl
            }

            val alternatives = mutableListOf<String>()
            val bdArr = root.optJSONArray(1)
            if (bdArr != null) {
                for (i in 0 until minOf(bdArr.length(), 3)) {
                    val entry = bdArr.optJSONArray(i) ?: continue
                    val posRaw = entry.optString(0, "").lowercase()
                    val posLabel = posTrMap[posRaw] ?: posRaw
                    val termsArr = entry.optJSONArray(1) ?: continue
                    val terms = mutableListOf<String>()
                    for (j in 0 until minOf(termsArr.length(), 4)) {
                        val t = termsArr.optString(j).trim()
                        if (t.isNotEmpty()) terms.add(t)
                    }
                    if (terms.isNotEmpty()) {
                        val prefix = if (posLabel.isNotEmpty()) "$posLabel: " else ""
                        alternatives.add(prefix + terms.joinToString(", "))
                    }
                }
            }

            val gtxDefs = mutableListOf<String>()
            val mdArr = root.optJSONArray(12)
            if (mdArr != null) {
                outer@ for (i in 0 until mdArr.length()) {
                    val entry = mdArr.optJSONArray(i) ?: continue
                    val posRaw = entry.optString(0, "").lowercase()
                    val posLabel = posTrMap[posRaw] ?: posRaw
                    val items = entry.optJSONArray(1) ?: continue
                    for (j in 0 until items.length()) {
                        val item = items.optJSONArray(j) ?: continue
                        val defText = item.optString(0).trim()
                        if (defText.isNotEmpty()) {
                            val prefix = if (posLabel.isNotEmpty()) "($posLabel) " else ""
                            gtxDefs.add(prefix + defText)
                            if (gtxDefs.size >= 2) break@outer
                        }
                    }
                }
            }

            TranslationResult(
                ok = true,
                translated = translated,
                detectedLang = detected,
                targetLang = tl,
                alternatives = alternatives,
                gtxDefs = gtxDefs,
                sourceMode = "Çevrimiçi"
            )
        } catch (_: Exception) {
            null
        }
    }

    private fun translateBasicGtx(text: String, sl: String, tl: String): String {
        val cleaned = text.trim().replace(Regex("\\s+"), " ")
        if (cleaned.isEmpty()) return ""
        return try {
            val encoded = URLEncoder.encode(cleaned, "UTF-8")
            val urlStr = "https://translate.googleapis.com/translate_a/single" +
                "?client=gtx&sl=$sl&tl=$tl&dt=t&q=$encoded"
            val raw = httpGet(urlStr, timeoutMs = 4500) ?: return ""
            val root = JSONArray(raw)
            val segs = root.optJSONArray(0) ?: return ""
            val sb = StringBuilder()
            for (i in 0 until segs.length()) {
                val seg = segs.optJSONArray(i)
                if (seg != null) sb.append(seg.optString(0))
            }
            sb.toString().trim()
        } catch (_: Exception) {
            ""
        }
    }

    private suspend fun translateViaMlKit(
        text: String,
        srcCode: String,
        mlSrc: String,
        tgtCode: String,
        mlTgt: String
    ): TranslationResult? = suspendCancellableCoroutine { cont ->
        val options = TranslatorOptions.Builder()
            .setSourceLanguage(mlSrc)
            .setTargetLanguage(mlTgt)
            .build()
        val translator = Translation.getClient(options)
        translator.translate(text)
            .addOnSuccessListener { result ->
                translator.close()
                cont.resume(
                    TranslationResult(
                        ok = true,
                        translated = result.trim(),
                        detectedLang = srcCode,
                        targetLang = tgtCode,
                        sourceMode = "Çevrimdışı (ML Kit)"
                    )
                )
            }
            .addOnFailureListener {
                translator.close()
                cont.resume(null)
            }
    }

    private fun fetchWikiSummary(term: String, lang: String): String? {
        val candidate = term.trim().trim('.', ',', ';', ':', '!', '?', '"', '\'', '(', ')')
        if (candidate.isEmpty() || candidate.length > 60) return null
        return try {
            val encoded = URLEncoder.encode(candidate, "UTF-8").replace("+", "%20")
            val urlStr = "https://$lang.wikipedia.org/api/rest_v1/page/summary/$encoded"
            val raw = httpGet(urlStr, timeoutMs = 4000) ?: return null
            val obj = JSONObject(raw)
            if (obj.optString("type") == "disambiguation") return null
            val extract = obj.optString("extract").trim()
            if (extract.isEmpty()) return null
            firstSentences(extract, maxSentences = 2, maxChars = 260)
        } catch (_: Exception) {
            null
        }
    }

    private fun fetchFreeDictionary(term: String): String? {
        val candidate = term.trim().lowercase().trim('.', ',', ';', ':', '!', '?', '"', '\'', '(', ')')
        if (candidate.isEmpty() || candidate.split(" ").size > 2) return null
        return try {
            val encoded = URLEncoder.encode(candidate, "UTF-8").replace("+", "%20")
            val urlStr = "https://api.dictionaryapi.dev/api/v2/entries/en/$encoded"
            val raw = httpGet(urlStr, timeoutMs = 4000) ?: return null
            val arr = JSONArray(raw)
            val entry = arr.optJSONObject(0) ?: return null
            val phonetic = entry.optString("phonetic").trim()
            val meanings = entry.optJSONArray("meanings") ?: return null
            val lines = mutableListOf<String>()
            outer@ for (i in 0 until meanings.length()) {
                val meaning = meanings.optJSONObject(i) ?: continue
                val posRaw = meaning.optString("partOfSpeech").lowercase()
                val posLabel = posTrMap[posRaw] ?: posRaw
                val defs = meaning.optJSONArray("definitions") ?: continue
                for (j in 0 until defs.length()) {
                    val d = defs.optJSONObject(j) ?: continue
                    val enDef = d.optString("definition").trim()
                    if (enDef.isNotEmpty()) {
                        val trDef = translateBasicGtx(enDef, "en", "tr").ifBlank { enDef }
                        val prefix = if (posLabel.isNotEmpty()) "($posLabel) " else ""
                        lines.add(prefix + trDef)
                        if (lines.size >= 2) break@outer
                    }
                }
            }
            if (lines.isEmpty()) return null
            val header = if (phonetic.isNotEmpty()) "Telaffuz: $phonetic\n" else ""
            header + lines.joinToString("\n")
        } catch (_: Exception) {
            null
        }
    }

    private fun firstSentences(text: String, maxSentences: Int, maxChars: Int): String {
        val cleaned = text.trim().replace(Regex("\\s+"), " ")
        val parts = cleaned.split(Regex("(?<=[.!?])\\s+"))
        var chosen = parts.take(maxSentences).joinToString(" ").trim()
        if (chosen.length > maxChars) {
            val cut = chosen.take(maxChars).substringBeforeLast(" ").trimEnd(',', ';', ':')
            chosen = (if (cut.isNotEmpty()) cut else chosen.take(maxChars)) + "…"
        }
        return chosen
    }

    private fun httpGet(urlStr: String, timeoutMs: Int): String? {
        var conn: HttpURLConnection? = null
        return try {
            conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("User-Agent", "AnlikCeviriAndroid/2.0")
            }
            if (conn.responseCode !in 200..299) return null
            conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } catch (_: Exception) {
            null
        } finally {
            conn?.disconnect()
        }
    }
}
