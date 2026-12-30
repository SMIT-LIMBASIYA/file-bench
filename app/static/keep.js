/* For the temporary site only. Any request there may reach a copy of the server that lacks our files,
   so this page holds them and hands them back when asked. Closing the page forgets them. */
export const site = { temporary: false, max_mb: 100 };
const held = new Map(); // "id" or "edit/id" -> { f, blob: Promise<Blob|null> }
const PART = 3 * 1024 * 1024; // replies there must stay under 4.5 MB
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

/** Fetch a finished file in parts and hold it. */
async function fetchAll(f) {
  const parts = [];
  for (let at = 0; at < f.size; at += PART) {
    let r;
    for (let go = 0; go < 9; go++) {
      r = await fetch(`/api/files/${f.id}/download?keep=true`, { headers: { Range: `bytes=${at}-${Math.min(f.size, at + PART) - 1}` } }).catch(() => null);
      if (r?.status === 206 || r?.status === 200) break;
      await wait(150 * go);
    }
    if (r?.status === 200) return r.blob();
    if (r?.status !== 206) return null;
    parts.push(await r.blob());
  }
  return new Blob(parts, { type: f.mime });
}
export function hold(f, blob) {
  if (!site.temporary) return;
  held.delete(f.id);
  held.set(f.id, { f, blob: Promise.resolve(blob || fetchAll(f)) });
  const old = [...held].filter(([k]) => !k.startsWith("edit/"));
  if (old.length > 40) held.delete(old[0][0]);
}
/** Hold the PDF being edited, as it is after each change. */
export function holdEdit(s) {
  if (!site.temporary) return;
  const v = s.version, id = `edit/${s.id}`;
  sessionStorage.setItem(id, v);
  held.set(id, { f: { name: s.name, version: v }, blob: (async () => {
    for (let go = 0; go < 9; go++) { const r = await fetch(`/api/${id}/backup?v=${v}`).catch(() => null); if (r?.ok) return r.blob(); if (r?.status === 400) return null; await wait(150 * go); }
    return null;
  })() });
}
export const letGo = (id) => held.delete(id);
export const results = () => [...held.values()].map((x) => x.f).filter((f) => f.kind === "result");
export const lastVersion = (sid) => (site.temporary && sessionStorage.getItem(`edit/${sid}`)) || null;

/** Give back what the server says it lacks. True when it is worth asking again. */
export async function giveBack(what) {
  const it = held.get(what), blob = await it?.blob;
  if (!blob) return false;
  const form = new FormData();
  form.append("file", blob, "file"); form.append("name", it.f.name);
  if (what.startsWith("edit/")) form.append("version", it.f.version);
  else { form.append("id", what); form.append("kind", it.f.kind || "upload"); }
  const r = await fetch(what.startsWith("edit/") ? `/api/${what}/restore` : "/api/restore", { method: "POST", body: form });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "That file couldn't be used again. Add it again.");
  return true;
}
/** Save a held file to the person's device. */
export async function saveHeld(f) {
  const blob = (await held.get(f.id)?.blob) || (await fetchAll(f));
  if (!blob) throw new Error("That file is no longer here. Make it again.");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = f.name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
}
/** Pictures drawn by the server try again if it had lost the file. */
export function mend(img, what) {
  if (!site.temporary) return img;
  let tries = 0;
  img.addEventListener("error", async () => {
    if (tries++ > 4) return;
    try { const u = new URL(img.src); if (await giveBack(what)) { u.searchParams.set("again", tries); img.src = u.href; } } catch {}
  });
  return img;
}
