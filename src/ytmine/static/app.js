"use strict";
/* ytmine frontend. Plain JS, no build step.
 *
 * Flow: load a URL -> server returns cleaned lines -> we render them and drive
 * the YouTube IFrame Player. A 100 ms timer finds the line for the current
 * playback time (same rule as line_index_at in subtitles.py) and highlights it.
 */

const $ = (id) => document.getElementById(id);

const LATE_WINDOW_MS = 1500; // "M" mines the previous line if the line changed this recently
const REPLAY_RECENT_MS = 8000; // "R" replays the last mined line if it was mined this recently
const LOOKAHEAD = 0.2; // seconds; highlight slightly early to hide player time jitter
const MAX_SPAN_LINES = 6; // same limit as the server (app.py)

const state = {
  lines: [],
  starts: [],
  lineEls: [],
  currentIdx: -1,
  selectedIdx: null, // line chosen by click / arrow keys; cleared when playback moves on
  span: null, // {from, to}: several lines picked with Shift+arrows, mined as one card
  willMineKey: "",
  videoId: null,
  statusBase: "",
  useLocal: false, // true when YouTube refuses to embed and we play our own audio copy
  lastChangeAt: -Infinity,
  seekGuardUntil: 0,
  autoScroll: true,
  target: null, // {idx, ti, text}: word picked as the cloze target
  lastMined: null, // {idx, at}
  cards: [], // every card the server listed, in all languages
  cardLang: null, // the language the cards panel shows
  editingId: null,
  deleting: new Set(), // cards waiting out their Undo before the server deletes them
  screenshotsOn: false,
  sessionAll: false,
  player: null,
  playerReady: false,
  pendingVideoId: null,
  highlighted: null,
  languages: [], // the languages the user mines, from /api/info
  lang: null, // language of the loaded video ("zh" or "ja")
  readingName: null, // "Pinyin" or "Furigana" for the loaded video
};

const READING_NAMES = { zh: "Pinyin", ja: "Furigana" };
const LANG_NAMES = { zh: "Chinese", ja: "Japanese" };

// ---------------------------------------------------------------- helpers

function toast(message, isError = false, action = null) {
  // In fullscreen only #stage is visible, so the message has to be drawn inside it.
  if (!action && (document.fullscreenElement || document.webkitFullscreenElement)) {
    overlay.toast(message, isError);
    return;
  }
  const el = $("toast");
  el.textContent = message;
  if (action) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = action.label;
    b.addEventListener("click", () => { action.run(); el.className = ""; });
    el.append(" ", b);
  }
  el.className = "show" + (isError ? " error" : "") + (action ? " has-action" : "");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (el.className = ""), isError || action ? 6000 : 2500);
}

async function api(path, options = {}) {
  const init = { ...options };
  if (init.body && typeof init.body !== "string") {
    init.body = JSON.stringify(init.body);
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch (e) {
    throw Object.assign(new Error("Could not reach the ytmine server. Is it still running?"), { status: 0 });
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = (data.error || `Request failed (${response.status})`) + (data.hint ? `\n${data.hint}` : "");
    throw Object.assign(new Error(message), { status: response.status, data });
  }
  return data;
}

// Anki furigana notation (" 昨日[きのう]は 何[なに]も") as ruby nodes. Built with DOM nodes only.
function rubyFromNotation(text) {
  const frag = document.createDocumentFragment();
  const pattern = / ?([^\s\[\]]+)\[([^\]]*)\]/g;
  let last = 0, m;
  while ((m = pattern.exec(text || ""))) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    const ruby = document.createElement("ruby");
    const rt = document.createElement("rt");
    rt.textContent = m[2];
    ruby.append(m[1], rt);
    frag.append(ruby);
    last = pattern.lastIndex;
  }
  if (last < (text || "").length) frag.append(text.slice(last));
  return frag;
}

// One <ruby> per piece that has a reading, for tokens with a 4th element (Japanese).
function appendWord(parent, token) {
  const [text, reading, , pieces] = token;
  if (Array.isArray(pieces)) {
    for (const [piece, ruby] of pieces) {
      if (!ruby) { parent.append(piece); continue; }
      const r = document.createElement("ruby");
      const rt = document.createElement("rt");
      rt.textContent = ruby;
      r.append(piece, rt);
      parent.append(r);
    }
  } else if (reading) {
    const r = document.createElement("ruby");
    const rt = document.createElement("rt");
    rt.textContent = reading;
    r.append(text, rt);
    parent.append(r);
  } else {
    parent.append(text);
  }
}

// The header toggle's name: the loaded video's, else what the chosen languages need.
function updateReadingLabel() {
  let name = state.readingName;
  if (!name) {
    const langs = state.languages;
    name = langs.length === 1 && READING_NAMES[langs[0]] ? READING_NAMES[langs[0]] : "Readings";
  }
  $("reading-name").textContent = name;
  $("pinyin-label").title = `Show ${name.toLowerCase()} above the words, on the video and in the transcript`;
}

// Called by the setup dialog and Settings when the chosen languages change.
function onLanguagesChanged(languages) {
  state.languages = languages;
  updateReadingLabel();
  if (state.editingId === null) renderCards(); // the language switch may have to appear or go
}

