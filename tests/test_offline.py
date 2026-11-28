"""Tests that need no AI model, microphone, speakers, internet or real settings."""
import datetime
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

TEMP = tempfile.TemporaryDirectory()
os.environ["JARVIS_HOME"] = TEMP.name  # never touch the real settings
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np

import brain
import browser
import commands
import config as settings
import controller
import netguard
import speech
import tools
import weather
from store import Store, StoreError, Timers


class FakeAI(BaseHTTPRequestHandler):
    """Speaks enough of both the Ollama and Groq protocols. Asks for one tool first."""

    seen = []

    def log_message(self, *args):
        pass

    def _send(self, status, body):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        if self.path == "/api/tags":
            return self._send(200, json.dumps({"models": [{"name": "qwen3:8b"}]}))
        if self.headers.get("Authorization") != "Bearer good":
            return self._send(401, json.dumps({"error": {"message": "bad key"}}))
        self._send(200, json.dumps({"data": [{"id": "openai/gpt-oss-20b"}]}))

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/audio/transcriptions":
            if self.headers.get("Authorization") != "Bearer good":
                return self._send(401, "{}")
            FakeAI.upload = raw
            return self._send(200, json.dumps({"segments": [
                {"text": " Jarvis, hello.", "no_speech_prob": 0.01},
                {"text": " Thank you.", "no_speech_prob": 0.95}]}))
        body = json.loads(raw)
        if self.path == "/api/generate":  # unloading the model
            return self._send(200, "{}")
        FakeAI.seen.append(body)
        answered = any(m["role"] == "tool" for m in body["messages"])
        if self.path == "/api/chat":
            if body["model"] != "qwen3:8b":
                return self._send(404, json.dumps({"error": "model not found"}))
            first = {"message": {"content": "", "tool_calls": [{"function": {
                "name": "add_task", "arguments": {"text": "buy milk"}}}]}}
            lines = [{"message": {"content": "<think>hm</think>Added "}},
                     {"message": {"content": "it."}}] if answered else [first]
            return self._send(200, "".join(json.dumps(x) + "\n"
                                           for x in lines + [{"done": True}]))
        if self.headers.get("Authorization") != "Bearer good":
            return self._send(401, "{}")
        if answered:
            deltas = [{"content": "Added "}, {"content": "it."}]
        else:  # arguments split across chunks, as the real service does
            deltas = [{"tool_calls": [{"index": 0, "id": "abc", "function": {
                "name": "add_task", "arguments": '{"text": "bu'}}]},
                {"tool_calls": [{"index": 0, "function": {"arguments": 'y milk"}'}}]}]
        events = "".join(f"data: {json.dumps({'choices': [{'delta': d}]})}\n\n"
                         for d in deltas)
        self._send(200, events + "data: [DONE]\n\n")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeAI)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()


class BrainTests(Base):
    def agent(self, client, config):
        calls, text = [], []

        def execute(name, args):
            calls.append((name, args))
            return "done"
        brain.run_agent(client, config, [{"role": "user", "content": "add milk"}],
                        tools.SCHEMA, execute, threading.Event(), text.append)
        return calls, "".join(text)

    def test_ollama_tool_round_trip(self):
        FakeAI.seen.clear()
        calls, text = self.agent(brain.OllamaClient(), settings.Config(ollama_url=self.url))
        self.assertEqual(calls, [("add_task", {"text": "buy milk"})])
        self.assertEqual(text, "Added it.")
        self.assertFalse(FakeAI.seen[0]["think"])
        self.assertEqual(FakeAI.seen[1]["messages"][-1],
                         {"role": "tool", "tool_name": "add_task", "content": "done"})

    def test_groq_tool_round_trip(self):
        FakeAI.seen.clear()
        config = settings.Config(llm_provider="groq", groq_key="good")
        calls, text = self.agent(brain.GroqClient(self.url), config)
        self.assertEqual(calls, [("add_task", {"text": "buy milk"})])
        self.assertEqual(text, "Added it.")
        asked, answered = FakeAI.seen[1]["messages"][-2:]
        self.assertEqual(asked["tool_calls"][0]["id"], answered["tool_call_id"])
        self.assertFalse(FakeAI.seen[0]["include_reasoning"])

    def test_problems_are_explained(self):
        client = brain.GroqClient(self.url)
        self.assertIsNone(client.problem(settings.Config(groq_key="good")))
        self.assertIn("rejected", client.problem(settings.Config(groq_key="bad")))
        self.assertIn("does not offer", client.problem(
            settings.Config(groq_key="good", groq_model="gone")))
        ollama = brain.OllamaClient()
        config = settings.Config(ollama_url=self.url, model="nope:1b")
        self.assertIn("ollama pull nope:1b", ollama.problem(config))
        with self.assertRaisesRegex(brain.LLMError, "ollama pull"):
            list(ollama.stream(config, [], None, threading.Event()))

    def test_filters_and_sentences(self):
        text = "<think>secret</think>Hello <b> there."
        for size in (1, 3, 7, len(text)):
            f = brain.BlockFilter("<think>", "</think>")
            out = "".join(f.feed(text[i:i + size]) for i in range(0, len(text), size))
            self.assertEqual(out + f.flush(), "Hello <b> there.")
        s, got = brain.SentenceSplitter(), []
        for c in "Dr. Smith paid 3.50 today. Really? Yes":
            got += s.feed(c)
        self.assertEqual(got + s.flush(), ["Dr. Smith paid 3.50 today.", "Really?", "Yes"])
        self.assertEqual(brain.clean_for_speech("**Hi** [there](http://x.y) \U0001F600"),
                         "Hi there")


