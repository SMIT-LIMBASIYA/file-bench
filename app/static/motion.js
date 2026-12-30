/* Small movements that answer what the person does. All of them stand still when the device asks for less motion. */
const calm = matchMedia("(prefers-reduced-motion:reduce)"), SPRING = "cubic-bezier(.2,1.25,.35,1)", GLIDE = "cubic-bezier(.22,.9,.28,1)";
export const still = () => calm.matches;

/** A piece of glass that slides behind whichever item is chosen. */
export function glide(box, chosen) {
  const el = box.querySelector(chosen);
  let g = box.querySelector(":scope > .glider");
  if (!g) { g = document.createElement("span"); g.className = "glider"; g.setAttribute("aria-hidden", "true"); box.prepend(g); }
  g.hidden = !el;
  if (el) { Object.assign(g.style, { transform: `translate(${el.offsetLeft}px,${el.offsetTop}px)`, width: el.offsetWidth + "px", height: el.offsetHeight + "px" }); requestAnimationFrame(() => g.classList.add("ready")); }
}

/** Redraw a list, then move each kept item from where it was. */
export function flip(root, redraw) {
  const before = new Map([...root.querySelectorAll("[data-key]")].map((el) => { const s = el.querySelector(".sheet"); return [el.dataset.key, { r: el.getBoundingClientRect(), w: s?.offsetWidth, h: s?.offsetHeight }]; }));
  const had = [...before.keys()].join();
  redraw();
  if (still()) return;
  const items = [...root.querySelectorAll("[data-key]")], moved = items.map((el) => el.dataset.key).join() !== had;
  for (const el of items) {
    const old = before.get(el.dataset.key), sheet = el.querySelector(".sheet");
    if (!old) { el.animate([{ opacity: 0, transform: "scale(.9)" }, { opacity: 1, transform: "none" }], { duration: 380, easing: SPRING }); continue; }
    if (moved) {
      const r = el.getBoundingClientRect(), x = old.r.left - r.left, y = old.r.top - r.top;
      if (x || y) el.animate([{ transform: `translate(${x}px,${y}px)` }, { transform: "none" }], { duration: 420, easing: GLIDE });
    } else if (sheet && (Math.abs(sheet.offsetWidth - old.w) > 1 || Math.abs(sheet.offsetHeight - old.h) > 1))
      sheet.animate([{ width: old.w + "px", height: old.h + "px" }, { width: sheet.style.width, height: sheet.style.height }], { duration: 420, easing: GLIDE });
  }
}

/** Run a number from one value to another. */
export function count(el, from, to, words) {
  el.textContent = words(to);
  if (still() || from === to) return;
  const t0 = performance.now();
  const step = (t) => { const k = Math.min(1, (t - t0) / 800), e = 1 - (1 - k) ** 4; el.textContent = words(Math.round(from + (to - from) * e)); if (k < 1 && el.isConnected) requestAnimationFrame(step); };
  requestAnimationFrame(step);
}
export const pop = (el) => el && !still() && el.animate([{ transform: "scale(.9)" }, { transform: "none" }], { duration: 420, easing: SPRING });

/** Change screens with a short cross-fade where the browser can. */
export function swap(change) { if (document.startViewTransition && !still()) document.startViewTransition(change).finished.catch(() => {}); else change(); }

// The light under the pointer, and cards that lean towards it
let queued = null, leaning = null;
addEventListener("pointermove", (e) => {
  if (e.pointerType === "touch") return;
  if (!queued) requestAnimationFrame(() => {
    const { x, y, target } = queued; queued = null;
    for (let el = target.closest?.(".glow"); el; el = el.parentElement?.closest(".glow")) { const r = el.getBoundingClientRect(); el.style.setProperty("--mx", x - r.left + "px"); el.style.setProperty("--my", y - r.top + "px"); }
    const lean = still() ? null : target.closest?.(".lean");
    if (leaning && leaning !== lean) { leaning.style.removeProperty("--rx"); leaning.style.removeProperty("--ry"); }
    leaning = lean;
    if (lean) { const r = lean.getBoundingClientRect(); lean.style.setProperty("--ry", ((x - r.left) / r.width - 0.5) * 9 + "deg"); lean.style.setProperty("--rx", (0.5 - (y - r.top) / r.height) * 7 + "deg"); }
  });
  queued = { x: e.clientX, y: e.clientY, target: e.target };
}, { passive: true });
