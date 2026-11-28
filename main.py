"""JARVIS: a voice assistant for Windows.

    Jarvis.exe                      open the app
    Jarvis.exe --selftest FILE      check the build without loading any AI model
"""
import ctypes
import json
import logging
import os
import queue
import sys
import threading
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # speech models are only loaded from disk

import config as settings

HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
PAGE = HERE / "web" / "index.html"


def prepare_logging():
    try:
        settings.APP_DIR.mkdir(parents=True, exist_ok=True)
        log = open(settings.LOG_FILE, "w", encoding="utf-8", buffering=1)
    except OSError:
        log = open(os.devnull, "w")
    # A windowed exe has no console, and some libraries crash when printing to None.
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log
    logging.basicConfig(stream=log, level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")


class Bridge:
    """Sends events from Python to the page, in order and in small batches."""

    def __init__(self):
        self.events = queue.Queue()
        self.window = None
        self.ready = threading.Event()
        self.closed = False
        threading.Thread(target=self._pump, daemon=True).start()

    def emit(self, event):
        self.events.put(event)

    def _pump(self):
        self.ready.wait()
        while not self.closed:
            batch = [self.events.get()]
            threading.Event().wait(0.03)
            while not self.events.empty() and len(batch) < 300:
                batch.append(self.events.get())
            levels = [e for e in batch if e["type"] == "level"]
            batch = [e for e in batch if e["type"] != "level"] + levels[-1:]
            if self.closed:
                return
            try:
                self.window.evaluate_js(
                    f"window.jarvis && window.jarvis.receive({json.dumps(batch)})")
            except Exception:
                logging.exception("could not update the window")


class Api:
    """The only things the page can ask Python to do."""

    def __init__(self, controller, bridge):
        self._c, self._bridge = controller, bridge
        self._started = False

    def boot(self):
        data = self._c.boot()
        self._bridge.ready.set()
        if not self._started:
            self._started = True
            self._c.start()
        return data

    def send(self, text):
        self._c.send(text)

    def talk(self):
        self._c.talk()

    def stop(self):
        self._c.stop_all()

    def set_wake(self, enabled):
        self._c.set_wake(enabled)

    def weather(self, force=False):
        return self._c.weather_for_page(force)

    def use_my_location(self):
        return self._c.use_my_location()

    def edit(self, action, args=None):
        return self._c.edit(action, args)

    def browser(self, action, args=None):
        return self._c.browser_do(action, args)

    def save_settings(self, changes):
        return self._c.save_settings(changes)

    def groq_models(self, key=""):
        return self._c.groq_models(key)

    def test_voice(self):
        return self._c.test_voice()

    def answer(self, key, yes):
        self._c.answer(key, yes)


def create_window(hidden=False):
    import webview

    from controller import Controller

    bridge = Bridge()
    controller = Controller(bridge.emit)
    width, height = 1280, 820
    try:
        screen = webview.screens[0]
        width, height = min(width, screen.width - 40), min(height, screen.height - 80)
    except Exception:
        logging.exception("could not read the screen size")
    window = webview.create_window(
        "J.A.R.V.I.S.", url=str(PAGE), js_api=Api(controller, bridge), width=width,
        height=height, min_size=(760, 560), background_color="#02070d", hidden=hidden,
        text_select=True)
    bridge.window = window

    def closing():
        bridge.closed = True
        try:
            controller.close()
        except Exception:
            logging.exception("shutdown failed")

    window.events.closing += closing
    return webview, window, controller


def selftest(report: Path) -> int:
    """Import every library, check bundled files and load the page. Loads no models."""
    lines, failed = [], False

    def check(name, action):
        nonlocal failed
        try:
            detail = action()
            lines.append(f"OK    {name} {detail or ''}".rstrip())
        except Exception as error:
            failed = True
            lines.append(f"FAIL  {name}: {error!r}")

    def espeak():
        import piper
        from piper.phonemize_espeak import EspeakPhonemizer
        data = Path(piper.__file__).parent / "espeak-ng-data"
        result = EspeakPhonemizer(data).phonemize("en-gb-x-rp", "hello")
        assert result and result[0], "no phonemes returned"

    def whisper():
        import faster_whisper
        asset = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
        assert asset.exists(), f"missing {asset.name}"

    def audio():
        import sounddevice
        return f"({len(sounddevice.query_devices())} audio devices)"

    def sandbox_browser():
        import browser
        sandbox = browser.Browser(settings.Config)
        try:  # starts the hidden browser on an empty page, then closes it
            sandbox._run("open", "about:blank")
        finally:
            sandbox._run("close")
            sandbox.proxy.stop()

    def page():
        import webview
        for name in ("index.html", "style.css", "app.js"):
            assert (PAGE.parent / name).exists(), f"missing {name}"
        seen = {}
        window = webview.create_window("selftest", url=str(PAGE), hidden=True)

        def probe():
            try:
                window.events.loaded.wait(30)
                seen["type"] = window.evaluate_js("typeof window.jarvis")
            finally:
                window.destroy()

        webview.start(probe, gui="edgechromium", private_mode=True)
        assert seen.get("type") == "object", f"page script did not load: {seen}"

    check("piper import", lambda: __import__("piper").PiperVoice and None)
    check("piper phonemizer", espeak)
    check("onnxruntime", lambda: __import__("onnxruntime").__version__)
    check("ctranslate2", lambda: __import__("ctranslate2").__version__)
    check("faster-whisper", whisper)
    check("audio library", audio)
    check("sandbox browser", sandbox_browser)
    check("window and page", page)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 1 if failed else 0


def main():
    prepare_logging()
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        return selftest(Path(sys.argv[2]))
    try:
        webview, window, controller = create_window()
        webview.start(gui="edgechromium", private_mode=True)
    except Exception as error:
        logging.exception("could not start")
        ctypes.windll.user32.MessageBoxW(
            None, f"JARVIS could not start:\n{error}\n\nIt needs the Microsoft Edge WebView2 "
                  f"runtime. Details: {settings.LOG_FILE}", "J.A.R.V.I.S.", 0x10)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
