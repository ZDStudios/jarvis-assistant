"""Microphone capture, local speech to text, and text to speech.

Heavy libraries are imported only when first used so the app starts quickly and
uses little memory until you actually talk to it.
"""
import collections
import io
import logging
import threading
import wave

import numpy as np
import requests

import config as settings

SAMPLE_RATE = 16000
BLOCK = 1600            # 0.1 seconds
CLOUD_RATE = 24000


class SpeechError(Exception):
    pass


# --------------------------------------------------------------------------
# Listening
# --------------------------------------------------------------------------
class UtteranceDetector:
    """Simple volume based detector for where a spoken sentence starts and ends."""

    def __init__(self, threshold=0.012, silence_s=1.0, max_s=25.0, min_voiced=3):
        self.threshold = threshold
        self.silence_blocks = int(silence_s * 10)
        self.max_blocks = int(max_s * 10)
        self.min_voiced = min_voiced  # loud blocks needed, so clicks are ignored
        self.noise = 0.0
        self.reset()

    def reset(self):
        self.preroll = collections.deque(maxlen=4)
        self.blocks = []
        self.recording = False
        self.voiced = 0
        self.quiet = 0

    def feed(self, block):
        """Take 0.1 s of int16 audio. Return a whole utterance once it ends."""
        level = float(np.sqrt(np.mean((block.astype(np.float32) / 32768.0) ** 2)))
        loud = level > max(self.threshold, self.noise * 2.5)
        if not self.recording:
            if loud:
                self.recording = True
                self.blocks = list(self.preroll) + [block]
                self.voiced, self.quiet = 1, 0
            else:
                self.preroll.append(block)
                self.noise = 0.9 * self.noise + 0.1 * level
            return None
        self.blocks.append(block)
        if loud:
            self.voiced += 1
            self.quiet = 0
        else:
            self.quiet += 1
        if self.quiet >= self.silence_blocks or len(self.blocks) >= self.max_blocks:
            audio = np.concatenate(self.blocks) if self.voiced >= self.min_voiced else None
            self.reset()
            return audio
        return None


def _open_microphone():
    try:
        import sounddevice as sd
        stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                blocksize=BLOCK)
        stream.start()
        return stream
    except Exception as error:
        raise SpeechError(
            "Could not open the microphone. Check Windows Settings > Privacy & security > "
            f"Microphone and your default input device. ({error})") from error


def record_once(threshold, stop, finish, start_timeout=8.0, on_level=lambda level: None):
    """Push to talk: record one sentence. Returns None if cancelled or silent."""
    detector = UtteranceDetector(threshold)
    everything = []
    stream = _open_microphone()
    try:
        while not stop.is_set():
            data, _ = stream.read(BLOCK)
            block = data[:, 0].copy()
            everything.append(block)
            on_level(loudness(block))
            audio = detector.feed(block)
            if audio is not None:
                return audio
            if finish.is_set():  # user pressed the button again: use all of it
                return np.concatenate(everything)
            if not detector.recording and len(everything) >= start_timeout * 10:
                return None
        return None
    finally:
        stream.close()


def listen_forever(threshold, stop, muted):
    """Wake word mode: yield every utterance until stopped."""
    # a short pause ends a sentence, and a quick "Jarvis" is long enough to count
    detector = UtteranceDetector(threshold, silence_s=0.7, min_voiced=2)
    stream = _open_microphone()
    try:
        while not stop.is_set():
            data, _ = stream.read(BLOCK)
            if muted():  # do not let JARVIS hear itself
                detector.reset()
                continue
            audio = detector.feed(data[:, 0].copy())
            if audio is not None:
                yield audio
    finally:
        stream.close()


GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"


def wav_bytes(audio) -> bytes:
    """16 kHz mono int16 samples as a WAV file in memory."""
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(audio.astype(np.int16).tobytes())
    return buffer.getvalue()


