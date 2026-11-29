const DPI_PRESETS = [127, 169, 254, 318, 423, 508];
const STORE_KEY = "boxinserts-material-test";

let mode = "engrave";
let speedUnit = "mm/min";
let dpis = [254, 318, 423];
let toneDpi = 254;
let imagePng = "";
let imageCanvas = null;
let previewImage = null;
let toneImage = null;
let toneSrc = "";
let lastPlan = null;
let previewTimer = 0;
let previewRequest = 0;

const el = (id) => document.getElementById(id);

function pretty(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  if (Math.abs(number - Math.round(number)) < 1e-6) return String(Math.round(number));
  return String(Math.round(number * 100) / 100);
}

function intervalMm(dpi) {
  return (25.4 / dpi).toFixed(3);
}

function setPressed(id, on) {
  el(id).setAttribute("aria-pressed", on ? "true" : "false");
}

function readNumber(id, label) {
  const value = parseFloat(el(id).value);
  if (!Number.isFinite(value)) {
    throw new Error(`Enter a number for ${label}.`);
  }
  return value;
}

function payload(withImage) {
  const body = {
    name: el("test-name").value,
    material: el("material").value,
    mode,
    power_min: readNumber("power-min", "low power"),
    power_max: readNumber("power-max", "high power"),
    power_count: readNumber("power-count", "power steps"),
    speed_min: readNumber("speed-min", "the slowest speed"),
    speed_max: readNumber("speed-max", "the fastest speed"),
    speed_count: readNumber("speed-count", "speed steps"),
    speed_unit: speedUnit,
    dpis: dpis.slice(),
    cell_w: readNumber("cell-w", "patch width"),
    cell_h: readNumber("cell-h", "patch height"),
    gap: readNumber("gap", "the gap"),
    passes: readNumber("passes", "passes"),
    label_power: readNumber("label-power", "label power"),
    label_speed: readNumber("label-speed", "label speed"),
    image_mode: el("image-mode").value,
    image_split: el("image-split").checked,
    tone_size: readNumber("tone-size", "the round"),
  };
  if (mode === "tone") {
    const speed = readNumber("tone-speed", "the speed");
    body.speed_min = speed;
    body.speed_max = speed;
    body.speed_count = 1;
    body.dpis = [toneDpi];
  }
  if (withImage && mode === "image") {
    if (el("image-split").checked) body.image_strips = sliceStrips(dpis.length);
    else body.image_png = imagePng;
  }
  return body;
}

function syncMode() {
  const tone = mode === "tone";
  setPressed("mode-engrave", mode === "engrave");
  setPressed("mode-image", mode === "image");
  setPressed("mode-tone", tone);
  setPressed("mode-cut", mode === "cut");
  el("image-fields").hidden = mode !== "image";
  el("power-fields").hidden = tone;
  el("speed-range").hidden = tone;
  el("speed-hint").hidden = tone;
  el("tone-fields").hidden = !tone;
  el("dpi-fields").hidden = mode === "cut";
  el("patch-fields").hidden = tone;
  el("dpi-hint").textContent = tone
    ? "The round uses one interval. DPI is 25.4 divided by the line interval in millimetres."
    : "The bands in each rectangle run from coarse at the top to fine at the bottom. The line interval in millimetres is 25.4 divided by the DPI, which is the LightBurn interval.";
  el("dpi-add").textContent = tone ? "Use DPI" : "Add DPI";
  el("layer-hint").textContent = tone
    ? "The round is one grayscale image. Min power is 0% and max power is 100%, so a black area runs at 100% and a white area does not fire. The number beside a wedge is that percent. Power, speed, and DPI are in the center of the ring. The material name and the border are a line on the Labels layer. Stay with the machine while it runs."
    : "Each band is one third as tall as it is wide. Three DPI values stack in one rectangle. Each speed and DPI is its own layer. Max power on those layers is 100% and min power is 0%, so the Power Scale on a band is the percent printed above it. The words and the border are a line on the Labels layer. For a first cut test on a 20W diode, try something like 100 to 400 mm/min at 60 to 100% power. Stay with the machine while it runs.";
}

