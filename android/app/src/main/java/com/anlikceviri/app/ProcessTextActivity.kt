package com.anlikceviri.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.tts.TextToSpeech
import android.view.View
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.anlikceviri.app.databinding.ActivityProcessTextBinding
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import java.util.Locale

/**
 * Android metin secim menusunden (Kopyala/Yapistir/Paylas altinda veya yaninda)
 * tiklandiginda mevcut uygulamanin uzerinde kucuk yuzen kart olarak acilir.
 */
class ProcessTextActivity : AppCompatActivity(), TextToSpeech.OnInitListener {

    private lateinit var binding: ActivityProcessTextBinding
    private lateinit var store: LocalStore
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private var tts: TextToSpeech? = null
    private var ttsReady: Boolean = false

    private var sourceText: String = ""
    private var currentSrcLang: String = "auto"
    private var currentTgtLang: String = "tr"
    private var lastResult: TranslationResult? = null
    private var isReadOnly: Boolean = true
    private var defLoaded: Boolean = false
    private var defLoading: Boolean = false
    private var defVisible: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityProcessTextBinding.inflate(layoutInflater)
        setContentView(binding.root)
        store = LocalStore(this)

        currentSrcLang = store.srcLang
        currentTgtLang = store.tgtLang

        sourceText = intent.getCharSequenceExtra(Intent.EXTRA_PROCESS_TEXT)?.toString()?.trim().orEmpty()
        isReadOnly = intent.getBooleanExtra(Intent.EXTRA_PROCESS_TEXT_READONLY, true)

        if (sourceText.isEmpty()) {
            finish()
            return
        }

        tts = TextToSpeech(this, this)

        // Kart dışına dokununca kapat
        binding.rootScrim.setOnClickListener { finish() }
        binding.cardContainer.setOnClickListener { /* tıklamayı tüket */ }

        binding.btnClose.setOnClickListener { finish() }
        binding.btnSwap.setOnClickListener { swapDirectionAndRetranslate() }
        binding.btnSpeakTarget.setOnClickListener { speakTarget() }
        binding.btnSpeakSource.setOnClickListener { speakSource() }
        binding.btnCopy.setOnClickListener { copyTranslation() }
        binding.btnDefine.setOnClickListener { toggleDefinition() }

        if (!isReadOnly) {
            binding.btnReplace.visibility = View.VISIBLE
            binding.btnReplace.setOnClickListener { replaceSelectedText() }
        } else {
            binding.btnReplace.visibility = View.GONE
        }

