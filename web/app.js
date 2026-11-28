"use strict";
// The window's script. All text from Python or the web is inserted with textContent.

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

const data = { settings: {}, tasks: [], events: [], notes: [], timers: [] };
let panel = "home", level = 0, shownLevel = 0, recording = false;
let webOpen = false, webBusy = 0, settingsDirty = false, confirmId = null;
const pad = n => String(n).padStart(2, "0");
const iso = d => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
let selectedDay = iso(new Date()), shownMonth = new Date(new Date().getFullYear(), new Date().getMonth(), 1);
const api = () => window.pywebview.api;

// ------------------------------------------------------------ sounds
let audio = null;
function blip(freq = 660, length = .07, type = "square", volume = .025) {
  if (!data.settings.ui_sounds) return;
  try {
    audio = audio || new AudioContext();
    if (audio.state === "suspended") audio.resume();
    const osc = audio.createOscillator(), gain = audio.createGain(), t = audio.currentTime;
    osc.type = type;
    osc.frequency.setValueAtTime(freq, t);
    osc.frequency.exponentialRampToValueAtTime(freq * 1.7, t + length);
    gain.gain.setValueAtTime(volume, t);
    gain.gain.exponentialRampToValueAtTime(.0001, t + length);
    osc.connect(gain).connect(audio.destination);
    osc.start(t);
    osc.stop(t + length);
  } catch (_) { /* sound is optional */ }
}

let toastTimer = 0;
function toast(text, kind = "") {
  const box = $("#toast");
  box.textContent = text;
  box.className = kind;
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.hidden = true), kind === "alarm" ? 9000 : 4000);
}

// ------------------------------------------------------------ panels
function showPanel(name, date) {
  if (!$("#p-" + name)) return;
  if (date) {
    selectedDay = date;
    shownMonth = new Date(+date.slice(0, 4), +date.slice(5, 7) - 1, 1);
    renderCalendar();
  }
  if (name !== panel) {
    panel = name;
    $$(".panel").forEach(p => p.classList.toggle("active", p.id === "p-" + name));
    $$("#rail button").forEach(b => b.classList.toggle("active", b.dataset.panel === name));
    blip(440);
    if (name === "settings" && !settingsDirty) renderSettings();
    if (name === "browser" && webOpen) web("refresh");
  }
}

async function edit(action, args) {
  const result = await api().edit(action, args);
  if (!result.ok) toast(result.error, "error");
  return result.ok;
}

const removeButton = (action, id) =>
  el("button", { className: "x", type: "button", title: "Delete", textContent: "✕",
                 onclick: () => edit(action, { id }) });
const emptyRow = text => el("li", { className: "empty", textContent: text });

function dayLabel(date) {
  const d = new Date(date + "T00:00");
  return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" });
}

// ------------------------------------------------------------ rendering
function renderTasks() {
  const list = $("#task-list");
  const sorted = [...data.tasks].sort((a, b) => a.done - b.done);
  list.replaceChildren(...sorted.map(t => {
    const box = el("input", { type: "checkbox", checked: t.done, ariaLabel: "Done",
                              onchange: e => edit("toggle_task", { id: t.id, done: e.target.checked }) });
    return el("li", { className: t.done ? "done" : "" }, box, el("span", { textContent: t.text }),
              el("small", { textContent: t.due ? "due " + dayLabel(t.due) : "" }), removeButton("delete_tasks", t.id));
  }));
  if (!sorted.length) list.append(emptyRow("Nothing to do. Add a task or ask JARVIS."));
  const open = data.tasks.filter(t => !t.done);
  $("#badge-tasks").textContent = open.length || "";
  $("#home-tasks").replaceChildren(...open.slice(0, 4).map(t => el("li", { textContent: t.text })));
  if (!open.length) $("#home-tasks").append(emptyRow("All clear"));
}

