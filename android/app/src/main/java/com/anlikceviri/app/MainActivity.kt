package com.anlikceviri.app

import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.anlikceviri.app.databinding.ActivityMainBinding
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var store: LocalStore
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var suppressSpinnerEvents = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)
        store = LocalStore(this)

        setupLanguageSpinners()
        setupDefinitionMode()

        binding.btnSwapLangs.setOnClickListener { swapLanguages() }
        binding.btnDownloadEnTr.setOnClickListener { downloadPair("en", "tr", binding.btnDownloadEnTr) }
        binding.btnDownloadDeTr.setOnClickListener { downloadPair("de", "tr", binding.btnDownloadDeTr) }
        binding.btnDownloadSelectedPair.setOnClickListener {
            downloadPair(store.srcLang, store.tgtLang, binding.btnDownloadSelectedPair)
        }

        binding.btnTestTranslate.setOnClickListener {
            val sample = binding.etTestInput.text?.toString()?.trim().orEmpty()
            if (sample.isEmpty()) {
                Toast.makeText(this, "Bir kelime veya cümle yaz", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            val intent = Intent(this, ProcessTextActivity::class.java).apply {
                action = Intent.ACTION_PROCESS_TEXT
                type = "text/plain"
                putExtra(Intent.EXTRA_PROCESS_TEXT, sample)
                putExtra(Intent.EXTRA_PROCESS_TEXT_READONLY, true)
            }
            startActivity(intent)
        }

        refreshModelStatuses()
        updateSelectedPairDownloadButton()
    }

    override fun onResume() {
        super.onResume()
        syncSpinnersFromStore()
        syncDefModeFromStore()
        refreshModelStatuses()
        updateSelectedPairDownloadButton()
    }

    private fun setupLanguageSpinners() {
        val srcLabels = TranslationEngine.SUPPORTED_LANGS.map { it.second }
        val tgtLabels = TranslationEngine.TARGET_LANGS.map { it.second }

        val srcAdapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, srcLabels).apply {
            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }
        val tgtAdapter = ArrayAdapter(this, android.R.layout.simple_spinner_item, tgtLabels).apply {
            setDropDownViewResource(android.R.layout.simple_spinner_dropdown_item)
        }

        binding.spinnerSrcLang.adapter = srcAdapter
        binding.spinnerTgtLang.adapter = tgtAdapter
        syncSpinnersFromStore()

        binding.spinnerSrcLang.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (suppressSpinnerEvents) return
                val code = TranslationEngine.SUPPORTED_LANGS[position].first
                store.srcLang = code
                if (code != "auto" && code == store.tgtLang) {
                    val newTgt = if (code != "tr") "tr" else store.lastForeignLang.takeIf { it != "tr" } ?: "en"
                    store.tgtLang = newTgt
                    syncSpinnersFromStore()
                }
                if (code !in setOf("auto", "tr")) {
                    store.lastForeignLang = code
                }
                updateSelectedPairDownloadButton()
            }

            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }

        binding.spinnerTgtLang.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                if (suppressSpinnerEvents) return
                val code = TranslationEngine.TARGET_LANGS[position].first
                store.tgtLang = code
                if (code != "tr") {
                    store.lastForeignLang = code
                }
                if (store.srcLang != "auto" && store.srcLang == code) {
                    store.srcLang = "auto"
                    syncSpinnersFromStore()
                }
                updateSelectedPairDownloadButton()
            }

            override fun onNothingSelected(parent: AdapterView<*>?) {}
        }
    }

    private fun syncSpinnersFromStore() {
        suppressSpinnerEvents = true
        val srcIdx = TranslationEngine.SUPPORTED_LANGS.indexOfFirst { it.first == store.srcLang }.coerceAtLeast(0)
        val tgtIdx = TranslationEngine.TARGET_LANGS.indexOfFirst { it.first == store.tgtLang }.coerceAtLeast(0)
        binding.spinnerSrcLang.setSelection(srcIdx)
        binding.spinnerTgtLang.setSelection(tgtIdx)
        suppressSpinnerEvents = false
    }

    private fun swapLanguages() {
        if (store.srcLang != "auto") {
            val tmp = store.srcLang
            store.srcLang = store.tgtLang
            store.tgtLang = tmp
        } else {
            val oldTgt = store.tgtLang
            var newTgt = store.lastForeignLang
            if (newTgt == oldTgt) {
                newTgt = if (oldTgt == "tr") "en" else "tr"
            }
            store.srcLang = oldTgt
            store.tgtLang = newTgt
        }
        if (store.tgtLang != "tr") {
            store.lastForeignLang = store.tgtLang
        }
        syncSpinnersFromStore()
        updateSelectedPairDownloadButton()
    }

    private fun setupDefinitionMode() {
        syncDefModeFromStore()
        binding.rgDefMode.setOnCheckedChangeListener { _, checkedId ->
            store.defMode = when (checkedId) {
                R.id.rbDefAlways -> "always"
                R.id.rbDefManual -> "manual"
                else -> "similar"
            }
        }
    }

    private fun syncDefModeFromStore() {
        val targetId = when (store.defMode) {
            "always" -> R.id.rbDefAlways
            "manual" -> R.id.rbDefManual
            else -> R.id.rbDefSimilar
        }
        if (binding.rgDefMode.checkedRadioButtonId != targetId) {
            binding.rgDefMode.check(targetId)
        }
    }

    private fun updateSelectedPairDownloadButton() {
        val s = store.srcLang
        val t = store.tgtLang
        val isStandardEnTr = (s == "auto" && t == "tr") || (setOf(s, t) == setOf("en", "tr"))
        val isStandardDeTr = setOf(s, t) == setOf("de", "tr")
        if (isStandardEnTr || isStandardDeTr) {
            binding.btnDownloadSelectedPair.visibility = View.GONE
        } else {
            val sLabel = TranslationEngine.langNames[s] ?: s.uppercase()
            val tLabel = TranslationEngine.langNames[t] ?: t.uppercase()
            binding.btnDownloadSelectedPair.text = "Seçili Çifti İndir ($sLabel ↔ $tLabel)"
            binding.btnDownloadSelectedPair.visibility = View.VISIBLE
        }
    }

    private fun refreshModelStatuses() {
        scope.launch {
            val trOk = TranslationEngine.isOfflineLangDownloaded("tr")
            val enOk = TranslationEngine.isOfflineLangDownloaded("en")
            val deOk = TranslationEngine.isOfflineLangDownloaded("de")

            if (trOk && enOk) {
                binding.tvStatusEnTr.text = "İngilizce ↔ Türkçe: Hazır ✓"
                binding.btnDownloadEnTr.text = "EN ↔ TR Güncelle / Kontrol Et"
            } else {
                binding.tvStatusEnTr.text = "İngilizce ↔ Türkçe: İndirilmedi"
                binding.btnDownloadEnTr.text = "EN ↔ TR Paketini İndir (~60 MB)"
            }

            if (trOk && deOk) {
                binding.tvStatusDeTr.text = "Almanca ↔ Türkçe: Hazır ✓"
                binding.btnDownloadDeTr.text = "DE ↔ TR Güncelle / Kontrol Et"
            } else {
                binding.tvStatusDeTr.text = "Almanca ↔ Türkçe: İndirilmedi"
                binding.btnDownloadDeTr.text = "DE ↔ TR Paketini İndir (~30-60 MB)"
            }
        }
    }

    private fun downloadPair(srcCode: String, tgtCode: String, btn: View) {
        btn.isEnabled = false
        Toast.makeText(this, "Çevrimdışı dil paketi indiriliyor...", Toast.LENGTH_SHORT).show()
        scope.launch {
            TranslationEngine.downloadOfflinePair(srcCode, tgtCode) { _, msg ->
                runOnUiThread {
                    btn.isEnabled = true
                    Toast.makeText(this@MainActivity, msg, Toast.LENGTH_LONG).show()
                    refreshModelStatuses()
                }
            }
        }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
