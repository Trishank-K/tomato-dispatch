import { icon, icons, statArt, dish, riderArt } from "./art.js";
import { draw, reset } from "./map.js";
const $ = (id) => document.getElementById(id);
icons();
const html = (el, markup) => {
  if (el.cache !== markup) {
    el.innerHTML = markup;
    el.cache = markup;
  }
};
const labels = ["Active orders", "Riders online", "Avg. ETA", "Delivered"];
const classes = {
  ACCEPTED: "prep",
  READY: "ready",
  PICKED_UP: "transit",
  DELIVERED: "done",
};
const names = {
  ACCEPTED: "Preparing",
  READY: "Ready",
  PICKED_UP: "In transit",
  DELIVERED: "Delivered",
};
const pages = {
  dispatch: "Dispatch overview",
  activity: "Activity feed",
  benchmarks: "Benchmarks",
};
const zone = { timeZone: "Asia/Kolkata", hour: "2-digit", minute: "2-digit" };
const clock = () => {
  $("clock").textContent = new Date().toLocaleTimeString("en-US", zone);
};
const time = (t) =>
  new Date(t * 1000).toLocaleTimeString("en-GB", {
    ...zone,
    second: "2-digit",
  });
clock();
setInterval(clock, 10000);
let data,
  active = [],
  selected,
  filter = "",
  modalId,
  feed,
  view,
  toastTimer,
  refreshTimer,
  refreshing = false,
  lastSnapshot = 0;
// A delivery can reach the SSE client before the next fleet snapshot.
const confirmed = new Set();
const byId = (id) => data?.orders.find((o) => o.id === id);
const rider = (id) => data.fleet.find((r) => r.id === id);
const eta = (value) =>
  value == null ? "Pending" : Math.ceil(value / 60) + " min";
const badge = (o) =>
  '<span class="status ' +
  classes[o.status] +
  '">' +
  (o.status === "READY" && o.rider ? "To pickup" : names[o.status]) +
  "</span>";
const avatar = '<span class="avatar">' + riderArt + "</span>";
$("stats").innerHTML = labels
  .map(
    (n, i) =>
      '<div class="stat"><div><label>' +
      n +
      '</label><strong id="stat' +
      i +
      '">–</strong></div><div class="sticker">' +
      statArt(i) +
      "</div></div>",
  )
  .join("");
