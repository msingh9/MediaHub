"use strict";

/* Settings: the theme, and what the library includes. */

/* ---- themes ---- */

// Background, cards, text and accent. All other colours are worked out from these four.
const THEMES = [
  ["light", "Daylight", ["#f5f6f8", "#ffffff", "#16181d", "#2f5fe0"]],
  ["sand", "Sand", ["#f3ece1", "#fffaf2", "#2e251b", "#b4531f"]],
  ["blossom", "Blossom", ["#fbeff3", "#ffffff", "#33202a", "#c02b6b"]],
  ["mint", "Mint", ["#e9f4ef", "#ffffff", "#14261f", "#0c7a5b"]],
  ["dark", "Night", ["#121316", "#1c1e23", "#eceef2", "#7aa5ff"]],
  ["midnight", "Deep blue", ["#0b1226", "#141d38", "#e6ebfa", "#8fb4ff"]],
  ["forest", "Forest", ["#0f1a15", "#18261f", "#e5efe8", "#74d3a0"]],
  ["ember", "Ember", ["#1b1210", "#291c18", "#f6e9e3", "#ff9468"]],
];
const PARTS = ["Background", "Cards", "Text", "Accent"];
const darkMac = matchMedia("(prefers-color-scheme: dark)");
let look = { theme: "auto", own: [] };

const rgb = (hex) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16));
const mix = (a, b, share) => "#" + rgb(a).map((v, i) => Math.round(v * share + rgb(b)[i] * (1 - share)).toString(16).padStart(2, "0")).join("");
const light = (hex) => rgb(hex).reduce((sum, v, i) => sum + [0.2126, 0.7152, 0.0722][i] * (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4), 0);
const contrast = (a, b) => { const [low, high] = [light(a), light(b)].sort((x, y) => x - y); return (high + 0.05) / (low + 0.05); };
const isDark = () => document.documentElement.dataset.dark === "true";

/* The colour, moved towards the text colour until it can be read on the background and on cards. */
function readable(colour, [bg, panel, text], least = 4.5) {
  for (let share = 1; share > 0; share -= 0.05) {
    const tried = mix(colour, text, share);
    if (Math.min(contrast(tried, bg), contrast(tried, panel)) >= least) return tried;
  }
  return text;
}

function variables(colours) {
  const [bg, panel, text, accent] = colours, dark = light(bg) < 0.2;
  return {
    "--bg": bg, "--panel": panel, "--text": text, "--accent": accent,
    "--muted": readable(mix(text, bg, 0.62), colours), "--link": readable(accent, colours),
    "--line": mix(text, panel, dark ? 0.17 : 0.13), "--tile": mix(text, bg, 0.09), "--soft": mix(accent, panel, dark ? 0.2 : 0.11),
    "--pill": dark ? mix(text, panel, 0.25) : panel,
    "--on-accent": contrast("#ffffff", accent) >= contrast("#101114", accent) ? "#ffffff" : "#101114",
    "--problem": dark ? "#ffb4ab" : "#b3261e", "color-scheme": dark ? "dark" : "light",
  };
}

function coloursOf(theme) {
  const ready = (id) => THEMES.find(([name]) => name === id)?.[2];
  return look.own.find((one) => one.id === theme)?.colours || ready(theme) || ready(darkMac.matches ? "dark" : "light");
}

function paint(colours = coloursOf(look.theme), keep = true) {
  const vars = variables(colours), root = document.documentElement, dark = vars["color-scheme"] === "dark";
  for (const name in vars) root.style.setProperty(name, vars[name]);
  root.dataset.dark = dark;
  if (graph) redraw();
  try { if (keep) localStorage.setItem("mediahub-look", JSON.stringify({ vars, dark, ...look })); } catch (error) { /* only the first moment of the next visit differs */ }
}

/* Shows a theme at once and keeps it in MediaHub, so every browser on this Mac gets it. */
async function keepLook(next) {
  const before = look;
  look = next;
  paint();
  try {
    await act({ do: "look", theme: look.theme, own: look.own });
  } catch (error) { look = before; paint(); throw error; }
}

try { const { theme, own } = JSON.parse(localStorage.getItem("mediahub-look")); if (theme && own) look = { theme, own }; } catch (error) { /* first visit */ }
darkMac.addEventListener("change", () => paint());
addEventListener("DOMContentLoaded", async () => {
  paint();
  try { ({ look } = await getJson("/api/settings?look=1")); paint(); } catch (error) { /* keeps the one of the last visit */ }
});

