import { $, api, fail, h, toast } from "./app.js";
import { site } from "./keep.js";

const KINDS = [["", "Everything"], ["file", "Files"], ["tool", "Conversions and tools"], ["edit", "PDF edits"], ["signin", "Devices and sign-in"], ["problem", "Problems and wrong passwords"], ["system", "System"]];
const at = (t, o) => new Date(t * 1000).toLocaleString([], o);
const full = (t) => at(t, { dateStyle: "medium", timeStyle: "short" });
function ago(t) {
  const m = Math.floor((Date.now() / 1000 - t) / 60);
  if (m < 5) return "Active now";
  if (m < 60) return `Active ${m} minutes ago`;
  if (m < 1440) return `Active ${Math.floor(m / 60)} hour${m < 120 ? "" : "s"} ago`;
  return "Last active " + full(t);
}
function dayName(t) {
  const day = (d) => new Date(d).setHours(0, 0, 0, 0), days = Math.round((day(Date.now()) - day(t * 1000)) / 86400000);
  return days === 0 ? "Today" : days === 1 ? "Yesterday" : at(t, { dateStyle: "full" });
}

export function logView(root) {
  let devices = [], events = [], more = false, device = "", kind = "", busy = false, gone = false, paged = false, naming = false;
  const left = h("section", { class: "devices glass glow", "aria-label": "Devices" }), right = h("section", { class: "happened glass glow", "aria-label": "Activity" }, h("p", {}, "Loading the log"));
  root.replaceChildren(h("div", { class: "log" }, left, right));

  const query = (before) => "log?" + new URLSearchParams({ ...(device && { device }), ...(kind && { kind }), ...(before && { before }) });
  async function load() {
    const [d, e] = await Promise.all([api("devices"), api(query())]);
    if (gone) return;
    devices = d.devices; events = e.events; more = e.more; paged = false;
    draw();
  }
  async function older() {
    if (busy) return;
    busy = true;
    try { const e = await api(query(events.at(-1).id)); events.push(...e.events); more = e.more; paged = true; drawEvents(); } catch (e) { fail(e); }
    busy = false;
  }
  const pick = (id) => { device = device === id ? "" : id; load().catch(fail); if (matchMedia("(max-width:900px)").matches) right.scrollIntoView(); };

  function card(d) {
    const label = d.name || d.about, act = async (path, done, opts = {}) => { try { devices = (await api(path, { method: "POST", ...opts })).devices; toast(done); await load(); } catch (e) { fail(e); } };
    const title = h("button", { class: "open", "aria-pressed": null, title: "Show what this device did", onclick: () => pick(d.id) }, label);
    const rename = () => {
      naming = true;
      const input = h("input", { value: d.name || "", placeholder: d.about, maxLength: 60, "aria-label": "Device name" });
      let over = false;
      const end = async (save) => { if (over) return; over = true; naming = false; if (save && input.value.trim() !== (d.name || "")) await act("devices/" + d.id, "Renamed", { method: "PATCH", json: { name: input.value } }); else drawDevices(); };
      input.addEventListener("blur", () => end(true));
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") end(true); if (e.key === "Escape") end(false); });
      title.replaceWith(input); input.focus();
    };
    return h("li", { class: `device${device === d.id ? " on" : ""}${d.ended ? " over" : ""}` }, title,
      h("p", {}, d.current ? h("span", { class: "now" }, "This device") : d.ended ? `${d.reason || "Signed out"}, ${full(d.ended)}` : h("span", { class: ago(d.seen) === "Active now" ? "now" : "" }, ago(d.seen))),
      d.name && h("p", {}, d.about), h("p", {}, `IP address ${d.ip}`), h("p", {}, `Signed in ${full(d.created)}`),
      !d.ended && h("div", { class: "row" }, h("button", { onclick: rename }, "Rename"), !d.current && !site.temporary && h("button", { class: "danger", onclick: () => act(`devices/${d.id}/end`, "Signed out " + label) }, "Sign out")));
  }
  function drawDevices() {
    if (naming) return;
    const live = devices.filter((d) => !d.ended), over = devices.filter((d) => d.ended);
    left.replaceChildren(...[h("h2", {}, `Signed in now (${live.length})`), h("ul", {}, live.map(card)),
      site.temporary && h("p", { class: "hint" }, "This is the temporary site. It forgets the log and devices from time to time, and sign-ins end within a day."),
      live.length > 1 && !site.temporary && h("button", { class: "danger", style: { marginBottom: "1.6rem" }, onclick: async () => { try { await api("devices/end-others", { method: "POST" }); toast("Other devices signed out"); await load(); } catch (e) { fail(e); } } }, "Sign out all other devices"),
      over.length && h("h2", {}, "Signed out"), over.length && h("ul", {}, over.map(card))].filter(Boolean));
  }
  function drawEvents() {
    const d = devices.find((x) => x.id === device), days = [];
    for (const e of events) { const n = dayName(e.at); if (days.at(-1)?.[0] !== n) days.push([n, []]); days.at(-1)[1].push(e); }
    right.replaceChildren(...[h("div", { class: "head" }, h("h2", {}, d ? d.name || d.about : "All activity"),
      h("div", { class: "row" }, d && h("button", { onclick: () => pick(d.id) }, "Show all devices"),
        h("select", { id: "log-kind", "aria-label": "Show", onchange: (e) => { kind = e.target.value; load().catch(fail); } }, KINDS.map(([v, n]) => h("option", { value: v, selected: v === kind }, n))))),
      ...days.flatMap(([n, list]) => [h("h3", {}, n), h("ul", {}, list.map((e) => h("li", { class: e.kind }, h("time", {}, at(e.at, { timeStyle: "medium" })),
        h("div", { class: "what" }, e.text, e.detail && h("small", {}, e.detail)), h("div", { class: "by" }, e.who, e.ip && h("small", {}, e.ip)))))]),
      !events.length && h("div", { class: "blank", style: { marginTop: "1rem" } }, h("p", {}, "Nothing here yet.")),
      more && h("button", { class: "more", onclick: older }, "Show older")].filter(Boolean));
  }
  const draw = () => { drawDevices(); if (document.activeElement?.id !== "log-kind" || !$("#log-kind")) drawEvents(); else { drawEvents(); $("#log-kind").focus(); } };

  load().catch((e) => right.replaceChildren(h("p", { class: "error" }, e.message)));
  // Keep the list fresh, unless the person is reading older entries or typing a name
  const timer = setInterval(() => { if (!document.hidden && !paged && !naming) load().catch(() => {}); }, 15000);
  return () => { gone = true; clearInterval(timer); };
}
