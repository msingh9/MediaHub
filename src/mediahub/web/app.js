/* ---- state ---- */
var state = { q: "", kind: "" };

function readState() {
  var params = new URLSearchParams(window.location.search);
  state.q = params.get("q") || "";
  state.kind = params.get("kind") || "";
}

function writeState() {
  var params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.kind) params.set("kind", state.kind);
  var path = window.location.pathname + (params.toString() ? "?" + params.toString() : "");
  window.history.replaceState(null, "", path);
}

/* ---- abort controller for load ---- */
var abort = null;

/* ---- load ---- */
function load() {
  writeState();
  if (abort) abort.abort();
  abort = new AbortController();
  var params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.kind) params.set("kind", state.kind);
  var url = "/api/clusters?" + params.toString();
  fetch(url, { signal: abort.signal })
    .then(function (r) { return r.json(); })
    .then(render)
    .catch(function (err) {
      if (err.name !== "AbortError") renderError("Server did not answer.");
    });
}

/* ---- tile ---- */
function tile(item) {
  var btn = document.createElement("button");
  btn.className = "tile";
  btn.setAttribute("aria-label", item.caption || "");

  var img = document.createElement("img");
  img.loading = "lazy";
  img.decoding = "async";
  img.src = "/preview/" + item.id + "/0";
  img.alt = item.caption || "";
  if (!item.width || !item.height) {
    img.style.aspectRatio = "1";
  }
  btn.appendChild(img);

  if (item.kind === "video" && item.duration_s != null) {
    var mins = Math.floor(item.duration_s / 60);
    var secs = Math.floor(item.duration_s % 60);
    var label = mins + ":" + (secs < 10 ? "0" : "") + secs;
    var badge = document.createElement("span");
    badge.style.cssText = "position:absolute;bottom:4px;right:4px;background:rgba(0,0,0,.7);color:#fff;padding:2px 5px;border-radius:3px;font-size:11px;";
    badge.textContent = label;
    btn.style.position = "relative";
    btn.appendChild(badge);
  }

  btn.addEventListener("click", function () { openViewer(item); });
  return btn;
}

/* ---- group ---- */
function group(cluster) {
  var div = document.createElement("div");
  div.className = "group";
  div.dataset.clusterId = cluster.id;

  var h3 = document.createElement("h3");
  h3.textContent = cluster.name + " (" + cluster.count + ")";
  div.appendChild(h3);

  var tiles = document.createElement("div");
  tiles.className = "group-tiles";
  div.appendChild(tiles);

  var loaded = 0;
  var allLoaded = cluster.count <= 12;

  function showMore() {
    if (allLoaded) return;
    var offset = tiles.querySelectorAll(".tile").length;
    var params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    if (state.kind) params.set("kind", state.kind);
    params.set("offset", offset);
    fetch("/api/clusters/" + cluster.id + "?" + params.toString())
      .then(function (r) { return r.json(); })
      .then(function (data) {
        data.items.forEach(function (item) { tiles.appendChild(tile(item)); });
        loaded += data.items.length;
        if (loaded >= cluster.count) {
          allLoaded = true;
          var btn = div.querySelector(".show-all");
          if (btn) btn.textContent = "Show less";
        }
      });
  }

  cluster.items.forEach(function (item) {
    tiles.appendChild(tile(item));
    loaded++;
  });

  if (cluster.count > 12) {
    var showBtn = document.createElement("button");
    showBtn.className = "show-all";
    showBtn.textContent = "Show all " + cluster.count;
    showBtn.addEventListener("click", showMore);
    div.appendChild(showBtn);

    var sentinel = document.createElement("div");
    sentinel.style.height = "1px";
    var observer = new IntersectionObserver(function (entries) {
      if (entries[0].isIntersecting) { showMore(); observer.disconnect(); }
    });
    observer.observe(sentinel);
    div.appendChild(sentinel);
  }

  return div;
}

/* ---- viewer ---- */
var viewer = null;
var currentViewerItem = null;
var currentClusterItems = [];
var currentViewerIndex = -1;

