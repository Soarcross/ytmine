"use strict";
/* The Settings dialog: card types, screenshots, the AI provider, imported dictionaries and
 * sending into the user's own Anki note type. Uses $, api, toast and state from app.js. */

const CARD_TYPE_BOXES = {
  cloze: "set-cloze", listening: "set-listening", reading: "set-reading",
  vocab_recognition: "set-recognition", vocab_production: "set-production",
};
let current = null; // the last settings the server sent

// ------------------------------------------------------------------ opening and tabs

function openSettings(tab = "cards") {
  closeMenu();
  if (typeof refreshDictionaries === "function") refreshDictionaries();
  showTab(tab);
  $("settings-dialog").showModal();
}
function showTab(name) {
  document.querySelectorAll("#settings-dialog [role=tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === name)));
  document.querySelectorAll("#settings-dialog [data-panel]").forEach((p) => (p.hidden = p.dataset.panel !== name));
}
document.querySelectorAll("#settings-dialog [role=tab]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
$("menu-settings").addEventListener("click", () => openSettings());
$("panel-settings").addEventListener("click", () => openSettings());

// ------------------------------------------------------------------ cards and screenshots

function showCardSettings(cfg) {
  for (const [key, id] of Object.entries(CARD_TYPE_BOXES)) $(id).checked = !!cfg.card_types[key];
  $("set-split").value = cfg.deck_split;
  $("set-cloze-layout").value = cfg.cloze_layout;
  $("set-cloze-max").value = cfg.cloze_max_sentences;
  $("set-shots").checked = cfg.screenshots;
  $("set-shot-crop").checked = cfg.screenshot_crop;
  state.screenshotsOn = cfg.screenshots;
  syncClozeOptions();
}
function syncClozeOptions() {
  $("cloze-options").hidden = !$("set-cloze").checked;
  $("cloze-max-wrap").hidden = $("set-cloze-layout").value !== "multi";
  $("set-shot-crop").disabled = !$("set-shots").checked;
}

async function saveCardSettings() {
  syncClozeOptions();
  const card_types = {};
  for (const [key, id] of Object.entries(CARD_TYPE_BOXES)) card_types[key] = $(id).checked;
  const most = Math.max(1, Math.min(12, parseInt($("set-cloze-max").value, 10) || 6));
  try {
    current = await api("/api/settings", {
      method: "PUT",
      body: {
        card_types, deck_split: $("set-split").value,
        cloze_layout: $("set-cloze-layout").value, cloze_max_sentences: most,
        screenshots: $("set-shots").checked, screenshot_crop: $("set-shot-crop").checked,
      },
    });
    state.screenshotsOn = current.screenshots;
    toast("Saved.");
  } catch (e) { toast(e.message, true); }
}
for (const id of [...Object.values(CARD_TYPE_BOXES), "set-split", "set-cloze-layout", "set-cloze-max", "set-shots", "set-shot-crop"]) {
  $(id).addEventListener("change", saveCardSettings);
}

// ------------------------------------------------------------------ help me choose

let suggestion = null;
const TYPE_NAMES = {
  cloze: "cloze", listening: "listening", reading: "reading",
  vocab_recognition: "word to meaning", vocab_production: "meaning to word",
};

function showSuggestion(s, why) {
  suggestion = s;
  const on = Object.entries(s.card_types).filter(([, v]) => v).map(([k]) => TYPE_NAMES[k]);
  const layout = s.card_types.cloze ? `, ${s.cloze_layout === "multi" ? "one cloze card per word" : "one cloze card per sentence"}` : "";
  $("suggestion-text").textContent = `${why} Cards: ${on.join(", ")}${layout}. Screenshots: ${s.screenshots ? "on" : "off"}.`;
  $("suggestion").hidden = false;
}

$("quiz-go").addEventListener("click", () => {
  const goal = $("quiz-goal").value;
  const few = $("quiz-few").checked;
  const types = { cloze: false, listening: false, reading: false, vocab_recognition: false, vocab_production: false };
  let why = "";
  if (goal === "speak") { types.cloze = true; why = "Cloze cards make you say the missing word, which trains production."; }
  if (goal === "listen") { types.listening = true; why = "Listening cards play the clip first, so you practise hearing it."; }
  if (goal === "read") { types.reading = true; why = "Reading cards show the sentence first, so you practise reading the sentence."; }
  if (goal === "words") { types.vocab_recognition = true; types.cloze = !few; why = "Word cards drill the word itself; a cloze card keeps it in a sentence."; }
  if (!few && goal !== "words") types.vocab_recognition = true;
  showSuggestion({ card_types: types, cloze_layout: few ? "multi" : "single", screenshots: $("quiz-picture").checked }, why);
});

$("describe-go").addEventListener("click", async () => {
  const description = $("describe-text").value.trim();
  if (!description) { toast("Describe the cards you want first.", true); return; }
  $("describe-go").disabled = true;
  try {
    const s = await api("/api/card-helper", { method: "POST", body: { description } });
    showSuggestion(s, s.explanation || "");
  } catch (e) {
    toast(e.message, true);
    if (e.data?.code === "no_ai") showTab("meanings");
  } finally { $("describe-go").disabled = false; }
});

$("suggestion-apply").addEventListener("click", async () => {
  if (!suggestion) return;
  for (const [key, id] of Object.entries(CARD_TYPE_BOXES)) $(id).checked = !!suggestion.card_types[key];
  $("set-cloze-layout").value = suggestion.cloze_layout;
  $("set-shots").checked = suggestion.screenshots;
  await saveCardSettings();
  $("suggestion").hidden = true;
});

// ------------------------------------------------------------------ AI meanings

function providerPreset() { return (current?.ai_providers || {})[$("ai-provider").value] || {}; }

function showAiSettings(cfg) {
  const select = $("ai-provider");
  if (!select.options.length) {
    for (const [key, p] of Object.entries(cfg.ai_providers)) select.append(new Option(p.label, key));
  }
  select.value = cfg.ai.provider || "openai";
  $("ai-enabled").checked = cfg.ai.enabled;
  $("ai-url").value = cfg.ai.base_url || providerPreset().base_url || "";
  $("ai-model").value = cfg.ai.model || providerPreset().model || "";
  $("ai-key").value = "";
  syncKeyRow(cfg.ai.has_key);
}
function syncKeyRow(hasKey) {
  const needs = providerPreset().key !== false;
  $("ai-key-row").hidden = !needs;
  $("ai-key-note").textContent = needs
    ? (hasKey ? "A key is saved. Leave the box empty to keep it." : "The key is saved in ytmine's config.json on this computer.")
    : "No key needed for a model on this computer.";
}
$("ai-provider").addEventListener("change", () => {
  const p = providerPreset();
  $("ai-url").value = p.base_url || "";
  $("ai-model").value = p.model || "";
  syncKeyRow(current?.ai.has_key);
});

async function saveAi() {
  const body = {
    enabled: $("ai-enabled").checked, provider: $("ai-provider").value,
    base_url: $("ai-url").value.trim(), model: $("ai-model").value.trim(),
  };
  if ($("ai-key").value.trim()) body.api_key = $("ai-key").value.trim();
  current = await api("/api/settings", { method: "PUT", body: { ai: body } });
  showAiSettings(current);
}
$("ai-save").addEventListener("click", async () => {
  try { await saveAi(); $("ai-result").textContent = "Saved."; } catch (e) { $("ai-result").textContent = e.message; }
});
$("ai-test").addEventListener("click", async () => {
  $("ai-result").textContent = "Asking…";
  try {
    await saveAi();
    const r = await api("/api/ai/test", { method: "POST" });
    $("ai-result").textContent = `It works. In ${r.sentence} the AI read ${r.word} as ${r.sense.pinyin || "?"}: ${r.sense.definition || r.sense.gloss}.`;
  } catch (e) { $("ai-result").textContent = e.message; }
});

// ------------------------------------------------------------------ small helpers

let setupInfo = null; // GET /api/setup: the languages ytmine knows and what each downloads
let dictData = null; // GET /api/dictionaries
let dictTimer = 0;

function h(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}
function langName(code) {
  const found = setupInfo && setupInfo.available.find((l) => l.code === code);
  return (found && found.name) || LANG_NAMES[code] || code;
}
function megabytes(n) { return n >= 10 ? `${Math.round(n)} MB` : `${Math.round(n * 10) / 10} MB`; }
async function loadSetupInfo() {
  if (!setupInfo) setupInfo = await api("/api/setup");
  return setupInfo;
}
function enabledLanguages() { return (current && current.languages) || state.languages || []; }

// What an imported dictionary holds, in plain words.
const ROLE_WORDS = {
  terms: "words", term: "words", words: "words", word: "words", kanji: "kanji", frequency: "word frequency",
  frequencies: "word frequency", pitch: "pitch accent", pitches: "pitch accent", grammar: "grammar",
  names: "names", name: "names",
};
function rolesText(roles) {
  const words = [...new Set((roles || []).map((r) => ROLE_WORDS[r] || r))];
  return words.length ? `Holds: ${words.join(", ")}` : "";
}

const PENDING = ["queued", "downloading", "importing"];
function progressText(item) {
  const got = item.received || 0, total = item.total || 0;
  if (item.state === "importing") return "importing…";
  if (item.state === "queued") return "waiting…";
  if (total) return `${Math.round((got / total) * 100)}% (${megabytes(got / 1048576)} of ${megabytes(total / 1048576)})`;
  return got ? `${megabytes(got / 1048576)} so far` : "working…";
}
function progressBar(item) {
  const bar = h("progress");
  bar.max = 100;
  if (item.total) bar.value = Math.min(100, ((item.received || 0) / item.total) * 100);
  return bar;
}
function anythingLoading(data) {
  return (data.resources || []).some((r) => r.state === "loading")
    || (data.recommended || []).some((r) => r.job && PENDING.includes(r.job.state));
}

// ------------------------------------------------------------------ languages

async function showLanguageBoxes() {
  const box = $("lang-boxes");
  box.textContent = "";
  let info;
  try { info = await loadSetupInfo(); } catch (e) { box.textContent = e.message; return; }
  const on = enabledLanguages();
  for (const l of info.available) {
    const label = h("label", "check");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = on.includes(l.code);
    input.addEventListener("change", async () => {
      const next = info.available.map((x) => x.code).filter((code) =>
        code === l.code ? input.checked : enabledLanguages().includes(code));
      if (!next.length) { input.checked = true; toast("Keep at least one language on.", true); return; }
      try {
        current = await api("/api/settings", { method: "PUT", body: { languages: next } });
        afterLanguagesChanged();
        toast("Saved.");
      } catch (e) { input.checked = !input.checked; toast(e.message, true); }
    });
    label.append(input, h("span", "", l.name));
    box.append(label);
  }
}

// ------------------------------------------------------------------ whisper

function showWhisperSettings(cfg) {
  const w = cfg.whisper;
  if (!w) return;
  $("set-whisper").checked = !!w.enabled;
  $("set-whisper-model").value = w.model || "auto";
  $("set-whisper-model").disabled = !w.enabled;
  $("set-whisper-auto").checked = !!w.replace_auto;
  $("set-whisper-auto").disabled = !w.enabled;
  const device = w.device === "cuda" ? "uses your graphics card" : w.device === "cpu" ? "uses the processor" : "";
  $("whisper-status").textContent = w.installed
    ? "Whisper is installed" + (device ? " and " + device : "") + "."
    : "Whisper is not installed yet.";
  $("whisper-install").hidden = !!w.installed;
}

async function saveWhisperSettings() {
  try {
    current = await api("/api/settings", {
      method: "PUT",
      body: { whisper: { enabled: $("set-whisper").checked, model: $("set-whisper-model").value, replace_auto: $("set-whisper-auto").checked } },
    });
    showWhisperSettings(current);
    toast("Saved.");
  } catch (e) { toast(e.message, true); }
}
$("set-whisper").addEventListener("change", saveWhisperSettings);
$("set-whisper-model").addEventListener("change", saveWhisperSettings);
$("set-whisper-auto").addEventListener("change", saveWhisperSettings);

$("whisper-install").addEventListener("click", async () => {
  const button = $("whisper-install"), status = $("whisper-status");
  button.disabled = true;
  status.textContent = "Installing Whisper. This can take a few minutes…";
  try {
    const r = await api("/api/whisper/install", { method: "POST" });
    status.textContent = r.message || (r.ok ? "Installed." : "Could not install.");
    if (r.ok && r.restart) status.textContent += " Restart ytmine to use it.";
    if (r.ok) button.hidden = true;
  } catch (e) { status.textContent = e.message; }
  button.disabled = false;
});

function afterLanguagesChanged() {
  onLanguagesChanged(current.languages);
  showDeckNames(current);
  showOwnSettings(current);
  refreshDictionaries();
}

// ------------------------------------------------------------------ dictionaries

async function refreshDictionaries() {
  try { dictData = await api("/api/dictionaries"); } catch (e) { return; }
  showDictionaries(dictData);
}

function schedulePoll() {
  clearTimeout(dictTimer);
  if (!dictData || !anythingLoading(dictData)) return;
  dictTimer = setTimeout(async () => {
    const dialogOpen = $("settings-dialog").open || $("setup-dialog").open;
    if (!dialogOpen) { schedulePoll(); return; }
    await refreshDictionaries();
    if ($("setup-dialog").open) showSetupProgress();
  }, 1000);
}

async function dictCall(path, options) {
  try {
    dictData = await api(path, options);
    showDictionaries(dictData);
    return dictData;
  } catch (e) { toast(e.message, true); return null; }
}

function builtInRow(r) {
  const row = h("div", "dict-row");
  const text = h("div", "dict-main");
  text.append(h("b", "", r.title), h("div", "hint", r.about || ""));
  const stateText = { none: "Not downloaded", ready: "Ready", unavailable: "Not available" }[r.state];
  const side = h("div", "dict-side");
  if (r.state === "loading") side.append(progressBar(r), h("div", "hint", progressText(r)));
  else side.append(h("span", r.state === "ready" ? "ok" : "hint", stateText || r.state));
  if (r.error) side.append(h("div", "bad", r.error));
  row.append(text, side);
  return row;
}

// Moves one dictionary a place up or down within its language, then puts focus back on the
// button that was used (the list is redrawn from the server's answer).
async function moveDictionary(code, ids, index, step, focusKey) {
  const next = ids.slice();
  [next[index], next[index + step]] = [next[index + step], next[index]];
  const data = await dictCall("/api/dictionaries/order", { method: "PUT", body: { lang: code, ids: next } });
  if (!data) return;
  const same = $("dict-groups").querySelector(`button[data-move="${focusKey}"]`);
  // At the end of the list the button just used is disabled; its partner takes the focus.
  const other = same && same.disabled ? same.parentElement.querySelector("button[data-move]:not(:disabled)") : null;
  (other || same)?.focus();
}

function ownDictRow(d, order) {
  const row = h("div", "dict-row");
  const label = h("label", "dict-main");
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = d.enabled;
  box.addEventListener("change", () => dictCall(`/api/dictionaries/${d.id}`, { method: "PATCH", body: { enabled: box.checked } }));
  label.append(box, ` ${d.title}${d.entries ? ` (${d.entries.toLocaleString()} entries)` : ""}`);
  const roles = rolesText(d.roles);
  if (roles) label.append(h("div", "hint", roles));
  const remove = h("button", "", "Remove");
  remove.type = "button";
  remove.addEventListener("click", () => {
    if (!confirm(`Remove ${d.title}? You can import it again later.`)) return;
    dictCall(`/api/dictionaries/${d.id}`, { method: "DELETE" });
  });
  const buttons = h("div", "dict-side");
  if (order && order.ids.length > 1) {
    const at = order.ids.indexOf(d.id);
    for (const [step, text, name] of [[-1, "Up", "up"], [1, "Down", "down"]]) {
      const b = h("button", "", text);
      b.type = "button";
      b.dataset.move = `${d.id}:${name}`;
      b.setAttribute("aria-label", `Move ${d.title} ${name}`);
      b.disabled = at + step < 0 || at + step >= order.ids.length;
      b.addEventListener("click", () => moveDictionary(order.code, order.ids, at, step, b.dataset.move));
      buttons.append(b);
    }
  }
  buttons.append(remove);
  row.append(label, buttons);
  return row;
}

function recommendedRow(r) {
  const row = h("div", "dict-row");
  const text = h("div", "dict-main");
  text.append(h("b", "", r.title), h("span", "hint", ` ${megabytes(r.megabytes)}`), h("div", "hint", r.about || ""));
  if (r.homepage) {
    const a = h("a", "hint", "Homepage");
    a.href = r.homepage;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    text.append(a);
  }
  const side = h("div", "dict-side");
  const job = r.job;
  const download = (label) => {
    const b = h("button", "", label);
    b.type = "button";
    b.addEventListener("click", () => dictCall("/api/dictionaries/download", { method: "POST", body: { keys: [r.key] } }));
    return b;
  };
  if (job && PENDING.includes(job.state)) side.append(progressBar(job), h("div", "hint", progressText(job)));
  else if (job && job.state === "error") side.append(h("div", "bad", job.error || "The download failed."), download("Try again"));
  else if (r.installed || (job && job.state === "done")) side.append(h("span", "ok", "Installed"));
  else side.append(download("Download"));
  row.append(text, side);
  return row;
}

function showDictionaries(data) {
  dictData = data;
  const groups = $("dict-groups");
  groups.textContent = "";
  const langs = enabledLanguages();
  for (const code of langs) {
    const group = h("div", "dict-group");
    group.append(h("h3", "", langName(code)));
    for (const r of (data.resources || []).filter((x) => x.lang === code)) group.append(builtInRow(r));
    const mine = (data.dictionaries || []).filter((d) => d.lang === code);
    if (mine.length > 1) group.append(h("div", "hint", "The first one that is switched on decides what goes on cards."));
    const order = { code, ids: mine.map((d) => d.id) };
    for (const d of mine) group.append(ownDictRow(d, order));
    const recs = (data.recommended || []).filter((r) => r.lang === code);
    if (recs.length) group.append(h("h4", "", "Recommended downloads"));
    for (const r of recs) group.append(recommendedRow(r));
    groups.append(group);
  }
  // Dictionaries with no known language (older imports) still need a toggle and a remove button.
  const loose = (data.dictionaries || []).filter((d) => !langs.includes(d.lang));
  if (loose.length) {
    const group = h("div", "dict-group");
    group.append(h("h3", "", "Other"));
    for (const d of loose) group.append(ownDictRow(d));
    groups.append(group);
  }
  const pick = $("dict-file-lang");
  pick.textContent = "";
  for (const code of langs) pick.append(new Option(langName(code), code));
  $("dict-file-lang-row").hidden = langs.length < 2;
  schedulePoll();
}

$("dict-file").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  const form = new FormData();
  form.append("file", file);
  if (!$("dict-file-lang-row").hidden) form.append("lang", $("dict-file-lang").value);
  toast("Importing… large dictionaries take a little while.");
  try {
    const response = await fetch("/api/dictionaries", { method: "POST", body: form });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Import failed.");
    showDictionaries(data);
    toast(`Imported ${data.added.title}: ${data.added.entries.toLocaleString()} entries.`);
  } catch (err) { toast(err.message, true); }
  e.target.value = "";
});

