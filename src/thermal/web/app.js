const $ = (id) => document.getElementById(id);

const PREFS_KEY = "thermal.web.prefs.v2";
const DRAFT_KEY = "thermal.web.draft";
const DEFAULT_FONT_FAMILY = "Baskerville";
const DOTS_PER_MM = 8;
const CLOSED_TOOLS = new Set(["rect", "ellipse", "triangle"]);
const SCAN_HINT =
  "Press the button on the printer to wake it. If it doesn’t appear, quit the Fun Print app on your phone, because the printer accepts one connection at a time.";
const PLACEHOLDERS = {
  note: "Write something…",
  task: "Buy milk\nCall the dentist\nTake a walk",
  receipt: "Coffee  $4.50\nBagel  $3.00\n\nPut two spaces before each price.",
  quote: "Something worth remembering…",
  sticker: "BIG\nWORDS",
};

const state = {
  config: null,
  status: null,
  devices: [],
  imageBase64: null,
  previewUrl: null,
  previewKey: "",
  previewTimer: null,
  previewRequest: 0,
  previewDims: { w: 0, h: 0 },
  configTimer: null,
  pendingConfig: {},
  busy: false,
  queue: [],
  myPrints: new Set(),
  queueTimer: null,
  historyJob: null,
  privateDraft: false,
  copies: 1,
  fonts: [],
  savedFontFamily: "",
  hasSavedPrefs: false,
  drawMode: false,
  drawTool: "pen",
  drawings: [],
  redo: [],
  activeShape: null,
  textInput: null,
};

// ---------------------------------------------------------------------------
// Helpers

function clamp(value, low, high) {
  return Math.max(low, Math.min(high, value));
}

function choice(name) {
  return document.querySelector(`input[name="${name}"]:checked`).value;
}

function setChoice(name, value) {
  const input = document.querySelector(`input[name="${name}"][value="${value}"]`);
  if (input) input.checked = true;
}

function plural(count, noun) {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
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

async function request(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("Can’t reach Thermal. Make sure it’s running on your computer.");
  }
  if (!response.ok) throw new Error(await readError(response));
  return response;
}

async function api(path, body, method = "POST") {
  const options = body === undefined
    ? {}
    : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  return (await request(path, options)).json();
}

let toastTimer = null;
function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2600);
}

/** Show an alert and resolve to the id of the button that was pressed. */
function showAlert(title, text, buttons = [{ id: "ok", label: "OK" }]) {
  const dialog = $("alert");
  if (dialog.open) dialog.close("");
  $("alertTitle").textContent = title;
  $("alertText").textContent = text;
  $("alertButtons").replaceChildren(
    ...buttons.map(({ id, label, destructive }) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = label;
      if (destructive) button.className = "destructive";
      button.addEventListener("click", () => dialog.close(id));
      return button;
    })
  );
  dialog.returnValue = "";
  dialog.showModal();
  $("alertButtons").lastElementChild.focus();
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue), { once: true });
  });
}

// ---------------------------------------------------------------------------
// The print request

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
  const footer = $("footer").value.trim();
  const autoFooter = $("autoFooter").checked;
  return {
    message: $("message").value,
    title: $("title").value.trim() || null,
    style: choice("style"),
    // The empty-string footer also suppresses the date.
    footer: footer || (autoFooter ? null : ""),
    qr: $("qr").value.trim() || null,
    image_base64: state.imageBase64,
    auto_footer: autoFooter,
    photo_mode: $("photoMode").checked,
    darkness: Number($("darkness").value),
    feed_dots: Number($("feed").value),
    label_mode: $("labelMode").checked,
    source: null,
    orientation: choice("orientation"),
    font_family: $("fontFamily").value || null,
    font_size: Number($("fontSize").value),
    font_weight: Number($("fontWeight").value),
    text_align: choice("textAlign"),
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

// ---------------------------------------------------------------------------
// Preview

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
  $("previewSize").textContent = "";
  $("drawCanvas").hidden = true;
  updateFeedStrip();
}

function updateFeedStrip() {
  const feed = Number($("feed").value) || 0;
  const { w } = state.previewDims;
  $("feedStrip").hidden = !w || !feed;
  // Same scale as the preview: a percentage padding is relative to the paper's width.
  if (w) $("feedStrip").style.paddingTop = `${(feed / w) * 100}%`;
}

/** Leave room to keep drawing below whatever has been drawn so far. */
function drawingRoom() {
  let lowest = 0;
  for (const shape of state.drawings) {
    for (const point of shape.points) lowest = Math.max(lowest, point[1]);
  }
  return clamp(Math.ceil((lowest * 384 + 240) / 80) * 80, 560, 6000);
}