/* ---- page ---- */

function sample(colours) {
  const vars = variables(colours), box = el("span", { className: "sample" }, el("i"), el("i"), el("i"), el("i"));
  for (const name in vars) box.style.setProperty(name, vars[name]);
  return box;
}

function themeBox() {
  const box = el("section", { className: "sheet" });
  const problem = (error) => { box.querySelector(".problem")?.remove(); box.append(el("p", { className: "problem", role: "alert", textContent: error.message })); };
  const draw = (focus) => {
    const pick = (id, name, samples) => {
      const input = el("input", { type: "radio", name: "theme", checked: look.theme === id, value: id, onchange: () => {
        editor.replaceChildren();
        keepLook({ ...look, theme: id }).then(() => draw(id), (error) => { draw(id); problem(error); });
      } });
      return el("label", { className: "theme" }, input, el("span", { className: "samples" }, ...samples), el("b", { textContent: name }));
    };
    const editor = el("div");
    const mine = look.own.find((one) => one.id === look.theme);
    const tools = el("div", { className: "row" }, button("Make your own", () => edit(editor, null, draw, tools)));
    if (mine) tools.append(button(`Change “${mine.name}”`, () => edit(editor, mine, draw, tools)),
      button(`Delete “${mine.name}”`, (event) => {
        if (event.target.dataset.sure) { keepLook({ theme: "auto", own: look.own.filter((one) => one !== mine) }).then(() => draw("auto"), problem); return; }
        event.target.dataset.sure = "yes";
        event.target.textContent = "Delete it? Click again";
      }));
    box.replaceChildren(el("h2", { textContent: "Theme" }),
      el("div", { className: "themes", role: "radiogroup", ariaLabel: "Theme" },
        pick("auto", "Same as this Mac", [sample(THEMES[0][2]), sample(THEMES[4][2])]),
        ...THEMES.map(([id, name, colours]) => pick(id, name, [sample(colours)])),
        ...look.own.map((one) => pick(one.id, one.name, [sample(one.colours)]))),
      tools, editor);
    if (focus) box.querySelector(`input[value="${CSS.escape(focus)}"]`)?.focus();
  };
  draw();
  return box;
}

/* The form for a theme of the user's own. The page shows the colours while they change. */
function edit(place, old, done, tools) {
  const colours = [...(old?.colours || coloursOf(look.theme))];
  const name = el("input", { className: "field", placeholder: "Name of the theme", maxLength: 40, value: old?.name || "", autocomplete: "off", ariaLabel: "Name of the theme" });
  const note = el("p", { className: "note" });
  note.setAttribute("aria-live", "polite");
  const check = () => {
    paint(colours, false);
    const [bg, panel, text] = colours;
    note.textContent = Math.min(contrast(text, bg), contrast(text, panel)) < 4.5 ? "The text is hard to read on these colours. Choose a lighter or darker text, background or cards."
      : "You see the colours right away. Lines and quieter text are worked out from them.";
  };
  const form = el("form", { className: "editor" }, el("div", { className: "colours" }, ...PARTS.map((part, i) => el("label", {},
    el("input", { type: "color", value: colours[i], oninput: (event) => { colours[i] = event.target.value; check(); } }), part))), note,
  el("div", { className: "row" }, name, el("button", { className: "plain main", textContent: "Save theme" }), button("Cancel", () => stop())));
  const stop = () => { place.replaceChildren(); tools.hidden = false; signal.removeEventListener("abort", stop); paint(); };
  const { signal } = request; // leaving the page drops colours that were not saved
  signal.addEventListener("abort", stop);
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (!name.value.trim()) { name.focus(); return; }
    const one = { id: old?.id || "own-" + Date.now().toString(36), name: name.value.trim(), colours };
    try {
      await keepLook({ theme: one.id, own: old ? look.own.map((other) => other.id === one.id ? one : other) : [...look.own, one] });
      signal.removeEventListener("abort", stop);
      done(one.id);
    } catch (error) { note.textContent = error.message; paint(colours, false); }
  };
  tools.hidden = true;
  place.replaceChildren(form);
  check();
  form.querySelector("input").focus();
}

/* ---- what to include ---- */

const KIND_NAMES = {
  photo: ["Photos", ""], video: ["Videos", ""],
  art: ["Drawings and art", "Paintings, sketches, cartoons and posters"],
  screens: ["Screenshots and documents", "Pages, receipts, certificates and diagrams"],
  small: ["Very small pictures", "Less than 400 pixels high or wide"],
};
let choiceNames = 0;