function renderCalendar() {
  const grid = $("#cal-grid"), today = iso(new Date());
  $("#cal-title").textContent = shownMonth.toLocaleDateString(undefined, { month: "long", year: "numeric" });
  const cells = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"].map(d => el("div", { className: "dow", textContent: d }));
  const start = new Date(shownMonth);
  start.setDate(1 - ((start.getDay() + 6) % 7));
  for (let i = 0; i < 42; i++) {
    const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i), key = iso(day);
    const found = data.events.filter(e => e.date === key);
    const cell = el("button", { type: "button", onclick: () => { selectedDay = key; renderCalendar(); blip(520, .04); } },
                    el("span", { textContent: day.getDate() }),
                    ...found.slice(0, 2).map(e => el("em", { textContent: "● " + e.title })));
    if (day.getMonth() !== shownMonth.getMonth()) cell.classList.add("other");
    if (key === today) cell.classList.add("today");
    if (key === selectedDay) cell.classList.add("selected");
    cells.push(cell);
  }
  grid.replaceChildren(...cells);
  $("#cal-day").textContent = dayLabel(selectedDay);
  const dayEvents = data.events.filter(e => e.date === selectedDay);
  $("#cal-events").replaceChildren(...dayEvents.map(e => el("li", {},
    el("small", { textContent: e.time || "all day" }), el("span", { textContent: e.title }), removeButton("delete_events", e.id))));
  if (!dayEvents.length) $("#cal-events").append(emptyRow("No events"));
  const next = data.events.filter(e => e.date >= today).slice(0, 4);
  $("#home-events").replaceChildren(...next.map(e => el("li", { textContent: `${dayLabel(e.date)} ${e.time}  ${e.title}` })));
  if (!next.length) $("#home-events").append(emptyRow("Nothing scheduled"));
}

function renderNotes() {
  if (document.activeElement && document.activeElement.closest("#note-list")) return; // don't overwrite typing
  $("#note-list").replaceChildren(...[...data.notes].reverse().map(n => el("div", { className: "note" },
    el("textarea", { value: n.text, maxLength: 5000, onchange: e => edit("edit_note", { id: n.id, text: e.target.value }) }),
    removeButton("delete_notes", n.id))));
  if (!data.notes.length) $("#note-list").append(el("p", { className: "empty", textContent: "No notes yet." }));
}

function remaining(ends) {
  const s = Math.max(0, Math.ceil(ends - Date.now() / 1000));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return (h ? h + ":" : "") + pad(m) + ":" + pad(s % 60);
}

function renderTimers() {
  $("#timer-list").replaceChildren(...data.timers.map(t => el("div", { className: "timer" },
    el("b", { textContent: remaining(t.ends) }), el("span", { textContent: t.label }), removeButton("cancel_timer", t.id))));
  if (!data.timers.length) $("#timer-list").append(el("p", { className: "empty", textContent: "No timers running." }));
  $("#home-timers").replaceChildren(...data.timers.slice(0, 4).map(t => el("li", { textContent: `${remaining(t.ends)}  ${t.label}` })));
  if (!data.timers.length) $("#home-timers").append(emptyRow("None running"));
  $("#badge-timers").textContent = data.timers.length || "";
}

function tick() {
  const now = new Date(), time = `${pad(now.getHours())}:${pad(now.getMinutes())}`;
  $("#big-clock").textContent = time;
  $("#chip-clock").textContent = `${time}:${pad(now.getSeconds())}`;
  $("#big-date").textContent = now.toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  const h = now.getHours(), part = h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
  $("#greeting").textContent = `${part}, ${data.settings.user_title || "sir"}. All systems ready.`;
  if (data.timers.length) renderTimers();
}

