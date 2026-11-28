"""Settings, stored in %APPDATA%\\Jarvis\\config.json."""
import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

APP_DIR = Path(os.environ.get("JARVIS_HOME")
               or Path(os.environ.get("APPDATA") or Path.home()) / "Jarvis")
MODELS_DIR = APP_DIR / "models"
VOICES_DIR = APP_DIR / "voices"
SANDBOX_DIR = APP_DIR / "sandbox"
CONFIG_FILE = APP_DIR / "config.json"
DATA_FILE = APP_DIR / "data.json"
LOG_FILE = APP_DIR / "jarvis.log"

# Programs the user may start by voice. The AI model can never launch these itself.
DEFAULT_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "task manager": "taskmgr.exe",
    "windows settings": "ms-settings:",
}

TEXT_LIMITS = {"user_title": 40, "custom_prompt": 1500}  # characters

OLD_DEFAULT_PLACE =("Perth", -31.9523, 115.8613)

SECRETS =("groq_key", "fish_key", "elevenlabs_key", "cartesia_key")
CHOICES = {
    "llm_provider": ("ollama", "groq"),
    "stt_engine": ("local", "groq"),
    "groq_stt_model": ("whisper-large-v3-turbo", "whisper-large-v3"),
    "tts_engine": ("fish", "piper", "elevenlabs", "cartesia", "off"),
    "accent": ("cyan", "green", "amber", "red", "violet"),
}
LIMITS = {"num_ctx": (2048, 40960), "mic_threshold": (0.001, 0.5),
          "weather_lat": (-90, 90), "weather_lon": (-180, 180), "groq_wait": (2, 60)}


@dataclass
class Config:
    # Brain. With parallel_brains on, each request goes to Groq and Ollama together;
    # Groq's answer is used and Ollama's is the backup.
    parallel_brains: bool = True
    groq_wait: float = 10.0
    llm_provider: str = "ollama"
    ollama_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:8b"
    num_ctx: int = 6144
    keep_alive: str = "5m"
    groq_key: str = ""
    groq_model: str = "openai/gpt-oss-20b"

    # Personality
    user_title: str = "sir"      # what JARVIS calls you: sir, ma'am or anything else
    custom_prompt: str = ""      # your own instructions for how the AI should behave

    # Speech to text: "local" Whisper on this PC, or Groq's online Whisper
    stt_engine: str = "local"
    groq_stt_model: str = "whisper-large-v3-turbo"
    whisper_model: str = "base.en"
    wake_enabled: bool = False
    wake_word: str = "jarvis"
    wake_chime: bool = True
    mic_threshold: float = 0.012

    # Text to speech
    tts_engine: str = "fish"
    fish_key: str = ""
    fish_voice: str = "29c31f6e158c4c8f84c14f9f3d8ba008"
    fish_model: str = "s2.1-pro-free"
    piper_voice: str = "en_GB-alan-medium"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = "JBFqnCBsd6RMkjVDRZzb"
    elevenlabs_model: str = "eleven_flash_v2_5"
    cartesia_key: str = ""
    cartesia_voice: str = "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4"
    cartesia_model: str = "sonic-3.6"

    # Weather (Open-Meteo, no key needed). Left blank, the location is found from the
    # internet connection the first time the app runs.
    weather_name: str = ""
    weather_lat: float = 0.0
    weather_lon: float = 0.0
    weather_set: bool = False  # True once a location has been found or chosen

    # Interface and browser
    accent: str = "cyan"
    ui_effects: bool = True
    ui_sounds: bool = True
    browser_path: str = ""
    confirm_web: bool = True

    # "open <name>" voice commands. Only names listed here can be launched.
    apps: dict = field(default_factory=lambda: dict(DEFAULT_APPS))

    def needs_location(self) -> bool:
        if self.weather_set:
            return False
        # Version 1.0 saved Perth for everyone, which was not a choice anybody made.
        return not self.weather_name.strip() or \
            (self.weather_name, self.weather_lat, self.weather_lon) == OLD_DEFAULT_PLACE

    def api_key(self, provider: str) -> str:
        """Key from settings, falling back to GROQ_API_KEY, FISH_API_KEY, etc."""
        saved = getattr(self, f"{provider}_key").strip()
        return saved or os.environ.get(f"{provider.upper()}_API_KEY", "").strip()


def load(path: Path = CONFIG_FILE) -> Config:
    config = Config()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return config
    except (OSError, ValueError):
        # Keep the unreadable file so a typo does not destroy saved keys.
        try:
            path.replace(path.with_suffix(".json.bad"))
        except OSError:
            pass
        return config
    if not isinstance(data, dict):
        return config
    for item in fields(Config):
        if item.name not in data:
            continue
        value, default = data[item.name], getattr(config, item.name)
        if isinstance(default, float) and type(value) is int:
            value = float(value)
        if type(value) is type(default):
            setattr(config, item.name, value)
    return config


def save(config: Config, path: Path = CONFIG_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(asdict(config), indent=2), encoding="utf-8")
    temp.replace(path)


def public(config: Config) -> dict:
    """Settings for the settings screen. Saved keys are never sent back to it."""
    data = asdict(config)
    for name in SECRETS:
        data[name + "_saved"] = bool(data.pop(name))
    data["apps"] = "\n".join(f"{k} = {v}" for k, v in config.apps.items())
    return data


def updated(config: Config, changes: dict) -> Config:
    """A validated copy of config with the settings screen's changes applied.

    A blank key field keeps the saved key; "<name>_clear" removes it.
    """
    result = Config(**asdict(config))
    for item in fields(Config):
        name = item.name
        if name in SECRETS:
            if changes.get(name + "_clear"):
                setattr(result, name, "")
            elif str(changes.get(name) or "").strip():
                setattr(result, name, str(changes[name]).strip())
            continue
        if name not in changes:
            continue
        value, kind = changes[name], type(getattr(result, name))
        label = name.replace("_", " ")
        if name == "apps":
            apps = {}
            for line in str(value).splitlines():
                if not line.strip():
                    continue
                key, sep, target = line.partition("=")
                if not sep or not key.strip() or not target.strip():
                    raise ValueError(f"App lines look like  name = program.  Problem: {line}")
                apps[key.strip().lower()] = target.strip()
            result.apps = apps
            continue
        if kind is bool:
            value = bool(value)
        else:
            try:
                value = kind(str(value).strip())
            except ValueError:
                raise ValueError(f"'{value}' is not a valid {label}.") from None
        if name == "user_title":
            value = " ".join(value.split()) or "sir"
        if name in TEXT_LIMITS and len(value) > TEXT_LIMITS[name]:
            raise ValueError(f"{label.capitalize()} can be at most {TEXT_LIMITS[name]} "
                             f"characters (it is {len(value)}).")
        if name in CHOICES and value not in CHOICES[name]:
            raise ValueError(f"Unknown {label}: {value}")
        if name in LIMITS and not LIMITS[name][0] <= value <= LIMITS[name][1]:
            low, high = LIMITS[name]
            raise ValueError(f"{label.capitalize()} must be between {low} and {high}.")
        setattr(result, name, value)
    return result
