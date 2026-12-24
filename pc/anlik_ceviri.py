# -*- coding: utf-8 -*-
"""
Anlik Ceviri - Windows icin secili metin cevirisi + OCR + sozluk tanimi araci.
Google Ceviri sitesini acmadan dogrudan imlecin yaninda kucuk balonda ceviriyi ve
gerektiginde sozluk tanimini gosterir.
Ekstra pip paketi gerektirmez (Python stdlib + requests + Windows yerlesik OCR).
"""

import ctypes
from ctypes import wintypes
import difflib
import json
import os
import queue
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

# ---------------------------------------------------------------------------
# DPI Farkindaligi (125% / 150% olcekleme ve coklu monitor icin)
# ---------------------------------------------------------------------------
def enable_dpi_awareness() -> None:
    try:
        # Per-Monitor V2
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


enable_dpi_awareness()

APP_DIR = Path(__file__).resolve().parent
OCR_WORKER_PS1 = APP_DIR / "ocr_worker.ps1"
CONFIG_PATH = APP_DIR / "config.json"

SUPPORTED_LANGS: List[Tuple[str, str]] = [
    ("auto", "Oto"),
    ("tr", "TR"),
    ("en", "EN"),
    ("de", "DE"),
    ("fr", "FR"),
    ("es", "ES"),
    ("it", "IT"),
    ("ru", "RU"),
    ("ja", "JA"),
    ("ar", "AR"),
]

TARGET_LANGS: List[Tuple[str, str]] = [item for item in SUPPORTED_LANGS if item[0] != "auto"]

DEF_MODES: List[Tuple[str, str]] = [
    ("similar", "Tanım: Benzer"),
    ("always", "Tanım: Her Kelime"),
    ("manual", "Tanım: Manuel"),
]

DEFAULT_CONFIG: Dict[str, object] = {
    "src_lang": "auto",
    "tgt_lang": "tr",
    "last_foreign_lang": "en",
    "middle_click_enabled": True,
    "side_buttons_enabled": True,
    "def_mode": "similar",
}


def load_config() -> Dict[str, object]:
    cfg = dict(DEFAULT_CONFIG)
    try:
        if CONFIG_PATH.exists():
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key, default_val in DEFAULT_CONFIG.items():
                    if key in raw and isinstance(raw[key], type(default_val)):
                        cfg[key] = raw[key]
    except Exception:
        pass
    valid_src = {code for code, _ in SUPPORTED_LANGS}
    valid_tgt = {code for code, _ in TARGET_LANGS}
    valid_def = {code for code, _ in DEF_MODES}
    if cfg["src_lang"] not in valid_src:
        cfg["src_lang"] = "auto"
    if cfg["tgt_lang"] not in valid_tgt:
        cfg["tgt_lang"] = "tr"
    if cfg["last_foreign_lang"] not in valid_tgt:
        cfg["last_foreign_lang"] = "en"
    if cfg["def_mode"] not in valid_def:
        cfg["def_mode"] = "similar"
    return cfg


def save_config(cfg: Dict[str, object]) -> None:
    try:
        CONFIG_PATH.write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass

# Win32 Sabitleri
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

VK_F8 = 0x77
VK_F9 = 0x78
VK_Q = 0x51
VK_W = 0x57
VK_C = 0x43
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_MBUTTON = 0x04
VK_XBUTTON1 = 0x05  # Mouse yan tus (geri -> OCR)
VK_XBUTTON2 = 0x06  # Mouse yan tus (ileri -> Secili metin)

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_XBUTTONDOWN = 0x020B
XBUTTON1_HIWORD = 0x0001
XBUTTON2_HIWORD = 0x0002

HOTKEY_SNIP_F8 = 1
HOTKEY_SNIP_ALTQ = 2
HOTKEY_SEL_ALTW = 3
HOTKEY_SEL_F9 = 4

LANG_NAMES = {
    "auto": "Oto",
    "en": "İngilizce",
    "tr": "Türkçe",
    "de": "Almanca",
    "fr": "Fransızca",
    "es": "İspanyolca",
    "it": "İtalyanca",
    "pt": "Portekizce",
    "ru": "Rusça",
    "ja": "Japonca",
    "ko": "Korece",
    "zh-cn": "Çince",
    "zh-tw": "Çince",
    "ar": "Arapça",
    "nl": "Felemenkçe",
    "pl": "Lehçe",
    "sv": "İsveççe",
    "uk": "Ukraynaca",
    "el": "Yunanca",
}

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
winmm = ctypes.windll.winmm

winmm.mciSendStringW.argtypes = (
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.UINT,
    wintypes.HANDLE,
)
winmm.mciSendStringW.restype = wintypes.DWORD


class SpeechPlayer:
    """Ekstra pip paketi olmadan sesli telaffuz oynatici:
    1) Google Translate TTS (MP3) + Win32 winmm mciSendStringW
    2) Cevrimdisi / hata yedegi: PowerShell System.Speech SAPI
    """

    _ALIAS = "anlik_tts"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._play_id = 0
        self._current_tmp: Optional[str] = None

    def stop(self) -> None:
        with self._lock:
            self._play_id += 1
            self._cleanup_locked()

    def _cleanup_locked(self) -> None:
        try:
            winmm.mciSendStringW(f"close {self._ALIAS}", None, 0, None)
        except Exception:
            pass
        if self._current_tmp:
            try:
                os.remove(self._current_tmp)
            except OSError:
                pass
            self._current_tmp = None

    def speak(
        self,
        text: str,
        lang_code: str,
        on_done: Optional[Callable[[bool], None]] = None,
    ) -> None:
        snippet = " ".join(text.split()).strip()
        if not snippet:
            if on_done:
                on_done(False)
            return

        if len(snippet) > 180:
            cut = snippet[:180].rsplit(" ", 1)[0]
            snippet = cut or snippet[:180]

        tts_lang = (lang_code or "").strip().lower()
        if not tts_lang or tts_lang == "auto":
            tts_lang = "en"

        with self._lock:
            self._play_id += 1
            my_id = self._play_id
            self._cleanup_locked()

        def worker() -> None:
            ok = False
            tmp_path: Optional[str] = None
            try:
                # 1) Google Translate TTS MP3
                resp = requests.get(
                    "https://translate.google.com/translate_tts",
                    params={
                        "ie": "UTF-8",
                        "client": "tw-ob",
                        "tl": tts_lang,
                        "q": snippet,
                    },
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=5,
                )
                if resp.status_code == 200 and resp.content and len(resp.content) > 200:
                    with self._lock:
                        if my_id != self._play_id:
                            return
                    fd, path = tempfile.mkstemp(suffix=".mp3", prefix="anlik_tts_")
                    os.close(fd)
                    tmp_path = path
                    with open(path, "wb") as f:
                        f.write(resp.content)

                    with self._lock:
                        if my_id != self._play_id:
                            return
                        self._current_tmp = path
                        err_open = winmm.mciSendStringW(
                            f'open "{path}" type mpegvideo alias {self._ALIAS}',
                            None,
                            0,
                            None,
                        )
                    if err_open == 0:
                        winmm.mciSendStringW(f"play {self._ALIAS} wait", None, 0, None)
                        ok = True
            except Exception:
                ok = False
            finally:
                with self._lock:
                    if my_id == self._play_id:
                        self._cleanup_locked()
                    elif tmp_path:
                        try:
                            os.remove(tmp_path)
                        except OSError:
                            pass

            # 2) Yedek: Windows SAPI (System.Speech)
            if not ok:
                with self._lock:
                    if my_id != self._play_id:
                        return
                try:
                    ps_text = snippet.replace("'", "''")
                    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    cmd = (
                        "Add-Type -AssemblyName System.Speech; "
                        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                        f"$s.Speak('{ps_text}')"
                    )
                    res = subprocess.run(
                        ["powershell.exe", "-NoProfile", "-Command", cmd],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=12,
                        creationflags=creation_flags,
                    )
                    ok = res.returncode == 0
                except Exception:
                    ok = False

            if on_done:
                on_done(ok)

        threading.Thread(target=worker, daemon=True).start()

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.SendInput.restype = wintypes.UINT
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD)
user32.SetWindowsHookExW.restype = wintypes.HANDLE
user32.UnhookWindowsHookEx.argtypes = (wintypes.HANDLE,)
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.PostThreadMessageW.restype = wintypes.BOOL


def _make_key_input(vk: int, keyup: bool = False) -> INPUT:
    flags = KEYEVENTF_KEYUP if keyup else 0
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return inp


def _send_inputs(items: List[INPUT]) -> int:
    if not items:
        return 0
    arr = (INPUT * len(items))(*items)
    return int(user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)))