class Transcriber:
    """Speech to text: Whisper on this PC (faster-whisper) or Groq's online Whisper."""

    def __init__(self, groq_url=GROQ_STT_URL):
        self.groq_url = groq_url
        self.http = requests.Session()
        self._model = None
        self._name = None
        self._lock = threading.Lock()

    @staticmethod
    def local_ready(config) -> bool:
        return (settings.MODELS_DIR / f"whisper-{config.whisper_model}" / "model.bin").exists()

    def transcribe(self, audio, config, warn=lambda message: None) -> str:
        """Use the engine chosen in Settings. Groq falls back to local if it can."""
        if config.stt_engine == "groq":
            try:
                return self.groq(audio, config)
            except SpeechError as error:
                if not self.local_ready(config):
                    raise
                warn(f"{error} Using Whisper on this PC instead.")
        return self.local(audio, config)

    def groq(self, audio, config) -> str:
        # Whisper invents words for silence, so do not send audio with nothing in it.
        if not audio.size or int(np.abs(audio.astype(np.int32)).max()) < 300:
            return ""
        key = config.api_key("groq")
        if not key:
            raise SpeechError("Groq speech-to-text needs a Groq API key. Add one in Settings.")
        try:
            response = self.http.post(
                self.groq_url, headers={"Authorization": f"Bearer {key}"},
                files={"file": ("speech.wav", wav_bytes(audio), "audio/wav")},
                data={"model": config.groq_stt_model, "language": "en",
                      "response_format": "verbose_json", "temperature": "0"},
                timeout=(8, 30))
            if response.status_code == 401:
                raise SpeechError("Groq rejected the API key. Check it in Settings.")
            if response.status_code == 429:
                raise SpeechError("Groq speech-to-text rate limit reached.")
            if response.status_code != 200:
                raise SpeechError(f"Groq speech-to-text error {response.status_code}: "
                                  f"{response.text[:200]}")
            reply = response.json()
            segments = reply.get("segments")
            if segments is None:
                return str(reply.get("text", "")).strip()
            return " ".join(str(s.get("text", "")).strip() for s in segments
                            if s.get("no_speech_prob", 0) < 0.8).strip()
        except (requests.RequestException, ValueError) as error:
            raise SpeechError(f"Could not reach Groq speech-to-text. {error}") from error

    def local(self, audio, config) -> str:
        name = config.whisper_model
        with self._lock:
            if self._model is None or self._name != name:
                self._model = None
                if not self.local_ready(config):
                    raise SpeechError(
                        f"Speech model '{name}' is not downloaded. Run setup.ps1 "
                        f"-Whisper {name}, or choose Groq speech-to-text in Settings.")
                from faster_whisper import WhisperModel
                self._model = WhisperModel(
                    str(settings.MODELS_DIR / f"whisper-{name}"), device="cpu",
                    compute_type="int8", cpu_threads=4, local_files_only=True)
                self._name = name
            segments, _ = self._model.transcribe(
                audio.astype(np.float32) / 32768.0,
                language="en", beam_size=1, vad_filter=True,
                condition_on_previous_text=False, hotwords=config.wake_word)
            return " ".join(s.text.strip() for s in segments
                            if s.no_speech_prob < 0.8).strip()


# --------------------------------------------------------------------------
# Speaking
# --------------------------------------------------------------------------
def elevenlabs_request(config, text):
    key = config.api_key("elevenlabs")
    if not key:
        raise SpeechError("No ElevenLabs API key. Add one in Settings.")
    return {
        "url": "https://api.elevenlabs.io/v1/text-to-speech/"
               f"{requests.utils.quote(config.elevenlabs_voice.strip(), safe='')}/stream",
        "params": {"output_format": f"pcm_{CLOUD_RATE}"},
        "headers": {"xi-api-key": key},
        "json": {"text": text, "model_id": config.elevenlabs_model},
    }


def cartesia_request(config, text):
    key = config.api_key("cartesia")
    if not key:
        raise SpeechError("No Cartesia API key. Add one in Settings.")
    return {
        "url": "https://api.cartesia.ai/tts/bytes",
        "headers": {"Authorization": f"Bearer {key}", "Cartesia-Version": "2026-08-14"},
        "json": {
            "model_id": config.cartesia_model,
            "transcript": text,
            "voice": {"id": config.cartesia_voice.strip()},
            "output_format": {"container": "raw", "encoding": "pcm_s16le",
                              "sample_rate": CLOUD_RATE},
        },
    }


def fish_request(config, text):
    key = config.api_key("fish")
    if not key:
        raise SpeechError("No Fish Audio API key. Add one in Settings.")
    return {
        "url": "https://api.fish.audio/v1/tts",
        "headers": {"Authorization": f"Bearer {key}", "model": config.fish_model},
        "json": {"text": text, "reference_id": config.fish_voice.strip(),
                 "format": "pcm", "sample_rate": CLOUD_RATE, "latency": "balanced"},
    }


CLOUD = {"fish": fish_request, "elevenlabs": elevenlabs_request,
         "cartesia": cartesia_request}
LABELS = {"fish": "Fish Audio", "elevenlabs": "ElevenLabs", "cartesia": "Cartesia"}


