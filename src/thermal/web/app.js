const $ = (id) => document.getElementById(id);

const PREFS_KEY = "thermal.web.prefs.v2";
const DEFAULT_FONT_FAMILY = "Baskerville";
const CLOSED_TOOLS = new Set(["rect", "ellipse", "triangle"]);

const state = {
  config: null,
  status: null,
  devices: [],
  samples: [],
  imageBase64: null,
  previewUrl: null,
  previewKey: "",
  previewTimer: null,
  previewRequest: 0,
  previewDims: { w: 0, h: 0 },
  busy: false,
  fonts: [],
  savedFontFamily: "",
  hasSavedPrefs: false,
  orientation: "horizontal",
  drawMode: false,
  drawTool: "pen",
  drawRoom: 640,
  drawings: [],
  redo: [],
  activeShape: null,
  textInput: null,
};

function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

function setMessage(text, kind = "") {
  const box = $("messageBox");
  box.textContent = text || "";
  box.className = "message" + (kind ? ` ${kind}` : "");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function readError(response) {
  try {
    const data = await response.json();
    if (typeof data.detail === "string") return data.detail;
    if (Array.isArray(data.detail)) return data.detail.map((d) => d.msg || d).join(", ");
    return JSON.stringify(data);
  } catch {
    return `${response.status} ${response.statusText}`;
  }
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!response.ok) throw new Error(await readError(response));
  return response.json();
}

function drawingPayload() {
  return state.drawings.map((shape) => ({
    tool: shape.tool,
    points: shape.points,
    stroke_width: Number(shape.stroke_width) || 2,
    fill: Boolean(shape.fill),
    text: shape.text ?? null,
    font_size: Number(shape.font_size) || 16,
  }));
}

function payload(extra = {}) {
  const customFooter = $("footer").value.trim();
  const autoFooter = $("autoFooter").checked;
  return {
    message: $("message").value,
    title: $("title").value.trim() || null,
    style: $("style").value,
    // The empty-string footer also suppresses the stamp on older servers.
    footer: customFooter || (autoFooter ? null : ""),
    qr: $("qr").value.trim() || null,
    image_base64: state.imageBase64,
    invert_image: false,
    auto_footer: autoFooter,
    photo_mode: $("photoMode").checked,
    density: Number($("density").value),
    feed_dots: Number($("feed").value),
    label_mode: $("labelMode").checked,
    source: "web",
    orientation: state.orientation,
    font_family: $("fontFamily").value || null,
    font_size: Number($("fontSize").value),
    font_weight: Number($("fontWeight").value),
    text_align: $("textAlign").value,
    letter_spacing: Number($("letterSpacing").value),
    line_spacing: Number($("lineSpacing").value),
    drawings: drawingPayload(),
    ...extra,
  };
}

function hasContent() {
  return Boolean(
    $("message").value.trim() ||
      $("title").value.trim() ||
      $("qr").value.trim() ||
      state.imageBase64 ||
      state.drawings.length
  );
}

function setImageBase64(value) {
  state.imageBase64 = value;
  $("clearImage").hidden = !value;
}

function clearPreview() {
  state.previewRequest += 1;
  if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
  state.previewUrl = null;
  state.previewKey = "";
  state.previewDims = { w: 0, h: 0 };
  $("preview").hidden = true;
  $("preview").removeAttribute("src");
  $("previewEmpty").hidden = false;
  $("downloadLink").hidden = true;
  $("previewMeta").textContent = "waiting";
  $("previewSize").textContent = "";
  $("drawCanvas").hidden = true;
  updateFeedStrip(false);
}

function updateFeedStrip(visible = !$("preview").hidden) {
  const strip = $("feedStrip");
  const feed = Number($("feed").value) || 0;
  if (!visible || feed <= 0) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  strip.style.height = `${Math.min(90, Math.max(8, feed / 2.2))}px`;
  strip.dataset.label = `feed ${feed} dots`;
}

function updateDrawUi() {
  const count = state.drawings.length;
  $("drawCount").textContent = count
    ? `${count} stroke${count === 1 ? "" : "s"} · prints in black`
    : state.drawMode
      ? "No strokes yet. Pick a tool and draw on the paper."
      : "";

  $("drawCanvas").hidden = !state.drawMode || !state.previewDims.w;
  $("drawModeBtn").textContent = state.drawMode ? "Done" : "Draw";
  $("drawModeBtn").classList.toggle("active", state.drawMode);
  document.body.classList.toggle("drawing", state.drawMode);

  for (const button of $("drawTools").querySelectorAll("button[data-tool]")) {
    button.classList.toggle("active", button.dataset.tool === state.drawTool);
  }
  $("fillShape").disabled = !CLOSED_TOOLS.has(state.drawTool);
}