function formatTime(seconds) {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function store(key, value) {
  try { localStorage.setItem(key, value); } catch (e) { /* storage may be blocked */ }
}
function recall(key) {
  try { return localStorage.getItem(key); } catch (e) { return null; }
}

// ---------------------------------------------------------------- YouTube player

function loadYouTubeApi() {
  if (window.YT && window.YT.Player) return;
  if (document.getElementById("yt-api")) return;
  const tag = document.createElement("script");
  tag.id = "yt-api";
  tag.src = "https://www.youtube.com/iframe_api";
  document.head.appendChild(tag);
}

window.onYouTubeIframeAPIReady = function () {
  if (state.pendingVideoId) showVideo(state.pendingVideoId);
};

function showVideo(videoId) {
  state.pendingVideoId = videoId;
  setLocalMode(false);
  if (!(window.YT && window.YT.Player)) {
    loadYouTubeApi();
    return;
  }
  if (state.player) {
    state.player.loadVideoById(videoId);
    return;
  }
  state.player = new YT.Player("player", {
    host: "https://www.youtube-nocookie.com",
    videoId,
    // fs: 0 hides YouTube's own fullscreen button. It would fullscreen only the iframe and
    // hide our caption overlay, so the page has its own button (and the F key) for #stage.
    playerVars: { rel: 0, playsinline: 1, iv_load_policy: 3, fs: 0, origin: location.origin },
    events: {
      onReady: () => { state.playerReady = true; hideYouTubeCaptions(); },
      onApiChange: hideYouTubeCaptions, // fires when the captions module loads
      onStateChange: (e) => { if (e.data === 1) hideYouTubeCaptions(); },
      onError: (e) => { if (EMBED_BLOCKED.includes(e.data)) setLocalMode(true); },
    },
  });
}

// ytmine draws its own captions, so YouTube's must not show under them. One call at onReady is
// not enough: the module can load later, so this also runs on onApiChange and when playback starts.
function hideYouTubeCaptions() {
  for (const module of ["captions", "cc"]) {
    try { state.player.unloadModule(module); } catch (e) { /* module not loaded yet */ }
  }
}

// YouTube player error codes meaning "the owner does not allow embedding here".
const EMBED_BLOCKED = [101, 150, 153];

// Same few methods as the YouTube player, backed by the audio ytmine downloaded.
const localPlayer = {
  el: $("local-audio"),
  ready: false,
  seekTo(s) { this.el.currentTime = s; },
  playVideo() { this.el.play().catch(() => {}); },
  pauseVideo() { this.el.pause(); },
  getPlayerState() { return this.el.paused ? 2 : 1; },
  getCurrentTime() { return this.el.currentTime; },
};
localPlayer.el.addEventListener("loadedmetadata", () => (localPlayer.ready = true));

function setLocalMode(on) {
  state.useLocal = on;
  $("local-player").hidden = !on;
  localPlayer.pauseVideo();
  if (!on) { localPlayer.ready = false; localPlayer.el.removeAttribute("src"); return; }
  $("local-note").textContent = "The owner of this video does not allow it to play outside YouTube. " +
    "ytmine is playing its downloaded audio instead; transcript, hotkeys and mining work as usual.";
  loadLocalAudio();
}

function loadLocalAudio() {
  if (!state.useLocal || localPlayer.el.getAttribute("src")) return;
  if (state.audioState !== "ready") return; // pollAudio() calls us again once the download is done
  localPlayer.el.src = `/api/audio?v=${encodeURIComponent(state.videoId)}`;
}

function activePlayer() {
  if (state.useLocal) return localPlayer.ready ? localPlayer : null;
  return state.playerReady ? state.player : null;
}

function seekTo(seconds, play) {
  const player = activePlayer();
  if (!player) return;
  player.seekTo(Math.max(0, seconds), true);
  if (play) player.playVideo();
}

function togglePlay() {
  const player = activePlayer();
  if (!player) return;
  const playing = player.getPlayerState() === 1; // YT.PlayerState.PLAYING
  overlay.noteUserToggle(); // a hover pause must not undo what the user just chose
  if (playing) player.pauseVideo();
  else player.playVideo();
}

// ---------------------------------------------------------------- fullscreen

// Fullscreen the wrapper that holds both the player and our overlay. The YouTube iframe's own
// fullscreen button would show only the video, and the captions would disappear.
function toggleFullscreen() {
  const stage = $("stage");
  const current = document.fullscreenElement || document.webkitFullscreenElement;
  if (current) {
    (document.exitFullscreen || document.webkitExitFullscreen).call(document);
  } else {
    const request = stage.requestFullscreen || stage.webkitRequestFullscreen;
    if (!request) { toast("This browser does not allow fullscreen here.", true); return; }
    // The request is refused without a recent click or key press; say so instead of failing silently.
    Promise.resolve(request.call(stage)).catch(() =>
      toast("The browser refused fullscreen. Click the page and try again.", true));
  }
}
for (const type of ["fullscreenchange", "webkitfullscreenchange"]) {
  document.addEventListener(type, () => {
    window.focus(); // keep the hotkeys working after entering or leaving fullscreen
    overlay.refresh();
  });
}

// Keys pressed after clicking inside the video go to the iframe, not to us.
// Taking focus back keeps the hotkeys working.
window.addEventListener("blur", () => {
  setTimeout(() => {
    const active = document.activeElement;
    if (active && active.tagName === "IFRAME") {
      active.blur();
      window.focus();
    }
  }, 0);
});

// ---------------------------------------------------------------- transcript

function indexAt(t) {
  // Last line whose start is <= t (binary search). A line stays current until the next starts.
  let lo = 0, hi = state.starts.length - 1, found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (state.starts[mid] <= t + LOOKAHEAD) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return found;
}

function renderTranscript() {
  const box = $("transcript");
  box.textContent = "";
  state.lineEls = [];
  appendTranscriptRows(state.lines);
  state.highlighted = null;
  updateHighlight();
}

// Adds rows for these lines at the end. Rows already shown, the scroll position and the
// selection stay as they are, which is what live captions need.
function appendTranscriptRows(lines) {
  const box = $("transcript");
  for (const line of lines) {
    const el = document.createElement("div");
    el.className = "line" + (line.mined ? " mined" : "");
    el.dataset.idx = line.index;

    const time = document.createElement("div");
    time.className = "time";
    time.textContent = formatTime(line.start);

    const body = document.createElement("div");
    const zh = document.createElement("div");
    zh.className = "zh";
    zh.lang = state.lang || "zh";
    line.tokens.forEach((token, ti) => {
      const [text, , isWord] = token;
      if (!isWord) { zh.appendChild(document.createTextNode(text)); return; }
      const word = document.createElement("span");
      word.className = "w";
      word.dataset.ti = ti;
      appendWord(word, token);
      zh.appendChild(word);
    });
    body.appendChild(zh);
    if (line.english) {
      const en = document.createElement("div");
      en.className = "en";
      en.textContent = line.english;
      body.appendChild(en);
    }
    el.append(time, body);
    box.appendChild(el);
    state.lineEls.push(el);
  }
}

function updateHighlight() {
  if (state.highlighted) state.highlighted.classList.remove("current");
  const el = state.lineEls[state.currentIdx] || null;
  if (el) el.classList.add("current");
  state.highlighted = el;
}

function updateWillMine() {
  const range = rangeToMine();
  const key = range ? `${range.from}-${range.to}` : "";
  if (key === state.willMineKey) return; // runs every 100 ms; only touch the DOM on change
  state.willMineKey = key;
  document.querySelectorAll(".line.will-mine").forEach((el) => el.classList.remove("will-mine", "span"));
  if (!range) return;
  for (let i = range.from; i <= range.to; i++) {
    state.lineEls[i]?.classList.add("will-mine");
    if (range.to > range.from) state.lineEls[i]?.classList.add("span");
  }
}

function scrollToLine(idx) {
  const el = state.lineEls[idx];
  const box = $("transcript");
  if (!el) return;
  box.scrollTo({ top: el.offsetTop - box.clientHeight / 2 + el.clientHeight / 2, behavior: "smooth" });
}

function setAutoScroll(on) {
  state.autoScroll = on;
  $("resume-scroll").hidden = on;
  if (on) scrollToLine(state.currentIdx);
}

// A manual scroll (wheel, touch, or dragging the scrollbar) pauses auto-scroll.
const transcriptBox = $("transcript");
transcriptBox.addEventListener("wheel", () => setAutoScroll(false), { passive: true });
transcriptBox.addEventListener("touchmove", () => setAutoScroll(false), { passive: true });
transcriptBox.addEventListener("pointerdown", (e) => { if (e.target === transcriptBox) setAutoScroll(false); });
$("resume-scroll").addEventListener("click", () => setAutoScroll(true));

function tick() {
  const player = activePlayer();
  if (!player || !state.lines.length) return;
  let t;
  try { t = player.getCurrentTime(); } catch (e) { return; }
  const idx = indexAt(t);
  if (performance.now() >= state.seekGuardUntil && idx !== state.currentIdx) {
    state.currentIdx = idx;
    state.lastChangeAt = performance.now();
    if (state.selectedIdx !== null && state.selectedIdx !== idx) state.selectedIdx = null;
    updateHighlight();
    if (state.autoScroll) scrollToLine(idx);
  }
  updateWillMine();
  overlay.update();
}
setInterval(tick, 100);

// ---------------------------------------------------------------- navigation

function jumpTo(idx, play = true) {
  if (idx < 0 || idx >= state.lines.length) return;
  seekTo(state.lines[idx].start, play);
  selectLine(idx);
  state.seekGuardUntil = performance.now() + 500; // ignore stale player time right after a seek
}

function selectLine(idx) {
  state.currentIdx = idx;
  state.selectedIdx = idx;
  state.span = null;
  state.lastChangeAt = -Infinity; // an explicit choice is never "late"
  updateHighlight();
  if (state.autoScroll) scrollToLine(idx);
}

function stepLine(delta) {
  const base = state.selectedIdx ?? state.currentIdx;
  jumpTo(Math.min(Math.max(base + delta, 0), state.lines.length - 1));
}

// Shift+Right adds the next line to the card, Shift+Left adds the previous one
// (or takes back the last line added). Captions often split one sentence over
// several lines; this lets one card hold the whole sentence and its audio.
function extendSpan(delta, baseIdx) {
  if (!state.lines.length) return;
  let span = state.span;
  if (!span) {
    const base = baseIdx ?? lineToMine();
    if (base < 0) return;
    span = { from: base, to: base };
  }
  const last = state.lines.length - 1;
  if (delta > 0) span = { ...span, to: Math.min(span.to + 1, last) };
  else if (span.to > span.from) span = { ...span, to: span.to - 1 };
  else span = { ...span, from: Math.max(span.from - 1, 0) };
  if (span.to - span.from + 1 > MAX_SPAN_LINES) { toast(`A card can cover at most ${MAX_SPAN_LINES} lines.`); return; }
  state.span = span;
  state.selectedIdx = null;
  updateWillMine();
}

function spanTo(idx) {
  const base = state.span ? state.span.from : lineToMine();
  if (base < 0) return;
  const from = Math.min(base, idx), to = Math.max(base, idx);
  if (to - from + 1 > MAX_SPAN_LINES) { toast(`A card can cover at most ${MAX_SPAN_LINES} lines.`); return; }
  state.span = { from, to };
  state.selectedIdx = null;
  updateWillMine();
}

$("transcript").addEventListener("click", (event) => {
  const lineEl = event.target.closest(".line");
  if (!lineEl) return;
  const idx = Number(lineEl.dataset.idx);
  if (event.shiftKey) { spanTo(idx); return; } // Shift+click: card from the chosen line to this one
  const wordEl = event.target.closest(".w");
  if (wordEl) {
    toggleTarget(idx, Number(wordEl.dataset.ti), wordEl);
    if (idx !== state.currentIdx) jumpTo(idx); else selectLine(idx);
  } else {
    jumpTo(idx);
  }
});

function toggleTarget(idx, ti, wordEl) {
  const same = state.target && state.target.idx === idx && state.target.ti === ti;
  clearTarget();
  if (same) return;
  const tokens = state.lines[idx].tokens;
  // offset: where the word starts in the line, so the server can find the exact token.
  const offset = tokens.slice(0, ti).reduce((n, t) => n + t[0].length, 0);
  state.target = { idx, ti, text: tokens[ti][0], offset };
  wordEl.classList.add("target-word");
}

function clearTarget() {
  document.querySelectorAll(".w.target-word").forEach((el) => el.classList.remove("target-word"));
  state.target = null;
}

// ---------------------------------------------------------------- mining

function lineToMine() {
  if (state.selectedIdx !== null) return state.selectedIdx;
  if (state.currentIdx < 0) return -1;
  // We usually press M a beat late: if the line only just changed, mine the one before it.
  const recentlyChanged = performance.now() - state.lastChangeAt < LATE_WINDOW_MS;
  return recentlyChanged && state.currentIdx > 0 ? state.currentIdx - 1 : state.currentIdx;
}

function rangeToMine() {
  if (state.span) return state.span;
  const idx = lineToMine();
  return idx < 0 ? null : { from: idx, to: idx };
}

function markMined(range, on = true) {
  for (let i = range.from; i <= range.to; i++) state.lineEls[i]?.classList.toggle("mined", on);
}

// Mine lines range.from..range.to. `target` picks the word the card is about:
// {line, text, index} for a word picked in the transcript (index = token number), or
// {line, text, offset} for a word or expression picked on the video captions.
// Resolves to the card, or null if the sentence was already mined; throws on other errors.
async function mineRange(range, target) {
  const body = { line_index: range.from, line_end: range.to, video_id: state.videoId };
  if (target && target.line >= range.from && target.line <= range.to) {
    body.target_line = target.line;
    body.target_text = target.text;
    if (target.index !== undefined) body.target_index = target.index;
    if (target.offset !== undefined) body.target_offset = target.offset;
  }
  let card;
  try {
    card = await api("/api/mine", { method: "POST", body });
  } catch (e) {
    if (e.status === 409) { markMined(range); return null; }
    throw e;
  }
  state.cards.unshift(card);
  state.cardLang = cardCode(card); // the new card must be visible
  renderCards();
  watchPending();
  markMined(range);
  state.lastMined = { range, at: Date.now() };
  state.span = null;
  clearTarget();
  refreshVocab(); // the word is now "mined" on the captions
  return card;
}

async function mine() {
  const range = rangeToMine();
  if (!range) { toast("Nothing to mine yet. Start the video, or click a line."); return; }
  const t = state.target;
  toast("Mining…");
  try {
    const card = await mineRange(range, t ? { line: t.idx, text: t.text, index: t.ti, offset: t.offset } : null);
    toast(card ? `Mined: ${card.sentence}` : "Already mined.");
  } catch (e) {
    toast(e.message, true);
  }
}

function replay() {
  const recent = state.lastMined && Date.now() - state.lastMined.at < REPLAY_RECENT_MS;
  const range = recent ? state.lastMined.range : rangeToMine();
  if (!range) return;
  const keep = state.span; // replaying a picked span should not drop the selection
  jumpTo(range.from, true);
  if (keep) { state.span = keep; state.selectedIdx = null; }
}

window.addEventListener("keydown", (event) => {
  const tag = event.target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target.isContentEditable) return;
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if ($("shortcuts").open) return; // the dialog handles its own keys (Esc closes it)
  const shift = event.shiftKey;
  const handlers = {
    m: () => { if (!event.repeat) mine(); },
    r: replay,
    f: toggleFullscreen,
    " ": togglePlay,
    ArrowLeft: () => (shift ? extendSpan(-1) : stepLine(-1)),
    ArrowRight: () => (shift ? extendSpan(1) : stepLine(1)),
    Escape: () => { state.span = null; clearTarget(); updateWillMine(); },
  };
  const handler = handlers[event.key.length === 1 ? event.key.toLowerCase() : event.key];
  if (handler) { event.preventDefault(); handler(); }
});

