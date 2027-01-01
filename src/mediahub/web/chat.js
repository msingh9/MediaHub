"use strict";

/* Search by conversation. The server streams one JSON event per line. */

const IDEAS = ["Videos taken outdoors", "Sunsets by the water", "Drawings of people"];
let conversation = "";
let asking = null; // AbortController of the message being answered

function openChat(open) {
  $("chat").hidden = !open;
  document.body.classList.toggle("chatting", open);
  $("ask").setAttribute("aria-expanded", String(open));
  if (open) $("words").focus();
}

function say(node) {
  $("talk").append(node);
  $("talk").scrollTop = $("talk").scrollHeight;
  return node;
}

function freshChat() {
  asking?.abort();
  conversation = "";
  $("talk").replaceChildren(el("p", { className: "intro", textContent: "Describe what you want to see, then refine it. For example, “only the videos” or “without cars”. Your local model picks the searches." }));
  for (const idea of IDEAS) $("talk").append(el("button", { type: "button", className: "idea", textContent: idea, onclick: () => ask(idea) }));
}

async function* lines(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let rest = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    const parts = (rest + value).split("\n");
    rest = parts.pop();
    for (const part of parts) yield JSON.parse(part);
  }
}

async function ask(text) {
  if (asking) return;
  const mine = (asking = new AbortController());
  for (const old of $("talk").querySelectorAll(".idea, .intro")) old.remove();
  say(el("p", { className: "mine", textContent: text }));
  const steps = say(el("ul"));
  const wait = say(el("p", { className: "wait", textContent: "Thinking…" }));
  const add = (node) => { wait.before(node); $("talk").scrollTop = $("talk").scrollHeight; };
  const rows = new Map();
  $("send").textContent = "Stop";
  let ended = false;
  try {
    const response = await fetch("/api/chat", {
      method: "POST", signal: mine.signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, conversation, q: state.q.trim(), kind: state.kind, set: state.set, person: state.view === "people" ? "" : state.person }),
    });
    if (!response.ok) throw new Error("status " + response.status);
    for await (const event of lines(response)) {
      if (mine.signal.aborted) return;
      if (event.type === "step") {
        if (!rows.has(event.id)) { rows.set(event.id, el("li")); steps.append(rows.get(event.id)); }
        rows.get(event.id).textContent = event.text;
        $("talk").scrollTop = $("talk").scrollHeight;
      } else if (event.type === "show") {
        change({ q: "", kind: "", person: "", set: event.set }, true);
      } else if (event.type === "offer") {
        add(el("button", { type: "button", className: "idea", textContent: event.count === 1 ? "Show this item" : `Show these ${event.count.toLocaleString()} items`, onclick: () => change({ q: "", kind: "", person: "", set: event.set }, true) }));
      } else {
        ended = true;
        if (event.type === "answer") conversation = event.conversation;
        add(el("p", { textContent: event.text }));
      }
    }
    if (!ended) add(el("p", { textContent: "The answer broke off. Try again." }));
  } catch (error) {
    if (!mine.signal.aborted) add(el("p", { textContent: "The MediaHub server does not answer. Is it still running?" }));
    else if (wait.isConnected) add(el("p", { className: "wait", textContent: "Stopped." }));
  } finally {
    wait.remove();
    if (asking === mine) { asking = null; $("send").textContent = "Send"; }
  }
}

document.getElementById("ask").onclick = () => openChat($("chat").hidden);
document.getElementById("hide").onclick = () => { openChat(false); $("ask").focus(); };
document.getElementById("fresh").onclick = () => { freshChat(); if (state.set) change({ set: "" }, true); $("words").focus(); };
document.getElementById("say").addEventListener("submit", (event) => {
  event.preventDefault();
  if (asking) { asking.abort(); return; }
  const text = $("words").value.trim();
  if (!text) return;
  $("words").value = "";
  ask(text);
});
addEventListener("DOMContentLoaded", freshChat);
