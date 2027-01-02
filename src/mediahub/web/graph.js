"use strict";

/* Graph view: every item is a node, linked to the items it looks most like. */

const SIZE = 16;       // side of a picture, in graph units
const REACH = 200;     // nodes further apart than this do not push each other
const thumbs = new Map(); // item id -> ImageBitmap, or null while loading or failed
const canvas = document.querySelector("#graph canvas");
const pen = canvas.getContext("2d");
let graph = null;      // { nodes, links, groups, heat, moved }
let camera = { x: 0, y: 0, zoom: 1 };
let hover = null, drag = null, frame = 0;

/* ---- loading ---- */

/* Shows the graph. False when nothing matches, so the page shows its usual message. */
async function loadGraph(signal) {
  const data = await getJson("/api/graph" + query(), signal);
  if (signal.aborted) return true;
  if (!data.nodes.length) { countPrivate(data); return false; }
  const before = new Map(graph && graph.nodes.length <= data.nodes.length * 3 ? graph.nodes.map((node) => [node.id, node]) : []);
  const groups = new Map(data.groups.map((group, i) => [group.id, {
    ...group, angle: i * 2.39996, far: 110 * Math.sqrt(i), hue: Math.round((i * 137.5) % 360), items: [], x: 0, y: 0 }]));
  const nodes = data.nodes.map((item) => {
    const group = groups.get(item.group), old = before.get(item.id);
    const angle = group.items.length * 2.39996, far = 8 * Math.sqrt(group.items.length);
    const ratio = Math.min(Math.max(item.width && item.height ? item.width / item.height : 1, 0.5), 2);
    const node = {
      ...item, group, near: [], pulls: 0, vx: 0, vy: 0,
      x: old ? old.x : Math.cos(group.angle) * group.far + Math.cos(angle) * far,
      y: old ? old.y : Math.sin(group.angle) * group.far + Math.sin(angle) * far,
      w: SIZE * Math.sqrt(ratio), h: SIZE / Math.sqrt(ratio),
    };
    group.items.push(node);
    return node;
  });
  const links = data.links.map(([a, b, score]) => ({ a: nodes[a], b: nodes[b], score }));
  for (const { a, b } of links) { a.near.push(b); b.near.push(a); if (a.group === b.group) { a.pulls++; b.pulls++; } }
  graph = { nodes, links, groups: [...groups.values()], heat: 1, moved: false };
  hover = drag = null;
  $("hint").hidden = true;
  document.body.classList.add("graph");
  $("graph").hidden = false;
  $("groups").hidden = true;
  chosenPerson(data);
  countPrivate(data);
  countLeftOut(data);
  $("total").textContent = total(data.total) + (nodes.length < data.total ? `, ${nodes.length.toLocaleString()} drawn` : "");
  const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
  for (let i = 0; i < (calm ? 400 : 60) && graph.heat > 0; i++) settle();
  resize();
  fit();
  fillThumbs(signal);
  return true;
}

function hideGraph() {
  graph = hover = drag = null;
  cancelAnimationFrame(frame);
  frame = 0;
  document.body.classList.remove("graph");
  $("graph").hidden = true;
  $("groups").hidden = false;
}

/* Small copies only: full previews of a whole library would fill the memory. */
function fillThumbs(signal) {
  const waiting = graph.nodes.filter((node) => !thumbs.has(node.id));
  const next = async () => {
    for (let node; !signal.aborted && (node = waiting.shift());) {
      thumbs.set(node.id, null);
      try {
        const response = await fetch(`/preview/${node.id}/0`, { signal });
        if (response.ok) thumbs.set(node.id, await createImageBitmap(await response.blob(), { resizeHeight: Math.round(node.h * 7.5), resizeQuality: "medium" }));
        redraw();
      } catch (error) {
        if (signal.aborted) thumbs.delete(node.id);
      }
    }
  };
  for (let i = 0; i < 6; i++) next();
}

