const lines = {
  map: "M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15m6-12v15",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  chart: "M4 20v-7m7 7V4m7 16V9",
  out: "M6 18 18 6M6 6h12v12",
  help: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M9 9a3 3 0 1 1 4.5 2.6Q12 12 12 14m0 3v.2",
  pin: "M20 10q0 5-8 12Q4 15 4 10a8 8 0 1 1 16 0M15 10a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  plus: "M12 5v14M5 12h14",
  minus: "M5 12h14",
  layers: "M2 7l10-5 10 5-10 5zm0 5 10 5 10-5M2 17l10 5 10-5",
  down: "M6 9l6 6 6-6",
  right: "m9 6 6 6-6 6",
  arrow: "M3 12h17m-7-7 7 7-7 7",
  target:
    "M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0M12 1v5m0 12v5M1 12h5m12 0h5M14 12a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  search: "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
  filter:
    "M3 7h3m4 0h11M3 17h11m4 0h3M10 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0m8 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0",
  info: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M12 11v5m0-9v.2",
  x: "M5 5l14 14M5 19 19 5",
  store:
    "M4 11v9h16v-9M2 8l2-5h16l2 5q0 5-5 2-3 3-5 0-3 3-5 0-5 3-5-2ZM9 20v-6h6v6M3 8h18",
  home: "M2 11 12 3l10 8m-18-1v11h6v-7h4v7h6V10",
  bike: "M8 17a3 3 0 1 1-6 0 3 3 0 1 1 6 0m14 0a3 3 0 1 1-6 0 3 3 0 1 1 6 0M8 17h5l4-8 2 8M15 5h2l1 4M5 12h5l2 5M3 6h6v4H3z",
  bag: "M4 7h16l1 14H3zM8 10V6a4 4 0 0 1 8 0v4",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  check: "m4 12 5 5L20 6",
  send: "M3 3l18 9-18 9 3-9zM6 12h15",
  bolt: "M14 2 4 14h7l-1 8 10-12h-7z",
  spark: "m10 4 2.5 6 6 2.5-6 2.5-2.5 6-2.5-6-6-2.5 6-2.5zm9-3v6m-3-3h6",
};
export const icon = (key) =>
  '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  lines[key] +
  '"/></svg>';
export const icons = () =>
  document
    .querySelectorAll("[data-icon]")
    .forEach((i) => (i.outerHTML = icon(i.dataset.icon)));

const red = "#ff5941",
  ink = "#222924",
  white = "#fffdf5",
  gold = "#ffbf49",
  green = "#73c798";
const p = (d, c = "none", extra = "") =>
  '<path d="' + d + '" fill="' + c + '" ' + extra + "/>";
const c = (x, y, r, f, extra = "") =>
  '<circle cx="' +
  x +
  '" cy="' +
  y +
  '" r="' +
  r +
  '" fill="' +
  f +
  '" ' +
  extra +
  "/>";
const g = (a, t) => '<g transform="' + t + '">' + a + "</g>";
const svg = (a, w = 2.4) =>
  '<svg viewBox="0 0 100 92" stroke="' +
  ink +
  '" stroke-width="' +
  w +
  '" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
  a +
  "</svg>";
const shadow =
  '<ellipse cx="51" cy="79" rx="34" ry="4" stroke="none" fill="#202720" opacity=".09"/>';
const smile = p("M40 54q5 9 12 0M38 47v2m15-2v2");
const bag =
  p("M24 29l46-3 8 52-58-3z", red) +
  p("M70 26l9 4 9 43-10 5z", "#d83b25") +
  p("M34 36V24c0-19 22-19 22 0v11M44 28v-6c0-13 16-13 16 0v5") +
  c(46, 52, 14, white) +
  smile +
  p("M26 66v4l15 1M61 30h4", "none", 'stroke="#ffad8a"');
const wheel = (x) => c(x, 68, 11, ink) + c(x, 68, 6, white) + c(x, 68, 1, ink);
const scooter =
  wheel(24) +
  wheel(78) +
  p(
    "M9 63q0-17 22-17h12l8 14h9l8-23 8 2-9 28H43q-3-11-16-11-10 0-18 7z",
    green,
  ) +
  p("M65 63q6-18 23-5l-2 5q-9-6-21 0", green) +
  p("M75 53l-5-25-9 1M43 44l-18 1v5h18z", ink) +
  p("M68 29l10-5 2 11-10 1z", gold) +
  p("M7 44V24h23v20z", red) +
  p("M5 21h26v6H5z", white) +
  p("M14 33h7m-7 4h4", "none", 'stroke="white"') +
  p("M40 27q-6 3-7 16h11l8 4-1 10h9l-1-16-14-4", ink) +
  p("M45 22q-9-2-13 17l16 1 1-10 6 5 10-3-1-5-7 1z", green) +
  p("M47 9q12-1 11 12l-4 4-9-2z", "#ffc88e") +
  p("M39 19Q37 5 49 5q8 0 10 9l-9 1-2 6z", red) +
  p("M74 11h8M73 16l6 2M5 54h-3");
const clock =
  p("M44 22V9h14v13M39 8h23v7H39zM68 23l6-6 7 8-7 6", gold) +
  c(51, 50, 31, gold) +
  c(51, 50, 24, white) +
  p("M51 30v4M70 50h-3M51 70v-4M31 50h4M51 37v14l11 4") +
  c(51, 50, 2.5, red) +
  p("M10 36h7M5 46h9M9 56h5");
