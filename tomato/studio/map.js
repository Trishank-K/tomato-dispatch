import { icon } from "./art.js";
const $ = (id) => document.getElementById(id);
const viewport = $("viewport"),
  city = $("city"),
  roads = $("roads"),
  markers = $("markers");
const path = (d, attrs = "") => '<path d="' + d + '" ' + attrs + "/>";
const asphalt = (d, w, base = "#dcdcd6", top = "#fffefa") =>
  path(d, 'stroke="' + base + '" stroke-width="' + (w + 2.5) + '"') +
  path(d, 'stroke="' + top + '" stroke-width="' + w + '"');
const line = (ps) => "M" + ps.map((p) => p.join(" ")).join(" L");
const block = (x, y, w, h, extra = "") =>
  '<rect x="' +
  x +
  '" y="' +
  y +
  '" width="' +
  w +
  '" height="' +
  h +
  '" rx="2" ' +
  extra +
  "/>";
function paint(grid) {
  let seed = 74;
  const rand = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  const neighborhoods = [
    [107, 104, "SIVAN CHETTY"],
    [345, 80, "SHIVAJI NAGAR"],
    [596, 123, "ULSOOR"],
    [858, 90, "HALASURU"],
    [139, 317, "CUBBON PARK"],
    [410, 250, "M.G. ROAD"],
    [834, 271, "INDIRANAGAR"],
    [530, 374, "ASHOK NAGAR"],
    [338, 453, "RICHMOND TOWN"],
    [858, 469, "DOMLUR"],
    [242, 556, "LANGFORD TOWN"],
    [673, 557, "EJIPURA"],
  ];
  let s = '<rect width="1000" height="640" fill="#eeede7"/>';
  // Skewed blocks, courtyards and pocket parks. Every tile is local artwork.
  for (let j = -1; j < 6; j++)
    for (let i = -1; i < 6; i++) {
      const x = i * 198,
        y = j * 134;
      s +=
        '<g transform="rotate(' +
        (-12 + Math.floor(rand() * 23)) +
        " " +
        (x + 95) +
        " " +
        (y + 67) +
        ')">';
      for (let a = 0; a < 6; a++)
        for (let b = 0; b < 5; b++) {
          const left = x + a * 33,
            top = y + b * 27;
          const park = rand() < 0.055;
          s += block(
            left,
            top,
            29,
            22,
            'fill="' +
              (park ? "#d6e8c7" : "#e5e3dc") +
              '" stroke="#faf9f5" stroke-width="4"',
          );
          if (!park) {
            const v = Math.floor(9 + rand() * 10);
            s +=
              block(left + 3, top + 3, v - 3, 15, 'fill="#eeede8"') +
              block(
                left + v + 2,
                top + 4,
                24 - v,
                8 + Math.floor(rand() * 8),
                'fill="#efeee8"',
              );
          }
        }
      s += "</g>";
    }
  s +=
    '<g fill="#c4e1b6">' +
    path(
      "M-20 183Q56 186 126 213L192 242 179 311 199 393 130 396 93 352 33 333 4 307Z",
    ) +
    path(
      "M595 405l100-10 15 46-52 44-62-13zM752 298l50 24-2 53-56-6zM300 140l97 12-4 37-71 14zM869 492l80 4 24 70-99 25zM13 439l47-15 27 80-65 25Z",
    ) +
    path(
      "M345 640l61-62 84 9 42 53M742 0l-2 51 84 12L860 0M86 55l67-4 12 57-62 11Z",
    ) +
    "</g>";
  s +=
    '<g stroke="#f5f8ea" stroke-width="3" fill="none">' +
    path(
      "M0 298Q99 293 138 234L190 250M54 204Q102 255 105 356M0 314Q117 321 174 370M613 416l81 30M646 473l8-59M767 317l31 39",
    ) +
    "</g>";
  for (let i = 0; i < 90; i++) {
    let x = rand() * 156,
      y = rand() * 109 + 236;
    s +=
      '<circle cx="' +
      x +
      '" cy="' +
      y +
      '" r="' +
      (2 + rand() * 4) +
      '" fill="#aad399" opacity=".6"/>';
  }
  s +=
    '<g fill="#addeed" stroke="#95d0dd" stroke-width="2">' +
    path(
      "M470 -8L490 46Q478 91 521 106L551 100Q575 136 605 96L601 70 632 56 645 15 628-8Z",
    ) +
    path(
      "M1020 354Q961 371 936 401T949 475Q946 493 965 508T1012 559ZM-20 562Q26 537 64 561T155 655H-20Z",
    ) +
    "</g>";
  s +=
    '<g fill="#c5e4b7">' +
    path("M539 42q18-24 37-5l-10 16-26 2zM589 67l5 12-15 7-3-14z") +
    "</g>";
  s += '<g fill="none" stroke-linecap="round" stroke-linejoin="round">';
  for (const d of [
    "M-10 155L97 153 258 226 372 315 469 399 611 582 605 660",
    "M-20 540L240 484 499 296 711 225 947 108 1020 60",
    "M-20 89L159 42 314 86 495 185 770 322 1030 457",
    "M690 -5Q669 143 725 186T914 337L1005 328",
    "M270 -6L319 150 473 301 607 338 774 493 819 655",
    "M-5 384L218 379 447 507 717 551 910 634",
    "M360 -5L352 210 274 310 222 423 96 572 107 652",
    "M-10 613L247 585 498 548 778 432 1001 245",
  ])
    s += asphalt(d, 5);
  const lines = [];
  grid.forEach((r, i) =>
    lines.push([
      line([[-30, r[0][1]], ...r, [1040, r.at(-1)[1] + 12]]),
      [0, 2, 4].includes(i) ? 10 : 6,
    ]),
  );
  for (let i = 0; i < grid[0].length; i++) {
    let col = grid.map((r) => r[i]);
    if (i === 4) col = col.slice(1);
    lines.push([
      line([
        ...(i === 4 ? [] : [[col[0][0] - 14, -20]]),
        ...col,
        [col.at(-1)[0] + 6, 690],
      ]),
      [1, 4, 6].includes(i) ? 10 : 6,
    ]);
  }
  for (const [d, w] of lines)
    s += path(d, 'stroke="#dcdad2" stroke-width="' + (w + 2.3) + '"');
  for (const [d, w] of lines)
    s += path(d, 'stroke="#fffefa" stroke-width="' + w + '"');
  const ring =
    "M-10 482Q92 464 181 402L300 306 399 235 514 221 640 204 757 223Q876 248 908 360T1040 521";
  s +=
    asphalt(ring, 12, "#eed4a4", "#fff2cc") +
    path(ring, 'stroke="#fff" stroke-width="2"');
  s += asphalt(
    "M24 663Q170 522 311 482L419 496 536 491 657 474 767 493 882 505Q932 514 1031 580",
    10,
    "#eed4a4",
    "#fff2cc",
  );
  s +=
    '<path d="M768 -20Q730 99 912 170T1037 260" stroke="#cecac5" stroke-width="5"/><path d="M768 -20Q730 99 912 170T1037 260" stroke="#fff" stroke-width="3" stroke-dasharray="6 5"/>';
  s += '</g><g text-anchor="middle" class="districts">';
  for (const [x, y, n] of neighborhoods)
    s +=
      '<text x="' +
      x +
      '" y="' +
      y +
      '" ' +
      (n === "CUBBON PARK" ? 'style="fill:#639365"' : "") +
      ">" +
      n +
      "</text>";
  s +=
    '</g><g class="streetnames"><text x="274" y="364" transform="rotate(-35 274 364)">Kasturba Road</text><text x="538" y="480" transform="rotate(-8 538 480)">Richmond Road</text><text x="655" y="347" transform="rotate(82 655 347)">100 Feet Road</text><text x="543" y="78" style="fill:#4e91a8">Ulsoor Lake</text></g>';
  roads.innerHTML =
    s +
    '<g id="line" fill="none" stroke-linejoin="round" stroke-linecap="round"></g>';
}
let zoom = 1,
  pan = [0, 0],
  drag,
  shifted = false,
  highlight;