function toast(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => ($("toast").hidden = true), 3500);
}
async function api(path, body) {
  const res = await fetch("/lab/" + path, {
    cache: "no-store",
    signal: AbortSignal.timeout(18000),
    ...(body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  if (!res.ok)
    throw new Error(
      res.status === 429
        ? "The demo is busy. Try again in a few seconds."
        : "Unable to reach the demo. Try again shortly.",
    );
  return res.json();
}
function page() {
  const key = location.hash.slice(1);
  view = Object.hasOwn(pages, key) ? key : "dispatch";
  $("heading").textContent = pages[view];
  for (const a of document.querySelectorAll("nav a")) {
    const current = a.dataset.tab === view;
    if (current) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
    $(a.dataset.tab).hidden = !current;
  }
  const staticView = view === "benchmarks";
  $("connection").hidden = staticView;
  $("offline").hidden = true;
  $("new").disabled = !staticView && !data;
  if (data) render();
  refresh();
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", page);
document.addEventListener("visibilitychange", refresh);
const eventLabel = (e) =>
  e.status === "PLACED"
    ? e.paid
      ? "Payment confirmed"
      : "Order placed"
    : e.status === "READY"
      ? e.rider
        ? "Rider assigned"
        : "Order ready"
      : {
          ACCEPTED: "Restaurant accepted",
          PICKED_UP: "Order picked up",
          DELIVERED: "Delivered",
        }[e.status];
function timeline(limit) {
  return data.events
    .slice(0, limit)
    .map((e) => {
      const o = byId(e.order_id);
      if (!o) return "";
      return (
        '<div class="event"><span class="mini ' +
        (classes[e.status] || "done") +
        '">' +
        icon(
          e.status === "DELIVERED"
            ? "check"
            : e.rider
              ? "bike"
              : e.status === "ACCEPTED"
                ? "store"
                : "bag",
        ) +
        "</span><div><strong>" +
        eventLabel(e) +
        " · #" +
        o.number +
        "</strong><small>" +
        data.shops[o.shop].name +
        (e.rider ? " · " + rider(e.rider).name : "") +
        "</small></div><time>" +
        time(e.occurred_at) +
        '</time><button data-track="' +
        o.id +
        '" aria-label="View order ' +
        o.number +
        '">' +
        icon("right") +
        "</button></div>"
      );
    })
    .join("");
}
$("activity").innerHTML =
  '<section class="panel events"><div class="panelhead"><h2>Latest events</h2><span class="hint">Bengaluru · IST</span></div><div id="allEvents"></div></section>';
$("benchmarks").innerHTML =
  '<p class="hint">Live HTTPS tests · 26 December 2026 · Accelerated travel</p><div class="tiles">' +
  [
    [
      "600 / 600",
      "Orders delivered",
      "Two runs with 100 riders each. Every customer read back the assigned rider and final status.",
    ],
    [
      "600",
      "Duplicate claims rejected",
      "Each rider sent two accepts per offer. All races had one winner, with no observed capacity violations.",
    ],
    [
      "500 / 500",
      "Tracking streams updated",
      "Five viewers per order received the right rider location and updated ETA across 100 orders.",
    ],
  ]
    .map(
      ([v, t, d]) =>
        '<section class="panel bench"><h2>' +
        t +
        '</h2><strong class="big">' +
        v +
        "</strong><p>" +
        d +
        "</p></section>",
    )
    .join("") +
  '</div><section class="panel bench"><h2>Time to first offer</h2><p>95th percentile from READY to a rider offer. The tests overlapped for part of the run.</p><div class="bars"><div><div class="hor">300 orders over 100 seconds <strong>146 ms</strong></div><span><b style="width:48.67%"></b></span></div><div><div class="hor">Mixed-capacity burst <strong>263 ms</strong></div><span><b style="width:87.67%"></b></span></div></div><p>In the burst, ten riders ignored 16 offers. Those orders waited for the 30-second timeout before moving on. The 95th percentile time to a successful claim was 30.282 seconds, compared with 2.678 seconds in the paced run.</p><button class="dark wide" id="race">' +
  icon("bolt") +
  "Run a claim race</button></section>";
function render() {
  if (modalId) updateOrder();
  if (view === "activity") return html($("allEvents"), timeline(60));
  if (view !== "dispatch") return;
  const timed = active.filter((o) => o.eta != null);
  const mean = timed.length
    ? Math.round(timed.reduce((sum, o) => sum + o.eta, 0) / 60 / timed.length)
    : null;
  [
    active.length,
    data.totals.online,
    mean == null ? "–" : mean + "<small>min</small>",
    data.delivered,
  ].forEach((v, i) => html($("stat" + i), String(v)));
  $("count").textContent = active.length;
  renderOrders();
  const o = byId(selected);
  $("riderCard").hidden = !o;
  if (o) {
    draw(data, o, select, inspect);
    const r = rider(o.rider);
    html(
      $("riderCard"),
      (r ? avatar : dish(o.shop)) +
        '<div class="riderName"><strong>' +
        (r ? r.name : data.shops[o.shop].name) +
        "</strong><small>Order #" +
        o.number +
        '</small></div><div class="eta"><strong>' +
        (o.rider ? eta(o.eta) : names[o.status]) +
        "</strong><small>" +
        (o.rider ? "ETA" : "Status") +
        '</small></div><button class="dark" data-track="' +
        o.id +
        '">Track order ' +
        icon("arrow") +
        "</button>",
    );
  }
  html($("recent"), timeline(4));
}
function renderOrders() {
  const query = $("query").value.trim().toLowerCase();
  const list = active.filter(
    (o) =>
      (!filter || o.status === filter) &&
      [
        data.shops[o.shop].name,
        "#" + o.number,
        data.places[o.place].name,
        rider(o.rider)?.name,
      ]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );
  const box = $("orders");
  const keys = new Set(list.map((o) => o.id));
  for (const el of [...box.children])
    if (!keys.has(el.dataset.order)) el.remove();
  if (!list.length) {
    box.innerHTML = '<div class="empty">No matching orders</div>';
    return;
  }
  for (const o of list) {
    let el = document.getElementById("row" + o.id);
    if (!el) {
      el = document.createElement("button");
      el.dataset.order = o.id;
      el.id = "row" + o.id;
      box.append(el);
    }
    el.className = "order" + (o.id === selected ? " chosen" : "");
    el.setAttribute("aria-pressed", String(o.id === selected));
    html(
      el,
      dish(o.shop) +
        '<span class="ordertext"><strong>' +
        data.shops[o.shop].name +
        '</strong><span class="meta">#' +
        o.number +
        "<i>·</i><em>" +
        data.places[o.place].name +
        '</em></span></span><span class="rightinfo">' +
        badge(o) +
        "<small>" +
        (o.rider ? eta(o.eta) : "Awaiting rider") +
        "</small></span>",
    );
  }
}
function select(id) {
  selected = id;
  reset();
  render();
  const el = $("row" + id);
  if (el) {
    const box = $("orders"),
      a = el.getBoundingClientRect(),
      b = box.getBoundingClientRect();
    if (a.top < b.top || a.bottom > b.bottom)
      box.scrollTop += a.top - b.top - 10;
  }
}
$("orders").onclick = (e) => {
  const id = e.target.closest("[data-order]")?.dataset.order;
  if (!id) return;
  if (id === selected) return openOrder(id);
  select(id);
  if (matchMedia("(max-width:800px)").matches)
    $("map").scrollIntoView({ behavior: "smooth", block: "nearest" });
};
function receive(d) {
  if (data && data.at > d.at) return;
  data = d;
  lastSnapshot = Date.now();
  // Reconcile terminal events without counting the same delivery twice.
  for (const id of confirmed) {
    const order = byId(id);
    if (!order || order.status === "DELIVERED") {
      confirmed.delete(id);
      continue;
    }
    finish(order);
  }
  if (view !== "benchmarks") $(view).hidden = false;
  $("connection").className = "badge live";
  html($("connection"), "<b></b>Live demo");
  $("new").disabled = false;
  $("offline").hidden = true;
  $("loading").hidden = true;
  syncOrders();
}
function finish(order) {
  order.status = "DELIVERED";
  order.eta = 0;
  data.delivered++;
}
function syncOrders() {
  active = data.orders.filter((o) => o.status !== "DELIVERED");
  if (!active.some((o) => o.id === selected)) {
    selected = (
      active.find(
        (o) => o.status === "PICKED_UP" && o.eta > 240 && o.path.length > 4,
      ) ||
      active.find((o) => o.status === "PICKED_UP") ||
      active[0]
    )?.id;
    reset();
  }
  render();
}
async function refresh() {
  clearTimeout(refreshTimer);
  if (document.hidden) return;
  const interactive = dialog.open && ($("ticket") || modalId);
  if (view === "benchmarks" && !interactive) return;
  if (view !== "benchmarks" && data && Date.now() - lastSnapshot > 5000) {
    // The disposable fleet may have shut down while this view was idle.
    $(view).hidden = true;
    $("new").disabled = true;
    $("connection").className = "badge";
    html($("connection"), "<b></b>Connecting");
    $("offline").hidden = false;
    $("offline").textContent = "Refreshing the demo fleet…";
  }
  if (refreshing) return;
  refreshing = true;
  try {
    receive(await api("state"));
  } catch {
    $("connection").className = "badge";
    html($("connection"), "<b></b>Reconnecting");
    $("new").disabled = true;
    $("offline").textContent =
      "Demo updates interrupted. Reconnecting automatically…";
    $("offline").hidden = view === "benchmarks";
  }
  refreshing = false;
  refreshTimer = setTimeout(refresh, 1450);
}
function popups() {
  for (const [btn, box] of [
    ["layers", "layerMenu"],
    ["filter", "filters"],
  ]) {
    $(btn).onclick = () => {
      $(box).hidden = !$(box).hidden;
      $(btn).setAttribute("aria-expanded", String(!$(box).hidden));
    };
    document.addEventListener("click", (e) => {
      if (!$(btn).contains(e.target) && !$(box).contains(e.target)) {
        $(box).hidden = true;
        $(btn).setAttribute("aria-expanded", "false");
      }
    });
  }
}
popups();
$("search").onclick = () => {
  $("finder").hidden = !$("finder").hidden;
  $("query").value = "";
  $("query").focus();
  if (data) renderOrders();
};
$("query").oninput = () => {
  if (data) renderOrders();
};
$("filters").innerHTML = Object.entries({
  "": "All orders",
  PICKED_UP: "In transit",
  READY: "Ready / pickup",
  ACCEPTED: "Preparing",
})
  .map(
    ([k, n]) =>
      '<button data-filter="' +
      k +
      '" class="' +
      (!k ? "picked" : "") +
      '">' +
      n +
      "</button>",
  )
  .join("");
$("filters").onclick = (e) => {
  const btn = e.target.closest("[data-filter]");
  if (!btn) return;
  filter = btn.dataset.filter;
  for (const b of $("filters").children)
    b.classList.toggle("picked", b === btn);
  $("filter").style.color = filter ? "var(--red)" : "";
  $("filter").click();
  if (data) renderOrders();
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (!$("filters").hidden) $("filter").click();
    if (!$("layerMenu").hidden) $("layers").click();
  }
});
const dialog = $("dialog");
function clear() {
  modalId = null;
  feed?.close();
  feed = null;
}
function show(title, content) {
  clear();
  $("dialogTitle").textContent = title;
  $("detail").innerHTML = content;
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}
$("close").onclick = () => dialog.close();
dialog.onclose = clear;
dialog.onclick = (e) => {
  if (
    e.target === dialog &&
    (!dialog.matches(":hover") ||
      e.clientX < dialog.getBoundingClientRect().left ||
      e.clientX > dialog.getBoundingClientRect().right ||
      e.clientY < dialog.getBoundingClientRect().top ||
      e.clientY > dialog.getBoundingClientRect().bottom)
  )
    dialog.close();
};
document.addEventListener("click", (e) => {
  const target = e.target.closest("[data-track]");
  if (target) openOrder(target.dataset.track);
});
function inspect(kind, subject) {
  if (kind === "order") openOrder(subject.id);
  if (kind === "restaurant") newOrder(subject);
  if (kind === "rider")
    show(
      subject.name,
      '<div class="shopRow">' +
        avatar +
        '<div><strong>Available for dispatch</strong><small>Bengaluru · One free slot</small></div></div><p class="sep"></p><p>The nearest available rider gets the next eligible offer. Riders have 30 seconds to accept.</p>',
    );
}
const options = (list, chosen) =>
  list
    .map(
      (n, i) =>
        '<option value="' +
        i +
        '" ' +
        (i === chosen ? "selected" : "") +
        ">" +
        n.name +
        "</option>",
    )
    .join("");
async function newOrder(shop = 0, instant = false) {
  if (!data || view === "benchmarks") {
    show("Starting demo", "<p>Connecting to the dispatch fleet…</p>");
    const pending = $("detail").firstChild;
    try {
      receive(await api("state"));
    } catch (err) {
      if (pending.isConnected) pending.textContent = err.message;
      return;
    }
    if (!dialog.open || !pending.isConnected) return;
  }
  show(
    instant ? "Run a claim race" : "New demo order",
    '<form id="ticket"><label class="field">Restaurant<select id="shop">' +
      options(data.shops, shop) +
      '</select></label><div id="dish"></div><div class="sep"></div><label class="field">Deliver to<select id="place">' +
      options(data.places, 0) +
      '</select></label><label class="field">Dispatch mode<select id="mode"><option value="normal">Full journey · Include preparation</option><option value="race">Claim race · Ready immediately</option></select></label><p id="explain"></p><button id="submitOrder" class="primary wide"></button><p role="alert" id="error"></p></form>',
  );
  if (view === "benchmarks") {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, 1450);
  }
  $("mode").value = instant ? "race" : "normal";
  const summary = () => {
    const i = +$("shop").value,
      s = data.shops[i],
      race = $("mode").value === "race";
    $("dish").innerHTML =
      '<div class="shopRow">' +
      dish(i) +
      "<div><strong>" +
      s.dish +
      '</strong><small>1 item · Mock payment</small></div><span class="price">₹' +
      s.price +
      "</span></div>";
    $("submitOrder").textContent = race ? "Start race" : "Place demo order";
    $("explain").textContent = race
      ? "One rider sends two accepts for the same offer at once. Only one can succeed."
      : "See the restaurant prepare your order, then follow a rider to your drop-off. No real charge.";
  };
  $("mode").onchange = $("shop").onchange = summary;
  summary();
  $("ticket").onsubmit = async (e) => {
    e.preventDefault();
    const form = e.target,
      b = $("submitOrder"),
      instant = $("mode").value === "race";
    b.disabled = true;
    b.textContent = "Placing order…";
    try {
      const r = await api("orders", {
        shop: +$("shop").value,
        place: +$("place").value,
        instant,
      });
      receive(r.state);
      if (!form.isConnected || !dialog.open) return;
      location.hash = "dispatch";
      $("query").value = "";
      $("filters").firstElementChild.click();
      $("filters").hidden = true;
      $("filter").setAttribute("aria-expanded", "false");
      select(r.id);
      openOrder(r.id, instant);
    } catch (err) {
      if (form.isConnected) {
        $("error").textContent = err.message;
        b.disabled = false;
        summary();
      }
    }
  };
}
$("new").onclick = () => newOrder();
$("race").onclick = () => newOrder(0, true);
function updateOrder() {
  const o = byId(modalId);
  if (!o) {
    dialog.close();
    return toast("This demo order has left the activity window.");
  }
  const s = data.shops[o.shop],
    r = rider(o.rider);
  const step =
    o.status === "DELIVERED"
      ? 4
      : o.status === "PICKED_UP"
        ? 3
        : o.rider
          ? 2
          : 1;
  html(
    $("summary"),
    '<div class="shopRow">' +
      dish(o.shop) +
      "<div><strong>" +
      s.name +
      "</strong><small>" +
      s.dish +
      " · ₹" +
      s.price +
      "</small></div>" +
      badge(o) +
      '</div><div class="tracker">' +
      (r ? avatar : icon("time")) +
      "<div><strong>" +
      (r ? r.name : o.status === "ACCEPTED" ? "Preparing your order" : "Finding a rider") +
      "</strong><small>To " +
      data.places[o.place].name +
      '</small></div><strong id="eta">' +
      (r && o.status !== "DELIVERED" ? eta(o.eta) : "") +
      '</strong></div><div class="line">' +
      [1, 2, 3, 4]
        .map((i) => '<span class="' + (step >= i ? "hit" : "") + '"></span>')
        .join("") +
      '</div><div class="hor hint"><small>Paid</small><small>Assigned</small><small>Picked up</small><small>Delivered</small></div>',
  );
  if (o.status === "DELIVERED") {
    $("locate").hidden = true;
    $("stream").textContent = "Delivery confirmed";
    const answer = $("answer");
    if (answer.dataset.status !== "DELIVERED") answer.textContent = "";
  }
  html(
    $("proof"),
    o.claims.length
      ? '<div class="proof">' +
          o.claims
            .map(
              (v, i) =>
                '<span class="' +
                (v === 200 ? "ok" : "reject") +
                '">Claim ' +
                (i + 1) +
                " · " +
                v +
                " " +
                (v === 200 ? "Accepted" : "Conflict") +
                "</span>",
            )
            .join("") +
          "</div><p>One rider sent two accepts for one offer. " +
          (o.claims.filter((v) => v === 200).length === 1
            ? "Only one succeeded."
            : "Waiting for a winner.") +
          "</p>"
      : "<p>The rider will send two accepts when the offer arrives.</p>",
  );
}
function openOrder(id, race = false) {
  const o = byId(id);
  if (!o) return;
  show(
    "Order #" + o.number,
    '<div id="summary"></div><p id="stream" class="hint"></p><div class="sep"></div><div class="hor"><h3 style="margin:0">Ask Tomato</h3>' +
      icon("spark") +
      '</div><div class="asks"><button>Where is my order?</button><button>Why is it late?</button></div><div id="answer" role="status"></div><form id="ask" class="hor"><input id="question" aria-label="Order question" required maxlength="300" placeholder="Ask about this delivery"><button class="primary" aria-label="Send question">' +
      icon("send") +
      '</button></form><section id="claimPanel"><div class="sep"></div><h3>Claim race</h3><div id="proof"></div></section><button id="locate" class="outline wide">' +
      icon("map") +
      "Show on map</button>",
  );
  if (race) $("stream").after($("claimPanel"));
  modalId = id;
  updateOrder();
  $("locate").hidden = o.status === "DELIVERED";
  $("locate").onclick = () => {
    dialog.close();
    location.hash = "dispatch";
    select(id);
    $("map").scrollIntoView({ block: "nearest" });
  };
  const stream = (feed = new EventSource("/lab/orders/" + id + "/track"));
  stream.onmessage = (e) => {
    if (feed !== stream) return;
    const frame = JSON.parse(e.data);
    if (frame.status === "DELIVERED") {
      stream.close();
      const order = byId(id);
      if (order && order.status !== "DELIVERED") {
        confirmed.add(id);
        finish(order);
        syncOrders();
      }
      return;
    }
    if (byId(id)?.status === "DELIVERED") return;
    $("eta").textContent = frame.rider_id ? eta(frame.eta_seconds) : "";
    let message = "Finding a rider";
    if (frame.status === "ACCEPTED") message = "Kitchen preparing order";
    else if (frame.online === false) message = "Rider GPS offline";
    else if (frame.location)
      message = frame.location.lat.toFixed(4) + "° N, " + frame.location.lng.toFixed(4) + "° E";
    $("stream").textContent = "Live tracking · " + message;
  };
  stream.onerror = () => {
    if (feed === stream && byId(id)?.status !== "DELIVERED")
      $("stream").textContent = "Reconnecting to tracking…";
  };
  const form = $("ask");
  form.onsubmit = async (e) => {
    e.preventDefault();
    const question = $("question").value.trim();
    if (!question || form.busy) return;
    form.busy = true;
    const answer = $("answer");
    answer.dataset.status = byId(id)?.status;
    answer.textContent = "Checking the order…";
    try {
      const res = await api("orders/" + id + "/ask", { question });
      if (byId(id)?.status === "DELIVERED" && res.status !== "DELIVERED") {
        answer.textContent = "";
        return;
      }
      answer.dataset.status = res.status;
      answer.textContent = res.answer
        .replace(id, "#" + o.number)
        .replace("is PICKED_UP", "is on the way")
        .replace("is ACCEPTED", "is being prepared")
        .replace("is READY", "is ready for pickup")
        .replace("is DELIVERED", "has been delivered")
        .replace("is PLACED", "has been placed");
      const tools = document.createElement("small");
      tools.textContent =
        (({ollama: "Ollama", fallback: "Local fallback", local: "Local classifier"})[res.planner] ?? "Unknown planner") +
        " · " +
        res.tools.join(" → ");
      answer.append(tools);
      if (form.isConnected) $("question").value = "";
    } catch (err) {
      answer.textContent = err.message;
    } finally {
      form.busy = false;
    }
  };
  for (const btn of dialog.querySelectorAll(".asks button"))
    btn.onclick = () => {
      $("question").value = btn.textContent;
      form.requestSubmit();
    };
}
$("about").onclick = $("help").onclick = () => {
  show(
    "How it works",
    '<h3>A shared demo city</h3><p>This illustrated map simulates Bengaluru. Orders, payments and GPS updates go through a separate copy of the dispatch API. Visitors share the demo, and it resets after 90 seconds without viewers.</p><h3>Follow a delivery</h3><p>Select an order or a rider on the map. Track the order for live updates, support answers and the results of two simultaneous accepts by the same rider. Travel is accelerated. ETAs assume normal riding speed.</p><h3>Try it yourself</h3><p>Create an order with a simulated payment, or run a race to skip preparation. No account or payment details are needed.</p><button class="primary wide" id="tryRace">' +
      icon("bolt") +
      'Run a claim race</button><a class="outline wide hor" href="/docs" target="_blank" rel="noopener">Explore the evaluator API ' +
      icon("out") +
      "</a>",
  );
  $("tryRace").onclick = () => newOrder(0, true);
};
page();