// Yomitan zips already sitting in the user's Downloads folder.
async function findLocalDictionaries(ul, note, onlyLangs, checked) {
  const r = await api("/api/dictionaries/local");
  const found = (r.found || []).filter((f) => !onlyLangs || onlyLangs.includes(f.lang));
  ul.textContent = "";
  note.textContent = found.length
    ? `Found in ${r.folder}:`
    : `No new Yomitan dictionaries in ${r.folder}.`;
  const items = [];
  for (const f of found) {
    const li = h("li");
    const label = h("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.checked = checked;
    label.append(box, ` ${f.title} (${langName(f.lang)}${rolesText(f.roles) ? `; ${rolesText(f.roles).toLowerCase()}` : ""})`);
    li.append(label);
    ul.append(li);
    items.push({ f, box });
  }
  return items;
}

let localItems = [];
$("dict-local").addEventListener("click", async () => {
  try {
    localItems = await findLocalDictionaries($("dict-local-list"), $("dict-local-note"), null, true);
    if (localItems.length) {
      const li = h("li");
      const go = h("button", "primary", "Import the ticked ones");
      go.type = "button";
      go.addEventListener("click", async () => {
        const files = localItems.filter((x) => x.box.checked).map((x) => x.f.file);
        if (!files.length) return;
        go.disabled = true;
        toast("Importing… large dictionaries take a little while.");
        const data = await dictCall("/api/dictionaries/local", { method: "POST", body: { files } });
        if (data) {
          const bad = (data.errors || []).map((x) => `${x.file}: ${x.error}`);
          toast(bad.length ? bad.join("\n") : `Imported ${(data.added || []).length} dictionar${(data.added || []).length === 1 ? "y" : "ies"}.`, !!bad.length);
          $("dict-local-list").textContent = "";
          $("dict-local-note").textContent = "";
        } else go.disabled = false;
      });
      li.append(go);
      $("dict-local-list").append(li);
    }
  } catch (e) { toast(e.message, true); }
});

// ------------------------------------------------------------------ first run setup

let setupPick = null; // {langs: Set, downloads: Set, replaced: Set, local: [{f, box}]}
let setupLocked = false;
let setupImports = []; // the user's own zips: [{title, file, state, error}]

async function openSetup() {
  if ($("setup-dialog").open) return;
  setupLocked = true;
  setupPick = { langs: new Set(), downloads: new Set(), replaced: new Set(), local: [] };
  $("setup-step-pick").hidden = false;
  $("setup-step-progress").hidden = true;
  $("setup-local-list").textContent = "";
  $("setup-dialog").showModal();
  try {
    const info = await loadSetupInfo();
    drawSetupLanguages(info);
  } catch (e) { $("setup-langs").textContent = e.message; }
}
window.openSetup = openSetup;

// It cannot be dismissed until a language is chosen.
$("setup-dialog").addEventListener("cancel", (e) => { if (setupLocked) e.preventDefault(); });

function drawSetupLanguages(info) {
  const box = $("setup-langs");
  box.textContent = "";
  for (const l of info.available) {
    const label = h("label", "check");
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = setupPick.langs.has(l.code);
    input.addEventListener("change", () => {
      if (input.checked) {
        setupPick.langs.add(l.code);
        for (const r of l.recommended || []) if (r.default && !setupPick.replaced.has(r.key)) setupPick.downloads.add(r.key);
      } else {
        setupPick.langs.delete(l.code);
        for (const r of l.recommended || []) setupPick.downloads.delete(r.key);
      }
      drawSetupDownloads(info);
    });
    label.append(input, h("span", "", l.name));
    box.append(label);
  }
  drawSetupDownloads(info);
}

function drawSetupDownloads(info) {
  const box = $("setup-downloads");
  box.textContent = "";
  let total = 0;
  for (const l of info.available.filter((x) => setupPick.langs.has(x.code))) {
    const group = h("div", "dict-group");
    group.append(h("h3", "", l.name));
    for (const b of l.built_in || []) {
      total += b.megabytes || 0;
      const row = h("div", "dict-row");
      const text = h("div", "dict-main");
      text.append(h("b", "", b.title), h("span", "hint", ` ${megabytes(b.megabytes || 0)}, always downloaded`), h("div", "hint", b.about || ""));
      row.append(text);
      group.append(row);
    }
    for (const r of l.recommended || []) {
      const label = h("label", "check");
      const input = document.createElement("input");
      input.type = "checkbox";
      input.checked = setupPick.downloads.has(r.key);
      if (input.checked) total += r.megabytes || 0;
      input.addEventListener("change", () => {
        if (input.checked) setupPick.downloads.add(r.key); else setupPick.downloads.delete(r.key);
        drawSetupDownloads(info);
      });
      const text = h("span");
      text.append(h("b", "", r.title), h("span", "hint", ` ${megabytes(r.megabytes || 0)}`), h("div", "hint", r.about || ""));
      if (setupPick.replaced.has(r.key)) text.append(h("div", "hint", "You already have this one, so it is not downloaded."));
      label.append(input, text);
      group.append(label);
    }
    box.append(group);
  }
  $("setup-total").textContent = setupPick.langs.size ? `Total download: about ${megabytes(total)}.` : "Tick at least one language.";
  $("setup-start").disabled = !setupPick.langs.size;
}

$("setup-local").addEventListener("click", async () => {
  try {
    if (!setupPick.langs.size) { toast("Tick a language first.", true); return; }
    const info = await loadSetupInfo();
    const items = await findLocalDictionaries($("setup-local-list"), $("setup-local-note"), [...setupPick.langs], true);
    setupPick.local = items;
    // A recommended item that one of these replaces is not downloaded as well.
    const sync = () => {
      setupPick.replaced = new Set();
      for (const { f, box } of items) {
        if (!box.checked) continue;
        const lang = info.available.find((l) => l.code === f.lang);
        for (const r of (lang && lang.recommended) || []) if (f.title.startsWith(r.title)) setupPick.replaced.add(r.key);
      }
      for (const l of info.available) {
        if (!setupPick.langs.has(l.code)) continue;
        for (const r of l.recommended || []) {
          if (setupPick.replaced.has(r.key)) setupPick.downloads.delete(r.key);
          else if (r.default) setupPick.downloads.add(r.key);
        }
      }
      drawSetupDownloads(info);
    };
    items.forEach(({ box }) => box.addEventListener("change", sync));
    sync();
  } catch (e) { toast(e.message, true); }
});

$("setup-start").addEventListener("click", async () => {
  $("setup-start").disabled = true;
  try {
    const languages = [...setupPick.langs];
    dictData = await api("/api/setup", { method: "POST", body: { languages, downloads: [...setupPick.downloads] } });
    const mine = setupPick.local.filter((x) => x.box.checked).map((x) => x.f);
    setupImports = mine.map((f) => ({ title: f.title, file: f.file, state: "importing", error: null }));
    setupLocked = false;
    onLanguagesChanged(languages);
    try { current = await api("/api/settings"); showAllSettings(current); } catch (e) { /* shown on next open */ }
    $("setup-step-pick").hidden = true;
    $("setup-step-progress").hidden = false;
    $("setup-dialog").scrollTop = 0;
    showSetupProgress();
    // One at a time, so that the list shows how far it is.
    for (const one of setupImports) {
      try {
        dictData = await api("/api/dictionaries/local", { method: "POST", body: { files: [one.file] } });
        const failed = (dictData.errors || [])[0];
        one.state = failed ? "error" : "done";
        one.error = failed ? failed.error : null;
      } catch (e) { one.state = "error"; one.error = e.message; }
      showSetupProgress();
    }
    showDictionaries(dictData);
  } catch (e) {
    toast(e.message, true);
    $("setup-start").disabled = false;
  }
});

function showSetupProgress() {
  const ul = $("setup-progress");
  ul.textContent = "";
  const data = dictData || {};
  const items = [
    ...(data.resources || []).map((r) => ({ title: r.title, item: r, state: r.state === "loading" ? "downloading" : r.state, error: r.error })),
    ...setupImports.map((x) => ({ ...x, item: {} })),
    ...(data.recommended || []).filter((r) => r.job).map((r) => ({
      title: r.title, item: r.job || {}, state: r.job ? r.job.state : "done", error: r.job && r.job.error,
    })),
  ];
  for (const x of items) {
    const li = h("li", "dict-row");
    const text = h("div", "dict-main", x.title);
    const side = h("div", "dict-side");
    if (PENDING.includes(x.state)) side.append(progressBar(x.item), h("div", "hint", progressText({ ...x.item, state: x.state })));
    else if (x.state === "error" || x.error) side.append(h("div", "bad", x.error || "Failed. Try again in Settings, under Dictionaries."));
    else if (x.state === "ready" || x.state === "done") side.append(h("span", "ok", "Ready"));
    else if (x.state === "unavailable") side.append(h("span", "hint", "Not available"));
    else side.append(h("span", "hint", "Waiting"));
    li.append(text, side);
    ul.append(li);
  }
  if (!items.length) ul.append(h("li", "hint", "Nothing to download."));
  $("setup-done").textContent = (dictData && anythingLoading(dictData)) || setupImports.some((x) => x.state === "importing") ? "Done (downloads go on)" : "Done";
  schedulePoll();
}
$("setup-done").addEventListener("click", () => $("setup-dialog").close());

// ------------------------------------------------------------------ Anki: deck names and own note type

let ownLang = "zh";

function showDeckNames(cfg) {
  const box = $("deck-names");
  box.textContent = "";
  const langs = cfg.languages || [];
  for (const code of langs) {
    const label = h("label", "row", `Deck for ${langName(code)} `);
    const input = document.createElement("input");
    input.type = "text";
    input.value = (cfg.deck_names || {})[code] || "";
    input.addEventListener("change", async () => {
      try {
        current = await api("/api/settings", { method: "PUT", body: { deck_names: { [code]: input.value.trim() } } });
        toast("Saved.");
      } catch (e) { toast(e.message, true); }
    });
    label.append(input);
    box.append(label);
  }
}

function ownConfig(cfg) {
  return (cfg.custom_sends && cfg.custom_sends[ownLang]) || cfg.custom_send || { enabled: false, model: "", deck: "", fields: {} };
}

function showOwnSettings(cfg) {
  const langs = cfg.languages || [];
  if (!langs.includes(ownLang)) ownLang = langs[0] || "zh";
  const pick = $("own-lang");
  pick.textContent = "";
  for (const code of langs) pick.append(new Option(langName(code), code));
  pick.value = ownLang;
  $("own-lang-row").hidden = langs.length < 2;
  const own = ownConfig(cfg);
  $("own-enabled").checked = own.enabled;
  $("own-setup").hidden = !own.enabled;
  for (const [id, value] of [["own-model", own.model], ["own-deck", own.deck]]) {
    const select = $(id);
    if (value && ![...select.options].some((o) => o.value === value)) select.append(new Option(value, value));
    select.value = value || "";
  }
  if (own.model) showFieldRows(Object.keys(own.fields || {}), own.fields || {});
  else $("own-fields").textContent = "";
  const dl = $("own-markers");
  if (!dl.children.length) {
    for (const [name, help] of Object.entries(cfg.markers)) {
      dl.append(h("dt", "", `{${name}}`), h("dd", "", help));
    }
  }
}
$("own-lang").addEventListener("change", () => { ownLang = $("own-lang").value; showOwnSettings(current); });
function showFieldRows(names, values) {
  const table = $("own-fields");
  table.textContent = "";
  for (const name of names) {
    const row = table.insertRow();
    row.insertCell().textContent = name;
    const input = document.createElement("input");
    input.type = "text";
    input.dataset.field = name;
    input.value = values[name] || "";
    input.placeholder = "leave empty, or e.g. {sentence}";
    row.insertCell().append(input);
  }
}
$("own-enabled").addEventListener("change", () => { $("own-setup").hidden = !$("own-enabled").checked; if (!$("own-enabled").checked) saveOwn(); });
$("own-load").addEventListener("click", async () => {
  try {
    const r = await api("/api/anki/models");
    const fill = (id, items) => {
      const select = $(id), keep = select.value;
      select.textContent = "";
      for (const item of items) select.append(new Option(item, item));
      if (items.includes(keep)) select.value = keep;
    };
    fill("own-model", r.models);
    fill("own-deck", r.decks);
    await loadFields();
  } catch (e) { toast(e.message, true); }
});
async function loadFields() {
  const model = $("own-model").value;
  if (!model) return;
  try {
    const r = await api(`/api/anki/fields?model=${encodeURIComponent(model)}`);
    const own = ownConfig(current || {});
    const saved = own.model === model ? own.fields : {};
    showFieldRows(r.fields, { ...r.suggested, ...saved });
  } catch (e) { toast(e.message, true); }
}
$("own-model").addEventListener("change", loadFields);
async function saveOwn() {
  const fields = {};
  document.querySelectorAll("#own-fields input").forEach((i) => (fields[i.dataset.field] = i.value.trim()));
  try {
    current = await api("/api/settings", {
      method: "PUT",
      body: { custom_send: { lang: ownLang, enabled: $("own-enabled").checked, model: $("own-model").value || "", deck: $("own-deck").value || "", fields } },
    });
    const which = (current.languages || []).length > 1 ? ` for ${langName(ownLang)}` : "";
    toast($("own-enabled").checked ? `Send to Anki now fills your note type${which}.` : `Send to Anki uses ytmine's own note types${which}.`);
  } catch (e) { toast(e.message, true); }
}
$("own-save").addEventListener("click", saveOwn);

// ------------------------------------------------------------------ start

function showAllSettings(cfg) {
  showCardSettings(cfg);
  showAiSettings(cfg);
  showDeckNames(cfg);
  showOwnSettings(cfg);
  showLanguageBoxes();
  showWhisperSettings(cfg);
}

(async () => {
  let info = null;
  try { info = await api("/api/info"); } catch (e) { /* app.js shows the problem */ }
  if (info && info.setup_needed) openSetup();
  try {
    current = await api("/api/settings");
    showAllSettings(current);
    await refreshDictionaries();
  } catch (e) { /* the dialog keeps its defaults */ }
})();
