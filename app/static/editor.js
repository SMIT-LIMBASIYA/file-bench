import { api, downloadLink, fail, h, pickFiles, toast, tooBig } from "./app.js";
import { hold, holdEdit, lastVersion, mend, site } from "./keep.js";

const MODES = [["line", "Edit a line"], ["para", "Edit a paragraph"], ["addtext", "Add text"], ["erase", "Erase"]];

export function openEditor(root, sid) {
  let session, page, number = 1, mode = "line", zoom = 0, busy = false, active = null, gone = false, drawing = 0;
  const loaded = new Map();
  const stage = h("div", { class: "stage mat" }), thumbs = h("div", { class: "thumbs glass glow", "aria-label": "Pages" }), props = h("div", { class: "props glass glow" }), bar = h("div", { class: "bar glass glow" });
  root.replaceChildren(h("div", { class: "editor" }, bar, h("div", { class: "desk" }, thumbs, stage, props)));
  const base = `edit/${sid}`;
  const imageUrl = (n, w) => `/api/${base}/page/${n}/image?v=${session.version}&width=${w}`;

  // ---------- drawing the page ----------
  const fit = () => Math.max(0.3, Math.min(2.5, (stage.clientWidth - 72) / page.width));
  const px = () => zoom || fit();
  let paper, picture;

  async function start() {
    const v = lastVersion(sid);
    try { session = await api(base + (v ? `?v=${v}` : "")); holdEdit(session); } catch (e) { fail(e); location.hash = "#edit"; return; }
    if (gone) return;
    drawThumbs(); await show(1);
  }
  async function show(n) {
    const turn = ++drawing;
    number = n;
    try {
      const data = await api(`${base}/page/${n}?v=${session.version}`);
      if (gone || turn !== drawing) return;
      page = data;
      const img = new Image();
      img.alt = `Page ${n}`; img.draggable = false;
      img.src = imageUrl(n, Math.min(3000, Math.round(page.width * px() * Math.min(2, window.devicePixelRatio || 1))));
      for (let go = 0; ; go++) { // on the temporary site the picture may need the PDF handed back first
        try { await img.decode(); break; } catch (e) {
          if (!site.temporary || go > 4) throw e;
          await api(`${base}?v=${session.version}`);
          img.src = `${img.src.split("&again")[0]}&again=${go}`;
        }
      }
      if (gone || turn !== drawing) return;
      picture = img;
    } catch (e) { if (!gone) fail(e); return; }
    active = null; drawPage(); drawBar(); drawProps();
    thumbs.querySelectorAll("button").forEach((b, i) => b.setAttribute("aria-pressed", String(i + 1 === n)));
  }
  function place(el, b) { const k = px(); Object.assign(el.style, { left: b[0] * k + "px", top: b[1] * k + "px", width: (b[2] - b[0]) * k + "px", height: (b[3] - b[1]) * k + "px" }); return el; }
  function drawPage() {
    const k = px(), keep = [stage.scrollLeft, stage.scrollTop];
    paper = h("div", { class: "page", "data-mode": mode, style: { width: page.width * k + "px", height: page.height * k + "px" } }, picture);
    for (const im of page.images) if (!im.full_page) paper.append(place(h("button", { class: "hit image", "aria-label": "Picture", onclick: () => selectImage(im) }), im.bbox));
    const paras = mode === "para" ? page.paragraphs : [];
    const inPara = new Set(paras.map((p) => p.id));
    for (const p of [...paras, ...page.pieces.filter((p) => !inPara.has(p.para))]) paper.append(place(h("button", { class: "hit", "aria-label": `Edit: ${p.text.slice(0, 80)}`, onclick: () => type(p) }), p.bbox));
    paper.addEventListener("pointerdown", pointer);
    stage.replaceChildren(paper);
    [stage.scrollLeft, stage.scrollTop] = keep;
  }
  function drawThumbs() {
    thumbs.replaceChildren(...Array.from({ length: session.pages }, (_, i) => h("button", { "aria-label": `Page ${i + 1}`, "aria-pressed": String(i + 1 === number), onclick: async () => { if (await commit()) show(i + 1); } }, mend(h("img", { alt: "", loading: "lazy", src: imageUrl(i + 1, 160) }), base), String(i + 1))));
  }
  function drawBar() {
    const step = (z) => { zoom = Math.max(0.3, Math.min(4, z)); commit().then((ok) => ok && show(number)); };
    bar.replaceChildren(
      ...MODES.map(([id, name]) => h("button", { "aria-pressed": String(mode === id), onclick: async () => { if (await commit()) { mode = id; active = null; drawPage(); drawBar(); drawProps(); } } }, name)),
      h("button", { onclick: async () => { if (await commit()) pickFiles("image/*,.heic,.heif,.avif,.svg", false, newPicture); } }, "Add picture"),
      h("span", { class: "gap" }),
      h("button", { disabled: !session.can_undo || busy, onclick: () => move("undo") }, "Undo"), h("button", { disabled: !session.can_redo || busy, onclick: () => move("redo") }, "Redo"),
      h("button", { "aria-label": "Zoom out", onclick: () => step(px() / 1.25) }, "−"), h("button", { class: "zoom", title: "Fit to width", onclick: () => { zoom = 0; commit().then((ok) => ok && show(number)); } }, `${Math.round(px() * 100)}%`), h("button", { "aria-label": "Zoom in", onclick: () => step(px() * 1.25) }, "+"),
      h("button", { class: "primary", disabled: busy, onclick: save }, "Save PDF"));
  }

  // ---------- talking to the server ----------
  async function send(op, file) {
    if (busy) return false;
    if (file && tooBig(file)) { fail(new Error(tooBig(file))); return false; }
    busy = true; paper.classList.add("working");
    const form = new FormData();
    form.append("change", JSON.stringify({ page: number, ...op })); form.append("version", session.version);
    if (file) form.append("picture", file);
    let notes = [], ok = true;
    try { const r = await api(`${base}/apply`, { method: "POST", form }); notes = r.notes; session = r; holdEdit(r); } catch (e) { fail(e); ok = false; }
    busy = false;
    if (gone) return ok;
    paper.classList.remove("working");
    if (ok) { active = null; await show(number); refreshThumb(); if (notes.length) props.prepend(...notes.map((n) => h("p", { class: "note" }, n))); }
    return ok;
  }
  const refreshThumb = () => { const img = thumbs.children[number - 1]?.querySelector("img"); if (img) img.src = imageUrl(number, 160); };
  async function move(way) {
    if (busy) return;
    cancel(); busy = true;
    try { session = await api(`${base}/${way}?v=${session.version}`, { method: "POST" }); holdEdit(session); } catch (e) { fail(e); }
    busy = false; drawThumbs(); await show(number);
  }
  async function save() {
    if (!(await commit()) || busy) return;
    busy = true; drawBar();
    try {
      const f = await api(`${base}/save?v=${session.version}`, { method: "POST" });
      hold(f);
      props.prepend(h("div", { class: "result" }, h("strong", {}, f.name), h("span", {}, "Saved in My files"), downloadLink(f)));
      props.scrollTop = 0; toast("Saved");
    } catch (e) { fail(e); }
    busy = false; drawBar();
  }

  // ---------- typing ----------
  async function useFont({ font: name, bold, italic }) {
    if (!name) return null;
    const key = `${number}|${name}`;
    if (!loaded.has(key)) {
      const family = "pdf" + loaded.size;
      loaded.set(key, new FontFace(family, `url("/api/${base}/page/${number}/font?name=${encodeURIComponent(name)}")`, { weight: bold ? "100 900" : "400", style: italic ? "italic" : "normal" }).load().then((f) => { document.fonts.add(f); return { family, face: f }; }, () => null));
    }
    return (await loaded.get(key))?.family;
  }
  function backdrop(b) {
    try {
      const c = document.createElement("canvas"), kx = picture.naturalWidth / page.width; c.width = c.height = 1;
      const g = c.getContext("2d");
      g.drawImage(picture, Math.max(0, (b[0] - 2) * kx), Math.max(0, (b[1] + 1) * kx), 1, 1, 0, 0, 1, 1);
      return `rgb(${[...g.getImageData(0, 0, 1, 1).data].slice(0, 3)})`;
    } catch { return "#fff"; }
  }
  const styleOf = (item) => item.id.startsWith("p") ? page.pieces.find((q) => q.para === item.id) : item;

  async function type(item, at) {
    if (!(await commit())) return;
    if (at == null) item = [...page.pieces, ...page.paragraphs].find((p) => p.id === item.id && p.text === item.text) || item;
    const s = at ? item : styleOf(item), para = !at && item.id.startsWith("p"), k = px();
    const area = h("textarea", { class: "typing" + (para ? "" : " line"), value: at ? "" : item.text, spellcheck: true, "aria-label": "Text", rows: 1 });
    active = { kind: at ? "new" : "text", item, area, at, set: {}, style: { size: s.size, color: s.color, bold: s.bold, italic: s.italic } };
    const b = at ? [at[0], at[1], at[0] + 60, at[1] + s.size * 1.2] : item.bbox;
    const lead = para ? item.leading : s.size * 1.2;
    const size = () => {
      const z = active.style.size, grow = z / s.size;
      Object.assign(area.style, { fontSize: z * k + "px", lineHeight: lead * grow * k + "px", color: active.style.color, fontWeight: active.style.bold ? 700 : 400, fontStyle: active.style.italic ? "italic" : "normal" });
      if (para) { area.style.width = (b[2] - b[0]) * k + 4 + "px"; } else { area.style.width = "20px"; area.style.width = Math.max(40, area.scrollWidth + s.size * k) + "px"; }
      area.style.height = "0"; area.style.height = area.scrollHeight + "px";
    };
    active.size = size;
    const sideways = !at && s.angle;
    Object.assign(area.style, { left: b[0] * k + "px", top: (sideways ? b[1] * k : (b[1] - (lead - s.size * 1.1) / 2) * k) + "px", background: backdrop(b), fontFamily: s.look, textAlign: para ? item.align : "left" });
    paper.append(area); size();
    area.addEventListener("input", size);
    area.addEventListener("keydown", (e) => {
      if (e.key === "Escape") { e.preventDefault(); cancel(); }
      if (e.key === "Enter" && (e.ctrlKey || e.metaKey || !(para || at))) { e.preventDefault(); commit(); }
      e.stopPropagation();
    });
    area.focus(); if (!at) area.select();
    drawProps();
    const family = await useFont(s);
    if (family && active?.area === area) { area.style.fontFamily = `${family}, ${s.look}`; size(); }
  }
  function cancel() { active?.area?.remove(); active?.box?.remove(); active = null; if (page) drawProps(); }

  /** Apply whatever is open. False means it failed and is still open. */
  async function commit() {
    if (!active || busy) return !busy;
    const a = active;
    if (a.kind === "text") {
      if (a.area.value === a.item.text && !Object.keys(a.set).length) { cancel(); return true; }
      return send({ type: "text", id: a.item.id, text: a.area.value, ...a.set });
    }
    if (a.kind === "new") {
      if (!a.area.value.trim()) { cancel(); return true; }
      return send({ type: "add_text", x: a.at[0], y: a.at[1] + a.style.size, text: a.area.value, like: a.item.id, ...a.set });
    }
    if (a.kind === "image" && !a.moved) { cancel(); return true; }
    if (a.kind === "image") return send({ type: "change_image", id: a.item.id, rect: a.rect });
    return send({ type: "add_image", rect: a.rect, blend: a.blend, stretch: true }, a.file);
  }

  // ---------- pictures ----------
  function boxed(rect, img) {
    const box = h("div", { class: "box", tabIndex: 0, "aria-label": "Picture position. Drag to move, drag the corner to resize." }, img, h("i"));
    place(box, rect); paper.append(box);
    box.addEventListener("pointerdown", (e) => {
      e.stopPropagation(); e.preventDefault(); box.setPointerCapture(e.pointerId);
      const grow = e.target.tagName === "I", from = [e.clientX, e.clientY], r0 = [...active.rect], k = px(), ratio = (r0[3] - r0[1]) / (r0[2] - r0[0]);
      const go = (m) => {
        const dx = (m.clientX - from[0]) / k, dy = (m.clientY - from[1]) / k;
        if (grow) { const w = Math.max(6, r0[2] - r0[0] + (m.shiftKey ? dx : Math.max(dx, dy / ratio))); active.rect = [r0[0], r0[1], r0[0] + w, m.shiftKey ? Math.max(r0[1] + 6, r0[3] + dy) : r0[1] + w * ratio]; }
        else active.rect = [r0[0] + dx, r0[1] + dy, r0[2] + dx, r0[3] + dy];
        active.moved = true; place(box, active.rect);
      };
      box.addEventListener("pointermove", go);
      box.addEventListener("pointerup", () => { box.removeEventListener("pointermove", go); drawProps(); }, { once: true });
    });
    box.addEventListener("keydown", (e) => {
      const d = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      if (d) { e.preventDefault(); const n = e.shiftKey ? 10 : 1; active.rect = active.rect.map((v, i) => v + d[i % 2] * n); active.moved = true; place(box, active.rect); drawProps(); }
      if (e.key === "Enter") commit();
    });
    return box;
  }
  async function selectImage(im) {
    if (!(await commit())) return;
    active = { kind: "image", item: im, rect: [...im.bbox] };
    active.box = boxed(im.bbox, null); active.box.focus(); drawProps();
  }
  async function newPicture([file]) {
    const url = URL.createObjectURL(file), img = h("img", { alt: "", src: url });
    let ratio = 0.7;
    try { await img.decode(); ratio = img.naturalHeight / img.naturalWidth; } catch { img.hidden = true; }
    const w = Math.min(page.width * 0.35, (page.height * 0.35) / ratio), k = px();
    const x = Math.max(10, Math.min(page.width - w - 10, (stage.scrollLeft + stage.clientWidth / 2) / k - w / 2)), y = Math.max(10, Math.min(page.height - w * ratio - 10, (stage.scrollTop + stage.clientHeight / 3) / k));
    active = { kind: "picture", file, blend: true, rect: [x, y, x + w, y + w * ratio], img };
    img.className = "blend"; active.box = boxed(active.rect, img); active.box.focus(); drawProps();
  }

  // ---------- pointer on the page ----------
  async function pointer(e) {
    if (e.target.closest(".typing,.box")) return;
    const r = paper.getBoundingClientRect(), at = (m) => [(m.clientX - r.left) / px(), (m.clientY - r.top) / px()];
    if (mode !== "erase" && mode !== "addtext") { if (active && !e.target.closest(".hit")) { e.preventDefault(); commit(); } return; }
    e.preventDefault();
    const p0 = at(e);
    if (mode === "addtext") {
      if (active) { commit(); return; }
      const joined = /[\u0600-\u06ff\u0900-\u0dff\u0e00-\u0e7f]/, level = page.pieces.filter((p) => !p.angle), plain = level.filter((p) => !joined.test(p.text)), flat = plain.length ? plain : level;
      const far = (p) => Math.hypot(Math.max(p.bbox[0] - p0[0], 0, p0[0] - p.bbox[2]), 2 * Math.max(p.bbox[1] - p0[1], 0, p0[1] - p.bbox[3]));
      const like = flat.sort((a, b) => far(a) - far(b))[0] || { id: "", size: 12, color: "#000000", look: "sans-serif", font: "" };
      type(like, [p0[0], p0[1] - like.size * 0.6]); return;
    }
    if (busy) return;
    const mark = h("div", { class: "marquee" }); paper.append(mark); paper.setPointerCapture(e.pointerId);
    let rect = [...p0, ...p0];
    const go = (m) => { const p = at(m); rect = [Math.min(p0[0], p[0]), Math.min(p0[1], p[1]), Math.max(p0[0], p[0]), Math.max(p0[1], p[1])]; place(mark, rect); };
    paper.addEventListener("pointermove", go);
    paper.addEventListener("pointerup", async () => { paper.removeEventListener("pointermove", go); if (rect[2] - rect[0] > 3 && rect[3] - rect[1] > 3) await send({ type: "erase", rect }); mark.remove(); }, { once: true });
  }

  // ---------- side panel ----------
  function drawProps() {
    const a = active, field = (label, el) => h("div", { class: "field" }, h("label", {}, label, el));
    const act = (name, primary) => h("button", { class: primary ? "primary" : "", onclick: () => commit() }, name);
    const stop = h("button", { onclick: cancel }, "Cancel");
    let kids;
    if (a?.kind === "text" || a?.kind === "new") {
      const s = a.kind === "new" ? a.item : styleOf(a.item), set = (k, v) => { a.set[k] = v; a.style[k] = v; a.size(); };
      const toggle = (k, name) => { const b = h("button", { "aria-pressed": String(!!a.style[k]), onclick: () => { set(k, !a.style[k]); b.setAttribute("aria-pressed", String(a.style[k])); a.area.focus(); } }, name); return b; };
      kids = [h("h2", {}, a.kind === "new" ? "New text" : a.item.id.startsWith("p") ? "Paragraph" : "Line"),
        h("p", {}, s.font_name ? `Font: ${s.font_name.replace(/([a-z])([A-Z])/g, "$1 $2")}` : "Font: Helvetica"),
        h("div", { class: "pair" }, field("Size", h("input", { type: "number", min: 1, step: "any", value: a.style.size, onchange: (e) => Number(e.target.value) > 0 && set("size", Number(e.target.value)) })), field("Colour", h("input", { type: "color", value: a.style.color, oninput: (e) => set("color", e.target.value) }))),
        h("div", { class: "row" }, toggle("bold", "Bold"), toggle("italic", "Italic")),
        a.kind === "text" && field("Line up", h("select", { onchange: (e) => { if (e.target.value) a.set.align = e.target.value; else delete a.set.align; } }, [["", "As it is now"], ["left", "Left"], ["center", "Centre"], ["right", "Right"], ...(a.item.id.startsWith("p") ? [["justify", "Both edges"]] : [])].map(([v, n]) => h("option", { value: v }, n)))),
        act(a.kind === "new" ? "Add text" : "Apply", true),
        h("div", { class: "row" }, stop, a.kind === "text" && h("button", { class: "danger", onclick: () => send({ type: "text", id: a.item.id, text: "" }) }, "Delete text")),
        h("p", { class: "hint" }, a.kind === "text" && !a.item.id.startsWith("p") ? "Enter applies. Esc cancels." : "Ctrl+Enter applies. Esc cancels.")];
    } else if (a?.kind === "image") {
      const blend = h("input", { type: "checkbox", checked: true });
      kids = [h("h2", {}, "Picture"), h("p", {}, "Drag to move it. Drag the corner to resize it."), a.moved && act("Apply position", true),
        h("button", { onclick: () => pickFiles("image/*,.heic,.heif,.avif,.svg", false, ([f]) => send({ type: "change_image", id: a.item.id, rect: a.rect, blend: blend.checked }, f)) }, "Replace picture"),
        h("label", { class: "check" }, blend, "Match the page background when replacing"),
        h("div", { class: "row" }, stop, h("button", { class: "danger", onclick: () => send({ type: "delete_image", id: a.item.id }) }, "Delete picture"))];
    } else if (a?.kind === "picture") {
      kids = [h("h2", {}, "New picture"), h("p", {}, "Drag it into place. Drag the corner to resize it."),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: a.blend, onchange: (e) => { a.blend = e.target.checked; a.img.classList.toggle("blend", a.blend); } }), "Match the page background"),
        h("p", { class: "hint" }, "Removes the plain colour around the picture, so the page shows through."), act("Place picture", true), h("div", { class: "row" }, stop)];
    } else {
      const help = { line: "Click any line to change it. It keeps the same font, size and colour.", para: "Click a paragraph to rewrite it. The lines wrap again inside the same width.", addtext: "Click where the text should start. It copies the style of the nearest text.", erase: "Drag over anything to remove it. The gap is filled to match the page." }[mode];
      kids = [h("h2", {}, session.name), h("p", {}, help), page.scan && h("p", { class: "note" }, "This page is a scan, so its letters are part of a picture. Use Erase, then Add text."), h("p", { class: "hint" }, "Ctrl+Z undoes any change.")];
    }
    props.replaceChildren(...kids.filter(Boolean));
  }

  function keys(e) {
    if (e.target.closest("input,textarea,select")) return;
    if (e.key === "Escape" && active) cancel();
    if (!(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k === "z" && !e.shiftKey && session?.can_undo) { e.preventDefault(); move("undo"); }
    if ((k === "y" || (k === "z" && e.shiftKey)) && session?.can_redo) { e.preventDefault(); move("redo"); }
    if (k === "s") { e.preventDefault(); save(); }
  }
  document.addEventListener("keydown", keys);
  start();
  return () => { gone = true; document.removeEventListener("keydown", keys); };
}