def _release_modifier_keys_if_held(max_wait_s: float = 0.25) -> None:
    """Alt/Shift gibi kisayol modifier tuslarinin birakilmasini bekler;
    hala basili gorunuyorsa KEYEVENTF_KEYUP gondererek Ctrl+C'nin bozulmasini onler.
    """
    watched = (VK_MENU, VK_LMENU, VK_RMENU, VK_SHIFT, VK_LSHIFT, VK_RSHIFT)
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        if not any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in watched):
            return
        time.sleep(0.015)

    releases = []
    for vk in watched:
        if user32.GetAsyncKeyState(vk) & 0x8000:
            releases.append(_make_key_input(vk, keyup=True))
    if releases:
        _send_inputs(releases)
        time.sleep(0.015)


def _wait_middle_button_release(max_wait_s: float = 0.18) -> None:
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        if not (user32.GetAsyncKeyState(VK_MBUTTON) & 0x8000):
            return
        time.sleep(0.015)


def trigger_copy_and_wait_clipboard(max_wait_s: float = 0.28) -> bool:
    """Focus calinmadan aktif pencerede Ctrl+C gonderir ve pano degisene kadar bekler."""
    _wait_middle_button_release(0.06)
    _release_modifier_keys_if_held(0.25)
    seq_before = user32.GetClipboardSequenceNumber()

    _send_inputs([
        _make_key_input(VK_CONTROL, keyup=False),
        _make_key_input(VK_C, keyup=False),
        _make_key_input(VK_C, keyup=True),
        _make_key_input(VK_CONTROL, keyup=True),
    ])

    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        if user32.GetClipboardSequenceNumber() != seq_before:
            return True
        time.sleep(0.015)
    return False


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def get_virtual_screen_rect() -> Tuple[int, int, int, int]:
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return vx, vy, vw, vh


def get_cursor_pos() -> Tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def capture_region_bmp(x: int, y: int, width: int, height: int, out_path: str) -> bool:
    """Belirtilen ekran bolgesini GDI BitBlt ile hizlica BMP dosyasina kaydeder.
    Kucuk metinlerde Windows OCR dogrulugunu artirmak icin gerekirse 2x buyutme yapar.
    """
    if width <= 0 or height <= 0:
        return False

    # Kucuk secimler icin 2x buyutme (Windows OCR kucuk fontlari cok daha iyi okur)
    scale = 2 if height < 140 else 1
    dst_w = width * scale
    dst_h = height * scale

    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return False

    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, dst_w, dst_h)
    old_obj = gdi32.SelectObject(hdc_mem, hbmp)

    try:
        if scale == 1:
            gdi32.BitBlt(hdc_mem, 0, 0, dst_w, dst_h, hdc_screen, x, y, SRCCOPY | CAPTUREBLT)
        else:
            # HALFTONE = 4
            gdi32.SetStretchBltMode(hdc_mem, 4)
            gdi32.StretchBlt(
                hdc_mem, 0, 0, dst_w, dst_h,
                hdc_screen, x, y, width, height,
                SRCCOPY | CAPTUREBLT,
            )

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = dst_w
        bmi.bmiHeader.biHeight = dst_h  # Bottom-up standart BMP
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        image_size = dst_w * dst_h * 4
        bmi.bmiHeader.biSizeImage = image_size

        buf = ctypes.create_string_buffer(image_size)
        got = gdi32.GetDIBits(hdc_mem, hbmp, 0, dst_h, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if got == 0:
            return False

        # BMP Header yaz (14 byte BITMAPFILEHEADER + 40 byte BITMAPINFOHEADER + BGRA piksel)
        bf_off_bits = 14 + 40
        bf_size = bf_off_bits + image_size
        file_header = struct.pack("<2sIHHI", b"BM", bf_size, 0, 0, bf_off_bits)
        info_header = struct.pack(
            "<IIIHHIIIIII",
            40, dst_w, dst_h, 1, 32, 0, image_size, 0, 0, 0, 0
        )

        with open(out_path, "wb") as f:
            f.write(file_header)
            f.write(info_header)
            f.write(buf.raw)

        return True
    finally:
        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)


# ---------------------------------------------------------------------------
# Kalici Windows OCR Worker (ilk acilistan sonra ~40-80ms hiz)
# ---------------------------------------------------------------------------
class WindowsOcrWorker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self.lang_tag: str = ""
        self._start_worker()

    def _start_worker(self) -> None:
        if not OCR_WORKER_PS1.exists():
            return
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            self._proc = subprocess.Popen(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy", "Bypass",
                    "-File", str(OCR_WORKER_PS1),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creation_flags,
            )
            ready_line = self._proc.stdout.readline().strip()
            if ready_line:
                data = json.loads(ready_line)
                if data.get("ok"):
                    self.lang_tag = str(data.get("lang", ""))
        except Exception:
            self._proc = None

    def recognize(self, image_path: str) -> Tuple[bool, str]:
        with self._lock:
            if not self._proc or self._proc.poll() is not None:
                self._start_worker()
            if not self._proc or not self._proc.stdin or not self._proc.stdout:
                return False, "OCR servisi başlatılamadı."
            try:
                self._proc.stdin.write(image_path + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline().strip()
                if not line:
                    return False, "OCR boş yanıt döndü."
                data = json.loads(line)
                if data.get("ok"):
                    return True, str(data.get("text", "")).strip()
                return False, str(data.get("error", "OCR hatası"))
            except Exception as exc:
                self.close()
                return False, f"OCR bağlantı hatası: {exc}"

    def close(self) -> None:
        if self._proc:
            try:
                if self._proc.poll() is None and self._proc.stdin:
                    self._proc.stdin.write("__EXIT__\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None


# ---------------------------------------------------------------------------
# Benzer Terim Algilama, Zengin Ceviri ve Sozluk/Tanim Servisi
# ---------------------------------------------------------------------------
_TR_ASCII_MAP = str.maketrans({
    "ç": "c", "Ç": "c",
    "ğ": "g", "Ğ": "g",
    "ı": "i", "İ": "i", "I": "i",
    "ö": "o", "Ö": "o",
    "ş": "s", "Ş": "s",
    "ü": "u", "Ü": "u",
})

_POS_TR_MAP = {
    "noun": "isim",
    "verb": "fiil",
    "adjective": "sıfat",
    "adverb": "zarf",
    "pronoun": "zamir",
    "preposition": "edat",
    "conjunction": "bağlaç",
    "interjection": "ünlem",
    "abbreviation": "kısaltma",
}


def normalize_for_similarity(s: str) -> str:
    ascii_s = s.translate(_TR_ASCII_MAP).lower()
    ascii_s = re.sub(r"[^\w\s]", "", ascii_s)
    return " ".join(ascii_s.split())


def is_short_term(text: str) -> bool:
    """1-3 kelimelik ve <=40 karakterlik kisa terimleri belirler."""
    clean = " ".join(text.split()).strip()
    if not clean:
        return False
    return len(clean) <= 40 and 1 <= len(clean.split()) <= 3


def is_similar_term(source: str, translated: str) -> bool:
    """Kaynak ve ceviri kisa bir terimse (1-3 kelime, <=40 karakter) ve
    birbirine cok benziyorsa (tam cevrilmemisse) True dondurur.
    """
    src_clean = " ".join(source.split()).strip()
    tr_clean = " ".join(translated.split()).strip()
    if not src_clean or not tr_clean:
        return False
    if not is_short_term(src_clean):
        return False

    norm_src = normalize_for_similarity(src_clean)
    norm_tr = normalize_for_similarity(tr_clean)
    if not norm_src or not norm_tr:
        return False
    if norm_src == norm_tr:
        return True
    ratio = difflib.SequenceMatcher(None, norm_src, norm_tr).ratio()
    return ratio >= 0.62


def _translate_gtx_basic(text: str, sl: str = "auto", tl: str = "tr") -> str:
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return ""
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params=[
                ("client", "gtx"),
                ("sl", sl),
                ("tl", tl),
                ("dt", "t"),
                ("q", cleaned),
            ],
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                return "".join(
                    str(seg[0]) for seg in data[0] if isinstance(seg, list) and seg and seg[0]
                ).strip()
    except Exception:
        pass
    return ""


def translate_rich(
    text: str,
    src_lang: str = "auto",
    tgt_lang: str = "tr",
) -> Dict[str, object]:
    """Zengin ceviri sonucu dondurur:
    ok, translated, detected, target, alternatives (list[str]), gtx_defs (list[str])
    """
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return {
            "ok": False,
            "translated": "Çevrilecek okunabilir metin bulunamadı.",
            "detected": "",
            "target": tgt_lang,
            "alternatives": [],
            "gtx_defs": [],
        }

    sl = (src_lang or "auto").strip().lower()
    tl = (tgt_lang or "tr").strip().lower()

    # 1) Google Translate GTX (ucretsiz, anahtar gerektirmez, cok hizli)
    try:
        resp = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params=[
                ("client", "gtx"),
                ("sl", sl),
                ("tl", tl),
                ("dt", "t"),
                ("dt", "bd"),
                ("dt", "md"),
                ("q", cleaned),
            ],
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=6,
        )
        if resp.status_code == 200:
            data = resp.json()
            parts: List[str] = []
            if isinstance(data, list) and data and isinstance(data[0], list):
                for seg in data[0]:
                    if isinstance(seg, list) and seg and seg[0]:
                        parts.append(str(seg[0]))
            translated = "".join(parts).strip()
            detected = ""
            if isinstance(data, list) and len(data) >= 3 and isinstance(data[2], str):
                detected = data[2].lower()
            if not detected and sl != "auto":
                detected = sl

            # Alternatif anlamlar (data[1])
            alternatives: List[str] = []
            if isinstance(data, list) and len(data) >= 2 and isinstance(data[1], list):
                for entry in data[1][:3]:
                    if isinstance(entry, list) and len(entry) >= 2:
                        pos_raw = str(entry[0]).strip().lower()
                        pos_label = _POS_TR_MAP.get(pos_raw, pos_raw)
                        terms_raw = entry[1]
                        if isinstance(terms_raw, list):
                            terms = [str(t).strip() for t in terms_raw if str(t).strip()][:4]
                            if terms:
                                prefix = f"{pos_label}: " if pos_label else ""
                                alternatives.append(prefix + ", ".join(terms))

            # Sozluk tanimlari (data[12])
            gtx_defs: List[str] = []
            if isinstance(data, list) and len(data) >= 13 and isinstance(data[12], list):
                for entry in data[12]:
                    if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], list):
                        pos_raw = str(entry[0]).strip().lower()
                        pos_label = _POS_TR_MAP.get(pos_raw, pos_raw)
                        for item in entry[1]:
                            if isinstance(item, list) and item and item[0]:
                                def_text = str(item[0]).strip()
                                if def_text:
                                    prefix = f"({pos_label}) " if pos_label else ""
                                    gtx_defs.append(prefix + def_text)
                                    if len(gtx_defs) >= 2:
                                        break
                    if len(gtx_defs) >= 2:
                        break

            if translated:
                return {
                    "ok": True,
                    "translated": translated,
                    "detected": detected,
                    "target": tl,
                    "alternatives": alternatives,
                    "gtx_defs": gtx_defs,
                }
    except Exception:
        pass

    # 2) Yedek: MyMemory API
    try:
        sl_mm = "en" if sl == "auto" else sl
        resp = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": cleaned, "langpair": f"{sl_mm}|{tl}"},
            timeout=6,
        )
        if resp.status_code == 200:
            data = resp.json()
            translated = str(data.get("responseData", {}).get("translatedText", "")).strip()
            if translated:
                return {
                    "ok": True,
                    "translated": translated,
                    "detected": sl_mm,
                    "target": tl,
                    "alternatives": [],
                    "gtx_defs": [],
                }
    except Exception:
        pass

    return {
        "ok": False,
        "translated": "Çeviri servisine ulaşılamadı. İnternet bağlantını kontrol et.",
        "detected": "",
        "target": tl,
        "alternatives": [],
        "gtx_defs": [],
    }