async function refreshPreview(force = false) {
  updatePrintButton();
  if (!hasContent() && !state.drawMode) {
    clearPreview();
    return;
  }
  const body = JSON.stringify(payload({ min_height: state.drawMode ? drawingRoom() : 0 }));
  if (!force && body === state.previewKey) return;
  const requestId = ++state.previewRequest;

  try {
    const response = await request("/api/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
    });
    const blob = await response.blob();
    if (requestId !== state.previewRequest) return;
    if (state.previewUrl) URL.revokeObjectURL(state.previewUrl);
    state.previewUrl = URL.createObjectURL(blob);
    state.previewKey = body;
    state.previewDims = {
      w: Number(response.headers.get("X-Print-Width")) || 0,
      h: Number(response.headers.get("X-Print-Height")) || 0,
    };
    $("preview").src = state.previewUrl;
    $("preview").hidden = false;
    $("previewEmpty").hidden = true;
    const length = (state.previewDims.h + Number($("feed").value)) / DOTS_PER_MM / 10;
    $("previewSize").textContent = state.drawMode ? "" : `${length.toFixed(1)} cm of paper`;
    $("downloadLink").href = state.previewUrl;
    $("downloadLink").download = `${$("title").value.trim() || "Thermal print"}.png`;
    $("downloadLink").hidden = state.drawMode;
    updateFeedStrip();
    redrawOverlay();
  } catch (error) {
    if (requestId !== state.previewRequest) return;
    $("previewSize").textContent = error.message;
  }
}

function schedulePreview() {
  clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(refreshPreview, 200);
}

// ---------------------------------------------------------------------------
// Printing

function updatePrintButton() {
  $("printBtn").disabled = state.busy || !hasContent();
  $("printBtn").textContent = state.busy ? "Printing…" : "Print";
}

function setCopies(count) {
  state.copies = clamp(count, 1, 5);
  $("copies").textContent = state.copies === 1 ? "1 copy" : `${state.copies} copies`;
  $("copiesDown").disabled = state.copies === 1;
  $("copiesUp").disabled = state.copies === 5;
}

async function printNow() {
  if (state.busy || !hasContent()) return;
  state.busy = true;
  updatePrintButton();
  await queuePrint("/api/queue", payload({ copies: state.copies }));
  setCopies(1);
  state.busy = false;
  updatePrintButton();
}

/** Hand a print to the queue, which waits for the printer if it is asleep. */
async function queuePrint(path, body) {
  try {
    const item = await api(path, body);
    state.myPrints.add(item.id);
    refreshQueue();
    return true;
  } catch (error) {
    showAlert("Couldn’t Print", error.message);
    return false;
  }
}

async function refreshQueue() {
  clearTimeout(state.queueTimer);
  try {
    state.queue = (await api("/api/queue")).items;
  } catch {
    // The status button already shows that the service is unreachable.
  }
  renderQueue();
  let settled = false;
  for (const item of state.queue) {
    if (!state.myPrints.has(item.id) || ["waiting", "printing"].includes(item.state)) continue;
    state.myPrints.delete(item.id);
    settled = true;
    if (item.state === "done") toast(item.job?.transport === "mock" ? "Practice print saved" : "Printed");
    if (item.state === "failed") reportFailure(item.message);
  }
  if (settled) refreshStatus();
  const active = state.queue.some((item) => ["waiting", "printing"].includes(item.state));
  state.queueTimer = setTimeout(refreshQueue, active || state.myPrints.size ? 1000 : 15000);
}

function renderQueue() {
  const waiting = state.queue.filter((item) => item.state === "waiting");
  const printing = state.queue.some((item) => item.state === "printing");
  const reason = waiting.find((item) => item.message)?.message;
  $("queueBar").hidden = !waiting.length && !printing;
  $("queueTitle").textContent = printing
    ? "Printing…"
    : waiting.length > 1 ? `${waiting.length} prints waiting` : reason ? "Waiting for the printer" : "Connecting…";
  $("queueText").textContent = printing ? "" : reason || "";
  $("queueCancel").hidden = !waiting.length;
  $("queueCancel").textContent = waiting.length > 1 ? "Cancel All" : "Cancel";
}

async function cancelQueue() {
  const waiting = state.queue.filter((item) => item.state === "waiting");
  // A print that starts in the meantime can no longer be cancelled, which is fine.
  await Promise.allSettled(waiting.map((item) => api(`/api/queue/${item.id}`, {}, "DELETE")));
  refreshQueue();
}

async function reportFailure(message) {
  const text = message.replace(/^Print failed: /, "").replace(/\.? Preview saved at \S+$/, "");
  const pressed = await showAlert("Couldn’t Print", text, [
    { id: "printer", label: "Printer…" },
    { id: "ok", label: "OK" },
  ]);
  if (pressed === "printer") openPrinter();
}

// ---------------------------------------------------------------------------
// Printer status and connection

/** One plain-language summary: { tone, text }. */
function describeStatus() {
  const status = state.status;
  if (!status) return { tone: "", text: "Checking printer…" };
  if (status.unreachable) return { tone: "problem", text: "Thermal isn’t running" };
  if (!status.connected) return { tone: "", text: "Not connected" };
  if (status.mock) return { tone: "ready", text: "Practice printer" };
  const detail = status.status || {};
  if (detail.paper_empty || detail.error === "no paper") return { tone: "problem", text: "Out of paper" };
  if (detail.cover_open) return { tone: "problem", text: "Cover open" };
  if (detail.overheating || detail.error === "overheated") return { tone: "problem", text: "Too hot" };
  if (detail.low_battery || detail.error === "low battery") return { tone: "problem", text: "Low battery" };
  if (detail.error) return { tone: "problem", text: "Needs attention" };
  return { tone: "ready", text: "Ready" };
}

