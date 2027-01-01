"use strict";

/* Folders to look in, and the work that runs in the background. */

const STAGES = [["prepare", "Previews"], ["embed", "Likeness"], ["faces", "Faces"], ["describe", "Descriptions"]];

function workBox({ job, progress, faces_installed }) {
  const [what, folder] = job.running;
  const box = el("div", { className: "work" }, el("p", { textContent: what === "ingest" ? `Working on ${folder}` : "Looking for faces" }));
  for (const [stage, label] of STAGES) {
    if (what !== "ingest" && stage !== "faces" || stage === "faces" && !faces_installed) continue;
    box.append(el("label", {}, label, el("progress", { max: progress.total || 1, value: progress[stage] }),
      el("span", { textContent: `${progress[stage].toLocaleString()} of ${progress.total.toLocaleString()}` })));
  }
  if (job.waiting.length) box.append(el("p", { className: "note", textContent: `${job.waiting.length} more waiting` }));
  box.append(el("p", { className: "note", textContent: "This goes on when you close the page, as long as MediaHub runs. New items show up as they are ready." }),
    button("Stop", () => attempt(box, { do: "stop" })));
  return box;
}

function lastResult({ last }) {
  if (last?.result === "failed") return [el("p", { className: "problem", textContent: `The last run did not finish. ${last.text}` })];
  if (last?.result === "stopped") return [el("p", { className: "note", textContent: "Stopped. Scanning again carries on where it left off." })];
  return [];
}

/* Asks again every 2 seconds while work is running, then calls `ended`. */
function watchWork(signal, draw, ended) {
  setTimeout(async () => {
    if (signal.aborted) return;
    try {
      const now = await getJson("/api/status", signal);
      if (signal.aborted) return;
      if (now.job.running) draw(now);
      else ended();
    } catch (error) { if (!signal.aborted) watchWork(signal, draw, ended); }
  }, 2000);
}

async function loadFolders(signal) {
  const status = await getJson("/api/status", signal);
  if (signal.aborted) return;
  const again = () => { if (!signal.aborted) return loadFolders(signal); };

  const work = el("div");
  const draw = (now) => {
    work.replaceChildren(...(now.job.running ? [workBox(now)] : lastResult(now.job)));
    if (now.job.running) watchWork(signal, draw, again);
  };
  draw(status);

  const path = el("input", { className: "field", placeholder: "/Users/you/Pictures", autocomplete: "off", spellcheck: false });
  path.setAttribute("aria-label", "Path of a folder");
  path.style.flex = "1 1 260px";
  const add = el("form", { className: "row" }, button("Choose folder…", () => attempt(box, { do: "choose_folder" }, async (answer) => {
    if (!answer.path) return;
    path.value = answer.path;
    await act({ do: "add_folder", path: answer.path });
    await again();
  }), true), el("span", { textContent: "or type a path" }), path, el("button", { className: "plain", textContent: "Add" }));
  add.onsubmit = (event) => { event.preventDefault(); attempt(box, { do: "add_folder", path: path.value }, again); };
  const box = el("section", {}, el("div", { className: "bar" }, el("h2", { textContent: "Add a folder" })),
    el("p", { className: "note", textContent: "MediaHub finds the photos and videos in the folder and everything inside it. It only reads them. Nothing is moved, changed or sent anywhere." }), add);

  const rows = status.folders.map((folder) => {
    const scanned = folder.last_scan_at ? `last scanned ${new Date(folder.last_scan_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}` : "not scanned yet";
    const row = el("div", { className: "folder" });
    const text = el("div", { textContent: folder.path }, );
    text.append(el("span", { textContent: `${folder.photos.toLocaleString()} photos, ${folder.videos.toLocaleString()} videos, ${scanned}` }));
    const normal = () => row.replaceChildren(text,
      button("Scan again", () => attempt(row, { do: "scan_folder", path: folder.path }, again)),
      button("Remove", () => row.replaceChildren(text, el("span", { textContent: "Take it out of MediaHub? Your files stay where they are." }),
        button("Take out", () => attempt(row, { do: "remove_folder", path: folder.path }, again)), button("Keep", normal))));
    normal();
    return row;
  });
  $("groups").replaceChildren(work, box, el("section", {}, el("div", { className: "bar" }, el("h2", { textContent: "Your folders" })),
    ...(rows.length ? rows : [el("p", { className: "note", textContent: "None yet." })])));
}