// ------------------------------------------------------------ weather
function renderWeather(w, isHome) {
  const now = w.now, today = w.days[0], deg = "°";
  if (isHome !== false) { // the home card always shows your own location
    $("#home-place").textContent = w.place + " weather";
    $("#home-wx-icon").textContent = now.icon;
    $("#home-wx-temp").textContent = now.temp + deg;
    $("#home-wx-text").textContent = `${now.text}, ${today.low}${deg} to ${today.high}${deg}`;
  }
  $("#wx-place").textContent = w.place;
  $("#wx-status").textContent = `Updated ${now.time} local time`;
  $("#wx-icon").textContent = now.icon;
  $("#wx-temp").textContent = now.temp + deg + "C";
  $("#wx-text").textContent = now.text;
  $("#wx-feels").textContent = `Feels like ${now.feels}${deg}`;
  const stats = [["Wind", `${now.wind} km/h ${now.direction}`], ["Humidity", now.humidity + "%"],
    ["Rain today", (today.rain ?? "-") + "%"], ["UV index", today.uv ?? "-"], ["Sunrise", today.sunrise], ["Sunset", today.sunset]];
  $("#wx-stats").replaceChildren(...stats.map(([name, value]) =>
    el("article", { className: "card stat" }, el("h3", { textContent: name }), el("b", { textContent: value }))));
  $("#wx-days").replaceChildren(...w.days.map((d, i) => el("div", { className: "day", title: d.text },
    el("em", { textContent: i ? new Date(d.date + "T00:00").toLocaleDateString(undefined, { weekday: "short" }) : "Today" }),
    el("span", { textContent: d.icon }), el("b", { textContent: `${d.high}${deg}` }),
    el("small", { textContent: `low ${d.low}${deg}` }), el("small", { textContent: `rain ${d.rain ?? "-"}%` }))));
}

async function loadWeather(force) {
  const result = await api().weather(!!force);
  if (!result.ok) {
    $("#wx-status").textContent = result.error;
    $("#home-wx-text").textContent = result.error;
  }
}

async function useMyLocation() {
  settingsStatus("Finding your location...");
  const result = await api().use_my_location();
  if (!result.ok) return settingsStatus(result.error, true);
  const found = { weather_name: result.name, weather_lat: result.lat, weather_lon: result.lon };
  Object.assign(data.settings, found);
  for (const [name, value] of Object.entries(found)) $("#s-" + name).value = value;
  settingsStatus(`Weather location saved: ${result.name}${result.area ? ", " + result.area : ""}.`);
}

// ------------------------------------------------------------ chat
function addMessage(kind, text, id) {
  const log = $("#log");
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
  let node = id !== undefined ? $(`.msg[data-turn="${id}"]`, log) : null;
  if (node) node.textContent += text;
  else {
    node = el("div", { className: "msg " + kind, textContent: text });
    if (id !== undefined) node.dataset.turn = id;
    log.append(node);
    while (log.children.length > 200) log.firstChild.remove();
  }
  if (atEnd || kind === "user") log.scrollTop = log.scrollHeight;
}

// ------------------------------------------------------------ browser
function showFrame(frame) {
  if (frame.open === undefined) return;
  webOpen = frame.open;
  const img = $("#web-view");
  if (frame.open && frame.image) img.src = frame.image;
  img.hidden = !frame.open;
  $("#web-empty").hidden = frame.open;
  if (document.activeElement !== $("#web-address"))
    $("#web-address").value = frame.open && frame.url !== "about:blank" ? frame.url : "";
  img.title = frame.title || "";
  $("#chip-browser").textContent = frame.open ? "ACTIVE" : "STANDBY";
}

async function web(action, args) {
  const quiet = action === "refresh";
  if (quiet && webBusy) return;
  webBusy++;
  if (!quiet && action !== "close") $("#web-busy").hidden = false;
  try {
    const result = await api().browser(action, args || {});
    showFrame(result);
    if (!result.ok && !quiet) toast(result.error, "error");
  } finally {
    if (--webBusy === 0) $("#web-busy").hidden = true;
  }
}