function savedPrinter() {
  const config = state.config?.config || {};
  return config.device_name || config.device_address || null;
}

function canLeavePractice() {
  return state.status?.transport === "mock" && Boolean(savedPrinter());
}

function detailRow(label, value) {
  const row = document.createElement("div");
  row.className = "row";
  const name = document.createElement("span");
  name.className = "row-label";
  name.textContent = label;
  const text = document.createElement("span");
  text.className = "row-value";
  text.textContent = value;
  row.append(name, text);
  return row;
}

function renderStatus() {
  const status = state.status || {};
  const { tone, text } = describeStatus();
  $("statusDot").className = `dot ${tone}`;
  const battery = status.connected && !status.mock && status.battery != null ? ` · ${status.battery}%` : "";
  $("statusText").textContent = text + battery;

  const info = status.info || {};
  const name = status.mock ? "Practice Printer" : info.model || savedPrinter() || "No printer yet";
  $("printerName").textContent = name;
  $("printerState").textContent = status.mock && status.connected ? "Ready" : text;
  const rows = [];
  if (status.connected && !status.mock) {
    if (status.battery != null) rows.push(detailRow("Battery", `${status.battery}%`));
    if (info.firmware) rows.push(detailRow("Firmware", info.firmware));
  }
  $("printerDetails").replaceChildren(...rows);
  $("connectBtn").textContent = canLeavePractice()
    ? `Use ${savedPrinter()}`
    : status.connected ? "Disconnect" : "Connect";
  if (state.wasConnected !== Boolean(status.connected)) {
    state.wasConnected = Boolean(status.connected);
    refreshQueue();
  }
  $("connectBtn").parentElement.hidden = !status.connected && !savedPrinter();
  $("printerHint").textContent =
    !status.connected && savedPrinter() ? "Thermal reconnects by itself when you print. Wake the printer first." : "";
  $("labelModeRow").hidden = info.model === "MXW01" || state.config?.config?.protocol === "mxw01";
}

async function refreshStatus() {
  try {
    state.status = await api("/api/status");
  } catch {
    state.status = { connected: false, unreachable: true };
  }
  renderStatus();
}

/** Returns whether it worked. */
async function connect(body, button) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "Connecting…";
  try {
    state.status = await api("/api/connect", body);
    state.config = await api("/api/config");
    $("deviceList").replaceChildren();
    renderStatus();
    return true;
  } catch (error) {
    showAlert("Couldn’t Connect", error.message);
    refreshStatus();
    return false;
  } finally {
    button.disabled = false;
    if (button !== $("connectBtn")) button.textContent = label;
    else renderStatus();
  }
}

async function toggleConnection() {
  if (canLeavePractice()) {
    await connect({ transport: "ble", persist: false }, $("connectBtn"));
    return;
  }
  if (!state.status?.connected) {
    await connect({ persist: false }, $("connectBtn"));
    return;
  }
  try {
    await api("/api/disconnect", {});
  } catch (error) {
    showAlert("Couldn’t Disconnect", error.message);
  }
  refreshStatus();
}

function deviceRequest(device) {
  return { transport: "ble", address: device.address, name: device.name === "(unnamed)" ? null : device.name };
}

function renderDevices() {
  // Everything with Bluetooth shows up in a scan, so only fall back to the full list
  // when nothing looks like a printer.
  const likely = state.devices.filter((device) => device.likely_printer);
  const named = state.devices.filter((device) => device.name && device.name !== "(unnamed)");
  const shown = likely.length ? likely : named;
  $("deviceList").replaceChildren(
    ...shown.map((device) => {
      const row = detailRow(device.name || "Unnamed device", "");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "link";
      button.textContent = "Connect";
      button.addEventListener("click", () => connect(deviceRequest(device), button));
      row.lastElementChild.replaceWith(button);
      return row;
    })
  );
  if (!shown.length) $("deviceList").replaceChildren(detailRow("No printers found", ""));
}

async function scan() {
  if ($("scanBtn").disabled) return;
  $("scanBtn").disabled = true;
  $("scanBtn").textContent = "Searching…";
  $("scanHint").textContent = SCAN_HINT;
  $("deviceList").replaceChildren();
  try {
    state.devices = (await api("/api/devices?timeout=8")).devices || [];
    renderDevices();
    const likely = state.devices.filter((device) => device.likely_printer);
    if (!savedPrinter() && likely.length === 1) {
      // First run with one printer in range: there is nothing to choose.
      const button = $("deviceList").querySelector("button");
      if (await connect(deviceRequest(likely[0]), button)) {
        $("printerSheet").close();
        toast(`Connected to ${likely[0].name}`);
      }
    }
  } catch (error) {
    // Searching can start by itself, so explain in place rather than interrupting.
    $("scanHint").textContent = error.message;
  } finally {
    $("scanBtn").disabled = false;
    $("scanBtn").textContent = "Search Again";
  }
}

function openPrinter() {
  $("printerSheet").showModal();
  if (!state.status?.connected && !savedPrinter() && !state.status?.unreachable) scan();
}

// ---------------------------------------------------------------------------
// History