async function refreshPreview(force = false) {
  if (!hasContent() && !state.drawMode) {
    clearPreview();
    return;
  }
  const body = payload({ min_height: state.drawMode ? state.drawRoom : 0 });
  const key = JSON.stringify(body);
  if (!force && key === state.previewKey) return;
  const requestId = ++state.previewRequest;

  try {
    const response = await fetch("/api/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: key,
    });
    if (!response.ok) throw new Error(await readError(response));
    const blob = await response.blob();
    if (requestId !== state.previewRequest) return;
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = URL.createObjectURL(blob);
    state.previewKey = key;
    state.previewDims = {
      w: Number(response.headers.get("X-Print-Width")) || 0,
      h: Number(response.headers.get("X-Print-Height")) || 0,
    };
    $("preview").src = state.previewUrl;
    $("preview").hidden = false;
    $("previewEmpty").hidden = true;
    const density = response.headers.get("X-Print-Density");
    const feed = response.headers.get("X-Print-Feed");
    const printMode = response.headers.get("X-Print-Mode");
    const hardware = [];
    if (density !== null) hardware.push(`density ${density}`);
    if (feed !== null) hardware.push(`feed ${feed} dots`);
    const depth = printMode === "photo" ? "4-bit grayscale" : "1-bit";
    $("previewMeta").textContent = `${state.previewDims.w} × ${state.previewDims.h} px`;
    $("previewSize").textContent =
      `${state.previewDims.w} × ${state.previewDims.h} px · ${depth}` +
      (hardware.length ? ` · ${hardware.join(" · ")}` : "");
    const link = $("downloadLink");
    link.href = state.previewUrl;
    link.download = `thermal-${Date.now()}.png`;
    link.hidden = false;
    updateFeedStrip(true);
    if (state.drawMode) $("drawCanvas").hidden = false;
    redrawOverlay();
  } catch (error) {
    if (requestId !== state.previewRequest) return;
    setMessage(`Preview error: ${error.message}`, "err");
  }
}

function schedulePreview() {
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(() => refreshPreview(), 260);
}

function setBusy(busy) {
  state.busy = busy;
  for (const id of ["printBtn", "dryRunBtn", "previewBtn"]) {
    $(id).disabled = busy;
  }
}

async function printNow(dryRun = false) {
  if (state.busy) return;
  if (!hasContent()) {
    setMessage("Write or draw something first.", "err");
    return;
  }
  setBusy(true);
  setMessage(dryRun ? "Saving preview…" : "Sending to printer…");
  try {
    const result = await api("/api/print", {
      method: "POST",
      body: JSON.stringify(payload({ dry_run: dryRun, copies: 1 })),
    });
    if (dryRun) {
      setMessage("Preview saved to history. Nothing was sent to the printer.", "ok");
    } else {
      const elapsed = result?.job?.duration_ms ?? 0;
      const transport = result?.job?.transport ?? "printer";
      setMessage(`Printed on ${transport} in ${elapsed} ms.`, "ok");
    }
    await Promise.all([loadHistory(), refreshStatus()]);
    await refreshPreview(true);
  } catch (error) {
    setMessage(`${dryRun ? "Save" : "Print"} failed: ${error.message}`, "err");
  } finally {
    setBusy(false);
  }
}

function statusClass(status) {
  if (!status?.connected) return "offline";
  if (status.mock) return "mock";
  if (status.status?.paper_empty || status.status?.cover_open || status.status?.overheating) return "error";
  return "online";
}

function statusLabel(status) {
  if (!status?.connected) return "offline";
  if (status.mock) return "mock printer";
  if (status.status?.paper_empty) return "paper empty";
  if (status.status?.cover_open) return "cover open";
  if (status.status?.overheating) return "overheating";
  return "online";
}

function renderStatus() {
  const status = state.status || {};
  const pill = $("statusPill");
  pill.className = `pill ${statusClass(status)}`;
  pill.textContent = statusLabel(status);
  $("battery").textContent =
    status.battery !== undefined && status.battery !== null ? `${status.battery}%` : "";
  $("connectBtn").textContent = status.connected ? "Disconnect" : "Connect";
  $("transportLabel").textContent = status.transport || state.config?.config?.transport || "local bridge";

  const info = status.info || {};
  const lines = [];
  lines.push(`<b>${escapeHtml(status.label || "Not connected")}</b>`);
  if (status.transport) lines.push(`transport: ${escapeHtml(status.transport)}`);
  if (status.status_text) lines.push(`status: ${escapeHtml(status.status_text)}`);
  if (status.battery !== undefined && status.battery !== null) lines.push(`battery: ${status.battery}%`);
  if (info.model) lines.push(`model: ${escapeHtml(info.model)}`);
  if (info.firmware) lines.push(`firmware: ${escapeHtml(info.firmware)}`);
  if (status.last_error) lines.push(`<span style="color:var(--red)">${escapeHtml(status.last_error)}</span>`);
  $("printerInfo").innerHTML = lines.join("<br />");
}