// ------------------------------------------------------------ settings
const GROUPS = [
  ["Personality", [
    ["user_title", "Call me", "title"],
    ["custom_prompt", "System prompt (your instructions)", "prompt"],
  ]],
  ["AI brain", [
    ["parallel_brains", "Ask Groq and Ollama together", "check"],
    ["groq_wait", "Seconds to wait for Groq", "number"],
    ["llm_provider", "Run the AI with", "select", [["ollama", "Ollama - on this PC"], ["groq", "Groq - online API"]]],
    ["model", "Ollama model", "text", ["qwen3:8b", "qwen3:4b", "qwen3:1.7b"]],
    ["ollama_url", "Ollama address", "text"],
    ["num_ctx", "Context size (uses RAM)", "number"],
    ["keep_alive", "Keep model loaded", "text", ["0", "1m", "5m", "30m"]],
    ["groq_model", "Groq model", "text", ["openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"]],
  ]],
  ["API keys", [
    ["groq_key", "Groq", "secret"],
    ["fish_key", "Fish Audio", "secret"],
    ["elevenlabs_key", "ElevenLabs", "secret"],
    ["cartesia_key", "Cartesia", "secret"],
  ]],
  ["Voice", [
    ["tts_engine", "Voice engine", "select", [["fish", "Fish Audio - online"], ["piper", "Piper - on this PC"],
      ["elevenlabs", "ElevenLabs - online"], ["cartesia", "Cartesia - online"], ["off", "Off"]]],
    ["fish_voice", "Fish Audio voice ID", "text"],
    ["fish_model", "Fish Audio model", "text", ["s2.1-pro-free", "s2.1-pro", "s2-pro", "s1"]],
    ["elevenlabs_voice", "ElevenLabs voice ID", "text"],
    ["elevenlabs_model", "ElevenLabs model", "text"],
    ["cartesia_voice", "Cartesia voice ID", "text"],
    ["cartesia_model", "Cartesia model", "text"],
    ["piper_voice", "Piper voice", "text"],
  ]],
  ["Listening", [
    ["stt_engine", "Speech-to-text", "select", [["local", "Whisper - on this PC"], ["groq", "Groq - online (uses the Groq key)"]]],
    ["groq_stt_model", "Groq speech model", "select", [["whisper-large-v3-turbo", "Whisper Large v3 Turbo - faster"],
      ["whisper-large-v3", "Whisper Large v3 - more accurate"]]],
    ["whisper_model", "Local Whisper model", "text", ["tiny.en", "base.en", "small.en"]],
    ["wake_word", "Wake word", "text"],
    ["wake_chime", "Sound when it starts listening", "check"],
    ["mic_threshold", "Mic threshold", "number"],
  ]],
  ["Weather", [
    ["weather_name", "City (type one, then Save)", "text"],
    ["weather_lat", "Latitude", "number"],
    ["weather_lon", "Longitude", "number"],
  ]],
  ["Look and sound", [
    ["accent", "Accent colour", "select", [["cyan", "Cyan"], ["green", "Green"], ["amber", "Amber"], ["red", "Red"], ["violet", "Violet"]]],
    ["ui_effects", "Animations and effects", "check"],
    ["ui_sounds", "Interface sounds", "check"],
  ]],
  ["Web browser", [
    ["confirm_web", "Ask before risky web actions", "check"],
    ["browser_path", "Edge / Chrome path (blank = auto)", "text"],
  ]],
  ["Open-program voice commands", [["apps", "name = program", "area"]]],
];