def translate_to_turkish(text: str) -> Tuple[bool, str, str]:
    """Dondurur: (basarili, ceviri_metni, algilanan_dil_kodu)"""
    res = translate_rich(text, src_lang="auto", tgt_lang="tr")
    return bool(res["ok"]), str(res["translated"]), str(res["detected"])


def _first_sentences(text: str, max_sentences: int = 2, max_chars: int = 260) -> str:
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return ""
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    chosen = " ".join(parts[:max_sentences]).strip()
    if len(chosen) > max_chars:
        cut = chosen[:max_chars].rsplit(" ", 1)[0].rstrip(",;:")
        chosen = (cut or chosen[:max_chars]) + "…"
    return chosen


def _fetch_wiki_summary(term: str, lang: str = "tr") -> str:
    candidate = " ".join(term.split()).strip(" .,;:!?\"'()[]{}")
    if not candidate or len(candidate) > 60:
        return ""
    url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{quote(candidate, safe='')}"
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": "AnlikCeviri/1.0 (desktop helper)"},
            timeout=4,
        )
        if resp.status_code != 200:
            return ""
        data = resp.json()
        if data.get("type") == "disambiguation":
            return ""
        extract = str(data.get("extract", "")).strip()
        if not extract:
            return ""
        return _first_sentences(extract, max_sentences=2, max_chars=260)
    except Exception:
        return ""


def _fetch_free_dictionary(term: str) -> str:
    candidate = " ".join(term.split()).strip(" .,;:!?\"'()[]{}").lower()
    if not candidate or len(candidate.split()) > 2:
        return ""
    url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{quote(candidate, safe='')}"
    try:
        resp = requests.get(url, headers={"User-Agent": "AnlikCeviri/1.0"}, timeout=4)
        if resp.status_code != 200:
            return ""
        data = resp.json()
        if not isinstance(data, list) or not data:
            return ""
        entry = data[0]
        phonetic = str(entry.get("phonetic", "")).strip()
        meanings = entry.get("meanings", [])
        lines: List[str] = []
        for meaning in meanings:
            pos_raw = str(meaning.get("partOfSpeech", "")).strip().lower()
            pos_label = _POS_TR_MAP.get(pos_raw, pos_raw)
            defs = meaning.get("definitions", [])
            for d in defs:
                en_def = str(d.get("definition", "")).strip()
                if en_def:
                    tr_def = _translate_gtx_basic(en_def, sl="en", tl="tr") or en_def
                    prefix = f"({pos_label}) " if pos_label else ""
                    lines.append(prefix + tr_def)
                    if len(lines) >= 2:
                        break
            if len(lines) >= 2:
                break
        if not lines:
            return ""
        header = f"Telaffuz: {phonetic}\n" if phonetic else ""
        return header + "\n".join(lines)
    except Exception:
        return ""


def fetch_term_definition(
    term: str,
    translated: str,
    src_lang: str,
    tgt_lang: str = "tr",
    gtx_defs: Optional[List[str]] = None,
) -> Tuple[bool, str]:
    """Her dil ciftinde anlasilir Turkce tanimi getirir:
    1) Turkce Vikipedi REST ozeti (once Turkce taraftaki terim, sonra digeri)
    2) Free Dictionary API (en kullaniliyorsa ve Ingilizce taraf 1-2 kelime ise, Turkceye cevrilmis)
    3) GTX dt=md sozluk tanimlari (Turkceye cevrilmis)
    4) Yabanci dil Vikipedi REST ozeti (de/src_lang/en, Turkceye cevrilmis)
    """
    gtx_defs = gtx_defs or []
    sl = (src_lang or "").strip().lower()
    tl = (tgt_lang or "tr").strip().lower()

    # 1) Turkce Vikipedi ozeti
    if sl.startswith("tr"):
        tr_order = (term, translated)
    else:
        tr_order = (translated, term)

    seen_wiki = set()
    for candidate in tr_order:
        key = candidate.strip().lower()
        if not key or key in seen_wiki:
            continue
        seen_wiki.add(key)
        summary = _fetch_wiki_summary(candidate, lang="tr")
        if summary:
            return True, summary

    # 2) Free Dictionary API (Ingilizce taraf icin)
    en_candidate = ""
    if tl.startswith("en") and len(translated.split()) <= 2:
        en_candidate = translated
    elif (not sl or sl.startswith("en")) and len(term.split()) <= 2:
        en_candidate = term
    if en_candidate:
        dict_text = _fetch_free_dictionary(en_candidate)
        if dict_text:
            return True, dict_text

    # 3) GTX dt=md tanimlari
    if gtx_defs:
        tr_lines: List[str] = []
        for raw in gtx_defs[:2]:
            tr_line = _translate_gtx_basic(raw, sl=sl or "auto", tl="tr") or raw
            if tr_line:
                tr_lines.append(tr_line)
        if tr_lines:
            return True, "\n".join(tr_lines)

    # 4) Yabanci dil Vikipedi ozeti (Almanca, kaynak dil veya Ingilizce)
    foreign_attempts: List[Tuple[str, str]] = []
    if sl.startswith("de"):
        foreign_attempts.append((term, "de"))
    elif tl.startswith("de"):
        foreign_attempts.append((translated, "de"))
    if sl and sl not in ("auto", "tr", "de", "en"):
        foreign_attempts.append((term, sl.split("-")[0]))
    elif tl and tl not in ("tr", "de", "en"):
        foreign_attempts.append((translated, tl.split("-")[0]))
    foreign_attempts.append((translated if tl.startswith("en") else term, "en"))

    seen_foreign = set()
    for cand, wiki_lang in foreign_attempts:
        key = (wiki_lang, cand.strip().lower())
        if not key[1] or key in seen_foreign:
            continue
        seen_foreign.add(key)
        f_summary = _fetch_wiki_summary(cand, lang=wiki_lang)
        if f_summary:
            tr_summary = _translate_gtx_basic(f_summary, sl=wiki_lang, tl="tr") or f_summary
            return True, tr_summary

    return False, "Bu ifade için sözlük tanımı bulunamadı."