def loudness(data) -> float:
    """0..1 volume of 16 bit audio, used to animate the interface."""
    samples = np.frombuffer(data, dtype=np.int16).astype(np.float32)
    if not samples.size:
        return 0.0
    return min(1.0, float(np.sqrt(np.mean(samples ** 2))) / 8000.0)


def whole_samples(chunks):
    """Network chunks can split a 16 bit sample in half; re-join them."""
    spare = b""
    for chunk in chunks:
        data = spare + chunk
        cut = len(data) - len(data) % 2
        spare = data[cut:]
        if cut:
            yield data[:cut]


def chime(rate=CLOUD_RATE) -> bytes:
    """The "do-do" that means "I'm listening": two quick rising, shimmering notes."""
    def note(frequency, seconds, level):
        t = np.arange(int(rate * seconds)) / rate
        rise = frequency * (1 + 0.025 * np.minimum(t / 0.05, 1))  # slight upward bend
        phase = 2 * np.pi * np.cumsum(rise) / rate
        tone = (np.sin(phase) + 0.35 * np.sin(2 * phase) + 0.2 * np.sin(3.01 * phase)
                + 0.15 * np.sin(1.006 * phase))
        shape = np.minimum(t / 0.006, 1) * np.exp(-t * 4.5 / seconds) \
            * np.minimum((seconds - t) / 0.012, 1)
        return tone * shape * level

    sound = np.concatenate([note(587.33, 0.11, 0.8), np.zeros(int(rate * 0.025)),
                            note(880.0, 0.24, 1.0)])
    echo = int(rate * 0.075)
    sound = np.concatenate([sound, np.zeros(echo)])
    sound[echo:] += 0.22 * sound[:-echo].copy()
    sound *= 0.32 / np.max(np.abs(sound))
    return (sound * 32767).astype(np.int16).tobytes()


class Speaker:
    def __init__(self):
        self.http = requests.Session()
        self._voice = None
        self._voice_name = None
        self._lock = threading.Lock()  # one voice at a time
        self.on_level = lambda level: None

    def play_chime(self):
        """Does not wait for the voice lock, so it is instant."""
        self._play(CLOUD_RATE, [chime()], threading.Event())

    def speak(self, text, config, cancel, warn=lambda message: None):
        engine = config.tts_engine
        if engine == "off" or not text:
            return
        with self._lock:
            if cancel.is_set():
                return
            if engine in CLOUD:
                played = []
                try:
                    self._play(CLOUD_RATE, self._cloud(engine, config, text), cancel, played)
                    return
                except Exception as error:
                    logging.warning("%s voice failed: %s", engine, error)
                    warn(f"{LABELS[engine]} voice failed, using the local Piper voice. {error}")
                    if played:  # do not repeat a half spoken sentence
                        return
            self._piper(config, text, cancel)

    def _cloud(self, engine, config, text):
        request = CLOUD[engine](config, text)
        with self.http.post(stream=True, timeout=(5, 30), **request) as response:
            if response.status_code != 200:
                raise SpeechError(f"HTTP {response.status_code}: {response.text[:200]}")
            yield from whole_samples(response.iter_content(4096))

    def _piper(self, config, text, cancel):
        name = config.piper_voice
        if self._voice is None or self._voice_name != name:
            model = settings.VOICES_DIR / f"{name}.onnx"
            if not model.exists() or not model.with_name(model.name + ".json").exists():
                raise SpeechError(f"Piper voice '{name}' is not downloaded. Run setup.ps1 "
                                  f"-Voice {name} (see README).")
            from piper import PiperVoice
            self._voice = PiperVoice.load(model)
            self._voice_name = name
        for chunk in self._voice.synthesize(text):
            if cancel.is_set():
                return
            self._play(chunk.sample_rate, [chunk.audio_int16_bytes], cancel)

    def _play(self, rate, chunks, cancel, played=None):
        import sounddevice as sd
        stream = None
        try:
            for data in chunks:
                if stream is None:
                    stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16")
                    stream.start()
                for offset in range(0, len(data), 4096):  # small writes so Stop is quick
                    if cancel.is_set():
                        stream.abort()
                        return
                    block = data[offset:offset + 4096]
                    self.on_level(loudness(block))
                    stream.write(block)
                    if played is not None and not played:
                        played.append(True)
            if stream is not None:
                stream.stop()  # waits for buffered audio to finish
        finally:
            self.on_level(0.0)
            if stream is not None:
                stream.close()