function control(name, label, type, options) {
  const value = data.settings[name], id = "s-" + name;
  const box = el("div", { className: "control" });
  if (type === "select") {
    box.append(el("select", { id, name }, ...options.map(([v, t]) => el("option", { value: v, textContent: t }))));
    box.firstChild.value = value;
  } else if (type === "check") {
    box.append(el("input", { id, name, type: "checkbox", checked: value }));
  } else if (type === "area") {
    box.append(el("textarea", { id, name, rows: 7, value, spellcheck: false }));
  } else if (type === "prompt") {
    box.append(el("textarea", { id, name, rows: 5, value, maxLength: 1500,
      placeholder: "For example: Be sarcastic. Keep every answer to one sentence. I am studying chemistry." }));
  } else if (type === "title") {
    // a drop-down for the usual choices, plus a box for anything else
    const preset = ["sir", "ma'am"].find(p => p === value.toLowerCase());
    const own = el("input", { id: id + "-custom", name, value, maxLength: 40, hidden: !!preset,
      placeholder: "e.g. boss, captain, your name", ariaLabel: "Custom name" });
    const pick = el("select", { id }, ...[["sir", "Sir"], ["ma'am", "Ma'am"], ["custom", "Custom..."]]
      .map(([v, t]) => el("option", { value: v, textContent: t })));
    pick.value = preset || "custom";
    pick.onchange = () => {
      const custom = pick.value === "custom";
      own.hidden = !custom;
      own.value = custom ? "" : pick.value;
      if (custom) own.focus();
    };
    box.append(pick, own);
  } else if (type === "secret") {
    const saved = data.settings[name + "_saved"];
    const input = el("input", { id, name, type: "password", autocomplete: "new-password",
      placeholder: saved ? "Saved - leave blank to keep it" : "Paste your API key" });
    box.append(input, el("button", { type: "button", textContent: "Show", onclick: e => {
      input.type = input.type === "password" ? "text" : "password";
      e.target.textContent = input.type === "password" ? "Show" : "Hide";
    } }));
    if (saved) box.append(el("label", { className: "inline" }, el("input", { type: "checkbox", name: name + "_clear" }), "Remove"));
  } else {
    const input = el("input", { id, name, type: type === "number" ? "number" : "text", value, spellcheck: false });
    if (type === "number") input.step = "any";
    box.append(input);
    if (options) {
      input.setAttribute("list", id + "-list");
      box.append(el("datalist", { id: id + "-list" }, ...options.map(o => el("option", { value: o }))));
    }
    if (name === "groq_model")
      box.append(el("button", { type: "button", textContent: "Load Groq models", onclick: loadGroqModels }));
  }
  return el("div", { className: "field" }, el("label", { htmlFor: id, textContent: label }), box);
}

function renderSettings() {
  $("#settings-fields").replaceChildren(...GROUPS.map(([title, fields]) => {
    const set = el("fieldset", {}, el("legend", { textContent: title }), ...fields.map(f => control(...f)));
    if (title === "Personality")
      set.append(el("p", { className: "hint", textContent: "The system prompt shapes the AI's answers (up to 1500 characters). Leave it empty for the normal JARVIS. Instant commands such as the time or the weather keep their set replies." }));
    if (title === "AI brain")
      set.append(el("p", { className: "hint", textContent: "Together (with a Groq key): every request goes to both at once. Groq's answer is used, and Ollama's if Groq fails; \"Run the AI with\" is then ignored. Your messages are sent to Groq, and Ollama needs its usual RAM. Turn this off to use only the one chosen below." }));
    if (title === "Listening")
      set.append(el("p", { className: "hint", textContent: "With Groq, your recorded speech is sent to Groq. With Wake word on, the local model (if downloaded) listens for the wake word first; without it, everything the mic picks up is sent." }));
    if (title === "Weather")
      set.append(el("div", { className: "row" }, el("button", { type: "button", textContent: "Use my current location", onclick: useMyLocation })),
        el("p", { className: "hint", textContent: "Found from your internet connection (using geojs.io or ipwho.is), so it is approximate and a VPN will change it. For another town, type it, for example \"Perth, Scotland\", and Save." }));
    if (title === "API keys")
      set.append(el("p", { className: "hint", textContent: "Keys are saved on this PC in %APPDATA%\\Jarvis\\config.json (not encrypted). Online services receive the text they need to answer or speak." }));
    return set;
  }));
  settingsDirty = false;
}

async function loadGroqModels() {
  settingsStatus("Asking Groq...");
  const result = await api().groq_models($("#s-groq_key").value);
  if (!result.ok) return settingsStatus(result.error, true);
  // A real dropdown, so every model is visible even with one already chosen.
  const old = $("#s-groq_model");
  const pick = el("select", { id: "s-groq_model", name: "groq_model" },
                  ...result.models.map(m => el("option", { value: m, textContent: m })));
  if (result.models.includes(old.value)) pick.value = old.value;
  old.replaceWith(pick);
  settingsDirty = true;
  settingsStatus(`${result.models.length} models found. Pick a chat model, then Save.`);
}

function settingsStatus(text, isError) {
  const box = $("#settings-status");
  box.textContent = text;
  box.classList.toggle("error", !!isError);
}

