"use strict";

/* Casting the item in the large view to a Chromecast, and the controls for it. */

let onTv = null;       // last answer of /api/cast, while something is cast
let follow = false;    // the arrows also change the TV, after casting from this large view
let castTimer = 0;
let asked = 0;         // counts requests, so that late answers are dropped

const current = () => shown && shown.group.items[shown.index];

function castOpened() {
  $("viewer").append($("casting"));
  drawCast();
}

function castClosed() {
  follow = false;
  $("tvs").hidden = true;
  document.body.append($("casting"));
}

function castMoved(item) {
  $("tvs").hidden = true;
  drawCast();
  if (follow && onTv && onTv.item?.id !== item.id) castNow(null, item);
}

async function castNow(device, item) {
  const video = $("stage").querySelector("video");
  const at = video && !video.ended ? video.currentTime : 0;
  video?.pause();
  follow = true;
  onTv = { phase: "preparing", share: 0, item, device: onTv?.device || null, error: "" };
  $("tvs").hidden = true;
  drawCast();
  const mine = ++asked;
  try {
    await act({ do: "cast", device, item: item.id, at });
  } catch (error) {
    if (mine === asked) { onTv = { ...onTv, phase: "failed", error: error.message }; drawCast(); }
    return;
  }
  if (mine === asked) pollCast();
}

async function pollCast() {
  clearTimeout(castTimer);
  const mine = asked;
  try {
    const now = await getJson("/api/cast");
    if (mine !== asked) return;
    onTv = now.phase === "off" ? null : now;
  } catch (error) { /* asks again below */ }
  drawCast();
  if (onTv) castTimer = setTimeout(pollCast, document.hidden ? 5000 : 1000);
}

function drawCast() {
  const item = current();
  $("cast").textContent = onTv?.device ? (item && onTv.item?.id === item.id && onTv.phase !== "failed" ? "On the TV" : "Show on the TV") : "Cast";
  $("cast").disabled = $("cast").textContent === "On the TV";
  $("casting").hidden = !onTv;
  document.body.classList.toggle("on-tv", !!onTv);
  $("tv").textContent = onTv?.device ? `On ${onTv.device.name}` : "TV";
  if (!onTv) return;
  const { phase, share, device, error, media, slides } = onTv, name = device?.name || "the TV";
  const video = phase === "on" && onTv.item?.kind === "video" && media;
  const ended = video && media.state === "IDLE";
  $("cast-next").hidden = $("cast-pace").hidden = !slides;
  if (slides) {
    $("cast-text").textContent = phase === "preparing" ? `Starting random photos on ${name}…` : `Random photos on ${name}: ${onTv.item?.title || "Photo"}`;
    for (const id of ["cast-at", "cast-seek"]) $(id).hidden = true;
    $("cast-volume").parentNode.hidden = true;
    $("cast-play").hidden = false;
    $("cast-play").textContent = slides.paused ? "Play" : "Pause";
    const pace = $("cast-pace").querySelector("select");
    if (document.activeElement !== pace) pace.value = String(slides.seconds);
    return;
  }
  $("cast-text").textContent = error
    || (phase === "preparing" ? (share > 0 && share < 1 ? `Converting for ${name}: ${Math.round(share * 100)}%` : `Sending to ${name}…`)
      : `On ${name}: ${onTv.item?.title || (onTv.item?.kind === "video" ? "Video" : "Photo")}`);
  for (const id of ["cast-play", "cast-at", "cast-seek"]) $(id).hidden = !video || !!error;
  $("cast-volume").parentNode.hidden = !video || !!error || media.volume == null;
  if (!video || error) return;
  $("cast-play").textContent = ended ? "Play again" : media.state === "PAUSED" ? "Play" : "Pause";
  const seconds = media.seconds || 0, at = ended ? 0 : Math.min(media.at, seconds || media.at);
  $("cast-at").textContent = `${length(Math.floor(at))} / ${length(seconds)}`;
  $("cast-seek").max = seconds || 1;
  $("cast-seek").disabled = ended || !seconds;
  if (!$("cast-seek").matches(":active")) $("cast-seek").value = at;
  if (!$("cast-volume").matches(":active")) $("cast-volume").value = media.volume;
}

async function steer(command, value) {
  const mine = ++asked;
  clearTimeout(castTimer);
  if (command === "stop") { follow = false; onTv = null; drawCast(); }
  try {
    await act({ do: "cast_control", command, value });
  } catch (error) {
    if (mine === asked && onTv) { onTv = { ...onTv, error: error.message }; drawCast(); castTimer = setTimeout(pollCast, 3000); }
    return;
  }
  if (mine === asked) pollCast();
}