class ScriptedModel:
    """Stands in for Groq or Ollama: waits, says some things, then maybe fails."""

    def __init__(self, items=(), delay=0.0, error=None):
        self.items, self.delay, self.error = list(items), delay, error
        self.started, self.stopped = threading.Event(), threading.Event()

    def stream(self, config, messages, tools, cancel):
        self.started.set()
        if cancel.wait(self.delay):
            self.stopped.set()
            return
        yield from self.items
        if self.error:
            raise brain.LLMError(self.error)


class RaceTests(Base):
    def ask(self, groq, ollama, wait=10):
        notices = []
        race = brain.RaceClient(groq, ollama, notices.append)
        config = settings.Config(groq_wait=wait)
        out = list(race.stream(config, [], None, threading.Event()))
        return out, notices

    def test_both_start_together_and_groq_wins(self):
        groq, ollama = ScriptedModel(["from groq"], delay=0.3), ScriptedModel(["local"], 5)
        started = time.time()
        timer = threading.Timer(0.15, lambda: self.assertTrue(
            groq.started.is_set() and ollama.started.is_set()))
        timer.start()
        out, notices = self.ask(groq, ollama)
        self.assertEqual((out, notices), (["from groq"], []))
        self.assertTrue(ollama.stopped.wait(2), "the unused model kept running")
        self.assertLess(time.time() - started, 3)

    def test_groq_wins_even_if_ollama_is_quicker(self):
        out, _ = self.ask(ScriptedModel(["groq"], 0.4), ScriptedModel(["local"], 0.0))
        self.assertEqual(out, ["groq"])

    def test_error_uses_the_backup_already_running(self):
        groq = ScriptedModel(delay=0.4, error="rate limit")
        ollama = ScriptedModel(["local answer"], delay=0.4)
        started = time.time()
        out, notices = self.ask(groq, ollama)
        self.assertEqual(out, ["local answer"])
        self.assertIn("rate limit", notices[0])
        self.assertLess(time.time() - started, 0.75, "the backup was not run in parallel")

    def test_empty_slow_or_cut_off_groq(self):
        out, _ = self.ask(ScriptedModel(), ScriptedModel(["local"]))
        self.assertEqual(out, ["local"])
        slow = ScriptedModel(["late"], delay=30)
        out, notices = self.ask(slow, ScriptedModel(["local"]), wait=0.3)
        self.assertEqual(out, ["local"])
        self.assertIn("No answer within", notices[0])
        self.assertTrue(slow.stopped.wait(2))
        out, _ = self.ask(ScriptedModel(["Half an"], error="lost"), ScriptedModel(["Whole."]))
        self.assertEqual(out, ["Half an", "\n", "Whole."])

    def test_slow_groq_is_kept_if_backup_has_nothing(self):
        out, _ = self.ask(ScriptedModel(["groq"], 0.6), ScriptedModel(error="no ollama"),
                          wait=0.2)
        self.assertEqual(out, ["groq"])

    def test_both_fail(self):
        with self.assertRaisesRegex(brain.LLMError, "(?s)Groq: a.*Ollama: b"):
            self.ask(ScriptedModel(error="a"), ScriptedModel(error="b"))

    def test_only_the_chosen_models_tools_run(self):
        call = brain.ToolCall("x", "add_task", {"text": "once"})
        # Groq asks for a tool and then fails: that request must not be carried out
        out, _ = self.ask(ScriptedModel([call], error="broke"), ScriptedModel(["safe"]))
        self.assertEqual(out, ["safe"])
        out, _ = self.ask(ScriptedModel([call], 0.2), ScriptedModel([call._replace(id="y")]))
        self.assertEqual(out, [call])

    def test_full_request_with_real_clients(self):
        """Groq rejects the key, so the (fake) Ollama server answers and uses a tool."""
        used, said, notices = [], [], []
        race = brain.RaceClient(brain.GroqClient(self.url), brain.OllamaClient(),
                                notices.append)
        config = settings.Config(ollama_url=self.url, groq_key="bad")
        brain.run_agent(race, config, [{"role": "user", "content": "add milk"}], tools.SCHEMA,
                        lambda name, args: used.append(name) or "done",
                        threading.Event(), said.append)
        self.assertEqual((used, "".join(said)), (["add_task"], "Added it."))
        self.assertIn("rejected", notices[0])

    def test_when_it_is_used(self):
        both = controller.Controller._both
        self.assertTrue(settings.Config().parallel_brains)  # on by default
        self.assertTrue(both(settings.Config(groq_key="k")))
        self.assertTrue(both(settings.Config(llm_provider="groq")))
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            self.assertFalse(both(settings.Config()))  # Ollama only, no key
        self.assertFalse(both(settings.Config(groq_key="k", parallel_brains=False)))


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.opened = []

    def run_command(self, text):
        return commands.handle(text, settings.Config(),
                               datetime.datetime(2026, 3, 5, 9, 7), self.opened.append)

    def test_time_and_date(self):
        self.assertIn("9:07 AM", self.run_command("Jarvis, what time is it?").reply)
        self.assertIn("Thursday, 5 March 2026", self.run_command("What's the date?").reply)

    def test_open_only_listed_apps(self):
        self.run_command("Could you open the calculator, please?")
        self.assertIsNone(self.run_command("open cmd /c del everything"))
        self.assertEqual(self.opened, ["calc.exe"])

    def test_app_commands(self):
        cases = {
            "Show my to-do list.": ("show_panel", {"panel": "tasks"}),
            "Jarvis, open the calendar": ("show_panel", {"panel": "calendar"}),
            "pull up the web browser": ("show_panel", {"panel": "browser"}),
            "open settings": ("show_panel", {"panel": "settings"}),
            "Add Buy Milk to my to do list": ("add_task", {"text": "Buy Milk"}),
            "search for today's space news": ("web_search", {"query": "today's space news"}),
            "Go to wikipedia.org": ("web_open", {"url": "wikipedia.org"}),
            "open youtube": ("web_open", {"url": "youtube.com"}),
            "change the theme to purple": ("set_theme", {"color": "violet"}),
        }
        for said, expected in cases.items():
            self.assertEqual(self.run_command(said).tool, expected, said)
        self.assertEqual(self.run_command("set a timer for 90 seconds").tool[1]["minutes"], 1.5)

    def test_ordinary_questions_go_to_model(self):
        for text in ("How do I open a bank account?", "What time is it in Tokyo?",
                     "search for the news and tell me the headlines", "Why did the war start"):
            self.assertIsNone(self.run_command(text), text)

    def test_wake_word(self):
        for alone in ("Jarvis", "Hey Jarvis.", "Hey, Jarvis!", "okay jarvis", " Jervis?",
                      "in Jarvis", "Uh, Jarvis."):  # how a short "Jarvis" can be heard
            self.assertEqual(commands.find_wake(alone), "", alone)
        self.assertEqual(commands.find_wake("Jarvis, open notepad."), "open notepad")
        self.assertEqual(commands.find_wake("Hey Jarvis what's up?"), "what's up")
        for ignored in ("turn it off", "I was telling Sam about Jarvis", "hey Jarvison",
                        "What time is it, Jarvis?", "they jarvis", "in Jarvis we trust",
                        "ask Jarvis"):
            self.assertIsNone(commands.find_wake(ignored), ignored)
        self.assertEqual(commands.find_wake("Hey Friday, hello", "friday"), "hello")


