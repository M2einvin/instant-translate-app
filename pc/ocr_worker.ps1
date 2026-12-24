[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Runtime.WindowsRuntime

$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapPixelFormat, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and
    $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

function Get-OcrEngine {
    $langs = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    $preferred = @('en-US', 'en-GB', 'en', 'tr-TR', 'tr')
    foreach ($tag in $preferred) {
        foreach ($l in $langs) {
            if ($l.LanguageTag -like "$tag*") {
                $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($l)
                if ($eng) { return $eng }
            }
        }
    }
    $eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($eng) { return $eng }
    if ($langs.Count -gt 0) {
        return [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($langs[0])
    }
    return $null
}

$engine = Get-OcrEngine
if (-not $engine) {
    @{ ok = $false; error = "Windows OCR dil paketi bulunamadi." } | ConvertTo-Json -Compress
    exit 1
}

$readyMsg = @{
    ok = $true
    ready = $true
    lang = $engine.RecognizerLanguage.LanguageTag
} | ConvertTo-Json -Compress
[Console]::Out.WriteLine($readyMsg)
[Console]::Out.Flush()

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $imgPath = $line.Trim()
    if ($imgPath -eq "") { continue }
    if ($imgPath -eq "__EXIT__") { break }

    try {
        if (-not (Test-Path -LiteralPath $imgPath)) {
            @{ ok = $false; error = "Goruntu dosyasi bulunamadi." } | ConvertTo-Json -Compress | ForEach-Object { [Console]::Out.WriteLine($_); [Console]::Out.Flush() }
            continue
        }

        $fs = [System.IO.File]::OpenRead($imgPath)
        $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
        try {
            $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $result = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

            $lines = @()
            foreach ($ocrLine in $result.Lines) {
                $t = $ocrLine.Text.Trim()
                if ($t.Length -gt 0) {
                    $lines += $t
                }
            }
            $joined = ($lines -join " ").Trim()
            if (-not $joined -and $result.Text) {
                $joined = $result.Text.Trim()
            }

            $resp = @{
                ok = $true
                text = $joined
                lang = $engine.RecognizerLanguage.LanguageTag
            } | ConvertTo-Json -Compress
            [Console]::Out.WriteLine($resp)
            [Console]::Out.Flush()
        } finally {
            if ($stream) { $stream.Dispose() }
            if ($fs) { $fs.Dispose() }
        }
    } catch {
        $err = @{
            ok = $false
            error = $_.Exception.Message
        } | ConvertTo-Json -Compress
        [Console]::Out.WriteLine($err)
        [Console]::Out.Flush()
    }
}