// ---------------------------------------------------------------- cards panel

const cardCode = (c) => c.lang || "zh";

// The cards the panel shows: the chosen language's, minus ones waiting out their Undo.
function shownCards() {
  return state.cards.filter((c) => cardCode(c) === state.cardLang && !state.deleting.has(c.id));
}

function renderLangSwitch() {
  const box = $("card-lang");
  const codes = Object.keys(LANG_NAMES).filter(
    (code) => state.languages.includes(code) || state.cards.some((c) => cardCode(c) === code));
  if (!state.cardLang || !codes.includes(state.cardLang)) state.cardLang = codes.includes(state.lang) ? state.lang : codes[0] || "zh";
  const several = codes.length > 1
    && (state.languages.length > 1 || new Set(state.cards.map(cardCode)).size > 1);
  box.hidden = !several;
  box.textContent = "";
  if (!several) return;
  for (const code of codes) {
    const n = state.cards.filter((c) => cardCode(c) === code && !state.deleting.has(c.id)).length;
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = `${LANG_NAMES[code]} ${n}`;
    b.setAttribute("aria-pressed", String(code === state.cardLang));
    b.addEventListener("click", () => { state.cardLang = code; renderCards(); });
    box.appendChild(b);
  }
}

function renderCards() {
  const list = $("cards");
  list.textContent = "";
  renderLangSwitch();
  const shown = shownCards();
  $("card-count").textContent = shown.length;
  $("cards-empty").hidden = shown.length > 0;
  for (const card of shown) {
    const li = document.createElement("li");
    li.appendChild(card.id === state.editingId ? editForm(card) : cardView(card));
    list.appendChild(li);
  }
}

