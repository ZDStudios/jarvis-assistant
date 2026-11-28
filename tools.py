"""Everything the AI model is allowed to do. Nothing here touches the PC itself.

Web pages are untrusted: text on a page could try to talk the model into doing
something. So within one request:
  * after reading the web, saved data cannot be read or deleted
  * if saved data was read and then the web, no further web actions are allowed
  * clicks that look like buying, sending or deleting, and form submissions, ask you first
"""
import datetime
import logging
import re

import weather
from browser import BrowserError
from store import StoreError

PANELS = ("home", "weather", "tasks", "calendar", "browser", "notes", "timers", "settings")
ACCENTS = ("cyan", "green", "amber", "red", "violet")
RISKY = re.compile(r"(?i)\b(buy|pay|order|checkout|check out|purchase|submit|send|post|publish|"
                   r"delete|remove|sign ?(in|up|out)|log ?(in|out)|register|subscribe|confirm|"
                   r"accept|agree|donate|download|install|transfer|book|reserve)\b")


def _tool(name, description, required=(), **properties):
    props = {}
    for key, spec in properties.items():
        if isinstance(spec, (list, tuple)):
            props[key] = {"type": "string", "enum": list(spec)}
        else:
            kind, _, detail = spec.partition(":")
            props[key] = {"type": kind}
            if detail:
                props[key]["description"] = detail
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props, "required": list(required)}}}


SCHEMA = [
    _tool("show_panel", "Show a screen in the app.", ["panel"], panel=PANELS),
    _tool("get_weather", "Current weather and 7 day forecast.", city="string:leave out for "
          "the user's own location"),
    _tool("add_task","Add a to-do item.", ["text"], text="string",
          due="string:optional date YYYY-MM-DD"),
    _tool("list_tasks", "Read the to-do list."),
    _tool("complete_task", "Tick off a to-do item.", ["task"], task="string:id or words"),
    _tool("delete_task", "Delete a to-do item.", ["task"], task="string:id or words"),
    _tool("add_event", "Add a calendar event.", ["title", "date"], title="string",
          date="string:YYYY-MM-DD", time="string:optional 24h HH:MM"),
    _tool("list_events", "Read upcoming calendar events."),
    _tool("delete_event", "Delete a calendar event.", ["event"], event="string:id or words"),
    _tool("add_note", "Save a note.", ["text"], text="string"),
    _tool("read_notes", "Read saved notes."),
    _tool("start_timer", "Start a countdown timer.", ["minutes"], minutes="number",
          label="string"),
    _tool("cancel_timer", "Cancel a timer.", timer="string:id or label"),
    _tool("web_search", "Search the internet and read the results.", ["query"], query="string"),
    _tool("web_open", "Open a web page in the in-app browser and read it.", ["url"],
          url="string"),
    _tool("web_read", "Read the current web page again."),
    _tool("web_click", "Click an element on the web page.", ["ref"],
          ref="string:element id such as e12"),
    _tool("web_type", "Type into a box on the web page.", ["ref", "text"], ref="string",
          text="string", submit="boolean:press Enter afterwards"),
    _tool("web_scroll", "Scroll the web page.", ["direction"], direction=("up", "down")),
    _tool("web_back", "Go back to the previous web page."),
    _tool("close_browser", "Close the web browser."),
    _tool("set_theme", "Change the app's accent colour.", ["color"], color=ACCENTS),
    _tool("set_voice", "Turn spoken replies on or off.", ["enabled"], enabled="boolean"),
]

READS_DATA = {"list_tasks", "list_events", "read_notes"}
DELETES = {"complete_task", "delete_task", "delete_event"}
WEB_READS = {"web_search", "web_open", "web_read", "web_click", "web_type", "web_scroll",
             "web_back"}
WEB_SENDS = {"web_search", "web_open", "web_click", "web_type"}


class Session:
    """What has happened so far while answering one request."""

    def __init__(self, cancel=None):
        self.cancel = cancel
        self.saw_web = False
        self.saw_data = False


