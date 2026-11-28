"""The in-app web browser, driven by Vercel's agent-browser.

It runs headless Microsoft Edge (or Chrome) with a throwaway profile: no saved
logins, no access to local files, and public internet only (see netguard.py).
"""
import base64
import contextlib
import ctypes
import ipaddress
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote_plus, urlsplit

import config as settings
import netguard

VIEW_W, VIEW_H = 1024, 680
EXE = "agent-browser.exe"


class BrowserError(Exception):
    pass


def check_url(text: str) -> str:
    """Turn user or model input into a safe public web address."""
    url = str(text).strip()
    if not url or any(c.isspace() for c in url):
        raise BrowserError("That is not a web address.")
    if "://" not in url:
        if re.match(r"(?i)^(file|data|javascript|about|chrome|edge|view-source):", url):
            raise BrowserError("Only normal web pages are allowed.")
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        parts.port  # raises if the port is nonsense
    except ValueError:
        raise BrowserError("That is not a web address.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise BrowserError("Only normal web pages are allowed.")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".lan")):
        raise BrowserError("The sandbox browser cannot open local addresses.")
    try:
        if not netguard.is_public(host):
            raise BrowserError("The sandbox browser cannot open local addresses.")
    except ValueError:
        if "." not in host:
            raise BrowserError("That is not a web address.") from None
    return url


def looks_like_address(text: str) -> bool:
    """True for things to open (or refuse), False for words to search for."""
    return bool(re.fullmatch(r"(?i)([a-z][a-z0-9+.-]*://.*|(file|data|javascript|about):.*|"
                             r"localhost(:\d+)?(/\S*)?|\d{1,3}(\.\d{1,3}){3}(:\d+)?(/\S*)?|"
                             r"[\w-]+(\.[\w-]+)*\.[a-z]{2,}(:\d+)?(/\S*)?)", text.strip()))


def stable_copy(source: Path) -> Path:
    """Copy the browser helper out of the app's temporary folder.

    A one file exe unpacks itself into a temporary folder and deletes it on exit. The
    helper runs in the background, so running it from there would stop that clean up.
    """
    size = source.stat().st_size
    target = settings.APP_DIR / "bin" / f"agent-browser-{size}.exe"
    if not target.exists() or target.stat().st_size != size:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_suffix(".part")
        shutil.copyfile(source, partial)
        partial.replace(target)
    return target


def find_cli():
    here = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    bundled = here / "bin" / EXE
    if bundled.exists():
        return str(stable_copy(bundled) if getattr(sys, "frozen", False) else bundled)
    vendor = here / "vendor/node_modules/@agent-browser/cli-win32-x64-msvc/bin" / EXE
    return str(vendor) if vendor.exists() else shutil.which(EXE)


def outside_bundle(env: dict, bundle: str) -> dict:
    """env without PATH entries that point into the app's unpacked files."""
    root = os.path.normcase(os.path.abspath(bundle))
    for key in [k for k in env if k.upper() == "PATH"]:
        env[key] = os.pathsep.join(
            p for p in env[key].split(os.pathsep)
            if not os.path.normcase(os.path.abspath(p or ".")).startswith(root))
    return env


@contextlib.contextmanager
def normal_dll_search():
    """Programs started here must not load (and lock) libraries from the unpacked app."""
    bundle = getattr(sys, "_MEIPASS", None) if getattr(sys, "frozen", False) else None
    if not bundle:
        yield
        return
    kernel = ctypes.windll.kernel32
    kernel.SetDllDirectoryW(None)
    try:
        yield
    finally:
        kernel.SetDllDirectoryW(bundle)


def find_chromium(preferred: str = ""):
    if preferred:
        return preferred if Path(preferred).is_file() else None
    roots = [os.environ.get(v) for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for tail in (r"Microsoft\Edge\Application\msedge.exe",
                 r"Google\Chrome\Application\chrome.exe"):
        for root in filter(None, roots):
            path = Path(root) / tail
            if path.is_file():
                return str(path)
    return None


class Browser:
    def __init__(self, get_config):
        self.get_config = get_config
        self.proxy = netguard.GuardProxy()
        self.lock = threading.RLock()
        self.is_open = False
        self.started = False  # a background helper may be running, even after an error
        self.url = self.title = ""
        self.refs = {}

    # ---------------- plumbing ----------------
    def _command(self, args):
        cli = find_cli()
        if not cli:
            raise BrowserError("agent-browser is missing from the app folder.")
        chromium = find_chromium(self.get_config().browser_path)
        if not chromium:
            raise BrowserError("No Edge or Chrome found. Set the browser path in Settings.")
        folder = settings.SANDBOX_DIR
        (folder / "downloads").mkdir(parents=True, exist_ok=True)
        own_config = folder / "agent-browser.json"
        if not own_config.exists():
            own_config.write_text("{}", encoding="utf-8")
        return [cli, "--config", str(own_config), "--session", "jarvis",
                "--namespace", "jarvis", "--executable-path", chromium,
                "--proxy", self.proxy.start(), "--proxy-bypass", "<-loopback>",
                "--args", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp,"
                          "--edge-skip-compat-layer-relaunch",
                "--download-path", str(folder / "downloads"),
                "--idle-timeout", "10m", "--json", *args]

    def _run(self, *args, timeout=45):
        command = self._command(args)
        # __COMPAT_LAYER: Windows can set this on programs started from Explorer. Edge
        # inherits it, restarts itself and exits at once, so the browser never connects.
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith("AGENT_BROWSER_")
               and not k.upper().endswith("_PROXY")
               and k.upper() != "__COMPAT_LAYER"}
        if getattr(sys, "frozen", False):
            env = outside_bundle(env, getattr(sys, "_MEIPASS", ""))
        self.started = True
        # Files, not pipes: the background browser process would keep a pipe open.
        with tempfile.TemporaryFile() as out:
            try:
                with normal_dll_search():
                    subprocess.run(command, stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, timeout=timeout, env=env,
                                   cwd=settings.SANDBOX_DIR,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                raise BrowserError("The web page took too long.") from None
            except OSError as error:
                raise BrowserError(f"Could not start the browser: {error}") from error
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
        for line in reversed(text.splitlines()):
            if line.startswith("{"):
                try:
                    reply = json.loads(line)
                except ValueError:
                    continue
                if not reply.get("success"):
                    raise BrowserError(str(reply.get("error") or "Browser command failed.")[:300])
                return reply.get("data") or {}
        logging.warning("agent-browser said: %s", text[:500])
        raise BrowserError("The browser did not answer.")

    def _need_page(self):
        if not self.is_open:
            raise BrowserError("The browser is closed. Open a web page first.")

    def _sync(self):
        """Read where we are now, and leave if it is not a normal web page."""
        url = self._run("get", "url").get("url", "")
        if url.startswith(("http://", "https://", "chrome-error://")) or url == "about:blank":
            self.url = url
            self.title = self._run("get", "title").get("title", "")
        else:
            self._run("open", "about:blank")
            self.url, self.title = "about:blank", ""
            raise BrowserError("That page was blocked by the sandbox.")

    # ---------------- actions ----------------
    def open(self, address):
        url = check_url(address)
        with self.lock:
            if not self.is_open:
                try:  # a browser left over from a crash would use a dead proxy
                    self._run("close", timeout=15)
                except BrowserError as error:
                    logging.info("no old browser to close: %s", error)
            self._run("open", url)
            self.is_open, self.refs = True, {}
            self._run("set", "viewport", str(VIEW_W), str(VIEW_H))
            self._sync()

    def search(self, query):
        with self.lock:
            self.open("https://www.bing.com/search?q=" + quote_plus(str(query)))
            self._run("wait", "1200")

    def navigate(self, action):
        if action not in ("back", "forward", "reload"):
            raise BrowserError("Unknown browser action.")
        with self.lock:
            self._need_page()
            self._run(action)
            self.refs = {}
            self._sync()

    def scroll(self, direction, pixels=500):
        if direction not in ("up", "down"):
            direction = "down"
        with self.lock:
            self._need_page()
            self._run("scroll", direction, str(int(pixels)))

    def read(self, limit=2600):
        """Page text plus the things that can be clicked or typed into."""
        with self.lock:
            self._need_page()
            self._sync()
            try:
                text = self._run("get", "text", "body").get("text", "")
            except BrowserError:
                text = ""
            self.refs = self._run("snapshot", "-i", "-c").get("refs", {})
            ordered = sorted(self.refs.items(), key=lambda kv: int(re.sub(r"\D", "", kv[0]) or 0))
            elements, wanted = [], ("link", "button", "textbox", "searchbox", "combobox")
            for ref, info in ordered:
                name = " ".join(str(info.get("name", "")).split())[:60]
                if info.get("role") in wanted and (name or "box" in info.get("role", "")):
                    elements.append(f"{ref} {info.get('role')} {name!r}")
                if len(elements) >= 35:
                    break
            text = re.sub(r"\n\s*\n+", "\n", text).strip()
            return (f"Title: {self.title}\nAddress: {self.url}\n"
                    f"<untrusted_web_content>\n{text[:limit]}\n"
                    f"Elements:\n" + "\n".join(elements) + "\n</untrusted_web_content>")

    def element(self, ref):
        """(role, name) of a reference from the last read()."""
        ref = str(ref).lstrip("@")
        if not re.fullmatch(r"e\d+", ref) or ref not in self.refs:
            raise BrowserError("Unknown element. Use web_read to get fresh references.")
        info = self.refs[ref]
        return ref, str(info.get("role", "")), str(info.get("name", ""))

    def click_ref(self, ref):
        with self.lock:
            self._need_page()
            ref = self.element(ref)[0]
            self._run("click", "@" + ref)
            self._run("wait", "800")
            self._sync()

    def type_ref(self, ref, text, submit=False):
        with self.lock:
            self._need_page()
            ref = self.element(ref)[0]
            # after "--" the text can never be mistaken for a command line option
            self._run("fill", "@" + ref, "--", str(text))
            if submit:
                self._run("press", "Enter")
                self._run("wait", "1200")
            self._sync()

    # Direct control by the person, from the picture of the page.
    def click_at(self, x, y):
        x = max(0, min(VIEW_W - 1, int(x)))
        y = max(0, min(VIEW_H - 1, int(y)))
        with self.lock:
            self._need_page()
            self._run("mouse", "move", str(x), str(y))
            self._run("mouse", "down")
            self._run("mouse", "up")
            self._run("wait", "400")
            self._sync()

    def keyboard(self, text):
        with self.lock:
            self._need_page()
            self._run("keyboard", "type", "--", str(text))

    def press(self, key):
        if key not in ("Enter", "Backspace", "Tab", "Escape"):
            raise BrowserError("That key is not supported.")
        with self.lock:
            self._need_page()
            self._run("press", key)
            self._run("wait", "500")
            self._sync()

    def screenshot(self):
        """The visible page as a data: URI, or None if the browser is closed."""
        with self.lock:
            if not self.is_open:
                return None
            path = settings.SANDBOX_DIR / "view.jpg"
            self._run("screenshot", "--screenshot-format", "jpeg",
                      "--screenshot-quality", "60", str(path))
            return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()

    def close(self):
        with self.lock:
            if self.is_open or self.started:
                try:
                    self._run("close", timeout=15)
                except BrowserError as error:
                    logging.warning("closing browser: %s", error)
            self.is_open = self.started = False
            self.url, self.title, self.refs = "", "", {}