function syncUnit() {
  setPressed("unit-mm-min", speedUnit === "mm/min");
  setPressed("unit-mm-s", speedUnit === "mm/s");
  el("label-unit").textContent = speedUnit;
}

function syncSquare() {
  const locked = mode === "cut" && el("cell-square").checked;
  const ratio = mode === "engrave" || mode === "image";
  el("cell-h").disabled = locked || ratio;
  if (locked) el("cell-h").value = el("cell-w").value;
  if (ratio) {
    const width = parseFloat(el("cell-w").value);
    el("cell-h").value = Number.isFinite(width) ? String(Math.round((width / 3) * 10) / 10) : "";
  }
  el("cell-square").closest("label").hidden = mode !== "cut";
  el("cell-h-name").textContent = mode === "cut" ? "Height (mm)" : "Band (mm)";
}

function renderDpis() {
  const box = el("dpi-picks");
  const selected = mode === "tone" ? [toneDpi] : dpis;
  const shown = DPI_PRESETS.slice();
  selected.forEach((dpi) => {
    if (!shown.some((preset) => Math.abs(preset - dpi) < 0.05)) shown.push(dpi);
  });
  shown.sort((a, b) => a - b);
  box.replaceChildren();
  shown.forEach((dpi) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${pretty(dpi)} · ${intervalMm(dpi)} mm`;
    const on = selected.some((value) => Math.abs(value - dpi) < 0.05);
    button.setAttribute("aria-pressed", on ? "true" : "false");
    button.title = mode === "tone" ? "Use this DPI" : on ? "Remove this DPI" : "Add this DPI";
    button.addEventListener("click", () => toggleDpi(dpi));
    box.appendChild(button);
  });
}

function toggleDpi(dpi) {
  if (mode === "tone") {
    toneDpi = dpi;
    el("status").textContent = "";
    renderDpis();
    schedule();
    return;
  }
  const has = dpis.some((value) => Math.abs(value - dpi) < 0.05);
  if (has) {
    if (dpis.length === 1) {
      el("status").textContent = "Keep at least one DPI.";
      return;
    }
    dpis = dpis.filter((value) => Math.abs(value - dpi) >= 0.05);
  } else {
    if (dpis.length >= 6) {
      el("status").textContent = "Six DPI blocks is the most on one sheet.";
      return;
    }
    dpis.push(dpi);
    dpis.sort((a, b) => a - b);
    el("status").textContent = "";
  }
  renderDpis();
  schedule();
}

function addDpi() {
  const dpi = parseFloat(el("dpi-custom").value);
  if (!Number.isFinite(dpi) || dpi < 50 || dpi > 1200) {
    el("status").textContent = "DPI has to be between 50 and 1200.";
    return;
  }
  const rounded = Math.round(dpi * 10) / 10;
  el("dpi-custom").value = "";
  if (mode === "tone") {
    toneDpi = rounded;
    el("status").textContent = "";
    renderDpis();
    schedule();
    return;
  }
  if (dpis.some((value) => Math.abs(value - rounded) < 0.05)) {
    el("status").textContent = `${pretty(rounded)} DPI is already on the sheet.`;
    return;
  }
  toggleDpi(rounded);
}

function saveLocal() {
  try {
    const data = payload(false);
    data.square = el("cell-square").checked;
    data.fill_dpis = dpis.slice();
    data.tone_dpi = toneDpi;
    data.tone_speed = el("tone-speed").value;
    data.tone_size = el("tone-size").value;
    data.fill_speed_min = el("speed-min").value;
    data.fill_speed_max = el("speed-max").value;
    data.fill_speed_count = el("speed-count").value;
    localStorage.setItem(STORE_KEY, JSON.stringify(data));
  } catch (error) {
    /* A half-filled form is not stored. */
  }
}

function loadLocal() {
  let data = null;
  try {
    data = JSON.parse(localStorage.getItem(STORE_KEY) || "null");
  } catch (error) {
    data = null;
  }
  if (!data || typeof data !== "object") return;
  const fields = {
    "test-name": data.name,
    material: data.material,
    "power-min": data.power_min,
    "power-max": data.power_max,
    "power-count": data.power_count,
    "speed-min": data.speed_min,
    "speed-max": data.speed_max,
    "speed-count": data.speed_count,
    "cell-w": data.cell_w,
    "cell-h": data.cell_h,
    gap: data.gap,
    passes: data.passes,
    "label-power": data.label_power,
    "label-speed": data.label_speed,
  };
  Object.entries(fields).forEach(([id, value]) => {
    if (value !== undefined && value !== null && el(id)) el(id).value = value;
  });
  if (Array.isArray(data.fill_dpis) && data.fill_dpis.length) {
    dpis = data.fill_dpis.map(Number).filter((value) => Number.isFinite(value) && value >= 50 && value <= 1200).slice(0, 6);
  } else if (Array.isArray(data.dpis) && data.dpis.length && data.mode !== "tone") {
    dpis = data.dpis.map(Number).filter((value) => Number.isFinite(value) && value >= 50 && value <= 1200).slice(0, 6);
  }
  if (!dpis.length) dpis = [254, 318, 423];
  if (Number.isFinite(Number(data.tone_dpi))) toneDpi = Number(data.tone_dpi);
  if (data.tone_speed !== undefined && data.tone_speed !== null) el("tone-speed").value = data.tone_speed;
  if (data.tone_size !== undefined && data.tone_size !== null) el("tone-size").value = data.tone_size;
  if (data.fill_speed_min !== undefined && data.fill_speed_min !== null) el("speed-min").value = data.fill_speed_min;
  if (data.fill_speed_max !== undefined && data.fill_speed_max !== null) el("speed-max").value = data.fill_speed_max;
  if (data.fill_speed_count !== undefined && data.fill_speed_count !== null) el("speed-count").value = data.fill_speed_count;
  if (data.mode === "engrave" || data.mode === "image" || data.mode === "cut" || data.mode === "tone") mode = data.mode;
  if (data.speed_unit === "mm/min" || data.speed_unit === "mm/s") speedUnit = data.speed_unit;
  if (data.image_mode && el("image-mode").querySelector(`option[value="${data.image_mode}"]`)) {
    el("image-mode").value = data.image_mode;
  }
  if (typeof data.image_split === "boolean") el("image-split").checked = data.image_split;
  if (typeof data.square === "boolean") el("cell-square").checked = data.square;
}

async function errorText(response) {
  const text = await response.text();
  try {
    const body = JSON.parse(text);
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) {
      return body.detail.map((item) => item.msg || "").filter(Boolean).join(" ");
    }
  } catch (error) {
    /* The body is already text. */
  }
  return text || "The sheet could not be built.";
}

function schedule() {
  window.clearTimeout(previewTimer);
  previewTimer = window.setTimeout(refresh, 180);
}

async function refresh() {
  let body;
  try {
    body = payload(false);
  } catch (error) {
    el("status").textContent = error.message;
    return;
  }
  const request = ++previewRequest;
  saveLocal();
  let response;
  try {
    response = await fetch("/api/material-test/preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (error) {
    if (request === previewRequest) el("status").textContent = "The preview did not load.";
    return;
  }
  if (request !== previewRequest) return;
  if (!response.ok) {
    el("status").textContent = await errorText(response);
    return;
  }
  lastPlan = await response.json();
  el("status").textContent = "";
  draw(lastPlan);
}

function draw(plan) {
  const canvas = el("sheet");
  const maxW = Math.max(280, canvas.parentElement.clientWidth - 8);
  const aspect = plan.height / plan.width;
  const cssW = maxW;
  const cssH = Math.max(320, Math.min(980, cssW * aspect));
  const dpr = window.devicePixelRatio || 1;
  canvas.style.width = `${cssW}px`;
  canvas.style.height = `${cssH}px`;
  canvas.width = Math.round(cssW * dpr);
  canvas.height = Math.round(cssH * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, cssW, cssH);
  const scale = Math.min((cssW - 16) / plan.width, (cssH - 16) / plan.height);
  const ox = (cssW - plan.width * scale) / 2;
  const oy = (cssH - plan.height * scale) / 2;

  function point(x, y) {
    return [ox + x * scale, oy + (plan.height - y) * scale];
  }

  ctx.fillStyle = "#c4a574";
  ctx.fillRect(ox, oy, plan.width * scale, plan.height * scale);

  plan.patches.forEach((patch) => {
    const [x, y] = point(patch.left, patch.bottom + patch.h);
    const w = patch.w * scale;
    const h = patch.h * scale;
    if (plan.style === "tone") {
      ctx.fillStyle = "#f7f1e6";
      ctx.fillRect(x, y, w, h);
      paintTone(ctx, plan, x, y, w, h);
      return;
    }
    if (plan.style === "line") {
      const tone = patch.tone;
      ctx.strokeStyle = `rgb(${Math.round(90 - tone * 70)}, ${Math.round(48 - tone * 36)}, ${Math.round(24 - tone * 16)})`;
      ctx.lineWidth = Math.max(1, scale * 0.35);
      ctx.strokeRect(x + 0.5, y + 0.5, Math.max(0, w - 1), Math.max(0, h - 1));
      return;
    }
    if (plan.style === "image" && previewImage && previewImage.complete && previewImage.naturalWidth) {
      if (plan.split && plan.stripCount > 1) {
        const sliceH = previewImage.naturalHeight / plan.stripCount;
        const sliceY = (patch.strip || 0) * sliceH;
        ctx.drawImage(previewImage, 0, sliceY, previewImage.naturalWidth, sliceH, x, y, w, h);
      } else {
        ctx.drawImage(previewImage, x, y, w, h);
      }
      ctx.fillStyle = `rgba(40, 22, 8, ${0.08 + patch.tone * 0.55})`;
      ctx.fillRect(x, y, w, h);
      ctx.strokeStyle = "rgba(36, 24, 15, 0.45)";
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 0.5, y + 0.5, Math.max(0, w - 1), Math.max(0, h - 1));
      return;
    }
    const tone = plan.style === "image" ? 0.35 : patch.tone;
    const red = Math.round(186 - tone * 140);
    const green = Math.round(140 - tone * 112);
    const blue = Math.round(78 - tone * 60);
    ctx.fillStyle = `rgb(${red}, ${green}, ${blue})`;
    ctx.fillRect(x, y, w, h);
    if (plan.style === "fill") {
      ctx.strokeStyle = "rgba(36, 24, 15, 0.45)";
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 0.5, y + 0.5, Math.max(0, w - 1), Math.max(0, h - 1));
    }
  });

  const border = plan.border;
  const [bx, by] = point(border.left, border.bottom + border.h);
  ctx.strokeStyle = "#3a2a18";
  ctx.lineWidth = Math.max(1, scale * 0.25);
  ctx.strokeRect(bx, by, border.w * scale, border.h * scale);

  ctx.fillStyle = "#24180f";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  plan.labels.forEach((label) => {
    const [x, y] = point(label.x, label.y);
    ctx.font = `${Math.max(9, label.h * scale)}px "Segoe UI", sans-serif`;
    ctx.fillText(label.text, x, y);
  });

  el("sheet-meta").textContent = plan.summary;
  el("sheet-detail").textContent = plan.detail;
  el("sheet-notes").textContent = (plan.notes || []).join(" ");
}

function paintTone(ctx, plan, x, y, w, h) {
  if (!plan.picture) return;
  const src = `data:image/png;base64,${plan.picture}`;
  if (toneSrc !== src) {
    toneSrc = src;
    const img = new Image();
    toneImage = img;
    img.onload = () => {
      if (lastPlan && lastPlan.picture === plan.picture) draw(lastPlan);
    };
    img.src = src;
  }
  if (toneImage && toneImage.complete && toneImage.naturalWidth) {
    ctx.drawImage(toneImage, x, y, w, h);
  }
}

async function download() {
  const button = el("download");
  let body;
  try {
    body = payload(true);
  } catch (error) {
    el("status").textContent = error.message;
    return;
  }
  if (mode === "image" && !imagePng) {
    el("status").textContent = "Choose a picture for the image test.";
    return;
  }
  button.disabled = true;
  el("status").textContent = "Building the LightBurn file…";
  try {
    const response = await fetch("/api/material-test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      el("status").textContent = await errorText(response);
      return;
    }
    const blob = await response.blob();
    const header = response.headers.get("Content-Disposition") || "";
    const named = header.match(/filename="([^"]+)"/);
    const name = (named && named[1]) || (lastPlan && lastPlan.filename) || "material-test.lbrn2";
    const link = document.createElement("a");
    const url = URL.createObjectURL(blob);
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 2000);
    el("status").textContent = `Downloaded ${name}. Open it in LightBurn and save it with this material.`;
  } catch (error) {
    el("status").textContent = "The file did not download.";
  } finally {
    button.disabled = false;
  }
}

function sliceStrips(count) {
  if (!imageCanvas) throw new Error("Choose a picture for the image test.");
  const strips = [];
  for (let index = 0; index < count; index += 1) {
    const sourceY = Math.round(index * imageCanvas.height / count);
    const sourceEnd = Math.round((index + 1) * imageCanvas.height / count);
    const piece = document.createElement("canvas");
    piece.width = imageCanvas.width;
    piece.height = Math.max(1, sourceEnd - sourceY);
    piece.getContext("2d").drawImage(
      imageCanvas,
      0, sourceY, imageCanvas.width, piece.height,
      0, 0, piece.width, piece.height
    );
    strips.push(piece.toDataURL("image/png").split(",")[1]);
  }
  return strips;
}

function loadImage(file) {
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    const source = new Image();
    source.onload = () => {
      const max = 280;
      const scale = Math.min(1, max / Math.max(source.width, source.height));
      const width = Math.max(1, Math.round(source.width * scale));
      const height = Math.max(1, Math.round(source.height * scale));
      const canvas = document.createElement("canvas");
      canvas.width = width;
      canvas.height = height;
      canvas.getContext("2d").drawImage(source, 0, 0, width, height);
      const url = canvas.toDataURL("image/png");
      imageCanvas = canvas;
      imagePng = url.split(",")[1];
      const thumb = el("image-thumb");
      thumb.src = url;
      thumb.hidden = false;
      thumb.alt = file.name;
      previewImage = source;
      el("status").textContent = "";
      if (lastPlan) draw(lastPlan);
    };
    source.onerror = () => {
      el("status").textContent = "That picture could not be read. Use a PNG, JPEG, or WebP.";
    };
    source.src = String(reader.result);
  };
  reader.readAsDataURL(file);
}

document.querySelectorAll("input, select").forEach((node) => {
  node.addEventListener("input", () => {
    if (node.id === "cell-w") syncSquare();
    schedule();
  });
  node.addEventListener("change", () => {
    if (node.id === "cell-w") syncSquare();
    schedule();
  });
});

function setMode(next) {
  mode = next;
  syncMode();
  syncSquare();
  renderDpis();
  el("status").textContent = "";
  schedule();
}

el("mode-engrave").addEventListener("click", () => setMode("engrave"));
el("mode-image").addEventListener("click", () => setMode("image"));
el("mode-tone").addEventListener("click", () => setMode("tone"));
el("mode-cut").addEventListener("click", () => setMode("cut"));
el("unit-mm-min").addEventListener("click", () => { speedUnit = "mm/min"; syncUnit(); schedule(); });
el("unit-mm-s").addEventListener("click", () => { speedUnit = "mm/s"; syncUnit(); schedule(); });
el("cell-square").addEventListener("change", () => { syncSquare(); schedule(); });
el("image-split").addEventListener("change", schedule);
el("dpi-add").addEventListener("click", addDpi);
el("dpi-custom").addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    addDpi();
  }
});
el("image-pick").addEventListener("click", () => el("image-file").click());
el("image-file").addEventListener("change", () => {
  const file = el("image-file").files && el("image-file").files[0];
  el("image-file").value = "";
  if (file) loadImage(file);
});
el("download").addEventListener("click", download);
window.addEventListener("resize", () => { if (lastPlan) draw(lastPlan); });

loadLocal();
syncMode();
syncUnit();
syncSquare();
renderDpis();
refresh();