/* The TV button in the header: what each TV shows, and a way to end it, whoever started it. */
async function drawScreens() {
  const box = $("screens");
  box.replaceChildren(el("p", { textContent: "Asking your TVs…" }));
  let screens, problem = "";
  try {
    ({ screens } = await getJson("/api/cast?screens=1"));
  } catch (error) { problem = "The TVs could not be reached. Is the MediaHub server running?"; }
  if (box.hidden) return;
  const again = el("button", { type: "button", className: "more", textContent: "Look again", onclick: drawScreens });
  if (!screens?.length) {
    box.replaceChildren(el("p", { textContent: problem || "No Chromecast found. It must be on and on the same Wi-Fi as this Mac." }), again);
    return;
  }
  const part = !PAGES.includes(state.view) && state.person || state.q.trim() || state.set;
  box.replaceChildren(el("p", { className: "what", textContent: part ? "Random photos come from what the page shows now." : "Random photos come from your whole library. Search first to play only some." }), ...screens.map((tv) => {
    const text = tv.running == null ? "Does not answer" : tv.running ? `Showing: ${tv.running}` : "Nothing is being cast";
    const row = el("div", { className: "tv" }, el("p", {}, el("b", { textContent: tv.name }), el("br"), text));
    if (tv.running != null) row.append(el("button", { type: "button", textContent: "Play random photos", onclick: () => shuffle(tv, row) }));
    if (tv.running) row.append(el("button", { type: "button", textContent: "Disconnect", onclick: async (event) => {
      event.target.disabled = true;
      event.target.textContent = "Disconnecting…";
      const ours = onTv?.device?.id === tv.id;
      if (ours) { asked++; clearTimeout(castTimer); follow = false; onTv = null; drawCast(); }
      try {
        await act(ours ? { do: "cast_control", command: "stop" } : { do: "release_tv", device: tv.id });
        drawScreens();
      } catch (error) { row.firstChild.lastChild.textContent = error.message; event.target.disabled = false; event.target.textContent = "Disconnect"; }
    } }));
    return row;
  }), again);
}

async function shuffle(tv, row) {
  const mine = ++asked;
  clearTimeout(castTimer);
  follow = false;
  try {
    await act({ do: "shuffle", device: tv.id, q: state.q.trim(), set: state.set, person: state.person && !PAGES.includes(state.view) ? Number(state.person) : undefined });
  } catch (error) { row.firstChild.lastChild.textContent = error.message; return; }
  openScreens(false);
  if (mine === asked) pollCast();
}

function openScreens(open) {
  $("screens").hidden = !open;
  $("tv").setAttribute("aria-expanded", String(open));
  if (open) drawScreens();
}

async function chooseTv() {
  const box = $("tvs"), item = current();
  box.hidden = false;
  box.replaceChildren(el("p", { textContent: "Looking for Chromecasts…" }));
  let found;
  try { found = await getJson("/api/cast?look=1"); } catch (error) { found = { devices: [], problem: "The MediaHub server does not answer." }; }
  if (box.hidden || current() !== item) return;
  const again = el("button", { type: "button", textContent: "Look again", onclick: chooseTv });
  if (!found.devices.length) {
    box.replaceChildren(el("p", { textContent: found.problem || "No Chromecast found. It must be on and on the same Wi-Fi as this Mac. If macOS asked whether the app that started MediaHub may find devices on your local network, allow it: System Settings, Privacy & Security, Local Network." }), again);
    return;
  }
  box.replaceChildren(el("p", { textContent: "Show on" }), ...found.devices.map((device) => el("button", {
    type: "button", textContent: device.name, title: device.model, onclick: () => { onTv = { device }; castNow(device.id, item); },
  })));
  box.querySelector("button").focus();
}

document.getElementById("tv").onclick = () => openScreens($("screens").hidden);
addEventListener("keydown", (event) => { if (event.key === "Escape" && !$("screens").hidden) { openScreens(false); $("tv").focus(); } });
document.addEventListener("click", (event) => { if (!$("screens").hidden && event.target.isConnected && !event.target.closest("#screens, #tv")) openScreens(false); });
document.getElementById("cast").onclick = () => {
  if (onTv?.device) castNow(null, current());
  else if ($("tvs").hidden) chooseTv();
  else $("tvs").hidden = true;
};
document.getElementById("cast-next").onclick = () => steer("next");
document.querySelector("#cast-pace select").onchange = (event) => { steer("pace", Number(event.target.value)); event.target.blur(); };
document.getElementById("cast-play").onclick = () => {
  if (onTv.slides) { steer(onTv.slides.paused ? "play" : "pause"); return; }
  if (onTv.media.state === "IDLE") {
    const { item, device } = onTv;
    onTv = { phase: "preparing", share: 0, item, device, error: "" };
    drawCast();
    const mine = ++asked;
    act({ do: "cast", device: null, item: item.id }).then(() => { if (mine === asked) pollCast(); }, (error) => { onTv.error = error.message; drawCast(); });
  } else steer(onTv.media.state === "PAUSED" ? "play" : "pause");
};
document.getElementById("cast-seek").onchange = () => steer("seek", Number($("cast-seek").value));
document.getElementById("cast-volume").onchange = () => steer("volume", Number($("cast-volume").value));
document.getElementById("cast-stop").onclick = () => steer("stop");
addEventListener("DOMContentLoaded", pollCast);
