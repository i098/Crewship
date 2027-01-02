import { readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";
import { contours } from "d3-contour";
import { forceCollide, forceSimulation, forceX, forceY } from "d3-force";

const here = dirname(fileURLToPath(import.meta.url));
const ids = [...readFileSync(join(here, "../dist/index.html"), "utf8").matchAll(/data-spot="([a-z]+)"/g)].map((m) => m[1]);
const VX0 = -45, VX1 = 19, VZ0 = -33, VZ1 = 33, SCALE = 10;

const element = {
  classList: { add() {}, remove() {}, toggle() {} }, focus() {}, addEventListener() {}, replaceChildren() {}, append() {},
  firstElementChild: { style: {} }, clientWidth: 720, clientHeight: 460, style: { setProperty() {} }, setAttribute() {},
  cloneNode() { return element; }, dispatchEvent() {}, getBoundingClientRect: () => ({ left: 0, top: 0, right: 0, bottom: 0 }),
  getContext: () => ({ setTransform() {}, fillRect() {}, measureText: () => ({ width: 6 }) }),
};
const context = Object.assign(vm.createContext(vm.constants.DONT_CONTEXTIFY), {
  document: { getElementById: () => element, createElement: () => element, querySelector: () => element, documentElement: {},
    addEventListener() {}, fonts: { load: () => Promise.resolve(), ready: Promise.resolve() },
    querySelectorAll: () => ids.map((id) => ({ dataset: { spot: id }, querySelector: () => ({ textContent: id, href: id }) })) },
  matchMedia: () => ({ matches: false, addEventListener() {} }), getComputedStyle: () => ({ getPropertyValue: () => "monospace" }),
  Event: class {}, devicePixelRatio: 1, innerWidth: 720, performance: { now: () => 0 },
  IntersectionObserver: class { observe() {} }, ResizeObserver: class { observe() {} },
  requestAnimationFrame() {}, cancelAnimationFrame() {}, console, window: { harbor: { on: true } }, addEventListener() {}, removeEventListener() {},
});

const probe = `
measure();
(() => {
const START = [me.x, me.z];
function sight(id, x, z) {
  me.x = x; me.z = z; me.eye = floorAt(x, z) + 1.6; face(id); view(0);
  let own = 0, center = 0, centers = 0, close = 0, total = 0;
  for (let j = 0; j < rows; j += 3) {
    castRow(j, seenWorld, seenShip);
    for (let i = 0; i < cols; i++) {
      const c = j * cols + i; total++;
      if (SP[c] === id) own++;
      if (j < rows * 0.7 && D[c] < 3) close++;
      if (j > rows * 0.25 && j < rows * 0.75 && i > cols * 0.3 && i < cols * 0.7) { centers++; if (SP[c] === id) center++; }
    }
  }
  return { own: own / total, center: center / centers, close: close / total };
}
function walkable(id, stand) {
  [me.x, me.z] = START; me.eye = floorAt(...START) + 1.6;
  hook.stands = { [id]: stand }; go(id);
  const found = walkPath.length > 0; walkPath = []; walkTo = null; hook.stands = {};
  return found;
}
function viewpoint(id) {
  const a = anchors[id], found = [];
  for (const r of [3, 3.5, 4, 4.5, 5, 6, 7, 8, 9, 10, 12, 14, 16, 19, 22]) {
    for (let k = 0; k < 24; k++) {
      const x = +(a.x + r * Math.sin(k * Math.PI / 12)).toFixed(2), z = +(a.z - r * Math.cos(k * Math.PI / 12)).toFixed(2), y = floorAt(x, z);
      if (y === null || aboard(x, z) !== !!a.ship || blocked(x, z, y)) continue;
      const s = sight(id, x, z);
      const score = Math.min(s.center, 0.45) * 2 + Math.min(s.own, 0.2) * 3 - Math.max(0, s.own - 0.3) * 4 - s.close * 3 - Math.max(0, 5 - r) * 0.08 - r * 0.004;
      found.push({ stand: [x, z], score, ...s });
    }
  }
  found.sort((p, q) => q.score - p.score);
  return found.find((v) => walkable(id, v.stand)) || found[0];
}
const x0 = -66, z0 = -46, step = 0.5, nx = 232, nz = 212, ground = [], road = [];
for (let j = 0; j < nz; j++) for (let i = 0; i < nx; i++) { ground.push(groundHeight(x0 + i * step, z0 + j * step)); road.push(pathMask(x0 + i * step, z0 + j * step)); }
const solid = (list, boat) => list.filter((s) => !s.thin && !s.hull && s.bb[3] - s.bb[0] <= 40 && s.bb[4] >= 0.5)
  .map((s) => ({ kind: s.blob || s.crown ? "tree" : s.cone ? "cone" : "box", bb: s.bb, boat }));
const hull = [];
for (let z = -20; z <= 20; z += 0.25) { const p = shipProfile(z); if (p) hull.push([z, p[0]]); }
return JSON.stringify({ x0, z0, step, nx, nz, ground, road, hull, SX, shapes: [...solid(world, false), ...solid(ship, true)],
  anchors: Object.fromEntries(ORDER.map((id) => [id, [anchors[id].x, anchors[id].z]])),
  views: Object.fromEntries(ORDER.map((id) => [id, viewpoint(id)])) });
})();
`;
vm.runInContext(readFileSync(join(here, "../public/harbor.js"), "utf8"), context);
const scene = JSON.parse(vm.runInContext(probe, context));
const { x0, z0, step, nx, nz, ground, road, hull, SX, shapes, anchors, views } = scene;

const X = (x) => +((x - VX0) * SCALE).toFixed(1), Y = (z) => +((VZ1 - z) * SCALE).toFixed(1);
const onMap = ([x, y]) => x > -40 && x < 680 && y > -40 && y < 700;
function outline(values, level) {
  let d = "";
  for (const polygon of contours().size([nx, nz]).smooth(true).contour(values, level).coordinates) {
    for (const ring of polygon) {
      const points = ring.map(([a, b]) => [X(x0 + (a - 0.5) * step), Y(z0 + (b - 0.5) * step)]);
      if (!points.some(onMap) && ring.length <= 200) continue;
      const kept = points.map(([x, y]) => [Math.round(Math.max(-60, Math.min(720, x))), Math.round(Math.max(-60, Math.min(740, y)))])
        .filter((p, i, all) => !i || p[0] !== all[i - 1][0] || p[1] !== all[i - 1][1]);
      if (kept.length >= 6) d += `M${kept.map((p) => p.join(" ")).join("L")}Z`;
    }
  }
  return d;
}
const sea = ground.map((v) => (v > 0 ? 0 : 1e9));
for (const pass of [1, -1]) {
  for (let n = 0; n < sea.length; n++) {
    const k = pass > 0 ? n : sea.length - 1 - n, i = k % nx, j = (k / nx) | 0;
    for (const [dx, dy, w] of [[1, 0, 1], [0, 1, 1], [1, 1, Math.SQRT2], [-1, 1, Math.SQRT2]]) {
      for (const s of [1, -1]) {
        const u = i + s * dx, v = j + s * dy;
        if (u >= 0 && v >= 0 && u < nx && v < nz) sea[k] = Math.min(sea[k], sea[v * nx + u] + w);
      }
    }
  }
}
const width = (s) => Math.max(s.bb[3] - s.bb[0], s.bb[5] - s.bb[2]);
const box = ({ bb: [a, , b, c, , d] }) => `M${X(a)} ${Y(d)}H${X(c)}V${Y(b)}H${X(a)}Z`;
const oval = ({ bb: [a, , b, c, , d] }) => {
  const rx = (((c - a) * SCALE) / 2).toFixed(1), ry = (((d - b) * SCALE) / 2).toFixed(1), across = ((c - a) * SCALE).toFixed(1);
  return `M${X(a)} ${Y((b + d) / 2)}a${rx} ${ry} 0 1 0 ${across} 0a${rx} ${ry} 0 1 0 -${across} 0Z`;
};
const shore = shapes.filter((s) => !s.boat);
const sides = hull.map(([z, w]) => [SX - w, z]).concat(hull.map(([z, w]) => [SX + w, z]).reverse());
const pins = Object.entries(anchors).map(([id, [x, z]]) => ({ id, ax: X(x), ay: Y(z), x: X(x), y: Y(z) }));
forceSimulation(pins).force("x", forceX((p) => p.ax).strength(0.18)).force("y", forceY((p) => p.ay).strength(0.3))
  .force("apart", forceCollide(20).strength(1).iterations(8)).stop().tick(500);

const map = {
  view: [0, 0, (VX1 - VX0) * SCALE, (VZ1 - VZ0) * SCALE], origin: [VX0, VZ1], scale: SCALE,
  coast: outline(ground, 0.001), grass: outline(ground, 1.12), road: outline(road, 0.5),
  waves: [0.7, 1.7, 3, 4.7].map((d) => outline(sea.map((v) => -v * step), -d)),
  tree: shore.filter((s) => s.kind === "tree" && width(s) > 0.8).map(oval).join(""),
  rock: shore.filter((s) => s.kind === "cone" && width(s) > 0.8).map(oval).join(""),
  build: shore.filter((s) => s.kind === "box" && width(s) > 1.2 && Math.min(s.bb[3] - s.bb[0], s.bb[5] - s.bb[2]) >= 0.5).map(box).join(""),
  hull: `M${sides.map(([x, z]) => `${X(x)} ${Y(z)}`).join("L")}Z`,
  pins: Object.fromEntries(pins.map((p) => [p.id, [Math.round(p.ax), Math.round(p.ay), Math.round(Math.max(20, Math.min(620, p.x))), Math.round(Math.max(20, Math.min(640, p.y)))]])),
};
const stands = Object.fromEntries(Object.entries(views).map(([id, v]) => [id, v.stand]));
writeFileSync(join(here, "../public/places-map.js"), `export const MAP = ${JSON.stringify(map)};\nexport const STANDS = ${JSON.stringify(stands)};\n`);
console.table(Object.fromEntries(Object.entries(views).map(([id, v]) => [id, { x: v.stand[0], z: v.stand[1], center: +v.center.toFixed(2), own: +v.own.toFixed(2), close: +v.close.toFixed(2) }])));