class Toolbox:
    def __init__(self, store, timers, browser, app):
        """app provides: show_panel, set_theme, set_voice, browser_changed, confirm,
        activity, weather and a .config."""
        self.store, self.timers, self.browser, self.app = store, timers, browser, app

    def execute(self, session, name, args) -> str:
        handler = getattr(self, "_do_" + name, None)
        if handler is None or name not in {t["function"]["name"] for t in SCHEMA}:
            return f"Error: there is no tool called {name}."
        if session.saw_web and name in READS_DATA | DELETES:
            return ("Blocked for safety: saved data cannot be read or changed after reading "
                    "the web in the same request. Ask the user to request it separately.")
        if session.saw_web and session.saw_data and name in WEB_SENDS:
            return ("Blocked for safety: private data was read, so no more web actions in "
                    "this request.")
        if session.cancel is not None and session.cancel.is_set():
            return "Cancelled."
        self.app.activity(name, args)
        try:
            result = handler(session, args)
        except (StoreError, BrowserError, weather.WeatherError) as error:
            result = f"Error: {error}"
        except (KeyError, TypeError, ValueError) as error:
            result = f"Error: bad or missing argument ({error})."
        except Exception as error:
            logging.exception("tool %s failed", name)
            result = f"Error: {error}"
        if name in READS_DATA:
            session.saw_data = True
        if name in WEB_READS:
            session.saw_web = True
        return result

    # ---------------- screens ----------------
    def _do_show_panel(self, session, args):
        if args["panel"] not in PANELS:
            return f"Error: panels are {', '.join(PANELS)}."
        self.app.show_panel(args["panel"])
        return f"The {args['panel']} panel is on screen."

    def _do_set_theme(self, session, args):
        if args["color"] not in ACCENTS:
            return f"Error: colours are {', '.join(ACCENTS)}."
        self.app.set_theme(args["color"])
        return f"Theme changed to {args['color']}."

    def _do_set_voice(self, session, args):
        enabled = str(args["enabled"]).lower() in ("true", "1", "yes", "on")
        self.app.set_voice(enabled)
        return "Voice on." if enabled else "Voice off."

    def _do_get_weather(self, session, args):
        self.app.show_panel("weather")
        data = self.app.weather(city=str(args.get("city") or "").strip())
        # "brief" is used by the built in voice command, which reads the answer aloud
        return weather.summary(data) if args.get("brief") else weather.report(data)

    # ---------------- to-do, calendar, notes, timers ----------------
    def _do_add_task(self, session, args):
        item = self.store.add_task(args["text"], args.get("due"))
        self.app.show_panel("tasks")
        return f"Added task {item['id']}: {item['text']}"

    def _do_list_tasks(self, session, args):
        self.app.show_panel("tasks")
        lines = [f"{t['id']} [{'done' if t['done'] else 'open'}] {t['text']}"
                 + (f" (due {t['due']})" if t["due"] else "")
                 for t in self.store.items("tasks")[-40:]]
        return "\n".join(lines) or "The to-do list is empty."

    def _do_complete_task(self, session, args):
        item = self.store.set_done(args["task"])
        self.app.show_panel("tasks")
        return f"Completed: {item['text']}"

    def _do_delete_task(self, session, args):
        item = self.store.remove("tasks", args["task"])
        self.app.show_panel("tasks")
        return f"Deleted task: {item['text']}"

    def _do_add_event(self, session, args):
        item = self.store.add_event(args["title"], args["date"], args.get("time"))
        self.app.show_panel("calendar", item["date"])
        return f"Added event {item['id']}: {item['title']} on {item['date']} {item['time']}"

    def _do_list_events(self, session, args):
        self.app.show_panel("calendar")
        today = datetime.date.today().isoformat()
        lines = [f"{e['id']} {e['date']} {e['time']} {e['title']}"
                 for e in self.store.items("events") if e["date"] >= today][:30]
        return "\n".join(lines) or "No upcoming events."

    def _do_delete_event(self, session, args):
        item = self.store.remove("events", args["event"])
        self.app.show_panel("calendar", item["date"])
        return f"Deleted event: {item['title']}"

    def _do_add_note(self, session, args):
        self.store.add_note(args["text"])
        self.app.show_panel("notes")
        return "Note saved."

    def _do_read_notes(self, session, args):
        self.app.show_panel("notes")
        lines = [f"{n['id']}: {n['text'][:300]}" for n in self.store.items("notes")[-15:]]
        return "\n".join(lines) or "There are no notes."

    def _do_start_timer(self, session, args):
        self.timers.start(args["minutes"], args.get("label"))
        self.app.show_panel("timers")
        return "Timer started."

    def _do_cancel_timer(self, session, args):
        self.timers.cancel(args.get("timer"))
        return "Timer cancelled."

    # ---------------- web ----------------
    def _web(self, action):
        self.app.show_panel("browser")
        try:
            action()
        finally:
            self.app.browser_changed()
        return self.browser.read()

    def _do_web_search(self, session, args):
        return self._web(lambda: self.browser.search(args["query"]))

    def _do_web_open(self, session, args):
        return self._web(lambda: self.browser.open(args["url"]))

    def _do_web_read(self, session, args):
        return self._web(lambda: None)

    def _do_web_back(self, session, args):
        return self._web(lambda: self.browser.navigate("back"))

    def _do_web_scroll(self, session, args):
        self._web(lambda: self.browser.scroll(args.get("direction", "down")))
        return "Scrolled."

    def _do_web_click(self, session, args):
        ref, role, label = self.browser.element(args["ref"])
        if self.app.config.confirm_web and RISKY.search(label):
            if not self.app.confirm(f"JARVIS wants to click the {role} \"{label[:80]}\" on "
                                    f"{self.browser.url[:100]}", session.cancel):
                return "The user said no to that click."
        return self._web(lambda: self.browser.click_ref(ref))

    def _do_web_type(self, session, args):
        ref, role, label = self.browser.element(args["ref"])
        text = str(args["text"])
        submit = str(args.get("submit", False)).lower() in ("true", "1", "yes")
        searching = role == "searchbox" or "search" in label.lower()
        if self.app.config.confirm_web and not searching:
            question = (f"JARVIS wants to type \"{text[:200]}\" into \"{label[:60] or role}\" "
                        f"on {self.browser.url[:100]}"
                        + (" and press Enter" if submit else ""))
            if not self.app.confirm(question, session.cancel):
                return "The user said no to typing that."
        return self._web(lambda: self.browser.type_ref(ref, text, submit))

    def _do_close_browser(self, session, args):
        self.browser.close()
        self.app.browser_changed()
        return "Browser closed."
