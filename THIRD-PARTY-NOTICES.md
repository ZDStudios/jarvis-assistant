# Third party software

JARVIS is licensed under GPL-3.0 (see `LICENSE`). The released `Jarvis.exe` bundles the
software below, each under its own licence. Versions are the ones in `requirements.txt`
and `vendor/package.json`; their full licence texts and source code are at these links.

| Component | Licence | Source |
|---|---|---|
| Python | PSF License | https://github.com/python/cpython |
| Piper (`piper-tts`) | GPL-3.0-or-later | https://github.com/OHF-Voice/piper1-gpl |
| eSpeak NG (inside Piper) | GPL-3.0-or-later | https://github.com/espeak-ng/espeak-ng |
| PyAV | BSD-3-Clause | https://github.com/PyAV-Org/PyAV |
| FFmpeg libraries (inside PyAV) | LGPL / GPL | https://ffmpeg.org/download.html and https://github.com/PyAV-Org/pyav-ffmpeg |
| faster-whisper | MIT | https://github.com/SYSTRAN/faster-whisper |
| Silero VAD (inside faster-whisper) | MIT | https://github.com/snakers4/silero-vad |
| CTranslate2 | MIT | https://github.com/OpenNMT/CTranslate2 |
| ONNX Runtime | MIT | https://github.com/microsoft/onnxruntime |
| Tokenizers | Apache-2.0 | https://github.com/huggingface/tokenizers |
| huggingface_hub | Apache-2.0 | https://github.com/huggingface/huggingface_hub |
| NumPy | BSD-3-Clause and others | https://github.com/numpy/numpy |
| Requests | Apache-2.0 | https://github.com/psf/requests |
| python-sounddevice | MIT | https://github.com/spatialaudio/python-sounddevice |
| PortAudio (inside sounddevice) | MIT | https://github.com/PortAudio/portaudio |
| pywebview | BSD-3-Clause | https://github.com/r0x0r/pywebview |
| Python.NET | MIT | https://github.com/pythonnet/pythonnet |
| Microsoft Edge WebView2 loader | Microsoft licence | https://developer.microsoft.com/microsoft-edge/webview2/ |
| agent-browser | Apache-2.0 | https://github.com/vercel-labs/agent-browser |
| PyInstaller bootloader | GPL-2.0 with exception | https://github.com/pyinstaller/pyinstaller |

Smaller libraries that these depend on are included under their own licences.

Not bundled: speech models, Piper voices, Ollama and AI models. Check their licences when
you download them. Online services (Groq, Fish Audio, ElevenLabs, Cartesia, Open-Meteo)
have their own terms. Weather data by Open-Meteo.com, CC BY 4.0.