async function saveSettings() {
  const changes = {};
  for (const input of $$("#settings-form [name]"))
    changes[input.name] = input.type === "checkbox" ? input.checked : input.value;
  const dirtyBefore = settingsDirty;
  settingsDirty = false;
  const result = await api().save_settings(changes);
  if (!result.ok) { settingsDirty = dirtyBefore; settingsStatus(result.error, true); return false; }
  data.settings = (await api().boot()).settings;
  applySettings();
  renderSettings();
  loadWeather();
  settingsStatus("Saved.");
  blip(880, .12, "sine", .05);
  return true;
}

function applySettings() {
  const s = data.settings;
  document.body.dataset.accent = s.accent;
  document.body.classList.toggle("calm", !s.ui_effects);
  const both = s.parallel_brains && (s.groq_key_saved || s.llm_provider === "groq");
  $("#chip-brain").textContent = both ? "GROQ + OLLAMA"
    : s.llm_provider === "groq" ? "GROQ " + s.groq_model.split("/").pop() : s.model;
  $("#chip-voice").textContent = { fish: "FISH AUDIO", piper: "PIPER (LOCAL)", elevenlabs: "ELEVENLABS", cartesia: "CARTESIA", off: "MUTED" }[s.tts_engine];
  $("#chip-ears").textContent = s.stt_engine !== "groq" ? "LOCAL " + s.whisper_model
    : s.groq_stt_model.endsWith("turbo") ? "GROQ V3 TURBO" : "GROQ LARGE V3";
  $("#wake").checked = s.wake_enabled;
}

// ------------------------------------------------------------ events from Python
const handlers = {
  user: e => addMessage("user", e.text),
  reply: e => addMessage("reply", e.text, e.id),
  system: e => addMessage(e.level === "error" ? "error" : "system", e.text),
  clear: () => $("#log").replaceChildren(),
  state: e => {
    if (document.body.dataset.state !== e.state && e.state === "listening") blip(700, .14, "sine", .06);
    document.body.dataset.state = e.state;
    $("#state-label").textContent = { idle: "ONLINE", listening: "LISTENING", thinking: "PROCESSING", speaking: "SPEAKING" }[e.state];
  },
  level: e => (level = e.value),
  data: e => { data[e.kind] = e.items; ({ tasks: renderTasks, events: renderCalendar, notes: renderNotes })[e.kind](); },
  timers: e => { data.timers = e.items; renderTimers(); },
  alarm: e => { toast(e.text, "alarm"); [0, 250, 500].forEach(t => setTimeout(() => blip(980, .18, "square", .08), t)); },
  panel: e => showPanel(e.panel, e.date),
  weather: e => renderWeather(e.data, e.home),
  browser: e => showFrame(e),
  settings: e => { data.settings = e.settings; applySettings(); if (!settingsDirty) renderSettings(); },
  talk: e => {
    recording = e.recording;
    $("#talk").classList.toggle("recording", recording);
    $("#talk").firstChild.textContent = recording ? "Done " : "Talk ";
  },
  wake: e => ($("#wake").checked = e.enabled),
  confirm: e => { confirmId = e.id; $("#modal-text").textContent = e.question; $("#modal").hidden = false; $("#modal-no").focus(); blip(300, .2); },
  confirm_close: e => { if (confirmId === e.id) $("#modal").hidden = true; },
};
window.jarvis = {
  receive(batch) {
    for (const event of batch) {
      try { handlers[event.type]?.(event); } catch (error) { console.error(event.type, error); }
    }
  },
};