class SandboxTests(unittest.TestCase):
    def test_addresses(self):
        self.assertEqual(browser.check_url("wikipedia.org"), "https://wikipedia.org")
        for bad in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "localhost:11434",
                    "http://127.0.0.1", "http://192.168.0.1/admin", "http://[::1]/",
                    "http://router.local", "chrome://settings", "two words", "http://2130706433"):
            with self.assertRaises(browser.BrowserError, msg=bad):
                browser.check_url(bad)

    def test_edge_does_not_inherit_compatibility_mode(self):
        seen = {}

        def run(command, **options):
            seen.update(command=command, env=options["env"])
            options["stdout"].write(b'{"success": true, "data": {}}\n')
        web = browser.Browser(settings.Config)
        with mock.patch.dict(os.environ, {"__COMPAT_LAYER": "DetectorsAppHealth"}), \
                mock.patch.object(browser, "find_cli", return_value="agent-browser.exe"), \
                mock.patch.object(browser, "find_chromium", return_value="msedge.exe"), \
                mock.patch.object(browser.subprocess, "run", run):
            web._run("open", "about:blank")
        web.proxy.stop()
        self.assertNotIn("__COMPAT_LAYER", {k.upper() for k in seen["env"]})
        arguments = seen["command"][seen["command"].index("--args") + 1]
        self.assertIn("--edge-skip-compat-layer-relaunch", arguments.split(","))
        self.assertNotIn("--no-sandbox", arguments)

    def test_one_file_exe_helpers(self):
        source = Path(TEMP.name) / "bundle" / "agent-browser.exe"
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b"MZ helper")
        copy = browser.stable_copy(source)
        self.assertNotEqual(copy.parent, source.parent)
        self.assertEqual(copy.read_bytes(), b"MZ helper")
        self.assertEqual(browser.stable_copy(source), copy)
        env = {"Path": os.pathsep.join([str(source.parent / "bin"), str(Path.home())])}
        self.assertEqual(browser.outside_bundle(env, str(source.parent))["Path"],
                         str(Path.home()))

    def test_address_or_search(self):
        for text in ("wikipedia.org", "file:///C:/x", "http://a.com", "127.0.0.1:80",
                     "javascript:alert(1)"):
            self.assertTrue(browser.looks_like_address(text), text)
        for text in ("space news", "define: entropy", "what is 3.5"):
            self.assertFalse(browser.looks_like_address(text), text)

    def test_private_addresses(self):
        for private in ("127.0.0.1", "10.0.0.1", "169.254.169.254", "::ffff:192.168.1.1",
                        "fe80::1", "100.64.0.1", "0.0.0.0"):
            self.assertFalse(netguard.is_public(private), private)
        self.assertTrue(netguard.is_public("1.1.1.1"))

    def test_proxy_refuses_this_computer(self):
        proxy = netguard.GuardProxy()
        port = int(proxy.start().rsplit(":", 1)[1])
        try:
            for request in (b"CONNECT 127.0.0.1:11434 HTTP/1.1\r\n\r\n",
                            b"GET http://localhost:11434/api/tags HTTP/1.1\r\n\r\n"):
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall(request)
                    self.assertIn(b"403", s.recv(200))
        finally:
            proxy.stop()


