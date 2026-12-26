"use strict";
const $ = (id) => document.getElementById(id),
  demo = new URLSearchParams(location.search).get("demo") === "1";
let state,
  token = "",
  paused = false,
  page = "dispatch",
  filter = "all",
  chosen = "",
  selected = "",
  zoom = 1,
  dx = 0,
  dy = 0,
  busy = false;
const escape = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
const short = (id) => "#" + id.slice(0, 6).toUpperCase();
const iconPaths = {
  box: '<path d="m3 7 9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5M12 12v10M7 5l9 5"/>',
  bike: '<circle cx="5" cy="17" r="3"/><circle cx="19" cy="17" r="3"/><path d="M5 17l5-9 5 9H5m10 0 3-12h-4M8 8h5M16 11l-6 1"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  check: '<circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/>',
  shop: '<path d="M3 10l2-6h14l2 6q0 4-4 2-3 2-5 0-3 2-5 0-4 2-4-2M5 13v7h14v-7M10 20v-5h4v5"/>',
  flag: '<path d="M5 22V3q4-3 8 0t7 0v10q-4 3-8 0t-7 0"/>',
};
const icon = (k) =>
  `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths[k]}</svg>`;
const stamp = (t) =>
  t ? new Date(t * 1000).toLocaleTimeString("en-GB", { hour12: false }) : "—";
const rider = (id) => state.fleet.find((r) => r.id === id);
const band = (r) => (r.carrying ? "red" : r.reserved ? "gold" : "green");
const phase = (o) =>
  o.status === "PICKED_UP" ? "trip" : o.status === "READY" ? "wait" : "prep";