// ------------------------------------------------------------ reactor animation
const canvas = $("#reactor"), ctx = canvas.getContext("2d");
let angle = 0, last = 0;
function draw(time) {
  requestAnimationFrame(draw);
  const calm = !data.settings.ui_effects;
  if (document.hidden || time - last < (calm ? 100 : 33)) return;
  last = time;
  const size = canvas.clientWidth, ratio = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(size * ratio)) canvas.width = canvas.height = Math.round(size * ratio);
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, size, size);
  const state = document.body.dataset.state;
  const accent = getComputedStyle(document.body).getPropertyValue("--a").trim();
  const rgb = state === "listening" ? "80,255,154" : state === "thinking" ? "255,189,74" : accent;
  const speed = { idle: 1, listening: 2.2, thinking: 6, speaking: 2.6 }[state];
  shownLevel += (level - shownLevel) * .45;
  const energy = shownLevel + (state === "thinking" ? .25 : 0);
  angle += speed * .014 * (calm ? 2.5 : 1);
  const c = size / 2, R = size / 2 - 3;
  const colour = alpha => `rgba(${rgb},${alpha})`;

  const glow = ctx.createRadialGradient(c, c, 0, c, c, R);
  glow.addColorStop(0, colour(.55 + energy * .4));
  glow.addColorStop(.28, colour(.16 + energy * .25));
  glow.addColorStop(1, colour(0));
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, size, size);
  ctx.shadowColor = colour(1);

  const arc = (r, from, length, width, alpha) => {
    ctx.beginPath();
    ctx.arc(c, c, R * r, from, from + length);
    ctx.lineWidth = width;
    ctx.strokeStyle = colour(alpha);
    ctx.stroke();
  };
  ctx.shadowBlur = 0;
  for (let i = 0; i < 72; i++) arc(.97, angle * .25 + i * Math.PI / 36, .025, i % 6 ? 3 : 8, i % 6 ? .35 : .85);
  ctx.shadowBlur = calm ? 0 : 10;
  for (let i = 0; i < 3; i++) arc(.86, angle + i * 2.094, 1.25, 3, .9);
  for (let i = 0; i < 2; i++) arc(.8, -angle * 1.7 + i * Math.PI, .7, 1.5, .6);
  for (let i = 0; i < 10; i++) arc(.45, -angle * .8 + i * .628, .42, 7, .55);
  arc(.34, 0, 6.29, 2, .9);
  arc(.2 + energy * .07 + Math.sin(time / 420) * .012, 0, 6.29, 4, 1);

  // sound wave ring
  ctx.beginPath();
  for (let i = 0; i < 90; i++) {
    const a = i * Math.PI / 45;
    const wobble = Math.abs(Math.sin(i * 2.3 + time / 90) * Math.sin(i * .7 - time / 210));
    const inner = R * .55, outer = inner + 3 + wobble * R * (.04 + energy * .24);
    ctx.moveTo(c + Math.cos(a) * inner, c + Math.sin(a) * inner);
    ctx.lineTo(c + Math.cos(a) * outer, c + Math.sin(a) * outer);
  }
  ctx.lineWidth = 2;
  ctx.strokeStyle = colour(.8);
  ctx.stroke();

  // electric arcs
  if (!calm) {
    const bolts = Math.random() < .12 + energy ? 1 + Math.floor(energy * 5) : 0;
    for (let b = 0; b < bolts; b++) {
      let a = Math.random() * 6.28;
      ctx.beginPath();
      for (let r = .2; r <= .86; r += .11) {
        a += (Math.random() - .5) * .36;
        ctx[r === .2 ? "moveTo" : "lineTo"](c + Math.cos(a) * R * r, c + Math.sin(a) * R * r);
      }
      ctx.lineWidth = 1 + Math.random();
      ctx.strokeStyle = `rgba(235,252,255,${.35 + Math.random() * .55})`;
      ctx.stroke();
    }
  }
  ctx.shadowBlur = 0;
  ctx.fillStyle = "#fff";
  ctx.font = `600 ${Math.max(10, size * .065)}px Bahnschrift, sans-serif`;
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("J.A.R.V.I.S", c, c);
}

// ------------------------------------------------------------ wiring
function onSubmit(selector, action) {
  $(selector).addEventListener("submit", async event => {
    event.preventDefault();
    await action(event.target, Object.fromEntries(new FormData(event.target)));
  });
}
const addThen = (action, extra = () => ({})) => async (form, values) => {
  if (await edit(action, { ...values, ...extra() })) { form.reset(); blip(760); }
};