class FakeApp:
    def __init__(self, allow=False):
        self.config, self.allow, self.asked = settings.Config(), allow, []

    def confirm(self, question, cancel=None):
        self.asked.append(question)
        return self.allow

    def __getattr__(self, name):
        return lambda *a, **k: None


class FakeBrowser:
    url = "https://example.com"

    def __init__(self):
        self.clicked = []

    def __getattr__(self, name):
        return lambda *a, **k: "page text"

    def element(self, ref):
        return ref, "button", {"e1": "Buy now", "e2": "Next page"}[ref]

    def click_ref(self, ref):
        self.clicked.append(ref)


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(Path(TEMP.name) / f"tools{time.monotonic_ns()}.json")
        self.app, self.web = FakeApp(), FakeBrowser()
        self.box = tools.Toolbox(self.store, Timers(), self.web, self.app)

    def test_web_content_cannot_touch_data(self):
        self.store.add_task("secret plan")
        session = tools.Session()
        self.box.execute(session, "web_open", {"url": "example.com"})
        for name, args in (("list_tasks", {}), ("delete_task", {"task": "secret"}),
                           ("read_notes", {})):
            self.assertIn("Blocked", self.box.execute(session, name, args))
        self.assertEqual(len(self.store.items("tasks")), 1)

    def test_data_then_web_stops_sending(self):
        session = tools.Session()
        self.box.execute(session, "list_tasks", {})
        self.assertIn("page text", self.box.execute(session, "web_open", {"url": "a.com"}))
        self.assertIn("Blocked", self.box.execute(session, "web_open", {"url": "evil.com"}))

    def test_risky_click_needs_permission(self):
        self.assertIn("said no", self.box.execute(tools.Session(), "web_click", {"ref": "e1"}))
        self.box.execute(tools.Session(), "web_click", {"ref": "e2"})
        self.assertEqual(self.web.clicked, ["e2"])
        self.app.allow = True
        self.box.execute(tools.Session(), "web_click", {"ref": "e1"})
        self.assertEqual(self.web.clicked, ["e2", "e1"])

    def test_bad_requests_return_errors(self):
        for name, args in (("format_disk", {}), ("add_event", {"title": "x", "date": "soon"}),
                           ("add_task", {}), ("show_panel", {"panel": "cmd"})):
            self.assertTrue(self.box.execute(tools.Session(), name, args).startswith("Error"))


class StoreTests(unittest.TestCase):
    def test_saved_and_found(self):
        path = Path(TEMP.name) / "store.json"
        store = Store(path)
        store.add_task("Buy milk")
        store.add_task("Buy bread")
        store.add_event("Dentist", "2026-12-01", "9:30")
        with self.assertRaisesRegex(StoreError, "Several"):
            store.set_done("buy")
        store.set_done("milk")
        again = Store(path)
        self.assertTrue(again.items("tasks")[0]["done"])
        self.assertEqual(again.items("events")[0]["time"], "09:30")

    def test_timer_fires(self):
        done = threading.Event()
        Timers(on_done=lambda label: done.set()).start(1 / 60, "egg")
        self.assertTrue(done.wait(3))