async function refreshStatus() {
  try {
    state.status = await api("/api/status");
    renderStatus();
  } catch (error) {
    state.status = { connected: false, last_error: error.message };
    renderStatus();
  }
}

function renderDevices() {
  const list = $("deviceList");
  list.replaceChildren();
  if (!state.devices.length) return;
  for (const device of state.devices) {
    const row = document.createElement("div");
    row.className = "device";
    const meta = document.createElement("div");
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = device.name || "(unnamed)";
    if (device.likely_printer) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = "likely";
      name.appendChild(badge);
    }
    const addr = document.createElement("div");
    addr.className = "addr";
    addr.textContent = `${device.address}${device.rssi != null ? ` · ${device.rssi} dBm` : ""}`;
    meta.append(name, addr);
    const button = document.createElement("button");
    button.textContent = "Connect";
    button.addEventListener("click", () => connectDevice(device));
    row.append(meta, button);
    list.appendChild(row);
  }
}

async function scan() {
  setMessage("Scanning for Bluetooth printers…");
  $("deviceList").replaceChildren();
  try {
    const result = await api("/api/devices?timeout=8");
    state.devices = result.devices || [];
    renderDevices();
    if (!state.devices.length) {
      setMessage("No BLE devices found. Wake the printer, turn off the phone app, and try again.", "err");
    } else if (!state.devices.some((d) => d.likely_printer)) {
      setMessage(
        `Found ${state.devices.length} device(s), but no obvious printer. Look for "MXW01" or "C&Co 3128_BLE", or try waking the printer and scanning again.`,
        "err"
      );
    } else {
      const likely = state.devices.filter((d) => d.likely_printer).length;
      setMessage(`Found ${state.devices.length} device(s), ${likely} likely printer(s). Pick one below.`, "ok");
    }
  } catch (error) {
    setMessage(`Scan failed: ${error.message}`, "err");
  }
}

async function connectDevice(device) {
  setMessage(`Connecting to ${device.name || device.address}…`);
  try {
    await api("/api/connect", {
      method: "POST",
      body: JSON.stringify({
        transport: "ble",
        address: device.address,
        name: device.name && device.name !== "(unnamed)" ? device.name : null,
        persist: true,
      }),
    });
    $("deviceList").replaceChildren();
    await refreshStatus();
    setMessage("Connected.", "ok");
  } catch (error) {
    setMessage(`Connection failed: ${error.message}`, "err");
  }
}

async function connectMock() {
  setMessage("Starting mock printer…");
  try {
    await api("/api/connect", {
      method: "POST",
      body: JSON.stringify({ transport: "mock", persist: false }),
    });
    await refreshStatus();
    setMessage("Mock printer connected. Prints are saved to the history as PNGs.", "ok");
  } catch (error) {
    setMessage(`Could not start mock: ${error.message}`, "err");
  }
}

async function disconnect() {
  try {
    await api("/api/disconnect", { method: "POST", body: "{}" });
    await refreshStatus();
    setMessage("Disconnected.", "ok");
  } catch (error) {
    setMessage(`Disconnect failed: ${error.message}`, "err");
  }
}

async function loadHistory() {
  try {
    const result = await api("/api/history?limit=24");
    const jobs = result.jobs || [];
    const list = $("historyList");
    list.replaceChildren();
    $("historyCount").textContent = jobs.length ? `${jobs.length} shown` : "";
    if (!jobs.length) {
      const empty = document.createElement("div");
      empty.className = "history-empty";
      empty.textContent = "Nothing printed yet.";
      list.appendChild(empty);
      return;
    }
    for (const job of jobs) {
      const link = document.createElement("a");
      link.className = "history-item";
      link.href = job.preview_url;
      link.target = "_blank";
      link.rel = "noopener";
      const img = document.createElement("img");
      img.src = job.preview_url;
      img.alt = "";
      img.loading = "lazy";
      const meta = document.createElement("div");
      meta.className = "meta";
      const title = document.createElement("span");
      title.className = "title";
      title.textContent = job.title || `(${job.style})`;
      const sub = document.createElement("span");
      sub.className = "sub";
      const when = new Date(job.created_at);
      const time = Number.isNaN(when.getTime()) ? job.created_at : when.toLocaleString();
      sub.textContent = `${job.style} · ${job.width}×${job.height} · ${job.dry_run ? "preview" : "printed"}${job.source ? ` · ${job.source}` : ""}`;
      const sub2 = document.createElement("span");
      sub2.className = "sub";
      sub2.textContent = time;
      meta.append(title, sub, sub2);
      link.append(img, meta);
      list.appendChild(link);
    }
  } catch (error) {
    $("historyList").textContent = `Could not load history: ${error.message}`;
  }
}