/* ---- movement ---- */

/* One step of the layout: nodes push each other away, groups and the links inside them pull together. Links between groups do not pull, or the groups would lie on top of each other. */
function settle() {
  const { nodes, links, groups } = graph, heat = graph.heat;
  for (const group of groups) {
    group.x = group.y = 0;
    for (const node of group.items) { group.x += node.x / group.items.length; group.y += node.y / group.items.length; }
  }
  for (let i = 0; i < nodes.length; i++) {
    const a = nodes[i];
    for (let j = i + 1; j < nodes.length; j++) {
      const b = nodes[j];
      let dx = b.x - a.x, dy = b.y - a.y;
      if (dx > REACH || dx < -REACH || dy > REACH || dy < -REACH) continue;
      if (!dx && !dy) { dx = (i % 7) - 3 || 1; dy = (j % 5) - 2; }
      const d = Math.sqrt(dx * dx + dy * dy);
      let push = heat * 110 / (d * d);
      if (d < SIZE * 1.25) push += (SIZE * 1.25 - d) / d * 0.25;
      if (a.group !== b.group && d < SIZE * 6) push += heat * (SIZE * 6 - d) / d * 0.05;
      a.vx -= dx * push; a.vy -= dy * push;
      b.vx += dx * push; b.vy += dy * push;
    }
  }
  for (const { a, b } of links) {
    if (a.group !== b.group) continue;
    const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
    const pull = heat * 0.6 * (d - SIZE * 1.8) / d / Math.min(a.pulls, b.pulls);
    a.vx += dx * pull * 0.5; a.vy += dy * pull * 0.5;
    b.vx -= dx * pull * 0.5; b.vy -= dy * pull * 0.5;
  }
  for (const node of nodes) {
    node.vx += ((node.group.x - node.x) * 0.06 - node.x * 0.006) * heat;
    node.vy += ((node.group.y - node.y) * 0.06 - node.y * 0.006) * heat;
    const speed = Math.hypot(node.vx, node.vy), slow = speed > 20 ? 20 / speed : 1;
    if (node !== drag?.node) { node.x += node.vx * slow; node.y += node.vy * slow; }
    node.vx *= 0.55; node.vy *= 0.55;
  }
  graph.heat = heat < 0.01 ? 0 : heat * 0.985;
}

function redraw() {
  if (graph && !frame) frame = requestAnimationFrame(tick);
}

function tick() {
  frame = 0;
  if (!graph) return;
  if (graph.heat > 0) {
    settle();
    if (!graph.moved) fit();
    redraw();
  }
  draw();
}

/* ---- drawing ---- */

function resize() {
  const scale = devicePixelRatio || 1;
  canvas.width = Math.round(canvas.clientWidth * scale);
  canvas.height = Math.round(canvas.clientHeight * scale);
  redraw();
}

function fit() {
  let left = Infinity, right = -Infinity, top = Infinity, bottom = -Infinity;
  for (const { x, y } of graph.nodes) {
    left = Math.min(left, x); right = Math.max(right, x); top = Math.min(top, y); bottom = Math.max(bottom, y);
  }
  const room = 4 * SIZE;
  camera = {
    x: (left + right) / 2, y: (top + bottom) / 2,
    zoom: Math.min(canvas.clientWidth / (right - left + room), canvas.clientHeight / (bottom - top + room), 4),
  };
  redraw();
}