class SpeechTests(unittest.TestCase):
    def test_detector(self):
        quiet = np.zeros(speech.BLOCK, np.int16)
        loud = np.full(speech.BLOCK, 3000, np.int16)
        detector = speech.UtteranceDetector()
        blocks = [quiet] * 10 + [loud] * 8 + [quiet] * 15
        found = [a for a in map(detector.feed, blocks) if a is not None]
        self.assertEqual([len(a) for a in found], [speech.BLOCK * (4 + 8 + 10)])
        detector = speech.UtteranceDetector()
        self.assertTrue(all(detector.feed(b) is None for b in [loud] + [quiet] * 20))

    def test_cloud_requests(self):
        config = settings.Config(fish_key="f", elevenlabs_key="e", cartesia_key="c")
        fish = speech.fish_request(config, "hi")
        self.assertEqual(fish["headers"]["Authorization"], "Bearer f")
        self.assertEqual(fish["json"]["reference_id"], config.fish_voice)
        self.assertEqual(fish["json"]["format"], "pcm")
        self.assertEqual(speech.elevenlabs_request(config, "hi")["headers"]["xi-api-key"], "e")
        self.assertEqual(speech.cartesia_request(config, "hi")["headers"]["Authorization"],
                         "Bearer c")
        self.assertEqual(b"".join(speech.whole_samples([b"a", b"bcd", b"e", b"f"])), b"abcdef")

    def test_cloud_failure_falls_back_to_piper(self):
        speaker, used, warnings = speech.Speaker(), [], []
        speaker._piper = lambda config, text, cancel: used.append(text)

        def broken(*args):
            raise speech.SpeechError("offline")
        speaker._cloud = broken
        speaker._play = lambda rate, chunks, cancel, played: list(chunks)
        speaker.speak("hello", settings.Config(), threading.Event(), warnings.append)
        self.assertEqual(used, ["hello"])
        self.assertIn("Fish Audio", warnings[0])


class WakeFlowTests(unittest.TestCase):
    def setUp(self):
        settings.CONFIG_FILE.unlink(missing_ok=True)
        settings.save(settings.Config(tts_engine="off"))
        self.events, self.chimes, self.asked = [], [], []
        self.c = controller.Controller(self.events.append)
        self.c.voice.play_chime = lambda: self.chimes.append(time.monotonic())
        self.c.submit = self.asked.append
        self.c.wake_stop = self.source = threading.Event()  # listening, without a mic

    def tearDown(self):
        self.c.close()

    def states(self):
        return [e["state"] for e in self.events if e["type"] == "state"]

    def test_name_then_sound_then_question(self):
        self.c._overheard(self.source, "Hey Jarvis.")
        self.assertEqual((len(self.chimes), self.asked, self.states()[-1]),
                         (1, [], "listening"))
        self.c._overheard(self.source, "what is a black hole", time.monotonic() + 0.2)
        self.assertEqual(self.asked, ["what is a black hole"])
        self.assertEqual(len(self.chimes), 1)
        self.c._overheard(self.source, "and then we left", time.monotonic())
        self.assertEqual(len(self.asked), 1, "kept listening after the question")

    def test_all_in_one_breath(self):
        self.c._overheard(self.source, "Jarvis, set a timer for 5 minutes")
        self.assertEqual((len(self.chimes), self.asked),
                         (1, ["set a timer for 5 minutes"]))

    def test_other_talk_is_ignored(self):
        self.c._overheard(self.source, "did you see that movie")
        self.assertEqual((self.chimes, self.asked), ([], []))

    def test_waiting_ends(self):
        self.c._overheard(self.source, "Jarvis")
        deadline = self.c.armed_until
        # a question that started in time still counts, even if it finishes later
        self.assertTrue(self.c._is_armed(deadline - 0.1))
        self.c._stop_waiting(deadline)
        self.assertEqual(self.states()[-1], "idle")
        self.c._overheard(self.source, "too late now")
        self.assertEqual(self.asked, [])

    def test_sound_can_be_turned_off_or_fail(self):
        self.c.config.wake_chime = False
        self.c._overheard(self.source, "Jarvis")
        self.assertEqual(self.chimes, [])
        self.c.config.wake_chime = True

        def broken():
            raise OSError("no speakers")
        self.c.voice.play_chime = broken
        self.c._overheard(self.source, "Jarvis")
        self.assertEqual(self.states()[-1], "listening")

    def test_the_sound(self):
        sound = np.frombuffer(speech.chime(), np.int16)
        self.assertTrue(0.3 < len(sound) / speech.CLOUD_RATE < 0.6)
        self.assertTrue(8000 < np.abs(sound.astype(int)).max() < 12000)
        self.assertLess(abs(int(sound[0])) + abs(int(sound[-1])), 600)  # no clicks

    def test_short_name_is_heard(self):
        detector = speech.UtteranceDetector(silence_s=0.7, min_voiced=2)
        quiet = np.zeros(speech.BLOCK, np.int16)
        loud = np.full(speech.BLOCK, 3000, np.int16)
        found = [a for a in map(detector.feed, [quiet] * 5 + [loud] * 2 + [quiet] * 8)
                 if a is not None]
        self.assertEqual(len(found), 1)