        binding.tvOriginal.text = "Seçilen: $sourceText"
        startTranslation()
    }

    override fun onInit(status: Int) {
        ttsReady = (status == TextToSpeech.SUCCESS)
    }

    private fun localeFor(code: String): Locale = when (code.trim().lowercase().substringBefore("-")) {
        "tr" -> Locale("tr", "TR")
        "en" -> Locale.US
        "de" -> Locale.GERMANY
        "fr" -> Locale.FRANCE
        "es" -> Locale("es", "ES")
        "it" -> Locale.ITALY
        "ru" -> Locale("ru", "RU")
        "ja" -> Locale.JAPAN
        "ar" -> Locale("ar", "SA")
        else -> Locale.US
    }

    private fun speakText(text: String, langCode: String) {
        val cleaned = text.trim()
        if (cleaned.isEmpty()) return
        val engine = tts
        if (!ttsReady || engine == null) {
            Toast.makeText(this, "Sesli okuma hazır değil.", Toast.LENGTH_SHORT).show()
            return
        }
        val locale = localeFor(langCode)
        val res = engine.setLanguage(locale)
        if (res == TextToSpeech.LANG_MISSING_DATA || res == TextToSpeech.LANG_NOT_SUPPORTED) {
            Toast.makeText(this, "${locale.displayLanguage} ses paketi cihazda yüklü değil.", Toast.LENGTH_SHORT).show()
            return
        }
        engine.speak(cleaned, TextToSpeech.QUEUE_FLUSH, null, "anlik_ceviri_tts")
    }

    private fun speakTarget() {
        val result = lastResult ?: return
        if (!result.ok) return
        speakText(result.translated, result.targetLang.ifEmpty { currentTgtLang })
    }

    private fun speakSource() {
        val lang = lastResult?.detectedLang?.takeIf { it.isNotEmpty() && it != "auto" }
            ?: currentSrcLang.takeIf { it != "auto" }
            ?: "en"
        speakText(sourceText, lang)
    }

    private fun swapDirectionAndRetranslate() {
        if (currentSrcLang != "auto") {
            val tmp = currentSrcLang
            currentSrcLang = currentTgtLang
            currentTgtLang = tmp
        } else {
            val oldTgt = currentTgtLang
            var newTgt = store.lastForeignLang
            if (newTgt == oldTgt) {
                newTgt = if (oldTgt == "tr") "en" else "tr"
            }
            currentSrcLang = oldTgt
            currentTgtLang = newTgt
        }

        if (currentTgtLang != "tr") {
            store.lastForeignLang = currentTgtLang
        }
        store.srcLang = currentSrcLang
        store.tgtLang = currentTgtLang

        defLoaded = false
        defLoading = false
        defVisible = false
        binding.defSection.visibility = View.GONE

        startTranslation()
    }

    private fun startTranslation() {
        binding.tvHeaderLang.text = "Çevriliyor..."
        binding.tvTranslation.text = "Çevriliyor..."
        binding.tvModeBadge.visibility = View.GONE
        binding.tvAlternatives.visibility = View.GONE
        binding.btnCopy.isEnabled = true
        binding.btnReplace.isEnabled = true

        val reqSrc = currentSrcLang
        val reqTgt = currentTgtLang

        scope.launch {
            val result = TranslationEngine.translate(
                context = this@ProcessTextActivity,
                store = store,
                text = sourceText,
                srcLang = reqSrc,
                tgtLang = reqTgt
            )
            lastResult = result

            if (!result.ok) {
                binding.tvHeaderLang.text = "Bilgi"
                binding.tvTranslation.text = result.translated
                binding.btnCopy.isEnabled = false
                binding.btnReplace.isEnabled = false
                return@launch
            }

            val srcName = TranslationEngine.langNames[result.detectedLang]
                ?: result.detectedLang.uppercase().ifEmpty { "Oto" }
            val tgtName = TranslationEngine.langNames[result.targetLang]
                ?: result.targetLang.uppercase().ifEmpty { "TR" }
            binding.tvHeaderLang.text = "$srcName → $tgtName"
            binding.tvTranslation.text = result.translated

            if (result.sourceMode.isNotEmpty()) {
                binding.tvModeBadge.text = result.sourceMode
                binding.tvModeBadge.visibility = View.VISIBLE
            }

            if (result.alternatives.isNotEmpty()) {
                binding.tvAlternatives.text = "Diğer: " + result.alternatives.joinToString("  •  ")
                binding.tvAlternatives.visibility = View.VISIBLE
            }

            when (store.defMode) {
                "always" -> if (TermSimilarity.isShortTerm(sourceText)) {
                    loadDefinition(autoTriggered = false)
                }
                "similar" -> if (TermSimilarity.isSimilarTerm(sourceText, result.translated)) {
                    loadDefinition(autoTriggered = true)
                }
                // "manual" -> sadece 📖 Tanım düğmesine basınca açılır
            }
        }
    }

    private fun toggleDefinition() {
        val result = lastResult ?: return
        if (!result.ok) return

        if (defVisible && (defLoaded || defLoading)) {
            binding.defSection.visibility = View.GONE
            defVisible = false
            return
        }

        if (defLoaded) {
            binding.defSection.visibility = View.VISIBLE
            defVisible = true
            return
        }

        loadDefinition(autoTriggered = false)
    }

    private fun loadDefinition(autoTriggered: Boolean) {
        val result = lastResult ?: return
        if (defLoading) return

        defLoading = true
        defVisible = true
        binding.defSection.visibility = View.VISIBLE
        binding.tvDefTitle.text = if (autoTriggered) {
            "📖 Sözlük Tanımı (benzer terim algılandı)"
        } else {
            "📖 Sözlük Tanımı"
        }
        binding.tvDefBody.text = "Sözlük tanımı aranıyor..."

        scope.launch {
            val (_, defText) = TranslationEngine.fetchDefinition(
                context = this@ProcessTextActivity,
                store = store,
                term = sourceText,
                translated = result.translated,
                srcLang = result.detectedLang,
                tgtLang = result.targetLang,
                gtxDefs = result.gtxDefs
            )
            defLoading = false
            defLoaded = true
            binding.tvDefBody.text = defText
        }
    }

    private fun copyTranslation() {
        val translated = lastResult?.translated ?: return
        if (translated.isBlank()) return
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("Anlık Çeviri", translated))
        Toast.makeText(this, "Kopyalandı", Toast.LENGTH_SHORT).show()
    }

    private fun replaceSelectedText() {
        val translated = lastResult?.translated ?: return
        if (translated.isBlank() || isReadOnly) return
        val data = Intent().apply {
            putExtra(Intent.EXTRA_PROCESS_TEXT, translated)
        }
        setResult(RESULT_OK, data)
        finish()
    }

    override fun onDestroy() {
        tts?.stop()
        tts?.shutdown()
        tts = null
        scope.cancel()
        super.onDestroy()
    }
}
