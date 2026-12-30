import { logView } from "./log.js";
import { openEditor } from "./editor.js";
import { giveBack, hold, holdEdit, letGo, mend, results, saveHeld, site } from "./keep.js";
import { setLight } from "./light.js";
import { count, flip, glide, pop, swap } from "./motion.js";

// ---------- helpers ----------
export function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "style") for (const [p, x] of Object.entries(v)) p.startsWith("--") ? el.style.setProperty(p, x) : (el.style[p] = x);
    else if (k in el && k !== "list") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat(9).filter((x) => x != null && x !== false));
  return el;
}
export const $ = (s, root = document) => root.querySelector(s);

export async function api(path, { method = "GET", json, form } = {}, tries = 0) {
  let r;
  try {
    r = await fetch("/api/" + path, { method, headers: json ? { "Content-Type": "application/json" } : {}, body: json ? JSON.stringify(json) : form });
  } catch { throw new Error("The server can't be reached. Check your connection."); }
  if (r.status === 401) { location.href = "/login"; throw new Error("Sign in again to continue."); }
  const data = await r.json().catch(() => ({}));
  if (r.status === 410 && tries < 250 && (await giveBack(data.gone))) return api(path, { method, json, form }, tries + 1);
  if (r.status === 413) throw new Error(data.error || `Files can be at most ${site.max_mb} MB.`);
  if (!r.ok) throw new Error(data.error || "That didn't work. Check the values and try again.");
  return data;
}

let toastTimer;
export function toast(text, bad = false) {
  const t = $("#toast");
  t.textContent = text; t.className = bad ? "bad" : "";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.textContent = ""), bad ? 8000 : 3500);
}
export const fail = (e) => toast(e.message, true);
export const sizeText = (n) => n < 1024 ? `${n} bytes` : n < 1048576 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : `${(n / 1048576).toFixed(1)} MB`;
export const preview = (id, page = 1, width = 400) => `/api/files/${id}/preview?page=${page}&width=${width}`;
const isPdf = (f) => f.mime === "application/pdf";
const canPreview = (f) => f.mime.startsWith("image/") || (isPdf(f) && f.pages);

export function pickFiles(accept, multiple, done) {
  const input = h("input", { type: "file", accept, multiple });
  input.addEventListener("change", () => input.files.length && done([...input.files]));
  input.click();
}
export const tooBig = (file) => file.size > site.max_mb * 1048576 && `${file.name} is over ${site.max_mb} MB.`;
/** A link that saves a file. On the temporary site it comes from this page, not the server. */
export const downloadLink = (f) => h("a", { class: "button", href: `/api/files/${f.id}/download`, download: "",
  onclick: (e) => { if (site.temporary) { e.preventDefault(); saveHeld(f).catch(fail); } } }, "Download");
export function upload(file, onprogress = () => {}) {
  return new Promise((ok, no) => {
    if (tooBig(file)) return no(new Error(tooBig(file)));
    const x = new XMLHttpRequest(), form = new FormData();
    form.append("file", file);
    x.open("POST", "/api/upload");
    x.upload.onprogress = (e) => e.lengthComputable && onprogress(e.loaded / e.total);
    x.onload = () => {
      let d = {};
      try { d = JSON.parse(x.responseText); } catch {}
      if (x.status === 401) location.href = "/login";
      if (x.status === 200) hold(d, file);
      x.status === 200 ? ok(d) : no(new Error(d.error || (x.status === 413 ? `${file.name} is too big.` : `${file.name} couldn't be added.`)));
    };
    x.onerror = () => no(new Error("The upload stopped. Check your connection."));
    x.send(form);
  });
}