function renderSamples() {
  const wrap = $("inspiration");
  wrap.replaceChildren();
  const label = document.createElement("span");
  label.textContent = "Try:";
  wrap.appendChild(label);
  state.samples.forEach((sample) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = sample.label;
    button.addEventListener("click", () => {
      $("title").value = sample.title || "";
      $("message").value = sample.message || "";
      $("style").value = sample.style || "note";
      $("footer").value = sample.footer ?? "";
      $("qr").value = "";
      setImageBase64(null);
      $("image").value = "";
      state.drawings = [];
      state.redo = [];
      updateDrawUi();
      redrawOverlay();
      schedulePreview();
    });
    wrap.appendChild(button);
  });
}

function checkRendererFeatures(config) {
  const warning = $("rendererWarning");
  const features = Array.isArray(config?.features) ? config.features : [];
  const required = ["typography", "orientation", "drawings", "auto_footer", "photo_mode"];
  const missing = required.filter((feature) => !features.includes(feature));
  if (!features.length) {
    warning.hidden = false;
    warning.textContent =
      "This page is newer than the running server, so typography and drawing changes are being ignored. Stop the server and run `uv run thermal serve --open` again.";
    return;
  }
  if (missing.length) {
    warning.hidden = false;
    warning.textContent = `The running server is missing ${missing.join(", ")}. Restart it to enable those features.`;
    return;
  }
  warning.hidden = true;
  warning.textContent = "";
}

async function loadConfig() {
  try {
    const [result, templates] = await Promise.all([
      api("/api/config"),
      api("/api/templates"),
    ]);
    state.config = result;
    checkRendererFeatures(result);
    const config = result.config || {};
    if (config.density !== undefined) {
      $("density").value = config.density;
      $("densityVal").textContent = config.density;
    }
    if (config.feed_dots !== undefined) {
      const feed = Math.min(200, config.feed_dots);
      $("feed").value = feed;
      $("feedVal").textContent = feed;
      updateFeedStrip(!$("preview").hidden);
    }
    $("labelMode").checked = Boolean(config.label_mode);
    state.samples = templates.samples || [];
    renderSamples();
    renderStatus();
  } catch (error) {
    setMessage(`Could not load config: ${error.message}`, "err");
  }
}

// ---------------------------------------------------------------------------
// Typography

function updateTypeLabels() {
  $("fontSizeVal").textContent = `${$("fontSize").value} px`;
  $("letterSpacingVal").textContent = `${$("letterSpacing").value} px`;
  $("lineSpacingVal").textContent = `${Number($("lineSpacing").value).toFixed(2)}×`;
  $("strokeVal").textContent = `${$("strokeWidth").value} px`;
  $("drawTextSizeVal").textContent = `${$("drawTextSize").value} px`;
  $("drawRoomVal").textContent = `${$("drawRoom").value} px`;
}

function updateFontPreview() {
  const family = $("fontFamily").value;
  const preview = $("fontPreview");
  preview.style.fontFamily = family ? `"${family}", sans-serif` : "";
  preview.style.fontWeight = $("fontWeight").value;
  preview.style.fontSize = `${Math.max(12, Number($("fontSize").value) || 16)}px`;
  preview.style.lineHeight = String(Number($("lineSpacing").value) || 1);
  preview.style.letterSpacing = `${Number($("letterSpacing").value)}px`;
}

function onTypeChange() {
  state.savedFontFamily = $("fontFamily").value;
  updateTypeLabels();
  updateFontPreview();
  savePrefs();
  schedulePreview();
  redrawOverlay();
}

function renderFontOptions() {
  const select = $("fontFamily");
  let current = select.value || state.savedFontFamily;
  if (!current && !state.hasSavedPrefs) current = DEFAULT_FONT_FAMILY;
  select.replaceChildren();

  const defaultOption = document.createElement("option");
  defaultOption.value = "";
  defaultOption.textContent = "Default for style";
  select.appendChild(defaultOption);

  const groups = {
    sans: document.createElement("optgroup"),
    serif: document.createElement("optgroup"),
    mono: document.createElement("optgroup"),
    symbol: document.createElement("optgroup"),
  };
  groups.sans.label = "Sans";
  groups.serif.label = "Serif";
  groups.mono.label = "Monospace";
  groups.symbol.label = "Symbol / icon";

  const lookup = { sans: [], serif: [], mono: [], symbol: [] };
  for (const family of state.fonts) {
    const kind = lookup[family.kind] ? family.kind : "sans";
    lookup[kind].push(family);
  }
  for (const kind of ["sans", "serif", "mono", "symbol"]) {
    if (!lookup[kind].length) continue;
    const group = groups[kind];
    for (const family of lookup[kind]) {
      const option = document.createElement("option");
      option.value = family.name;
      option.textContent = family.name;
      option.title = (family.styles || []).join(", ");
      group.appendChild(option);
    }
    select.appendChild(group);
  }

  if (current) {
    select.value = current;
    if (select.value !== current) {
      // The saved family is no longer installed.
      select.value = "";
    }
  }
  state.savedFontFamily = select.value;
}