function draw() {
  const scale = devicePixelRatio || 1, width = canvas.clientWidth, height = canvas.clientHeight, { zoom } = camera;
  const style = getComputedStyle(document.documentElement), ink = (name) => style.getPropertyValue(name).trim();
  const dark = isDark();
  const lit = hover && new Set([hover, ...hover.near]);
  pen.setTransform(1, 0, 0, 1, 0, 0);
  pen.clearRect(0, 0, canvas.width, canvas.height);
  pen.setTransform(scale * zoom, 0, 0, scale * zoom, scale * (width / 2 - camera.x * zoom), scale * (height / 2 - camera.y * zoom));

  const strokes = (links, colour, alpha, thick) => {
    pen.beginPath();
    for (const { a, b } of links) { pen.moveTo(a.x, a.y); pen.lineTo(b.x, b.y); }
    pen.strokeStyle = colour; pen.globalAlpha = alpha; pen.lineWidth = thick / zoom;
    pen.stroke();
  };
  strokes(graph.links.filter(({ a, b }) => a.group === b.group), ink("--muted"), lit ? 0.15 : 0.55, 1);
  strokes(graph.links.filter(({ a, b }) => a.group !== b.group), ink("--muted"), lit ? 0.05 : 0.15, 1);
  if (hover) strokes(hover.near.map((b) => ({ a: hover, b })), ink("--accent"), 1, 2);

  const paint = (node) => {
    const x = (node.x - camera.x) * zoom + width / 2, y = (node.y - camera.y) * zoom + height / 2, edge = SIZE * zoom;
    if (x < -edge || y < -edge || x > width + edge || y > height + edge) return;
    pen.globalAlpha = lit && !lit.has(node) ? 0.15 : 1;
    const left = node.x - node.w / 2, top = node.y - node.h / 2, rim = Math.min(2 / zoom, 2);
    pen.fillStyle = `hsl(${node.group.hue} 60% ${dark ? 62 : 46}%)`;
    pen.fillRect(left - rim, top - rim, node.w + 2 * rim, node.h + 2 * rim);
    const picture = thumbs.get(node.id);
    if (picture) pen.drawImage(picture, left, top, node.w, node.h);
  };
  for (const node of graph.nodes) if (!lit?.has(node)) paint(node);
  if (lit) for (const node of lit) paint(node);

  if (lit) return;
  pen.setTransform(scale, 0, 0, scale, 0, 0);
  pen.globalAlpha = 1;
  pen.font = "600 12px system-ui, sans-serif";
  pen.textBaseline = "middle";
  const taken = [], small = graph.nodes.length <= 100;
  for (const group of [...graph.groups].sort((a, b) => b.items.length - a.items.length)) {
    const wide = pen.measureText(group.name).width + 12;
    const x = (group.x - camera.x) * zoom + width / 2 - wide / 2, y = small ? (Math.min(...group.items.map((node) => node.y)) - SIZE - camera.y) * zoom + height / 2 - 20
      : (group.y - camera.y) * zoom + height / 2 - 10;
    if (taken.some((t) => x < t.x + t.wide + 4 && t.x < x + wide + 4 && y < t.y + 24 && t.y < y + 24)) continue;
    taken.push({ x, y, wide });
    pen.globalAlpha = 0.88;
    pen.fillStyle = ink("--panel");
    pen.beginPath(); pen.roundRect(x, y, wide, 20, 5); pen.fill();
    pen.globalAlpha = 1;
    pen.fillStyle = ink("--text");
    pen.fillText(group.name, x + 6, y + 10.5);
  }
}

/* ---- pointer ---- */

function place(event) {
  const box = canvas.getBoundingClientRect(), left = event.clientX - box.left, top = event.clientY - box.top;
  return { left, top, x: (left - canvas.clientWidth / 2) / camera.zoom + camera.x, y: (top - canvas.clientHeight / 2) / camera.zoom + camera.y };
}

function nodeAt({ x, y }) {
  const slack = 3 / camera.zoom;
  return graph.nodes.findLast((n) => Math.abs(n.x - x) <= n.w / 2 + slack && Math.abs(n.y - y) <= n.h / 2 + slack) || null;
}