async function openHistory() {
  showHistoryDetail(null);
  $("historySheet").showModal();
  await loadHistory();
}

async function loadHistory() {
  const list = $("historyList");
  const note = (text) => {
    const empty = document.createElement("p");
    empty.className = "none";
    empty.textContent = text;
    list.replaceChildren(empty);
  };
  try {
    const { jobs } = await api("/api/history?limit=40");
    if (!jobs.length) {
      note("Your prints will appear here.");
      return;
    }
    const saved = jobs.filter((job) => job.saved);
    const recent = jobs.filter((job) => !job.saved);
    const section = (title, items) => {
      if (!items.length) return [];
      const heading = document.createElement("h2");
      heading.textContent = title;
      return [heading, ...items.map(historyItem)];
    };
    list.replaceChildren(...section("Saved", saved), ...section(saved.length ? "Recent" : "", recent));
  } catch (error) {
    note(error.message);
  }
}

function historyItem(job) {
  const button = document.createElement("button");
  button.type = "button";
  const image = document.createElement("img");
  image.src = job.preview_url;
  image.alt = "";
  image.loading = "lazy";
  const paper = document.createElement("span");
  paper.className = "paper-thumb";
  paper.append(image);
  const name = document.createElement("span");
  name.className = "name";
  name.textContent = job.title || "Untitled";
  const when = document.createElement("span");
  when.className = "sub";
  const date = new Date(job.created_at).toLocaleString([], {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
  when.textContent = job.printed ? date : `${date} · Not printed`;
  button.append(paper, name, when);
  button.addEventListener("click", () => showHistoryDetail(job));
  return button;
}

function showHistoryDetail(job) {
  state.historyJob = job;
  $("historyList").hidden = Boolean(job);
  $("historyDetail").hidden = !job;
  $("historyBack").hidden = !job;
  $("historyTitle").textContent = job ? job.title || "Untitled" : "Recent Prints";
  if (!job) return;
  $("historyImage").src = job.preview_url;
  $("historyImage").alt = `Print: ${job.title || "Untitled"}`;
  $("jobPrint").hidden = !job.editable;
  $("jobEdit").hidden = !job.editable;
  $("jobSave").textContent = job.saved ? "Remove from Saved" : "Save";
}

async function printJobAgain() {
  if (await queuePrint(`/api/jobs/${state.historyJob.id}/print`, {})) $("historySheet").close();
}

async function editJob() {
  try {
    const content = await api(`/api/jobs/${state.historyJob.id}/request`);
    if (!(await confirmReplace())) return;
    $("historySheet").close();
    fillPage(content);
  } catch (error) {
    showAlert("Couldn’t Open Print", error.message);
  }
}

async function toggleJobSaved() {
  try {
    const job = await api(`/api/jobs/${state.historyJob.id}`, { saved: !state.historyJob.saved }, "PATCH");
    showHistoryDetail(job);
    loadHistory();
  } catch (error) {
    showAlert("Couldn’t Save", error.message);
  }
}

async function deleteJob() {
  const pressed = await showAlert("Delete This Print?", "It will be removed from this list.", [
    { id: "cancel", label: "Cancel" },
    { id: "delete", label: "Delete", destructive: true },
  ]);
  if (pressed !== "delete") return;
  try {
    await api(`/api/jobs/${state.historyJob.id}`, {}, "DELETE");
    showHistoryDetail(null);
    loadHistory();
  } catch (error) {
    showAlert("Couldn’t Delete", error.message);
  }
}

// ---------------------------------------------------------------------------
// Gallery

function renderGallery() {
  $("galleryList").replaceChildren(
    ...GALLERY.map((item) => {
      const button = document.createElement("button");
      button.type = "button";
      const icon = document.createElement("span");
      icon.className = "gallery-icon";
      icon.setAttribute("aria-hidden", "true");
      icon.textContent = item.icon;
      button.append(icon, item.name);
      button.addEventListener("click", () => chooseGalleryItem(item));
      return button;
    })
  );
  const chips = GALLERY.slice(0, 4).map((item) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = item.name;
    button.addEventListener("click", () => chooseGalleryItem(item));
    return button;
  });
  const more = document.createElement("button");
  more.type = "button";
  more.textContent = "More…";
  more.addEventListener("click", openGallery);
  $("samples").replaceChildren(...chips, more);
}

function openGallery() {
  showGalleryForm(null);
  $("gallerySheet").showModal();
}

function showGalleryForm(item) {
  state.galleryItem = item;
  $("galleryList").hidden = Boolean(item);
  $("galleryForm").hidden = !item;
  $("galleryBack").hidden = !item;
  $("galleryTitle").textContent = item ? item.name : "Gallery";
  if (!item) return;
  $("galleryFields").replaceChildren(
    ...item.fields.map((field) => {
      const row = document.createElement("label");
      row.className = "row";
      const label = document.createElement("span");
      label.className = "row-label";
      label.textContent = field.label;
      const input = document.createElement("input");
      input.type = "text";
      input.name = field.id;
      input.className = "row-input";
      input.required = Boolean(field.required);
      input.value = field.value || "";
      input.placeholder = field.required ? "Required" : "Optional";
      input.autocomplete = "off";
      input.autocapitalize = "off";
      input.spellcheck = false;
      row.append(label, input);
      return row;
    })
  );
  $("galleryFields").querySelector("input").focus();
}

function chooseGalleryItem(item) {
  if (item.fields) {
    if (!$("gallerySheet").open) $("gallerySheet").showModal();
    showGalleryForm(item);
  } else {
    useGalleryItem(item, {});
  }
}

async function useGalleryItem(item, values) {
  if (!(await confirmReplace())) return;
  if ($("gallerySheet").open) $("gallerySheet").close();
  const { image, ...content } = item.make(values);
  fillPage({ ...content, image_base64: image });
}

// ---------------------------------------------------------------------------
// Phone access

function renderPhone(phone) {
  $("phoneToggle").checked = phone.enabled;
  $("phonePairing").hidden = !phone.enabled || !phone.qr;
  if (phone.qr) {
    $("phoneQr").src = `data:image/svg+xml,${encodeURIComponent(phone.qr)}`;
    $("phoneLink").value = phone.urls[0];
  } else if (phone.enabled) {
    showAlert("No Network", "Connect this computer to Wi-Fi, then open this window again.");
  }
}

async function openPhone() {
  $("phoneSheet").showModal();
  try {
    renderPhone(await api("/api/phone"));
  } catch (error) {
    showAlert("Phone Access", error.message);
  }
}

async function setPhone(body) {
  try {
    renderPhone(await api("/api/phone", body));
  } catch (error) {
    $("phoneToggle").checked = !$("phoneToggle").checked;
    showAlert("Phone Access", error.message);
  }
}

// ---------------------------------------------------------------------------
// Settings saved on the computer, shared by every device

function saveConfig(values) {
  Object.assign(state.pendingConfig, values);
  clearTimeout(state.configTimer);
  state.configTimer = setTimeout(async () => {
    const pending = state.pendingConfig;
    state.pendingConfig = {};
    try {
      await api("/api/config", pending, "PATCH");
    } catch (error) {
      showAlert("Couldn’t Save Setting", error.message);
    }
  }, 400);
}

async function loadConfig() {
  try {
    const result = await api("/api/config");
    state.config = result;
    const outdated = !(result.features || []).includes("queue");
    $("rendererWarning").hidden = !outdated;
    $("rendererWarning").textContent = outdated
      ? "Thermal was updated. Quit it and start it again to finish."
      : "";
    const config = result.config || {};
    if (config.darkness !== undefined) $("darkness").value = config.darkness;
    if (config.feed_dots !== undefined) $("feed").value = config.feed_dots;
    $("labelMode").checked = Boolean(config.label_mode);
    $("phoneBtn").hidden = !result.local;
    // Text settings follow you between devices; this browser's own are only a starting point.
    if (Object.keys(config.web_prefs || {}).length) applyPrefs(config.web_prefs);
    else if (state.hasSavedPrefs) saveConfig({ web_prefs: currentPrefs() });
  } catch (error) {
    $("rendererWarning").hidden = false;
    $("rendererWarning").textContent = error.message;
  }
  updateLabels();
}

// ---------------------------------------------------------------------------
// Content

function onContentChange() {
  $("message").placeholder = PLACEHOLDERS[choice("style")];
  const draft = {
    title: $("title").value,
    message: $("message").value,
    footer: $("footer").value,
    qr: $("qr").value,
    style: choice("style"),
  };
  try {
    if (state.privateDraft) localStorage.removeItem(DRAFT_KEY);
    else localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  } catch {
    // localStorage can be unavailable in private browsing.
  }
  updatePrintButton();
  schedulePreview();
}

function restoreDraft() {
  let draft = {};
  try {
    draft = JSON.parse(localStorage.getItem(DRAFT_KEY) || "{}");
  } catch {
    // Start with an empty note.
  }
  for (const id of ["title", "message", "footer", "qr"]) $(id).value = draft[id] || "";
  setChoice("style", draft.style || "note");
  onContentChange();
}

/** Ask before throwing away what is on the page. */
async function confirmReplace() {
  if (!hasContent()) return true;
  const pressed = await showAlert("Replace This Note?", "This clears what’s on the page.", [
    { id: "cancel", label: "Cancel" },
    { id: "clear", label: "Replace", destructive: true },
  ]);
  return pressed === "clear";
}

/** Put a print request on the page. Anything it leaves out is cleared, except text settings. */
function fillPage(content) {
  state.privateDraft = Boolean(content.private) || (content.qr || "").startsWith("WIFI:");
  for (const id of ["title", "message", "footer", "qr"]) $(id).value = content[id] || "";
  setChoice("style", content.style || "note");
  setImage(content.image_base64 || null);
  state.drawings = content.drawings || [];
  state.redo = [];
  if (content.font_size) {
    applyPrefs({
      fontFamily: content.font_family || "",
      fontSize: content.font_size,
      fontWeight: content.font_weight,
      textAlign: content.text_align,
      letterSpacing: content.letter_spacing,
      lineSpacing: content.line_spacing,
      orientation: content.orientation,
      autoFooter: content.auto_footer,
      photoMode: content.photo_mode,
    });
    updateLabels();
  }
  setDrawMode(false);
  updateDrawUi();
  onContentChange();
}

async function newNote() {
  if (!(await confirmReplace())) return;
  fillPage({});
  $("title").focus();
}

function replaceSelection(start, end, text) {
  const box = $("message");
  box.focus();
  box.setSelectionRange(start, end);
  // execCommand keeps the browser's undo history; setRangeText does not.
  if (!document.execCommand("insertText", false, text)) box.setRangeText(text, start, end, "end");
  onContentChange();
}

function format(button) {
  const box = $("message");
  const { selectionStart: start, selectionEnd: end, value } = box;
  const { wrap, prefix } = button.dataset;
  if (wrap) {
    replaceSelection(start, end, wrap + value.slice(start, end) + wrap);
    box.setSelectionRange(start + wrap.length, end + wrap.length);
    return;
  }
  const lineStart = value.lastIndexOf("\n", start - 1) + 1;
  const lines = value.slice(lineStart, end).split("\n");
  const remove = lines.every((line) => line.startsWith(prefix));
  replaceSelection(
    lineStart,
    end,
    lines.map((line) => (remove ? line.slice(prefix.length) : prefix + line)).join("\n")
  );
}

function setImage(value) {
  state.imageBase64 = value;
  $("imageThumb").hidden = !value;
  if (value) $("imageThumb").src = value;
  else $("imageThumb").removeAttribute("src");
  $("clearImage").hidden = !value;
  $("photoModeRow").hidden = !value;
  $("chooseImage").textContent = value ? "Replace…" : "Choose…";
  $("image").value = "";
}

function readAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("That file couldn’t be read."));
    reader.readAsDataURL(file);
  });
}