class GroqSpeechTests(Base):
    loud = np.full(speech.SAMPLE_RATE, 3000, np.int16)

    def ears(self):
        return speech.Transcriber(self.url + "/audio/transcriptions")

    def test_upload_and_reply(self):
        for model in settings.CHOICES["groq_stt_model"]:
            config = settings.Config(stt_engine="groq", groq_key="good",
                                     groq_stt_model=model)
            self.assertEqual(self.ears().transcribe(self.loud, config), "Jarvis, hello.")
            self.assertIn(model.encode(), FakeAI.upload)
            self.assertIn(b"RIFF", FakeAI.upload)

    def test_silence_is_not_sent(self):
        FakeAI.upload = None
        config = settings.Config(stt_engine="groq", groq_key="good")
        self.assertEqual(self.ears().transcribe(np.zeros(1600, np.int16), config), "")
        self.assertIsNone(FakeAI.upload)

    def test_failure_falls_back_only_if_local_model_exists(self):
        config = settings.Config(stt_engine="groq", groq_key="bad")
        ears, warnings = self.ears(), []
        with self.assertRaisesRegex(speech.SpeechError, "rejected"):
            ears.transcribe(self.loud, config)
        ears.local_ready = lambda config: True
        ears.local = lambda audio, config: "local words"
        self.assertEqual(ears.transcribe(self.loud, config, warnings.append), "local words")
        self.assertEqual(len(warnings), 1)

    def test_wake_word_filtered_on_this_pc(self):
        c = controller.Controller(lambda event: None)
        config = settings.Config(stt_engine="groq", groq_key="good")
        heard = ["we were just chatting"]
        c.ears = self.ears()
        c.ears.local_ready = lambda config: True
        c.ears.local = lambda audio, config: heard[0]
        FakeAI.upload = None
        self.assertEqual(c._wake_text(self.loud, config), "")
        self.assertIsNone(FakeAI.upload, "speech without the wake word left the PC")
        heard[0] = "Jarvis what's up"
        self.assertEqual(c._wake_text(self.loud, config), "Jarvis, hello.")
        c.close()


SAMPLE_WEATHER = {
    "current": {"time": "2026-11-28T15:15", "temperature_2m": 24.4, "is_day": 1,
                "relative_humidity_2m": 50, "apparent_temperature": 23.3, "weather_code": 0,
                "wind_speed_10m": 19.2, "wind_direction_10m": 223},
    "daily": {"time": ["2026-11-28"], "weather_code": [3], "temperature_2m_max": [25.6],
              "temperature_2m_min": [14.4], "precipitation_probability_max": [35],
              "uv_index_max": [9.2], "sunrise": ["2026-11-28T05:04"],
              "sunset": ["2026-11-28T19:05"]},
}