function cardView(card) {
  const box = document.createElement("div");
  const lang = card.lang || "zh";
  const zh = document.createElement("div");
  zh.className = "c-sentence";
  zh.lang = lang;
  if (card.parts) {
    const mark = document.createElement("mark");
    mark.textContent = card.parts.target;
    zh.append(card.parts.before, mark, card.parts.after);
  } else {
    zh.textContent = card.sentence;
  }
  const pinyin = document.createElement("div");
  pinyin.className = "c-pinyin";
  pinyin.lang = lang;
  if (lang === "ja") pinyin.append(rubyFromNotation(card.pinyin));
  else pinyin.textContent = card.pinyin;
  const en = document.createElement("div");
  en.className = "c-english";
  en.textContent = card.english;

  const buttons = document.createElement("div");
  buttons.className = "c-buttons";
  buttons.append(
    button("▶", () => new Audio(card.audio_url).play().catch(() => toast("Could not play the clip.", true)), !card.audio_url, "Play clip"),
    button("Edit", () => { state.editingId = card.id; renderCards(); }),
    button("Delete", () => deleteCard(card)),
  );
  const text = document.createElement("div");
  text.className = "c-text";
  text.lang = lang;
  text.append(zh, pinyin, en, senseLine(card), hintLine(card), buttons);
  box.className = "c-row";
  if (card.image_url) {
    const img = document.createElement("img");
    img.className = "c-shot";
    img.src = card.image_url;
    img.alt = "Screenshot from the video";
    box.append(img);
  }
  box.append(text);
  return box;
}