function wire() {
  $$("#rail button").forEach(b => (b.onclick = () => showPanel(b.dataset.panel)));
  $$("[data-open]").forEach(c => (c.onclick = () => showPanel(c.dataset.open)));
  $$(".suggest button").forEach(b => (b.onclick = () => api().send(b.textContent)));
  onSubmit("#say", () => {
    const input = $("#say-input"), text = input.value.trim();
    if (text) { input.value = ""; blip(600, .05); api().send(text); }
  });
  $("#talk").onclick = () => api().talk();
  $("#stop").onclick = () => api().stop();
  $("#wake").onchange = e => api().set_wake(e.target.checked);
  onSubmit("#task-form", addThen("add_task"));
  onSubmit("#event-form", addThen("add_event", () => ({ date: selectedDay })));
  onSubmit("#note-form", addThen("add_note"));
  onSubmit("#timer-form", addThen("start_timer"));
  const month = step => { shownMonth = new Date(shownMonth.getFullYear(), shownMonth.getMonth() + step, 1); renderCalendar(); };
  $("#cal-prev").onclick = () => month(-1);
  $("#cal-next").onclick = () => month(1);
  $("#cal-today").onclick = () => showPanel("calendar", iso(new Date()));

  $("#wx-refresh").onclick = () => loadWeather(true);

  onSubmit("#web-form", () => { const text = $("#web-address").value; $("#web-address").blur(); return web("go", { text }); });
  $$("[data-web]").forEach(b => (b.onclick = () => web(b.dataset.web)));
  $$("[data-key]").forEach(b => (b.onclick = () => web("key", { key: b.dataset.key })));
  onSubmit("#web-type", async () => {
    const input = $("#web-text"), text = input.value;
    input.value = "";
    await web(text ? "type" : "key", text ? { text } : { key: "Enter" });
  });
  $("#web-view").onclick = e => {
    const img = e.target, box = img.getBoundingClientRect();
    web("click", { x: (e.clientX - box.left) * img.naturalWidth / box.width, y: (e.clientY - box.top) * img.naturalHeight / box.height });
  };
  let lastScroll = 0;
  $("#web-view").addEventListener("wheel", e => {
    e.preventDefault();
    if (Date.now() - lastScroll > 300 && !webBusy) { lastScroll = Date.now(); web("scroll", { direction: e.deltaY > 0 ? "down" : "up" }); }
  }, { passive: false });
  setInterval(() => { if (panel === "browser" && webOpen && !document.hidden) web("refresh"); }, 2500);

  $("#settings-form").addEventListener("input", () => { settingsDirty = true; settingsStatus("Unsaved changes"); });
  onSubmit("#settings-form", saveSettings);
  $("#test-voice").onclick = async () => {
    if (!(await saveSettings())) return;
    const result = await api().test_voice();
    if (!result.ok) settingsStatus(result.error, true);
  };

  const answer = yes => { $("#modal").hidden = true; api().answer(confirmId, yes); };
  $("#modal-yes").onclick = () => answer(true);
  $("#modal-no").onclick = () => answer(false);
  document.addEventListener("keydown", e => {
    if (e.key === "F2") { e.preventDefault(); api().talk(); }
    if (e.key === "Escape") { if (!$("#modal").hidden) answer(false); api().stop(); }
  });
  window.addEventListener("resize", () => ($("#log").scrollTop = $("#log").scrollHeight));
  // Dropping a link or file on the window must not navigate away from the app.
  ["dragover", "drop"].forEach(type => document.addEventListener(type, e => e.preventDefault()));
}

let booted = false;
async function boot() {
  if (booted) return;
  booted = true;
  wire();
  const initial = await api().boot();
  Object.assign(data, { settings: initial.settings, tasks: initial.tasks, events: initial.events, notes: initial.notes, timers: initial.timers });
  applySettings();
  renderTasks(); renderCalendar(); renderNotes(); renderTimers(); renderSettings(); tick();
  setInterval(tick, 1000);
  loadWeather();
  setInterval(loadWeather, 15 * 60 * 1000);
  $("#say-input").focus();
}
requestAnimationFrame(draw);
if (window.pywebview?.api?.boot) boot();
else window.addEventListener("pywebviewready", boot);
