"""Instant commands that work without any AI model, and wake word matching."""
import datetime
import os
import re
from typing import NamedTuple, Optional


class Result(NamedTuple):
    reply: str
    action: Optional[str] = None  # "clear" or "stop"
    tool: Optional[tuple] = None  # (tool name, arguments) to run inside the app
    speak_result: bool = False    # read out what the tool returned instead of reply


SITES = {"youtube": "youtube.com", "google": "google.com", "wikipedia": "wikipedia.org",
         "github": "github.com", "reddit": "reddit.com", "gmail": "mail.google.com"}

PANEL_WORDS = {
    "tasks": r"to ?do(?: list)?|todos?|tasks?(?: list)?",
    "calendar": r"calendar|schedule|diary",
    "browser": r"(?:mini |web )*browser",
    "notes": r"notes?",
    "timers": r"timers?",
    "settings": r"settings",
    "home": r"home(?: screen| page)?|dashboard|main screen",
}
SHOW = r"(?:open|show(?: me)?|pull up|bring up|display|go to|switch to)(?: up)?"
# words that show "weather for ..." is about a time, not a place
NOT_PLACES = {"tomorrow", "tonight", "today", "week", "weekend", "month", "morning",
              "afternoon", "evening", "night", "next", "later", "monday", "tuesday",
              "wednesday", "thursday", "friday", "saturday", "sunday", "days", "me"}


