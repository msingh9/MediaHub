"use strict";

/* People: name groups of faces, check what was matched, and name faces in the large view. */

const face = (id, props = {}) => el("button", { type: "button", className: "face", ...props }, el("img", { loading: "lazy", alt: "", src: `/face/${id}` }));
const button = (text, onclick, main) => el("button", { type: "button", className: main ? "plain main" : "plain", textContent: text, onclick });
const items = (count) => `${count.toLocaleString()} ${count === 1 ? "item" : "items"}`;

/* Runs an action from a button or form, and shows a problem next to it. */
async function attempt(place, body, then) {
  place.querySelector(".problem")?.remove();
  for (const control of place.querySelectorAll("button, input")) control.disabled = true;
  try {
    await then?.(await act(body));
  } catch (error) {
    place.append(el("p", { className: "problem", role: "alert", textContent: error.message }));
  }
  for (const control of place.querySelectorAll("button, input")) control.disabled = false;
}

function nameList(people) {
  return el("datalist", { id: "known" }, ...people.map((person) => el("option", { value: person.name })));
}

function nameForm(label, save) {
  const input = el("input", { className: "field", placeholder: "Who is this?", maxLength: 80, autocomplete: "off" });
  input.setAttribute("aria-label", "Name");
  input.setAttribute("list", "known");
  const form = el("form", { className: "row" }, input, el("button", { className: "plain main", textContent: label }));
  form.onsubmit = (event) => { event.preventDefault(); if (input.value.trim()) save(input.value, form); else input.focus(); };
  return form;
}

async function loadPeople(signal, count = 0) {
  if (state.person) return loadPerson(signal);
  const [data, status] = await Promise.all([getJson("/api/people?offset=" + count, signal), getJson("/api/status", signal)]);
  if (signal.aborted) return;
  const again = () => { if (!signal.aborted) return loadPeople(signal, count); };
  const nodes = [nameList(data.people), faceWork(status, signal, again)];
  if (data.people.length) {
    nodes.push(el("section", {}, el("div", { className: "bar" }, el("h2", { textContent: "People you named" })),
      el("div", { className: "cards" }, ...data.people.map((person) => el("button", {
        type: "button", className: "card", onclick: () => { change({ view: "people", person: String(person.id) }, true); scrollTo(0, 0); },
      }, el("img", { alt: "", src: person.cover ? `/face/${person.cover}` : "data:," }), el("b", { textContent: person.name }), el("span", { textContent: items(person.items) }))))));
  }
  if (data.groups.length) {
    nodes.push(el("section", {}, el("div", { className: "bar" }, el("h2", { textContent: "Who is this?" })),
      el("p", { className: "note", textContent: "Each row shows faces that look alike. Click a face that doesn't belong, then type the name. MediaHub looks for the same person in all your photos and videos." })));
    nodes.push(...data.groups.map((group) => unnamed(group, again)));
  }
  if (data.more) nodes.push(button(`Show more (${data.more.toLocaleString()} left)`, () => loadPeople(signal, count + 30)));
  $("groups").replaceChildren(...nodes);
}

function unnamed(group, again) {
  const faces = group.faces.map((id) => {
    const node = face(id, { onclick: () => node.setAttribute("aria-pressed", String(node.getAttribute("aria-pressed") === "false")) });
    node.setAttribute("aria-pressed", "true");
    node.setAttribute("aria-label", "Same person");
    node.dataset.face = id;
    return node;
  });
  const chosen = (yes) => faces.filter((node) => (node.getAttribute("aria-pressed") === "true") === yes).map((node) => Number(node.dataset.face));
  const form = nameForm("Save name", (name) => attempt(box, { do: "name", name, faces: chosen(true), without: chosen(false) }, again));
  form.append(button("Ignore", () => attempt(box, { do: "ignore", faces: chosen(true) }, again)), el("span", { className: "count", textContent: items(group.items) }));
  const box = el("section", {}, el("div", { className: "faces" }, ...faces), form);
  return box;
}

/* How far the search for faces is, and a way to start it. */
function faceWork(status, signal, again) {
  const box = el("div");
  const draw = (now) => {
    const { progress, job } = now, left = progress.prepare - progress.faces;
    if (job.running) { box.replaceChildren(workBox(now)); watchWork(signal, draw, again); return; }
    box.replaceChildren(...lastResult(job));
    if (left > 0 || !now.faces_installed) {
      const text = now.faces_installed ? `Faces have not been looked for in ${items(left)} yet.`
        : "MediaHub can find faces, so you can name them. This downloads two small models (39 MB) once. Faces are only compared on this Mac.";
      box.append(el("p", { className: "note", textContent: text }),
        button(now.faces_installed ? "Find faces" : "Download and find faces", () => attempt(box, { do: "find_faces" }, again), true));
    } else if (!progress.total) box.append(el("p", { className: "note", textContent: "No photos or videos yet. Add a folder first." }));
  };
  draw(status);
  return box;
}