function openViewer(item) {
  viewer = document.getElementById("viewer");
  var mediaDiv = document.getElementById("viewer-media");
  var detailsDiv = document.getElementById("viewer-details");
  mediaDiv.innerHTML = "";
  detailsDiv.innerHTML = "";

  var groupEl = document.querySelector('.group[data-cluster-id="' + (item.clusterId || "") + '"]');
  if (!groupEl) {
    var allGroups = document.querySelectorAll(".group");
    for (var g = 0; g < allGroups.length; g++) {
      var tiles = allGroups[g].querySelectorAll(".tile");
      for (var t = 0; t < tiles.length; t++) {
        var img = tiles[t].querySelector("img");
        if (img && img.src.indexOf("/preview/") !== -1) {
          var parts = img.src.split("/preview/")[1].split("/")[0];
          if (parts == item.id) {
            groupEl = allGroups[g];
            break;
          }
        }
      }
      if (groupEl) break;
    }
  }

  var params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.kind) params.set("kind", state.kind);

  fetch("/api/assets/" + item.id + "?" + params.toString())
    .then(function (r) { return r.json(); })
    .then(function (detail) {
      if (detail.kind === "video") {
        var video = document.createElement("video");
        video.controls = true;
        video.preload = "metadata";
        video.src = "/media/" + item.id;
        video.addEventListener("error", function () {
          mediaDiv.innerHTML = "";
          if (detail.frames && detail.frames.length > 0) {
            detail.frames.forEach(function (frame) {
              var img = document.createElement("img");
              img.src = "/preview/" + item.id + "/" + frame;
              img.style.maxWidth = "100%";
              img.style.maxHeight = "80vh";
              mediaDiv.appendChild(img);
            });
          } else {
            var p = document.createElement("p");
            p.textContent = "This browser can't play this video.";
            mediaDiv.appendChild(p);
          }
        });
        mediaDiv.appendChild(video);
      } else {
        var img = document.createElement("img");
        img.src = "/preview/" + item.id + "/0";
        mediaDiv.appendChild(img);
      }

      var p;
      if (detail.caption) { p = document.createElement("p"); p.textContent = "Caption: " + detail.caption; detailsDiv.appendChild(p); }
      if (detail.tags && detail.tags.length) {
        p = document.createElement("p");
        p.textContent = "Tags: ";
        detailsDiv.appendChild(p);
        detail.tags.forEach(function (tag) {
          var btn = document.createElement("button");
          btn.className = "tag";
          btn.textContent = tag;
          btn.addEventListener("click", function () { state.q = tag; load(); });
          p.appendChild(btn);
        });
      }
      if (detail.visible_text) { p = document.createElement("p"); p.textContent = "Text: " + detail.visible_text; detailsDiv.appendChild(p); }
      if (detail.taken_at) { p = document.createElement("p"); p.textContent = "Taken: " + detail.taken_at; detailsDiv.appendChild(p); }
      if (detail.size_bytes) { p = document.createElement("p"); p.textContent = "Size: " + detail.size_bytes + " bytes"; detailsDiv.appendChild(p); }
      if (detail.camera) { p = document.createElement("p"); p.textContent = "Camera: " + detail.camera; detailsDiv.appendChild(p); }
      if (detail.path) { p = document.createElement("p"); p.textContent = "Path: " + detail.path; detailsDiv.appendChild(p); }
    })
    .catch(function () {
      mediaDiv.innerHTML = "";
      var p = document.createElement("p");
      p.textContent = "Could not load details.";
      detailsDiv.appendChild(p);
    });

  viewer.showModal();
}

function closeViewer() {
  var video = viewer.querySelector("video");
  if (video) video.pause();
  viewer.close();
}

document.getElementById("viewer-close").addEventListener("click", closeViewer);
document.getElementById("viewer").addEventListener("click", function (e) {
  if (e.target === this) closeViewer();
});
document.getElementById("viewer-prev").addEventListener("click", function () {
  var params = new URLSearchParams();
  if (state.q) params.set("q", state.q);
  if (state.kind) params.set("kind", state.kind);
  if (currentViewerItem) {
    var prevId = currentViewerItem.id;
    var params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    if (state.kind) params.set("kind", state.kind);
    fetch("/api/clusters/" + prevId + "?" + params.toString())
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var items = data.items;
        var idx = items.findIndex(function (i) { return i.id === prevId; });
        if (idx > 0) openViewer(items[idx - 1]);
      });
  }
});
document.getElementById("viewer-next").addEventListener("click", function () {
  if (currentViewerItem) {
    var params = new URLSearchParams();
    if (state.q) params.set("q", state.q);
    if (state.kind) params.set("kind", state.kind);
    fetch("/api/clusters/" + currentViewerItem.id + "?" + params.toString())
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var items = data.items;
        var idx = items.findIndex(function (i) { return i.id === currentViewerItem.id; });
        if (idx < items.length - 1) openViewer(items[idx + 1]);
      });
  }
});

document.addEventListener("keydown", function (e) {
  if (e.key === "Escape" && viewer && viewer.open) closeViewer();
});

/* ---- render ---- */
function render(data) {
  var main = document.getElementById("groups");
  main.innerHTML = "";

  var totalEl = document.getElementById("total");
  totalEl.textContent = data.total + " result" + (data.total !== 1 ? "s" : "");

  if (!data.clusters || data.clusters.length === 0) {
    if (state.q) {
      var msg = document.createElement("p");
      msg.className = "message";
      msg.textContent = "Nothing matches.";
      var btn = document.createElement("button");
      btn.textContent = "Clear search";
      btn.addEventListener("click", function () { state.q = ""; load(); });
      msg.appendChild(btn);
      main.appendChild(msg);
    } else {
      var msg = document.createElement("p");
      msg.className = "message";
      msg.textContent = "No media yet.";
      main.appendChild(msg);
    }
    return;
  }

  data.clusters.forEach(function (cluster) {
    main.appendChild(group(cluster));
  });
}

function renderError(msg) {
  var main = document.getElementById("groups");
  main.innerHTML = "";
  var p = document.createElement("p");
  p.className = "message";
  p.textContent = msg;
  main.appendChild(p);
}

/* ---- search ---- */
var debounce = null;
document.getElementById("q").addEventListener("input", function () {
  clearTimeout(debounce);
  var el = this;
  debounce = setTimeout(function () { state.q = el.value; load(); }, 200);
});

/* ---- kind buttons ---- */
document.querySelectorAll("#kind-buttons button").forEach(function (btn) {
  btn.addEventListener("click", function () {
    document.querySelectorAll("#kind-buttons button").forEach(function (b) { b.setAttribute("aria-pressed", "false"); });
    btn.setAttribute("aria-pressed", "true");
    state.kind = btn.dataset.kind;
    load();
  });
});

/* ---- popstate ---- */
window.addEventListener("popstate", function () { readState(); load(); });

/* ---- init ---- */
readState();
load();