/** Shrink phone-sized photos to what the printer can show, which also converts HEIC. */
async function loadImage(file) {
  try {
    const source = await readAsDataUrl(file);
    const image = new Image();
    image.src = source;
    try {
      await image.decode();
    } catch {
      setImage(source); // The server may understand formats the browser does not.
      schedulePreview();
      return;
    }
    const scale = Math.min(1, 1200 / image.naturalWidth);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round((image.naturalWidth || 384) * scale));
    canvas.height = Math.max(1, Math.round((image.naturalHeight || 384) * scale));
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    setImage(canvas.toDataURL("image/jpeg", 0.92));
    schedulePreview();
  } catch (error) {
    showAlert("Couldn’t Add Photo", error.message);
  }
}

// ---------------------------------------------------------------------------
// Text settings and preferences

function updateLabels() {
  const levels = state.config?.darkness_levels || {};
  const darkness = $("darkness").value;
  $("darknessVal").textContent = levels[darkness] || "";
  $("darkness").setAttribute("aria-valuetext", levels[darkness] || darkness);
  $("darknessHint").textContent =
    darkness === "5"
      ? "Maximum heat can smudge fine print and uses more battery. Saved for every print."
      : "Darker uses more heat and thicker lines. Saved for every print.";
  const feed = Math.round(Number($("feed").value) / DOTS_PER_MM);
  $("feedVal").textContent = `${feed} mm`;
  $("fontSizeVal").textContent = $("fontSize").value;
  $("letterSpacingVal").textContent = $("letterSpacing").value;
  $("lineSpacingVal").textContent = `${Number($("lineSpacing").value).toFixed(2)}×`;
  for (const input of document.querySelectorAll('input[type="range"]')) {
    const position = (input.value - input.min) / (input.max - input.min);
    input.style.setProperty("--pos", `${position * 100}%`);
  }
}