function display(o) {
  if (o.online === false) return ["gold", "GPS stale"];
  if (o.status === "PICKED_UP") return ["green", "On route"];
  if (o.rider) return ["blue", "To pickup"];
  if (o.reassigning)
    return ["gold", o.offered ? "Replacement offered" : "Reassigning"];
  if (o.offered) return ["gold", "Offered"];
  if (o.status === "READY") return ["gold", "Waiting"];
  return ["gold", o.status === "PLACED" ? "Placed" : "Preparing"];
}
function eta(o) {
  return o.eta != null
    ? `${Math.ceil(o.eta / 60)} min ETA`
    : o.expires
      ? `${Math.max(0, Math.ceil(o.expires - state.at))}s to accept`
      : `${Math.floor((state.at - o.created) / 60)} min ago`;
}
function event(e) {
  if (e.reassignment) return "Rider removed · finding replacement";
  return e.status === "PLACED"
    ? e.paid
      ? "Payment confirmed"
      : "Order placed"
    : e.status === "READY" && e.rider
      ? "Rider assigned"
      : {
          ACCEPTED: "Restaurant accepted",
          READY: "Ready for pickup",
          PICKED_UP: "Picked up",
          DELIVERED: "Delivered",
          CANCELLED: "Cancelled",
        }[e.status];
}
function metric(title, count, note, tint, key) {
  return `<section class="metric"><div class="metric-top">${title}<span class="icon ${tint}">${icon(key)}</span></div><div class="value">${count}</div><div class="small">${note}</div></section>`;
}
function render() {
  if (!state) return;
  const { orders, fleet, events, totals } = state;
  $("stats").innerHTML =
    metric(
      "Active orders",
      totals.active,
      `${totals.in_transit} on route`,
      "red",
      "box",
    ) +
    metric(
      "Online riders",
      totals.online,
      `${totals.available} with capacity`,
      "green",
      "bike",
    ) +
    metric(
      "Dispatch queue",
      state.queue,
      `${totals.pending} pending offers`,
      "gold",
      "clock",
    ) +
    metric("Delivered", state.delivered, "In the last hour", "blue", "check");
  $("clock").textContent = stamp(state.at) + " local";
  $("mapnote").textContent = `${totals.used} / ${totals.capacity} slots in use`;
  $("foot").textContent =
    (demo
      ? "Simulated city · Schematic map"
      : "Admin view · Relative coordinates") +
    " · " +
    state.quarantined +
    " quarantined jobs" +
    (orders.length < totals.active || fleet.length < totals.online
      ? ` · Showing ${orders.length} of ${totals.active} orders and ${fleet.length} of ${totals.online} riders`
      : "");
  $("count").textContent = orders.length;
  const rows = orders.filter((o) => filter === "all" || phase(o) === filter);
  if (!orders.some((o) => o.id === chosen)) chosen = "";
  $("clear").hidden = !chosen && !selected;
  const html =
    rows
      .map((o) => {
        const [color, label] = display(o);
        const who = rider(o.rider || o.offered);
        return `<button class="row ${chosen === o.id ? "chosen" : ""}" data-oid="${o.id}"><span class="icon ${color}">${icon(phase(o) === "trip" ? "bike" : phase(o) === "prep" ? "shop" : "box")}</span><span><strong>${escape(o.shop)}</strong><span class="small">${short(o.id)}${who ? " · " + escape(who.name) : ""}</span></span><span class="end"><span class="tag ${color}">${label}</span><span class="small">${eta(o)}</span></span></button>`;
      })
      .join("") || '<p class="empty">No orders in this view</p>';
  const focused = document.activeElement?.dataset?.oid;
  $("list").innerHTML = html;
  if (focused)
    $("list")
      .querySelector(`[data-oid="${focused}"]`)
      ?.focus({ preventScroll: true });
  $("eventRows").innerHTML =
    events
      .slice(0, page === "activity" ? 60 : 5)
      .map(
        (e) =>
          `<tr><td>${stamp(e.occurred_at)}</td><td>${short(e.order_id)}</td><td>${escape(event(e))}</td><td>${escape(rider(e.rider)?.name || (e.rider ? short(e.rider) : "—"))}</td></tr>`,
      )
      .join("") || '<tr><td colspan="4">Waiting for orders</td></tr>';
  const query = $("search").value.trim().toLowerCase();
  $("matches").textContent =
    state.fleet_matches > fleet.length
      ? "First " + fleet.length + " of " + state.fleet_matches
      : String(state.fleet_matches);
  $("fleetRows").innerHTML =
    fleet
      .filter(
        (r) => r.name.toLowerCase().includes(query) || r.id.includes(query),
      )
      .sort((a, b) => a.name.localeCompare(b.name))
      .map(
        (r) =>
          `<tr><td><button data-rid="${r.id}">${escape(r.name)} ↗</button></td><td><span class="tag ${band(r)}">${r.carrying ? "On delivery" : r.reserved ? "Reserved" : "Available"}</span></td><td>${r.carrying} / ${r.capacity}</td><td>${r.reserved}</td><td>${stamp(r.seen)}</td></tr>`,
      )
      .join("") || '<tr><td colspan="5">No matching riders</td></tr>';
  if (page === "dispatch") draw();
}
const labels = [
  [175, 66, "VASANTH NAGAR"],
  [584, 116, "SHIVAJI NAGAR"],
  [404, 232, "CUBBON PARK"],
  [747, 334, "MG ROAD"],
  [225, 423, "RICHMOND TOWN"],
  [614, 470, "ASHOK NAGAR"],
];
$("terrain").innerHTML = demo
  ? `<rect width="900" height="510" fill="url(#blocks)"/>
<path fill="url(#trees)" stroke="#bbd8b5" d="M320 149L428 172 462 198 438 262 367 310 308 262ZM0 8L150 0 114 98 0 118ZM735 374L813 347 856 416 763 463ZM557 2L638 0 623 56 575 62ZM141 404L203 390 216 455 137 495Z"/>
<path fill="#acd6e1" d="M900 6Q865 23 865 57T840 124Q795 172 842 170T900 211ZM49 458Q82 392 68 387T21 435T49 458"/>
<g fill="none" stroke-linejoin="round"><use href="#roads" stroke="#dbd9d1" stroke-width="12"/><use href="#roads" stroke="white" stroke-width="9"/>
<path d="M-4 297L103 277 283 203 488 131 670 151 811 235 932 263M37 0L96 150 179 261 331 364 518 342 675 281 756 137 797 -10" stroke="#fff" stroke-width="15"/>
<path d="M-4 297L103 277 283 203 488 131 670 151 811 235 932 263M37 0L96 150 179 261 331 364 518 342 675 281 756 137 797 -10" stroke="#f9dfa6" stroke-width="9"/></g>
${labels.map(([x, y, t]) => `<text x="${x}" y="${y}" font-size="13" letter-spacing="1.4" font-weight="600" text-anchor="middle" fill="#66736c" paint-order="stroke" stroke="#ffffffb0" stroke-width="3">${t}</text>`).join("")}`
  : `<defs><pattern id="grid" width="45" height="45" patternUnits="userSpaceOnUse"><rect width="45" height="45" fill="none" stroke="#dde3e0"/></pattern></defs><rect width="900" height="510" fill="#f1f4f3"/><rect width="900" height="510" fill="url(#grid)"/>`;