function transform() {
  const { clientWidth: w, clientHeight: h } = viewport;
  pan = pan.map((v, i) => Math.max(-(zoom - 1) * [w, h][i], Math.min(0, v)));
  city.style.transform =
    "translate(" + pan[0] + "px," + pan[1] + "px) scale(" + zoom + ")";
  city.style.setProperty("--scale", 1 / zoom);
  $("zoomout").disabled = zoom <= 1;
  $("zoomin").disabled = zoom >= 3;
}
function scale(v, x = viewport.clientWidth / 2, y = viewport.clientHeight / 2) {
  const z = Math.max(1, Math.min(3, v));
  pan = pan.map((n, i) => [x, y][i] - (([x, y][i] - n) * z) / zoom);
  zoom = z;
  transform();
}
$("zoomin").onclick = () => scale(zoom + 0.5);
$("zoomout").onclick = () => scale(zoom - 0.5);
export const reset = () => scale(1);
$("reset").onclick = reset;
viewport.addEventListener("pointerdown", (e) => {
  shifted = false;
  if (zoom > 1 && !e.target.closest("button")) {
    drag = [e.clientX - pan[0], e.clientY - pan[1]];
    viewport.setPointerCapture(e.pointerId);
  }
});
viewport.onpointermove = (e) => {
  if (drag) {
    shifted = true;
    pan = [e.clientX - drag[0], e.clientY - drag[1]];
    transform();
  }
};
viewport.onlostpointercapture = () => (drag = null);
viewport.ondblclick = (e) => {
  if (!e.target.closest("button")) {
    const b = viewport.getBoundingClientRect();
    scale(zoom === 3 ? 1 : zoom + 0.5, e.clientX - b.left, e.clientY - b.top);
  }
};
new ResizeObserver(transform).observe(viewport);
$("layerMenu").innerHTML = ["Riders", "Restaurants", "Street labels"]
  .map(
    (n, i) =>
      '<label><input type="checkbox" data-layer="' +
      i +
      '" checked>' +
      n +
      "</label>",
  )
  .join("");