// The meaning picked for this sentence: by the AI when it is set up, else the dictionary's first.
function senseLine(card) {
  const line = document.createElement("div");
  line.className = "c-sense";
  if (!card.target) return line;
  const sense = card.target_sense;
  const word = document.createElement("b");
  word.textContent = card.target;
  line.append(word, " ");
  if (card.sense_state === "pending") {
    line.append("checking the meaning…");
  } else if (sense && (sense.definition || sense.gloss)) {
    line.append(`${sense.pinyin ? sense.pinyin + " · " : ""}${sense.definition || sense.gloss}`);
    if (sense.hint) line.append(` (hint: ${sense.hint})`);
    const tag = document.createElement("span");
    tag.className = "chip";
    tag.textContent = "AI";
    tag.title = `Picked by ${sense.source || "the AI"} for this sentence`;
    line.append(" ", tag);
  } else {
    const first = (card.target_entries || [])[0];
    if (first) line.append(`${first.reading} · ${(first.definitions || []).slice(0, 2).join("; ")}`);
    if (card.sense_state === "error") {
      const retry = button("Retry AI", () => recheckSense(card));
      retry.title = card.sense_error || "The AI step failed.";
      line.append(" ", retry);
    }
  }
  return line;
}

// Hints from the sentence-mining method: contexts per word, sentence length, other new words.
function hintLine(card) {
  const line = document.createElement("div");
  line.className = "c-hints";
  const h = card.hints;
  if (!h) return line;
  const chip = (text, title, warn = false) => {
    const c = document.createElement("span");
    c.className = "chip" + (warn ? " warn" : "");
    c.textContent = text;
    c.title = title;
    line.append(c);
  };
  if (card.target) {
    const n = h.word_sentences;
    chip(`${n} sentence${n === 1 ? "" : "s"} for ${card.target}`,
      "Three to five sentences per word, each showing a different use, make it stick.", n < 3);
  }
  if (h.long) chip(`long: ${h.characters} characters`, "Sentences of 12 to 30 characters are easiest to review.", true);
  if (h.new_words) chip(`${h.new_words} other new word${h.new_words === 1 ? "" : "s"}`,
    "Ideally the target is the only new word in the sentence.", h.new_words > 1);
  return line;
}

async function recheckSense(card) {
  try {
    const updated = await api(`/api/cards/${card.id}/sense`, { method: "POST" });
    Object.assign(card, updated);
    renderCards();
  } catch (e) { toast(e.message, true); }
}

// Screenshots and AI meanings arrive a little after a card is mined. Refresh until they land.
function watchPending() {
  clearTimeout(watchPending.timer);
  const recent = Date.now() - 15 * 60 * 1000;
  const waiting = state.cards.some((c) => c.sense_state === "pending"
    || (state.screenshotsOn && !c.image_file && Date.parse(c.created_at) > recent));
  if (!waiting || (watchPending.tries = (watchPending.tries || 0) + 1) > 60) { watchPending.tries = 0; return; }
  watchPending.timer = setTimeout(async () => { await refreshCards(); watchPending(); }, 3000);
}

function button(label, onClick, disabled = false, ariaLabel = null) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  if (ariaLabel) { b.setAttribute("aria-label", ariaLabel); b.title = ariaLabel; }
  b.disabled = disabled;
  b.addEventListener("click", onClick);
  return b;
}

function editForm(card) {
  const form = document.createElement("form");
  const inputs = {};
  for (const [key, label] of [["sentence", "Sentence"], ["target", "Blanked word (optional)"], ["pinyin", READING_NAMES[card.lang || "zh"] || "Reading"], ["english", "English"]]) {
    const wrap = document.createElement("label");
    wrap.textContent = label;
    const input = document.createElement("input");
    input.type = "text";
    input.value = card[key] || "";
    if (key !== "english") input.lang = card.lang || "zh";
    wrap.appendChild(input);
    form.appendChild(wrap);
    inputs[key] = input;
  }
  const buttons = document.createElement("div");
  buttons.className = "c-buttons";
  const save = button("Save", () => {}); save.type = "submit";
  buttons.append(save, button("Cancel", () => { state.editingId = null; renderCards(); }));
  form.appendChild(buttons);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const changes = {};
    for (const key of Object.keys(inputs)) if (inputs[key].value !== (card[key] || "")) changes[key] = inputs[key].value;
    try {
      if (Object.keys(changes).length) {
        const updated = await api(`/api/cards/${card.id}`, { method: "PATCH", body: changes });
        Object.assign(card, updated);
      }
      state.editingId = null;
      renderCards();
    } catch (err) { toast(err.message, true); }
  });
  return form;
}