class WeatherTests(unittest.TestCase):
    def service(self, replies):
        """A Weather whose web requests are answered from a {part of url: json} map."""
        service, asked = weather.Weather(), []

        class Reply:
            def __init__(self, body):
                self.body = body

            def raise_for_status(self):
                if self.body is None:
                    raise weather.requests.HTTPError("down")

            def json(self):
                return self.body

        def get(url, **options):
            asked.append((url, options.get("params")))
            return Reply(next((v for k, v in replies.items() if k in url), None))
        service.http.get = get
        return service, asked

    def test_nobody_gets_a_fixed_city(self):
        self.assertEqual(settings.Config().weather_name, "")
        self.assertTrue(settings.Config().needs_location())
        old = settings.Config(weather_name="Perth", weather_lat=-31.9523,
                              weather_lon=115.8613)  # saved by version 1.0
        self.assertTrue(old.needs_location())
        old.weather_set = True
        self.assertFalse(old.needs_location())
        self.assertFalse(settings.Config(weather_name="Oslo").needs_location())

    def test_location_with_spare_service(self):
        spare = {"city": "Hobart", "region": "Tasmania", "country": "Australia",
                 "latitude": -42.88, "longitude": 147.33}
        service, asked = self.service({"ipwho.is": spare})
        place = service.locate()
        self.assertEqual((place.name, place.latitude, place.area),
                         ("Hobart", -42.88, "Tasmania, Australia"))
        self.assertEqual(len(asked), 2)
        first = {"city": "Oslo", "latitude": "59.91", "longitude": "10.75"}  # text
        self.assertEqual(self.service({"geojs": first})[0].locate().name, "Oslo")
        for bad in ({}, {"city": "X", "latitude": "999", "longitude": "0"}, []):
            with self.assertRaisesRegex(weather.WeatherError, "Type your city"):
                self.service({"geojs": bad, "ipwho.is": bad})[0].locate()

    def test_city_search(self):
        found = {"results": [
            {"name": "Perth", "latitude": -31.95, "longitude": 115.86,
             "admin1": "Western Australia", "country": "Australia", "country_code": "AU"},
            {"name": "Perth", "latitude": 56.4, "longitude": -3.43, "admin1": "Scotland",
             "country": "United Kingdom", "country_code": "GB"}]}
        service, _ = self.service({"geocoding": found})
        self.assertEqual(service.search("perth").latitude, -31.95)
        self.assertEqual(service.search("Perth, Scotland").latitude, 56.4)
        with self.assertRaisesRegex(weather.WeatherError, "could not find"):
            self.service({"geocoding": {}})[0].search("Qwxz")

    def test_first_run_saves_location_once(self):
        events = []
        settings.CONFIG_FILE.unlink(missing_ok=True)
        c = controller.Controller(events.append)
        c.forecast, asked = self.service({
            "geojs": {"city": "Oslo", "latitude": "59.91", "longitude": "10.75"},
            "v1/forecast": SAMPLE_WEATHER, "v1/search": {"results": [
                {"name": "Tokyo", "latitude": 35.69, "longitude": 139.69}]}})
        self.assertEqual(c.weather()["place"], "Oslo")
        c.weather(True)
        self.assertEqual(sum("geojs" in url for url, _ in asked), 1)
        saved = settings.load()
        self.assertEqual((saved.weather_name, saved.weather_set), ("Oslo", True))
        # another city is shown without replacing the saved one
        self.assertEqual(c.weather(city="tokyo")["place"], "Tokyo")
        self.assertEqual(c.config.weather_name, "Oslo")
        self.assertFalse([e for e in events if e["type"] == "weather"][-1]["home"])
        # typing a city in Settings moves there; clearing it finds you again
        self.assertTrue(c.save_settings({"weather_name": "tokyo", "weather_lat": "59.91",
                                         "weather_lon": "10.75"})["ok"])
        self.assertEqual((c.config.weather_name, c.config.weather_lat), ("Tokyo", 35.69))
        self.assertTrue(c.save_settings({"weather_name": ""})["ok"])
        self.assertTrue(c.config.needs_location())
        self.assertEqual(c.use_my_location()["name"], "Oslo")
        c.close()

    def test_reading_and_speaking(self):
        data = weather.parse(SAMPLE_WEATHER, "Perth")
        self.assertEqual((data["now"]["temp"], data["now"]["direction"]), (24, "SW"))
        said = weather.summary(data)
        self.assertIn("In Perth it is 24 degrees and clear", said)
        self.assertIn("35 percent chance of rain", said)
        self.assertIn("Saturday", weather.report(data))
        with self.assertRaises(weather.WeatherError):
            weather.parse({"current": {}}, "Perth")

    def test_cached_and_errors(self):
        service, asked = self.service({"v1/forecast": SAMPLE_WEATHER})
        config = settings.Config(weather_name="Oslo", weather_lat=59.91, weather_lon=10.75)
        service.get(config)
        service.get(config)
        self.assertEqual(len(asked), 1)
        service.get(config, force=True)
        self.assertEqual((len(asked), asked[0][1]["latitude"]), (2, 59.91))
        offline = weather.Weather("http://127.0.0.1:9")
        offline.http.trust_env = False
        with self.assertRaisesRegex(weather.WeatherError, "could not reach"):
            offline.get(config)

    def test_voice_command(self):
        config = settings.Config(weather_name="Perth")
        for said in ("What's the weather?", "weather", "Jarvis, how's the weather today",
                     "show me the weather forecast", "what is the weather like in Perth"):
            result = commands.handle(said, config)
            self.assertEqual(result.tool, ("get_weather", {"brief": True}), said)
            self.assertTrue(result.speak_result)
        for said, city in (("what's the weather in Tokyo", "tokyo"),
                           ("weather for New York today", "new york")):
            self.assertEqual(commands.handle(said, config).tool[1]["city"], city, said)
        for other in ("what's the weather tomorrow", "weather for the weekend",
                      "weather in the morning", "will the weather affect my flight"):
            self.assertIsNone(commands.handle(other, config), other)

    def test_command_reads_the_forecast_aloud(self):
        events = []
        settings.CONFIG_FILE.unlink(missing_ok=True)
        settings.save(settings.Config(tts_engine="off", weather_name="Perth",
                                      weather_set=True))
        c = controller.Controller(events.append)
        c.forecast.get = lambda config, force=False: weather.parse(SAMPLE_WEATHER, "Perth")
        c.send("what's the weather")
        end = time.time() + 5
        while c.turn is not None and time.time() < end:
            time.sleep(0.02)
        c.close()
        replies = [e["text"] for e in events if e["type"] == "reply"]
        self.assertIn("24 degrees", "".join(replies))
        self.assertIn("weather", [e.get("panel") for e in events])


