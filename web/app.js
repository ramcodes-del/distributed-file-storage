"use strict";
const el = (id) => document.getElementById(id);
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const esc = (str) =>
  String(str).replace(
    /[&<>"']/g,
    (x) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[x],
  );
const date = (iso) =>
  new Date(iso).toLocaleString(undefined, {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
  });
function size(n) {
  let unit = 0;
  while (n >= 1024 && unit < 4) {
    n /= 1024;
    unit++;
  }
  return (Number.isInteger(n) ? n : n.toFixed(1)) + " " + ["B", "KiB", "MiB", "GiB", "TiB"][unit];
}
function tag(state) {
  const styles = {
    "At risk": "warn",
    Unavailable: "bad",
    Empty: "empty",
    Offline: "warn",
    Missing: "bad",
    Damaged: "bad",
  };
  return `<span class="tag ${styles[state] || ""}">${esc(state)}</span>`;
}
function blank(symbol, title, note) {
  return `<div class="blank"><div class="blankIcon">${icon(symbol)}</div>
    <h3>${title}</h3><p>${note}</p></div>`;
}
function button(action, label, symbol, id) {
  return `<button class="icon-btn ${action}" data-action="${action}" data-id="${id}"
   aria-label="${esc(label)}" title="${esc(label)}" data-op>${icon(symbol)}</button>`;
}

let state = null,
  busy = false,
  connected = false,
  loading = false;
let messageTimer,
  focusedId = null,
  sequence = 0;
function toast(message, failed = false, sticky = false) {
  clearTimeout(messageTimer);
  el("message").hidden = false;
  el("message").classList.toggle("failure", failed);
  el("message").textContent = message;
  if (!sticky) messageTimer = setTimeout(() => (el("message").hidden = true), failed ? 7000 : 4800);
}
async function request(path, method = "GET", body = null, binary = false) {
  const res = await fetch("/api/" + path, {
    method,
    body,
    headers: { "X-Shardbox": "dashboard" },
    cache: "no-store",
  });
  if (!res.ok) {
    const problem = await res.json().catch(() => ({}));
    throw new Error(problem.error || "Request failed. Check the coordinator window.");
  }
  return binary ? res : res.json();
}
function liveCount() {
  return state?.nodes.filter((n) => n.online).length ?? 0;
}
function downloadBlock(file) {
  if (!connected) return "Reconnect to the coordinator to download files.";
  if (!liveCount()) return "Downloads are paused because all storage nodes are offline.";
  if (!file) return "This file is no longer in the catalog.";
  if (file.state === "Unavailable")
    return "At least one chunk is unavailable. Restore a node holding that chunk.";
  return "";
}
function controls() {
  const writable = connected && liveCount() >= 2;
  const files = new Map(state?.files.map((f) => [f.id, f]) ?? []);
  document.querySelectorAll("[data-op]").forEach((b) => {
    if (b.dataset.action !== "download") {
      b.disabled = busy || !connected;
      return;
    }
    const file = files.get(b.dataset.id);
    const reason = downloadBlock(file);
    b.disabled = busy || Boolean(reason);
    b.title = reason || "Download " + file.name;
    if (b.id === "modalDownload") {
      el("downloadReason").textContent = reason;
      el("downloadReason").hidden = !reason;
    }
  });
  el("repair").disabled = busy || !connected || !liveCount();
  el("choose").disabled = el("sample").disabled = busy || !writable;
  el("dropTitle").textContent = connected && !writable ? "Uploads paused" : "Drag and drop files here";
  el("dropNote").textContent = connected && !writable ? "Start at least two nodes" : "Up to 64 MiB per file";
}
async function operate(label, fn) {
  if (busy) return;
  busy = true;
  sequence++;
  controls();
  toast(label, false, true);
  try {
    const message = await fn();
    toast(message);
  } catch (err) {
    toast(err.message || "Operation failed.", true);
  } finally {
    await refresh(true);
    busy = false;
    controls();
  }
}

// Each rack represents a separate Python process. Counts come from the node inventory.
function rack(id) {
  const colors = [
    ["#9cbcff", "#4f83ee", "#3157aa"],
    ["#83eddb", "#32b8a5", "#157e78"],
    ["#c3afff", "#9171ea", "#6843b9"],
  ][id - 1];
  const layer = (y) => `<g transform="translate(1 ${y})">
    <path fill="${colors[2]}" d="M0 11 26 19 52 11V19L26 28 0 19Z"/>
    <path fill="${colors[1]}" d="m0 11 26 8v9L0 19Z"/>
    <path fill="${colors[0]}" stroke="#ffffff55" stroke-width=".7" d="M0 11 25 2Q26 1.7 27 2L52 11 26 20Z"/>
    <path stroke="#f8fbff" stroke-width="1.8" d="m5 16 11 3.8"/>
    <circle cx="45" cy="17.5" r="1.6" fill="#c6ffef"/></g>`;
  return `<svg viewBox="0 0 54 53" class="rack" aria-hidden="true">${layer(23)}${layer(12)}${layer(1)}</svg>`;
}
function drawNodes() {
  const count = liveCount();
  el("health").textContent = count + " of 3 online";
  el("health").classList.toggle("degraded", count !== 3);
  const html = state.nodes
    .map((n) => {
      el("wire" + n.id).classList.toggle("down", !n.online);
      const action = n.online ? "Stop" : "Start";
      return `<article class="node ${n.online ? "" : "off"}">
      <div class="nodeTop">${rack(n.id)}<div>
        <h3 class="nodeTitle">Node 0${n.id}</h3><span class="address">Port ${n.port}</span>
      </div></div>
      <div class="nodeSize">${n.online ? `<strong>${size(n.bytes)}</strong><span>${n.count} chunk${n.count === 1 ? "" : "s"}</span>` : "Offline"}</div>
      ${
        state.external
          ? ""
          : `<button class="power" data-node="${n.id}" data-action="${action.toLowerCase()}"
      aria-label="${action} Node 0${n.id}" data-op>${icon("power")}${action}</button>`
      }
    </article>`;
    })
    .join("");
  updateHTML("nodes", html);
  const lost = state.files.filter((f) => f.state === "Unavailable").length;
  const risk = state.files.filter((f) => f.state === "At risk").length;
  const notes = [];
  if (count === 0)
    notes.push(
      "All three storage nodes are offline. Uploads and downloads are paused. Start the nodes to restore access.",
    );
  else if (lost) notes.push("Some files have a chunk with no working copy. Restore a node that holds it.");
  if (risk)
    notes.push(
      "Files marked At risk can still be downloaded. Use Verify & repair with at least two online nodes to restore copies.",
    );
  if (count === 1) notes.push("Uploads require two online nodes.");
  if (count === 2 && !risk && !lost)
    notes.push("One node is offline. New files will use the two remaining nodes.");
  el("warning").hidden = !notes.length;
  el("warning").classList.toggle("offline", count === 0);
  el("warning").textContent = notes.join(" ");
  el("pending").hidden = !state.pending;
  el("pending").textContent =
    `${state.pending} pending chunk deletions. Cleanup retries when the nodes reconnect.`;
}
function updateHTML(id, markup) {
  const target = el(id);
  if (target.lastMarkup !== markup) {
    target.innerHTML = markup;
    target.lastMarkup = markup;
  }
}
function drawFiles() {
  if (!state) return;
  const term = el("search").value.toLocaleLowerCase().trim();
  const files = state.files.filter((f) => f.name.toLocaleLowerCase().includes(term));
  el("count").textContent = state.files.length;
  el("total").textContent = size(state.files.reduce((v, f) => v + f.size, 0)) + " total";
  if (!files.length) {
    updateHTML(
      "filelist",
      term
        ? blank("search", "No matching files", "Try another filename.")
        : blank(
            "folder",
            "No files yet",
            "Upload a file or try the sample to see where its chunks are stored.",
          ),
    );
    return;
  }
  const rows = files
    .map((f) => {
      const type = /\.(csv|xlsx?|tsv)$/i.test(f.name)
        ? "sheet"
        : /\.pdf$/i.test(f.name)
          ? "pdf"
          : /\.(jpe?g|png|gif|mp[34]|webp)$/i.test(f.name)
            ? "media"
            : "";
      return `<tr>
      <td><button class="filename" data-action="inspect" data-id="${f.id}" title="${esc(f.name)}" data-op>
        <span class="docIcon ${type}">${icon("file")}</span><span>${esc(f.name)}</span>
      </button></td>
      <td>${size(f.size)}</td><td>${f.chunks.length}</td><td>${tag(f.state)}</td>
      <td class="muted">${esc(date(f.created))}</td>
      <td><div class="actions">${button("inspect", "Chunk map for " + f.name, "map", f.id)}
        ${button("download", "Download " + f.name, "download", f.id)}
        ${button("remove", "Delete " + f.name, "delete", f.id)}</div></td></tr>`;
    })
    .join("");
  updateHTML(
    "filelist",
    `<table><thead><tr><th>Name</th><th>Size</th><th>Chunks</th>
    <th>Health</th><th>Added</th><th>Actions</th></tr></thead><tbody>${rows}</tbody></table>`,
  );
  controls();
}
function drawEvents() {
  const symbols = {
    Upload: "upload",
    Download: "download",
    Delete: "delete",
    Node: "power",
    Repair: "refresh",
  };
  const classes = { Upload: "uploaded", Delete: "deleted" };
  const content = state.events
    .map(
      (e) => `<article class="item">
    <span class="eventIcon ${classes[e.kind] || ""}">${icon(symbols[e.kind] || "activity")}</span>
    <div><strong>${esc(e.kind)}</strong><p>${esc(e.detail)}</p></div>
    <time datetime="${esc(e.created)}">${esc(date(e.created))}</time>
  </article>`,
    )
    .join("");
  updateHTML(
    "events",
    content ||
      blank("activity", "No activity yet", "Uploads, downloads, repairs and node controls will appear here."),
  );
}
async function refresh(force = false) {
  if ((busy || loading) && !force) return;
  const id = ++sequence;
  loading = true;
  try {
    const snapshot = await request("status");
    if (id !== sequence) return;
    state = snapshot;
    connected = true;
    el("error").hidden = true;
    el("environment").textContent = state.external ? "External cluster" : "Local cluster";
    el("environment").parentElement.classList.remove("lost");
    drawNodes();
    drawFiles();
    drawEvents();
    if (focusedId && el("dialog").open) {
      const file = state.files.find((f) => f.id === focusedId);
      if (!file) el("dialog").close();
      else if (JSON.stringify(file) !== el("dialog").fileSnapshot) inspect(file);
    }
  } catch (err) {
    if (id !== sequence) return;
    connected = false;
    el("environment").textContent = "Disconnected";
    el("environment").parentElement.classList.add("lost");
    el("error").textContent =
      "Coordinator unreachable. Showing the last known state. Restart the project to reconnect.";
    el("error").hidden = false;
    console.error(err);
  } finally {
    if (id === sequence) {
      loading = false;
      controls();
    }
  }
}

function modal(title, markup) {
  el("dialogTitle").textContent = title;
  el("dialogBody").innerHTML = markup;
  if (!el("dialog").open) el("dialog").showModal();
}
function inspect(f) {
  focusedId = f.id;
  el("dialog").fileSnapshot = JSON.stringify(f);
  const labels = { ok: "Stored", damaged: "Damaged", missing: "Missing", offline: "Offline" };
  const rows = f.chunks
    .map(
      (part, i) => `<tr>
    <td title="SHA-256 ${part.digest}"><b>#${i + 1}</b> · ${size(part.size)}</td>
    ${[1, 2, 3]
      .map((n) => {
        const copy = part.copies.find((c) => c.node === n);
        return `<td>${copy ? tag(labels[copy.state]) : "—"}</td>`;
      })
      .join("")}</tr>`,
    )
    .join("");
  modal(
    "Chunk map",
    `<h3>${esc(f.name)}</h3>
    <div class="meta">${tag(f.state)} <span>${size(f.size)}</span> · <span>${f.chunks.length} chunks</span></div>
    <div class="hash"><b>File SHA-256</b><br>${f.digest}</div>
    ${
      rows
        ? `<div class="chunkScroll"><table class="chunkTable"><thead><tr>
      <th>Chunk</th><th>Node 01</th><th>Node 02</th><th>Node 03</th>
      </tr></thead><tbody>${rows}</tbody></table></div>
      <p>Each row is one piece of the file. A dash means that node has no assigned copy.</p>`
        : "<p>This file has zero bytes. Only its name and metadata are stored.</p>"
    }
    <p id="downloadReason" role="status" hidden></p>
    <div class="modalFoot"><button class="primary" id="modalDownload" data-op data-id="${f.id}"
      data-action="download" aria-describedby="downloadReason">${icon("download")}Download</button></div>`,
  );
  controls();
  el("modalDownload").onclick = () => {
    el("dialog").close();
    download(f);
  };
}
function remove(f) {
  modal(
    "Delete file?",
    `<h3>${esc(f.name)}</h3>
    <p>This removes the file and its copies from Shardbox. Offline nodes remove their copies when they return. This cannot be undone.</p>
    <div class="modalFoot"><button class="secondary" id="cancel">Cancel</button>
    <button class="danger" id="confirm">Delete file</button></div>`,
  );
  el("cancel").onclick = () => el("dialog").close();
  el("confirm").onclick = () => {
    el("dialog").close();
    operate("Removing file…", async () => {
      await request("files/" + f.id, "DELETE");
      return f.name + " deleted.";
    });
  };
}
function download(f) {
  const reason = downloadBlock(state?.files.find((item) => item.id === f.id));
  if (reason) return toast(reason, true);
  operate("Rebuilding and verifying " + f.name + "…", async () => {
    const res = await request("files/" + f.id, "GET", null, true);
    const blob = await res.blob();
    if (blob.size !== f.size || res.headers.get("X-File-SHA256") !== f.digest)
      throw new Error("Download did not match the catalog.");
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = f.name;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
    const nodes = res.headers.get("X-Read-Nodes");
    return (nodes ? "Read from nodes " + nodes + ". " : "") + "SHA-256 verified. Download started.";
  });
}
function upload(input) {
  const files = Array.from(input);
  if (!files.length || busy) return;
  if (el("choose").disabled) return toast("Start two nodes to upload files.", true);
  operate("Preparing files…", async () => {
    const errors = [];
    let count = 0,
      chunks = 0;
    for (const [i, file] of files.entries()) {
      toast(`Uploading ${i + 1} of ${files.length} · ${file.name}`, false, true);
      try {
        if (file.size > state.limit) throw new Error("Maximum file size is 64 MiB.");
        const result = await request("files?name=" + encodeURIComponent(file.name), "POST", file);
        chunks += result.chunks;
        count++;
      } catch (err) {
        errors.push(file.name + " — " + err.message);
      }
    }
    el("search").value = "";
    if (errors.length) throw new Error(`${count} uploaded, ${errors.length} failed. ` + errors[0]);
    if (!chunks) return "Empty file metadata saved.";
    return `${count} file${count === 1 ? "" : "s"} stored · ${chunks} chunk${chunks === 1 ? "" : "s"} · ${chunks * 2} copies. Select a filename to see its map.`;
  });
}
function sample() {
  // Deterministic, synthetic CSV. Its three chunks exercise all three node pairs.
  const rows = ["reading_id,station,temperature_c,humidity_percent,wind_kmh\n"];
  for (let i = 1; i <= 24000; i++) {
    rows.push(
      `${i},Station-${1 + (i % 9)},${(18 + ((i * 13) % 190) / 10).toFixed(1)},${38 + (i % 40)},${4 + (i % 26)}\n`,
    );
  }
  upload([new File(rows, "station-readings.csv", { type: "text/csv" })]);
}
el("help").onclick = () => {
  const steps = [
    [
      "Split a file",
      "Choose Try a sample file. Shardbox creates a CSV of simulated readings and splits it into three chunks of up to 256 KiB each.",
    ],
    [
      "See both copies",
      "Select the filename. Each row in the chunk map shows two copies on different storage nodes. SQLite records the order and checksums.",
    ],
    [
      "Test a failure",
      "Stop Node 01. Download the file while the node is offline. Shardbox uses the surviving copies and verifies the result before sending it.",
    ],
    [
      "Restore protection",
      "Choose Verify & repair with two nodes online. Start Node 01 and run it again to spread the chunks across all three nodes.",
    ],
  ];
  modal(
    "How it works",
    steps
      .map(
        ([heading, text], i) => `<div class="step"><div class="num">${i + 1}</div>
    <div><h3>${heading}</h3><p>${text}</p></div></div>`,
      )
      .join("") +
      `<div class="hint">In local mode, all three servers share one computer. Keep your original files. A missing coordinator or a failed disk can still interrupt access.</div>`,
  );
};
el("close").onclick = () => el("dialog").close();
el("dialog").onclose = () => {
  focusedId = null;
};
el("sample").onclick = sample;
el("choose").onclick = () => el("picker").click();
el("picker").onchange = (e) => {
  upload(e.target.files);
  e.target.value = "";
};
el("search").oninput = drawFiles;
el("filelist").onclick = (e) => {
  const b = e.target.closest("button[data-id]");
  if (!b || busy) return;
  const file = state.files.find((f) => f.id === b.dataset.id);
  if (file) ({ inspect, download, remove })[b.dataset.action](file);
};
el("nodes").onclick = (e) => {
  const b = e.target.closest("[data-node]");
  if (!b || busy) return;
  const { node, action } = b.dataset;
  const started = action === "start";
  operate((started ? "Starting" : "Stopping") + " Node 0" + node + "…", async () => {
    await request("nodes/" + node + "/" + action, "POST");
    return "Node 0" + node + (started ? " started." : " stopped.");
  });
};
el("repair").onclick = () =>
  operate("Verifying all copies and repairing chunks…", async () => {
    const r = await request("repair", "POST");
    if (!r.checked) return "There are no chunks to check. Upload a file first.";
    const checked = r.checked === 1 ? "1 chunk checked" : `${r.checked} chunks checked`;
    const written = r.written === 1 ? "1 copy written" : `${r.written} copies written`;
    return `${checked} · ${written} · ${r.atRisk} at risk · ${r.unavailable} unavailable.`;
  });
for (const event of ["dragover", "drop"]) {
  window.addEventListener(event, (e) => e.preventDefault());
}
el("drop").ondragover = (e) => {
  e.preventDefault();
  el("drop").classList.add("drag");
};
el("drop").ondragleave = () => el("drop").classList.remove("drag");
el("drop").ondrop = (e) => {
  e.preventDefault();
  el("drop").classList.remove("drag");
  upload(e.dataTransfer.files);
};
function navigate() {
  const activity = location.hash === "#activity";
  el("overview").hidden = activity;
  el("activity").hidden = !activity;
  for (const id of ["overview", "activity"]) {
    if (el(id).hidden) el(id + "Link").removeAttribute("aria-current");
    else el(id + "Link").setAttribute("aria-current", "page");
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", navigate);
navigate();
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 4000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refresh();
});
