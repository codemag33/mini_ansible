"""
tts.py — TTS для Windows без pyttsx3-кеша.

pyttsx3.init() на Windows возвращает синглтон из внутреннего кеша
pyttsx3.engine._activeEngines — поэтому del engine ничего не даёт.
Решение: чистить _activeEngines вручную перед каждым init().
"""

import threading
import queue
import sys


def _speak_once(text: str, rate: int, volume: float, voice_index: int):
    """
    Произнести одну фразу в текущем потоке.
    Полностью сбрасывает кеш pyttsx3 перед каждым вызовом.
    """
    import pyttsx3
    import pyttsx3.engine as _eng

    # --- сброс кеша синглтона ---
    try:
        _eng._activeEngines.clear()
    except Exception:
        pass

    engine = pyttsx3.init()
    try:
        engine.setProperty("rate", rate)
        engine.setProperty("volume", volume)
        voices = engine.getProperty("voices")
        if voices and voice_index < len(voices):
            engine.setProperty("voice", voices[voice_index].id)
        engine.say(text)
        engine.runAndWait()
    finally:
        try:
            engine.stop()
        except Exception:
            pass
        try:
            _eng._activeEngines.clear()
        except Exception:
            pass


class TTSWorker(threading.Thread):
    """
    Один выделенный поток с CoInitialize на весь срок жизни.
    Каждая фраза — свежий engine через _speak_once().
    """

    def __init__(self, rate: int = 160, volume: float = 1.0, voice_index: int = 0):
        super().__init__(daemon=True)
        self.q: queue.Queue = queue.Queue()
        self.rate = rate
        self.volume = volume
        self.voice_index = voice_index
        self._ready = threading.Event()
        self._error: str = ""

    def run(self):
        _com_inited = False
        try:
            if sys.platform == "win32":
                import pythoncom
                pythoncom.CoInitialize()
                _com_inited = True

            # проверочный запуск
            _speak_once("", self.rate, self.volume, self.voice_index)
            self._ready.set()

            while True:
                item = self.q.get()
                if item is None:
                    break
                text, done_event = item
                try:
                    if text and text.strip():
                        _speak_once(text, self.rate, self.volume, self.voice_index)
                except Exception as e:
                    pass
                finally:
                    done_event.set()

        except ImportError:
            self._error = "pyttsx3 не установлен: pip install pyttsx3"
            self._ready.set()
        except Exception as e:
            self._error = str(e)
            self._ready.set()
        finally:
            if _com_inited:
                try:
                    import pythoncom
                    pythoncom.CoUninitialize()
                except Exception:
                    pass

    def wait_ready(self, timeout: float = 5.0) -> bool:
        return self._ready.wait(timeout) and not self._error

    def say(self, text: str, block: bool = True):
        if self._error or not text:
            return
        done = threading.Event()
        self.q.put((text, done))
        if block:
            done.wait()

    def stop(self):
        self.q.put(None)

    @property
    def available(self) -> bool:
        return self._ready.is_set() and not self._error

    @property
    def error(self) -> str:
        return self._error


_worker: TTSWorker = None


def get_tts(rate: int = 160) -> TTSWorker:
    global _worker
    if _worker is None or not _worker.is_alive():
        _worker = TTSWorker(rate=rate)
        _worker.start()
        _worker.wait_ready()
    return _worker