/* A small picture, or a frame of the video, above the caption. Its space is kept while it loads. */
function fillHint(hint, node) {
  const fits = Math.min(220 / (node.width || 4), 200 / (node.height || 3));
  const picture = el("div", { className: "picture" }, el("img", { alt: "" }));
  const img = picture.firstChild;
  if (node.kind === "video") videoFrame(img, node.id);
  else { img.onerror = () => picture.remove(); img.src = `/preview/${node.id}/0`; }
  picture.style.width = Math.round((node.width || 4) * fits) + "px";
  picture.style.height = Math.round((node.height || 3) * fits) + "px";
  if (node.kind === "video") picture.append(el("span", { className: "length", textContent: node.duration_s != null ? length(node.duration_s) : "Video" }));
  if (node.private) picture.append(el("span", { className: "length lock", textContent: "Private" }));
  hint.replaceChildren(picture, el("p", { textContent: node.caption || (node.kind === "video" ? "Video" : "Photo") }));
}

function point(node, at) {
  const hint = $("hint");
  hint.hidden = !node;
  if (node !== hover) { hover = node; canvas.classList.toggle("over-node", !!node); redraw(); if (node) fillHint(hint, node); }
  if (!node) return;
  hint.style.left = Math.max(8, Math.min(at.left + 16, canvas.clientWidth - hint.offsetWidth - 8)) + "px";
  hint.style.top = Math.max(8, at.top + 16 + hint.offsetHeight > canvas.clientHeight ? at.top - hint.offsetHeight - 12 : at.top + 16) + "px";
}

function zoomBy(factor, at = { left: canvas.clientWidth / 2, top: canvas.clientHeight / 2 }) {
  if (!graph) return;
  const zoom = Math.min(Math.max(camera.zoom * factor, 0.05), 12);
  const dx = at.left - canvas.clientWidth / 2, dy = at.top - canvas.clientHeight / 2;
  camera = { zoom, x: camera.x + dx / camera.zoom - dx / zoom, y: camera.y + dy / camera.zoom - dy / zoom };
  graph.moved = true;
  redraw();
}

canvas.addEventListener("pointerdown", (event) => {
  if (!graph || event.button) return;
  const at = place(event);
  drag = { node: nodeAt(at), left: at.left, top: at.top, camera, far: false };
  canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener("pointermove", (event) => {
  if (!graph) return;
  const at = place(event);
  if (!drag) { point(nodeAt(at), at); return; }
  if (!drag.far && Math.hypot(at.left - drag.left, at.top - drag.top) < 4) return;
  drag.far = graph.moved = true;
  point(null);
  canvas.classList.add("moving");
  if (drag.node) {
    drag.node.x = at.x; drag.node.y = at.y;
    graph.heat = Math.max(graph.heat, 0.25);
  } else {
    camera = { ...camera, x: drag.camera.x - (at.left - drag.left) / camera.zoom, y: drag.camera.y - (at.top - drag.top) / camera.zoom };
  }
  redraw();
});
function release(event) {
  const was = drag;
  drag = null;
  canvas.classList.remove("moving");
  if (!graph || !was?.node || was.far || event.type === "pointercancel") return;
  point(null);
  const { id, name, count, items } = was.node.group;
  openViewer({ id, name, size: count, private: was.node.group.private, items, count: items.length }, items.indexOf(was.node));
}
canvas.addEventListener("pointerup", release);
canvas.addEventListener("pointercancel", release);
canvas.addEventListener("pointerleave", () => { if (graph && !drag) point(null); });
canvas.addEventListener("wheel", (event) => {
  event.preventDefault();
  point(null);
  zoomBy(Math.exp(-event.deltaY * (event.deltaMode ? 0.05 : event.ctrlKey ? 0.01 : 0.002)), place(event));
}, { passive: false });
document.getElementById("closer").onclick = () => zoomBy(1.4);
document.getElementById("further").onclick = () => zoomBy(1 / 1.4);
document.getElementById("fit").onclick = () => { if (graph) { graph.moved = false; fit(); } };
new ResizeObserver(() => { if (graph) { resize(); if (!graph.moved) fit(); } }).observe(canvas);
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", redraw);