$("layerMenu").onchange = (e) =>
  city.classList.toggle("hide" + e.target.dataset.layer, !e.target.checked);
function mark(id, point, classes, content, title, select) {
  let el = document.getElementById(id);
  if (!el) {
    el = document.createElement("button");
    el.id = id;
    markers.append(el);
  }
  el.className = "marker " + classes;
  el.style.left = point[0] / 10 + "%";
  el.style.top = point[1] / 6.4 + "%";
  el.title = title;
  el.setAttribute("aria-label", title);
  if (el.source !== content) {
    el.innerHTML = content;
    el.source = content;
  }
  el.onclick = () => {
    if (!shifted) select();
  };
}
export function draw(s, o, choose, inspect) {
  if (!roads.childNodes.length) {
    paint(s.grid);
    transform();
  }
  if (!o) return;

  const key = o.id + o.status + o.rider;
  if (highlight !== key) {
    highlight = key;
    const pathMain = line(o.path);
    const arrows = o.path
      .slice(1)
      .map(([x, y], i) => {
        const [u, v] = o.path[i];
        const angle = (Math.atan2(y - v, x - u) * 180) / Math.PI;
        return (
          '<path d="M-2 -3 1 0 -2 3" stroke="white" stroke-width="2" transform="translate(' +
          (x + u) / 2 +
          " " +
          (y + v) / 2 +
          ") rotate(" +
          angle +
          ')"/>'
        );
      })
      .join("");
    $("line").innerHTML =
      path(pathMain, 'stroke="#fff" stroke-width="11"') +
      path(
        pathMain,
        'stroke="#f54531" stroke-width="6.5" ' +
          (!o.rider ? 'stroke-dasharray="10 9"' : ""),
      ) +
      (o.rider ? arrows : "") +
      (o.status === "READY" && o.pickup.length
        ? path(
            line(o.pickup),
            'stroke="#242a27" stroke-width="5" stroke-dasharray="6 8"',
          )
        : "");
  }
  const place = s.places[o.place];
  mark(
    "home",
    place.xy,
    "destination",
    "<span>" + icon("home") + "</span>",
    place.name + " · Drop-off",
    () => inspect("order", o),
  );
  s.shops.forEach((item, i) =>
    mark(
      "store" + i,
      item.xy,
      "shop " + (i === o.shop ? "selected" : ""),
      "<span>" + icon("store") + "</span>",
      item.name,
      () => inspect("restaurant", i),
    ),
  );
  s.fleet.forEach((r, i) => {
    const active = o.rider === r.id;
    const other = s.orders.find(
      (v) => v.rider === r.id && v.status !== "DELIVERED",
    );
    mark(
      "courier" + i,
      r.xy,
      "courier " + (active ? "selected" : "") + (other ? " working" : ""),
      "<span>" + icon("bike") + "</span>",
      r.name + (other ? " · #" + other.number : " · Available"),
      () =>
        other && !active
          ? choose(other.id)
          : inspect(active ? "order" : "rider", active ? o : r),
    );
  });
}