$("city").setAttribute("preserveAspectRatio", "none");
let frame = null;
function draw() {
  if (!state) return;
  const points = state.fleet
    .map((r) => [r.lat, r.lng])
    .concat(state.orders.flatMap((o) => [o.pickup, o.drop]));
  if (!frame) {
    if (demo) frame = [12.978, 77.595, 0.046, 0.084];
    else if (points.length) {
      const [y, x] = [0, 1].map((i) => points.map((p) => p[i]));
      const a = Math.max(...y),
        b = Math.min(...y),
        c = Math.max(...x),
        d = Math.min(...x);
      const span = Math.max(0.006, (a - b) * 1.3, (c - d) * 0.8);
      frame = [(a + b) / 2, (c + d) / 2, span, span * 1.7];
    } else frame = [0, 0, 1, 1];
  }
  const [lat, lng, h, w] = frame;
  function project([a, b]) {
    return [450 + ((b - lng) * 900) / w, 255 - ((a - lat) * 510) / h];
  }
  const x0 = 450 - 450 / zoom + dx,
    y0 = 255 - 255 / zoom + dy;
  $("city").setAttribute("viewBox", `${x0} ${y0} ${900 / zoom} ${510 / zoom}`);
  const keep = new Set();
  function pin(id, pos, color, type, title, highlight, number) {
    const [x, y] = project(pos);
    let el = $(id);
    if (!el) {
      el = document.createElement("button");
      el.id = id;
      el.onclick = () => {
        if (type === "bike") {
          selected = id.slice(4);
          chosen =
            state.orders.find(
              (o) => o.rider === selected || o.offered === selected,
            )?.id || "";
          render();
        }
      };
      $("markers").append(el);
    }
    el.className = `pin ${color} ${highlight ? "chosen" : ""} ${type === "bike" && state.fleet.length > 80 && !highlight ? "smallpin" : ""}`;
    el.title = title;
    el.setAttribute("aria-label", title);
    el.style.left = ((x - x0) * zoom) / 9 + "%";
    el.style.top = ((y - y0) * zoom) / 5.1 + "%";
    if (type !== "bike") {
      el.tabIndex = -1;
      el.style.pointerEvents = "none";
    }
    el.innerHTML = el.classList.contains("smallpin") ? "" : icon(type);
    if (number) el.textContent = number;
    keep.add(id);
  }
  const o = state.orders.find((i) => i.id === chosen),
    r = rider(o?.rider || o?.offered || selected);
  for (const item of state.fleet)
    pin(
      "rid-" + item.id,
      [item.lat, item.lng],
      band(item),
      "bike",
      `${item.name} · ${item.carrying} / ${item.capacity}`,
      item === r,
    );
  $("course").innerHTML = "";
  const stops = state.routes[o ? o.rider : r?.id] || [];
  const route = r ? [[r.lat, r.lng]] : [];
  $("itinerary").hidden = !stops.length;
  const groups = new Map();
  $("itinerary").innerHTML = stops
    .map((stop, index) => {
      const pos = [stop.lat, stop.lng];
      route.push(pos);
      const key = pos.join(",");
      if (!groups.has(key))
        groups.set(key, { pos, numbers: [], active: false });
      const group = groups.get(key);
      group.numbers.push(index + 1);
      const active = stop.order_id === o?.id;
      group.active ||= active;
      return `<li class="${active ? "current" : ""}"><b>${index + 1}</b> ${stop.action === "pickup" ? "Pick up" : "Deliver"} ${short(stop.order_id)} · ${Math.ceil(stop.eta_seconds / 60)} min</li>`;
    })
    .join("");
  let index = 0;
  for (const group of groups.values()) {
    const label = group.numbers.join("/");
    pin(
      "stop-" + index++,
      group.pos,
      group.active ? "red" : "destination",
      "flag",
      "Stop " + label,
      group.active,
      label,
    );
  }
  // Unassigned work has no planned route. Show endpoints without predicting stops.
  if (o && !stops.length) {
    if (o.status !== "PICKED_UP")
      pin("pickup", o.pickup, "destination", "shop", "Pickup", false);
    pin("drop", o.drop, "destination", "flag", "Drop-off", false);
  }
  if (stops.length) {
    const path = route.map((p) => project(p).join(",")).join(" ");
    $("course").innerHTML =
      `<polyline points="${path}" fill="none" stroke="white" stroke-width="6"/><polyline points="${path}" fill="none" stroke="#e34936" stroke-width="3" stroke-dasharray="7 5"/>`;
  }
  for (const el of [...$("markers").children])
    if (!keep.has(el.id)) el.remove();
  $("focus").hidden = !o && !r;
  $("focus").innerHTML =
    `<strong>${o ? short(o.id) + " · " + escape(o.shop) : escape(r?.name)}</strong><br>${o ? escape(display(o)[1]) + " · " + eta(o) : "Online"}${r ? "<br>" + escape(r.name) + " · " + r.carrying + "/" + r.capacity + " carrying · " + r.reserved + " reserved" : ""}${o?.additional_seconds != null && new Set(stops.map((s) => s.order_id)).size > 1 ? "<br>Batch adds " + o.additional_seconds + "s vs. direct" : ""}`;
}
function switchPage(next) {
  page = next;
  $("dispatch").hidden = page !== "dispatch";
  $("fleet").hidden = page !== "fleet";
  $("see").hidden = page === "activity";
  $("title").textContent = {
    dispatch: "Live dispatch",
    fleet: "Fleet capacity",
    activity: "Activity log",
  }[page];
  document
    .querySelectorAll("[data-page]")
    .forEach((b) => b.classList.toggle("selected", b.dataset.page === page));
  render();
  load();
}
document
  .querySelectorAll("[data-page]")
  .forEach((b) => (b.onclick = () => switchPage(b.dataset.page)));