async function loadFonts() {
  try {
    const result = await api("/api/fonts");
    state.fonts = result.families || [];
    renderFontOptions();
    updateFontPreview();
    schedulePreview();
  } catch (error) {
    setMessage(`Could not load fonts: ${error.message}`, "err");
  }
}

async function uploadFontFile(file) {
  const form = new FormData();
  form.append("file", file);
  setMessage(`Adding ${file.name}…`);
  try {
    const response = await fetch("/api/fonts/upload", { method: "POST", body: form });
    if (!response.ok) throw new Error(await readError(response));
    const result = await response.json();
    await loadFonts();
    $("fontFamily").value = result.family;
    state.savedFontFamily = result.family;
    updateFontPreview();
    savePrefs();
    schedulePreview();
    setMessage(`Added ${result.family}.`, "ok");
  } catch (error) {
    setMessage(`Font upload failed: ${error.message}`, "err");
  } finally {
    $("fontUpload").value = "";
  }
}

// ---------------------------------------------------------------------------
// Orientation, tabs, and preferences

function setOrientation(value, { save = true, preview = true } = {}) {
  state.orientation = value === "vertical" ? "vertical" : "horizontal";
  for (const button of $("orientationControl").querySelectorAll("button[data-value]")) {
    button.classList.toggle("active", button.dataset.value === state.orientation);
  }
  if (save) savePrefs();
  if (preview) schedulePreview();
}

function readPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
  } catch {
    return {};
  }
}

function savePrefs() {
  const prefs = {
    fontFamily: $("fontFamily").value || "",
    fontSize: $("fontSize").value,
    fontWeight: $("fontWeight").value,
    textAlign: $("textAlign").value,
    letterSpacing: $("letterSpacing").value,
    lineSpacing: $("lineSpacing").value,
    orientation: state.orientation,
    drawStroke: $("strokeWidth").value,
    drawTextSize: $("drawTextSize").value,
    drawRoom: $("drawRoom").value,
    drawFill: $("fillShape").checked,
    autoFooter: $("autoFooter").checked,
    photoMode: $("photoMode").checked,
  };
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // localStorage can be unavailable in private browsing.
  }
}

function applyPrefs() {
  const prefs = readPrefs();
  state.hasSavedPrefs = Object.keys(prefs).length > 0;
  state.savedFontFamily = typeof prefs.fontFamily === "string" ? prefs.fontFamily : "";
  if (prefs.fontSize) $("fontSize").value = prefs.fontSize;
  if (prefs.fontWeight) $("fontWeight").value = prefs.fontWeight;
  if (prefs.textAlign) $("textAlign").value = prefs.textAlign;
  if (prefs.letterSpacing !== undefined) $("letterSpacing").value = prefs.letterSpacing;
  if (prefs.lineSpacing !== undefined) $("lineSpacing").value = prefs.lineSpacing;
  if (prefs.orientation) setOrientation(prefs.orientation, { save: false, preview: false });
  if (prefs.drawStroke) $("strokeWidth").value = prefs.drawStroke;
  if (prefs.drawTextSize) $("drawTextSize").value = prefs.drawTextSize;
  if (prefs.drawRoom) $("drawRoom").value = prefs.drawRoom;
  if (typeof prefs.drawFill === "boolean") $("fillShape").checked = prefs.drawFill;
  if (typeof prefs.autoFooter === "boolean") $("autoFooter").checked = prefs.autoFooter;
  if (typeof prefs.photoMode === "boolean") $("photoMode").checked = prefs.photoMode;
  state.drawRoom = Number($("drawRoom").value) || 640;
  updateTypeLabels();
  updateFontPreview();
}

function setTab(name) {
  for (const button of document.querySelectorAll(".tab")) {
    const active = button.dataset.tab === name;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", active ? "true" : "false");
  }
  for (const panel of ["content", "type", "draw"]) {
    $(`panel-${panel}`).classList.toggle("active", panel === name);
  }
  setDrawMode(name === "draw");
}

function setDrawMode(on) {
  const next = Boolean(on);
  if (state.drawMode === next) {
    updateDrawUi();
    return;
  }
  state.drawMode = next;
  state.activeShape = null;
  if (!next) hideDrawTextInput({ cancel: true });
  updateDrawUi();
  if (next) {
    if (state.previewDims.w) $("drawCanvas").hidden = false;
    redrawOverlay();
    refreshPreview(true);
  } else {
    refreshPreview(true);
  }
}

// ---------------------------------------------------------------------------
// Drawing layer

