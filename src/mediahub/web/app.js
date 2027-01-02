"use strict";

const FIRST = 12;
const $ = (id) => document.getElementById(id);
const state = { q: "", kind: "", set: "", person: "", view: "" };
const PAGES = ["people", "folders", "settings"]; // views that do not show pictures
let request = new AbortController();

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

/* ---- address and controls ---- */

function readAddress() {
  const params = new URLSearchParams(location.search);
  state.q = params.get("q") || "";
  state.kind = ["photo", "video"].includes(params.get("kind")) ? params.get("kind") : "";
  state.set = params.get("set") || "";
  state.view = ["graph", ...PAGES].includes(params.get("view")) ? params.get("view") : "";
  state.person = /^\d+$/.test(params.get("person") || "") ? params.get("person") : "";
  leaveSearch();
}

// These pages do not search, so the box must not show words that have nothing to do with them.
function leaveSearch() {
  if (PAGES.includes(state.view)) state.q = state.set = "";
}

function query(extra = {}) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({ q: state.q.trim(), kind: state.kind, set: state.set, person: state.person, ...extra })) {
    if (value) params.set(key, value);
  }
  const text = params.toString();
  return text ? "?" + text : "";
}

function change(update, newStep) {
  clearTimeout(typing);
  // Filters belong to the pictures, so they lead back to them.
  if (!("view" in update) && PAGES.includes(state.view)) update = { person: "", ...update, view: "" };
  Object.assign(state, update);
  leaveSearch();
  history[newStep ? "pushState" : "replaceState"](null, "", "/" + query({ view: state.view }));
  load();
}