class PersonalityTests(Base):
    def test_sir_by_default_and_other_titles(self):
        self.assertEqual(settings.Config().user_title, "sir")
        for typed, kept in (("ma'am", "ma'am"), ("  Captain   Sam ", "Captain Sam"),
                            ("", "sir")):
            config = settings.updated(settings.Config(), {"user_title": typed})
            self.assertEqual(config.user_title, kept)
            self.assertIn(f'"{kept}"', brain.system_prompt(config.user_title))
            self.assertIn(kept, commands.handle("clear memory", config).reply)

    def test_own_instructions_reach_the_model(self):
        FakeAI.seen.clear()
        config = settings.Config(ollama_url=self.url, user_title="boss",
                                 custom_prompt="Talk like a pirate.")
        brain.run_agent(brain.OllamaClient(), config, [{"role": "user", "content": "hi"}],
                        tools.SCHEMA, lambda *a: "ok", threading.Event(), lambda text: None)
        system = FakeAI.seen[0]["messages"][0]
        self.assertEqual(system["role"], "system")
        self.assertTrue(system["content"].endswith("Talk like a pirate."))
        self.assertIn('"boss"', system["content"])
        self.assertNotIn("instructions about how", brain.system_prompt("sir", "   "))

    def test_saved_and_limited(self):
        path = Path(TEMP.name) / "p.json"
        config = settings.updated(settings.Config(), {"custom_prompt": " Line one\nLine two "})
        settings.save(config, path)
        self.assertEqual(settings.load(path).custom_prompt, "Line one\nLine two")
        self.assertEqual(settings.public(config)["custom_prompt"], "Line one\nLine two")
        for bad in ({"custom_prompt": "x" * 1501}, {"user_title": "x" * 41}):
            with self.assertRaisesRegex(ValueError, "at most"):
                settings.updated(config, bad)


class ConfigTests(unittest.TestCase):
    def test_round_trip_and_bad_values(self):
        path = Path(TEMP.name) / "c.json"
        settings.save(settings.Config(model="qwen3:4b"), path)
        self.assertEqual(settings.load(path).model, "qwen3:4b")
        path.write_text('{"num_ctx": "lots", "mic_threshold": 1}')
        loaded = settings.load(path)
        self.assertEqual((loaded.num_ctx, loaded.mic_threshold), (6144, 1.0))
        path.write_text("{broken")
        self.assertEqual(settings.load(path), settings.Config())

    def test_settings_screen(self):
        old = settings.Config(fish_key="secret")
        shown = settings.public(old)
        self.assertNotIn("secret", json.dumps(shown))
        self.assertTrue(shown["fish_key_saved"])
        kept = settings.updated(old, {"fish_key": "", "num_ctx": "8192",
                                      "apps": "Game = C:\\g.exe", "llm_provider": "groq"})
        self.assertEqual((kept.fish_key, kept.num_ctx, kept.apps),
                         ("secret", 8192, {"game": "C:\\g.exe"}))
        self.assertEqual(settings.updated(old, {"fish_key": " new "}).fish_key, "new")
        self.assertEqual(settings.updated(old, {"fish_key_clear": True}).fish_key, "")
        for bad in ({"num_ctx": "x"}, {"tts_engine": "bad"}, {"mic_threshold": "9"},
                    {"apps": "nonsense"}):
            with self.assertRaises(ValueError):
                settings.updated(old, bad)


class ControllerTests(Base):
    def setUp(self):
        self.events = []
        settings.CONFIG_FILE.unlink(missing_ok=True)
        settings.save(settings.Config(ollama_url=self.url, tts_engine="off"))
        self.c = controller.Controller(self.events.append)

    def tearDown(self):
        self.c.close()

    def wait(self):
        end = time.time() + 8
        while self.c.turn is not None:
            self.assertLess(time.time(), end, "turn never finished")
            time.sleep(0.02)

    def of(self, kind):
        return [e for e in self.events if e["type"] == kind]

    def test_model_uses_a_tool(self):
        self.c.send("please remember we need milk")
        self.wait()
        self.assertEqual(self.c.store.items("tasks")[-1]["text"], "buy milk")
        self.assertEqual(self.of("panel")[-1]["panel"], "tasks")
        self.assertEqual("".join(e["text"] for e in self.of("reply")), "Added it.")
        self.assertEqual(self.c.history[-1], {"role": "assistant", "content": "Added it."})

    def test_command_needs_no_model(self):
        FakeAI.seen.clear()
        self.c.send("show my calendar")
        self.wait()
        self.assertEqual(self.of("panel")[-1]["panel"], "calendar")
        self.assertEqual((FakeAI.seen, self.c.history), ([], []))

    def test_confirmation(self):
        answers = []
        worker = threading.Thread(target=lambda: answers.append(self.c.confirm("ok?")))
        worker.start()
        while not self.of("confirm"):
            time.sleep(0.01)
        self.c.answer(self.of("confirm")[0]["id"], True)
        worker.join(3)
        self.assertEqual(answers, [True])
        self.assertFalse(self.c.confirm("again?", timeout=0.1))

    def test_save_settings(self):
        self.c.groq.base_url = self.url  # never call the real service from a test
        self.assertTrue(self.c.save_settings({"groq_key": "k1", "llm_provider": "groq",
                                              "accent": "red"})["ok"])
        saved = settings.load()
        self.assertEqual((saved.groq_key, saved.llm_provider, saved.accent),
                         ("k1", "groq", "red"))
        self.assertFalse(self.c.save_settings({"num_ctx": "-1"})["ok"])


if __name__ == "__main__":
    unittest.main()