function drawPoint(event) {
  const canvas = $("drawCanvas");
  const rect = canvas.getBoundingClientRect();
  if (!rect.width) return null;
  return [
    clamp((event.clientX - rect.left) / rect.width, 0, 1),
    Math.max(0, (event.clientY - rect.top) / rect.width), // y is measured in paper widths
  ];
}

function trianglePoints(points) {
  if (points.length >= 3) return points.slice(0, 3);
  const [[ax, ay], [bx, by]] = points;
  const x0 = Math.min(ax, bx);
  const x1 = Math.max(ax, bx);
  const y0 = Math.min(ay, by);
  const y1 = Math.max(ay, by);
  return [[(x0 + x1) / 2, y0], [x1, y1], [x0, y1]];
}

function arrowHead(start, end, size) {
  const angle = Math.atan2(end[1] - start[1], end[0] - start[0]);
  const bx = end[0] - size * Math.cos(angle);
  const by = end[1] - size * Math.sin(angle);
  const spread = size * 0.48;
  const px = -Math.sin(angle) * spread;
  const py = Math.cos(angle) * spread;
  return [end, [bx + px, by + py], [bx - px, by - py]];
}

function drawShapeOnCanvas(ctx, shape, width, active) {
  const scale = width / 384;
  const stroke = Math.max(1, (Number(shape.stroke_width) || 2) * scale);
  const points = (shape.points || []).map(([x, y]) => [x * width, y * width]);
  if (!points.length) return;

  ctx.save();
  ctx.lineWidth = stroke;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.strokeStyle = "#111111";
  ctx.fillStyle = "#111111";

  if (shape.tool === "pen") {
    if (points.length === 1) {
      ctx.beginPath();
      ctx.arc(points[0][0], points[0][1], Math.max(1.5, stroke / 2), 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.moveTo(points[0][0], points[0][1]);
      for (const point of points.slice(1)) ctx.lineTo(point[0], point[1]);
      ctx.stroke();
    }
  } else if (shape.tool === "line" || shape.tool === "arrow") {
    const start = points[0];
    const end = points[points.length - 1];
    ctx.beginPath();
    ctx.moveTo(start[0], start[1]);
    ctx.lineTo(end[0], end[1]);
    ctx.stroke();
    if (shape.tool === "arrow") {
      const head = arrowHead(start, end, Math.max(7 * scale, stroke * 3.2));
      ctx.beginPath();
      ctx.moveTo(head[0][0], head[0][1]);
      ctx.lineTo(head[1][0], head[1][1]);
      ctx.lineTo(head[2][0], head[2][1]);
      ctx.closePath();
      ctx.fill();
    }
  } else if (shape.tool === "rect" || shape.tool === "ellipse") {
    const xs = points.map((p) => p[0]);
    const ys = points.map((p) => p[1]);
    const x0 = Math.min(...xs);
    const y0 = Math.min(...ys);
    const x1 = Math.max(...xs);
    const y1 = Math.max(...ys);
    ctx.beginPath();
    if (shape.tool === "rect") {
      ctx.rect(x0, y0, x1 - x0, y1 - y0);
    } else {
      ctx.ellipse(
        (x0 + x1) / 2,
        (y0 + y1) / 2,
        Math.max(1, (x1 - x0) / 2),
        Math.max(1, (y1 - y0) / 2),
        0,
        0,
        Math.PI * 2
      );
    }
    if (shape.fill) ctx.fill();
    ctx.stroke();
  } else if (shape.tool === "triangle") {
    const tri = trianglePoints(points);
    ctx.beginPath();
    ctx.moveTo(tri[0][0], tri[0][1]);
    ctx.lineTo(tri[1][0], tri[1][1]);
    ctx.lineTo(tri[2][0], tri[2][1]);
    ctx.closePath();
    if (shape.fill) ctx.fill();
    ctx.stroke();
  } else if (shape.tool === "text") {
    const family = $("fontFamily").value;
    const size = Math.max(6, (Number(shape.font_size) || 16) * scale);
    ctx.font = `700 ${size}px "${family || "sans-serif"}", sans-serif`;
    ctx.textBaseline = "top";
    ctx.fillStyle = "#111111";
    ctx.fillText(String(shape.text || ""), points[0][0], points[0][1]);
  }
  ctx.restore();
}

function redrawOverlay() {
  const canvas = $("drawCanvas");
  if (!state.previewDims.w || !state.previewDims.h) {
    canvas.hidden = true;
    return;
  }
  if (!state.drawMode) {
    canvas.hidden = true;
    return;
  }
  canvas.hidden = false;
  canvas.width = state.previewDims.w;
  canvas.height = state.previewDims.h;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  for (const shape of state.drawings) {
    drawShapeOnCanvas(ctx, shape, canvas.width, false);
  }
  if (state.activeShape) {
    drawShapeOnCanvas(ctx, state.activeShape, canvas.width, true);
  }
}

function pushDrawing(shape) {
  state.drawings.push(shape);
  state.redo = [];
  updateDrawUi();
  redrawOverlay();
  schedulePreview();
}

function hideDrawTextInput({ cancel = false } = {}) {
  const entry = state.textInput;
  if (!entry) return;
  if (cancel) entry.finished = true;
  state.textInput = null;
  entry.input.remove();
}

function openDrawTextInput(point, event) {
  hideDrawTextInput({ cancel: true });
  const canvas = $("drawCanvas");
  const rect = canvas.getBoundingClientRect();
  const displayScale = state.previewDims.w ? rect.width / state.previewDims.w : 1;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "draw-text-input";
  input.placeholder = "Label…";
  input.maxLength = 200;
  input.style.left = `${event.clientX - rect.left}px`;
  input.style.top = `${event.clientY - rect.top}px`;
  input.style.fontSize = `${Math.max(10, Number($("drawTextSize").value) * displayScale)}px`;
  input.style.fontFamily = $("fontFamily").value
    ? `"${$("fontFamily").value}", sans-serif`
    : "";
  input.style.fontWeight = $("fontWeight").value;

  const surface = canvas.parentElement;
  surface.appendChild(input);
  const entry = { input, point, finished: false };
  state.textInput = entry;
  input.focus();

  const commit = () => {
    if (entry.finished) return;
    entry.finished = true;
    const text = input.value.trim();
    const origin = entry.point;
    hideDrawTextInput();
    if (!text) {
      redrawOverlay();
      return;
    }
    pushDrawing({
      tool: "text",
      points: [origin],
      stroke_width: Number($("strokeWidth").value),
      fill: false,
      text,
      font_size: Number($("drawTextSize").value),
    });
  };
  const cancel = () => {
    if (entry.finished) return;
    entry.finished = true;
    hideDrawTextInput();
    redrawOverlay();
  };
  input.addEventListener("keydown", (keyEvent) => {
    if (keyEvent.key === "Enter") {
      keyEvent.preventDefault();
      commit();
    } else if (keyEvent.key === "Escape") {
      keyEvent.preventDefault();
      cancel();
    }
  });
  input.addEventListener("blur", commit);
}

function beginShape(point) {
  const tool = state.drawTool;
  const shape = {
    tool,
    points: [point],
    stroke_width: Number($("strokeWidth").value),
    fill: CLOSED_TOOLS.has(tool) ? $("fillShape").checked : false,
    text: null,
    font_size: Number($("drawTextSize").value),
  };
  if (tool !== "pen") shape.points.push(point);
  state.activeShape = shape;
  redrawOverlay();
}

function updateActiveShape(point) {
  const shape = state.activeShape;
  if (!shape) return;
  if (shape.tool === "pen") {
    const last = shape.points[shape.points.length - 1];
    const dx = point[0] - last[0];
    const dy = point[1] - last[1];
    const width = state.previewDims.w || 384;
    if (Math.hypot(dx, dy) * width < 1.2) return;
    if (shape.points.length < 6000) shape.points.push(point);
  } else {
    shape.points[1] = point;
  }
  redrawOverlay();
}

function finishShape() {
  const shape = state.activeShape;
  if (!shape) return;
  state.activeShape = null;
  if (shape.tool !== "pen") {
    const [start, end] = shape.points;
    const width = state.previewDims.w || 384;
    const distance = Math.hypot(end[0] - start[0], end[1] - start[1]) * width;
    if (distance < 3) {
      redrawOverlay();
      return;
    }
  }
  pushDrawing(shape);
}

function undoDrawing() {
  const shape = state.drawings.pop();
  if (!shape) return;
  state.redo.push(shape);
  updateDrawUi();
  redrawOverlay();
  schedulePreview();
}

function redoDrawing() {
  const shape = state.redo.pop();
  if (!shape) return;
  state.drawings.push(shape);
  updateDrawUi();
  redrawOverlay();
  schedulePreview();
}

function clearDrawings() {
  if (!state.drawings.length) return;
  if (!window.confirm("Clear all drawings?")) return;
  state.drawings = [];
  state.redo = [];
  updateDrawUi();
  redrawOverlay();
  schedulePreview();
}

// ---------------------------------------------------------------------------
// Events

function wireEvents() {
  for (const id of ["title", "message", "qr"]) {
    $(id).addEventListener("input", schedulePreview);
  }
  $("footer").addEventListener("input", schedulePreview);
  $("style").addEventListener("change", schedulePreview);
  $("density").addEventListener("input", () => {
    $("densityVal").textContent = $("density").value;
    schedulePreview();
  });
  $("feed").addEventListener("input", () => {
    $("feedVal").textContent = $("feed").value;
    updateFeedStrip(!$("preview").hidden);
    schedulePreview();
  });
  $("labelMode").addEventListener("change", schedulePreview);
  $("image").addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    if (!file) {
      setImageBase64(null);
      schedulePreview();
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      setImageBase64(reader.result);
      schedulePreview();
    };
    reader.readAsDataURL(file);
  });
  $("clearImage").addEventListener("click", () => {
    $("image").value = "";
    setImageBase64(null);
    schedulePreview();
  });
  $("previewBtn").addEventListener("click", () => refreshPreview(true));
  $("printBtn").addEventListener("click", () => printNow(false));
  $("dryRunBtn").addEventListener("click", () => printNow(true));
  $("connectBtn").addEventListener("click", () => {
    if (state.status?.connected) disconnect();
    else scan();
  });
  $("scanBtn").addEventListener("click", scan);
  $("mockBtn").addEventListener("click", connectMock);
  $("disconnectBtn").addEventListener("click", disconnect);

  // Tabs
  for (const button of document.querySelectorAll(".tab")) {
    button.addEventListener("click", () => setTab(button.dataset.tab));
  }
  $("drawModeBtn").addEventListener("click", () => {
    if (state.drawMode) setTab("content");
    else setTab("draw");
  });

  // Typography controls
  for (const id of [
    "fontFamily",
    "fontSize",
    "fontWeight",
    "textAlign",
    "letterSpacing",
    "lineSpacing",
  ]) {
    $(id).addEventListener("input", onTypeChange);
    $(id).addEventListener("change", onTypeChange);
  }
  $("refreshFonts").addEventListener("click", () => loadFonts());
  $("uploadFontBtn").addEventListener("click", () => $("fontUpload").click());
  $("fontUpload").addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    if (file) uploadFontFile(file);
  });

  // Orientation
  $("orientationControl").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-value]");
    if (button) setOrientation(button.dataset.value);
  });

  // Drawing tools
  $("drawTools").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-tool]");
    if (!button) return;
    state.drawTool = button.dataset.tool;
    updateDrawUi();
  });
  $("strokeWidth").addEventListener("input", () => {
    updateTypeLabels();
    savePrefs();
  });
  $("drawTextSize").addEventListener("input", () => {
    updateTypeLabels();
    savePrefs();
    redrawOverlay();
  });
  $("drawRoom").addEventListener("input", () => {
    state.drawRoom = Number($("drawRoom").value) || 640;
    updateTypeLabels();
    savePrefs();
    schedulePreview();
  });
  $("fillShape").addEventListener("change", savePrefs);
  $("autoFooter").addEventListener("change", () => {
    savePrefs();
    schedulePreview();
  });
  $("photoMode").addEventListener("change", () => {
    savePrefs();
    schedulePreview();
  });
  $("undoDraw").addEventListener("click", undoDrawing);
  $("redoDraw").addEventListener("click", redoDrawing);
  $("clearDraw").addEventListener("click", clearDrawings);

  const canvas = $("drawCanvas");
  canvas.addEventListener("pointerdown", (event) => {
    if (!state.drawMode || !state.previewDims.w) return;
    if (event.button !== undefined && event.button !== 0) return;
    event.preventDefault();
    const point = drawPoint(event);
    if (!point) return;
    if (state.drawTool === "text") {
      openDrawTextInput(point, event);
      return;
    }
    beginShape(point);
    try {
      canvas.setPointerCapture(event.pointerId);
    } catch {
      // Older browsers may not support pointer capture.
    }
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!state.activeShape) return;
    const point = drawPoint(event);
    if (!point) return;
    event.preventDefault();
    updateActiveShape(point);
  });
  const finishPointer = (event) => {
    if (!state.activeShape) return;
    try {
      canvas.releasePointerCapture(event.pointerId);
    } catch {
      // ignore
    }
    finishShape();
  };
  canvas.addEventListener("pointerup", finishPointer);
  canvas.addEventListener("pointercancel", (event) => {
    if (!state.activeShape) return;
    state.activeShape = null;
    try {
      canvas.releasePointerCapture(event.pointerId);
    } catch {
      // ignore
    }
    redrawOverlay();
  });

  $("preview").addEventListener("load", () => {
    if (state.drawMode) $("drawCanvas").hidden = false;
    updateFeedStrip(true);
    redrawOverlay();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      if (state.textInput) hideDrawTextInput({ cancel: true });
      if (state.activeShape) {
        state.activeShape = null;
        redrawOverlay();
      }
    }
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter") {
      event.preventDefault();
      printNow(false);
    }
  });
}

async function boot() {
  applyPrefs();
  wireEvents();
  await Promise.all([loadConfig(), loadFonts()]);
  await refreshStatus();
  await loadHistory();
  updateDrawUi();
  // Refresh hardware status after the first paint.
  setTimeout(refreshStatus, 500);
  setInterval(refreshStatus, 15000);
}

boot();