const receipt =
  p("M27 12h49v66l-6-4-6 4-6-4-6 4-6-4-6 4-6-4-7 4z", "#c4b1ff") +
  p("M37 24h27M37 32h19M37 42h16M37 51h9M37 61h6") +
  c(69, 58, 19, white) +
  p("m60 58 6 6 12-13", "none", 'stroke-width="4"');
const bursts = p("M8 20l6 4m2-13 3 7m69 15 4-3M85 12v9m-4-5h8");
export const statArt = (i) =>
  svg(
    shadow +
      (i === 1 ? "" : bursts) +
      g(
        [bag, scooter, clock, receipt][i],
        "rotate(" + [-7, -4, 8, 8][i] + " 50 45)",
      ),
  );
export const riderArt = svg(
  p("M18 96q4-31 32-31t32 31", red) +
    p("M38 67v-9h22v10q-10 17-22-1", "#d6804d") +
    p(
      "M30 33q-18 1-6 19l5 1q3 15 20 16 20-1 21-17 12 0 9-15l-9-1V18H30Z",
      "#f7ae74",
    ) +
    p("M28 37q12-4 14-13 6 10 29 10V18H26z", ink) +
    p("M24 43Q12 9 44 5q32-5 32 28l-8 10-2-18-34 3-1 15z", red) +
    p("M23 29q10-11 50-6l5 7q-25-5-55 4z", white) +
    p("M37 43v2m21-2v2M45 55q4 4 10-1M48 45l-2 5h3M28 77l8 18m35-18-8 18") +
    p("M31 52q18 4 20 10 13-5 17-11-3 18-18 18T31 52", ink),
);
const leaf = (x, y) =>
  g(
    p("M0 0q-5-12 11-12Q13 0 0 0Z", "#4fa965"),
    "translate(" + x + " " + y + ")",
  );
const toppings = Array.from({ length: 7 }, (_, i) =>
  c(50 + Math.sin(i * 1.9) * 21, 45 + Math.cos(i * 1.9) * 21, 6, "#ec5337"),
).join("");
const pizza =
  c(50, 46, 39, "#d88736") +
  c(50, 45, 34, red) +
  c(50, 45, 31, "#ffdc89") +
  toppings +
  leaf(46, 47) +
  leaf(56, 72) +
  leaf(24, 43) +
  p("M57 9 43 82M13 38l74 14M28 14l44 62", "none", 'opacity=".35"');
const bun =
  p("M15 60h70q0 19-17 19H31Q16 78 15 60", gold) +
  p("M14 51h72q5 12-9 13H21q-12-1-7-13", "#9a452e") +
  p("M14 46h73L61 61l-10-8-21 5z", "#ffcf34") +
  p(
    "M13 43q-3-14 14-7h49q22-3 11 10l-7-1q-8 11-15-1-10 12-20 0-8 9-16 1-11 8-16-2",
    "#74c04a",
  ) +
  p("M16 37C16 3 84 2 84 37Z", "#ffb956") +
  p(
    "M35 24l3-2m9 7 2-2m12-5 2 1m6 6 2 1M49 18l3-1",
    "none",
    'stroke="' + white + '" stroke-width="3"',
  );
const bowl = (color, contents) =>
  c(50, 48, 36, white) +
  c(50, 48, 30, color) +
  contents +
  leaf(53, 48) +
  leaf(43, 50) +
  leaf(35, 41);
const noodles =
  p("M10 44Q9 26 41 26t47 18z", "#e3a536") +
  p(
    "M19 42q4-16 11-2t9-2 9-2 10 0 9 3 13-2M56 30 81 7M62 31 90 14",
    "none",
    'stroke-width="4"',
  ) +
  p("M8 42h84q-5 34-42 34T8 42", red) +
  p("M12 51h76m-54 25v6h32v-6", white) +
  leaf(29, 37);
const rice = Array.from({ length: 29 }, (_, i) =>
  p(
    "M" +
      (50 + Math.sin(i * 4) * Math.sqrt(i) * 4.8) +
      " " +
      (48 + Math.cos(i * 4) * Math.sqrt(i) * 4.8) +
      "l3 2",
    "none",
    'stroke="' + (i % 2 ? white : "#d48621") + '" stroke-width="3"',
  ),
).join("");
const salad = bowl(
  green,
  c(36, 60, 9, red) +
    c(65, 41, 11, white) +
    c(65, 41, 6, gold) +
    c(41, 30, 8, red) +
    c(60, 64, 8, "#c0dc52"),
);
const dosa =
  c(50, 46, 37, white) +
  c(68, 57, 12, "#ef7c2a") +
  c(48, 69, 10, green) +
  g(
    p("M11 37h74v20H11Z", gold) +
      c(15, 47, 11, "#d28842") +
      p("M33 39v14m26-13v14"),
    "rotate(-31 50 46)",
  );
const dishes = [pizza, bun, noodles, bowl("#ffc95f", rice), salad, dosa];
export const dish = (i) =>
  '<span class="dish d' + i + '">' + svg(dishes[i], 2.3) + "</span>";