// Deleting waits a few seconds, so the toast's Undo can take it back.
function deleteCard(card) {
  state.deleting.add(card.id);
  renderCards();
  const timer = setTimeout(() => { state.deleting.delete(card.id); reallyDelete(card); }, 6000);
  toast("Card deleted.", false, {
    label: "Undo",
    run: () => { clearTimeout(timer); state.deleting.delete(card.id); renderCards(); },
  });
}

async function reallyDelete(card) {
  try {
    await api(`/api/cards/${card.id}`, { method: "DELETE" });
    state.cards = state.cards.filter((c) => c.id !== card.id);
    renderCards();
    // A card can span several lines, so unmark every line of this video that is part of it.
    if (card.video_id === state.videoId) {
      state.lines.forEach((line, i) => {
        if (line.start >= card.start - 0.01 && line.end <= card.end + 0.01) state.lineEls[i].classList.remove("mined");
      });
    }
  } catch (e) { toast(e.message, true); }
}

async function refreshCards() {
  const scope = state.sessionAll ? "all" : "new";
  try {
    state.cards = (await api(`/api/cards?scope=${scope}`)).cards;
    if (state.editingId === null) renderCards();
  } catch (e) { toast(e.message, true); }
}

// The method suggests 6 to 15 new cards a day; a big batch turns into a review pile.
function bigBatchOk() {
  const n = shownCards().length;
  if (n <= 40) return true;
  return confirm(`This adds ${n} new cards. At 10 to 15 new cards a day that is ${Math.ceil(n / 15)} to ${Math.ceil(n / 10)} days of new cards, and about ${n * 5} reviews over the next week if you study them all at once. Continue?`);
}

$("all-sessions").addEventListener("change", (e) => { state.sessionAll = e.target.checked; refreshCards(); });

$("export-btn").addEventListener("click", async () => {
  if (!bigBatchOk()) return;
  const scope = state.sessionAll ? "all" : "new";
  try {
    const response = await fetch(`/api/export.apkg?scope=${scope}&lang=${state.cardLang}`);
    if (!response.ok) throw new Error((await response.json()).error || "Export failed.");
    const name = /filename="?([^";]+)/.exec(response.headers.get("Content-Disposition") || "")?.[1] || "ytmine.apkg";
    const url = URL.createObjectURL(await response.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: name });
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
    toast(`Saved ${name}. Open it with Anki to import.`);
    refreshCards();
  } catch (e) { toast(e.message, true); }
});

// What Send to Anki did: notes imported from ytmine's own file, notes added to the user's own
// note type, or both.
function sendMessage(r) {
  const parts = [];
  if (r.imported !== undefined) parts.push(`${r.imported} note${r.imported === 1 ? "" : "s"} imported (ones Anki already had were updated)`);
  if (r.added !== undefined || r.updated !== undefined || r.skipped !== undefined) {
    const bits = [`${r.added || 0} added`, `${r.updated || 0} updated`];
    if (r.skipped) bits.push(`${r.skipped} skipped (already there)`);
    parts.push(`${bits.join(", ")} in your own note type`);
  }
  if (!parts.length && r.notes !== undefined) parts.push(`${r.notes} note${r.notes === 1 ? "" : "s"} imported (ones Anki already had were updated)`);
  return `Anki: ${parts.join("; ") || "nothing to send"}.`;
}

$("anki-btn").addEventListener("click", async () => {
  if (!bigBatchOk()) return;
  try {
    const r = await api("/api/anki/send", { method: "POST", body: { scope: state.sessionAll ? "all" : "new", lang: state.cardLang } });
    toast(sendMessage(r));
    refreshCards();
  } catch (e) { toast(e.message, true); }
});

// ---------------------------------------------------------------- browser extension

// The extension's helper script marks this page once it has paired itself with the server.
function showExtensionState() {
  const state = document.documentElement.dataset.ytmineExtension;
  const el = $("ext-state");
  el.textContent = state === "connected" ? "(connected)" : "";
  el.className = state === "connected" ? "ok" : "";
}
document.addEventListener("ytmine-extension", showExtensionState);
showExtensionState();

// Started from a shortcut or at login, ytmine has no window to close, so the page can stop it.
$("quit-btn").addEventListener("click", async () => {
  closeMenu();
  if (!confirm("Quit ytmine? Your cards are saved. Start it again with the ytmine shortcut.")) return;
  try {
    const { token } = await api("/api/pairing");
    await api("/api/shutdown", { method: "POST", headers: { "X-Ytmine-Token": token } });
  } catch (e) { toast(e.message, true); return; }
  const banner = $("banner");
  banner.textContent = "ytmine has stopped. You can close this tab. Start it again with the ytmine shortcut, or run ytmine.";
  banner.hidden = false;
  $("quit-btn").disabled = true;
});

$("copy-token").addEventListener("click", async () => {
  try {
    const { token } = await api("/api/pairing");
    await navigator.clipboard.writeText(token);
    toast("Pairing token copied. Paste it in the extension's options, under Manual setup.");
  } catch (e) { toast(e.message || "Could not copy the token.", true); }
});

// ---------------------------------------------------------------- loading

// One reading setting (pinyin or furigana) for the transcript and the video captions. The header
// checkbox and the overlay's reading button both change it.
function setPinyin(on, fromOverlay = false) {
  $("pinyin-toggle").checked = on;
  document.body.classList.toggle("show-pinyin", on);
  store("ytmine.pinyin", on ? "1" : "0");
  if (!fromOverlay) {
    overlay.setOption("pinyin", on);
    store("ytmine.overlay", JSON.stringify(overlay.getOptions()));
  }
}

$("pinyin-toggle").addEventListener("change", (e) => setPinyin(e.target.checked));