function onTypeChange() {
  state.savedFontFamily = $("fontFamily").value;
  updateLabels();
  savePrefs();
  schedulePreview();
}

function renderFontOptions() {
  const select = $("fontFamily");
  let current = select.value || state.savedFontFamily;
  if (!current && !state.hasSavedPrefs) current = DEFAULT_FONT_FAMILY;
  select.replaceChildren();

  const defaultOption = document.createElement("option");
  defaultOption.value = "";
  defaultOption.textContent = "Automatic";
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
  groups.symbol.label = "Symbols";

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
    state.fonts = (await api("/api/fonts")).families || [];
    renderFontOptions();
    schedulePreview();
  } catch {
    // The banner already says the service is unreachable; "Automatic" still works.
  }
}

async function uploadFontFile(file) {
  const form = new FormData();
  form.append("file", file);
  try {
    const result = await (await request("/api/fonts/upload", { method: "POST", body: form })).json();
    await loadFonts();
    $("fontFamily").value = result.family;
    onTypeChange();
    toast(`Added ${result.family}`);
  } catch (error) {
    showAlert("Couldn’t Add Font", error.message);
  } finally {
    $("fontUpload").value = "";
  }
}

function currentPrefs() {
  return {
    fontFamily: $("fontFamily").value || "",
    fontSize: $("fontSize").value,
    fontWeight: $("fontWeight").value,
    textAlign: choice("textAlign"),
    letterSpacing: $("letterSpacing").value,
    lineSpacing: $("lineSpacing").value,
    orientation: choice("orientation"),
    drawStroke: $("strokeWidth").value,
    drawTextSize: $("drawTextSize").value,
    drawFill: $("fillShape").checked,
    autoFooter: $("autoFooter").checked,
    photoMode: $("photoMode").checked,
  };
}