def normalise(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    text = " ".join(text.split())
    text = re.sub(r"^(?:(?:hey|ok|okay) )?jarvis ", "", text)
    text = re.sub(r"^(?:(?:can|could|would) you |please )+", "", text)
    return re.sub(r"(?: please| jarvis| for me)+$", "", text)


def original_words(text: str) -> str:
    """Like normalise but keeps capitals and punctuation, for names and addresses."""
    text = " ".join(text.replace("’", "'").split()).strip(" .!?,")
    text = re.sub(r"(?i)^(?:(?:hey|ok|okay)[ ,]+)?jarvis[ ,:]+", "", text)
    text = re.sub(r"(?i)^(?:(?:can|could|would) you |please )+", "", text)
    return re.sub(r"(?i)(?:[ ,]+(?:please|jarvis|for me))+$", "", text).strip(" .!?,")


def find_wake(text: str, word: str = "jarvis") -> Optional[str]:
    """Words after "Jarvis" or "Hey Jarvis", or None if it did not start that way.

    The wake word has to come first, so talking *about* Jarvis does not wake it.
    """
    variants = {word.lower().strip() or "jarvis"}
    if "jarvis" in variants:
        variants |= {"jervis", "jarvus", "javis", "jarves", "jarvice"}  # mishearings
    names = "|".join(map(re.escape, sorted(variants)))
    match = re.match(rf"\W*(?:(?:hey|hay|hi|hello|ok|okay|yo)\b\W*)?(?:{names})\b", text,
                     re.IGNORECASE)
    if not match:
        # Said on its own, speech to text may hear a breath as a small word first.
        alone = rf"\W*(?:in|a|ah|uh|um|oh|eh|and|aye)\W+(?:{names})\W*"
        return "" if re.fullmatch(alone, text, re.IGNORECASE) else None
    return text[match.end():].strip(" ,.!?:;-")


def _app_tool(words, title) -> Optional[Result]:
    def run(name, reply, **args):
        return Result(reply, tool=(name, args))

    flags = re.IGNORECASE
    # "search for X and tell me about it" needs the AI, so leave it to the model.
    follow_up = re.search(r"\b(and|then)\b.*\b(tell|summari[sz]e|read|explain|add|click)\b",
                          words, flags)
    match = re.fullmatch(r"(?:add|put) (.+?) (?:to|on|onto|in) (?:my |the )?"
                         r"(?:to[ -]?do|task)s?(?: list)?", words, flags) or \
        re.fullmatch(r"remind me to (.+)", words, flags)
    if match:
        return run("add_task", f"Added to your to-do list, {title}.", text=match[1])
    match = re.fullmatch(r"(?:(?:set|start) (?:a |an )?timer (?:for )?|time )"
                         r"(\d+(?:\.\d+)?) ?(second|sec|minute|min|hour)s?", words, flags)
    if match:
        scale = {"s": 1 / 60, "m": 1, "h": 60}[match[2][0].lower()]
        return run("start_timer", f"Timer set, {title}.", minutes=float(match[1]) * scale,
                   label=f"{match[1]} {match[2].lower()} timer")
    if follow_up:
        return None
    match = re.fullmatch(r"(?:search (?:the web|the internet|online|google|bing) for|"
                         r"search for|search up|google|web search(?: for)?) (.+)", words, flags)
    if match:
        return run("web_search", f"Searching now, {title}.", query=match[1])
    match = re.fullmatch(r"(?:open|go to|visit|show me|pull up)(?: the)?(?: website| site)? "
                         r"((?:https?://)?[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}(?:/\S*)?|"
                         + "|".join(SITES) + ")", words, flags)
    if match:
        target = SITES.get(match[1].lower(), match[1])
        return run("web_open", f"Opening {match[1]}, {title}.", url=target)
    return None


def handle(text, config, now=None, launch=None) -> Optional[Result]:
    """Return a Result if this is a built in command, else None (ask the model)."""
    said = normalise(text)
    now = now or datetime.datetime.now()
    title = config.user_title

    if said in ("stop", "stop talking", "be quiet", "quiet", "shut up", "cancel"):
        return Result("", "stop")
    if said in ("clear memory", "clear the conversation", "forget our conversation",
                "new conversation", "clear chat", "clear the chat"):
        return Result(f"Memory cleared, {title}.", "clear")
    if re.fullmatch(r"(?:what time is it|what's the time|what is the time|tell me the time)"
                    r"(?: now| right now)?", said):
        return Result(f"It is {now:%I:%M %p}, {title}.".replace("It is 0", "It is "))
    if re.fullmatch(r"(?:what's|what is) (?:the |today's )date(?: today)?|what day is (?:it|today)",
                    said):
        return Result(f"Today is {now:%A}, {now.day} {now:%B %Y}.")

    # Weather here, or "in <city>". Questions about other days go to the AI.
    match = re.fullmatch(rf"(?:(?:what's|what is|how's|how is|check|tell me|{SHOW}) )?"
                         rf"(?:the )?(?:weather|forecast)(?: like)?(?: forecast| report)?"
                         rf"(?: (?:today|now|right now|outside|here))*"
                         rf"(?: (?:in|at|for) ([a-z' ]+?))??"
                         rf"(?: (?:today|now|right now))*", said)
    if match:
        city = match[1] or ""
        if not set(city.split()) & NOT_PLACES:
            args = {"brief": True}
            if city and city != normalise(config.weather_name):
                args["city"] = city
            return Result("", tool=("get_weather", args), speak_result=True)

    for panel, words in PANEL_WORDS.items():
        if re.fullmatch(rf"{SHOW} (?:(?:the|my|a) )?(?:{words})(?: panel| screen)?", said):
            return Result(f"Right away, {title}.", tool=("show_panel", {"panel": panel}))
    if re.fullmatch(r"close (?:the )?(?:mini |web )*browser", said):
        return Result(f"Browser closed, {title}.", tool=("close_browser", {}))
    match = re.fullmatch(r"(?:change|set|switch|make) (?:the )?(?:theme|colou?r|accent)"
                         r"(?: colou?r)?(?: to)? (cyan|blue|green|amber|orange|red|violet|purple)",
                         said)
    if match:
        color = {"blue": "cyan", "orange": "amber", "purple": "violet"}.get(match[1], match[1])
        return Result(f"Theme updated, {title}.", tool=("set_theme", {"color": color}))

    match = re.fullmatch(r"(?:open|launch|start) (?:up )?(?:the |my )?(.+)", said)
    if match:
        apps = {name.lower(): target for name, target in config.apps.items()}
        name = match.group(1)
        if name in apps:
            try:
                (launch or os.startfile)(apps[name])
            except OSError as error:
                return Result(f"I could not open {name}. {error}")
            return Result(f"Opening {name}, {title}.")
    return _app_tool(original_words(text), title)