async function act(body) {
  let response;
  try {
    response = await fetch("/api/action", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (error) { throw new Error("The MediaHub server does not answer. Is it still running?"); }
  const answer = await response.json();
  if (!response.ok) throw new Error(response.status === 409 ? answer.error : "That did not work.");
  return answer;
}

async function getJson(address, signal) {
  const response = await fetch(address, { signal });
  if (!response.ok) throw Object.assign(new Error("status " + response.status), { status: response.status });
  return response.json();
}

/* ---- groups ---- */

async function load() {
  request.abort();
  request = new AbortController();
  const { signal } = request;
  if ($("q").value.trim() !== state.q.trim()) $("q").value = state.q;
  for (const button of $("kinds").children) {
    button.setAttribute("aria-pressed", String(button.dataset.kind === state.kind));
  }
  for (const button of $("views").children) {
    if (button.dataset.view === state.view) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
  }
  const pictures = !PAGES.includes(state.view);
  document.body.classList.toggle("page", !pictures);
  $("unset").hidden = !state.set || !pictures;
  $("unperson").hidden = $("private").hidden = $("leftout").hidden = true;
  $("kinds").hidden = $("facts").hidden = !pictures;
  try {
    if (!pictures) {
      hideGraph();
      $("total").textContent = "";
      await { people: loadPeople, folders: loadFolders, settings: loadSettings }[state.view](signal);
      return;
    }
    if (state.view === "graph" && await loadGraph(signal)) return;
    const data = await getJson("/api/clusters" + query(), signal);
    if (signal.aborted) return;
    hideGraph();
    chosenPerson(data);
    countPrivate(data);
    countLeftOut(data);
    $("total").textContent = total(data.total);
    if (data.clusters.length) $("groups").replaceChildren(...data.clusters.map((group) => section(group, signal)));
    else if (state.q.trim() || state.set || state.person) message("Nothing matches.", "Clear search", () => change({ q: "", set: "", person: "" }, true));
    else if (data.left_out) message("Your settings leave everything out here.", "Open settings", () => change({ view: "settings" }, true));
    else message(state.kind ? "Nothing of this kind yet." : "No photos or videos yet.", "Add a folder", () => change({ view: "folders" }, true));
  } catch (error) {
    if (signal.aborted) return;
    if (error.status === 410) { change({ set: "" }, false); return; }
    hideGraph();
    $("total").textContent = "";
    message("The MediaHub server does not answer. Is it still running?", "Try again", load);
  }
}

function chosenPerson(data) {
  $("unperson").hidden = !state.person;
  $("unperson").textContent = `${data.person || "Unknown person"} ×`;
}

function countLeftOut(data) {
  $("leftout").hidden = !data.left_out;
  $("leftout").textContent = `${(data.left_out || 0).toLocaleString()} left out`;
}

function total(count) {
  const number = count.toLocaleString();
  return state.q.trim() || state.set || state.person ? `${number} found` : `${number} ${count === 1 ? "item" : "items"}`;
}

function message(text, label, action) {
  const box = el("div", { className: "message" }, el("p", { textContent: text }));
  if (label) box.append(el("button", { type: "button", textContent: label, onclick: action }));
  $("groups").replaceChildren(box);
}

function length(seconds) {
  const s = Math.round(seconds);
  const pad = (n) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60;
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
}

/* Videos often begin black. This shows the first frame that is not dark, or the lightest one. */
const lightest = new Map(); // video id -> frame
const probe = el("canvas", { width: 8, height: 8 }).getContext("2d", { willReadFrequently: true });

function videoFrame(img, id, chosen) {
  let frame = lightest.get(id) || 0, best = { frame: 0, level: -1 };
  const go = (next) => { frame = next; img.src = `/preview/${id}/${frame}`; };
  const end = () => {
    lightest.set(id, best.frame);
    if (frame !== best.frame) go(best.frame);
    chosen?.(img.src);
  };
  img.addEventListener("load", () => {
    if (lightest.has(id)) { chosen?.(img.src); return; }
    probe.drawImage(img, 0, 0, 8, 8);
    const level = probe.getImageData(0, 0, 8, 8).data.reduce((sum, value, i) => sum + (i % 4 < 3 ? value : 0), 0) / 192;
    if (level > best.level) best = { frame, level };
    if (level >= 20) end();
    else go(frame + 1);
  });
  img.addEventListener("error", () => { if (frame && !lightest.has(id)) end(); });
  go(frame);
  return img;
}

function tile(group, index) {
  const item = group.items[index];
  const ratio = item.width && item.height ? item.width / item.height : 1;
  const button = el("button", { type: "button", className: "tile", onclick: () => openViewer(group, index) });
  button.style.setProperty("--ratio", Math.min(Math.max(ratio, 0.5), 2.4).toFixed(3));
  const alt = item.caption || (item.kind === "video" ? "Video" : "Photo");
  const img = el("img", { loading: "lazy", decoding: "async", alt });
  if (item.kind === "video") videoFrame(img, item.id);
  else img.src = `/preview/${item.id}/0`;
  button.append(img);
  if (item.kind === "video" && item.duration_s != null) {
    button.append(el("span", { className: "length film", textContent: length(item.duration_s) }));
  }
  if (item.private) button.append(el("span", { className: "length lock", textContent: "Private" }));
  return button;
}

/* Fetches the group's next items once, however many callers ask. */
function fetchMore(group) {
  if (group.items.length >= group.count) return Promise.resolve(false);
  group.pending ||= getJson(`/api/clusters/${group.id}` + query({ offset: group.items.length }), group.signal)
    .then((data) => { group.items.push(...data.items); return data.items.length > 0; })
    .finally(() => { group.pending = null; });
  return group.pending;
}

/* One row that scrolls sideways, with arrows for a mouse. The keyboard moves from picture to picture. */
function shelf(tiles) {
  const arrow = (side, text) => {
    const button = el("button", { type: "button", className: `slide ${side}`, textContent: text, tabIndex: -1, hidden: true,
      onclick: () => tiles.scrollBy({ left: (side === "left" ? -0.85 : 0.85) * tiles.clientWidth, behavior: "smooth" }) });
    button.setAttribute("aria-hidden", "true");
    return button;
  };
  const left = arrow("left", "‹"), right = arrow("right", "›");
  const check = () => {
    left.hidden = tiles.scrollLeft < 8;
    right.hidden = tiles.scrollLeft + tiles.clientWidth > tiles.scrollWidth - 8;
  };
  tiles.addEventListener("scroll", check, { passive: true });
  new ResizeObserver(check).observe(tiles);
  return el("div", { className: "shelf" }, tiles, left, right);
}

function section(group, signal) {
  group.signal = signal;
  group.size = group.count;
  const tiles = el("div", { className: "tiles" });
  const bar = el("div", { className: "bar" },
    el("h2", { textContent: group.name }),
    el("span", { className: "count", textContent: group.count.toLocaleString() }));
  if (canMark) bar.append(groupMark(group));
  const node = el("section", {}, bar, shelf(tiles));
  const draw = (upTo) => {
    while (tiles.children.length > upTo) tiles.lastChild.remove();
    for (let i = tiles.children.length; i < upTo; i++) tiles.append(tile(group, i));
  };
  draw(Math.min(FIRST, group.items.length));
  if (group.count <= FIRST) return node;

  const end = el("div");
  const watcher = new IntersectionObserver(async (entries) => {
    if (!entries.at(-1).isIntersecting) return;
    watcher.unobserve(end);
    try {
      if (tiles.children.length >= group.items.length) await fetchMore(group);
    } catch (error) {
      if (!signal.aborted) more.textContent = "Loading failed. Show less";
      return;
    }
    if (signal.aborted || !tiles.classList.contains("open")) return;
    draw(group.items.length);
    if (group.items.length < group.count) watcher.observe(end);
  }, { rootMargin: "800px" });
  signal.addEventListener("abort", () => watcher.disconnect());

  const more = el("button", { type: "button", className: "more" });
  const setOpen = (open) => {
    tiles.classList.toggle("open", open);
    more.textContent = open ? "Show less" : `Show all ${group.count.toLocaleString()}`;
    more.setAttribute("aria-expanded", String(open));
    more.setAttribute("aria-label", `${more.textContent} in ${group.name}`);
    if (open) watcher.observe(end);
    else { watcher.unobserve(end); draw(FIRST); }
  };
  more.onclick = () => {
    const open = !tiles.classList.contains("open");
    setOpen(open);
    if (!open && node.getBoundingClientRect().top < 0) node.scrollIntoView();
  };
  setOpen(false);
  bar.append(more);
  node.append(end);
  return node;
}

/* ---- viewer ---- */

let shown = null; // { group, index }

function openViewer(group, index) {
  follow = false;  // a newly opened item goes to the TV only after a press on Cast
  show(group, index);
  $("viewer").showModal();
  castOpened();
}

function clearStage() {
  const video = $("stage").querySelector("video");
  if (video) { video.onerror = video.onloadedmetadata = null; video.pause(); video.removeAttribute("src"); video.load(); }
  $("stage").replaceChildren();
}

async function show(group, index) {
  const here = (shown = { group, index });
  const item = group.items[index];
  clearStage();
  $("details").replaceChildren();
  $("prev").disabled = index === 0;
  $("next").disabled = index >= group.count - 1;
  if (item.kind === "photo") {
    $("stage").append(el("img", { src: `/preview/${item.id}/0`, alt: item.caption || "Photo" }));
  } else {
    const video = el("video", { controls: true, preload: "metadata", poster: `/preview/${item.id}/${lightest.get(item.id) || 0}`, src: `/media/${item.id}` });
    if (!lightest.has(item.id)) videoFrame(new Image(), item.id, (src) => { video.poster = src; });
    video.onerror = () => showFrames(here, item);
    video.onloadedmetadata = () => { if (!video.videoWidth) showFrames(here, item); };
    $("stage").append(video);
  }
  castMoved(item);
  try {
    const detail = await getJson(`/api/assets/${item.id}`);
    if (shown === here) details(detail);
    if (shown === here) $("details").append(viewerMarks(group, index));
  } catch (error) {
    if (shown === here) $("details").replaceChildren(el("p", { textContent: "The details could not be loaded." }));
  }
}

async function showFrames(here, item) {
  if (shown !== here) return;
  clearStage();
  const box = el("div", { className: "frames" }, el("p", { textContent: "This browser can't play this video. These are frames from it." }));
  $("stage").append(box);
  try {
    const { frames } = await getJson(`/api/assets/${item.id}`);
    box.append(...frames.map((frame) => el("img", { src: `/preview/${item.id}/${frame}`, alt: "" })));
  } catch (error) { /* the text above is enough */ }
}

function details(d) {
  const size = d.size_bytes < 1e6 ? `${Math.ceil(d.size_bytes / 1e3)} KB` : `${(d.size_bytes / 1e6).toFixed(1)} MB`;
  const taken = new Date(d.taken_at || NaN);
  const rows = [
    [d.taken_at_source === "mtime" ? "File date" : "Taken", isNaN(taken) ? "" : taken.toLocaleString([], { dateStyle: "medium", timeStyle: "short" })],
    ["Text in the picture", d.visible_text],
    ["Size", (d.width && d.height ? `${d.width} × ${d.height}, ` : "") + size],
    ["Length", d.duration_s == null ? "" : length(d.duration_s)],
    ["Camera", d.camera],
    ["File", d.path],
  ];
  const list = el("dl");
  for (const [name, value] of rows) {
    if (value) list.append(el("dt", { textContent: name }), el("dd", { textContent: value }));
  }
  const tags = el("div", { className: "tags" }, ...d.tags.map((tag) => el("button", {
    type: "button", textContent: tag,
    onclick: () => { $("viewer").close(); change({ q: tag, set: "", person: "" }, true); scrollTo(0, 0); },
  })));
  $("details").replaceChildren(el("p", { textContent: d.caption || "No description yet." }), tags, peopleIn(d), list);
}

async function move(step) {
  if (!shown) return;
  const here = shown, index = here.index + step;
  if (index < 0 || index >= here.group.count) return;
  try {
    if (index >= here.group.items.length) await fetchMore(here.group);
  } catch (error) { return; }
  if (shown === here && index < here.group.items.length) show(here.group, index);
}

$("prev").onclick = () => move(-1);
$("next").onclick = () => move(1);
$("close").onclick = () => $("viewer").close();
$("viewer").addEventListener("close", () => { shown = null; clearStage(); castClosed(); });
$("viewer").addEventListener("keydown", (event) => {
  if (["VIDEO", "INPUT"].includes(event.target.tagName) || event.metaKey || event.ctrlKey || event.altKey) return;
  if (event.key === "ArrowLeft") move(-1);
  else if (event.key === "ArrowRight") move(1);
  else return;
  event.preventDefault();
});

/* ---- private items: shown here, but left out of random photos on the TV ---- */

let canMark = false; // the server knows private items
let stale = false;   // the page behind the large view must be drawn again

function countPrivate(data) {
  canMark = data.private !== undefined;
  $("private").hidden = !data.private;
  $("private").textContent = `${(data.private || 0).toLocaleString()} private`;
  if (!data.private) openPrivate(false);
}

/* Covers what the group shows now, with the filters in use. */
function markGroup(group, on) {
  return act({ do: "private", on, group: group.id, q: state.q.trim(), kind: state.kind, set: state.set, person: state.person ? Number(state.person) : undefined });
}

function working(text, work) {
  return el("button", { type: "button", textContent: text, onclick: async (event) => {
    event.target.disabled = true;
    try { await work(); } catch (error) { event.target.disabled = false; event.target.textContent = error.message; }
  } });
}

function groupMark(group) {
  const on = group.private < group.count;
  const button = working(on ? "Make private" : "Private. Undo", async () => { await markGroup(group, on); load(); });
  button.className = "more mark";
  button.title = on ? "Leave this group out of random photos on the TV" : "Let random photos on the TV use this group again";
  button.setAttribute("aria-label", `${button.textContent}: ${group.name}`);
  return button;
}

/* The buttons in the large view. */
function viewerMarks(group, index) {
  const box = el("div", { className: "marks" }), item = group.items[index], what = item.kind === "video" ? "video" : "photo";
  if (!canMark) return box;
  const again = () => { stale = true; if (shown?.group === group && shown.index === index) box.replaceWith(viewerMarks(group, index)); };
  box.append(working(item.private ? `This ${what} is private. Undo` : `Make this ${what} private`, async () => {
    await act({ do: "private", on: !item.private, item: item.id });
    item.private = !item.private;
    group.private += item.private ? 1 : -1;
    again();
  }));
  if (group.id != null && group.size > 1) {
    const on = group.private < group.size;
    box.append(working(on ? `Make the group “${group.name}” private (${group.size.toLocaleString()})` : `The group “${group.name}” is private. Undo`, async () => {
      await markGroup(group, on);
      for (const other of group.items) other.private = on;
      group.private = on ? group.size : 0;
      again();
    }));
  }
  box.append(el("p", { textContent: "Random photos on the TV leave private items out." }));
  return box;
}

$("viewer").addEventListener("close", () => { if (stale) { stale = false; load(); } });

async function openPrivate(open) {
  const box = $("privates");
  box.hidden = !open;
  $("private").setAttribute("aria-expanded", String(open));
  if (!open) return;
  let entries;
  try { ({ entries } = await getJson("/api/private")); } catch (error) { box.replaceChildren(el("p", { textContent: "The list could not be loaded." })); return; }
  box.replaceChildren(
    el("p", { textContent: "Random photos on the TV leave these out. You still see them here." }),
    ...entries.map((entry) => el("div", { className: "entry" },
      el("img", { src: `/preview/${entry.item}/0`, alt: "", loading: "lazy" }),
      el("p", { textContent: entry.group ? `${entry.name} (${entry.count.toLocaleString()})` : entry.name }),
      working("Undo", async () => { await act({ do: "private", on: false, entry: entry.id }); await load(); if (!box.hidden) openPrivate(true); }))));
}

$("private").onclick = () => openPrivate($("privates").hidden);
addEventListener("keydown", (event) => { if (event.key === "Escape" && !$("privates").hidden) { openPrivate(false); $("private").focus(); } });
document.addEventListener("click", (event) => { if (!$("privates").hidden && event.target.isConnected && !event.target.closest("#privates, #private")) openPrivate(false); });

/* ---- start ---- */

let typing = 0;
$("q").addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(() => change({ q: $("q").value }, false), 200);
});
for (const button of $("kinds").children) {
  button.onclick = () => { if (button.dataset.kind !== state.kind) change({ kind: button.dataset.kind }, true); };
}
for (const button of $("views").children) {
  button.onclick = () => { scrollTo(0, 0); if (button.dataset.view !== state.view || state.view === "people" && state.person) {
    const both = (view) => PAGES.includes(view);
    change({ view: button.dataset.view, ...(both(button.dataset.view) || both(state.view) ? { person: "" } : {}) }, true);
  } };
}
$("unperson").onclick = () => change({ person: "" }, true);
$("leftout").onclick = () => { change({ view: "settings" }, true); scrollTo(0, 0); };
$("unset").onclick = () => change({ set: "" }, true);
addEventListener("popstate", () => { $("viewer").close(); readAddress(); load(); });

readAddress();
load();