function savePrefs() {
  const prefs = currentPrefs();
  saveConfig({ web_prefs: prefs });
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // localStorage can be unavailable in private browsing.
  }
}

function localPrefs() {
  try {
    return JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
  } catch {
    return {};
  }
}

function applyPrefs(prefs) {
  state.hasSavedPrefs = Object.keys(prefs).length > 0;
  state.savedFontFamily = typeof prefs.fontFamily === "string" ? prefs.fontFamily : "";
  if (state.fonts.length) {
    $("fontFamily").value = state.savedFontFamily;
    if ($("fontFamily").selectedIndex < 0) $("fontFamily").value = "";
  }
  const values = {
    fontSize: prefs.fontSize,
    fontWeight: prefs.fontWeight,
    letterSpacing: prefs.letterSpacing,
    lineSpacing: prefs.lineSpacing,
    strokeWidth: prefs.drawStroke,
    drawTextSize: prefs.drawTextSize,
  };
  for (const [id, value] of Object.entries(values)) if (value !== undefined) $(id).value = value;
  const switches = { fillShape: prefs.drawFill, autoFooter: prefs.autoFooter, photoMode: prefs.photoMode };
  for (const [id, value] of Object.entries(switches)) if (typeof value === "boolean") $(id).checked = value;
  if (prefs.textAlign) setChoice("textAlign", prefs.textAlign);
  if (prefs.orientation) setChoice("orientation", prefs.orientation);
}

// ---------------------------------------------------------------------------
// Drawing mode

function updateDrawUi() {
  const count = state.drawings.length;
  $("drawCount").textContent = count ? plural(count, "shape") : "";
  $("drawModeBtn").textContent = count ? "Edit…" : "Draw…";
  $("undoDraw").disabled = !count;
  $("clearDraw").disabled = !count;
  $("redoDraw").disabled = !state.redo.length;
  for (const button of $("drawTools").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.tool === state.drawTool));
  }
  $("strokeField").hidden = state.drawTool === "text";
  $("drawTextField").hidden = state.drawTool !== "text";
  $("fillField").hidden = !CLOSED_TOOLS.has(state.drawTool);
}

function setDrawMode(on) {
  if (state.drawMode === on) return;
  state.drawMode = on;
  state.activeShape = null;
  hideDrawTextInput({ cancel: true });
  $("drawBar").hidden = !on;
  document.body.classList.toggle("drawing", on);
  if (on) window.scrollTo(0, 0);
  updateDrawUi();
  updateLabels();
  redrawOverlay();
  refreshPreview(true);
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

function drawShapeOnCanvas(ctx, shape, width) {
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
    drawShapeOnCanvas(ctx, shape, canvas.width);
  }
  if (state.activeShape) {
    drawShapeOnCanvas(ctx, state.activeShape, canvas.width);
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

async function clearDrawings() {
  const pressed = await showAlert("Delete Drawing?", "This removes everything you’ve drawn.", [
    { id: "cancel", label: "Cancel" },
    { id: "delete", label: "Delete", destructive: true },
  ]);
  if (pressed !== "delete") return;
  state.drawings = [];
  state.redo = [];
  updateDrawUi();
  redrawOverlay();
  schedulePreview();
}

// ---------------------------------------------------------------------------
// Events

function wireDrawingEvents() {
  $("drawModeBtn").addEventListener("click", () => setDrawMode(true));
  $("doneDraw").addEventListener("click", () => setDrawMode(false));
  $("drawTools").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-tool]");
    if (!button) return;
    state.drawTool = button.dataset.tool;
    updateDrawUi();
  });
  for (const id of ["strokeWidth", "drawTextSize", "fillShape"]) {
    $(id).addEventListener("input", () => {
      updateLabels();
      savePrefs();
    });
  }
  $("undoDraw").addEventListener("click", undoDrawing);
  $("redoDraw").addEventListener("click", redoDrawing);
  $("clearDraw").addEventListener("click", clearDrawings);

  const canvas = $("drawCanvas");
  canvas.addEventListener("pointerdown", (event) => {
    if (!state.drawMode || !state.previewDims.w || event.button !== 0 || !event.isPrimary) return;
    event.preventDefault();
    const point = drawPoint(event);
    if (!point) return;
    if (state.drawTool === "text") {
      openDrawTextInput(point, event);
      return;
    }
    beginShape(point);
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!state.activeShape || !event.isPrimary) return;
    const point = drawPoint(event);
    if (point) updateActiveShape(point);
  });
  canvas.addEventListener("pointerup", (event) => {
    if (event.isPrimary) finishShape();
  });
  canvas.addEventListener("pointercancel", () => {
    state.activeShape = null;
    redrawOverlay();
  });
}