$("load-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = $("load-btn");
  button.disabled = true;
  $("status").textContent = "Fetching subtitles… (this can take 10 to 30 seconds)";
  try {
    const data = await api("/api/load", { method: "POST", body: { url: $("url").value } });
    state.lines = data.lines;
    state.starts = data.lines.map((l) => l.start);
    state.currentIdx = -1;
    state.selectedIdx = null;
    state.span = null;
    state.willMineKey = "";
    state.lastMined = null;
    state.videoId = data.video_id;
    state.lang = data.lang || "zh";
    // Not while a card is being edited: the panel keeps showing that card's language, and
    // Send to Anki must act on the language on show.
    if (state.editingId === null) state.cardLang = state.lang;
    state.readingName = data.reading_name || READING_NAMES[state.lang] || null;
    updateReadingLabel();
    overlay.setLanguage(state.lang);
    clearTarget();
    stopTranscribing();
    renderTranscript();
    setAutoScroll(true);
    overlay.setLines(state.lines);
    overlay.setAutoSource(/auto/i.test(data.zh_source));
    refreshVocab();
    state.statusBase =
      `${data.title}: ${data.lines.length} lines. ${data.language_name || "Chinese"} from ${data.zh_source}; ` +
      `English: ${data.en_source || "not available"}.` +
      (data.unpunctuated
        ? " These subtitles have no punctuation, so ytmine joined fragments into sentences. " +
          "If a card still cuts a sentence, use Shift+←/→ to add lines."
        : "") +
      (data.dictionary && data.dictionary.state !== "ready"
        ? " The dictionary is not available (it downloads once, then works offline), " +
          "so there are no definitions or idiom highlights."
        : "");
    state.audioState = "downloading";
    if (data.transcribing) {
      state.statusBase = `${data.title}: no captions on YouTube.`;
      startTranscribing(data.title);
    }
    pollAudio();
    showVideo(data.video_id);
    refreshCards();
  } catch (err) {
    $("status").textContent = "";
    toast(err.message, true);
    if (err.data && err.data.code === "download_failed") showUpdateButton($("status"), err.message);
    if (err.data && err.data.code === "setup_needed" && window.openSetup) window.openSetup();
  } finally {
    button.disabled = false;
  }
});

function showStatus() {
  const audio = {
    downloading: "Audio is downloading in the background…",
    ready: "Audio ready.",
    error: `Audio failed: ${state.audioError || "unknown error"}`,
  }[state.audioState] || "";
  $("status").textContent = `${state.statusBase} ${transcribeText()} ${audio}`.replace(/\s+/g, " ").trim();
  if (state.audioState === "error" && state.audioCode === "download_failed") showUpdateButton($("status"));
}

// An "Update yt-dlp" button beside a download error. Result text replaces the button.
function showUpdateButton(container, message = null) {
  if (message) container.textContent = message;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "update-ytdlp";
  button.textContent = "Update yt-dlp";
  const result = document.createElement("span");
  result.className = "update-result";
  button.addEventListener("click", async () => {
    button.disabled = true;
    result.textContent = " Updating yt-dlp, this can take a minute…";
    try {
      const data = await api("/api/update-ytdlp", { method: "POST" });
      result.textContent = " " + data.message;
    } catch (e) {
      result.textContent = " " + e.message;
    }
    button.disabled = false;
  });
  container.append(" ", button, result);
}

async function pollAudio() {
  const videoId = state.videoId;
  clearTimeout(pollAudio.timer);
  showStatus();
  let info;
  try { info = await api(`/api/audio-status?video_id=${encodeURIComponent(videoId)}`); } catch (e) { info = { state: "downloading" }; }
  if (videoId !== state.videoId) return; // another video was loaded meanwhile
  state.audioState = info.state;
  state.audioError = info.error;
  state.audioCode = info.code;
  showStatus();
  if (info.state === "downloading") pollAudio.timer = setTimeout(pollAudio, 2000);
  else if (info.state === "ready") loadLocalAudio();
}

// ---- live captions from Whisper (videos without any)

const TRANSCRIBE_POLL_MS = 1500;

function stopTranscribing() {
  clearTimeout(pollTranscript.timer);
  state.transcribe = null;
}

function startTranscribing(title) {
  state.transcribe = { title, state: "waiting_audio", done: 0, duration: null, device: null, error: null };
  const box = $("transcript");
  const note = document.createElement("div");
  note.className = "empty";
  note.id = "transcribe-empty";
  const p = document.createElement("p");
  p.textContent = "This video has no captions. ytmine is making them with Whisper on your computer. " +
    "The video plays now, and the lines appear here as they are ready.";
  note.appendChild(p);
  if (!state.lines.length) box.appendChild(note);
  pollTranscript.timer = setTimeout(pollTranscript, 300);
}