// ---------- tools ----------
const ACCEPT = "image/*,.heic,.heif,.avif,.svg,.pdf,application/pdf";
const PAPER = { a3: [297, 420], a4: [210, 297], a5: [148, 210], letter: [215.9, 279.4], legal: [215.9, 355.6] };
const FORMATS = [["pdf", "PDF"], ["jpg", "JPG"], ["png", "PNG"], ["webp", "WebP"], ["avif", "AVIF"], ["heic", "HEIC"], ["tiff", "TIFF"], ["bmp", "BMP"], ["gif", "GIF"], ["ico", "ICO"], ["docx", "Word"], ["txt", "Text"]];
// Each format is its own piece of coloured glass. Choosing one turns the room's light that colour
const GLASS = { pdf: "#ff7d66", jpg: "#ffb648", png: "#4fe3d0", webp: "#b9e24d", avif: "#62c4ff", heic: "#ff92ba", tiff: "#b7a1ff", bmp: "#ecd38a", gif: "#ff9b45", ico: "#7df0a9", docx: "#86b0ff", txt: "#d7f5ea" };
const AMBER = "#ffc061";
const paperFields = [
  { k: "page_size", label: "Page size", type: "select", options: [["original", "Same as the original"], ["a3", "A3"], ["a4", "A4"], ["a5", "A5"], ["letter", "Letter"], ["legal", "Legal"], ["custom", "Custom size"]] },
  { pair: [{ k: "page_width_mm", label: "Width (mm)", type: "number" }, { k: "page_height_mm", label: "Height (mm)", type: "number" }], show: (o) => o.page_size === "custom" },
  { k: "orientation", label: "Direction", type: "select", options: [["auto", "Follow each page"], ["portrait", "Portrait"], ["landscape", "Landscape"]], show: (o) => o.page_size !== "original" },
  { k: "fit", label: "Fit on the page", type: "select", options: [["contain", "Show all of it"], ["cover", "Fill the page, crop edges"], ["stretch", "Stretch to fill"]], show: (o) => o.page_size !== "original" },
  { k: "margin_mm", label: "Margin (mm)", type: "number", min: 0 },
];
const range = { k: "target", type: "range", hint: "Leave a box empty for no limit.", show: (o) => !["docx", "txt"].includes(o.format) };
const target = { k: "target", label: "Largest file size", type: "size", hint: "Leave empty for best quality." };
const paperDefaults = { page_size: "a4", orientation: "auto", fit: "contain", margin_mm: 0 };

const TOOLS = {
  convert: {
    name: "Convert", many: true, defaults: { ...paperDefaults, format: "pdf", unit: "px", dpi: 300, resize: "fit" },
    fields: [
      { k: "format", type: "formats" },
      { k: "merge", label: "Several files", type: "select", options: [["", "Keep them separate"], ["yes", "Merge into one file"]], show: (o, fs) => fs.length > 1 && !isPicture(o.format) },
      { k: "name", label: "File name", type: "text", placeholder: "Automatic", show: (o, fs) => !apart(o, fs) },
      { k: "name", id: "zip", label: "Zip name", type: "text", placeholder: "converted", show: apart, hint: "To name each file, type under it. Empty ones become ___NAME___SIZE___." }, range,
      ...paperFields.map((f) => ({ ...f, show: (o) => o.format === "pdf" && (!f.show || f.show(o)) })),
      { k: "pages", label: "Pages", type: "text", placeholder: "All, or 1-3, 5", show: (o, fs) => isPicture(o.format) && fs.some(isPdf) },
      { pair: [{ k: "width", label: "Width", type: "number" }, { k: "height", label: "Height", type: "number" }], show: (o) => isPicture(o.format) },
      { pair: [{ k: "unit", label: "Measured in", type: "select", options: [["px", "Pixels"], ["mm", "Millimetres"], ["cm", "Centimetres"], ["in", "Inches"]] },
        { k: "dpi", label: "Dots per inch", type: "number" }], show: (o) => isPicture(o.format) },
      { k: "resize", label: "If the shape is different", type: "select", options: [["fit", "Keep all of it"], ["fill", "Crop to fill"], ["stretch", "Stretch"]], show: (o) => isPicture(o.format) && o.width && o.height },
    ],
    button: (o) => `Make ${FORMATS.find((f) => f[0] === o.format)[1]}`,
  },
  merge: { name: "Merge", many: true, hint: "Files are joined in the order shown. Pictures become pages.", defaults: paperDefaults, fields: paperFields.map((f) => ({ ...f, show: (o, fs) => fs.some((x) => !isPdf(x)) && (!f.show || f.show(o)) })), button: () => "Merge files" },
  compress: { name: "Make smaller", pdf: true, hint: "Shrinks the pictures inside. Text stays sharp.", defaults: { level: "medium" }, fields: [target, { k: "level", label: "How much to shrink", type: "select", options: [["low", "A little, best quality"], ["medium", "Balanced"], ["high", "A lot, lower quality"]], show: (o) => !o.target }], button: () => "Make smaller" },
  hr1: null,
  organise: { name: "Arrange pages", pdf: true, pages: true, hint: "Drag pages to reorder them. Turn or remove any page.", fields: [], button: () => "Save pages" },
  split: { name: "Split", pdf: true, defaults: { how: "each" }, fields: [{ k: "how", label: "Split into", type: "select", options: [["each", "One file per page"], ["groups", "Groups of pages"]] }, { k: "groups", label: "Page groups", type: "text", placeholder: "1-3; 4-6", hint: "Put ; between files.", show: (o) => o.how === "groups" }], button: () => "Split PDF" },
  resize: { name: "Change page size", pdf: true, defaults: paperDefaults, fields: paperFields, button: () => "Change page size" },
  number: { name: "Add page numbers", pdf: true, defaults: { style: "{n}", position: "bottom-center", start: 1, size: 10 }, fields: [{ k: "style", label: "Style", type: "select", options: [["{n}", "1"], ["{n} / {total}", "1 / 9"], ["Page {n}", "Page 1"], ["Page {n} of {total}", "Page 1 of 9"]] }, { k: "position", label: "Position", type: "select", options: [["bottom-left", "Bottom left"], ["bottom-center", "Bottom centre"], ["bottom-right", "Bottom right"], ["top-left", "Top left"], ["top-center", "Top centre"], ["top-right", "Top right"]] }, { pair: [{ k: "start", label: "First number", type: "number" }, { k: "size", label: "Text size", type: "number" }] }], button: () => "Add numbers" },
  watermark: { name: "Add watermark", pdf: true, defaults: { opacity: 20, angle: 45, colour: "#888888" }, fields: [{ k: "text", label: "Text", type: "text", placeholder: "Confidential" }, { pair: [{ k: "opacity", label: "Strength (%)", type: "number" }, { k: "angle", label: "Angle", type: "number" }] }, { k: "colour", label: "Colour", type: "color" }], button: () => "Add watermark" },
  hr2: null,
  protect: { name: "Add password", pdf: true, fields: [{ k: "password", label: "New password", type: "password", hint: "Keep it safe. A forgotten password can't be recovered." }], button: () => "Lock PDF" },
  unlock: { name: "Remove password", pdf: true, fields: [{ k: "password", label: "Current password", type: "password" }], button: () => "Unlock PDF" },
};
/** Several files that stay separate, so each has its own name. */
function apart(o, fs) { return fs.length > 1 && (isPicture(o.format) || !o.merge); }
function isPicture(f) { return !["pdf", "docx", "txt"].includes(f); }

