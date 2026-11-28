<p align="center"><img src="assets/icon.png" width="110" alt="JARVIS icon"></p>

<h1 align="center">J.A.R.V.I.S. for Windows</h1>

<p align="center">A voice assistant with a holographic style interface that you build and run yourself.</p>

![JARVIS showing the local weather](docs/screenshot.png)

## What it does

- Talk or type to it, with push to talk (F2) or by saying "Jarvis" or "Hey Jarvis"
- Shows **weather** where you are, a **to-do list**, **calendar**, **notes** and **timers**
- Has a **mini web browser** the AI can use, in a limited sandbox
- Lets you choose its brain, ears and voice:

| Part | Choices |
|---|---|
| AI brain | **Groq** API (online) or **Ollama** with Qwen 3 8B (on your PC) |
| Speech to text | **Groq** Whisper Large v3 / Turbo, or Whisper on your PC |
| Voice | **Fish Audio**, ElevenLabs, Cartesia (online), or Piper (on your PC) |
| Weather | [Open-Meteo](https://open-meteo.com), no key needed |
| Web browser | [agent-browser](https://github.com/vercel-labs/agent-browser) with Microsoft Edge |

**No API keys are included.** You add your own inside the app.

---

## Quick start: download the app

No tools or commands needed.

1. Download **Jarvis.exe** from the
   [latest release](https://github.com/ZDStudios/jarvis-assistant/releases/latest).
2. Double click it. It takes a few seconds to open, because it unpacks itself each time.
   The exe is unsigned, so Windows may warn you: *More info* > *Run anyway*.
3. Add your own keys (see [Step 5](#step-5-add-your-keys)).

It is one file, so you can copy it to any 64 bit Windows 10 or 11 PC with Microsoft Edge.
Windows 11 has everything else built in. An older Windows 10 PC may need the free
[WebView2 runtime](https://developer.microsoft.com/microsoft-edge/webview2/).
Your keys, to-do list and settings stay on each PC and are **not** inside the exe.

## Setup for beginners (build it yourself)

You need Windows 10 or 11 (64 bit) with Microsoft Edge, a microphone, speakers, about
3 GB of free disk space and an internet connection. It takes about 15 minutes.

Do every command in **Windows PowerShell** (press the Windows key, type `PowerShell`,
press Enter). Paste one block at a time.

### Step 1: Install the free tools

```powershell
winget install -e --id Git.Git
```

```powershell
winget install -e --id Python.Python.3.13
```

```powershell
winget install -e --id OpenJS.NodeJS.LTS
```

Now **close PowerShell and open it again**, so it can find the new tools.

### Step 2: Download this project

```powershell
git clone https://github.com/ZDStudios/jarvis-assistant.git "$HOME\jarvis-assistant"
```

```powershell
cd "$HOME\jarvis-assistant"
```

### Step 3: Build the app

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

This downloads the libraries, runs the tests and creates the app. Wait for the line that
starts with `Built:`.

### Step 4: Start it

```powershell
.\dist\Jarvis.exe
```

Your app is the single file `dist\Jarvis.exe`. Copy it wherever you like. (Adding
`-Folder` to the build command makes a folder version that starts faster.)

### Step 5: Add your keys

1. **Groq** (brain and speech to text): sign up at https://console.groq.com and create an
   API key.
2. **Fish Audio** (voice): sign up at https://fish.audio and create an API key.
3. In JARVIS open **Settings**:
   - paste the keys under **API keys**
   - set **Run the AI with** to **Groq** (if you do not use Ollama, also untick
     **Ask Groq and Ollama together**)
   - set **Speech-to-text** to **Groq**
   - press **Save & test voice**

Want a different voice? Copy its voice ID from Fish Audio into **Fish Audio voice ID**.
Free tiers have limits and the services may change their terms.

That's it. Try saying **"What's the weather?"**

---

## Optional: run it on your own PC instead

**Local speech models** (about 200 MB). This adds Whisper and the Piper backup voice:

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1 -SkipModel
```

**Local AI with Ollama** needs about 7 GB of free RAM and 10 GB of disk. Install it, then
open a new PowerShell window in the project folder:

```powershell
winget install -e --id Ollama.Ollama
```

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

To stay on your PC, choose **Ollama**, **Whisper on this PC** and **Piper** in Settings
and untick **Ask Groq and Ollama together**. On a small PC use
`setup.ps1 -Model qwen3:4b -Whisper tiny.en` and select those names in Settings.

If you downloaded only the exe, get `setup.ps1` from this page for the local speech models.

## Backup brain: Groq and Ollama together

**Ask Groq and Ollama together** is on by default. When you have a Groq key, every request
goes to both at the same moment:

- **Groq's answer is used.** The Ollama request is then cancelled.
- If Groq reports an error, sends nothing, or has not started within
  *Seconds to wait for Groq* (default 10) while Ollama has, **Ollama's answer is used**.
  Ollama is already working, so you do not wait for it to start from scratch.
- Only the chosen answer can change anything in the app, so nothing happens twice.
- Without Ollama installed, Groq simply works alone.

Costs to know about: Ollama loads its model into RAM (about 6 GB for `qwen3:8b`) even
when Groq answers, and your messages go to Groq even if *Run the AI with* says Ollama.
Untick the setting to use just one. Without a Groq key, Ollama is used on its own.

## Using it

| Action | How |
|---|---|
| Type | Write in the box on the right and press Enter |
| Talk | **Talk** or F2, speak, then pause |
| Hands free | Turn on **Wake word**, say "Jarvis" or "Hey Jarvis" (see below) |
| Interrupt | **Stop** or Esc |

### The wake word

1. Turn on **Wake word** (bottom right).
2. Say **"Jarvis"** or **"Hey Jarvis"** and pause.
3. You hear a short two note sound and the reactor turns green: it is listening.
4. Ask your question. You have 8 seconds to start.

You can also say it in one go: "Hey Jarvis, set a timer for five minutes". The name has
to come **first**, so mentioning Jarvis in conversation does not wake it. Use headphones
if it hears other sounds. Switch the sound off in **Settings > Listening**.

### Instant commands (work without any AI)

- "what's the weather", "weather in Tokyo"
- "show my to do list", "open the calendar / notes / timers / browser / settings"
- "add buy milk to my to do list", "remind me to call Sam"
- "set a timer for 10 minutes"
- "search for space news", "go to wikipedia.org", "open youtube", "close the browser"
- "change the theme to red"
- "what time is it", "what's the date", "clear memory", "stop"
- "open notepad / calculator / paint / file explorer / task manager / windows settings"

Anything else goes to the AI, which can use the same tools: "Add a dentist appointment
next Friday at 3pm", "Will it rain this week?", "Search for today's space news and tell
me the headlines". AI models can make mistakes, so check the screen.

## Personality

In **Settings > Personality**:

- **Call me:** *Sir* (the default), *Ma'am*, or *Custom...* to type anything, such as a
  name or "boss".
- **System prompt:** your own instructions for the AI, for example "Be sarcastic and keep
  answers to one sentence" (up to 1500 characters). Leave it empty for the normal JARVIS.

The title is used everywhere. The system prompt changes AI answers only, not instant
commands such as the time or weather. It cannot give the AI new tools or switch off the
sandbox. Small local models may not follow it closely.

## Weather location

The first time it runs, JARVIS works out roughly where you are from your internet
connection and saves that as your weather location. It uses the free
[GeoJS](https://www.geojs.io) service, with [ipwho.is](https://ipwho.is) as a spare.
This is approximate, and a VPN will make it show the VPN's city.

To change it, open **Settings > Weather**:

- type a city (for example `Perth, Scotland`) and press **Save settings**, or
- press **Use my current location**.

It does not move by itself afterwards, so press that button if you travel.

## Privacy and keys

- Keys are saved **unencrypted** in `%APPDATA%\Jarvis\config.json` on your PC. They are
  not part of the project. Never share or upload that file.
- With the Groq brain, your messages and anything JARVIS reads for you (tasks, notes, web
  pages) are sent to Groq. With Groq speech to text, your recorded speech is sent to Groq.
- With an online voice, the reply text is sent to that company.
- On first run, GeoJS (or ipwho.is) is contacted to find your approximate location, which
  means that service sees your internet address. The weather request sends your
  coordinates, and any city you search for, to Open-Meteo.
- With **Ollama + local Whisper + Piper**, and **Ask Groq and Ollama together** switched
  off, your conversations stay on your PC.
- **Wake word with Groq:** if the local speech model is downloaded, "Jarvis" is detected
  on your PC first. If it is not, **everything the microphone picks up is sent to Groq**
  while Wake word is on.

## The sandbox

The AI can only use a fixed list of tools. It cannot run programs, open your files or
change your keys. The "open notepad" style commands only run from your own words.

The web browser is a separate hidden Edge with a temporary profile and none of your
logins. It can reach the public internet only, not your PC or home network. It asks you
before the AI clicks buttons such as *buy*, *send* or *delete*, or types into forms. That
check reads the button's label, so do not rely on it for anything important. After a
request reads a web page, the AI cannot read or delete your saved data in that request.

Web pages can contain text written to trick an AI. Do not sign in to important accounts
in this browser. This sandbox limits the tools; it is not a virtual machine.

## Troubleshooting

| Problem | Fix |
|---|---|
| `winget`, `git`, `py` or `npm` "is not recognized" | Close PowerShell and open it again. For winget, update *App Installer* in the Microsoft Store |
| Build fails with "path too long" | Clone into a shorter folder such as `C:\jarvis` |
| Build fails while replacing files | Close JARVIS first |
| "No Groq API key" or "rejected the API key" | Paste the key again in Settings and save |
| "Speech model / Piper voice is not downloaded" | Run `setup.ps1 -SkipModel`, or use Groq |
| "Ollama is not running" | Start Ollama, or switch to Groq |
| "I didn't hear anything" | Lower *Mic threshold* (0.005) and check the Windows default mic |
| Browser says "Chrome exited early" | Update to the latest code and rebuild. Do **not** add `--no-sandbox` |
| SmartScreen warns about the exe | It is unsigned: *More info* > *Run anyway* |
| Anything else | Read `%APPDATA%\Jarvis\jarvis.log` |

## How the code is laid out

| File | Contents |
|---|---|
| `web/` | the interface (HTML, CSS, JavaScript) |
| `main.py` | window, start up, build self test |
| `controller.py` | conversation, microphone, app state |
| `brain.py` | Ollama and Groq, tool calling |
| `tools.py` | what the AI is allowed to do |
| `browser.py`, `netguard.py` | sandbox browser |
| `speech.py` | speech to text and voices |
| `weather.py` | location and Open-Meteo weather |
| `commands.py` | instant commands and wake word |
| `store.py` | to-do, calendar, notes, timers |
| `config.py` | saved settings |
| `assets/` | app icon |
| `tests/` | tests that need no keys, AI model or microphone |

Run the tests after building with `.\.venv\Scripts\python.exe -m unittest discover -s tests`.

## Credits and licences

This project is free software under the **GNU General Public License v3.0**: see
[LICENSE](LICENSE). Software bundled in the exe is listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).

- Weather data by [Open-Meteo.com](https://open-meteo.com), CC BY 4.0. Its free service
  is for non-commercial use.
- [agent-browser](https://github.com/vercel-labs/agent-browser) by Vercel Labs, Apache-2.0.
- [Piper](https://github.com/OHF-Voice/piper1-gpl) is GPL-3.0. If you share a built app,
  the GPL requires you to offer its source code too.
- This is a fan project. It is not affiliated with or endorsed by Marvel.
