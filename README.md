# Anlık Çeviri (Windows & Android)

Google Çeviri sayfasını veya ayrı bir uygulamayı açmadan, doğrudan **seçili metin üzerinde yüzen küçük bir kartta** anlık çeviri, sözlük tanımı ve sesli telaffuz sunan hafif çeviri aracı.

> **Sadece indirip kurmak istiyorsan:** Sağdaki **Releases** bölümünden **`Anlık Çeviri v2.0.apk`** (Android) dosyasını doğrudan indirip yükleyebilirsin.

---

## Özellikler

### 📱 Android (`android/` — v2.0)
- **Kopyala / Paylaş menüsünde doğrudan çıkar (`ACTION_PROCESS_TEXT`):** Chrome, PDF okuyucu, Notlar, Telegram vb. uygulamalarda metni seçtiğinde **"Anlık Çeviri"** seçeneği belirir (Circle to Search'ten bağımsız).
- **Çoklu dil + tersine çevirme (`⇄`):** Otomatik, Türkçe, İngilizce, Almanca, Fransızca, İspanyolca, İtalyanca, Rusça, Japonca, Arapça.
- **Hem çevrimiçi hem çevrimdışı:**
  - Çevrimiçi modda zengin çeviri, alternatif anlamlar ve Türkçe sözlük/Vikipedi tanımı.
  - Çevrimdışı modda **Google ML Kit** (`EN ↔ TR`, `DE ↔ TR` ve seçtiğin diğer çiftler) + dil çifti bazlı önbellek + gömülü teknik terimler sözlüğü.
- **Esnek sözlük tanımı modu (3 seçenek):**
  - *Yakın/benzer terimlerde otomatik* (`algorithm` / `algoritma`, `cache` / `cache` vb.)
  - *Her kısa kelimede otomatik göster*
  - *Sadece `📖 Tanım` düğmesine basınca*
- **Sesli telaffuz (`🔊`):** Android yerleşik `TextToSpeech` ile kaynak metni ve çeviriyi kendi dilinde okur.
- **Değiştir:** Düzenlenebilir metin kutularında tek dokunuşla seçili metni çeviriyle değiştirir.

### 🖥️ Windows PC (`pc/`)
- **Tek tıkla çeviri (`WH_MOUSE_LL`):** Metni sol tıkla seçip **mouse tekerleğine (Orta Tık)** tek bir kez bas (veya `F9`, `Alt+W`, mouse ileri yan tuşu). Tarayıcıdaki otomatik kaydırma simgesini açmadan anında çevirir.
- **Ekrandan OCR alan seçimi:** `F8`, `Alt+Q`, `Ctrl + Orta Tık` veya mouse geri yan tuşuyla ekrandaki herhangi bir yazıyı (oyun, resim, PDF) kutu içine alıp Windows'un yerleşik OCR motoruyla okur ve çevirir.
- **Çoklu dil + tersine çevirme (`⇄`)** ve `config.json` ile kalıcı ayarlar.
- **Esnek sözlük tanımı modu** (`Benzer` / `Her Kelime` / `Manuel`) ve **`📖 Tanım`** düğmesi.
- **Sesli telaffuz (`🔊`):** Google TTS + Windows `winmm` (çevrimdışı yedek: Windows SAPI).

---

## Kurulum

### Android (APK)
1. **Releases → v2.0** bölümünden `Anlık Çeviri v2.0.apk` dosyasını indir.
2. Cihazda açıp yükle (gerekirse *"Bu kaynaktan izin ver"* seçeneğini aç).
3. Uygulamayı bir kez açıp **EN ↔ TR** / **DE ↔ TR** çevrimdışı paketlerini indirebilirsin.

### Windows PC
Gereksinim: **Python 3.10+** (Windows 10/11).
```powershell
pip install -r pc/requirements.txt
```
Ardından `pc/Baslat_Sessiz.vbs` (veya `pc/Baslat.bat`) dosyasına çift tıkla.

---

## Gizlilik Notu
Bu proje hiçbir **API anahtarı, hesap, sunucu veya telemetri** içermez. Çevrimiçi çeviri ve tanım istekleri doğrudan cihazından herkese açık uç noktalara gider; çevrimdışı modda tüm işlem cihaz üzerinde gerçekleşir.

## Lisans
[MIT](LICENSE)