async function loadPerson(signal, news = "") {
  const [person, all] = await Promise.all([getJson("/api/people/" + state.person, signal), getJson("/api/people", signal)]);
  if (signal.aborted) return;
  const body = { person: person.id };
  const again = (answer) => {
    const moved = (answer?.moved || []).map((who) => `${who.count.toLocaleString()} from ${who.name}`).join(", ");
    if (!signal.aborted) return loadPerson(signal, moved && `Also moved to ${person.name}, because they look more alike now: ${moved}.`);
  };
  const back = () => change({ view: "people", person: "" }, true);
  const input = el("input", { className: "field", value: person.name, maxLength: 80, autocomplete: "off" });
  input.setAttribute("aria-label", "Name");
  const rename = el("form", { className: "row" }, input, el("button", { className: "plain", textContent: "Rename" }));
  const remove = el("div", { className: "row" });
  const ask = () => remove.replaceChildren(button("Remove this name", () => remove.replaceChildren(
    el("span", { textContent: `Remove ${person.name}? The faces become unnamed again.` }),
    button("Remove", () => attempt(remove, { do: "forget", ...body }, back)), button("Keep", ask))));
  ask();
  rename.onsubmit = (event) => {
    event.preventDefault();
    const name = input.value.trim().replace(/\s+/g, " ").toLowerCase();
    const other = all.people.find((one) => one.id !== person.id && one.name.toLowerCase() === name);
    if (!other) return attempt(rename, { do: "rename", ...body, name: input.value }, again);
    remove.replaceChildren(el("span", { textContent: `There is already someone called ${other.name} (${items(other.items)}). Are they the same person?` }),
      button("Yes, merge them", () => attempt(remove, { do: "merge", ...body, into: other.id }, () => change({ view: "people", person: String(other.id) }, true)), true),
      button("No", ask));
  };
  const list = (title, note, faces, choices, extra) => faces.length ? [el("section", {},
    el("div", { className: "bar" }, el("h2", { textContent: title }), el("span", { className: "count", textContent: faces.length })),
    el("p", { className: "note", textContent: note }), ...(extra ? [extra] : []),
    el("div", { className: "faces" }, ...faces.map((id) => {
      const box = el("div", { className: "pick" }, el("div", { className: "face" }, el("img", { loading: "lazy", alt: "", src: `/face/${id}` })));
      box.append(el("div", { className: "row" }, ...choices.map(([text, action]) => el("button", { type: "button", textContent: text, onclick: () => attempt(box, action(id), again) }))));
      return box;
    })))] : [];
  const yes = ["Yes", (id) => ({ do: "name", name: person.name, faces: [id] })], no = ["No", (id) => ({ do: "not", ...body, faces: [id] })];
  const everyone = el("div", { className: "row" }, button(`Yes to all ${person.maybe.length}`, () => attempt(everyone, { do: "name", name: person.name, faces: person.maybe }, again)));
  $("groups").replaceChildren(nameList(all.people),
    el("div", { className: "row" }, button("‹ All people", back)),
    ...(news ? [el("p", { className: "note", role: "status", textContent: news })] : []),
    el("section", {}, el("div", { className: "bar" }, el("h2", { textContent: person.name })),
      el("div", { className: "row" }, button(`Show ${items(person.items)}`, () => { change({ view: "", q: "", kind: "", set: "", person: String(person.id) }, true); scrollTo(0, 0); }, true)), rename, remove),
    ...list(`Is this ${person.name}?`, "These look similar, but not enough to be sure.", person.maybe, [yes, no], person.maybe.length > 1 && everyone),
    ...list("Found by MediaHub", "These got the name by themselves. Your answers make the next matches better.", person.auto, [yes, no]),
    ...list("Confirmed by you", "", person.confirmed, [["Not them", no[1]]]));
}

/* The people in one item, for the details beside the large picture. */
function peopleIn(d) {
  const box = el("div", { className: "inside" });
  for (const one of d.faces) {
    const row = el("div", { className: "row" }, el("div", { className: "face" }, el("img", { alt: "", src: `/face/${one.id}` })));
    if (one.name) {
      row.append(el("button", { type: "button", className: "link", textContent: one.name, onclick: () => {
        $("viewer").close();
        change({ view: state.view === "graph" ? "graph" : "", q: "", kind: "", set: "", person: String(one.person) }, true);
        scrollTo(0, 0);
      } }));
    } else {
      const here = shown;
      const form = nameForm("Save", (name) => attempt(box, { do: "name", name, faces: [one.id] }, async () => {
        const detail = await getJson(`/api/assets/${d.id}`);
        if (shown === here) details(detail);
      }));
      form.style.flex = "1";
      row.append(form);
    }
    box.append(row);
  }
  return box;
}