# ---------------------------------------------------------------------------
# Ana Uygulama (Mini Kontrol Cubugu + Ekran Secici + Ceviri Balonu)
# ---------------------------------------------------------------------------
class InstantTranslateApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("Anlık Çeviri")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.94)
        self.root.configure(bg="#0f172a")

        self.events: "queue.Queue[tuple]" = queue.Queue()
        self.running = True
        self.snipping = False
        self._selection_busy = False

        self.cfg = load_config()
        self.src_lang = str(self.cfg["src_lang"])
        self.tgt_lang = str(self.cfg["tgt_lang"])
        self.last_foreign_lang = str(self.cfg["last_foreign_lang"])
        self.def_mode = str(self.cfg["def_mode"])
        self.middle_click_enabled = tk.BooleanVar(value=bool(self.cfg["middle_click_enabled"]))
        self.side_buttons_enabled = tk.BooleanVar(value=bool(self.cfg["side_buttons_enabled"]))

        # WH_MOUSE_LL callback icinde Tk nesnelerine dokunmamak icin thread-safe bayrak/konum onbellegi
        self._middle_click_flag: bool = bool(self.cfg["middle_click_enabled"])
        self._side_buttons_flag: bool = bool(self.cfg["side_buttons_enabled"])
        self._own_rects: List[Tuple[int, int, int, int]] = []
        self._mouse_thread_id: int = 0
        self._mouse_hook_cb = None

        self.ocr = WindowsOcrWorker()
        self.speech = SpeechPlayer()
        self.popup: Optional[tk.Toplevel] = None
        self.overlay: Optional[tk.Toplevel] = None
        self._drag_x = 0
        self._drag_y = 0

        self._build_mini_bar()
        self._position_mini_bar()
        self._refresh_own_rects()

        # Global kisayollar ve mouse dinleyici
        self._hotkey_thread = threading.Thread(target=self._run_hotkey_loop, daemon=True)
        self._hotkey_thread.start()

        self._mouse_thread = threading.Thread(target=self._run_mouse_hook_loop, daemon=True)
        self._mouse_thread.start()

        self.root.after(40, self._process_events)
        self.root.protocol("WM_DELETE_WINDOW", self.quit_app)

    def _persist_config(self) -> None:
        self._middle_click_flag = bool(self.middle_click_enabled.get())
        self._side_buttons_flag = bool(self.side_buttons_enabled.get())
        self.cfg["src_lang"] = self.src_lang
        self.cfg["tgt_lang"] = self.tgt_lang
        self.cfg["last_foreign_lang"] = self.last_foreign_lang
        self.cfg["def_mode"] = self.def_mode
        self.cfg["middle_click_enabled"] = self._middle_click_flag
        self.cfg["side_buttons_enabled"] = self._side_buttons_flag
        save_config(self.cfg)

    @staticmethod
    def _lang_short_label(code: str, langs: List[Tuple[str, str]]) -> str:
        for c, lbl in langs:
            if c == code:
                return lbl
        return code.upper()

    @staticmethod
    def _def_mode_label(mode: str) -> str:
        for m, lbl in DEF_MODES:
            if m == mode:
                return lbl
        return "Tanım: Benzer"

    def _set_src_lang(self, code: str) -> None:
        self.src_lang = code
        if code != "auto" and code == self.tgt_lang:
            self.tgt_lang = "tr" if code != "tr" else self.last_foreign_lang
            if self.tgt_lang == code:
                self.tgt_lang = "en"
            self._tgt_btn.config(text=f"{self._lang_short_label(self.tgt_lang, TARGET_LANGS)} ▾")
        if code not in ("auto", "tr"):
            self.last_foreign_lang = code
        self._src_btn.config(text=f"{self._lang_short_label(self.src_lang, SUPPORTED_LANGS)} ▾")
        self._persist_config()

    def _set_tgt_lang(self, code: str) -> None:
        self.tgt_lang = code
        if code != "tr":
            self.last_foreign_lang = code
        if self.src_lang != "auto" and self.src_lang == code:
            self.src_lang = "auto"
            self._src_btn.config(text=f"{self._lang_short_label(self.src_lang, SUPPORTED_LANGS)} ▾")
        self._tgt_btn.config(text=f"{self._lang_short_label(self.tgt_lang, TARGET_LANGS)} ▾")
        self._persist_config()

    def _swap_languages(self) -> None:
        if self.src_lang != "auto":
            self.src_lang, self.tgt_lang = self.tgt_lang, self.src_lang
        else:
            old_tgt = self.tgt_lang
            new_tgt = self.last_foreign_lang
            if new_tgt == old_tgt:
                new_tgt = "en" if old_tgt == "tr" else "tr"
            self.src_lang = old_tgt
            self.tgt_lang = new_tgt
        if self.tgt_lang != "tr":
            self.last_foreign_lang = self.tgt_lang
        self._src_btn.config(text=f"{self._lang_short_label(self.src_lang, SUPPORTED_LANGS)} ▾")
        self._tgt_btn.config(text=f"{self._lang_short_label(self.tgt_lang, TARGET_LANGS)} ▾")
        self._persist_config()

    def _set_def_mode(self, mode: str) -> None:
        self.def_mode = mode
        self._def_mode_btn.config(text=f"{self._def_mode_label(mode)} ▾")
        self._persist_config()

    def _build_mini_bar(self) -> None:
        outer = tk.Frame(
            self.root,
            bg="#0f172a",
            highlightbackground="#38bdf8",
            highlightthickness=1,
            padx=8,
            pady=5,
        )
        outer.pack(fill="both", expand=True)

        # Surukleme tutamaci
        grip = tk.Label(
            outer,
            text="⋮⋮",
            fg="#64748b",
            bg="#0f172a",
            font=("Segoe UI", 10, "bold"),
            cursor="fleur",
            padx=2,
        )
        grip.pack(side="left")
        grip.bind("<ButtonPress-1>", self._start_drag)
        grip.bind("<B1-Motion>", self._on_drag)

        # Kaynak dil secici
        src_btn = tk.Menubutton(
            outer,
            text=f"{self._lang_short_label(self.src_lang, SUPPORTED_LANGS)} ▾",
            bg="#1e293b",
            fg="#e2e8f0",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=3,
            cursor="hand2",
            highlightthickness=0,
        )
        src_menu = tk.Menu(
            src_btn,
            tearoff=0,
            bg="#1e293b",
            fg="#f8fafc",
            activebackground="#0284c7",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        )
        for code, short_lbl in SUPPORTED_LANGS:
            full_name = LANG_NAMES.get(code, short_lbl)
            src_menu.add_command(
                label=f"{full_name} ({short_lbl})",
                command=lambda c=code: self._set_src_lang(c),
            )
        src_btn.config(menu=src_menu)
        src_btn.pack(side="left", padx=(4, 2))
        self._src_btn = src_btn

        # Tersine cevir dugmesi
        swap_btn = tk.Button(
            outer,
            text="⇄",
            command=self._swap_languages,
            bg="#0f172a",
            fg="#38bdf8",
            activebackground="#1e293b",
            activeforeground="#7dd3fc",
            relief="flat",
            bd=0,
            font=("Segoe UI", 10, "bold"),
            padx=4,
            pady=0,
            cursor="hand2",
        )
        swap_btn.pack(side="left")

        # Hedef dil secici
        tgt_btn = tk.Menubutton(
            outer,
            text=f"{self._lang_short_label(self.tgt_lang, TARGET_LANGS)} ▾",
            bg="#1e293b",
            fg="#38bdf8",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            pady=3,
            cursor="hand2",
            highlightthickness=0,
        )
        tgt_menu = tk.Menu(
            tgt_btn,
            tearoff=0,
            bg="#1e293b",
            fg="#f8fafc",
            activebackground="#0284c7",
            activeforeground="#ffffff",
            font=("Segoe UI", 9),
        )
        for code, short_lbl in TARGET_LANGS:
            full_name = LANG_NAMES.get(code, short_lbl)
            tgt_menu.add_command(
                label=f"{full_name} ({short_lbl})",
                command=lambda c=code: self._set_tgt_lang(c),
            )
        tgt_btn.config(menu=tgt_menu)
        tgt_btn.pack(side="left", padx=(2, 6))
        self._tgt_btn = tgt_btn

        sel_btn = tk.Button(
            outer,
            text="Seçili",
            command=self.translate_selected_text,
            bg="#0284c7",
            fg="#ffffff",
            activebackground="#0369a1",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            padx=9,
            pady=3,
            cursor="hand2",
        )
        sel_btn.pack(side="left", padx=(0, 4))

        snip_btn = tk.Button(
            outer,
            text="⬚ OCR (F8)",
            command=self.start_snip,
            bg="#1e293b",
            fg="#e2e8f0",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9),
            padx=8,
            pady=3,
            cursor="hand2",
        )
        snip_btn.pack(side="left", padx=(0, 4))

        close_btn = tk.Button(
            outer,
            text="×",
            command=self.quit_app,
            bg="#0f172a",
            fg="#94a3b8",
            activebackground="#ef4444",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 11, "bold"),
            padx=5,
            pady=0,
            cursor="hand2",
        )
        close_btn.pack(side="left")

        # Alt satir: orta tik ayari + tanim modu + OCR etiketi
        info_row = tk.Frame(self.root, bg="#0f172a", padx=8, pady=3)
        info_row.pack(fill="x")
        chk = tk.Checkbutton(
            info_row,
            text="Orta Tık: Seçili Çevir",
            variable=self.middle_click_enabled,
            command=self._persist_config,
            bg="#0f172a",
            fg="#94a3b8",
            selectcolor="#1e293b",
            activebackground="#0f172a",
            activeforeground="#e2e8f0",
            font=("Segoe UI", 8),
            bd=0,
            highlightthickness=0,
        )
        chk.pack(side="left")

        def_mode_btn = tk.Menubutton(
            info_row,
            text=f"{self._def_mode_label(self.def_mode)} ▾",
            bg="#1e293b",
            fg="#cbd5e1",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 7),
            padx=5,
            pady=1,
            cursor="hand2",
            highlightthickness=0,
        )
        def_menu = tk.Menu(
            def_mode_btn,
            tearoff=0,
            bg="#1e293b",
            fg="#f8fafc",
            activebackground="#0284c7",
            activeforeground="#ffffff",
            font=("Segoe UI", 8),
        )
        for mode_code, mode_lbl in DEF_MODES:
            def_menu.add_command(
                label=mode_lbl,
                command=lambda m=mode_code: self._set_def_mode(m),
            )
        def_mode_btn.config(menu=def_menu)
        def_mode_btn.pack(side="left", padx=(8, 4))
        self._def_mode_btn = def_mode_btn

        ocr_lbl = tk.Label(
            info_row,
            text=f"OCR:{self.ocr.lang_tag or '?'}",
            fg="#38bdf8",
            bg="#0f172a",
            font=("Segoe UI", 7),
        )
        ocr_lbl.pack(side="right", padx=(6, 0))

    def _position_mini_bar(self) -> None:
        self.root.update_idletasks()
        w = self.root.winfo_reqwidth()
        sw = self.root.winfo_screenwidth()
        x = max(20, sw - w - 24)
        y = 24
        self.root.geometry(f"+{x}+{y}")

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _on_drag(self, event: tk.Event) -> None:
        nx = event.x_root - self._drag_x
        ny = event.y_root - self._drag_y
        self.root.geometry(f"+{nx}+{ny}")

    def _run_hotkey_loop(self) -> None:
        user32.RegisterHotKey(None, HOTKEY_SNIP_F8, MOD_NOREPEAT, VK_F8)
        user32.RegisterHotKey(None, HOTKEY_SNIP_ALTQ, MOD_ALT | MOD_NOREPEAT, VK_Q)
        user32.RegisterHotKey(None, HOTKEY_SEL_ALTW, MOD_ALT | MOD_NOREPEAT, VK_W)
        user32.RegisterHotKey(None, HOTKEY_SEL_F9, MOD_NOREPEAT, VK_F9)

        msg = wintypes.MSG()
        try:
            while self.running:
                if user32.PeekMessageW(ctypes.byref(msg), None, WM_HOTKEY, WM_HOTKEY, 1):
                    if msg.wParam in (HOTKEY_SNIP_F8, HOTKEY_SNIP_ALTQ):
                        self.events.put(("snip",))
                    elif msg.wParam in (HOTKEY_SEL_ALTW, HOTKEY_SEL_F9):
                        self.events.put(("sel",))
                else:
                    time.sleep(0.03)
        finally:
            user32.UnregisterHotKey(None, HOTKEY_SNIP_F8)
            user32.UnregisterHotKey(None, HOTKEY_SNIP_ALTQ)
            user32.UnregisterHotKey(None, HOTKEY_SEL_ALTW)
            user32.UnregisterHotKey(None, HOTKEY_SEL_F9)

    @staticmethod
    def _is_cursor_over_window(win: Optional[tk.Misc], x: int, y: int) -> bool:
        if win is None:
            return False
        try:
            if not win.winfo_exists() or not win.winfo_viewable():
                return False
            wx = win.winfo_rootx()
            wy = win.winfo_rooty()
            ww = win.winfo_width()
            wh = win.winfo_height()
            return wx <= x <= wx + ww and wy <= y <= wy + wh
        except Exception:
            return False

    def _refresh_own_rects(self) -> None:
        rects: List[Tuple[int, int, int, int]] = []
        for win in (self.root, self.popup):
            if win is None:
                continue
            try:
                if win.winfo_exists() and win.winfo_viewable():
                    wx = win.winfo_rootx()
                    wy = win.winfo_rooty()
                    ww = win.winfo_width()
                    wh = win.winfo_height()
                    rects.append((wx, wy, wx + ww, wy + wh))
            except Exception:
                pass
        self._own_rects = rects

    def _point_in_own_rects(self, x: int, y: int) -> bool:
        for x1, y1, x2, y2 in self._own_rects:
            if x1 <= x <= x2 and y1 <= y <= y2:
                return True
        return False

    def _run_mouse_hook_loop(self) -> None:
        """WH_MOUSE_LL ile orta tiki 0 ms gecikmeyle tek tikta yakalar ve
        tarayicidaki otomatik kaydirma (auto-scroll) simgesinin acilmasini engeller.
        """
        self._mouse_thread_id = int(kernel32.GetCurrentThreadId())
        state = {"swallowed_mbtn": False, "hook": None}

        def hook_proc(n_code: int, w_param: int, l_param: int) -> int:
            if n_code >= 0 and not self.snipping:
                try:
                    info = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    cx, cy = info.pt.x, info.pt.y

                    if w_param == WM_MBUTTONDOWN:
                        ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                        if ctrl:
                            state["swallowed_mbtn"] = True
                            self.events.put(("snip",))
                            return 1
                        if self._middle_click_flag and not self._point_in_own_rects(cx, cy):
                            state["swallowed_mbtn"] = True
                            self.events.put(("sel_middle", cx, cy))
                            return 1
                    elif w_param == WM_MBUTTONUP:
                        if state["swallowed_mbtn"]:
                            state["swallowed_mbtn"] = False
                            return 1
                    elif w_param == WM_XBUTTONDOWN and self._side_buttons_flag:
                        xbtn = (info.mouseData >> 16) & 0xFFFF
                        if xbtn == XBUTTON1_HIWORD:
                            self.events.put(("snip",))
                        elif xbtn == XBUTTON2_HIWORD:
                            self.events.put(("sel",))
                except Exception:
                    pass
            return int(user32.CallNextHookEx(state["hook"], n_code, w_param, l_param))

        cb = HOOKPROC(hook_proc)
        self._mouse_hook_cb = cb  # GC korumasi
        hook_handle = user32.SetWindowsHookExW(WH_MOUSE_LL, cb, None, 0)
        state["hook"] = hook_handle

        if not hook_handle:
            self._run_mouse_poll_fallback()
            return

        msg = wintypes.MSG()
        try:
            while self.running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            try:
                user32.UnhookWindowsHookEx(hook_handle)
            except Exception:
                pass
            self._mouse_hook_cb = None

    def _run_mouse_poll_fallback(self) -> None:
        last_xbtn1 = False
        last_xbtn2 = False
        last_mbtn = False
        while self.running:
            if self.snipping:
                time.sleep(0.05)
                continue

            xbtn1 = bool(user32.GetAsyncKeyState(VK_XBUTTON1) & 0x8000)
            xbtn2 = bool(user32.GetAsyncKeyState(VK_XBUTTON2) & 0x8000)
            ctrl = bool(user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
            mbtn = bool(user32.GetAsyncKeyState(VK_MBUTTON) & 0x8000)

            if mbtn and not last_mbtn:
                if ctrl:
                    self.events.put(("snip",))
                elif self._middle_click_flag:
                    cx, cy = get_cursor_pos()
                    self.events.put(("sel_middle", cx, cy))
            elif self._side_buttons_flag:
                if xbtn1 and not last_xbtn1:
                    self.events.put(("snip",))
                elif xbtn2 and not last_xbtn2:
                    self.events.put(("sel",))

            last_xbtn1 = xbtn1
            last_xbtn2 = xbtn2
            last_mbtn = mbtn
            time.sleep(0.015)

    def _process_events(self) -> None:
        self._refresh_own_rects()
        try:
            while True:
                ev = self.events.get_nowait()
                kind = ev[0]
                if kind == "snip":
                    self.start_snip()
                elif kind == "sel":
                    self.translate_selected_text()
                elif kind == "sel_middle":
                    _, cx, cy = ev
                    if not self._is_cursor_over_window(self.root, cx, cy) and not self._is_cursor_over_window(
                        self.popup, cx, cy
                    ):
                        self.translate_selected_text()
                elif kind == "sel_ready":
                    _, changed, saved_clip, ax, ay = ev
                    self._on_selection_ready(changed, saved_clip, ax, ay)
                elif kind == "popup_update":
                    _, req_id, ok, translated, original, lang_code, tgt_code, alternatives, gtx_defs, source_kind = ev
                    self._update_popup(
                        req_id, ok, translated, original, lang_code, tgt_code, alternatives, gtx_defs, source_kind
                    )
                elif kind == "def_update":
                    _, req_id, ok, def_text = ev
                    self._update_definition(req_id, ok, def_text)
                elif kind == "tts_done":
                    _, req_id, target_kind, ok = ev
                    self._on_tts_done(req_id, target_kind, ok)
        except queue.Empty:
            pass
        if self.running:
            self.root.after(40, self._process_events)

    def close_popup(self) -> None:
        if self.popup is not None:
            try:
                self.popup.destroy()
            except Exception:
                pass
            self.popup = None

    def close_overlay(self) -> None:
        if self.overlay is not None:
            try:
                self.overlay.destroy()
            except Exception:
                pass
            self.overlay = None
        self.snipping = False
        try:
            self.root.deiconify()
        except Exception:
            pass

    def start_snip(self) -> None:
        if self.snipping:
            return
        self.snipping = True
        self.close_popup()
        self.root.withdraw()
        self.root.update_idletasks()

        vx, vy, vw, vh = get_virtual_screen_rect()

        ov = tk.Toplevel(self.root)
        ov.overrideredirect(True)
        ov.attributes("-topmost", True)
        ov.attributes("-alpha", 0.28)
        ov.configure(bg="#020617", cursor="crosshair")
        ov.geometry(f"{vw}x{vh}+{vx}+{vy}")
        self.overlay = ov

        canvas = tk.Canvas(
            ov,
            bg="#020617",
            highlightthickness=0,
            cursor="crosshair",
        )
        canvas.pack(fill="both", expand=True)

        # Ust bilgi etiketi
        canvas.create_text(
            vw // 2,
            34,
            text="Çevirmek istediğin alanı mouse ile seç  •  İptal: Esc veya Sağ Tık",
            fill="#e0f2fe",
            font=("Segoe UI", 12, "bold"),
        )

        state = {"x0": 0, "y0": 0, "rect": None, "active": False}

        def on_down(e: tk.Event) -> None:
            state["active"] = True
            state["x0"] = e.x
            state["y0"] = e.y
            if state["rect"]:
                canvas.delete(state["rect"])
            state["rect"] = canvas.create_rectangle(
                e.x, e.y, e.x, e.y,
                outline="#38bdf8",
                width=2,
                fill="#0ea5e9",
                stipple="gray25",
            )

        def on_move(e: tk.Event) -> None:
            if state["active"] and state["rect"]:
                canvas.coords(state["rect"], state["x0"], state["y0"], e.x, e.y)

        def on_up(e: tk.Event) -> None:
            if not state["active"]:
                return
            state["active"] = False
            x1, x2 = sorted((state["x0"], e.x))
            y1, y2 = sorted((state["y0"], e.y))
            w = x2 - x1
            h = y2 - y1
            abs_x = vx + x1
            abs_y = vy + y1
            anchor_x = vx + e.x
            anchor_y = vy + e.y

            self.close_overlay()

            if w < 10 or h < 10:
                return

            # Overlay'in tamamen kaybolmasi icin cok kisa bekleme
            self.root.update()
            self.root.after(45, lambda: self._capture_and_translate(abs_x, abs_y, w, h, anchor_x, anchor_y))

        def on_cancel(_e: Optional[tk.Event] = None) -> None:
            self.close_overlay()

        canvas.bind("<ButtonPress-1>", on_down)
        canvas.bind("<B1-Motion>", on_move)
        canvas.bind("<ButtonRelease-1>", on_up)
        canvas.bind("<Button-3>", on_cancel)
        ov.bind("<Escape>", on_cancel)
        ov.focus_force()

    def _capture_and_translate(
        self, x: int, y: int, w: int, h: int, anchor_x: int, anchor_y: int
    ) -> None:
        fd, tmp_path = tempfile.mkstemp(suffix=".bmp", prefix="anlik_ceviri_")
        os.close(fd)

        ok = capture_region_bmp(x, y, w, h, tmp_path)
        if not ok:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
            self._show_popup(anchor_x, anchor_y, "Ekran görüntüsü alınamadı.", "", "", is_error=True)
            return

        req_id = self._show_popup(anchor_x, anchor_y, "Çevriliyor...", "", "")
        src_pref = self.src_lang
        tgt_pref = self.tgt_lang

        def worker() -> None:
            try:
                ocr_ok, ocr_text = self.ocr.recognize(tmp_path)
                if not ocr_ok:
                    self.events.put(("popup_update", req_id, False, ocr_text, "", "", tgt_pref, [], [], "ocr"))
                    return
                if not ocr_text.strip():
                    self.events.put((
                        "popup_update", req_id, False,
                        "Seçilen alanda metin okunamadı. Daha net veya biraz daha geniş seçmeyi dene.",
                        "", "", tgt_pref, [], [], "ocr",
                    ))
                    return
                res = translate_rich(ocr_text, src_lang=src_pref, tgt_lang=tgt_pref)
                self.events.put((
                    "popup_update",
                    req_id,
                    bool(res["ok"]),
                    str(res["translated"]),
                    ocr_text,
                    str(res["detected"]),
                    str(res["target"]),
                    list(res["alternatives"]),
                    list(res["gtx_defs"]),
                    "ocr",
                ))
            finally:
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

        threading.Thread(target=worker, daemon=True).start()

    def _read_clipboard_text(self) -> str:
        try:
            return str(self.root.clipboard_get()).strip()
        except Exception:
            return ""

    def _restore_clipboard(self, saved_clip: str, copied_text: str) -> None:
        try:
            current = self.root.clipboard_get()
            if current.strip() == copied_text.strip():
                self.root.clipboard_clear()
                self.root.clipboard_append(saved_clip)
        except Exception:
            pass

    def translate_selected_text(self) -> None:
        """Aktif pencerede sol tikla secilmis metni focus calmadan Ctrl+C ile alip cevirir."""
        if self._selection_busy or self.snipping:
            return
        self._selection_busy = True
        saved_clip = self._read_clipboard_text()
        ax, ay = get_cursor_pos()

        def worker() -> None:
            changed = trigger_copy_and_wait_clipboard(max_wait_s=0.28)
            self.events.put(("sel_ready", changed, saved_clip, ax, ay))

        threading.Thread(target=worker, daemon=True).start()

    def _on_selection_ready(
        self, changed: bool, saved_clip: str, ax: int, ay: int
    ) -> None:
        self._selection_busy = False
        text = ""
        source_kind = "selection"

        if changed:
            copied = self._read_clipboard_text()
            if copied:
                text = copied
                if saved_clip and saved_clip != copied:
                    self.root.after(50, lambda: self._restore_clipboard(saved_clip, copied))
        else:
            if saved_clip:
                text = saved_clip
                source_kind = "clipboard"

        if not text:
            self._show_popup(
                ax,
                ay,
                "Önce sol tıkla bir metin seçip Mouse Tekerleğine (Orta Tık), F9, Alt+W veya Yan2 tuşuna bas (ya da Ctrl+C ile kopyala).",
                "",
                "",
                is_error=True,
            )
            return

        req_id = self._show_popup(ax, ay, "Çevriliyor...", "", "")
        src_pref = self.src_lang
        tgt_pref = self.tgt_lang

        def worker() -> None:
            res = translate_rich(text, src_lang=src_pref, tgt_lang=tgt_pref)
            self.events.put((
                "popup_update",
                req_id,
                bool(res["ok"]),
                str(res["translated"]),
                text,
                str(res["detected"]),
                str(res["target"]),
                list(res["alternatives"]),
                list(res["gtx_defs"]),
                source_kind,
            ))

        threading.Thread(target=worker, daemon=True).start()

    def translate_clipboard(self) -> None:
        text = self._read_clipboard_text()
        ax, ay = get_cursor_pos()
        if not text:
            self._show_popup(ax, ay, "Panoda metin yok. Önce metni kopyala (Ctrl+C).", "", "", is_error=True)
            return

        req_id = self._show_popup(ax, ay, "Çevriliyor...", "", "")
        src_pref = self.src_lang
        tgt_pref = self.tgt_lang

        def worker() -> None:
            res = translate_rich(text, src_lang=src_pref, tgt_lang=tgt_pref)
            self.events.put((
                "popup_update",
                req_id,
                bool(res["ok"]),
                str(res["translated"]),
                text,
                str(res["detected"]),
                str(res["target"]),
                list(res["alternatives"]),
                list(res["gtx_defs"]),
                "clipboard",
            ))

        threading.Thread(target=worker, daemon=True).start()

    def _show_popup(
        self,
        anchor_x: int,
        anchor_y: int,
        text: str,
        original: str,
        lang_code: str,
        is_error: bool = False,
    ) -> int:
        self.close_popup()
        req_id = int(time.time() * 1000)

        pop = tk.Toplevel(self.root)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg="#1e293b")
        pop._req_id = req_id  # type: ignore[attr-defined]
        pop._anchor = (anchor_x, anchor_y)  # type: ignore[attr-defined]
        pop._def_visible = False  # type: ignore[attr-defined]
        pop._def_loaded = False  # type: ignore[attr-defined]
        pop._def_loading = False  # type: ignore[attr-defined]
        pop._meta = {  # type: ignore[attr-defined]
            "original": original,
            "translated": text,
            "lang_code": lang_code,
            "tgt_code": self.tgt_lang,
            "gtx_defs": [],
        }
        self.popup = pop

        card = tk.Frame(
            pop,
            bg="#1e293b",
            highlightbackground="#ef4444" if is_error else "#38bdf8",
            highlightthickness=1,
            padx=12,
            pady=10,
        )
        card.pack(fill="both", expand=True)

        header = tk.Frame(card, bg="#1e293b")
        header.pack(fill="x", pady=(0, 6))

        lang_label = tk.Label(
            header,
            text="Bilgi" if is_error else "Çevriliyor...",
            fg="#f87171" if is_error else "#38bdf8",
            bg="#1e293b",
            font=("Segoe UI", 8, "bold"),
        )
        lang_label.pack(side="left")

        close_btn = tk.Button(
            header,
            text="×",
            command=self.close_popup,
            bg="#1e293b",
            fg="#94a3b8",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 11, "bold"),
            padx=4,
            pady=0,
            cursor="hand2",
        )
        close_btn.pack(side="right")

        copy_btn = tk.Button(
            header,
            text="Kopyala",
            bg="#0f172a",
            fg="#cbd5e1",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8),
            padx=7,
            pady=1,
            cursor="hand2",
        )
        copy_btn.pack(side="right", padx=(0, 6))

        def_btn = tk.Button(
            header,
            text="📖 Tanım",
            command=lambda: self._toggle_definition(req_id),
            bg="#0f172a",
            fg="#38bdf8",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8),
            padx=7,
            pady=1,
            cursor="hand2",
        )
        if not is_error:
            def_btn.pack(side="right", padx=(0, 6))

        tts_tgt_btn = tk.Button(
            header,
            text="🔊 Dinle",
            command=lambda: self._speak_popup_text(req_id, "target"),
            bg="#0f172a",
            fg="#a5f3fc",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8),
            padx=7,
            pady=1,
            cursor="hand2",
        )
        if not is_error:
            tts_tgt_btn.pack(side="right", padx=(0, 6))

        body = tk.Label(
            card,
            text=text,
            fg="#f8fafc",
            bg="#1e293b",
            font=("Segoe UI", 11),
            justify="left",
            wraplength=420,
            anchor="w",
        )
        body.pack(fill="x")

        alt_lbl = tk.Label(
            card,
            text="",
            fg="#cbd5e1",
            bg="#1e293b",
            font=("Segoe UI", 8),
            justify="left",
            wraplength=420,
            anchor="w",
        )

        orig_row = tk.Frame(card, bg="#1e293b")
        tts_src_btn = tk.Button(
            orig_row,
            text="🔊",
            command=lambda: self._speak_popup_text(req_id, "source"),
            bg="#0f172a",
            fg="#94a3b8",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8),
            padx=4,
            pady=0,
            cursor="hand2",
        )
        tts_src_btn.pack(side="left", padx=(0, 5), anchor="n")

        orig_lbl = tk.Label(
            orig_row,
            text=original,
            fg="#94a3b8",
            bg="#1e293b",
            font=("Segoe UI", 8),
            justify="left",
            wraplength=390,
            anchor="w",
        )
        orig_lbl.pack(side="left", fill="x", expand=True)
        if original:
            orig_row.pack(fill="x", pady=(8, 0))

        # Sozluk tanim bolumu (varsayilan gizli; moda gore veya butona basinca acilir)
        def_frame = tk.Frame(card, bg="#1e293b")
        def_sep = tk.Frame(def_frame, bg="#334155", height=1)
        def_sep.pack(fill="x", pady=(8, 6))
        def_title_lbl = tk.Label(
            def_frame,
            text="📖 Sözlük Tanımı",
            fg="#38bdf8",
            bg="#1e293b",
            font=("Segoe UI", 8, "bold"),
            anchor="w",
        )
        def_title_lbl.pack(fill="x", pady=(0, 2))
        def_body_lbl = tk.Label(
            def_frame,
            text="",
            fg="#e2e8f0",
            bg="#1e293b",
            font=("Segoe UI", 9),
            justify="left",
            wraplength=420,
            anchor="w",
        )
        def_body_lbl.pack(fill="x")

        def copy_text() -> None:
            content = body.cget("text")
            if content and content != "Çevriliyor...":
                self.root.clipboard_clear()
                self.root.clipboard_append(content)
                copy_btn.config(text="Kopyalandı ✓", fg="#4ade80")
                pop.after(
                    1200,
                    lambda: copy_btn.config(text="Kopyala", fg="#cbd5e1") if pop.winfo_exists() else None,
                )

        copy_btn.config(command=copy_text)

        pop._card = card  # type: ignore[attr-defined]
        pop._lang_label = lang_label  # type: ignore[attr-defined]
        pop._tts_tgt_btn = tts_tgt_btn  # type: ignore[attr-defined]
        pop._tts_src_btn = tts_src_btn  # type: ignore[attr-defined]
        pop._def_btn = def_btn  # type: ignore[attr-defined]
        pop._body = body  # type: ignore[attr-defined]
        pop._alt_lbl = alt_lbl  # type: ignore[attr-defined]
        pop._orig_row = orig_row  # type: ignore[attr-defined]
        pop._orig_lbl = orig_lbl  # type: ignore[attr-defined]
        pop._def_frame = def_frame  # type: ignore[attr-defined]
        pop._def_title_lbl = def_title_lbl  # type: ignore[attr-defined]
        pop._def_body_lbl = def_body_lbl  # type: ignore[attr-defined]

        # Disari tiklayinca veya Esc'ye basinca otomatik kapat
        pop.bind("<Escape>", lambda _e: self.close_popup())
        pop.bind("<FocusOut>", lambda _e: pop.after(120, self._check_popup_focus))

        self._place_popup(pop, anchor_x, anchor_y)
        pop.focus_force()
        return req_id

    def _speak_popup_text(self, req_id: int, target_kind: str) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists() or getattr(pop, "_req_id", None) != req_id:
            return
        meta = getattr(pop, "_meta", {})
        if target_kind == "source":
            text = str(meta.get("original", "")).strip()
            lang = str(meta.get("lang_code", "")).strip() or self.src_lang
            btn = pop._tts_src_btn  # type: ignore[attr-defined]
            btn.config(fg="#4ade80")
        else:
            text = str(meta.get("translated", "")).strip()
            lang = str(meta.get("tgt_code", "")).strip() or self.tgt_lang
            btn = pop._tts_tgt_btn  # type: ignore[attr-defined]
            if text == "Çevriliyor...":
                return
            btn.config(text="🔊 ...", fg="#4ade80")

        if not text:
            return

        self.speech.speak(
            text,
            lang,
            on_done=lambda ok: self.events.put(("tts_done", req_id, target_kind, ok)),
        )

    def _on_tts_done(self, req_id: int, target_kind: str, ok: bool) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists() or getattr(pop, "_req_id", None) != req_id:
            return
        if target_kind == "source":
            pop._tts_src_btn.config(fg="#94a3b8" if ok else "#f87171")  # type: ignore[attr-defined]
        else:
            pop._tts_tgt_btn.config(text="🔊 Dinle", fg="#a5f3fc" if ok else "#f87171")  # type: ignore[attr-defined]

    def _check_popup_focus(self) -> None:
        if self.popup is None or not self.popup.winfo_exists():
            return
        focused = self.root.focus_get()
        if focused is None or focused.winfo_toplevel() != self.popup:
            self.close_popup()

    def _toggle_definition(self, req_id: int) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists() or getattr(pop, "_req_id", None) != req_id:
            return
        if getattr(pop, "_def_visible", False) and (
            getattr(pop, "_def_loaded", False) or getattr(pop, "_def_loading", False)
        ):
            pop._def_frame.pack_forget()  # type: ignore[attr-defined]
            pop._def_visible = False  # type: ignore[attr-defined]
            ax, ay = getattr(pop, "_anchor", get_cursor_pos())
            self._place_popup(pop, ax, ay)
            return

        if getattr(pop, "_def_loaded", False):
            pop._def_frame.pack(fill="x")  # type: ignore[attr-defined]
            pop._def_visible = True  # type: ignore[attr-defined]
            ax, ay = getattr(pop, "_anchor", get_cursor_pos())
            self._place_popup(pop, ax, ay)
            return

        self._request_definition(req_id, auto_triggered=False)

    def _request_definition(self, req_id: int, auto_triggered: bool = False) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists() or getattr(pop, "_req_id", None) != req_id:
            return
        if getattr(pop, "_def_loading", False):
            return

        meta = getattr(pop, "_meta", {})
        original = str(meta.get("original", "")).strip()
        translated = str(meta.get("translated", "")).strip()
        src_lang = str(meta.get("lang_code", "")).strip()
        tgt_lang = str(meta.get("tgt_code", "")).strip() or self.tgt_lang
        gtx_defs = list(meta.get("gtx_defs", []))
        if not original or translated == "Çevriliyor...":
            return

        pop._def_loading = True  # type: ignore[attr-defined]
        pop._def_visible = True  # type: ignore[attr-defined]
        if auto_triggered:
            pop._def_title_lbl.config(text="📖 Sözlük Tanımı (benzer terim algılandı)")  # type: ignore[attr-defined]
            pop._def_body_lbl.config(  # type: ignore[attr-defined]
                text="Benzer terim algılandı — sözlük tanımı getiriliyor...",
                fg="#94a3b8",
            )
        else:
            pop._def_title_lbl.config(text="📖 Sözlük Tanımı")  # type: ignore[attr-defined]
            pop._def_body_lbl.config(text="Sözlük tanımı aranıyor...", fg="#94a3b8")  # type: ignore[attr-defined]

        pop._def_frame.pack(fill="x")  # type: ignore[attr-defined]
        ax, ay = getattr(pop, "_anchor", get_cursor_pos())
        self._place_popup(pop, ax, ay)

        def worker() -> None:
            ok, def_text = fetch_term_definition(original, translated, src_lang, tgt_lang, gtx_defs)
            self.events.put(("def_update", req_id, ok, def_text))

        threading.Thread(target=worker, daemon=True).start()

    def _update_definition(self, req_id: int, ok: bool, def_text: str) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists() or getattr(pop, "_req_id", None) != req_id:
            return
        pop._def_loading = False  # type: ignore[attr-defined]
        pop._def_loaded = True  # type: ignore[attr-defined]
        pop._def_body_lbl.config(  # type: ignore[attr-defined]
            text=def_text,
            fg="#e2e8f0" if ok else "#94a3b8",
        )
        if getattr(pop, "_def_visible", False):
            pop._def_frame.pack(fill="x")  # type: ignore[attr-defined]
        ax, ay = getattr(pop, "_anchor", get_cursor_pos())
        self._place_popup(pop, ax, ay)

    def _update_popup(
        self,
        req_id: int,
        ok: bool,
        translated: str,
        original: str,
        lang_code: str,
        tgt_code: str = "tr",
        alternatives: Optional[List[str]] = None,
        gtx_defs: Optional[List[str]] = None,
        source_kind: str = "ocr",
    ) -> None:
        pop = self.popup
        if pop is None or not pop.winfo_exists():
            return
        if getattr(pop, "_req_id", None) != req_id:
            return

        alternatives = alternatives or []
        gtx_defs = gtx_defs or []

        pop._meta = {  # type: ignore[attr-defined]
            "original": original,
            "translated": translated,
            "lang_code": lang_code,
            "tgt_code": tgt_code,
            "gtx_defs": gtx_defs,
        }

        src_name = LANG_NAMES.get(lang_code, lang_code.upper() if lang_code else "Oto")
        tgt_name = LANG_NAMES.get(tgt_code, tgt_code.upper() if tgt_code else "TR")
        pop._card.config(highlightbackground="#38bdf8" if ok else "#ef4444")  # type: ignore[attr-defined]
        pop._lang_label.config(  # type: ignore[attr-defined]
            text=f"{src_name} → {tgt_name}" if ok else "Uyarı",
            fg="#38bdf8" if ok else "#f87171",
        )
        pop._body.config(text=translated)  # type: ignore[attr-defined]

        if ok and alternatives:
            pop._alt_lbl.config(text="Diğer: " + "  •  ".join(alternatives))  # type: ignore[attr-defined]
            pop._alt_lbl.pack(fill="x", pady=(6, 0))  # type: ignore[attr-defined]
        else:
            pop._alt_lbl.pack_forget()  # type: ignore[attr-defined]

        if original:
            label_prefix = {
                "ocr": "Okunan",
                "selection": "Seçilen",
                "clipboard": "Pano",
            }.get(source_kind, "Kaynak")
            short_orig = original if len(original) <= 220 else original[:220] + "…"
            pop._orig_lbl.config(text=f"{label_prefix}: {short_orig}")  # type: ignore[attr-defined]
            pop._orig_row.pack(fill="x", pady=(6, 0))  # type: ignore[attr-defined]
        else:
            pop._orig_row.pack_forget()  # type: ignore[attr-defined]

        ax, ay = getattr(pop, "_anchor", get_cursor_pos())
        self._place_popup(pop, ax, ay)

        # Esnek tanim acma kurali: similar / always / manual
        if ok and original:
            if self.def_mode == "always" and is_short_term(original):
                self._request_definition(req_id, auto_triggered=False)
            elif self.def_mode == "similar" and is_similar_term(original, translated):
                self._request_definition(req_id, auto_triggered=True)

    def _place_popup(self, pop: tk.Toplevel, anchor_x: int, anchor_y: int) -> None:
        pop.update_idletasks()
        pw = pop.winfo_reqwidth()
        ph = pop.winfo_reqheight()
        vx, vy, vw, vh = get_virtual_screen_rect()

        x = anchor_x + 14
        y = anchor_y + 14

        if x + pw > vx + vw - 12:
            x = anchor_x - pw - 14
        if y + ph > vy + vh - 12:
            y = anchor_y - ph - 14

        x = max(vx + 8, min(x, vx + vw - pw - 8))
        y = max(vy + 8, min(y, vy + vh - ph - 8))
        pop.geometry(f"+{x}+{y}")

    def quit_app(self) -> None:
        self.running = False
        if self._mouse_thread_id:
            try:
                user32.PostThreadMessageW(self._mouse_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        self.speech.stop()
        self.close_overlay()
        self.close_popup()
        self.ocr.close()
        try:
            self.root.destroy()
        except Exception:
            pass

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    app = InstantTranslateApp()
    app.run()