function clock(seconds) {
  const s = Math.max(0, Math.round(seconds || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function transcribeText() {
  const t = state.transcribe;
  if (!t) return "";
  const where = t.device === "cuda" ? " (on your graphics card)" : t.device === "cpu" ? " (on the processor)" : "";
  switch (t.state) {
    case "waiting_audio": return "Making captions with Whisper: waiting for the audio to download…";
    case "loading_model": return "Making captions with Whisper: loading the model…";
    case "downloading_model":
      return "Making captions with Whisper: downloading the speech model. This happens once and can take a few minutes…";
    case "running":
      return `Making captions with Whisper${where}: ${clock(t.done)}` + (t.duration ? ` of ${clock(t.duration)}` : "") + " done.";
    case "done": return "Captions made with Whisper.";
    case "error": return `Whisper could not make captions: ${t.error || "unknown error"}`;
  }
  return "";
}

async function pollTranscript() {
  const videoId = state.videoId;
  clearTimeout(pollTranscript.timer);
  if (!state.transcribe) return;
  let info = null;
  try {
    info = await api(`/api/transcript?video_id=${encodeURIComponent(videoId)}&from=${state.lines.length}`);
  } catch (e) {
    if (videoId !== state.videoId || !state.transcribe) return;
    if (e.status === 412) { state.transcribe = null; showStatus(); return; }
  }
  if (videoId !== state.videoId || !state.transcribe) return; // another video was loaded meanwhile
  if (info) {
    // Whisper can hear a language other than the one guessed from the title.
    if (info.lang && info.lang !== state.lang) {
      state.lang = info.lang;
      state.readingName = READING_NAMES[state.lang] || null;
      updateReadingLabel();
      overlay.setLanguage(state.lang);
      if (state.editingId === null) { state.cardLang = state.lang; renderCards(); }
    }
    const fresh = info.lines || [];
    if (fresh.length) {
      document.getElementById("transcribe-empty")?.remove();
      state.lines.push(...fresh);
      state.starts.push(...fresh.map((l) => l.start));
      appendTranscriptRows(fresh);
      overlay.addLines(fresh);
    }
    Object.assign(state.transcribe, {
      state: info.state, done: info.done_seconds, duration: info.duration,
      device: info.device, error: info.error,
    });
    if (info.state === "done" || info.state === "error") {
      document.getElementById("transcribe-empty")?.remove();
      if (info.state === "done") {
        const title = state.transcribe.title;
        if (state.lines.length) {
          state.statusBase = `${title}: ${state.lines.length} lines from Whisper.`;
          state.transcribe = null;
        } else {
          Object.assign(state.transcribe, { state: "error", error: "no speech was found" });
        }
      }
      showStatus();
      return;
    }
  }
  showStatus();
  pollTranscript.timer = setTimeout(pollTranscript, TRANSCRIBE_POLL_MS);
}

async function init() {
  try {
    const info = await api("/api/info");
    onLanguagesChanged(info.languages || []);
    if (!info.ffmpeg) {
      const banner = $("banner");
      banner.textContent = info.ffmpeg_help;
      banner.hidden = false;
    }
  } catch (e) { toast(e.message, true); }
  refreshCards();
}
init();

// ---------------------------------------------------------------- caption overlay

// Words already mined or marked known, for the "mined" marks and the status colours.
state.vocab = { mined: new Set(), known: new Set() };

async function refreshVocab() {
  try {
    const v = await api("/api/vocab");
    state.vocab = { mined: new Set(v.mined), known: new Set(v.known) };
    overlay.refresh();
  } catch (e) { /* the colours just stay as they were */ }
}

function wordStatus(text, base) {
  const forms = base && base !== text ? [text, base] : [text];
  if (forms.some((f) => state.vocab.known.has(f))) return "known";
  if (forms.some((f) => state.vocab.mined.has(f))) return "mined";
  return "new";
}

function overlayOptions() {
  try { return JSON.parse(recall("ytmine.overlay") || "{}"); } catch (e) { return {}; }
}

function playerState() {
  const player = activePlayer();
  if (!player) return null;
  try { return player.getPlayerState(); } catch (e) { return null; }
}

const overlay = YtmineOverlay.create({
  root: $("overlay-root"),
  options: overlayOptions(),
  currentIndex: () => state.currentIdx,
  getRange: () => state.span,
  getTime: () => {
    const player = activePlayer();
    try { return player ? player.getCurrentTime() : null; } catch (e) { return null; }
  },
  // 1 = playing, 2 = paused. Anything else (buffering, ended, not started) counts as unknown.
  isPlaying: () => { const st = playerState(); return st === 1 ? true : st === 2 ? false : null; },
  pause: () => activePlayer()?.pauseVideo(),
  play: () => activePlayer()?.playVideo(),
  lang: "zh",
  lookup: (q, base, ctx) => api(
    `/api/lookup?q=${encodeURIComponent(q)}${base ? `&base=${encodeURIComponent(base)}` : ""}` +
    `${ctx ? `&sentence=${encodeURIComponent(ctx.sentence)}&start=${ctx.start}` : ""}` +
    `${state.lang ? `&lang=${state.lang}` : ""}`),
  mine: async ({ from, to, target }) => {
    const card = await mineRange({ from, to }, target);
    return card ? { card } : { duplicate: true };
  },
  extend: () => {
    const base = state.span ? state.span.from : state.currentIdx;
    if (base < 0) return;
    extendSpan(1, base);
    const r = state.span;
    if (r) toast(`The card covers lines ${r.from + 1} to ${r.to + 1}. Click a word, or +, to mine it.`);
  },
  fixLine: (i, text) => api(`/api/lines/${i}`, { method: "PATCH", body: { text, video_id: state.videoId } }),
  onLineFixed: (i, line) => {
    state.lines[i] = line;
    const top = $("transcript").scrollTop;
    renderTranscript();
    $("transcript").scrollTop = top;
  },
  setKnown: async (text, known, base) => {
    const body = { word: text, known };
    if (base) body.base = base;
    if (state.lang) body.lang = state.lang;
    const v = await api("/api/known", { method: "POST", body });
    state.vocab = { mined: new Set(v.mined), known: new Set(v.known) };
  },
  // The YouTube iframe swallows pointer events. While a popup is open, let them through to
  // the page so it can see the pointer leave the word.
  setShield: (on) => $("stage").classList.toggle("shield", on),
  getStatus: wordStatus,
  onOptions: (o) => {
    store("ytmine.overlay", JSON.stringify(o));
    if (o.pinyin !== $("pinyin-toggle").checked) setPinyin(o.pinyin, true);
  },
  extraButtons: [{ label: "⛶", title: "Fullscreen (F)", onClick: toggleFullscreen }],
});

// The header checkbox decides the starting pinyin state for both the transcript and the captions.
setPinyin(recall("ytmine.pinyin") === "1");

// ---------------------------------------------------------------- menu and shortcuts

function closeMenu() { $("menu").open = false; }
document.addEventListener("click", (e) => { if (!$("menu").contains(e.target)) closeMenu(); });
function showShortcuts() { closeMenu(); $("shortcuts").showModal(); }
$("menu-shortcuts").addEventListener("click", showShortcuts);
$("footer-shortcuts").addEventListener("click", showShortcuts);