function choiceRow(what, row, label, note, changed) {
  const group = `choice-${++choiceNames}`;
  // Random play shows photos only, so videos have two choices.
  const options = [["all", "Show"], ["here", "Not in random photos"], ["none", "Leave out"]].filter(([mode]) => mode !== "here" || row.value !== "video" || what !== "kind");
  const line = el("div", { className: "choice-row" });
  const state = el("div", { className: "choice", role: "radiogroup", ariaLabel: label }, ...options.map(([mode, text]) => el("label", {},
    el("input", { type: "radio", name: group, checked: row.mode === mode, onchange: async () => {
      line.querySelector(".problem")?.remove();
      try {
        await act({ do: "include", what, value: row.value, mode });
        row.mode = mode;
        changed();
      } catch (error) {
        line.append(el("p", { className: "problem", role: "alert", textContent: error.message }));
        for (const input of state.querySelectorAll("input")) input.checked = input.dataset.mode === row.mode;
      }
    } }), el("span", { textContent: text }))));
  state.querySelectorAll("input").forEach((input, i) => { input.dataset.mode = options[i][0]; });
  line.append(el("div", {}, el("b", { textContent: label }), el("span", { textContent: [row.count.toLocaleString(), note].filter(Boolean).join(" · ") })), state);
  return line;
}

async function loadSettings(signal) {
  const data = await getJson("/api/settings", signal);
  if (signal.aborted) return;
  const sum = el("p", { className: "sum" });
  sum.setAttribute("aria-live", "polite");
  const showSum = ({ total, left_out: out }) => {
    sum.textContent = out ? `${(total - out).toLocaleString()} of ${total.toLocaleString()} items are included.` : `All ${total.toLocaleString()} items are included.`;
  };
  showSum(data);
  const changed = async () => { try { showSum(await getJson("/api/settings", signal)); } catch (error) { /* the choice itself is saved */ } };
  const part = (title, rows) => rows.length ? [el("h3", { textContent: title }), ...rows] : [];

  const words = el("div");
  const wordRow = (row) => {
    const line = choiceRow("word", row, `“${row.label}”`, "", changed);
    line.append(el("button", { type: "button", className: "gone", textContent: "×", title: "Remove this word", ariaLabel: `Remove “${row.label}”`, onclick: async () => {
      try { await act({ do: "include", what: "word", value: row.value, mode: "all" }); line.remove(); changed(); } catch (error) { line.append(el("p", { className: "problem", textContent: error.message })); }
    } }));
    line.querySelector("input").parentNode.remove(); // a word that changes nothing is taken off the list instead
    return line;
  };
  words.append(...data.word.map(wordRow));
  const input = el("input", { className: "field", placeholder: "For example cartoon", maxLength: 60, autocomplete: "off", ariaLabel: "A word to leave out" });
  const add = el("form", { className: "row" }, input, el("button", { className: "plain", textContent: "Leave out" }));
  add.onsubmit = async (event) => {
    event.preventDefault();
    const value = input.value.trim().split(/\s+/).join(" ");
    if (!value) { input.focus(); return; }
    add.querySelector(".problem")?.remove();
    try {
      await act({ do: "include", what: "word", value, mode: "none" });
      const now = await getJson("/api/settings", signal);
      words.replaceChildren(...now.word.map(wordRow));
      showSum(now);
      input.value = "";
    } catch (error) { if (!signal.aborted) add.append(el("p", { className: "problem", role: "alert", textContent: error.message })); }
  };

  $("groups").replaceChildren(themeBox(), el("section", { className: "sheet" },
    el("h2", { textContent: "What to include" }),
    el("p", { className: "note", textContent: "“Leave out” applies to the whole library: groups, graph, search, Ask and random photos on the TV. “Not in random photos” only applies to the TV. Your files stay where they are, and you can change this at any time." }), sum,
    ...part("Kinds", data.kind.map((row) => choiceRow("kind", row, ...KIND_NAMES[row.value], changed))),
    ...part("Folders", data.folder.map((row) => choiceRow("folder", row, row.label, "", changed))),
    ...part("People", data.person.map((row) => choiceRow("person", row, row.label, "", changed))),
    el("h3", { textContent: "Words" }),
    el("p", { className: "note", textContent: "Items with this word in their description, tags or visible text." }), words, add,
    el("p", { className: "note", textContent: "Drawings, screenshots and words are found through the descriptions, so a few can be missed or wrong." })));
}