function wireEvents() {
  for (const id of ["title", "message", "qr", "footer"]) {
    $(id).addEventListener("input", onContentChange);
  }
  for (const input of document.querySelectorAll('input[name="style"]')) {
    input.addEventListener("change", onContentChange);
  }
  $("formatBar").addEventListener("pointerdown", (event) => event.preventDefault()); // keep the selection
  $("formatBar").addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button) format(button);
  });
  for (const id of ["autoFooter", "photoMode"]) {
    $(id).addEventListener("change", () => {
      savePrefs();
      schedulePreview();
    });
  }

  $("chooseImage").addEventListener("click", () => $("image").click());
  $("image").addEventListener("change", () => {
    const file = $("image").files[0];
    if (file) loadImage(file);
  });
  $("clearImage").addEventListener("click", () => {
    setImage(null);
    schedulePreview();
  });
  const imageFrom = (transfer) =>
    [...(transfer?.files || [])].find((file) => file.type.startsWith("image/"));
  document.addEventListener("paste", (event) => {
    const file = imageFrom(event.clipboardData);
    if (!file) return;
    event.preventDefault();
    loadImage(file);
  });
  document.addEventListener("dragover", (event) => {
    if (event.dataTransfer.types.includes("Files")) event.preventDefault();
  });
  document.addEventListener("drop", (event) => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    const file = imageFrom(event.dataTransfer);
    if (file) loadImage(file);
  });

  $("darkness").addEventListener("input", () => {
    updateLabels();
    saveConfig({ darkness: Number($("darkness").value) });
    schedulePreview();
  });
  $("feed").addEventListener("input", () => {
    updateLabels();
    updateFeedStrip();
    saveConfig({ feed_dots: Number($("feed").value) });
    schedulePreview();
  });
  $("labelMode").addEventListener("change", () => saveConfig({ label_mode: $("labelMode").checked }));

  const typeInputs = document.querySelectorAll(
    '#fontFamily, #fontWeight, #fontSize, #lineSpacing, #letterSpacing, [name="textAlign"], [name="orientation"]'
  );
  for (const input of typeInputs) input.addEventListener("input", onTypeChange);
  $("uploadFontBtn").addEventListener("click", () => $("fontUpload").click());
  $("fontUpload").addEventListener("change", () => {
    const file = $("fontUpload").files[0];
    if (file) uploadFontFile(file);
  });

  $("copiesDown").addEventListener("click", () => setCopies(state.copies - 1));
  $("copiesUp").addEventListener("click", () => setCopies(state.copies + 1));
  $("printBtn").addEventListener("click", printNow);
  $("newBtn").addEventListener("click", newNote);

  $("printerBtn").addEventListener("click", openPrinter);
  $("connectBtn").addEventListener("click", toggleConnection);
  $("scanBtn").addEventListener("click", scan);
  $("mockBtn").addEventListener("click", () => connect({ transport: "mock", persist: false }, $("mockBtn")));
  $("historyBtn").addEventListener("click", openHistory);
  $("jobPrint").addEventListener("click", printJobAgain);
  $("jobEdit").addEventListener("click", editJob);
  $("jobSave").addEventListener("click", toggleJobSaved);
  $("jobDelete").addEventListener("click", deleteJob);
  $("queueCancel").addEventListener("click", cancelQueue);
  $("galleryBtn").addEventListener("click", openGallery);
  $("galleryBack").addEventListener("click", () => showGalleryForm(null));
  $("galleryForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const values = Object.fromEntries(new FormData($("galleryForm")));
    for (const key of Object.keys(values)) values[key] = values[key].trim();
    useGalleryItem(state.galleryItem, values);
  });
  $("historyBack").addEventListener("click", () => showHistoryDetail(null));
  $("phoneBtn").addEventListener("click", openPhone);
  $("phoneToggle").addEventListener("change", () => setPhone({ enabled: $("phoneToggle").checked }));
  $("phoneLink").addEventListener("focus", () => $("phoneLink").select());
  $("phoneReset").addEventListener("click", async () => {
    const pressed = await showAlert("Disconnect All Phones?", "Each phone must scan a new code to print again.", [
      { id: "cancel", label: "Cancel" },
      { id: "reset", label: "Disconnect", destructive: true },
    ]);
    if (pressed === "reset") setPhone({ enabled: true, reset: true });
  });
  for (const sheet of document.querySelectorAll(".sheet")) {
    sheet.addEventListener("click", (event) => {
      if (event.target === sheet || event.target.closest("[data-close]")) sheet.close();
    });
  }

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && state.activeShape) {
      state.activeShape = null;
      redrawOverlay();
    }
    if ((event.metaKey || event.ctrlKey) && event.key === "Enter" && !document.querySelector("dialog[open]")) {
      event.preventDefault();
      printNow();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    refreshStatus();
    refreshQueue();
  });
}

async function boot() {
  applyPrefs(localPrefs());
  renderGallery();
  wireEvents();
  wireDrawingEvents();
  setCopies(1);
  updateDrawUi();
  updateLabels();
  restoreDraft();
  await loadConfig();
  await Promise.all([loadFonts(), refreshStatus()]);
  refreshQueue();
  const neverSetUp = state.config?.local && !savedPrinter() && !state.status.connected;
  if (neverSetUp && !state.config.config.serial_port && !state.status.unreachable && state.status.transport !== "mock") {
    openPrinter();
  }
  setInterval(() => {
    if (!document.hidden) refreshStatus();
  }, 15000);
}

boot();