$("see").onclick = () => {
  switchPage("activity");
  window.scrollTo(0, 0);
};
let searchTimer;
$("search").oninput = () => {
  render();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(load, 180);
};
$("list").onclick = (e) => {
  const id = e.target.closest("[data-oid]")?.dataset.oid;
  if (id) {
    chosen = chosen === id ? "" : id;
    selected = "";
    render();
  }
};
$("clear").onclick = () => {
  chosen = selected = "";
  render();
  load();
};
$("fleetRows").onclick = (e) => {
  const id = e.target.dataset.rid;
  if (id) {
    selected = id;
    chosen = "";
    switchPage("dispatch");
    window.scrollTo(0, 0);
  }
};
document.querySelectorAll("[data-filter]").forEach(
  (b) =>
    (b.onclick = () => {
      filter = b.dataset.filter;
      chosen = selected = "";
      document
        .querySelectorAll("[data-filter]")
        .forEach((f) => f.classList.toggle("selected", b === f));
      $("list").scrollTop = 0;
      render();
    }),
);
function clamp() {
  dx = Math.max(-450 + 450 / zoom, Math.min(450 - 450 / zoom, dx));
  dy = Math.max(-255 + 255 / zoom, Math.min(255 - 255 / zoom, dy));
  draw();
}
$("plus").onclick = () => {
  zoom = Math.min(4, zoom * 1.35);
  clamp();
};
$("minus").onclick = () => {
  zoom = Math.max(1, zoom / 1.35);
  clamp();
};
$("reset").onclick = () => {
  frame = null;
  zoom = 1;
  dx = dy = 0;
  draw();
};
let drag;
$("map").onpointerdown = (e) => {
  if (!e.target.closest("button")) {
    drag = [e.clientX, e.clientY, dx, dy];
    $("map").setPointerCapture(e.pointerId);
  }
};
$("map").onpointermove = (e) => {
  if (drag) {
    dx = drag[2] - ((e.clientX - drag[0]) * 900) / zoom / $("map").clientWidth;
    dy = drag[3] - ((e.clientY - drag[1]) * 510) / zoom / $("map").clientHeight;
    clamp();
  }
};
$("map").onlostpointercapture = () => {
  drag = null;
};
function status(text) {
  $("status").textContent = text;
  $("status").className = "badge" + (text === "Live" ? " live" : "");
}
$("pause").onclick = () => {
  paused = !paused;
  $("pause").textContent = paused ? "Resume view" : "Pause view";
  status(paused ? "Paused" : "Updating");
  if (!paused) load();
};
async function load() {
  if (paused || busy || (!demo && !token)) return;
  busy = true;
  try {
    const query = page === "fleet" ? $("search").value.trim() : "";
    const target = page === "dispatch" ? selected : "";
    const params = new URLSearchParams({ search: query, focus: target });
    const url = (demo ? "/demo/board" : "/api/admin/board") + "?" + params;
    const res = await fetch(url, {
      headers: demo ? {} : { Authorization: "Bearer " + token },
      cache: "no-store",
      signal: AbortSignal.timeout(6000),
    });
    if (!demo && [401, 403].includes(res.status)) {
      token = "";
      $("login").hidden = false;
      $("app").hidden = true;
      $("authError").textContent = "An active admin token is required.";
      return;
    }
    if (!res.ok) throw Error();
    const result = await res.json();
    if (
      paused ||
      query !== (page === "fleet" ? $("search").value.trim() : "") ||
      target !== (page === "dispatch" ? selected : "")
    )
      return;
    if (!state?.fleet.length) frame = null;
    state = result;
    $("login").hidden = true;
    $("app").hidden = false;
    $("logout").hidden = demo;
    $("error").hidden = true;
    status("Live");
    render();
  } catch {
    status("Offline");
    $("error").hidden = false;
    $("error").textContent = "Connection unavailable. Retrying automatically.";
  } finally {
    busy = false;
  }
}
$("login").onsubmit = (e) => {
  e.preventDefault();
  token = $("token")
    .value.trim()
    .replace(/^Bearer /i, "");
  $("token").value = "";
  load();
};
$("logout").onclick = () => location.reload();
$("mode").textContent = demo ? "Local demo" : "Operations";
$("home").href = demo ? "./?demo=1" : "./";
$("region").textContent = demo ? "Bengaluru · Demo" : "Position plot";
$("login").hidden = demo;
load();
setInterval(() => {
  if (!document.hidden) load();
}, 1800);
