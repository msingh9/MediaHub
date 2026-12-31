/* Placeholder: the real page will load clusters from /api/clusters */
document.addEventListener("DOMContentLoaded", function () {
  var el = document.getElementById("content");
  el.textContent = "Loading…";
  fetch("/api/clusters?q=&kind=")
    .then(function (r) { return r.json(); })
    .then(function (data) {
      el.textContent = "";
      if (!data.clusters || data.clusters.length === 0) {
        el.textContent = "Nothing matches.";
        return;
      }
      data.clusters.forEach(function (group) {
        var div = document.createElement("div");
        div.className = "group";
        div.innerHTML = "<h3>" + group.name + " (" + group.count + ")</h3>";
        group.items.forEach(function (item) {
          var img = document.createElement("img");
          img.src = "/preview/" + item.id + "/0";
          img.alt = item.caption || "";
          div.appendChild(img);
        });
        el.appendChild(div);
      });
    })
    .catch(function () {
      el.textContent = "Server did not answer.";
    });
});
