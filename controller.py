"""Conversation, microphone and app state. Talks to the window only through emit()."""
import copy
import logging
import queue
import threading
import time

import brain
import commands
import config as settings
import speech
import tools
import weather
from browser import Browser, BrowserError, looks_like_address
from store import Store, StoreError, Timers

HISTORY_LIMIT = 12
LISTEN_SECONDS = 8  # how long after the wake sound you can start your question
TOOL_LABELS = {
    "web_search": "Searching the web", "web_open": "Opening a web page",
    "web_read": "Reading the page", "web_click": "Clicking", "web_type": "Typing",
    "add_task": "Updating the to-do list", "add_event": "Updating the calendar",
    "get_weather": "Checking the weather",
}


class Turn:
    """One request and its spoken answer."""

    count = 0

    def __init__(self):
        Turn.count += 1
        self.id = Turn.count
        self.cancel = threading.Event()
        self.reply = ""
        self.model = False  # True when the AI model is answering
        self.session = tools.Session(self.cancel)


class Controller:
    def __init__(self, emit):
        """emit(event dict) must be safe to call from any thread."""
        self.emit = emit
        self.config = settings.load()
        self.lock = threading.RLock()
        self.ollama = brain.OllamaClient()
        self.groq = brain.GroqClient()
        self.ears = speech.Transcriber()
        self.voice = speech.Speaker()
        self.voice.on_level = self._level
        self.store = Store(on_change=self._data_changed)
        self.timers = Timers(self._timers_changed, self._timer_done)
        self.browser = Browser(lambda: self.config)
        self.forecast = weather.Weather()
        self.location_lock = threading.Lock()
        self.toolbox = tools.Toolbox(self.store, self.timers, self.browser, self)
        self.history = []
        self.turn = None
        self.ptt = None              # (stop, finish) while push to talk is active
        self.wake_stop = None
        self.armed_until = 0.0       # wake mode: next sentence is a command until then
        self.muted_until = 0.0
        self.used_local_model = False
        self.voice_before_mute = None
        self.questions = {}          # confirmation id -> [Event, answer]
        self.question_count = 0
        self.state = "idle"

    # ======================= window requests =======================
    def boot(self):
        return {
            "settings": settings.public(self.config),
            "tasks": self.store.items("tasks"),
            "events": self.store.items("events"),
            "notes": self.store.items("notes"),
            "timers": self.timers.items(),
            "state": self.state,
            "wake": self.config.wake_enabled,
        }

    def start(self):
        """Called once the window is ready."""
        self.say_system("JARVIS online. Type below, or press Talk (F2). Esc stops me.")
        self._check_brain()
        if self.config.wake_enabled:
            self._start_wake()

    def send(self, text):
        text = str(text or "").strip()[:4000]
        if text:
            self.submit(text)

    def set_wake(self, enabled):
        with self.lock:
            self.config.wake_enabled = bool(enabled)
            self._save()
            if enabled:
                self._start_wake()
            else:
                self._stop_wake()
                self.say_system("Wake word off. Microphone closed.")

    def edit(self, action, args):
        """Changes made by clicking in the to-do, calendar, notes and timer panels."""
        s, a = self.store, args or {}
        try:
            if action == "add_task":
                s.add_task(a.get("text"), a.get("due"))
            elif action == "toggle_task":
                s.set_done(a.get("id"), a.get("done"))
            elif action == "add_event":
                s.add_event(a.get("title"), a.get("date"), a.get("time"))
            elif action == "add_note":
                s.add_note(a.get("text"))
            elif action == "edit_note":
                s.edit_note(a.get("id"), a.get("text"))
            elif action in ("delete_tasks", "delete_events", "delete_notes"):
                s.remove(action.split("_")[1], a.get("id"))
            elif action == "start_timer":
                self.timers.start(a.get("minutes"), a.get("label"))
            elif action == "cancel_timer":
                self.timers.cancel(a.get("id"))
            else:
                return {"ok": False, "error": "Unknown action."}
        except (StoreError, OSError) as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True}

    def browser_do(self, action, a=None):
        """The person using the browser panel directly."""
        a = a or {}
        b = self.browser
        try:
            if action == "go":
                text = str(a.get("text", "")).strip()
                if not text:
                    return {"ok": False, "error": "Type an address or a search."}
                b.open(text) if looks_like_address(text) else b.search(text)
            elif action in ("back", "forward", "reload"):
                b.navigate(action)
            elif action == "click":
                b.click_at(a.get("x", 0), a.get("y", 0))
            elif action == "scroll":
                b.scroll(a.get("direction"), 400)
            elif action == "type":
                b.keyboard(str(a.get("text", "")))
            elif action == "key":
                b.press(a.get("key"))
            elif action == "close":
                b.close()
            elif action != "refresh":
                return {"ok": False, "error": "Unknown action."}
            return {"ok": True, **self._frame()}
        except (BrowserError, OSError, ValueError) as error:
            frame = {}
            try:
                frame = self._frame()
            except (BrowserError, OSError):
                pass
            return {"ok": False, "error": str(error), **frame}

    def _frame(self):
        return {"open": self.browser.is_open, "image": self.browser.screenshot(),
                "url": self.browser.url, "title": self.browser.title}

    # ---------------- settings ----------------
    def _apply_city(self, old, new):
        """Turn a newly typed city name into map coordinates."""
        moved = (new.weather_lat, new.weather_lon) != (old.weather_lat, old.weather_lon)
        if moved:
            new.weather_set = bool(new.weather_name)
        elif new.weather_name.strip().lower() != old.weather_name.strip().lower():
            if not new.weather_name.strip():
                new.weather_set = False  # blank: find the location automatically again
                return
            place = self.forecast.search(new.weather_name)
            new.weather_name = place.name
            new.weather_lat, new.weather_lon = place.latitude, place.longitude
            new.weather_set = True

    def save_settings(self, changes):
        try:
            before = self.config
            checked = settings.updated(before, changes or {})
            self._apply_city(before, checked)  # may use the network, so not under the lock
        except (ValueError, weather.WeatherError) as error:
            return {"ok": False, "error": str(error)}
        with self.lock:
            new = checked
            old = self.config
            self.stop_all()
            self.config = new
            if not self._save():
                self.config = old
                return {"ok": False, "error": "Could not write the settings file."}
            if self.used_local_model and (old.model, old.llm_provider, old.parallel_brains) \
                    != (new.model, new.llm_provider, new.parallel_brains):
                threading.Thread(target=self.ollama.unload, args=(old,), daemon=True).start()
            if old.browser_path != new.browser_path:
                threading.Thread(target=self.browser.close, daemon=True).start()
            if new.wake_enabled:
                self._start_wake()
            else:
                self._stop_wake()
        self.emit({"type": "settings", "settings": settings.public(new)})
        self._check_brain()
        return {"ok": True}

    def groq_models(self, typed_key=""):
        config = copy.deepcopy(self.config)
        if str(typed_key or "").strip():
            config.groq_key = typed_key.strip()
        try:
            return {"ok": True, "models": self.groq.models(config)}
        except brain.LLMError as error:
            return {"ok": False, "error": str(error)}

    def test_voice(self):
        with self.lock:
            self._cancel_turn()
            if self.config.tts_engine == "off":
                return {"ok": False, "error": "The voice engine is set to off."}
            self._speak_only("All systems are operational.", show=False)
        return {"ok": True}

    def weather_for_page(self, force=False):
        try:
            self.weather(bool(force))
        except weather.WeatherError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True}

    def use_my_location(self):
        """The "Use my current location" button."""
        try:
            with self.location_lock:
                place = self.forecast.locate()
                self._remember_place(place)
            self.weather(True)
        except weather.WeatherError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "name": place.name, "area": place.area,
                "lat": place.latitude, "lon": place.longitude}

    def _remember_place(self, place):
        with self.lock:
            self.config.weather_name = place.name
            self.config.weather_lat = place.latitude
            self.config.weather_lon = place.longitude
            self.config.weather_set = True
            self._save()
        self.emit({"type": "settings", "settings": settings.public(self.config)})

    def _find_location(self):
        """On first use, look up where we are and keep it."""
        with self.location_lock:
            if not self.config.needs_location():
                return
            place = self.forecast.locate()
            self._remember_place(place)
        where = f"{place.name}, {place.area}" if place.area else place.name
        self.say_system(f"Weather location set to {where}, judged from your internet "
                        "connection. Change it in Settings if that is wrong.")

    # ======================= used by the tools =======================
    def weather(self, force=False, city=""):
        if city:  # somewhere else: show it, but keep the saved location
            data = self.forecast.forecast(self.forecast.search(city), force)
        else:
            self._find_location()
            data = self.forecast.get(self.config, force)
        self.emit({"type": "weather", "data": data, "home": not city})
        return data

    def show_panel(self, panel, date=""):
        self.emit({"type": "panel", "panel": panel, "date": date})

    def set_theme(self, color):
        with self.lock:
            self.config.accent = color
            self._save()
        self.emit({"type": "settings", "settings": settings.public(self.config)})

    def set_voice(self, enabled):
        with self.lock:
            if not enabled and self.config.tts_engine != "off":
                self.voice_before_mute = self.config.tts_engine
                self.config.tts_engine = "off"
            elif enabled and self.config.tts_engine == "off":
                self.config.tts_engine = self.voice_before_mute or "piper"
            self._save()
        self.emit({"type": "settings", "settings": settings.public(self.config)})

    def browser_changed(self):
        try:
            self.emit({"type": "browser", **self._frame()})
        except (BrowserError, OSError) as error:
            logging.warning("screenshot failed: %s", error)

    def activity(self, name, args):
        if name in TOOL_LABELS:
            detail = args.get("query") or args.get("url") or ""
            self.say_system(f"{TOOL_LABELS[name]} {str(detail)[:80]}".strip() + "...")

    def confirm(self, question, cancel=None, timeout=60):
        """Ask the person on screen. No answer means no."""
        with self.lock:
            self.question_count += 1
            key = self.question_count
            slot = self.questions[key] = [threading.Event(), False]
        self.emit({"type": "confirm", "id": key, "question": question})
        end = time.monotonic() + timeout
        while not slot[0].wait(0.2):
            if time.monotonic() > end or (cancel is not None and cancel.is_set()):
                break
        with self.lock:
            self.questions.pop(key, None)
        self.emit({"type": "confirm_close", "id": key})
        return slot[1]

    def answer(self, key, yes):
        slot = self.questions.get(key)
        if slot:
            slot[1] = yes is True
            slot[0].set()

    # ======================= events =======================
    def say_system(self, text, level="info"):
        self.emit({"type": "system", "text": text, "level": level})

    def _level(self, value):
        self.emit({"type": "level", "value": round(value, 3)})

    def _set_state(self, state):
        self.state = state
        self.emit({"type": "state", "state": state})

    def _data_changed(self, kind):
        self.emit({"type": "data", "kind": kind, "items": self.store.items(kind)})

    def _timers_changed(self):
        self.emit({"type": "timers", "items": self.timers.items()})

    def _timer_done(self, label):
        message = f"Your {label} is finished, {self.config.user_title}."
        if "timer" not in label.lower():
            message = f"Your timer for {label} is finished, {self.config.user_title}."
        self.emit({"type": "alarm", "text": message})
        with self.lock:
            if self.turn is None and self.ptt is None:
                self._speak_only(message)
            else:
                self.say_system(message)

    # ======================= conversation =======================
    @staticmethod
    def _both(config):
        """Ask both models? Pointless without a Groq key if Ollama was chosen anyway."""
        return config.parallel_brains and bool(config.api_key("groq")
                                               or config.llm_provider == "groq")

    def _client(self, config):
        if self._both(config):
            return brain.RaceClient(self.groq, self.ollama, self.say_system)
        return self.groq if config.llm_provider == "groq" else self.ollama

    def submit(self, text):
        with self.lock:
            self._cancel_turn()
            self.emit({"type": "user", "text": text})
            result = commands.handle(text, self.config)
            if result:
                if result.action == "stop":
                    return
                if result.action == "clear":
                    self.history.clear()
                    self.emit({"type": "clear"})
                if not result.tool:
                    self._speak_only(result.reply)
                    return
            turn = self.turn = Turn()
            self._set_state("thinking")
            config = copy.deepcopy(self.config)
            if result:
                threading.Thread(target=self._run_command, args=(turn, config, result),
                                 daemon=True).start()
                return
            self.history.append({"role": "user", "content": text})
            del self.history[:-HISTORY_LIMIT]
            turn.model = True
            if config.llm_provider == "ollama" or self._both(config):
                self.used_local_model = True
            threading.Thread(target=self._think,
                             args=(turn, config, copy.deepcopy(self.history)),
                             daemon=True).start()

    def _run_command(self, turn, config, result):
        """A built in command that uses an app tool (no AI model needed)."""
        name, args = result.tool
        outcome = self.toolbox.execute(turn.session, name, args)
        failed = outcome.startswith("Error:")
        with self.lock:
            if self.turn is not turn:
                return
            self.turn = None
            if failed:
                self._speak_only(outcome[7:])
            else:
                self._speak_only(outcome if result.speak_result else result.reply)

    def _speak_only(self, text, show=True):
        turn = self.turn = Turn()
        if show:
            self.emit({"type": "reply", "id": turn.id, "text": text})
        config = copy.deepcopy(self.config)

        def work():
            try:
                if config.tts_engine != "off":
                    self._speaking(turn)
                self.voice.speak(text, config, turn.cancel,
                                 lambda m: self.say_system(m, "error"))
            except Exception as error:
                logging.exception("speech failed")
                self.say_system(str(error), "error")
            finally:
                self._done(turn)

        threading.Thread(target=work, daemon=True).start()

    def _speaking(self, turn):
        with self.lock:
            if turn is self.turn:
                self._set_state("speaking")

    def _token(self, turn, text):
        with self.lock:
            if turn is not self.turn:
                return
            if not turn.reply:
                text = text.lstrip()
            if text:
                turn.reply += text
                self.emit({"type": "reply", "id": turn.id, "text": text})

    def _think(self, turn, config, history):
        """Worker: stream the model's reply, run tools, and speak sentence by sentence."""
        sentences = queue.Queue()

        def talk():
            broken, warned = False, set()

            def warn(message):
                if message not in warned:
                    warned.add(message)
                    self.say_system(message, "error")

            while (sentence := sentences.get()) is not None:
                spoken = brain.clean_for_speech(sentence)
                if broken or turn.cancel.is_set() or not spoken or config.tts_engine == "off":
                    continue
                try:
                    self._speaking(turn)
                    self.voice.speak(spoken, config, turn.cancel, warn)
                except Exception as error:
                    logging.exception("speech failed")
                    self.say_system(str(error), "error")
                    broken = True

        talker = threading.Thread(target=talk, daemon=True)
        talker.start()
        code = brain.BlockFilter("```", "```", " The code is on screen.\n")
        splitter = brain.SentenceSplitter()

        def on_text(piece):
            self._token(turn, piece)
            for sentence in splitter.feed(code.feed(piece)):
                sentences.put(sentence)

        def run_tool(name, args):
            result = self.toolbox.execute(turn.session, name, args)
            with self.lock:
                if turn is self.turn:
                    self._set_state("thinking")
            return result

        try:
            brain.run_agent(self._client(config), config, history, tools.SCHEMA, run_tool,
                            turn.cancel, on_text)
            for sentence in splitter.feed(code.flush()) + splitter.flush():
                sentences.put(sentence)
        except brain.LLMError as error:
            self._failed(turn, str(error))
        except Exception as error:
            logging.exception("model request failed")
            self._failed(turn, f"Something went wrong: {error}")
        finally:
            sentences.put(None)
            talker.join()
            self._done(turn)

    def _failed(self, turn, message):
        with self.lock:
            if turn is not self.turn:
                return
            self.say_system(message, "error")
            if not turn.reply and self.history and self.history[-1]["role"] == "user":
                self.history.pop()

    def _done(self, turn):
        with self.lock:
            if turn is self.turn:
                self._finish_turn()

    def _finish_turn(self):
        turn, self.turn = self.turn, None
        # Only answers to model requests belong in the model's memory.
        if turn and turn.model and turn.reply and self.history \
                and self.history[-1]["role"] == "user":
            self.history.append({"role": "assistant", "content": turn.reply})
        self.muted_until = time.monotonic() + 0.6
        self._set_state("listening" if self.ptt else "idle")

    def _cancel_turn(self):
        if self.turn:
            self.turn.cancel.set()
            self._finish_turn()

    # ======================= push to talk =======================
    def talk(self):
        with self.lock:
            if self.ptt:
                self.ptt[1].set()  # second press: finish recording now
                return
            self._cancel_turn()
            if self.wake_stop:  # the microphone is already open
                threading.Thread(target=self._wake_up, args=(self.wake_stop,),
                                 daemon=True).start()
                return
            self.ptt = (threading.Event(), threading.Event())
            self.emit({"type": "talk", "recording": True})
            self._set_state("listening")
            threading.Thread(target=self._record, args=(self.ptt, copy.deepcopy(self.config)),
                             daemon=True).start()

    def _record(self, ptt, config):
        stop, finish = ptt
        text = None
        try:
            audio = speech.record_once(config.mic_threshold, stop, finish,
                                       on_level=self._level)
            if stop.is_set():
                return
            if audio is None:
                self.say_system("I didn't hear anything. Lower the mic threshold in "
                                "Settings if this keeps happening.")
                return
            with self.lock:
                if ptt is self.ptt:
                    self._set_state("thinking")
            text = self.ears.transcribe(audio, config,
                                        lambda m: self.say_system(m, "error"))
            if not text:
                self.say_system("I couldn't make out any words.")
        except Exception as error:
            logging.exception("listening failed")
            self.say_system(str(error), "error")
        finally:
            with self.lock:
                if ptt is self.ptt:
                    self._end_ptt()
                    self._set_state("idle")
                    if text:
                        self.submit(text)

    def _end_ptt(self):
        if self.ptt:
            self.ptt[0].set()
            self.ptt = None
            self.emit({"type": "talk", "recording": False})

    # ======================= wake word =======================
    def _start_wake(self):
        self._stop_wake()
        if self.ptt:
            self._end_ptt()
            self._set_state("idle")
        self.wake_stop = threading.Event()
        self.emit({"type": "wake", "enabled": True})
        word = self.config.wake_word.title()
        self.say_system(f"Say \"{word}\" or \"Hey {word}\", wait for the sound, then ask.")
        if self.config.stt_engine == "groq" and not self.ears.local_ready(self.config):
            self.say_system("Heads up: while Wake word is on, everything the microphone "
                            "picks up is sent to Groq. To spot the wake word on this PC "
                            "instead, run setup.ps1 -SkipModel.", "error")
        threading.Thread(target=self._wake_loop,
                         args=(self.wake_stop, copy.deepcopy(self.config)),
                         daemon=True).start()

    def _stop_wake(self):
        if self.wake_stop:
            self.wake_stop.set()
        self.wake_stop = None
        if self.armed_until:
            self.armed_until = 0.0
            self._set_state("idle")

    def _wake_loop(self, stop, config):
        def muted():
            return self.turn is not None or time.monotonic() < self.muted_until
        failures = 0
        try:
            for audio in speech.listen_forever(config.mic_threshold, stop, muted):
                began = time.monotonic() - len(audio) / speech.SAMPLE_RATE
                try:
                    text = self._wake_text(audio, config, began)
                    failures = 0
                except speech.SpeechError as error:
                    failures += 1
                    if failures >= 3:
                        raise
                    self.say_system(str(error), "error")
                    continue
                if text and not stop.is_set() and not muted():
                    self._overheard(stop, text, began)
        except Exception as error:
            logging.exception("wake word listening failed")
            with self.lock:
                if stop is self.wake_stop:
                    self._stop_wake()
                    self.emit({"type": "wake", "enabled": False})
                    self.say_system(str(error), "error")

    def _wake_text(self, audio, config, began=None):
        """Words from one overheard sentence.

        With Groq chosen and a local model present, the wake word is spotted on this PC
        and only speech meant for JARVIS is sent to Groq.
        """
        if config.stt_engine == "groq" and self.ears.local_ready(config) \
                and not self._is_armed(began):
            if commands.find_wake(self.ears.local(audio, config), config.wake_word) is None:
                return ""
        return self.ears.transcribe(audio, config,
                                    lambda m: self.say_system(m, "error"))

    def _is_armed(self, began=None):
        """Was JARVIS waiting for a question when this speech began?"""
        return (time.monotonic() if began is None else began) <= self.armed_until

    def _chime(self):
        if self.config.wake_chime:
            try:
                self.voice.play_chime()
            except Exception:
                logging.exception("could not play the listening sound")

    def _wake_up(self, source):
        """Play the listening sound, then treat the next sentence as the question."""
        with self.lock:
            if source is not self.wake_stop:
                return
            self.armed_until = 0.0
            self.muted_until = time.monotonic() + 5  # do not record our own sound
            self._set_state("listening")
        self._chime()  # outside the lock: it takes a moment
        with self.lock:
            if source is not self.wake_stop or self.turn:
                return
            now = time.monotonic()
            self.muted_until = now + 0.15
            self.armed_until = now + LISTEN_SECONDS
        timer = threading.Timer(LISTEN_SECONDS + 3, self._stop_waiting, [self.armed_until])
        timer.daemon = True
        timer.start()

    def _stop_waiting(self, deadline):
        """Nobody asked anything: go back to waiting for the wake word."""
        with self.lock:
            if self.armed_until == deadline and not self.turn and not self.ptt:
                self.armed_until = 0.0
                self._set_state("idle")

    def _overheard(self, source, text, began=None):
        with self.lock:
            if source is not self.wake_stop or self.turn:
                return
            rest = commands.find_wake(text, self.config.wake_word)
            woken = rest is not None
            if not woken:
                if not self._is_armed(began):
                    return  # not talking to JARVIS
                rest = text
            self.armed_until = 0.0
        if rest == "":  # just "Jarvis": make the sound and wait for the question
            self._wake_up(source)
            return
        if woken:
            self._chime()  # "Jarvis, what's the time" all in one go
        with self.lock:
            if source is self.wake_stop and not self.turn:
                self.submit(rest)

    # ======================= other =======================
    def stop_all(self):
        with self.lock:
            self._end_ptt()
            self.armed_until = 0.0
            self._cancel_turn()
            self._set_state("idle")

    def _check_brain(self):
        config = copy.deepcopy(self.config)

        def work():
            if self._both(config):
                groq, ollama = self.groq.problem(config), self.ollama.problem(config)
                if not groq and not ollama:
                    self.say_system(f"Brain connected: {config.groq_model} (Groq), with "
                                    f"{config.model} (Ollama) as backup.")
                elif not groq:
                    self.say_system(f"Brain connected: {config.groq_model} (Groq). No Ollama "
                                    f"backup right now. {ollama}")
                elif not ollama:
                    self.say_system(f"{groq} Ollama will answer instead.", "error")
                else:
                    self.say_system(f"Groq: {groq} Ollama: {ollama}", "error")
                return
            use_groq = config.llm_provider == "groq"
            problem = (self.groq if use_groq else self.ollama).problem(config)
            if problem:
                self.say_system(problem, "error")
            else:
                model = config.groq_model if use_groq else config.model
                self.say_system(f"Brain connected: {model} ({config.llm_provider}).")

        threading.Thread(target=work, daemon=True).start()

    def _save(self):
        try:
            settings.save(self.config)
            return True
        except OSError as error:
            self.say_system(f"Could not save settings: {error}", "error")
            return False

    def close(self):
        with self.lock:
            self._stop_wake()
            self.stop_all()
        self.timers.stop_all()
        if self.used_local_model:
            self.ollama.unload(self.config)  # give the RAM back straight away
        self.browser.close()
        self.browser.proxy.stop()
