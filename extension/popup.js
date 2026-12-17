"use strict";
/* The toolbar popup: this session's cards, with edit and delete, and the two export buttons.
 * Like the content script, it reaches the server only through the background worker. */

const $ = (id) => document.getElementById(id);
let cards = [];
let editingId = null;
let chosenLang = null; // the language the list shows; remembered between popups
const LANG_NAMES = { zh: "Chinese", ja: "Japanese" };
const cardCode = (c) => c.lang || "zh";
try { chosenLang = localStorage.getItem("ytmine-card-lang"); } catch (e) { /* storage blocked */ }

function say(text, ok) {
  const el = $("message");
  el.textContent = text;
  el.className = ok === undefined ? "" : ok ? "ok" : "bad";
}
const scope = () => ($("all").checked ? "all" : "new");
// Export only the language on show. With one language in the list there is nothing to scope.
const scoped = () => chosenLang && !$("lang").hidden;
const langQuery = () => (scoped() ? `&lang=${chosenLang}` : "");
const langBody = () => (scoped() ? { lang: chosenLang } : {});

function button(label, onClick, disabled = false, name = null) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  if (name) { b.setAttribute("aria-label", name); b.title = name; }
  b.disabled = disabled;
  b.addEventListener("click", onClick);
  return b;
}

async function refresh() {
  try {
    cards = (await ytmJson(`/api/cards?scope=${scope()}`)).cards;
    say("");
  } catch (e) {
    cards = [];
    say(e.message, false);
  }
  render();
}

function renderSwitch() {
  const box = $("lang");
  const codes = Object.keys(LANG_NAMES).filter((code) => cards.some((c) => cardCode(c) === code));
  // A language with nothing in it gives way to the other one.
  if (!codes.includes(chosenLang) && codes.length) chosenLang = codes[0];
  box.hidden = codes.length < 2;
  box.textContent = "";
  if (codes.length < 2) return;
  for (const code of codes) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = `${LANG_NAMES[code]} ${cards.filter((c) => cardCode(c) === code).length}`;
    b.setAttribute("aria-pressed", String(code === chosenLang));
    b.addEventListener("click", () => {
      chosenLang = code;
      try { localStorage.setItem("ytmine-card-lang", code); } catch (e) { /* storage blocked */ }
      render();
    });
    box.appendChild(b);
  }
}

function render() {
  renderSwitch();
  // With one language only, or an older choice that no longer matches, show everything listed.
  const shown = cards.filter((c) => !chosenLang || cardCode(c) === chosenLang);
  $("count").textContent = shown.length;
  $("empty").hidden = shown.length > 0 || $("message").className === "bad";
  const list = $("cards");
  list.textContent = "";
  for (const card of shown) {
    const li = document.createElement("li");
    li.appendChild(card.id === editingId ? editForm(card) : view(card));
    list.appendChild(li);
  }
}

const READING_NAMES = { zh: "Pinyin", ja: "Furigana" };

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

function view(card) {
  const lang = card.lang || "zh";
  const box = document.createElement("div");
  const zh = document.createElement("div");
  zh.className = "zh";
  zh.lang = lang;
  if (card.parts) {
    const mark = document.createElement("mark");
    mark.textContent = card.parts.target;
    zh.append(card.parts.before, mark, card.parts.after);
  } else {
    zh.textContent = card.sentence;
  }
  const py = document.createElement("div");
  py.className = "py";
  py.lang = lang;
  if (lang === "ja") py.append(rubyFromNotation(card.pinyin));
  else py.textContent = card.pinyin || "";
  const en = document.createElement("div");
  en.className = "en";
  en.textContent = card.english || "";
  const btns = document.createElement("div");
  btns.className = "btns";
  btns.append(
    button("▶", () => play(card), !card.audio_url, "Play clip"),
    button("Edit", () => { editingId = card.id; render(); }),
    button("Delete", () => remove(card)),
  );
  box.append(zh, py, en, btns);
  return box;
}

function editForm(card) {
  const form = document.createElement("form");
  const inputs = {};
  for (const [key, label] of [["sentence", "Sentence"], ["target", "Word (optional)"], ["pinyin", READING_NAMES[card.lang || "zh"] || "Reading"], ["english", "English"]]) {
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
  const btns = document.createElement("div");
  btns.className = "btns";
  const save = button("Save", () => {});
  save.type = "submit";
  btns.append(save, button("Cancel", () => { editingId = null; render(); }));
  form.appendChild(btns);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const changes = {};
    for (const key of Object.keys(inputs)) if (inputs[key].value !== (card[key] || "")) changes[key] = inputs[key].value;
    try {
      if (Object.keys(changes).length) Object.assign(card, await ytmJson(`/api/cards/${card.id}`, { method: "PATCH", body: changes }));
      editingId = null;
      render();
    } catch (e) { say(e.message, false); }
  });
  return form;
}

async function remove(card) {
  try {
    await ytmJson(`/api/cards/${card.id}`, { method: "DELETE" });
    cards = cards.filter((c) => c.id !== card.id);
    render();
  } catch (e) { say(e.message, false); }
}

async function play(card) {
  const reply = await ytmRequest(card.audio_url, { binary: true });
  if (!reply.ok) { say(ytmProblem(reply) || "Could not play the clip.", false); return; }
  const audio = new Audio(URL.createObjectURL(ytmBlobFromReply(reply)));
  audio.play().catch(() => say("Could not play the clip.", false));
}

$("download").addEventListener("click", async () => {
  const reply = await ytmRequest(`/api/export.apkg?scope=${scope()}${langQuery()}`, { binary: true });
  if (!reply.ok) {
    say(ytmProblem(reply) || (reply.data && reply.data.error) || "Export failed.", false);
    return;
  }
  const name = reply.filename || "ytmine.apkg";
  const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(ytmBlobFromReply(reply)), download: name });
  document.body.appendChild(link);
  link.click();
  link.remove();
  say(`Saved ${name}. Open it with Anki to import.`, true);
  refresh();
});

// What Send to Anki did: notes imported from ytmine's own file, notes added to the user's own
// note type, or both.
function sendMessage(r) {
  const parts = [];
  const notes = (n) => `${n} note${n === 1 ? "" : "s"}`;
  if (r.imported !== undefined) parts.push(`${notes(r.imported)} imported (ones Anki already had were updated)`);
  if (r.added !== undefined || r.updated !== undefined || r.skipped !== undefined) {
    const bits = [`${r.added || 0} added`, `${r.updated || 0} updated`];
    if (r.skipped) bits.push(`${r.skipped} skipped (already there)`);
    parts.push(`${bits.join(", ")} in your own note type`);
  }
  if (!parts.length && r.notes !== undefined) parts.push(`${notes(r.notes)} imported (ones Anki already had were updated)`);
  return `Anki: ${parts.join("; ") || "nothing to send"}.`;
}

$("anki").addEventListener("click", async () => {
  try {
    const r = await ytmJson("/api/anki/send", { method: "POST", body: { scope: scope(), ...langBody() } });
    say(sendMessage(r), true);
    refresh();
  } catch (e) { say(e.message, false); }
});

$("all").addEventListener("change", refresh);
$("options").addEventListener("click", (event) => { event.preventDefault(); YTM_API.runtime.openOptionsPage(); });
// The full ytmine page, for when ytmine runs in the background (shortcut or start at login).
$("open").addEventListener("click", async (event) => {
  event.preventDefault();
  window.open(ytmLocalServer((await ytmGetSettings()).server), "_blank");
  window.close();
});

refresh();
