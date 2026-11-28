"""To-do list, calendar and notes (saved to disk), and countdown timers."""
import datetime
import json
import logging
import threading
import time
from pathlib import Path

import config as settings

KINDS = ("tasks", "events", "notes")


class StoreError(Exception):
    pass


def _date(value):
    value = str(value or "").strip()
    try:
        return datetime.date.fromisoformat(value).isoformat()
    except ValueError:
        raise StoreError(f"'{value}' is not a date. Use YYYY-MM-DD.") from None


def _time(value):
    value = str(value or "").strip()
    if not value:
        return ""
    try:
        return datetime.datetime.strptime(value, "%H:%M").strftime("%H:%M")
    except ValueError:
        raise StoreError(f"'{value}' is not a time. Use 24 hour HH:MM.") from None


def _text(value, what, limit=2000):
    value = str(value or "").strip()
    if not value:
        raise StoreError(f"The {what} is empty.")
    return value[:limit]


class Store:
    def __init__(self, path: Path = None, on_change=lambda kind: None):
        self.path = path or settings.DATA_FILE
        self.on_change = on_change
        self.lock = threading.RLock()
        self.data = {kind: [] for kind in KINDS}
        self.next_id = 1
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            for kind in KINDS:
                self.data[kind] = [x for x in saved.get(kind, []) if isinstance(x, dict)]
            self.next_id = int(saved.get("next_id", 1))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError, TypeError):
            logging.exception("could not read saved data")
            try:
                self.path.replace(self.path.with_suffix(".json.bad"))
            except OSError:
                pass

    def items(self, kind):
        with self.lock:
            found = [dict(x) for x in self.data[kind]]
        if kind == "events":
            found.sort(key=lambda e: (e["date"], e.get("time", "")))
        return found

    def _commit(self, kind):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps({**self.data, "next_id": self.next_id}, indent=1),
                        encoding="utf-8")
        temp.replace(self.path)
        self.on_change(kind)

    def _add(self, kind, item):
        with self.lock:
            item["id"] = f"{kind[0]}{self.next_id}"
            self.next_id += 1
            self.data[kind].append(item)
            self._commit(kind)
            return dict(item)

    def add_task(self, text, due=""):
        return self._add("tasks", {"text": _text(text, "task", 300), "done": False,
                                   "due": _date(due) if due else ""})

    def add_event(self, title, date, at=""):
        return self._add("events", {"title": _text(title, "event", 300), "date": _date(date),
                                    "time": _time(at)})

    def add_note(self, text):
        return self._add("notes", {"text": _text(text, "note", 5000)})

    def find(self, kind, reference):
        """One item, by id or by words from its text."""
        reference = str(reference or "").strip().lower()
        if not reference:
            raise StoreError("Say which one.")
        key = "title" if kind == "events" else "text"
        with self.lock:
            for item in self.data[kind]:
                if item["id"] == reference:
                    return item
            matches = [x for x in self.data[kind] if x[key].lower() == reference] or \
                      [x for x in self.data[kind] if reference in x[key].lower()]
        if not matches:
            raise StoreError(f"Nothing in {kind} matches '{reference}'.")
        if len(matches) > 1:
            options = ", ".join(f"{x['id']} {x[key][:40]!r}" for x in matches[:6])
            raise StoreError(f"Several match: {options}. Use the id.")
        return matches[0]

    def set_done(self, reference, done=True):
        with self.lock:
            item = self.find("tasks", reference)
            item["done"] = bool(done)
            self._commit("tasks")
            return dict(item)

    def edit_note(self, reference, text):
        with self.lock:
            item = self.find("notes", reference)
            item["text"] = _text(text, "note", 5000)
            self._commit("notes")

    def remove(self, kind, reference):
        with self.lock:
            item = self.find(kind, reference)
            self.data[kind].remove(item)
            self._commit(kind)
            return dict(item)


class Timers:
    def __init__(self, on_change=lambda: None, on_done=lambda label: None):
        self.on_change, self.on_done = on_change, on_done
        self.lock = threading.Lock()
        self.active = {}
        self.count = 0

    def start(self, minutes, label=""):
        try:
            seconds = float(minutes) * 60
        except (TypeError, ValueError):
            raise StoreError("Give the timer length in minutes.") from None
        if not 1 <= seconds <= 24 * 3600:
            raise StoreError("Timers can be from 1 second to 24 hours.")
        with self.lock:
            self.count += 1
            key = f"c{self.count}"
            clock = threading.Timer(seconds, self._finish, [key])
            clock.daemon = True
            self.active[key] = {"id": key, "label": str(label or "").strip()[:80] or "Timer",
                                "ends": time.time() + seconds, "clock": clock}
            clock.start()
        self.on_change()
        return key

    def _finish(self, key):
        with self.lock:
            timer = self.active.pop(key, None)
        if timer:
            self.on_change()
            self.on_done(timer["label"])

    def cancel(self, reference=""):
        reference = str(reference or "").strip().lower()
        with self.lock:
            matches = [k for k, t in self.active.items()
                       if not reference or reference in (k, t["label"].lower())]
            if len(matches) != 1:
                raise StoreError("No timer matches." if not matches else
                                 "Several timers are running. Say which one.")
            self.active.pop(matches[0])["clock"].cancel()
        self.on_change()

    def items(self):
        with self.lock:
            return [{k: t[k] for k in ("id", "label", "ends")} for t in self.active.values()]

    def stop_all(self):
        with self.lock:
            for timer in self.active.values():
                timer["clock"].cancel()
            self.active.clear()