const state = { tool: "convert", files: [], options: {}, order: [], results: [], busy: false, touched: false };
const opts = () => (state.options[state.tool] ??= { ...(TOOLS[state.tool].defaults || {}) });

function toolsView() {
  const list = h("div", { class: "toollist glass glow", role: "group", "aria-label": "Tools" }, Object.entries(TOOLS).map(([id, t]) => t
    ? h("button", { "data-tool": id, onclick: () => chooseTool(id) }, t.name) : h("hr")));
  const mat = h("section", { class: "mat", "aria-label": "Files" }), settings = h("section", { class: "settings glass glow", "aria-label": "Settings" });
  mat.addEventListener("dragover", (e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); mat.classList.add("over"); } });
  mat.addEventListener("dragleave", (e) => e.relatedTarget && mat.contains(e.relatedTarget) || mat.classList.remove("over"));
  mat.addEventListener("drop", (e) => { mat.classList.remove("over"); if (e.dataTransfer.files.length) { e.preventDefault(); addFiles([...e.dataTransfer.files]); } });
  $("#view").replaceChildren(h("div", { class: "bench" }, list, mat, settings));
  drawTools();
}
function chooseTool(id) { state.tool = id; state.results = []; loadOrder(); drawTools(); }
function drawTools() {
  if (!$(".bench")) return;
  document.querySelectorAll(".toollist button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.tool === state.tool));
  glide($(".toollist"), "[aria-pressed=true]");
  setLight(state.tool === "convert" ? GLASS[opts().format] : AMBER);
  drawMat(); drawSettings();
}

async function addFiles(files) {
  const single = !TOOLS[state.tool].many;
  if (single) { files = files.slice(0, 1); state.files = []; }
  state.results = [];
  const rows = files.map((f) => ({ name: f.name, mime: "", loading: 0, key: Math.random() }));
  state.files.push(...rows);
  drawTools();
  const queue = files.map((f, i) => [f, rows[i]]);
  const worker = async () => {
    for (let job; (job = queue.shift());) {
      const [file, row] = job;
      try { Object.assign(row, await upload(file, (p) => { row.loading = p; const b = document.getElementById("up" + row.key); if (b) b.style.transform = `scaleX(${p})`; }), { loading: undefined }); }
      catch (e) { state.files = state.files.filter((r) => r !== row); fail(e); }
      if (!state.touched && state.files.length && state.files.every((f) => f.id)) (state.options.convert ??= { ...TOOLS.convert.defaults }).format = state.files.every(isPdf) ? "jpg" : "pdf";
      loadOrder(); drawTools();
    }
  };
  await Promise.all([worker(), worker(), worker()]);
}
export function useFile(f) { state.files = [f]; state.results = []; state.touched = false; (state.options.convert ??= { ...TOOLS.convert.defaults }).format = isPdf(f) ? "jpg" : "pdf"; loadOrder(); location.hash = "#tools"; }
const choose = () => pickFiles(TOOLS[state.tool].pdf ? ".pdf,application/pdf" : ACCEPT, TOOLS[state.tool].many, addFiles);
function loadOrder() {
  const f = state.files[0];
  if (TOOLS[state.tool].pages && f?.pages && state.orderFor !== f.id) { state.orderFor = f.id; state.order = Array.from({ length: f.pages }, (_, i) => ({ page: i + 1, rotate: 0 })); }
}

function drawMat() { const mat = $(".mat"); flip(mat, () => fillMat(mat)); }
function fillMat(mat) {
  const tool = TOOLS[state.tool];
  if (!state.files.length) {
    mat.replaceChildren(h("div", { class: "empty" },
      h("div", { class: "drop lens", "data-lens": "" }, h("h2", {}, tool.pdf ? "Drop a PDF here" : "Drop pictures or PDFs here"), h("p", {}, `Up to ${site.max_mb} MB each.${site.temporary ? " Nothing is kept here, so download what you make." : ""}`), h("button", { class: "primary", onclick: choose }, tool.many ? "Choose files" : "Choose a PDF"))));
    return;
  }
  const paged = tool.pages && state.files[0]?.pages && isPdf(state.files[0]);
  const items = paged ? state.order : state.files;
  const list = h("ul", { class: "sheets" + (paged ? "" : " strip") }, items.map((it, i) => paged ? pageSheet(it, i) : fileSheet(it, i)));
  if (tool.many) list.append(h("li", { class: "addmore" }, h("button", { onclick: choose }, "Add more files")));
  else list.append(h("li", { class: "addmore" }, h("button", { onclick: choose }, "Use another PDF")));
  const a = document.activeElement, typing = mat.contains(a) && a.id.startsWith("name") && [a.id, a.selectionStart, a.selectionEnd];
  mat.replaceChildren(list);
  if (typing) { const b = document.getElementById(typing[0]); b?.focus(); b?.setSelectionRange(typing[1], typing[2]); }
}
/** The finished file's own name. It moves with the file when the order changes. */
function nameBox(f, li) {
  f.key ??= Math.random();
  const box = h("input", { id: "name" + f.key, class: "newname", type: "text", maxLength: 100, autocomplete: "off", value: f.rename || "", placeholder: `___${f.name.replace(/\.[^.]*$/, "").toUpperCase()}___SIZE___`, "aria-label": `New name for ${f.name}`,
    oninput: (e) => { f.rename = e.target.value; state.results = []; document.querySelectorAll(".result").forEach((r) => r.remove()); } });
  // A draggable parent stops the mouse from selecting text in some browsers
  box.addEventListener("focus", () => (li.draggable = false));
  box.addEventListener("blur", () => (li.draggable = state.files.length > 1));
  return box;
}
function sortable(li, i, items) {
  const move = (to) => { if (to < 0 || to >= items.length) return; const [x] = items.splice(i, 1); items.splice(to, 0, x); state.results = []; drawTools(); };
  li.draggable = items.length > 1;
  li.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", String(i)); e.dataTransfer.effectAllowed = "move"; li.classList.add("dragging"); });
  li.addEventListener("dragend", () => li.classList.remove("dragging"));
  li.addEventListener("dragover", (e) => { if (!e.dataTransfer.types.includes("Files")) { e.preventDefault(); li.classList.add("target"); } });
  li.addEventListener("dragleave", () => li.classList.remove("target"));
  li.addEventListener("drop", (e) => {
    if (e.dataTransfer.files.length) return;
    e.preventDefault(); li.classList.remove("target");
    const from = Number(e.dataTransfer.getData("text/plain"));
    if (Number.isInteger(from) && from !== i && items[from]) { const [x] = items.splice(from, 1); items.splice(i, 0, x); state.results = []; drawTools(); }
  });
  return items.length > 1 ? [h("button", { title: "Move earlier", "aria-label": `Move item ${i + 1} earlier`, disabled: i === 0, onclick: () => move(i - 1) }, "‹"), h("button", { title: "Move later", "aria-label": `Move item ${i + 1} later`, disabled: i === items.length - 1, onclick: () => move(i + 1) }, "›")] : [];
}
const scale = () => parseFloat(getComputedStyle($(".mat")).getPropertyValue("--mm")) || 0.9;

/** Sheet size in pixels, true to scale with the mat's millimetres. */
function sheetSize(o, w, ht, onPaper) {
  let mm = [w, ht];
  if (onPaper) {
    mm = o.page_size === "custom" ? [Number(o.page_width_mm) || 210, Number(o.page_height_mm) || 297] : PAPER[o.page_size];
    const wide = o.orientation === "auto" ? w > ht : o.orientation === "landscape";
    if (o.page_size !== "custom" || o.orientation !== "auto") mm = wide ? [Math.max(...mm), Math.min(...mm)] : [Math.min(...mm), Math.max(...mm)];
  } else { const k = 250 / Math.max(w, ht); mm = [w * k, ht * k]; }
  const k = scale() * Math.min(1, 440 / Math.max(...mm));
  return { w: mm[0] * k, h: mm[1] * k, k };
}
function fileSheet(f, i) {
  const o = opts(), paperTool = (state.tool === "convert" && o.format === "pdf") || state.tool === "resize" || (state.tool === "merge" && !isPdf(f));
  const sheet = h("div", { class: "sheet" }), li = h("li", { "data-key": f.key ??= Math.random() }, sheet);
  const lay = (w, ht) => {
    const s = sheetSize(o, w, ht, paperTool && o.page_size !== "original");
    const m = paperTool ? Math.min((Number(o.margin_mm) || 0) * s.k, Math.min(s.w, s.h) / 2 - 4) : 0;
    Object.assign(sheet.style, { width: s.w + "px", height: s.h + "px" });
    return m;
  };
  lay(f.w || 210, f.h || 297);
  if (f.id && canPreview(f)) {
    const inner = h("div", { class: "inner" });
    // The same picture is kept between redraws, so nothing blinks
    const img = f.img ??= mend(h("img", { alt: "", src: preview(f.id, 1, 500) }), f.id);
    const settle = () => {
      f.w = img.naturalWidth; f.h = img.naturalHeight;
      const m = lay(f.w, f.h);
      inner.style.inset = m + "px";
      img.style.objectFit = paperTool && o.page_size !== "original" ? { contain: "contain", cover: "cover", stretch: "fill" }[o.fit] : "contain";
    };
    img.onload = settle; if (img.complete && img.naturalWidth) settle();
    inner.append(img); sheet.append(inner);
  }
  if (f.loading !== undefined) sheet.append(h("div", { class: "busy", id: "up" + f.key, style: { transform: `scaleX(${f.loading})` } }));
  const moves = TOOLS[state.tool].many ? sortable(li, i, state.files) : [];
  li.append(h("div", { class: "caption", title: f.name }, f.name), h("div", { class: "caption" }, f.id ? sizeText(f.size) + (isPdf(f) ? (f.pages ? `, ${f.pages} page${f.pages > 1 ? "s" : ""}` : ", locked") : "") : "Adding"),
    state.tool === "convert" && apart(o, state.files) && nameBox(f, li),
    h("div", { class: "sheet-tools" }, moves, h("button", { "aria-label": `Remove ${f.name}`, onclick: () => { state.files.splice(i, 1); state.results = []; drawTools(); } }, "Remove")));
  return li;
}
function pageSheet(p, i) {
  const f = state.files[0], sheet = h("div", { class: "sheet" }), li = h("li", { "data-key": `${f.id}-${p.key ??= Math.random()}` }, sheet), k = scale() * 190;
  const img = p.img ??= mend(h("img", { alt: `Page ${p.page}`, src: preview(f.id, p.page, 300), loading: "lazy" }), f.id);
  Object.assign(sheet.style, { width: k * 0.75 + "px", height: k + "px" });
  const turn = () => {
    const r = img.naturalWidth / img.naturalHeight || 0.7, side = p.rotate % 180 !== 0, w = r >= 1 ? k : k * r, ht = r >= 1 ? k / r : k;
    Object.assign(sheet.style, { width: (side ? ht : w) + "px", height: (side ? w : ht) + "px" });
    Object.assign(img.style, { width: w + "px", height: ht + "px", position: "absolute", left: "50%", top: "50%", transform: `translate(-50%,-50%) rotate(${p.rotate}deg)` });
  };
  img.onload = turn; if (img.complete && img.naturalWidth) turn();
  sheet.append(img);
  li.append(h("div", { class: "caption" }, `Page ${p.page}`), h("div", { class: "sheet-tools" }, sortable(li, i, state.order),
    h("button", { title: "Turn right", "aria-label": `Turn page ${p.page}`, onclick: () => { p.rotate += 90; turn(); state.results = []; drawSettings(); } }, "⟳"),
    h("button", { "aria-label": `Remove page ${p.page}`, disabled: state.order.length < 2, onclick: () => { state.order.splice(i, 1); state.results = []; drawTools(); } }, "Remove")));
  return li;
}

// ---------- settings ----------
function drawSettings() {
  const box = $(".settings"), tool = TOOLS[state.tool], o = opts();
  const ready = state.files.length && state.files.every((f) => f.id) && !state.busy;
  const change = (k, v, redraw) => { o[k] = v; state.results = []; if (redraw) drawTools(); else { drawMat(); $(".result")?.remove(); } };
  // Fields that depend on others are hidden, not redrawn: a redraw while typing loses the cursor and the next click
  const depends = [], sync = () => depends.forEach(([el, f]) => { el.hidden = !f.show(o, state.files.filter((x) => x.id)); });
  const field = (f) => { const el = build(f); if (f.show) depends.push([el, f]); return el; };
  const build = (f) => {
    if (f.pair) return h("div", { class: "pair" }, f.pair.map(field));
    const id = "f-" + (f.id || f.k), val = o[f.k] ?? "";
    if (f.type === "formats") {
      const pdfs = state.files.length && state.files.every((x) => !x.id || isPdf(x));
      return h("div", { class: "field" }, h("span", { class: "label" }, "Turn into"), h("div", { class: "formats", role: "group", "aria-label": "Turn into" },
        FORMATS.filter(([v]) => !["docx", "txt"].includes(v) || pdfs).map(([v, n]) => h("button", { id: "to-" + v, "aria-pressed": String(o.format === v), style: { "--c": GLASS[v] }, onclick: () => { state.touched = true; change("format", v, true); pop($("#to-" + v)); } }, n))));
    }
    if (f.type === "check") return h("label", { class: "check" }, h("input", { type: "checkbox", checked: !!val, onchange: (e) => change(f.k, e.target.checked) }), f.label);
    const sizeBox = (k, bid) => h("input", { id: bid, type: "number", min: 0, step: "any", inputMode: "decimal", value: o[k] ?? "", oninput: (e) => { o[k] = e.target.value; state.results = []; $(".result")?.remove(); sync(); } });
    const unit = () => h("select", { "aria-label": "Size unit", onchange: (e) => change(f.k + "_unit", e.target.value) }, ["KB", "MB"].map((u) => h("option", { selected: (o[f.k + "_unit"] || "KB") === u }, u)));
    if (f.type === "range") return h("div", { class: "field" }, h("div", { class: "range" },
      h("div", {}, h("label", { for: "f-min" }, "Min size"), sizeBox("min", "f-min")), h("div", {}, h("label", { for: id }, "Max size"), sizeBox(f.k, id)), unit()), h("p", { class: "hint" }, f.hint));
    let input;
    if (f.type === "select") input = h("select", { id, onchange: (e) => change(f.k, e.target.value, true) }, f.options.map(([v, n]) => h("option", { value: v, selected: v === val }, n)));
    else if (f.type === "size") input = h("div", { class: "with-unit" }, sizeBox(f.k, id), unit());
    else input = h("input", { id, type: f.type, value: val, min: f.min, step: f.type === "number" ? "any" : null, inputMode: f.type === "number" ? "decimal" : null, placeholder: f.placeholder || "", autocomplete: f.type === "password" ? "new-password" : "off", maxLength: f.k === "name" ? 100 : null, oninput: (e) => { change(f.k, e.target.value); sync(); } });
    return h("div", { class: "field" }, h("label", { for: id }, f.label), input, f.hint && h("p", { class: "hint" }, f.hint));
  };
  const focused = document.activeElement?.id;
  box.replaceChildren(h("h2", {}, tool.name), ...[tool.hint && h("p", {}, tool.hint), ...tool.fields.map(field),
    h("button", { class: "primary" + (state.busy ? " working" : ""), id: "run", disabled: !ready, onclick: runTool }, state.busy ? "Working" : tool.button(o)),
    ...state.results.map(resultCard)].filter(Boolean));
  sync();
  if (focused) document.getElementById(focused)?.focus();
}
function payload() {
  const o = { ...opts() };
  const times = o.target_unit === "MB" ? 1024 : 1;
  if (o.target) o.target_kb = Number(o.target) * times;
  if (o.min) o.min_kb = Number(o.min) * times;
  if (state.tool === "convert" && isPicture(o.format)) {
    const per = { px: 0, mm: 1 / 25.4, cm: 1 / 2.54, in: 1 }[o.unit];
    for (const k of ["width", "height"]) if (o[k] && per) o[k] = Math.max(1, Math.round(Number(o[k]) * per * (Number(o.dpi) || 300)));
  }
  if (state.tool === "convert") { o.merge = !apart(o, state.files); o.names = state.files.map((f) => f.rename || ""); }
  if (state.tool === "split" && o.how === "each") o.groups = "each";
  if (state.tool === "organise") o.order = state.order.map(({ page, rotate }) => ({ page, rotate: rotate % 360 }));
  if (state.tool === "resize" || state.tool === "convert" || state.tool === "merge") if (o.page_size !== "custom") { delete o.page_width_mm; delete o.page_height_mm; }
  return o;
}
async function runTool() {
  state.busy = true; state.results = []; drawSettings();
  try {
    const r = await api("run/" + state.tool, { method: "POST", json: { files: state.files.map((f) => f.id), options: payload() } });
    state.results = r.files;
    r.files.forEach((f) => hold(f));
  } catch (e) { fail(e); }
  state.busy = false;
  if ($(".settings")) { drawSettings(); $(".result")?.scrollIntoView({ block: "nearest" }); }
}
function starButton(f, after) {
  if (site.temporary) return null; // favourites need a disk that lasts
  const b = h("button", { class: "star", "aria-pressed": String(f.favourite), title: "Favourite", "aria-label": `Favourite ${f.name}` }, f.favourite ? "★" : "☆");
  b.addEventListener("click", async () => {
    try { Object.assign(f, await api("files/" + f.id, { method: "PATCH", json: { favourite: !f.favourite } })); toast(f.favourite ? "Added to favourites" : "Removed from favourites"); after ? after() : b.replaceWith(starButton(f)); } catch (e) { fail(e); }
  });
  return b;
}
function resultCard(f) {
  const before = state.files.reduce((n, x) => n + (x.size || 0), 0);
  const size = h("b", {}, sizeText(f.size)), fresh = !f.shown;
  if (fresh) { f.shown = true; count(size, before, f.size, sizeText); }
  return h("div", { class: "result" + (fresh ? " fresh" : "") }, h("strong", {}, f.name), h("span", { class: "sizes" }, size, ` was ${sizeText(before)}`), f.note && h("p", { class: "note" }, f.note),
    downloadLink(f),
    h("div", { class: "row" }, starButton(f), isPdf(f) && f.pages && h("button", { onclick: () => editFile(f) }, "Edit"), (isPdf(f) || f.mime.startsWith("image/")) && h("button", { onclick: () => { useFile(f); toolsView(); } }, "Use in another tool")));
}

// ---------- my files ----------
async function filesView() {
  const box = h("div", { class: "files" }, h("p", {}, "Loading your files"));
  $("#view").replaceChildren(box);
  let files;
  try { files = (await api("files")).files; } catch (e) { box.replaceChildren(h("p", { class: "error" }, e.message)); return; }
  if (site.temporary) { // what this page made, even if this copy of the server never saw it
    const seen = new Set(files.map((f) => f.id));
    files = [...files, ...results().filter((f) => !seen.has(f.id))].sort((a, b) => b.created - a.created);
  }
  const fav = files.filter((f) => f.favourite), recent = files.filter((f) => !f.favourite);
  const group = (title, info, list, empty) => h("section", {}, h("div", { class: "head" }, h("h2", {}, title), h("p", {}, info)), list.length ? h("ul", {}, list.map(fileCard)) : h("div", { class: "blank" }, h("p", {}, empty)));
  if (site.temporary) { box.replaceChildren(group("Files from this visit", "Download what you need. They disappear when you close this page.", files, "Files you make will appear here.")); return; }
  box.replaceChildren(group("Favourites", "Kept until you delete them", fav, "Star a finished file to keep it here."), group("Last 10 files", `${recent.length} of 10. The 11th removes the oldest.`, recent, "Files you make will appear here."));
}
function fileCard(f) {
  const name = h("div", { class: "name" }, f.name);
  const rename = () => {
    const input = h("input", { value: f.name, "aria-label": "File name" });
    const done = async (ok) => { input.onblur = null; if (ok && input.value.trim() && input.value !== f.name) try { Object.assign(f, await api("files/" + f.id, { method: "PATCH", json: { name: input.value } })); } catch (e) { fail(e); } name.textContent = f.name; };
    input.onblur = () => done(true);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") done(true); if (e.key === "Escape") done(false); });
    name.replaceChildren(input); input.focus(); input.setSelectionRange(0, Math.max(0, f.name.lastIndexOf(".")));
  };
  const del = h("button", { class: "danger" }, "Delete");
  del.addEventListener("click", async () => {
    if (!del.dataset.sure) { del.dataset.sure = 1; del.textContent = "Delete for good?"; setTimeout(() => { delete del.dataset.sure; del.textContent = "Delete"; }, 4000); return; }
    try { await api("files/" + f.id, { method: "DELETE" }); letGo(f.id); toast("Deleted"); filesView(); } catch (e) { fail(e); }
  });
  const usable = isPdf(f) || f.mime.startsWith("image/");
  return h("li", { class: "glass glow lean" }, h("div", { class: "face" }, canPreview(f) ? mend(h("img", { alt: "", src: preview(f.id, 1, 500), loading: "lazy" }), f.id) : h("span", { class: "kind" }, f.name.split(".").pop().toUpperCase()), starButton(f, filesView)),
    name, h("div", { class: "meta" }, `${sizeText(f.size)}, ${new Date(f.created * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`),
    downloadLink(f),
    h("div", { class: "row" }, isPdf(f) && f.pages && h("button", { onclick: () => editFile(f) }, "Edit"), usable && h("button", { onclick: () => useFile(f) }, "Use"), h("button", { onclick: rename }, "Rename"), del));
}

// ---------- editor entry ----------
async function editFile(f) {
  try { const s = await api("edit", { method: "POST", json: { file: f.id } }); holdEdit(s); location.hash = "#edit/" + s.id; } catch (e) { fail(e); }
}
async function editStart() {
  const add = async (files) => { button.disabled = true; button.textContent = "Opening"; try { await editFile(await upload(files[0])); } catch (e) { fail(e); } button.disabled = false; button.textContent = "Choose a PDF"; };
  const button = h("button", { class: "primary", onclick: () => pickFiles(".pdf,application/pdf", false, add) }, "Choose a PDF");
  const mat = h("section", { class: "mat", style: { flex: 1 } }, h("div", { class: "empty" },
    h("div", { class: "drop lens", "data-lens": "" }, h("h2", {}, "Drop a PDF to edit"), h("p", {}, "Change text in its own font, or add pictures."), button)));
  mat.addEventListener("dragover", (e) => { e.preventDefault(); mat.classList.add("over"); });
  mat.addEventListener("dragleave", () => mat.classList.remove("over"));
  mat.addEventListener("drop", (e) => { e.preventDefault(); mat.classList.remove("over"); if (e.dataTransfer.files.length) add([...e.dataTransfer.files]); });
  $("#view").replaceChildren(mat);
}

// ---------- routing ----------
let close = null;
function route() {
  close?.(); close = null;
  const [name, id] = (location.hash.slice(1) || "tools").split("/");
  document.querySelectorAll(".top nav a").forEach((a) => a.hash === "#" + name ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  glide($(".top nav"), "[aria-current]");
  if (name !== "tools") setLight(name === "files" ? "#4fe3d0" : name === "log" ? "#62c4ff" : AMBER, name === "edit" && id ? 0.45 : name === "log" ? 0.6 : 0.85);
  if (name === "files") filesView();
  else if (name === "log") close = logView($("#view"));
  else if (name === "edit" && id) close = openEditor($("#view"), id);
  else if (name === "edit") editStart();
  else toolsView();
}
$("#logout").addEventListener("click", async () => { try { await api("logout", { method: "POST" }); } catch {} location.href = "/login"; });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => e.preventDefault());
window.addEventListener("hashchange", () => swap(route));
let sizing;
window.addEventListener("resize", () => { clearTimeout(sizing); sizing = setTimeout(() => { glide($(".top nav"), "[aria-current]"); if ($(".toollist")) glide($(".toollist"), "[aria-pressed=true]"); }, 80); });
document.fonts.ready.then(() => window.dispatchEvent(new Event("resize")));
api("about").then((a) => Object.assign(site, a), fail).then(route);
