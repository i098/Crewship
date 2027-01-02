// Crewship harbor: a first-person 3D scene ray cast into a grid of text.
// Plain JavaScript, no dependencies. The world combines solids with island and sea height fields.
// The ship's solids use a frame that bobs and rolls at the dock.
// The page runs the scene. Worker copies of this file (see Ray workers) have no document: they build the same world
// and cast rows of the grid for the page.
const PAGE = typeof document !== "undefined";
const stage = PAGE && document.getElementById("stage");
const canvas = PAGE && document.getElementById("scene");
const ctx = PAGE && canvas.getContext("2d");
const card = PAGE && document.getElementById("card");
const menu = PAGE && document.getElementById("menu");
const settings = PAGE && document.getElementById("settings");
const preferences = { graphics: "auto", motion: "system" };
let exploring = false, frameRequest = 0;
function storageFailed() {
  document.getElementById("save-status").textContent = "Settings apply for this visit but cannot be saved.";
}
if (PAGE) {
  try {
    const saved = JSON.parse(localStorage.getItem("harbor-settings"));
    if (["auto", "low", "high"].includes(saved?.graphics)) preferences.graphics = saved.graphics;
    if (["system", "reduce", "full"].includes(saved?.motion)) preferences.motion = saved.motion;
  } catch (error) { if (!(error instanceof SyntaxError)) storageFailed(); }
  stage.hidden = false;
}
const pad = PAGE && document.getElementById("pad");
const knob = PAGE && pad.firstElementChild;
// A ray worker takes reduced motion from the page with each frame.
const systemMotion = PAGE ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
const reduced = { matches: preferences.motion === "reduce" || (preferences.motion === "system" && systemMotion.matches) };
const touchFirst = PAGE ? matchMedia("(pointer: coarse)") : { matches: false };
// The intro keeps the camera and canvas at their final size. Ray workers only cast after it.
let introStart = null, introProgress = 1;
function finishIntro() {
  introProgress = 1;
  stage.classList.remove("loading");
  dirty = true;
  for (const event of ["keydown", "pointerdown", "touchstart", "click", "wheel"]) removeEventListener(event, finishIntro, true);
}

// One-time hint that browser zoom changes the detail (measure() reads innerWidth and devicePixelRatio). Keyboards only:
// a phone has no Cmd or Ctrl. It shows once, then a stored flag keeps it away; a click hides it, and CSS fades it after 14 s.
const zoomHint = PAGE && document.getElementById("zoomhint");
if (PAGE && !touchFirst.matches) {
  let seen = null;
  try { seen = localStorage.getItem("harbor-zoom-hint"); } catch { /* blocked storage: shows every visit */ }
  if (!seen) {
    zoomHint.hidden = false;
    zoomHint.onclick = () => { zoomHint.hidden = true; };
    try { localStorage.setItem("harbor-zoom-hint", "seen"); } catch { /* not remembered */ }
  }
}

// The features come from the plain list, so the scene and the list never disagree. A ray worker gets their ids from the
// page as its worker name.
const spots = {};
if (PAGE) {
  for (const li of document.querySelectorAll("#manifest li[data-spot]")) {
    const a = li.querySelector("a");
    spots[li.dataset.spot] = { title: a.textContent, href: a.href, body: li.querySelector("p"), doc: "doc" in li.dataset };
  }
} else for (const id of JSON.parse(name)) spots[id] = {};

// ---- World -------------------------------------------------------------------------------
const SX = -2.4; // ship centre line (x) and roll axis
const DECK = 2; // deck height in the ship frame
// The scene's one wind: the unit direction it blows toward on the ground plan (x, z). The sails belly before it, the
// flag and pennants stream along it, and the tall grass and the trees bend with it.
const WIND = { x: -0.92, z: 0.39, force: 1 }; // force scales how hard the wind moves the moored ship
const world = [];
const ship = [];
const room = [];
const cabinRoom = [];
const gunDeck = [];
let interior = null; // the room you are inside (HOUSE, CABIN or GUN_DECK), or null outdoors

function solid(list, planes, bb, mat, o) {
  const P = [];
  for (const [nx, ny, nz, px, py, pz] of planes) {
    const l = Math.hypot(nx, ny, nz);
    P.push(nx / l, ny / l, nz / l, (nx * px + ny * py + nz * pz) / l);
  }
  const s = { id: world.length + ship.length + room.length + cabinRoom.length + gunDeck.length + 1, P: new Float64Array(P), bb, mat, spot: null, solid: true, tex: null, ...o };
  list.push(s);
  return s;
}
function box(list, x0, y0, z0, x1, y1, z1, mat, o) {
  return solid(list, [[1, 0, 0, x1, 0, 0], [-1, 0, 0, x0, 0, 0], [0, 1, 0, 0, y1, 0],
    [0, -1, 0, 0, y0, 0], [0, 0, 1, 0, 0, z1], [0, 0, -1, 0, 0, z0]], [x0, y0, z0, x1, y1, z1], mat, o);
}
// A round column around a vertical axis, tapered from r0 at y0 to r1 at y1: masts, barrels, the lighthouse.
// Rays hit the true cone (smooth normals); the eight planes only serve the walking test and the culling box.
function column(list, cx, cz, r0, r1, y0, y1, mat, o) {
  const pl = [[0, 1, 0, 0, y1, 0], [0, -1, 0, 0, y0, 0]];
  const slope = (r0 - r1) / (y1 - y0);
  for (let i = 0; i < 8; i++) {
    const a = (i + 0.5) * Math.PI / 4, c = Math.cos(a), s = Math.sin(a);
    pl.push([c, slope, s, cx + c * r0, y0, cz + s * r0]);
  }
  const r = Math.max(r0, r1) * 1.09, b = (r1 - r0) / (y1 - y0);
  return solid(list, pl, [cx - r, y0, cz - r, cx + r, y1, cz + r], mat, { cone: [cx, cz, r0 - b * y0, b, y0, y1, r0, r1], ...o });
}
// An ellipsoid: rocks, pebbles, a palm's heart. Rays hit the true surface; the box planes serve walking and culling.
function blob(list, cx, cy, cz, rx, ry, rz, mat, o) {
  const s = box(list, cx - rx, cy - ry, cz - rz, cx + rx, cy + ry, cz + rz, mat, o);
  s.blob = [cx, cy, cz, rx, ry, rz];
  return s;
}
function disc(list, cx, cy, cz, r, d, mat, o) {
  const pl = [[0, 0, 1, 0, 0, cz + d / 2], [0, 0, -1, 0, 0, cz - d / 2]];
  for (let i = 0; i < 8; i++) {
    const a = (i + 0.5) * Math.PI / 4, c = Math.cos(a), s = Math.sin(a);
    pl.push([c, s, 0, cx + c * r, cy + s * r, cz]);
  }
  return solid(list, pl, [cx - r * 1.09, cy - r * 1.09, cz - d / 2, cx + r * 1.09, cy + r * 1.09, cz + d / 2], mat, o);
}
// A round bar along the x axis (axis 0: gun barrels) or the z axis (axis 2: wheels) from u0 to u1, radius r0 at u0
// and r1 at u1, its axis through (p, q): (y, z) along x, (x, y) along z. Rays hit the true cone (barEntry).
function bar(list, axis, p, q, u0, u1, r0, r1, mat, o) {
  const b = (r1 - r0) / (u1 - u0), r = Math.max(r0, r1);
  const bb = axis ? [p - r, q - r, u0, p + r, q + r, u1] : [u0, p - r, q - r, u1, p + r, q + r];
  return solid(list, [], bb, mat, { bar: [p, q, r0 - b * u0, b, u0, u1, r0, r1], axis, ...o });
}

// Rope or spar from a to b: a box of half-width r aligned with the segment.
function beam(list, a, b, mat, o = {}, r = 0.03) {
  const unit = (p) => { const l = Math.hypot(...p); return p.map((c) => c / l); };
  const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
  const u = unit(b.map((c, i) => c - a[i]));
  const v = unit(cross(u, Math.abs(u[1]) < 0.9 ? [0, 1, 0] : [1, 0, 0])), w = cross(u, v);
  const side = (n, s) => [...n.map((c) => c * s), ...a.map((c, i) => c + n[i] * s * r)];
  const planes = [[...u.map((c) => -c), ...a], [...u, ...b], side(v, 1), side(v, -1), side(w, 1), side(w, -1)];
  const bb = [...a.map((c, i) => Math.min(c, b[i]) - r), ...a.map((c, i) => Math.max(c, b[i]) + r)];
  return solid(list, planes, bb, mat, { solid: false, thin: true, ...o });
}
// Cloth hangs from `at`: u runs along the level unit (cu, su), v runs down, and the cloth stands out clothDepth along
// the level normal (-su, cu). size is [u0, u1, v1, w0, w1]: rays search the box that holds every shape the cloth takes,
// and clothInside trims that to the cloth's outline. shape sets half, the cloth's half width (a flag's length); the
// wind's belly and its resting value, base; how far the foot sags (sag, of v1) and the leeches bow out (bow, of half);
// or a flag's ripple and its phase. Every cloth has the same fields, so the ray tests stay monomorphic.
function cloth(list, at, cu, su, [u0, u1, v1, w0, w1], shape, mat, o) {
  const xs = [], zs = [];
  for (const u of [u0, u1]) for (const w of [w0, w1]) { xs.push(at[0] + u * cu - w * su); zs.push(at[2] + u * su + w * cu); }
  const s = box(list, Math.min(...xs), at[1] - v1, Math.min(...zs), Math.max(...xs), at[1], Math.max(...zs), mat, { solid: false, thin: true, ...o });
  s.cloth = { at, cu, su, u0, u1, v1, w0, w1, half: shape.half, ku: 1 / shape.half, kv: 1 / v1, base: 0, belly: 0, sag: 0, bow: 0,
    ripple: 0, phase: 0, ...shape };
  return s.cloth;
}
// How far cloth k stands out at (u, v): a polynomial belly, deepest low across the middle and shallower toward the
// corners, or a ripple that grows toward a flag's fly. Rays evaluate it often, so the belly uses products, not
// quotients or Math.sin.
function clothDepth(k, u, v) {
  const a = u * k.ku, b = v * k.kv;
  if (k.ripple) return k.ripple * a * Math.sin(u * 2.4 + v * 0.5 - k.phase);
  return k.belly * (Math.max(0, 1 - a * a) * b * (2.6 - 1.8 * b) + 0.3 * b * b);
}
// The change of clothDepth along u and along v, in SLOPE.
const SLOPE = new Float64Array(2);
function clothSlope(k, u, v) {
  const a = u * k.ku, b = v * k.kv, across = Math.max(0, 1 - a * a);
  if (k.ripple) {
    const p = u * 2.4 + v * 0.5 - k.phase, c = Math.cos(p);
    SLOPE[0] = k.ripple * k.ku * (Math.sin(p) + 2.4 * u * c); SLOPE[1] = k.ripple * k.ku * 0.5 * u * c;
    return;
  }
  SLOPE[0] = across > 0 ? -2 * a * b * (2.6 - 1.8 * b) * k.belly * k.ku : 0;
  SLOPE[1] = (across * (2.6 - 3.6 * b) + 0.6 * b) * k.belly * k.kv;
}
// How far down cloth k reaches at u: a sail's foot sags in an arc between its corners.
function clothFoot(k, u) {
  const a = u * k.ku;
  return k.v1 * (1 - k.sag * a * a);
}
// Is (u, v) on cloth k? Above the foot, and within the leeches, which bow out between the head and the corners; a
// flag's fly edge waves instead.
function clothInside(k, u, v) {
  const a = u * k.ku, c = Math.min(1, v * k.kv / (1 - k.sag));
  if (k.ripple) return a <= 0.9 + 0.1 * Math.sin(v * 5 - k.phase);
  return v <= clothFoot(k, u) && Math.abs(a) <= 1 + k.bow * 4 * c * (1 - c);
}
// The point of cloth k at (u, v), written into p.
function clothPoint(k, u, v, p = [0, 0, 0]) {
  const w = clothDepth(k, u, v);
  p[0] = k.at[0] + u * k.cu - w * k.su; p[1] = k.at[1] - v; p[2] = k.at[2] + u * k.su + w * k.cu;
  return p;
}
// A 3x5 pixel font for the painted signs.
const FONT = { A: "010101111101101", B: "110101110101110", C: "011100100100011", D: "110101101101110", E: "111100110100111",
  H: "101101111101101", I: "111010010010111", O: "010101101101010", P: "110101110100100",
  R: "110101110101101", S: "011100010001110", W: "101101101111101" };
// Paints `text` inside the rectangle [u0,u1] x [v0,v1] of a face, u running left to right as seen from the front.
function painted(text, u0, u1, v0, v1) {
  const cols = text.length * 4 - 1;
  const px = Math.min((u1 - u0) / cols, (v1 - v0) / 5);
  const left = (u0 + u1 - cols * px) / 2, top = (v0 + v1 + 5 * px) / 2;
  return (x, y) => {
    const c = Math.floor((x - left) / px), r = Math.floor((top - y) / px);
    if (c < 0 || r < 0 || c >= cols || r > 4 || c % 4 === 3) return false;
    return FONT[text[(c / 4) | 0]][r * 3 + (c % 4)] === "1";
  };
}
const hash = (a, b) => { const h = Math.sin(a * 127.1 + b * 311.7) * 43758.5453; return h - Math.floor(h); };
const smooth = (t) => (t <= 0 ? 0 : t >= 1 ? 1 : t * t * (3 - 2 * t));
// An integer hash of a lattice point in [0, 2^32): cheap, and free of the sine hash's patterns at large inputs.
function latticeBits(i, j) {
  let h = Math.imul(i, 0x27d4eb2d) ^ Math.imul(j, 0x165667b1);
  h = Math.imul(h ^ (h >>> 15), 0x85ebca6b);
  h = Math.imul(h ^ (h >>> 13), 0xc2b2ae35);
  return (h ^ (h >>> 16)) >>> 0;
}
// Smooth value noise in [0, 1): no edges, and it changes by at most 1.5 per lattice step along either axis.
function noise(x, z) {
  const i = Math.floor(x), j = Math.floor(z), u = smooth(x - i), w = smooth(z - j);
  const a = latticeBits(i, j), b = latticeBits(i + 1, j), c = latticeBits(i, j + 1), d = latticeBits(i + 1, j + 1);
  return (a + (b - a) * u + (c - a) * w + (a - b - c + d) * u * w) / 4294967296;
}
// Random bits for each 2 cm of ground, less than a character cell even at your feet: they dither material edges
// and pick grass blades, so no ground texture holds still over a square.
const specks = (x, z) => latticeBits(Math.floor(x * 50), Math.floor(z * 50));
// Ground-plan tiles: a Map from tile key to the things that reach the tile, so a point checks only those near it;
// NONE stands in for an empty tile.
const NONE = [];
function tileKey(size, x, z) {
  return Math.floor(x / size) * 1000 + Math.floor(z / size);
}
function fileByTile(grid, size, x0, z0, x1, z1, item) {
  for (let i = Math.floor(x0 / size); i <= Math.floor(x1 / size); i++) {
    for (let k = Math.floor(z0 / size); k <= Math.floor(z1 / size); k++) {
      const key = i * 1000 + k;
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(item);
    }
  }
}

// Harbor: quay, breakwater, the dock and what stands on them.
// The walk graph: junctions and the links between them, which the mini map walks you along (deck, gangway, dock,
// then the island roads below, whose curves add the points between the junctions). Detours use the junctions only.
const NODES = [[-0.3, -6], [-0.3, -1.2], [0.3, 5.5], [1.9, -1.2], [4.2, -1.2], [5, 13.5], [5, 19.6], [7.1, 24.6], [-5, 19.6],
  [-16, 19.6], [-28, 19.6], [-30, 10], [-30, -14], [14, 19.6], [20, 19.6], [7.1, 21.7]];
const JUNCTIONS = NODES.length, LINKS = [[0, 1], [1, 2], [1, 3], [3, 4], [4, 5]];
// Island roads: worn dirt curving through control points [x, z, half width]; a junction also names its node.
// A cart road runs from the dock head to the plaza and along the quay; footpaths go on to the breakwater and
// loop over the hill behind the town.
const junction = (n, w) => [...NODES[n], w, n];
const WAYS = [
  [junction(5, 1.2), [4.3, 16.6, 1.25], junction(6, 1.3)],
  [junction(6, 1.3), [6.4, 20.5, 1.2], junction(15, 1.15), junction(7, 1.1)],
  [junction(6, 1.3), [9.5, 19.1, 1.15], junction(13, 0.95), [17.5, 18.9, 0.75], junction(14, 0.6)],
  [junction(6, 1.3), [0.5, 19.1, 1.2], junction(8, 1.1), [-10.5, 18.9, 0.9], junction(9, 0.7), [-22, 18.7, 0.62],
    junction(10, 0.6), [-31.2, 15.2, 0.6], junction(11, 0.6), [-29.6, 5.5, 0.6], [-31.8, 1.5, 0.6], [-31, -4, 0.6],
    [-29.4, -9, 0.6], junction(12, 0.6)],
  [junction(10, 0.6), [-31.5, 25, 0.55], [-34.5, 30.5, 0.55], [-34.8, 35.8, 0.55], [-30.5, 39.6, 0.55],
    [-24.4, 38.6, 0.55], [-20, 33.8, 0.55], [-18.8, 27.5, 0.55], [-17.6, 23, 0.6], junction(9, 0.7)],
];
// The point a fraction t along span i of a way: Catmull-Rom, so the curve passes every control point smoothly.
function wayPoint(P, i, t) {
  const a = P[Math.max(0, i - 1)], b = P[i], c = P[i + 1], d = P[Math.min(P.length - 1, i + 2)], t2 = t * t, t3 = t2 * t;
  return [0, 1, 2].map((k) => b[k] + 0.5 * ((c[k] - a[k]) * t + (2 * a[k] - 5 * b[k] + 4 * c[k] - d[k]) * t2 + (3 * b[k] - a[k] - 3 * c[k] + d[k]) * t3));
}
// Points about `step` metres apart along a way, its control points included.
function wayPoints(P, step) {
  const points = [];
  for (let i = 0; i + 1 < P.length; i++) {
    const n = Math.ceil(Math.hypot(P[i + 1][0] - P[i][0], P[i + 1][1] - P[i][1]) / step);
    for (let j = 0; j < n; j++) points.push(j ? wayPoint(P, i, j / n) : P[i]);
  }
  return [...points, P[P.length - 1]];
}
// Map walks follow the curves: points 2.5 m apart join the walk graph between the junctions.
for (const way of WAYS) {
  let last = -1;
  for (const p of wayPoints(way, 2.5)) {
    const n = p.length > 3 ? p[3] : NODES.push([p[0], p[1]]) - 1;
    if (last >= 0) LINKS.push([last, n]);
    last = n;
  }
}
// The drawn roads: segments [ax, az, bx, bz, half width at a, at b] about 0.8 m long, filed by 2 m tile in reach of
// the ground up to 3 m outside them.
const WAYGRID = new Map();
for (const way of WAYS) {
  const points = wayPoints(way, 0.8);
  for (let i = 1; i < points.length; i++) {
    const [ax, az, aw] = points[i - 1], [bx, bz, bw] = points[i], reach = Math.max(aw, bw) + 3;
    fileByTile(WAYGRID, 2, Math.min(ax, bx) - reach, Math.min(az, bz) - reach, Math.max(ax, bx) + reach, Math.max(az, bz) + reach, [ax, az, bx, bz, aw, bw]);
  }
}
// The road whose edge is nearest (x, z), from the segments: [distance to its centre line, its half width there].
function wayAt(x, z) {
  let edge = Infinity, d = Infinity, w = 0;
  for (const [ax, az, bx, bz, aw, bw] of WAYGRID.get(tileKey(2, x, z)) || NONE) {
    const dx = bx - ax, dz = bz - az, t = Math.max(0, Math.min(1, ((x - ax) * dx + (z - az) * dz) / (dx * dx + dz * dz)));
    const ex = x - ax - t * dx, ez = z - az - t * dz, dist = Math.sqrt(ex * ex + ez * ez), half = aw + (bw - aw) * t;
    if (dist - half < edge) { edge = dist - half; d = dist; w = half; }
  }
  return [d, w];
}
// The same, sampled every 0.5 m once and read back bilinear (9 m and 0 more than 3 m outside every road) into the
// shared pair WAY: the renderer asks for every ground cell, and a grid read costs less than the segments.
const WG = 2, WGW = 130 * WG + 1, WGH = 110 * WG + 1, WAY_CENTRE = new Float32Array(WGW * WGH), WAY_HALF = new Float32Array(WGW * WGH), WAY = [0, 0];
function fillWays() {
  for (let k = 0; k < WGH; k++) {
    for (let i = 0; i < WGW; i++) {
      const [d, w] = wayAt(HX0 + i / WG, HZ0 + k / WG), near = d < w + 3;
      WAY_CENTRE[k * WGW + i] = near ? d : 9; WAY_HALF[k * WGW + i] = near ? w : 0;
    }
  }
}
function wayNear(x, z) {
  const u = (x - HX0) * WG, v = (z - HZ0) * WG;
  WAY[0] = bilinear(WAY_CENTRE, WGW, WGH, u, v, 9); WAY[1] = bilinear(WAY_HALF, WGW, WGH, u, v, 0);
  return WAY;
}
// How much road covers the ground: 1 on it, 0 off it, over a soft edge that wanders by about 10 cm.
function pathCover(x, z, d, w) {
  return d > w + 0.5 ? 0 : smooth((w - d) / 0.3 + 0.5 + 0.8 * (noise(x * 1.3, z * 1.3) - 0.5));
}
function pathMask(x, z) {
  const way = wayNear(x, z);
  return pathCover(x, z, way[0], way[1]);
}
// Staggered paving joints and individually divided stones around the round plaza.
function plazaCurb(x, z) {
  return (Math.atan2(z - 24.6, x - 5) + Math.PI) * 12 % 1 < 0.12 ? "t:" : "s=";
}
function plazaStone(x, z) {
  const row = Math.floor((z + 99) / 0.9), u = x + 99 + (row % 2) * 0.6;
  if (u % 1.2 < 0.09) return "s|";
  if ((z + 99) % 0.9 < 0.075) return "s-";
  return hash(Math.floor(u / 1.2), row) < 0.3 ? "t," : "t.";
}
function plazaPaving(x, z, radius) {
  return radius > 2.96 ? plazaCurb(x, z) : plazaStone(x, z);
}
// Island ground as material and glyph: the tiled plaza, worn dirt roads whose soft edges are dithered into the
// grass, and grass with a few flowers and stones elsewhere.
function ground(x, y, z, nx, ny, r) {
  if (ny < 0.5) return null;
  const plaza = Math.sqrt((x - 5) * (x - 5) + (z - 24.6) * (z - 24.6));
  if (plaza < 3.2) return plazaPaving(x, z, plaza);
  const way = wayNear(x, z), d = way[0], w = way[1];
  if (pathCover(x, z, d, w) > r) return dirt(x, z, d, w);
  return flower(x, z) || grass(x, y, z);
}
// Packed dirt, paler where dust gathers, with two faint wheel ruts. textureColor keeps these glyphs over a pale
// floor, so roads read as worn paths in the dark; the ruts are sparser glyphs in the same colour, so a row of
// road stays one text run.
function dirt(x, z, d, w) {
  const r = (specks(x, z) >>> 20) / 4096;
  if (Math.abs(d / w - 0.55) < 0.07 + 0.06 * tint(x, z)) return r < 0.45 ? "o " : "o.";
  return r < 0.5 ? "o:" : r < 0.8 ? "o;" : "o'";
}
// Small round flowers and speckled earth with irregular edges, at most one patch in each half-metre cell.
function flower(x, z) {
  const cx = Math.floor(x * 2), cz = Math.floor(z * 2), h = latticeBits(cx, cz) / 4294967296, fx = x * 2 - cx - 0.5, fz = z * 2 - cz - 0.5;
  if (h < 0.025 && fx * fx + fz * fz < 0.0324) return ["r*", "b*", "s*"][Math.floor(h * 120)];
  if (h >= 0.025 && h < 0.13) {
    const dx = fx + 0.2 - h * 3, dz = fz + 0.2 - (latticeBits(cz, cx) / 4294967296) * 0.4, r = (specks(x, z) >>> 20) / 4096;
    if (dx * dx * 1.6 + dz * dz < (0.025 + h * 0.2) * (0.6 + 0.8 * r)) return h < 0.08 ? r < 0.5 ? "n," : r < 0.8 ? "n." : "n_" : "G'";
  }
  return null;
}
// A smooth tint about 30 cm across: it shifts each green's boundary and the wheel ruts a little, so patches blend
// with a ragged edge, without breaking every text run into single cells.
const tint = (x, z) => noise(x * 3.1 + 17.3, z * 3.1 - 5.9);
// Grass in three greens that drift over a few metres, mostly the middle green, paler up hills and darker in hollows.
// Each green dithers into the next over a few centimetres; shadeLitSolid draws mostly short marks with sparse tall blades.
function grass(x, y, z) {
  const v = 0.75 * noise(x * 0.55, z * 0.55) + 0.25 * tint(x, z) + (y - 1.2) * 0.07 + (((specks(x, z) >>> 8) & 63) / 63 - 0.5) * 0.08;
  return v < 0.3 ? "M'" : v < 0.72 ? "g'" : "G'";
}
// The island is one height field: a plateau at 1.2 m whose edges slope down through sand beaches into the sea
// all the way round, with a wobbly coastline, and a steep stone harbour wall only where the dock needs deep water.
// Rolling hills rise from the plateau inland.
// Signed distance from (x, z) to a rounded rectangle; Math.sqrt, not Math.hypot, as it runs many times per ray.
function roundedBox(x, z, cx, cz, hx, hz, r) {
  const qx = Math.abs(x - cx) - hx + r, qz = Math.abs(z - cz) - hz + r, ox = Math.max(qx, 0), oz = Math.max(qz, 0);
  return Math.sqrt(ox * ox + oz * oz) + Math.min(Math.max(qx, qz), 0) - r;
}
function landDistance(x, z) {
  return Math.min(roundedBox(x, z, -8, 31, 53, 23, 12), roundedBox(x, z, -36, -11, 16, 31, 9)) + 0.6 * Math.sin(x * 0.19 + z * 0.07) + 0.45 * Math.sin(z * 0.23 - x * 0.13);
}
const wallBlend = (x) => smooth((x + 8) / 1.5) * smooth((9 - x) / 1.5);
// The plateau, beaches and harbour wall, without the hills.
function shoreY(x, z, land = landDistance(x, z)) {
  const h = 1.2 - 2.8 * smooth((land + 6) / 7.5);
  const wall = wallBlend(x), wallY = 1.2 - (14 - z) * 1.6;
  return Math.max(-1.6, wall > 0 && wallY < h ? h + (wallY - h) * wall : h);
}
function terrainY(x, z) {
  const land = landDistance(x, z);
  return shoreY(x, z, land) + relief(x, z, land);
}
// The ground grids cover x from HX0 and z from HZ0, 130 m by 110 m. Bilinear sample of a row-major grid at
// fractional index (u, w), or `outside` beyond its edge.
const HX0 = -70, HZ0 = -50, SW = 131, SH = 111;
function bilinear(grid, width, height, u, w, outside) {
  const i = Math.floor(u), k = Math.floor(w);
  if (i < 0 || k < 0 || i >= width - 1 || k >= height - 1) return outside;
  return lerpCell(grid, width, k * width + i, u - i, w - k);
}
// The grid cell whose first corner is at index p, read at fractions (fu, fw) of its width and depth.
const lerpCell = (grid, width, p, fu, fw) => (grid[p] * (1 - fu) + grid[p + 1] * fu) * (1 - fw) + (grid[p + width] * (1 - fu) + grid[p + width + 1] * fu) * fw;
// Relief stays off what stands on the plateau: buildings, the plaza, lamps, trees, fences and signs keep their
// footing, and the ground rises back into the hills over SEAT_BLEND metres. The blend is sampled on a 1 m grid
// once the scenery stands, so a ground height needs no search.
const SEAT_PAD = 0.3, SEAT_BLEND = 5;
let seatBlend = null;
function seatGrid() {
  const tiles = new Map(), reach = SEAT_PAD + SEAT_BLEND, grid = new Float32Array(SW * SH);
  for (const { bb: b } of world) {
    if (b[1] >= 0.9 && b[1] <= 1.5 && shoreY((b[0] + b[3]) / 2, (b[2] + b[5]) / 2) > 1.15) fileByTile(tiles, 4, b[0] - reach, b[2] - reach, b[3] + reach, b[5] + reach, b);
  }
  for (let k = 0; k < SH; k++) for (let i = 0; i < SW; i++) grid[k * SW + i] = smooth((seatDistance(tiles, HX0 + i, HZ0 + k) - SEAT_PAD) / SEAT_BLEND);
  return grid;
}
function seatDistance(tiles, x, z) {
  let d2 = Infinity;
  for (const b of tiles.get(tileKey(4, x, z)) || NONE) {
    const ex = Math.max(b[0] - x, 0, x - b[3]), ez = Math.max(b[2] - z, 0, z - b[5]);
    d2 = Math.min(d2, ex * ex + ez * ez);
  }
  return Math.sqrt(d2);
}
function unseated(x, z) {
  seatBlend ??= seatGrid();
  return bilinear(seatBlend, SW, SH, x - HX0, z - HZ0, 1);
}
// Rolling hills from two octaves of value noise: up to 6 m high inland and behind the town, a swell of up to
// 0.6 m in the town, none on the beaches.
const hills = (x, z) => 0.72 * noise(x / 24, z / 24) + 0.28 * noise(x / 12 + 7.3, z / 12 - 3.1);
const townDistance = (x, z) => roundedBox(x, z, -2, 22, 26, 8, 4);
const hillScale = (town, z) => (0.6 + 5.4 * smooth((town - 1) / 14)) * (0.3 + 0.7 * smooth((z - 4) / 14));
const inland = (land) => smooth((-land - 5) / 12);
function relief(x, z, land) {
  const fade = inland(land);
  return fade && fade * hills(x, z) * hillScale(townDistance(x, z), z) * unseated(x, z);
}
// The lowest and highest relief within r of (x, z). The ramps only grow with townDistance, z and -landDistance,
// which change by at most 1, 1 and 1.25 per metre; the noise changes by at most 0.12 per metre, and the bilinear
// seat blend by at most sqrt(2) times its smoothstep's slope. TOP is the highest the ground can be.
const TOP = 1.2 + 6, SEAT_CHANGE = Math.SQRT2 * 1.5 / SEAT_BLEND;
function reliefRange(x, z, r) {
  const town = townDistance(x, z), land = landDistance(x, z), h = hills(x, z), u = unseated(x, z);
  const low = hillScale(town - r, z - r) * inland(land + 1.25 * r) * Math.max(0, h - 0.12 * r) * Math.max(0, u - SEAT_CHANGE * r);
  const high = hillScale(town + r, z + r) * inland(land - 1.25 * r) * Math.min(1, h + 0.12 * r) * Math.min(1, u + SEAT_CHANGE * r);
  return [low, high];
}
// The ray march, the shoreline and the water depth read the island from a 0.25 m height grid, filled once the
// scenery stands. Each 2 m tile also keeps its highest point, so rays skip the air above the ground.
const HG = 4, HW = 130 * HG + 1, HH = 110 * HG + 1, HEIGHTS = new Float32Array(HW * HH);
const PEAK_TILE = 2, PW = Math.ceil(130 / PEAK_TILE), PH = Math.ceil(110 / PEAK_TILE), PEAKS = new Float32Array(PW * PH);
function fillGround() {
  for (let k = 0; k < HH; k++) for (let i = 0; i < HW; i++) HEIGHTS[k * HW + i] = terrainY(HX0 + i / HG, HZ0 + k / HG);
  for (let tk = 0; tk < PH; tk++) for (let ti = 0; ti < PW; ti++) PEAKS[tk * PW + ti] = tilePeak(ti, tk);
  fillWays();
}
// The highest grid point of a tile, edges included: the bilinear ground between them is never higher.
function tilePeak(ti, tk) {
  const s = PEAK_TILE * HG;
  let top = -1.6;
  for (let k = tk * s; k <= Math.min(HH - 1, tk * s + s); k++) {
    for (let i = ti * s; i <= Math.min(HW - 1, ti * s + s); i++) top = Math.max(top, HEIGHTS[k * HW + i]);
  }
  return top;
}
// Ground queries for what grows on the island: height, slope (the rise per metre) and pathMask's road cover.
function groundHeight(x, z) {
  return bilinear(HEIGHTS, HW, HH, (x - HX0) * HG, (z - HZ0) * HG, -1.6);
}
// The height change per metre along x and z: central differences one grid step either side, read at the same
// fraction of their cells, so slopes vary smoothly and shade without facets.
const GRADIENT = [0, 0];
function groundGradient(x, z) {
  const u = (x - HX0) * HG, w = (z - HZ0) * HG, i = Math.floor(u), k = Math.floor(w), p = k * HW + i;
  const inside = i > 0 && k > 0 && i < HW - 2 && k < HH - 2, fu = u - i, fw = w - k;
  GRADIENT[0] = inside ? (lerpCell(HEIGHTS, HW, p + 1, fu, fw) - lerpCell(HEIGHTS, HW, p - 1, fu, fw)) * HG / 2 : 0;
  GRADIENT[1] = inside ? (lerpCell(HEIGHTS, HW, p + HW, fu, fw) - lerpCell(HEIGHTS, HW, p - HW, fu, fw)) * HG / 2 : 0;
  return GRADIENT;
}
function groundSlope(x, z) {
  const [hx, hz] = groundGradient(x, z);
  return Math.sqrt(hx * hx + hz * hz);
}
// The stone harbour wall, only where the dock needs deep water; specks above `r` dither its ends.
const harbourWall = (x, y, z, r = 0) => z < 14.3 && y < 1.15 && wallBlend(x) > r;
// Ground texture by where you are: the stone harbour wall, sand on the beaches, grass and roads on the plateau.
// The random specks dither each edge between them, so no material stops on a straight line; sand thins out over
// a ragged band and is gone 3 cm below the plateau.
function landTex(x, y, z, nx, ny) {
  const r = (specks(x, z) & 1023) / 1024;
  if (harbourWall(x, y, z, r)) return "t:";
  return y < 1.17 && smooth((1.17 - y) / 0.1 + 0.9 * (noise(x * 0.7, z * 0.7) - 1)) > r ? sand(x, y, z, nx, ny) : ground(x, y, z, nx, ny, r);
}
const TERRAIN = { id: 4000, P: new Float64Array(0), bb: [-70, -1.6, -50, 60, TOP, 60], mat: "g", spot: null, solid: false, tex: landTex };
// The surface id (up to its sign) of ground cells, as shadeLand hits face -5, and of a hill crest's cells.
const LAND_ID = TERRAIN.id * 16 + 17, CREST_ID = TERRAIN.id * 16 + 18;
// Sand: light and dotted when dry, darker and wet by the waterline, where the wash comes and goes, with a few shells.
function wetSand(x, y, z) {
  const wash = 0.12 + 0.08 * Math.sin(T * 0.9 + x * 0.3 + z * 0.2);
  if (Math.abs(y - wash) < 0.09) return "k~";
  return y < wash + 0.25 ? "n:" : null;
}
function sand(x, y, z, nx, ny) {
  if (ny < 0.5) return null;
  const wet = wetSand(x, y, z);
  if (wet) return wet;
  const r = (specks(x, z) >>> 20) / 4096;
  if (r < 0.006) return "s*"; // a shell
  return r < 0.1 ? "y:" : r < 0.1 + 0.5 * noise(x * 0.8, z * 0.8) ? "y," : "y.";
}
// Rounded, weathered rocks with pebbles at their feet, and driftwood, on the sand, where no hill rises.
const beachY = shoreY;
for (const [x, z, r] of [[-14, 10.1, 0.8], [-9, 10.8, 0.5], [-18, 10.4, 0.6], [15, 11, 0.9], [19, 10.4, 0.5], [26, 10.1, 0.7], [-23.6, -4, 0.8], [-23, -20, 0.6], [-24.4, 5, 0.5]]) {
  const y = beachY(x, z);
  blob(world, x, y + r * 0.25, z, r, r * 0.6, r * 0.85, "t", { dim: 2.2, tex: (x, y) => (hash(Math.floor(x * 6), Math.floor(y * 6)) < 0.25 ? "-" : null) });
  for (let k = 0; k < 3; k++) {
    const a = k * 2.1 + r, px = x + Math.cos(a) * (r + 0.4), pz = z + Math.sin(a) * (r + 0.3), pr = 0.08 + 0.06 * hash(k, r);
    blob(world, px, beachY(px, pz) + pr * 0.3, pz, pr, pr * 0.6, pr, "t", { solid: false });
  }
}
for (const [a, b] of [[[-11, 12.6], [-8.8, 12.2]], [[17, 12.9], [19.6, 13.3]], [[-24.7, -12], [-24.1, -9.8]]]) {
  beam(world, [a[0], beachY(...a) + 0.1, a[1]], [b[0], beachY(...b) + 0.1, b[1]], "o", {}, 0.11);
}
const seam = (u) => ((u + 99) % 0.45 < 0.07 ? "-" : null);
box(world, 3, 0.85, -16, 7, 1.2, 14, "t", { solid: false, tex: (x, y, z, nx, ny) => (ny > 0.5 ? seam(z) : null) });
for (const z of [-15.6, -11, -6, 3, 8, 13.4]) {
  box(world, 3.05, -1, z, 3.35, 1.55, z + 0.3, "o");
  box(world, 6.65, -1, z, 6.95, 1.55, z + 0.3, "o");
}
column(world, 3.55, -8, 0.18, 0.15, 1.2, 1.65, "t");
column(world, 3.55, 5, 0.18, 0.15, 1.2, 1.65, "t");
for (const z of [-4, 9]) {
  box(world, 6.4, 1.2, z, 6.56, 4.2, z + 0.16, "t");
  box(world, 6.24, 4.2, z - 0.14, 6.72, 4.65, z + 0.3, "l");
}
const ribs = (x, y, z, nx, ny, nz) => (Math.sin((Math.abs(nz) > 0.5 ? x : z) * 10) > 0.45 ? "-" : null);
box(world, 9, 1.2, 16, 15, 3.8, 18.5, "r", { tex: ribs });
box(world, 9.4, 3.8, 16.2, 15.4, 6.4, 18.7, "b", { tex: ribs });
box(world, 16.2, 1.2, 15.6, 22.2, 3.8, 18.1, "b", { tex: ribs });
const officeText = painted("HARBOR", -7.6, -2.4, 4.15, 5.05);
// The house windows, shared by its outside walls and the room inside (buildRoom): spans along x on the front and the
// back, along z down each side, and the panes' height.
const officeFrontWindows = [[-8.2, -6.6], [-3.4, -1.8]];
const officeSideWindows = [[22.5, 24], [25, 26.5]];
const OFFICE_PANES = [2.4, 3.6];
function officeWindow(u, y, spans) {
  const y0 = OFFICE_PANES[0], y1 = OFFICE_PANES[1];
  if (y < y0 - 0.12 || y > y1 + 0.12) return null;
  for (const [a, b] of spans) {
    if (u < a - 0.12 || u > b + 0.12) continue;
    // The frame and crossbars stay dark; the four inset panes open into the room (lookIn).
    if (u < a || u > b || y < y0 || y > y1 || Math.abs(u - (a + b) / 2) < 0.055 || Math.abs(y - (y0 + y1) / 2) < 0.055) return "o";
    return "l";
  }
  return null;
}
function officeWall(x, y, z, nx, ny, nz) {
  if (ny > 0.5) return null;
  const front = nz < -0.5, u = Math.abs(nz) > 0.5 ? x : z;
  if (front && officeText(x, y)) return "r";
  if (front && x > -5.6 && x < -4.4 && y < 3.6) {
    if (Math.hypot(x + 4.6, y - 2.35) < 0.07) return "t";
    return Math.abs(x + 5) > 0.46 || Math.abs(y - 2.35) < 0.08 || y < 1.55 || y > 3.35 ? "o" : "o:";
  }
  const window = officeWindow(u, y, Math.abs(nz) > 0.5 ? officeFrontWindows : officeSideWindows);
  if (window) return window;
  return (y - 1.2) % 0.32 < 0.025 ? "-" : null;
}
const officeBox = box(world, -9, 1.2, 21, -1, 5.4, 28, "s", { spot: "office", tex: officeWall });
solid(world, [[0, -1, 0, 0, 5.4, 0], [0, 0, 1, 0, 0, 28.4], [0, 0, -1, 0, 0, 20.6],
  [-2, 4.4, 0, -9.4, 5.4, 0], [2, 4.4, 0, -0.6, 5.4, 0]], [-9.4, 5.4, 20.6, -0.6, 7.4, 28.4], "r", { spot: "office",
  tex: (x, y, z, nx, ny, nz) => {
    if (Math.abs(nz) > 0.5) return (y - 5.4) % 0.25 < 0.035 ? "o:" : "o";
    const row = Math.floor((y - 5.4) / 0.22);
    return (y - 5.4) % 0.22 < 0.035 || (z + 99 + (row % 2) * 0.25) % 0.5 < 0.035 ? "-" : null;
  } });
// Raised details do not change the walking bounds, map footprint or feature anchor.
const officeDetail = { spot: "office", anchor: false, solid: false, thin: true };
for (const x of [-9, -1]) {
  for (const z of [21, 28]) beam(world, [x, 1.25, z], [x, 5.4, z], "o", officeDetail, 0.12);
  for (const y of [1.4, 3.95, 5.3]) beam(world, [x, y, 21], [x, y, 28], "o", officeDetail, 0.09);
  beam(world, [x < -5 ? -9.4 : -0.6, 5.4, 20.6], [x < -5 ? -9.4 : -0.6, 5.4, 28.4], "s", officeDetail, 0.1);
  for (const [a, b] of officeSideWindows) box(world, x - 0.2, 2.23, a - 0.18, x + 0.2, 2.4, b + 0.18, "o", officeDetail);
}
for (const z of [21, 28]) {
  for (const y of [1.4, 3.95, 5.3]) beam(world, [-9, y, z], [-1, y, z], "o", officeDetail, 0.09);
  for (const [a, b] of officeFrontWindows) box(world, a - 0.18, 2.23, z - 0.2, b + 0.18, 2.4, z + 0.2, "o", officeDetail);
}
for (const z of [20.6, 28.4]) {
  beam(world, [-9.4, 5.4, z], [-5, 7.4, z], "s", officeDetail, 0.1);
  beam(world, [-5, 7.4, z], [-0.6, 5.4, z], "s", officeDetail, 0.1);
}
beam(world, [-5, 7.4, 20.6], [-5, 7.4, 28.4], "o", officeDetail, 0.1);
for (const x of [-5.72, -4.28]) beam(world, [x, 1.4, 20.92], [x, 3.72, 20.92], "o", officeDetail, 0.1);
beam(world, [-5.82, 3.72, 20.92], [-4.18, 3.72, 20.92], "o", officeDetail, 0.1);
box(world, -5.85, 1.2, 20.55, -4.15, 1.4, 21.05, "t", officeDetail);
box(world, -2.6, 6, 24, -2.45, 10.5, 24.15, "t", { spot: "antenna" });
box(world, -3.3, 9.4, 24, -1.75, 9.52, 24.15, "t", { spot: "antenna" });
box(world, -3, 8.5, 24, -2.05, 8.62, 24.15, "t", { spot: "antenna" });
const antennaLamp = box(world, -2.68, 10.5, 23.93, -2.37, 10.8, 24.22, "l", { spot: "antenna" });
// Lighthouse on the breakwater, striped, with a lamp that turns.
column(world, -36, -24, 1.9, 1.15, 1, 13, "s", { spot: "lighthouse",
  tex: (x, y) => (Math.floor((y - 1) / 2.4) % 2 ? "r" : null) });
const beacon = column(world, -36, -24, 1.2, 1.2, 13, 14.6, "l", { spot: "lighthouse" });
column(world, -36, -24, 1.5, 0.2, 14.6, 16, "r", { spot: "lighthouse" });
// A town on the far shore.
for (let i = 0; i < 16; i++) {
  const x = -95 + i * 12.5, w = 6 + hash(i, 1) * 5, h = 4 + hash(i, 2) * 14, z = 95 + hash(i, 3) * 12;
  box(world, x, 0, z, x + w, h, z + 8, "f", { solid: false, tex: (x, y, z, nx, ny, nz) =>
    (nz < -0.5 && (y % 2.2) > 1 && (x % 2) > 0.9 && hash(Math.floor(x / 2), Math.floor(y / 2.2)) < 0.3 ? "l" : null) });
}

// Harbor detail, kept to the edges so the walk stays clear: cargo, rope, boats, rocks, palms, lamps.
const crateSlats = (x, y, z, nx, ny, nz) => (Math.abs(nx) + Math.abs(nz) > 0.5 && ((x + z + y) * 4 + 99) % 1 < 0.15 ? "-" : null);
for (const [x, z, h] of [[6.2, -9.5, 0.8], [6.2, -8.6, 0.8], [6.25, -9.1, 1.6], [12, 21.2, 0.9], [13, 21.3, 0.9], [12.5, 21.2, 1.8]]) {
  box(world, x, h - 0.8 + 1.2, z, x + 0.75, h + 1.2, z + 0.75, "o", { tex: crateSlats });
}
for (const [x, z] of [[6.5, 0.6], [6.5, 1.3], [5.9, 0.9], [6.5, 10.8], [15.5, 21.4], [16.2, 21.3]]) {
  column(world, x, z, 0.3, 0.27, 1.2, 2.1, "o", { spot: "barrels", tex: (x, y) => (Math.abs(y - 1.42) < 0.06 || Math.abs(y - 1.88) < 0.06 ? "-" : null) });
}
for (const [x, z] of [[3.6, -4.6], [3.6, 6.4], [6.4, -13]]) column(world, x, z, 0.38, 0.38, 1.2, 1.36, "s", { solid: false });
// Small boats ride the waves: each frame their planes are lifted and tilted to the sea surface under them.
const boats = [];
function boat(cx, z0, w, len, mat, spot = null) {
  const z1 = z0 + len, zb = z1 - w, top = 0.45;
  const s = solid(world, [[0, 1, 0, 0, top, 0], [0, -1, 0, 0, -0.3, 0], [0, 0, -1, 0, 0, z0], [1, -0.4, 0, cx + w / 2, top, 0],
    [-1, -0.4, 0, cx - w / 2, top, 0], [w, 0, w / 2, cx + w / 2, 0, zb], [-w, 0, w / 2, cx - w / 2, 0, zb]],
  [cx - w / 2 - 0.5, -0.8, z0 - 0.3, cx + w / 2 + 0.5, top + 0.5, z1 + 0.3], mat, { spot, solid: false, tex: (x, y) => (y - s.dy > 0.25 && y - s.dy < 0.35 ? "s" : null) });
  Object.assign(s, { base: Float64Array.from(s.P), c: [cx, 0, (z0 + z1) / 2], dy: 0 });
  boats.push(s);
}
function floatBoats() {
  for (const s of boats) {
    const [cx, , cz] = s.c;
    s.dy = seaHeight(cx, cz) * 0.9;
    seaNormal(cx, cz);
    const az = -Math.atan2(seaN[0], seaN[1]) * 0.8, ax = Math.atan2(seaN[2], seaN[1]) * 0.8;
    const cz1 = Math.cos(az), sz1 = Math.sin(az), cx1 = Math.cos(ax), sx1 = Math.sin(ax);
    for (let i = 0; i < s.P.length; i += 4) {
      const n0 = s.base[i], n1 = s.base[i + 1], n2 = s.base[i + 2], off = s.base[i + 3] - (n0 * cx + n2 * cz);
      // Tilt the normal: about z (roll), then about x (pitch).
      const r0 = cz1 * n0 - sz1 * n1, r1 = sz1 * n0 + cz1 * n1, q1 = cx1 * r1 - sx1 * n2, q2 = sx1 * r1 + cx1 * n2;
      s.P[i] = r0; s.P[i + 1] = q1; s.P[i + 2] = q2; s.P[i + 3] = off + r0 * cx + q1 * s.dy + q2 * cz;
    }
  }
}
boat(-8, 3.6, 1.3, 3.6, "r", "lifeboat");
boat(-11.5, 3, 1.2, 3.2, "b", "tender");
boat(9.5, 3, 1.4, 4, "o");
for (let z = -32; z < 12; z += 5.5) column(world, -26.6, z + hash(z, 4) * 2, 0.9 + hash(z, 5) * 0.5, 0.35, 0.2, 1.3 + hash(z, 6) * 0.8, "t");
for (const x of [-4, 12]) {
  box(world, x, 1.2, 14.4, x + 0.16, 4.2, 14.56, "t");
  box(world, x - 0.16, 4.2, 14.26, x + 0.32, 4.65, 14.7, "l");
}
// A mailbox by the office and a notice board on the quay that leads to how this page is built.
box(world, -0.55, 1.2, 21.4, -0.45, 2.2, 21.5, "t", { spot: "mailbox", post: true });
box(world, -0.8, 2.2, 21.2, -0.2, 2.7, 21.7, "r", { spot: "mailbox" });

// Plaza fountain: an octagonal stone basin filled nearly to its raised rim, a pedestal, an upper bowl full to its lip,
// and a nozzle. The water in the air is not geometry but droplets on ballistic arcs (see drawFountain); rings spread
// where they land, over a gentle swell. POOL is the basin's water surface and BOWL the upper bowl's, with its radius.
const POOL = { x: 5, z: 24.6, y: 1.95 }, BOWL = { y: 2.76, r: 0.44 };
// A jet from a nozzle r metres from the axis at height y, toward azimuth a, with horizontal and vertical launch
// speeds h and v in m/s, that falls into the water surface at height floor.
function jet(r, y, a, h, v, floor) {
  const c = Math.cos(a), s = Math.sin(a);
  return { x: POOL.x + r * c, y, z: POOL.z + r * s, c, s, h, v, floor };
}
// A crown of six streams climbs half a metre from the central nozzle and falls back into the upper bowl; six spouts
// on the pedestal arc out into the middle of the pool.
const JETS = [0, 1, 2, 3, 4, 5].flatMap((i) => [jet(0, 2.85, (i + 0.25) * Math.PI / 3, 0.4, 3.2, BOWL.y),
  jet(0.32, 2.2, (i + 0.75) * Math.PI / 3, 0.87, 1.8, POOL.y)]);
// Each jet launches JET_RATE droplets a second under real gravity, with launch speeds scattered by up to SPREAD. At
// the top of its arc the stream breaks up: each droplet then drifts sideways at up to BREAKUP m/s, and away from the
// axis at up to half that. Splash drops fall back within SPLASH_TIME seconds; rings reach RIPPLE metres from a landing.
const GRAVITY = 9.81, JET_RATE = 120, SPREAD = 0.03, BREAKUP = 0.1, SPLASH_TIME = 0.3, RIPPLE = 0.3;
// Seconds from a launch at height y0 with upward speed vy until the droplet falls to the height floor.
const flightTime = (y0, vy, floor) => (vy + Math.sqrt(vy * vy + 2 * GRAVITY * (y0 - floor))) / GRAVITY;
// Where each jet lands without scatter (x, z and the water height), and how long its droplets and splashes last.
const LANDING = Float64Array.from(JETS.flatMap(({ x, y, z, c, s, h, v, floor }) => {
  const reach = h * flightTime(y, v, floor);
  return [x + c * reach, z + s * reach, floor];
}));
const JET_LIFE = JETS.map(({ y, v, floor }) => flightTime(y, v * (1 + SPREAD), floor) + SPLASH_TIME);
// A shared water tick keeps droplets and surface waves in step; see how.html for animation timing.
// Reduced motion freezes the clock and keeps one still frame of the same water.
const waterTime = () => Math.floor(T * 24) / 24;
// The pool and the bowl: dark water with rings spreading from each landing point on that surface, over a gentle swell
// that drifts across it.
function fountainWater(x, y, z) {
  const now = waterTime();
  let wave = 0.3 * Math.sin(x * 4.3 + now * 0.9) * Math.sin(z * 3.7 - now * 0.7);
  for (let j = 0; j < LANDING.length; j += 3) {
    const dx = x - LANDING[j], dz = z - LANDING[j + 1], d2 = dx * dx + dz * dz;
    if (d2 < RIPPLE * RIPPLE && Math.abs(y - LANDING[j + 2]) < 0.05) {
      wave = Math.max(wave, (1 - Math.sqrt(d2) / RIPPLE) * Math.sin(Math.sqrt(d2) * 40 - now * 9));
    }
  }
  return wave > 0.45 ? "m~" : wave > 0.2 ? "w-" : "d.";
}
function fountain() {
  const basin = column(world, 5, 24.6, 1.5, 1.5, 1.2, 1.64, "s",
    { tex: (x, y, z, nx, ny) => ny < 0.5 && y < 1.38 ? "-" : null });
  column(world, 5, 24.6, 1.29, 1.29, 1.64, POOL.y, "w",
    { solid: false, dim: 2.4, tex: fountainWater });
  for (let i = 0; i < 8; i++) {
    const a = i * Math.PI / 4, b = (i + 1) * Math.PI / 4;
    const end = (angle, y) => [5 + 1.42 * Math.cos(angle), y, 24.6 + 1.42 * Math.sin(angle)];
    beam(world, end(a, 1.73), end(b, 1.73), "s", {}, 0.17);
    beam(world, end(a, 1.94), end(b, 1.94), "t", {}, 0.09);
  }
  column(world, 5, 24.6, 0.4, 0.24, 1.7, 2.55, "s",
    { tex: (x, y) => Math.abs(y - 1.95) < 0.06 || Math.abs(y - 2.4) < 0.04 ? "-" : null });
  column(world, 5, 24.6, 0.24, 0.5, 2.55, 2.75, "t");
  column(world, 5, 24.6, BOWL.r, BOWL.r, 2.75, BOWL.y, "w", { solid: false, dim: 2.4, tex: fountainWater });
  column(world, 5, 24.6, 0.06, 0.045, 2.75, 2.85, "t");
  return basin;
}
const fountainBasin = fountain();
// A random number in [0, 1) for water particle k and salt n. Integer mixing keeps its cost flat as k grows with the
// clock; the Math.sin hash slows down for large arguments.
function waterRandom(k, n) {
  let h = Math.imul(k, 0x9e3779b1) ^ Math.imul(n + 1, 0x85ebca77);
  h = Math.imul(h ^ (h >>> 15), 0x2c1b3c6d);
  h = Math.imul(h ^ (h >>> 12), 0x297a2d39);
  return ((h ^ (h >>> 15)) >>> 0) / 4294967296;
}
// Droplet k of jet j, in `drop`: launch point and velocity, its drift after the breakup, the breakup time (the top of
// its arc), its flight time to the water, three random numbers for its thinning, spray and splash, and the height of
// the water it falls into. The same j and k give the same droplet on every frame.
const drop = new Float64Array(14);
function launchDrop(j, k) {
  const J = JETS[j], n = j * 8, h = J.h * (1 + SPREAD * (2 * waterRandom(k, n) - 1));
  const v = J.v * (1 + SPREAD * (2 * waterRandom(k, n + 1) - 1));
  const side = BREAKUP * (2 * waterRandom(k, n + 2) - 1), out = 0.5 * BREAKUP * waterRandom(k, n + 3);
  drop[0] = J.x; drop[1] = J.y; drop[2] = J.z; drop[3] = h * J.c; drop[4] = v; drop[5] = h * J.s;
  drop[6] = out * J.c - side * J.s; drop[7] = out * J.s + side * J.c; drop[8] = v / GRAVITY;
  drop[9] = flightTime(J.y, v, J.floor);
  drop[10] = waterRandom(k, n + 4); drop[11] = waterRandom(k, n + 5); drop[12] = waterRandom(k, n + 6); drop[13] = J.floor;
  return drop;
}
// Where the droplet in `drop` is t seconds after launch, in DP.
const DP = [0, 0, 0];
function dropAt(t) {
  const late = Math.max(0, t - drop[8]);
  DP[0] = drop[0] + drop[3] * t + drop[6] * late;
  DP[1] = drop[1] + (drop[4] - 0.5 * GRAVITY * t) * t;
  DP[2] = drop[2] + drop[5] * t + drop[7] * late;
  return DP;
}
// The water particles of the current water tick: x, y, z, glyph and colour level each. A droplet adds at most two
// particles, and the mist three per jet.
const WATER_GLYPHS = [":", "'", ".", ",", "`"];
const PARTS = new Float32Array(5 * (3 * JETS.length + 2 * JET_LIFE.reduce((n, life) => n + Math.ceil(life * JET_RATE) + 1, 0)));
let parts = 0, partsTime = NaN;
function addPart(x, y, z, glyph, level) {
  PARTS[parts] = x; PARTS[parts + 1] = y; PARTS[parts + 2] = z; PARTS[parts + 3] = glyph; PARTS[parts + 4] = level;
  parts += 5;
}
// Droplet k, t seconds after launch: a ':' while it climbs in an unbroken stream, a "'" as it turns over, then "'" or
// ',' as the stream breaks up and falls. Up to 30% of the droplets drop out over the last 30% of the fall, and a
// quarter of the rest shed a fine spray drop.
function flyingDrop(k, t) {
  const f = t / drop[9], vy = drop[4] - GRAVITY * t;
  if (drop[10] < f - 0.7) return;
  dropAt(t);
  addPart(DP[0], DP[1], DP[2], vy > 1 ? 0 : vy > -1.5 || k & 1 ? 1 : 3, f < 0.9 ? 5 : 4);
  if (f < 0.75 || (k & 3) !== 1) return;
  const a = 6.283 * drop[11], s = (f - 0.75) * 0.25;
  addPart(DP[0] + Math.cos(a) * s, DP[1] + s, DP[2] + Math.sin(a) * s, 2, 3);
}
// Every other landed droplet throws up a splash drop that glints as it leaps and falls back within SPLASH_TIME.
function splashDrop(k, t) {
  const up = 0.7 + 0.7 * drop[12], y = (up - 0.5 * GRAVITY * t) * t;
  if (!(k & 1) || y <= 0) return;
  dropAt(drop[9]);
  const a = 6.283 * drop[11], out = 0.25 * drop[10] * t, rising = up > GRAVITY * t;
  addPart(DP[0] + Math.cos(a) * out, drop[13] + y, DP[2] + Math.sin(a) * out, rising ? 1 : 2, rising ? 7 : 5);
}
// Faint mist hangs where the streams land: motes rise slowly and drift downwind for 1.4 s, then fade.
function mist(now) {
  for (let j = 0; j < JETS.length; j++) {
    for (let n = 0; n < 3; n++) {
      const m = j * 3 + n, phase = now * 0.5 + waterRandom(m, 100), cycle = Math.floor(phase), life = phase - cycle;
      if (life > 0.7) continue;
      const a = 6.283 * waterRandom(cycle, 101 + m), r = 0.08 * waterRandom(cycle, 141 + m), drift = 0.08 * life;
      addPart(LANDING[3 * j] + Math.cos(a) * r + WIND.x * drift, LANDING[3 * j + 2] + 0.04 + 0.3 * life,
        LANDING[3 * j + 1] + Math.sin(a) * r + WIND.z * drift, life < 0.35 ? 2 : 4, 2);
    }
  }
}
// The particles at the water clock: each jet's droplets in flight, splashes of the landed ones, and the mist.
function updateWater(now) {
  parts = 0;
  for (let j = 0; j < JETS.length; j++) {
    for (let k = Math.ceil((now - JET_LIFE[j]) * JET_RATE); k <= now * JET_RATE; k++) {
      const age = now - k / JET_RATE;
      if (age < launchDrop(j, k)[9]) flyingDrop(k, age); else splashDrop(k, age - drop[9]);
    }
  }
  mist(now);
}
// Puts a particle into the depth buffer like the rigging: a moonlit water glyph whose colour level fades with distance.
const WP = [0, 0, 0], WATER_TONES = Array.from({ length: 8 }, (_, i) => "m" + i);
function waterDot(x, y, z, ch, level) {
  viewPoint(x, y, z, WP);
  if (WP[2] > 0.3) ropeCell(Math.floor(WP[0]), Math.floor(WP[1]), WP[2], ch, WATER_TONES[Math.round(level * Math.exp(-WP[2] * 0.016))]);
}
// The space above the basin that the water reaches, within a metre of the axis; nothing is drawn while it is out of view.
const WATER_BOX = [POOL.x - 1, POOL.y, POOL.z - 1, POOL.x + 1, 3.5, POOL.z + 1];
function drawFountain() {
  rect[0] = rect[2] = Infinity; rect[1] = rect[3] = -Infinity;
  const behind = viewCorners(WATER_BOX, false);
  if (behind === 8) return;
  if (behind) growClipped();
  if (rect[1] < 0 || rect[0] >= cols || rect[3] < 0 || rect[2] >= rows) return;
  const now = waterTime();
  if (now !== partsTime) { partsTime = now; updateWater(now); }
  for (let o = 0; o < parts; o += 5) waterDot(PARTS[o], PARTS[o + 1], PARTS[o + 2], WATER_GLYPHS[PARTS[o + 3]], PARTS[o + 4]);
}
// Landscaping: hedges round the plaza, lamps along the avenue, a fence on the quay front.
const plazaHedges = [];
for (const [x0, x1, z0, z1] of [[1, 2.2, 22, 27.4], [7.8, 9, 22, 27.4], [2.2, 3.4, 27.6, 28.4], [6.6, 7.8, 27.6, 28.4]]) {
  const hedge = box(world, x0, 1.2, z0, x1, 1.9, z1, "g", { tex: (x, y, z) => (hash(Math.floor(x * 3), Math.floor(z * 3 + y * 3)) < 0.3 ? "-" : null) });
  plazaHedges.push(hedge);
}
// ---- Trees ---------------------------------------------------------------------------------
// A broadleaf tree has a trunk foot that blocks walking. Trees and palms have round limbs (limbEntry).
// Broadleaf crowns group leaf clumps (plantCrown, crownEntry). Each tree keeps its parts' rest positions and relative heights.
// Parts hold a limb solid (s) or a clump or heart centre (c). swayTrees moves them with the wind.
// `top` is the top's gust displacement in metres.
const TREES = [], PALMS = [];
function growTree(x, z, height, top) {
  // shoreY, not terrainY: terrainY would build the seat grid while the scenery is still going up, and every object
  // added afterwards (fence posts, signs) would then stand on rising ground. A trunk keeps its footing like them.
  const t = { x, z, y0: shoreY(x, z), height, top, phase: hash(x, z) * 6.28, gust: 0, parts: [], clumps: [], eye: null, eyeAt: new Float64Array(4).fill(NaN) };
  TREES.push(t);
  return t;
}
const treeShare = (t, y) => Math.max(0, (y - t.y0) / t.height);
// Limb data: the start, the unit axis, the length, the start radius, the radius change per metre, and two unit vectors
// across the axis (the first one level where it can be), which bark patterns measure the way round from.
function setLimb(L, ax, ay, az, bx, by, bz, ra, rb) {
  const len = Math.hypot(bx - ax, by - ay, bz - az), wx = (bx - ax) / len, wy = (by - ay) / len, wz = (bz - az) / len;
  const flat = Math.abs(wx) < 0.9, along = flat ? wx : wz, ux = (flat ? 1 : 0) - along * wx, uy = -along * wy, uz = (flat ? 0 : 1) - along * wz;
  const ul = Math.hypot(ux, uy, uz);
  L[0] = ax; L[1] = ay; L[2] = az; L[3] = wx; L[4] = wy; L[5] = wz; L[6] = len; L[7] = ra; L[8] = (rb - ra) / len;
  L[9] = ux / ul; L[10] = uy / ul; L[11] = uz / ul;
  L[12] = wy * L[11] - wz * L[10]; L[13] = wz * L[9] - wx * L[11]; L[14] = wx * L[10] - wy * L[9];
}
// A round limb of tree t from a to b that tapers from radius ra to rb, barked like `kind`; the pattern runs on from
// `from` metres along the limbs below it. Its box allows for the wind; it never blocks walking. Returns how far along
// the next limb starts.
function treeLimb(t, a, b, ra, rb, kind, from) {
  const L = new Float64Array(15), hb = treeShare(t, b[1]), r = Math.max(ra, rb) + 1.2 * t.top * hb * hb;
  setLimb(L, ...a, ...b, ra, rb);
  const bb = [...a.map((c, i) => Math.min(c, b[i]) - r), ...a.map((c, i) => Math.max(c, b[i]) + r)];
  const s = solid(world, [], bb, kind.bark, { solid: false, thin: true, tex: barkTexture(L, kind.grain, from), limb: L, grain: kind.grain });
  t.parts.push({ s, rest: [...a, ...b], ha: treeShare(t, a[1]), hb, ra, rb });
  return from + L[6];
}
// Leaf clumps of tree t over `clumps` [x, y, z, r, brightness]: spheres of radius r that leaf noise moves in by up to
// 40% of r and out by up to 24%, with gaps where the noise dips below the kind's gap level (clumpEntry). Each holds its
// centre, r, the depth, the noise scale and offset, the gap level, its brightness, its offset from the crown's centre
// over the crown's reach, by which shadeLeaf darkens the inside of the crown, and its outer radius.
function treeCrown(t, clumps, kind) {
  const mid = [0, 1, 2].map((i) => clumps.reduce((a, c) => a + c[i], 0) / clumps.length);
  const reach = Math.max(...clumps.map((c) => Math.hypot(c[0] - mid[0], c[1] - mid[1], c[2] - mid[2]) + c[3]));
  for (const [i, [x, y, z, r, tone]] of clumps.entries()) {
    const c = Float64Array.of(x, y, z, r, 0.4 * r, 2.6, (x * 7.31 + i * 3.7) % 89, kind.gap, tone,
      (x - mid[0]) / reach, (y - mid[1]) / reach, (z - mid[2]) / reach, 1 / reach, 1.24 * r);
    t.clumps.push(c);
    t.parts.push({ c, rest: [x, y, z], h: treeShare(t, y), phase: c[6] });
  }
  t.eye = new Float64Array(5 * clumps.length);
}
// The crown of tree t: one solid for its leaf clumps, whose box allows for the wind, so a ray tries the clumps it reaches
// nearest first (crownEntry). A crown never blocks walking, and casts no lamp shadows: the lamps stand below the crowns.
function plantCrown(t, kind) {
  const margin = 1.2 * t.top + 0.06, ends = t.clumps.map((k) => [k[0], k[1], k[2], k[13]]);
  const bb = [0, 1, 2, 0, 1, 2].map((i, n) => (n < 3 ? Math.min(...ends.map((e) => e[i] - e[3])) - margin : Math.max(...ends.map((e) => e[i] + e[3])) + margin));
  solid(world, [], bb, kind.leaves[1], { solid: false, shadow: false, leaves: kind.leaves, crown: t, leafN: 0 });
}
// Bark patterns by the distance along the limbs from the ground (m) and the angle round the limb: long cracks that
// wander up oak and lime trunks, dark marks across birch, and leaf-scar rings on palms. "-" darkens, "p" marks birch.
const BARK = {
  fissure: (a, r) => (Math.abs(Math.sin(r * 4 + 0.9 * Math.sin(a * 2.3) + 0.4 * Math.sin(a * 5.7 + r))) < 0.3 ? "-" : null),
  birch: (a, r) => ((a * 4.5 + 9 + 0.3 * Math.sin(r * 3)) % 1 < 0.13 && Math.sin(r * 2 + a * 1.3) > -0.3 ? "p" : null),
  ring: (a) => ((a * 3.4) % 1 < 0.22 ? "-" : null),
};
function barkTexture(L, grain, from) {
  const pattern = BARK[grain];
  return (x, y, z) => {
    const qx = x - L[0], qy = y - L[1], qz = z - L[2];
    return pattern(from + qx * L[3] + qy * L[4] + qz * L[5], Math.atan2(qx * L[12] + qy * L[13] + qz * L[14], qx * L[9] + qy * L[10] + qz * L[11]));
  };
}
// Broadleaf kinds: where the trunk forks (share of the height), how many main branches, their angle from upright
// (radians) and reach (share of the height), side twigs per branch, how high the top branch ends (share of the height),
// the trunk's radius at its foot (m, for a 6.5 m tree), clump radius (share of the height), gap level, leaf colours
// (shade, middle, moonlit), and bark colour and pattern.
const BROADLEAF = {
  oak: { fork: 0.36, branches: 4, spread: 0.95, reach: 0.44, twigs: 1, top: 0.72, trunk: 0.34, radius: 0.19, gap: 0.37, leaves: "MMg", bark: "o", grain: "fissure" },
  lime: { fork: 0.42, branches: 3, spread: 0.62, reach: 0.38, twigs: 1, top: 0.84, trunk: 0.28, radius: 0.16, gap: 0.37, leaves: "MgG", bark: "t", grain: "fissure" },
  birch: { fork: 0.4, branches: 5, spread: 0.45, reach: 0.42, twigs: 1, top: 0.88, trunk: 0.18, radius: 0.105, gap: 0.42, leaves: "gGG", bark: "s", grain: "birch" },
};
const branchEnd = (p, azimuth, tilt, reach) => [p[0] + Math.sin(tilt) * Math.cos(azimuth) * reach, p[1] + Math.cos(tilt) * reach,
  p[2] + Math.sin(tilt) * Math.sin(azimuth) * reach];
// A broadleaf tree: a tapered trunk that rises straight from its foot, leans once and forks into branches, with a leaf
// clump on every branch end. Branches spread round `away` within `fan` radians, so the trees by the office grow away
// from its walls. The foot is a column that blocks walking, as a trunk should.
function broadleaf(x, z, height, kind, away, fan) {
  const t = growTree(x, z, height, 0.16), seed = hash(z, x), s = height / 6.5, r = kind.trunk * s, y0 = t.y0, tips = [], foot = new Float64Array(15);
  const lean = fan < 6 ? away : seed * 6.28, lx = 0.35 * s * Math.cos(lean), lz = 0.35 * s * Math.sin(lean);
  const forkY = y0 + height * kind.fork, fork = [x + lx, forkY, z + lz], knee = y0 + 0.45 * height * kind.fork;
  setLimb(foot, x, y0 - 0.3, z, x, knee, z, r, 0.85 * r);
  column(world, x, z, r, 0.85 * r, y0 - 0.3, knee, kind.bark, { tex: barkTexture(foot, kind.grain, 0), limb: foot, grain: kind.grain });
  const along = treeLimb(t, [x, knee, z], fork, 0.85 * r, 0.62 * r, kind, foot[6]);
  for (let i = 0; i < kind.branches; i++) {
    treeBranch(t, kind, fork, away + fan * ((i + 0.5 + 0.6 * (hash(seed, i) - 0.5)) / kind.branches - 0.5), r, along, tips);
  }
  const top = [fork[0] + 0.4 * lx, y0 + height * kind.top, fork[2] + 0.4 * lz];
  treeLimb(t, fork, top, 0.44 * r, 0.2 * r, kind, along);
  tips.push(top);
  treeCrown(t, tips.map((tip, i) => {
    const size = height * kind.radius * (0.85 + 0.3 * hash(seed, i + 9));
    return [tip[0], tip[1] + 0.3 * size, tip[2], size, 0.65 + 0.45 * (tip[1] - forkY) / (y0 + height - forkY)];
  }), kind);
  plantCrown(t, kind);
}
// A main branch from `from` toward `azimuth`, as thick as `r` allows (the trunk's foot radius); its end and a side
// twig's end, inside the crown, join `tips`.
function treeBranch(t, kind, from, azimuth, r, along, tips) {
  const tilt = kind.spread * (0.8 + 0.4 * hash(azimuth, 1)), reach = t.height * kind.reach * (0.8 + 0.4 * hash(azimuth, 2));
  const end = branchEnd(from, azimuth, tilt, reach);
  treeLimb(t, from, end, 0.38 * r, 0.18 * r, kind, along);
  tips.push(end);
  for (let k = 0; k < kind.twigs; k++) {
    const at = end.map((c, i) => from[i] + (c - from[i]) * 0.55), twig = branchEnd(at, azimuth + (hash(azimuth, 3) < 0.5 ? -0.75 : 0.75), tilt * 0.55, reach * 0.62);
    tips.push(twig);
  }
}
for (const [x, z, height, kind, away, fan] of [[-22, 24, 6.4, "oak", 0, 6.28], [-10, 23, 7.2, "lime", Math.PI, Math.PI],
  [0, 25, 6.2, "birch", 0, Math.PI], [11, 24, 6.8, "oak", 0.4, 6.28], [17, 27, 7.6, "lime", 1.1, 6.28]]) {
  broadleaf(x, z, height, BROADLEAF[kind], away, fan);
}
// Palms: a trunk of four tapered limbs with leaf-scar rings that leans toward the shore and curves upright under the
// crown, a dark heart, and 8 to 14 fronds [direction, length, rise, droop] that drawPalms projects.
const PALM_BARK = { bark: "n", grain: "ring" };
function palmTree(x, z) {
  const height = 5.4 + 1.8 * hash(z, x), t = growTree(x, z, height, 0.3), seed = hash(x, z), fronds = [];
  const gx = landDistance(x + 1, z) - landDistance(x - 1, z), gz = landDistance(x, z + 1) - landDistance(x, z - 1);
  const lean = (0.5 + 0.9 * seed) / (Math.hypot(gx, gz) || 1), at = (u) => [x + gx * lean * u * (2 - u), t.y0 - 0.15 + height * u, z + gz * lean * u * (2 - u)];
  let along = 0;
  for (let i = 0; i < 4; i++) along = treeLimb(t, at(i / 4), at((i + 1) / 4), 0.25 - 0.025 * i, 0.225 - 0.025 * i, PALM_BARK, along);
  const c = at(1), heart = blob(world, c[0], c[1] + 0.1, c[2], 0.3, 0.26, 0.3, "M", { solid: false, thin: true, dim: 0.7 });
  for (const i of [0, 2]) { heart.bb[i] -= 0.4; heart.bb[i + 3] += 0.4; }
  t.parts.push({ c: heart.blob, rest: heart.blob.slice(0, 3), h: treeShare(t, c[1]), phase: seed * 6.28 });
  for (let k = 0, n = 8 + Math.floor(7 * hash(seed, 9)); k < n; k++) {
    fronds.push((k + 0.4 * hash(k, seed)) * 6.283 / n + seed * 6.283, 2.2 + hash(seed, k), 0.25 + 0.55 * hash(k, seed * 3), 0.8 + 0.5 * hash(seed * 5, k));
  }
  PALMS.push({ t, heart: heart.blob, fronds: Float64Array.from(fronds) });
}
for (const [x, z] of [[21, 24], [-16, 23.5], [-30, 2], [-20, 12.6], [23, 12.4], [-24, -14]]) palmTree(x, z);
// Trees bend before the wind on the grass's 12 Hz clock, more toward the top, and their clumps flutter a little across
// it; reduced motion stops the clock, so the trees stand still.
let treesSwayedAt = NaN;
function swayTrees() {
  const time = swayTime();
  if (time === treesSwayedAt) return;
  treesSwayedAt = time;
  for (const t of TREES) {
    t.gust = t.top * (0.6 + 0.3 * Math.sin(time * 0.9 + t.phase) + 0.15 * Math.sin(time * 2.3 + t.phase * 1.7));
    for (const p of t.parts) swayPart(p, t.gust, time);
  }
}
function swayPart(p, gust, time) {
  const r = p.rest;
  if (p.s) {
    const a = gust * p.ha * p.ha, b = gust * p.hb * p.hb;
    setLimb(p.s.limb, r[0] + WIND.x * a, r[1], r[2] + WIND.z * a, r[3] + WIND.x * b, r[4], r[5] + WIND.z * b, p.ra, p.rb);
    return;
  }
  const lean = gust * p.h * p.h, flutter = 0.05 * p.h * Math.sin(time * 3.1 + p.phase);
  p.c[0] = r[0] + WIND.x * lean - WIND.z * flutter;
  p.c[2] = r[2] + WIND.z * lean + WIND.x * flutter;
}
// Fronds use projected lines with paired leaflets, like the rigging, to avoid ray intersections.
// Fronds that face the moon are brighter; far palms draw fewer leaflets or only spines.
const FROND_STEPS = 12, FROND_A = [0, 0, 0], FROND_B = [0, 0, 0];
function drawPalms() {
  const tall = rows / (2 * cam.tanV);
  for (const p of PALMS) {
    const h = p.heart;
    viewPoint(h[0], h[1], h[2], FROND_A);
    const d = FROND_A[2], size = 3.2 * tall / Math.max(d, 0.5); // a frond's length in rows
    if (d < -3.5 || (d > 3.5 && (FROND_A[1] + size < 0 || FROND_A[1] - size > rows || Math.abs(FROND_A[0] - cols / 2) > cols / 2 + 2 * size))) continue;
    const step = size > 30 ? 1 : size > 12 ? 2 : size > 5 ? 4 : 0;
    const [lit, warm] = lightAt(h[0], h[1] + 0.4, h[2], 0, 1, 0), light = lit * Math.exp(-Math.max(d, 0) * 0.016);
    for (let k = 0; k < p.fronds.length; k += 4) drawFrond(p, k, step, light, warm);
  }
}
function drawFrond(p, k, step, light, warm) {
  const F = p.fronds, h = p.heart, len = F[k + 1], rise = F[k + 2], droop = F[k + 3], cx = Math.cos(F[k]), cz = Math.sin(F[k]);
  const face = Math.max(0, cx * MOON[0] + cz * MOON[2]), gust = p.t.gust + 0.08 * Math.sin(swayTime() * 3.7 + F[k] * 3);
  const b = Math.min(0.7, 0.12 + 2.2 * light + 0.22 * face), spine = (face > 0.45 ? "G" : "g") + tier(b, warm), leaf = (face > 0.25 ? "g" : "M") + tier(0.9 * b, warm);
  let x0 = h[0], y0 = h[1], z0 = h[2];
  for (let i = 1; i <= FROND_STEPS; i++) {
    const u = i / FROND_STEPS, w = gust * u * u;
    const x = h[0] + len * u * cx + WIND.x * w, y = h[1] + len * u * (rise - droop * u), z = h[2] + len * u * cz + WIND.z * w;
    frondLine(x0, y0, z0, x, y, z, spine);
    if (step && i % step === 0) frondLeaflets(x, y, z, cx, cz, 0.11 * len * Math.sin(Math.PI * (0.1 + 0.8 * u)), leaf);
    x0 = x; y0 = y; z0 = z;
  }
}
// Two leaflets hang from a spine point: down, out to the sides and a little toward the tip.
function frondLeaflets(x, y, z, cx, cz, l, cls) {
  const ox = -0.45 * l * cz, oz = 0.45 * l * cx, ax = x + 0.35 * l * cx, ay = y - 0.75 * l, az = z + 0.35 * l * cz;
  frondLine(x, y, z, ax + ox, ay, az + oz, cls);
  frondLine(x, y, z, ax - ox, ay, az - oz, cls);
}
function frondLine(ax, ay, az, bx, by, bz, cls) {
  viewPoint(ax, ay, az, FROND_A);
  viewPoint(bx, by, bz, FROND_B);
  if (FROND_A[2] > 0.2 && FROND_B[2] > 0.2) drawRope(FROND_A, FROND_B, cls);
}
for (const x of [-20, -10, 0, 10, 18]) {
  box(world, x, 1.2, 20.9, x + 0.14, 4, 21.04, "t");
  box(world, x - 0.14, 4, 20.76, x + 0.28, 4.4, 21.18, "l");
}
for (let x = -25; x < -6; x += 2.5) box(world, x, 1.2, 15.6, x + 0.12, 2.1, 15.72, "o");
box(world, -25, 1.75, 15.62, -6.3, 1.85, 15.7, "o");
box(world, -25, 1.45, 15.62, -6.3, 1.53, 15.7, "o");
const howText = painted("HOW", 7.4, 8.7, 2.45, 3.25);
for (const x of [7.35, 8.6]) box(world, x, 1.2, 16.72, x + 0.15, 2.4, 16.85, "o", { spot: "how", post: true });
box(world, 7.2, 2.35, 16.6, 8.9, 3.35, 16.72, "o", { spot: "how", tex: (x, y, z, nx, ny, nz) => (nz < -0.5 ? (howText(x, y) ? "l" : "-") : null) });
const docsText = painted("DOCS", -1.9, 0.3, 2.45, 3.25);
for (const x of [-1.95, 0.25]) box(world, x, 1.2, 16.72, x + 0.15, 2.4, 16.85, "o", { spot: "docsboard", post: true });
box(world, -2.1, 2.35, 16.6, 0.5, 3.35, 16.72, "o", { spot: "docsboard", tex: (x, y, z, nx, ny, nz) => (nz < -0.5 ? (docsText(x, y) ? "l" : "-") : null) });

// Ship stations [z, half breadth, sheer height, keel height]. The bow narrows and rises out of the water.
const HULL = [[-15, 2.35, 3.2, -0.5], [-12, 3.1, 2.8, -1.5], [-8, 3.1, DECK, -1.5],
  [4, 3.1, DECK, -1.5], [9, 2, 2.5, -0.1], [13, 0.18, 3, 2.7]];
// The square hatch in the deck forward of the hold [x0, x1, z0, z1], and the ladder that climbs through it from
// the gun deck floor (y = 0) toward the bow: the hull leaves the deck open there (holeEntry).
const HATCH = [SX - 0.55, SX + 0.55, 4, 5.1];
const ladderZ = (y) => 4.25 + y * 0.4;
// Each gun port's opening, shared by the hull outside and the gun deck inside (buildGunDeck): half its width along z,
// then its sill and head heights.
const PORT = [0.42, 0.68, 1.36];
function hullPortTone(y, z) {
  if (z > -7.5 && z < 4.5 && y > PORT[1] - 0.13 && y < PORT[2] + 0.13) {
    const port = Math.abs((z + 9) % 3 - 0.6);
    if (port < PORT[0] + 0.14) return gunPortTone(y, port);
  }
  return null;
}
// A lit frame round the dark opening, which shows the gun deck inside (lookIn).
function gunPortTone(y, port) {
  return port > PORT[0] || y < PORT[1] || y > PORT[2] ? "l" : "p";
}
function hullTexture(x, y, z, nx, ny, sheer) {
  if (ny > 0.6) return seam(x);
  const port = Math.abs(nx) > 0.6 ? hullPortTone(y, z) : null;
  if (port) return port;
  return Math.abs(y - sheer + 0.35) < 0.14 ? "s" : (y + 9) % 0.3 < 0.045 ? "-" : null;
}
function hullSection(a, b) {
  const [z0, w0, h0, k0] = a, [z1, w1, h1, k1] = b, dz = z1 - z0;
  const dh = (h1 - h0) / dz, dw = (w1 - w0) / dz, dk = (k1 - k0) / dz, rake = dw - 0.45 * dh;
  return solid(ship, [[0, 1, -dh, 0, h0, z0], [0, -1, dk, 0, k0, z0],
    [1, -0.45, -rake, SX + w0, h0, z0], [-1, -0.45, -rake, SX - w0, h0, z0],
    [0, 0, -1, 0, 0, z0], [0, 0, 1, 0, 0, z1]],
  [SX - Math.max(w0, w1), Math.min(k0, k1), z0, SX + Math.max(w0, w1), Math.max(h0, h1), z1],
  "o", { solid: false, tex: (x, y, z, nx, ny) => hullTexture(x, y, z, nx, ny, h0 + dh * (z - z0)), hull: true, fill: 0.48,
    hole: z0 <= HATCH[2] && HATCH[3] <= z1 });
}
function shipProfile(z) {
  for (let i = 1; i < HULL.length; i++) {
    const a = HULL[i - 1], b = HULL[i];
    if (z < a[0] || z > b[0]) continue;
    const t = (z - a[0]) / (b[0] - a[0]);
    return [a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
  }
  return null;
}
function shipRail(a, b, side) {
  const [z0, w0, y0] = a, [z1, w1, y1] = b, dz = z1 - z0;
  const x0 = SX + side * w0, dx = side * (w1 - w0) / dz, dy = (y1 - y0) / dz;
  solid(ship, [[1, 0, -dx, x0 + 0.06, 0, z0], [-1, 0, dx, x0 - 0.06, 0, z0],
    [0, 1, -dy, 0, y0 + 0.8, z0], [0, -1, dy, 0, y0, z0],
    [0, 0, 1, 0, 0, z1], [0, 0, -1, 0, 0, z0]],
  [Math.min(x0, SX + side * w1) - 0.06, Math.min(y0, y1), z0,
    Math.max(x0, SX + side * w1) + 0.06, Math.max(y0, y1) + 0.8, z1],
  "s", { solid: false, thin: true, fill: 0.75, rail: [z0, y0, dy, dz / Math.ceil(dz / 2)] });
}
for (let i = 1; i < HULL.length; i++) {
  const a = HULL[i - 1], b = HULL[i];
  hullSection(a, b);
  shipRail(a, b, -1);
  if (a[0] === -8) {
    shipRail(a, [-1.8, 3.1, DECK], 1);
    shipRail([-0.6, 3.1, DECK], b, 1);
  } else shipRail(a, b, 1);
}
beam(ship, [SX - 2.35, 3.95, -15], [SX + 2.35, 3.95, -15], "s", { fill: 0.58 }, 0.065);
// Recessed dark gun ports and iron barrels share the same gun-deck stations, below the walking deck.
// The gun deck below (see buildGunDeck) mounts its cannons at the same stations and height.
const GUN_PORTS = [-5.4, -2.4, 0.6, 3.6], GUN_Y = 1.02;
for (const z of GUN_PORTS) {
  for (const side of [-1, 1]) {
    const x = SX + side * (3.1 - 0.45 * (DECK - GUN_Y));
    beam(ship, [x - side * 0.35, GUN_Y, z], [x + side * 0.5, GUN_Y, z], "t", { fill: 0.32 }, 0.14);
  }
}
// The stern castle is the cabin. It follows the tapered transom, not a box hung over the water: planked walls with a
// strap-hinged door, framed windows on the front, down each side and across the stern, and pale trim. Its roof is the
// stern deck.
const cabinBox = solid(ship, [[0, 1, 0, 0, 4.8, 0], [0, -1, 0, 0, DECK, 0],
  [0, 0, -1, 0, 0, -14.6], [0, 0, 1, 0, 0, -9],
  [1, 0, -0.08, SX + 2.1, 0, -14.6], [-1, 0, -0.08, SX - 2.1, 0, -14.6]],
[SX - 2.55, DECK, -14.6, SX + 2.55, 4.8, -9], "o", { spot: "cabin", tex: cabinWall, fill: 0.48 });
// The cabin windows, shared by its outside walls and the room inside (buildCabin): centres x from the centre line on
// the front and the stern and z along the sides, then the panes' half width and their bottom and top.
const CABIN_WINDOWS = { front: [-1.6], side: [-10.6, -12.9], stern: [-1.3, 0, 1.3] };
const CABIN_PANES = [0.33, 2.97, 3.83];
// Deck seams on the roof; framed windows and horizontal planks on the walls.
function cabinWall(x, y, z, nx, ny, nz) {
  if (ny > 0.5) return seam(x);
  const side = Math.abs(nx) > 0.5, u = side ? z : x - SX;
  return cabinWindow(u, y, side ? CABIN_WINDOWS.side : nz > 0.5 ? CABIN_WINDOWS.front : CABIN_WINDOWS.stern) ||
    ((y - DECK) % 0.25 < 0.035 ? "-" : null);
}
// Two brass strap hinges and a ring handle on the dark painted door leaf.
function cabinDoor(x, y) {
  const u = x - SX;
  return (u - 0.3) ** 2 + (y - 3) ** 2 < 0.0049 || (u < -0.1 && (Math.abs(y - 2.35) < 0.045 || Math.abs(y - 3.6) < 0.045)) ? "y" : "-";
}
// A pale frame and crossbars round four panes that open into the room (lookIn).
function cabinWindow(u, y, centres) {
  const w = CABIN_PANES[0], y0 = CABIN_PANES[1], y1 = CABIN_PANES[2];
  if (y < y0 - 0.07 || y > y1 + 0.07) return null;
  for (const c of centres) {
    const d = Math.abs(u - c);
    if (d <= w + 0.07) return d > w || y < y0 || y > y1 || d < 0.035 || Math.abs(y - (y0 + y1) / 2) < 0.035 ? "s" : "l";
  }
  return null;
}
// Raised trim does not change the walking bounds, map footprint, feature anchor or shadows.
const cabinTrim = { spot: "cabin", anchor: false, solid: false, thin: true, fill: 0.55, shadow: false };
box(ship, SX - 0.5, DECK, -9.01, SX + 0.5, 3.95, -8.97, "f", { ...cabinTrim, fill: 0.5, tex: cabinDoor });
for (const x of [-0.58, 0.58]) beam(ship, [SX + x, DECK, -8.96], [SX + x, 4.02, -8.96], "s", cabinTrim, 0.07);
beam(ship, [SX - 0.66, 4, -8.96], [SX + 0.66, 4, -8.96], "s", cabinTrim, 0.08);
for (const side of [-1, 1]) {
  beam(ship, [SX + side * 2.55, DECK, -9.02], [SX + side * 2.55, 4.8, -9.02], "s", cabinTrim, 0.08);
  beam(ship, [SX + side * 2.14, 4.72, -14.6], [SX + side * 2.59, 4.72, -9], "s", cabinTrim, 0.07);
  shipRail([-14.6, 2.1, 4.8], [-9, 2.55, 4.8], side);
  shipLantern(SX + side * 2.5, 4.8, -14.3, false, SX + side * 2.1);
}
beam(ship, [SX - 2.62, 4.72, -8.96], [SX + 2.62, 4.72, -8.96], "s", cabinTrim, 0.07);
beam(ship, [SX - 2.1, 5.55, -14.6], [SX + 2.1, 5.55, -14.6], "s", { fill: 0.58 }, 0.06);
// A wall lantern hangs between the door and the ladder. Its glass glows like the windows but adds no light: another
// ship light costs more per frame than its pool of lamplight shows.
beam(ship, [SX + 0.88, 4.02, -9], [SX + 0.88, 4.02, -8.69], "t", cabinTrim, 0.03);
box(ship, SX + 0.74, 3.92, -8.86, SX + 1.02, 3.99, -8.58, "t", cabinTrim);
box(ship, SX + 0.77, 3.62, -8.83, SX + 0.99, 3.92, -8.61, "t", { ...cabinTrim, tex: () => "l" });
function shipLantern(x, y, z, anchor = false, mountX = x) {
  beam(ship, [mountX, y, z], [mountX, y + 1.13, z], "o", { fill: 0.4 }, 0.045);
  if (mountX !== x) beam(ship, [mountX, y + 1.13, z], [x, y + 1.13, z], "o", { fill: 0.4 }, 0.045);
  box(ship, x - 0.2, y + 0.7, z - 0.2, x + 0.2, y + 1.05, z + 0.2, "l", { spot: "lantern", anchor });
  box(ship, x - 0.25, y + 1.05, z - 0.25, x + 0.25, y + 1.13, z + 0.25, "t", { solid: false });
}
shipLantern(1.15, DECK, 3, false, 0.7);
shipLantern(SX - 3.55, DECK, -4, false, SX - 3.1);
shipLantern(SX, 2.63, 10, true);
// Square canvas hangs from horizontal yards braced round on each mast, and the wind across a sail fills it to leeward:
// the head stays on its yard, the belly is deepest across the middle low down, the foot sags in an arc between the
// corners, and the leeches bow out.
const SAILS = [];
function squareSail(z, top, width, drop) {
  const c = Math.cos(0.6), s = Math.sin(0.6), belly = 0.45 * width * (WIND.z * c - WIND.x * s);
  // The corners sit at 87% of the centre's drop below the cloth's head.
  // The deepest canvas stands 1.13 bellies out, and up to 10% more as the sail breathes.
  const sag = 0.13, bow = 0.08, v1 = (drop - 0.1) / (1 - sag), deep = 1.25 * belly;
  beam(ship, [SX - (width + 0.2) * c, top, z - (width + 0.2) * s],
    [SX + (width + 0.2) * c, top, z + (width + 0.2) * s],
    "o", { spot: "mast", anchor: false, fill: 0.5 }, 0.075);
  const sail = cloth(ship, [SX, top - 0.1, z], c, s, [-width * (1 + bow), width * (1 + bow), v1, Math.min(0, deep), Math.max(0, deep)],
    { half: width, base: belly, belly, sag, bow }, "s", { tex: sailTexture, fill: 0.8 });
  SAILS.push(sail);
  return sail;
}
// Two reef bands, each about one cell (`cell` metres) thick, cross the canvas parallel to its sagging foot. Farther off,
// where cells grow past a quarter metre, the bands would cover much of the canvas, so they are left out.
function sailTexture(u, v, cell, k) {
  const foot = clothFoot(k, u), s = 3 * v / foot;
  return cell < 0.25 && s > 0.5 && s < 2.5 && Math.abs(s - Math.round(s)) * foot / 3 < cell * 0.6 ? "-" : null;
}
const RIGGING = [], CLEWS = [];
function shipMast(z, foot, height, width) {
  column(ship, SX, z, 0.16, 0.16, foot, height, "o", { spot: "mast", fill: 0.42 });
  const topsail = squareSail(z, height - 2.3, width * 0.7, 3.8), course = squareSail(z, height - 7.2, width, 5.5);
  for (const side of [-1, 1]) {
    for (const dz of [-1.6, 1.6]) {
      const [w, y] = shipProfile(z + dz);
      shipRope([SX, height - 3, z], [SX + side * w, y + 0.3, z + dz]);
    }
    sheet(topsail, side, clothPoint(course, side * course.half, 0));
    sheet(course, side);
  }
}
// A sheet runs taut from a sail's lower corner, which moves as the canvas fills, to `to`: by default the rail
// 2.5 m aft of the corner.
function sheet(sail, side, to) {
  const clew = clothPoint(sail, side * sail.half, clothFoot(sail, side * sail.half));
  CLEWS.push([sail, side, clew]);
  if (!to) {
    const z = clew[2] - 2.5, [w, y] = shipProfile(z);
    to = [SX + side * (w - 0.05), y + 0.75, z];
  }
  shipRope(clew, to);
}
shipMast(-3, DECK, 20.5, 5.1);
shipMast(6, 2.2, 18.2, 4.3);
shipRope([SX, 20, -3], [SX, 17.8, 6]);
shipRope([SX, 20, -3], [SX, 4.8, -14.3]);
shipRope([SX, 17.8, 6], [SX, 4.3, 18.5]);
function shipRope(a, b) {
  RIGGING.push([a, b]);
}
// Screen column and row (fractional) and depth of a world point, written into `out`.
function viewPoint(x, y, z, out) {
  x -= cam.x; y -= cam.y; z -= cam.z;
  const d = x * cam.f[0] + y * cam.f[1] + z * cam.f[2], div = Math.max(0.001, d);
  out[0] = ((x * cam.r[0] + y * cam.r[1] + z * cam.r[2]) / div / cam.tanH + 1) * cols / 2;
  out[1] = (1 - (x * cam.u[0] + y * cam.u[1] + z * cam.u[2]) / div / cam.tanV) * rows / 2;
  out[2] = d;
  return out;
}
// Project the stays into the depth buffer once, rather than ray-testing their large diagonal boxes.
function ropePoint(p) {
  const lx = p[0] - SX;
  return viewPoint(SX + rc * lx - rs * p[1], rs * lx + rc * p[1] + bob, p[2], [0, 0, 0]);
}
function ropeEnds(a, b) {
  let p = ropePoint(a), q = ropePoint(b);
  if (p[2] < 0.2 && q[2] < 0.2) return null;
  if (p[2] < 0.2) { const t = (0.2 - p[2]) / (q[2] - p[2]); p = ropePoint(a.map((v, i) => v + (b[i] - v) * t)); }
  if (q[2] < 0.2) { const t = (0.2 - q[2]) / (p[2] - q[2]); q = ropePoint(b.map((v, i) => v + (a[i] - v) * t)); }
  return [p, q];
}
function ropeSpan(p, q) {
  let lo = 0, hi = 1;
  for (let k = 0; k < 2; k++) {
    const d = q[k] - p[k], max = k ? rows : cols;
    if (Math.abs(d) < 0.001) { if (p[k] < -1 || p[k] > max) return null; continue; }
    const a = (-1 - p[k]) / d, b = (max - p[k]) / d;
    lo = Math.max(lo, Math.min(a, b)); hi = Math.min(hi, Math.max(a, b));
  }
  return lo > hi ? null : [lo, hi];
}
function ropeCell(i, j, depth, ch, cls = "o3") {
  if (i < 0 || i >= cols || j < 0 || j >= rows) return;
  const c = j * cols + i, h = ((2 * i + 1) / cols - 1) * cam.tanH, v = (1 - (2 * j + 1) / rows) * cam.tanV;
  const distance = depth * Math.sqrt(1 + h * h + v * v);
  if (distance > D[c] + 0.05) return;
  put(c, ch, cls, -1, distance); SP[c] = null;
}
function drawRope(p, q, cls = "o3") {
  const span = ropeSpan(p, q);
  if (!span) return;
  const [lo, hi] = span, dx = q[0] - p[0], dy = q[1] - p[1];
  const n = Math.max(1, Math.ceil(Math.max(Math.abs(dx), Math.abs(dy)) * (hi - lo)));
  const ch = Math.abs(dx) < Math.abs(dy) * 0.5 ? "|" : Math.abs(dy) < Math.abs(dx) * 0.5 ? "-" : dx * dy > 0 ? "\\" : "/";
  for (let k = 0; k <= n; k++) {
    const t = lo + (hi - lo) * k / n, depth = 1 / ((1 - t) / p[2] + t / q[2]);
    ropeCell(Math.floor(p[0] + dx * t), Math.floor(p[1] + dy * t), depth, ch, cls);
  }
}
function drawRigging() {
  for (const [a, b] of RIGGING) {
    const ends = ropeEnds(a, b);
    if (ends) drawRope(...ends);
  }
}
column(ship, SX, -3, 0.8, 0.85, 13.7, 14.4, "o", { spot: "nest", tex: (x, y) => (y < 13.85 ? "-" : null) });
// The flagstaff tops the main mast. The black flag streams downwind from it, rippling out to its wavy fly.
column(ship, SX, -3, 0.055, 0.055, 20.5, 23.4, "o", { solid: false, fill: 0.42 });
const FLAG = cloth(ship, [SX, 22.9, -3], WIND.x, WIND.z, [0, 5.2, 3, -0.15, 0.15], { half: 5.2, ripple: 0.12 }, "p",
  { flag: true, tex: pirateFlag });
// The Jolly Roger in the flag's (u, v): a pale skull with dark eyes and a jaw over two crossed bones, which keep about
// a cell (`cell` metres) thick and take the slanted glyph of their direction.
function pirateFlag(u, v, cell) {
  const x = (u - 2.5) / 0.7, y = (v - 1.12) / 0.56, bx = u - 2.5, by = v - 1.8, thick = Math.max(0.15, cell * 0.6);
  if (x * x + y * y < 1) return Math.abs(Math.abs(x) - 0.42) < 0.24 && Math.abs(y + 0.05) < 0.3 ? " " : "@";
  if (Math.abs(x) < 0.5 && y >= 1 && y < 1.55) return "@";
  if (Math.abs(bx) > 1.45) return null;
  return Math.abs(by - 0.55 * bx) < thick ? "\\" : Math.abs(by + 0.55 * bx) < thick ? "/" : null;
}
// Red pennants stream downwind from the mastheads and wave more toward the tip; like the stays, they are projected lines.
const PENNANTS = [[SX, 23.35, -3], [SX, 18.15, 6]];
function drawPennants() {
  for (const [x, y, z] of PENNANTS) {
    let a = [x, y, z];
    for (let k = 1; k <= 6; k++) {
      const f = k / 6, side = 0.3 * f * Math.sin(k * 1.2 - T * 3.4);
      const b = [x + 4 * f * WIND.x - side * WIND.z, y - 0.3 * f * f, z + 4 * f * WIND.z + side * WIND.x];
      const ends = ropeEnds(a, b);
      if (ends) drawRope(...ends, "r4");
      a = b;
    }
  }
}
// The wind breathes: each sail fills and eases a little, slowly, its sheets follow, and the flag's ripples run out.
function billow() {
  for (const sail of SAILS) sail.belly = sail.base * (1 + 0.1 * Math.sin(T * 1.1 - sail.at[2] * 0.25 - sail.at[1] * 0.1));
  for (const [sail, side, clew] of CLEWS) clothPoint(sail, side * sail.half, clothFoot(sail, side * sail.half), clew);
  FLAG.phase = T * 2.8;
}
// The bowsprit extends forward along the keel, away from the breakwater tower.
beam(ship, [SX, 2.6, 10], [SX, 4.3, 18.5], "o", {}, 0.12);
beam(ship, [SX, 2.8, 12.7], [SX, 4.3, 18.5], "o");
// A carved figurehead sits under the bowsprit at the stem, facing out to sea.
blob(ship, SX, 3.1, 13.4, 0.28, 0.65, 0.3, "o", { solid: false, dim: 1.7 });
blob(ship, SX, 3.8, 13.55, 0.22, 0.23, 0.24, "s", { solid: false });
beam(ship, [SX - 0.25, 3.4, 13.4], [SX + 0.25, 3.45, 13.9], "o", {}, 0.07);
const nameText = painted("CREWSHIP", -0.8, 4.2, 1.7, 2.05);
box(ship, 0.7, 1.62, -0.8, 0.76, 2.1, 4.2, "o", { spot: "sign", tex: (x, y, z, nx) => (nx > 0.5 && nameText(z, y) ? "s" : null) });
box(ship, -3.6, DECK, 0.8, -1.2, 2.55, 3.2, "o", { spot: "hold",
  tex: (x, y, z, nx, ny) => (ny > 0.5 && ((x + 9) % 0.4 < 0.07 || (z + 9) % 0.4 < 0.07) ? "-" : null) });
// The hatch to the gun deck (crossHatch): a raised wooden coaming round the opening that lines a pitch-dark well 0.6 m
// deep under it, which only the opening shows; the ladder goes down the well, and a lantern stands on a post at the
// aft corner. The sea never reaches what lies in the well (dry), so cast() skips the sea under it. Each ladder rail is
// two beams, above and below the deck, so their bounding boxes stay small.
const hatchFrom = ship.length;
hatchBoards(ship, DECK - 0.6, DECK + 0.3, { fill: 0.62, dry: true, tex: (x, y, z) => (y < DECK - 0.02 + 0.1 * Math.max(0, z - 4) ? "p" : null) });
box(ship, HATCH[0] - 0.12, DECK - 0.7, HATCH[2] - 0.12, HATCH[1] + 0.12, DECK - 0.6, HATCH[3] + 0.12, "p", { solid: false, dry: true });
hatchLadder(ship, [[DECK - 0.6, DECK, { dry: true, fill: 0.3 }], [DECK, DECK + 0.9, { dry: true, fill: 0.5 }]], (y) => ({ dry: true, dim: 0.6 * y / DECK }));
beam(ship, [SX - 1.05, DECK, 3.5], [SX - 1.05, DECK + 1.1, 3.5], "o", { fill: 0.4 }, 0.04);
box(ship, SX - 1.2, DECK + 0.75, 3.35, SX - 0.9, DECK + 1.1, 3.65, "l", { light: [0.4, 2.5, false] });
// The ship's lamps meet the hatch as one shadow caster (groupEntry): a shadow ray that misses the box round its parts
// above the deck skips them all. Parts below the deck would shade only the dark well, so they cast no shadows, and
// the hatch's own surfaces and its small lantern skip shadow rays.
const HATCH_PARTS = ship.slice(hatchFrom), HATCH_CASTER = { parts: HATCH_PARTS.filter((s) => s.bb[4] > DECK) };
HATCH_CASTER.bb = [0, 1, 2, 3, 4, 5].map((k) => (k < 3 ? Math.min : Math.max)(...HATCH_CASTER.parts.map((s) => s.bb[k])));
// Boards 0.12 m thick round the hatch opening, from y0 up to y1 plus the rise of the sheer forward of z = 4.
function hatchBoards(list, y0, y1, o) {
  const [x0, x1, z0, z1] = HATCH, t = 0.12;
  for (const [a, b, c, d] of [[x0 - t, x1 + t, z0 - t, z0], [x0 - t, x1 + t, z1, z1 + t], [x0 - t, x0, z0, z1], [x1, x1 + t, z0, z1]]) {
    box(list, a, y0, c, b, y1 + 0.1 * Math.max(0, (c + d) / 2 - 4), d, "o", { solid: false, ...o });
  }
}
// The ladder up through the hatch: rails over the spans [y0, y1, options] that end in a handhold 0.85 m above the deck,
// and rungs every 0.3 m above the gun deck floor, from the lowest span up, with the options rung(y) at height y.
function hatchLadder(list, rails, rung) {
  for (const [y0, y1, o] of rails) {
    for (const x of [SX - 0.42, SX + 0.42]) beam(list, [x, y0, ladderZ(y0)], [x, y1, ladderZ(y1)], "o", o, 0.06);
  }
  beam(list, [SX - 0.42, DECK + 0.85, ladderZ(DECK + 0.85)], [SX + 0.42, DECK + 0.85, ladderZ(DECK + 0.85)], "o", rails.at(-1)[2], 0.045);
  for (let y = 0.3; y < DECK; y += 0.3) {
    if (y > rails[0][0]) box(list, SX - 0.4, y - 0.05, ladderZ(y) - 0.07, SX + 0.4, y, ladderZ(y) + 0.07, "o", { solid: false, ...rung(y) });
  }
}
// Planks 0.3 m wide along the ship, with seams between them and butt joints staggered every 3.6 m.
function deckPlanks(x, y, z) {
  const u = x + 99, k = Math.floor(u / 0.3);
  return u % 0.3 < 0.03 || (z + 99 + k * 0.9) % 3.6 < 0.03 ? "-" : null;
}
beam(ship, [-3.5, 4.8, -11.5], [-3.5, 5.55, -11.5], "o", { spot: "spyglass" }, 0.05);
beam(ship, [-3.8, 5.45, -12.1], [-3, 5.8, -10.8], "t", { spot: "spyglass" }, 0.1);
box(ship, -3.4, 2.2, 6, -3.25, 3.8, 6.15, "o", { spot: "bell" });
column(ship, -3.32, 6.07, 0.3, 0.12, 3.05, 3.65, "r", { spot: "bell" });
box(ship, -4.8, DECK, 0.3, -4.3, 2.5, 0.9, "t", { spot: "strongbox", tex: (x, y) => (Math.abs(y - 2.3) < 0.05 ? "-" : null) });
// A steep companionway ladder climbs from the main deck to the quarterdeck on the cabin roof: ten open pale treads,
// the top one level with the roof, between two sloped stringers. On each side a thick pale handrail rises on a newel
// post and a post on the stringer, then levels off over the roof to a post there. Like the trim, its parts block no
// walking and cast no shadows. The walking lane matches the treads.
const STERN_STEPS = [];
const RISE = 0.28, RUN = 0.17, LADDER_SLOPE = RISE / RUN, LADDER_X0 = SX + 1.35, LADDER_X1 = SX + 2.05;
// The top tread reaches 0.25 m out from the cabin front, past the walking margin round its walls, so the tread below
// it stands clear of the cabin as the ship rolls.
const LADDER_TOP = -8.75, ladderPart = { solid: false, shadow: false };
// Height of the line through the treads' front edges at z.
const nosing = (z) => 4.8 - LADDER_SLOPE * (z - LADDER_TOP);
for (let k = 1; k <= 10; k++) {
  const front = LADDER_TOP + (10 - k) * RUN, back = k < 10 ? front - RUN : -9, height = DECK + k * RISE;
  box(ship, LADDER_X0 + 0.07, height - 0.07, Math.min(back, front - 0.22), LADDER_X1 - 0.07, height, front, "s", { ...ladderPart, fill: 0.65 });
  STERN_STEPS.push([SX + 1.5, SX + 1.9, back, front, (x) => bob + height * rc + rs * (x - SX)]);
}
ladderSide(LADDER_X0, LADDER_X0 + 0.07);
ladderSide(LADDER_X1 - 0.07, LADDER_X1);
// A stringer from x0 to x1, from the deck up to 0.1 m over the roof, and its handrail 0.9 m above the treads' front
// edges and then the roof. Both come in short pieces, so the boxes rays test round these long slopes stay small.
function ladderSide(x0, x1) {
  const foot = LADDER_TOP + 2.9 / LADDER_SLOPE, newel = foot - 0.05, mid = -8, x = (x0 + x1) / 2;
  const rail = (z) => [x, Math.min(nosing(z), 4.8) + 0.9, z], pale = { ...ladderPart, fill: 0.7 };
  const stringer = [-9, -8.4, mid, -7.5, foot], handrail = [-9.3, LADDER_TOP, -8.4, mid, -7.5, newel];
  for (let i = 1; i < stringer.length; i++) {
    const z0 = stringer[i - 1], z1 = stringer[i];
    solid(ship, [[1, 0, 0, x1, 0, 0], [-1, 0, 0, x0, 0, 0], [0, 1, LADDER_SLOPE, 0, 4.9, LADDER_TOP], [0, -1, -LADDER_SLOPE, 0, 4.38, LADDER_TOP],
      [0, 1, 0, 0, 4.9, 0], [0, -1, 0, 0, DECK, 0], [0, 0, -1, 0, 0, z0], [0, 0, 1, 0, 0, z1]],
    [x0, Math.max(DECK, nosing(z1) - 0.42), z0, x1, Math.min(4.9, nosing(z0) + 0.1), z1], "o", { ...ladderPart, fill: 0.45 });
  }
  for (let i = 1; i < handrail.length; i++) beam(ship, rail(handrail[i - 1]), rail(handrail[i]), "s", pale, 0.05);
  for (const [z, y] of [[newel, DECK], [mid, nosing(mid) + 0.1], [-9.3, 4.8]]) beam(ship, [x, y, z], rail(z), "s", pale, 0.045);
}
// The ship's wheel stands on the quarterdeck behind the ladder's top, with its axle along the keel and its plane
// across the ship: a rim, eight spokes that end past it in thicker handles, and a brass hub on an axle
// that rests on a turned pedestal. The level spokes span the wheel, so they and the pedestal block walking; no part
// casts shadows.
const HELM = [SX, 5.8, -9.8];
function shipWheel([cx, cy, cz]) {
  const part = { spot: "helm", fill: 0.7, solid: false, shadow: false };
  const at = (r, a, back = 0) => [cx + r * Math.cos(a), cy + r * Math.sin(a), cz + back];
  for (let i = 0; i < 16; i++) beam(ship, at(0.58, i * Math.PI / 8), at(0.58, (i + 1) * Math.PI / 8), "o", part, 0.07);
  for (let k = 0; k < 8; k++) {
    const a = k * Math.PI / 4, spoke = { ...part, solid: k % 4 === 0 };
    beam(ship, at(0.12, a), at(0.58, a), "o", spoke, 0.04);
    beam(ship, at(0.58, a), at(0.92, a, -0.12), "o", spoke, 0.05);
  }
  disc(ship, cx, cy, cz, 0.16, 0.24, "y", part);
  disc(ship, cx, cy, cz - 0.16, 0.12, 0.08, "y", part);
  beam(ship, at(0, 0, 0.12), at(0, 0, 0.38), "t", part, 0.05);
  column(ship, cx, cz + 0.38, 0.16, 0.1, 4.8, cy, "o", { ...part, solid: true, fill: 0.45 });
}
shipWheel(HELM);
const SHIP_BOUNDS = [Infinity, Infinity, Infinity, -Infinity, -Infinity, -Infinity];
for (const { bb } of ship) {
  for (let k = 0; k < 3; k++) {
    SHIP_BOUNDS[k] = Math.min(SHIP_BOUNDS[k], bb[k]);
    SHIP_BOUNDS[k + 3] = Math.max(SHIP_BOUNDS[k + 3], bb[k + 3]);
  }
}

// The gangway hinges between the rocking deck and the dock, so its planes are rebuilt per frame.
const gangway = solid(world, [[0, 1, 0, 0, 0, 0], [0, -1, 0, 0, 0, 0], [1, 0, 0, 3.1, 0, 0],
  [-1, 0, 0, 0.55, 0, 0], [0, 0, 1, 0, 0, -0.6], [0, 0, -1, 0, 0, -1.8]], [0.55, 0, -1.8, 3.1, 0, -0.6], "o",
{ spot: "gangway", solid: false, tex: (x) => ((x + 9) % 0.5 < 0.07 ? "-" : null) });

// ---- Interiors: the house and the ship's cabin, separate rooms with the same materials and glyph renderer ----
// Each room stands in its host frame (the world, or the ship's frame for the ship rooms) at `at`, turned half round
// when `flip`. Their windows are openings cut through the walls where the outside walls frame their panes, so a ray
// passes from the room into the outside scene (lookOut) and from outside into the lit room (lookIn).
function roomFloor(x, y, z) {
  return (x + 9) % 0.55 < 0.025 || (z + 9) % 2 < 0.025 ? "-" : null;
}
// An axis-aligned wall box bb of `list` with rectangular window holes [a, b, y0, y1], and a door hole if any, cut
// through it: a and b along the wall's long axis (x or z). Returns each window hole as a box through the wall, 0.25 m
// deeper on both faces.
function cutWall(list, bb, windows, door, mat, o) {
  const [x0, y0, z0, x1, y1, z1] = bb, alongX = x1 - x0 > z1 - z0, t0 = alongX ? z0 : x0, t1 = alongX ? z1 : x1;
  const part = (a, b, c, d) => (alongX ? box(list, a, c, t0, b, d, t1, mat, o) : box(list, t0, c, a, t1, d, b, mat, o));
  let u = alongX ? x0 : z0;
  for (const [a, b, c, d] of [...windows, ...(door ? [door] : [])].sort((h, k) => h[0] - k[0])) {
    if (a > u) part(u, a, y0, y1);
    if (c > y0) part(a, b, y0, c);
    if (d < y1) part(a, b, d, y1);
    u = b;
  }
  if (u < (alongX ? x1 : z1)) part(u, alongX ? x1 : z1, y0, y1);
  return windows.map(([a, b, c, d]) => ({ bb: alongX ? [a, c, t0 - 0.25, b, d, t1 + 0.25] : [t0 - 0.25, c, a, t1 + 0.25, d, b] }));
}
// A cross of glazing bars w wide through the window hole h = [a, b, y0, y1] in wall box bb, and a sill under the hole,
// w past each end, that stands `out` into the room on side `inward` (+1 or -1 across the wall).
function glazing(list, bb, [a, b, y0, y1], inward, w, out, mat, o) {
  const alongX = bb[3] - bb[0] > bb[5] - bb[2], t0 = alongX ? bb[2] : bb[0], t1 = alongX ? bb[5] : bb[3];
  const part = (u0, u1, c, d, n0, n1) => (alongX ? box(list, u0, c, n0, u1, d, n1, mat, o) : box(list, n0, c, u0, n1, d, u1, mat, o));
  const m = (a + b) / 2, ym = (y0 + y1) / 2;
  part(m - w / 2, m + w / 2, y0, y1, t0, t1);
  part(a, b, ym - w / 2, ym + w / 2, t0, t1);
  part(a - w, b + w, y0 - w, y0, inward < 0 ? t0 - out : t0, inward > 0 ? t1 + out : t1);
}
// A flame's glyph and colour at height y in its box b, from the base to the tip: an orange core, golden flame and
// pale tips. Flames keep these glyphs, so the idle room still needs no redraws; the room light carries the glow.
const FLAME = [["#", "rw6"], ["*", "l6"], ["'", "l7"]];
function roomFlame(y, b) {
  return FLAME[Math.min(2, 3 * (y - b[1]) / (b[4] - b[1]) | 0)];
}
// Big brick courses with staggered joints, along whichever horizontal axis the face runs. Each joint starts
// another colour run in a text row, so the bricks stay large and only line the firebox.
function brickBond(x, y, z) {
  const u = x + z + (Math.floor((y + 9) / 0.2) % 2) * 0.25;
  return (y + 9) % 0.2 < 0.025 || (u + 9) % 0.5 < 0.03 ? "-" : null;
}
// A row of books standing at height y0, at most h tall: eight spine colours, uneven heights and dark gaps,
// along whichever horizontal axis the row runs.
const SPINES = "rbgoynhM";
function bookRow(x0, y0, z0, x1, h, z1) {
  box(room, x0, y0, z0, x1, y0 + h, z1, "n", { tex: (x, y, z) => {
    const u = (x + z + 9) * 15, k = Math.floor(u);
    return u - k < 0.12 || y - y0 > h * (0.6 + 0.4 * hash(k, 5)) ? "p" : SPINES[Math.floor(hash(k, 7) * SPINES.length)];
  } });
}
// A fireplace in the middle of the back wall: hearth, brick jambs and lintel, sooty back, mantel, a smooth brick-red
// chimney breast, and a fire of embers, logs and flames.
function fireplace() {
  const brick = { tex: brickBond, dim: 0.75 };
  box(room, -0.85, 0, 6, 0.85, 0.06, 6.8, "t");
  for (const x of [-0.7, 0.4]) box(room, x, 0.06, 6.42, x + 0.3, 1.15, 6.8, "r", brick);
  box(room, -0.4, 0.85, 6.42, 0.4, 1.15, 6.8, "r", brick);
  box(room, -0.4, 0.06, 6.72, 0.4, 0.85, 6.8, "p", { dim: 0.15 });
  box(room, -0.8, 1.15, 6.3, 0.8, 1.25, 6.8, "o");
  box(room, -0.65, 1.25, 6.48, 0.65, 3.4, 6.8, "r", { dim: 0.55 });
  box(room, -0.3, 0.06, 6.46, 0.3, 0.1, 6.7, "r");
  for (const z of [6.48, 6.6]) box(room, -0.25, 0.1, z, 0.25, 0.2, z + 0.1, "n", { dim: 0.5 });
  for (const [x, z, r, h] of [[0.22, 6.64, 0.07, 0.3], [0.1, 6.56, 0.1, 0.5], [-0.04, 6.59, 0.13, 0.62], [-0.17, 6.56, 0.09, 0.45], [-0.26, 6.64, 0.06, 0.28]]) {
    column(room, x, z, r, 0.01, 0.2, 0.2 + h, "l", { tex: roomFlame });
  }
}
// A bookcase against the left wall, behind the windows, with a row of books on each shelf.
function bookcase() {
  for (const z of [5.65, 6.7]) box(room, -3.8, 0, z, -3.38, 2.3, z + 0.05, "o");
  box(room, -3.8, 2.3, 5.63, -3.35, 2.36, 6.77, "o");
  for (const [y, end, h] of [[0, 6.65, 0.42], [0.6, 6.4, 0.34], [1.12, 6.68, 0.38], [1.62, 6.25, 0.3]]) {
    box(room, -3.8, y, 5.7, -3.4, y + 0.05, 6.7, "o");
    bookRow(-3.74, y + 0.05, 5.72, -3.44, h, end);
  }
}
// A wooden chair at (x, z) facing +z (facing 1) or -z (facing -1): four legs, a seat and a back.
function chair(x, z, facing) {
  for (const dx of [-0.2, 0.16]) for (const dz of [-0.2, 0.16]) box(room, x + dx, 0, z + dz, x + dx + 0.04, 0.45, z + dz + 0.04, "o");
  box(room, x - 0.22, 0.45, z - 0.22, x + 0.22, 0.5, z + 0.22, "o");
  const back = z - facing * 0.2;
  box(room, x - 0.22, 0.5, back - 0.025, x + 0.22, 1, back + 0.025, "o");
}
// A leather armchair facing +z from its corner at (x0, z0): seat, back and arms.
function armchair(x0, z0) {
  box(room, x0, 0, z0, x0 + 0.75, 0.42, z0 + 0.7, "n");
  box(room, x0, 0, z0, x0 + 0.75, 0.95, z0 + 0.18, "n");
  for (const x of [x0, x0 + 0.61]) box(room, x, 0.42, z0 + 0.18, x + 0.14, 0.62, z0 + 0.7, "n");
}
// A clay pot with a two-tier leafy crown standing at height y, `size` times a 1 m plant. The crown uses cones, not
// ellipsoids: an ellipsoid would add another object shape to the room's ray loop and slow every room frame.
function plant(x, z, y, size) {
  const top = y + 0.36 * size;
  column(room, x, z, 0.16 * size, 0.2 * size, y, top, "r");
  column(room, x, z, 0.34 * size, 0.08 * size, top, top + 0.6 * size, "M");
  column(room, x, z, 0.24 * size, 0.01, top + 0.4 * size, top + size, "M");
}
// A woven rug flat on the floor: a pale border, a brown band, then pale diamonds on red. It does not block walking.
function rug(x0, z0, x1, z1) {
  box(room, x0, 0, z0, x1, 0.015, z1, "r", { tex: (x, y, z) => {
    const edge = Math.min(x - x0, x1 - x, z - z0, z1 - z);
    if (edge < 0.2) return edge < 0.12 ? "y" : "n";
    return Math.abs((x + 9) * 2 % 1 - 0.5) + Math.abs((z + 9) * 2 % 1 - 0.5) < 0.2 ? "y" : null;
  } });
}
// Framed public-domain paintings; CREDITS.md names each work and its source. site/art.py writes ART: per work a
// palette (a material and a colour level per colour), the texture size, then the texture at full, half and quarter
// size. A texel is one character: its palette colour times the ART_GLYPHS length plus its glyph.
const ART_GLYPHS = " .:-=+*#%@";
const ART = {
  wave: ["k3m7n7t7w1w5w7", 120, 40,
    ")(';?;??????????????????????????@???@@@@@@?@@?@@????@@@@@@@@@@>>>>>@@@@@>>>>>>>>@@>@>>>@@@@>>>>>@@@@@@@@>@@@@@@@@@@@@@??''';?????????????????????????@@@@@@?@@@@@@>>>>>>@@>>>>>>>@@@@>>>>>>>>>>>>>>>>>>>@>>>>>>>>>>>>>>>>>>>>>>>>>@@@@@@@>>>@???'''???;';;??@@@?????????????@@@@@@@@>>>@@@@>>>@@>>>>>>>>@@@@>>>>>>>>>>>>>>>>>>>>>>>>>>>>@@>>>>>>>>>>@>@>>>@@@@@@@>@>>@??'';???)'bg;?????????????????@@>@>@@@@???;;155@???@>@@@>@@@@@@>>>>>>>>>>>>>>>>>>>>>644444>@>@@>>>>>>>>>>>@>@@@@@@>>@>>@??(';???<'Dhd??@@??????????@@@@@@???21544444445Ihhhd????>>>@>>>>>>>>>>>>446>>>>>66444444446>>>>>>>>>>>>>>>>>>>>@@>>>@>>@??(';??+(+Cgd??@@@?????IJJIJJHJ?154444444444463edhgi5gh>??@>>@>>>>>>>>4444444444444444444444666>>>>>@>>>>>@@@@>@@@@@@>>@??''''<')ECid??@@@@@@IJJJJJEII544444444465hhh_fhddiggehfgii;;?>>>@>>>>444444444444444444444444444HH>@@>@@@@@@?@@@@@@?@@@??'')%)')IChd???@@@IIIJJIG366464461d15645YddfYbddhfddbdhdhffd?@>@@@@@I646444444444444666444666664HJ>@@@?@?????@@@?????????'''%)'),_[d??????IIIIEE56664655/debXR/[YYXXRRRfhfgghfhddhdh=;??@@JJJHJJHHH6666466666666646@@>>>>@@????@??????@@@?@??????(')$)')%YYY''????;GEIHJ664441^Z^f^YRRRRRWRRRRRR[dhddddhggdhh??;?@JJJJJJJHHHJH6666665JJJJJ>>>@@@@@????????????@@?????????(')%%')%Y[)'''?;9EJHHHHH645/[ZRWRRRRRRRRRRRRRRRRRdifhdghihig4giddeddJJJJHHJJH6666HHHHJIIJI@@@@?@@?????????????@?????????(('&)()()))(''('JJJJHHHH666XRRRRRRRRRRRRRRRRRRRRRRWWcfhdhdehdidhhhhhiIJJJJJHH6666J65JJHJHJ>@@@@@@@??????????????????????('')('''()''))566HJJHJH6666/RRRRRRRRRRRRRRRRRRRRRRRX]ghfhhdhdhhehgggfGEJJHHHH6666666HHHHHHHJ@@>>@???@@????@@@?@?????????)'''(('(()))E5666HHJHH6664441R.RRRRRRRRRRRRRRRRRRRRbdhhdeddifigdhhdeIJEIJJJJJH466666HJJHH6HHJHHHHJ@@@>IJJJJJIJIJIJJJ@@@?[%%WWW&&DGIIII666HJIFE6644465g4ghdRRRRRRRRRRRRRRRREIIJhddhdhhhg4hffdIJIIJJJJJHH66666JJJHHJJJJJJHJHJ66HJJJJJJJJJJJJJJJJ>@XXXXW[GIIJJJII]fhhdYfi666643eddhgdaRRRRRRRRRRRRRRJJJHHJhdhdhIIG/gdddGCIIJJJJJJH6666HHHHHJHJHHHHHJHHHHHHHHJJHHJJJJJJJJJIIWRR?IIIIIIJJIG^ehhf^Y^E]/1g^fhdfhhghgdbaRRRRRRRRIJJJJHJJJJIJHHICIhdhJIJJJJJJJHH666HHJJJHHHJJHJHJJJ66666HJJIJJJJJJJJJIIIJ???dfG^Z[Y]G[WZhgg]^[^W_ehddehdhifdddhhhdRRRRRRRIJHJJHJJJJJJJJJJIEgFIIIJIIJJJJH6HHHJJJJJJHJJJJHJJJHJHHHHJJJJJJHJJJII5445???h_[[Z[Y^YWXXWWXbe_^[[fdicaXfaRXRdfddhfRRRRRRRIJJJJHJIJIJIJJIJIIIIIIIJJJJJJJHHJJJJJJJJJJJJJHJJJHJJJJJJJJJJJJJJIE544453?;^[[[^ZZZY^[XWXRRXh_Y_^^hgdbcW[XXRRRWb[WRRRRRRWJJJJJJJJIJJJJJJJJJJJJJJJJHHHJJHJJJJJJJJJJJJJJJJJJHJJJJJJHJJJJJJI544455dd'Y[[Y)$X[^WY^WWRRRRb^ZY[Yhdhhidf[RRRRRXXXRRRRRRRGJJJJJJIIJJJJJIJJJJJJJJJJJJHJJJJJIJJJJJJHJJJJJJJJJIIJJIJJJJJJIE6444445Y[^YZ[$%^XXRRRRRRRRRRYZ[[[RRcfYYhdWRRRRRRXXRRRRRRRREIIIIIIIIIIIIIIIJJIJJIIIJJJJJIIIIIJIJJJJIJJJIIIIIIIIIIIICIEC5444653hY[WY_[cccdYWRRRRRRRRRRRWRRRRRRR[Y[XRRRRRRRR3/RRRRRRRRRIIIIIIIIIIIIIIIJIIIIIIIIIIIIIIIIII?IIIIIIII?+'''''FEG%))364444hdefRRRYYhdhdfhfbWRRRRRRRRRRRRRRRRRRRRRRRRRRR34444413/RRRRR()((''''+???????????????????;;'''''((())))9%%%%%%&$R&3544444hhh^WRRR^[^deYZhhhdZ[[$XRRRRRRRRRRRRRRRRRRRW054444444444/RRR&%%)%%%%%9====<=============9=%%%%%%%%%%WWWWWWXWXWX[14444663hbbWRRRRY^Y[ZZYhiddW[Y%%%[WRRRRRRRRRRRRRRX3644444444444443bRXWWWZWWWWWWWWWWWWWWWWWW%&WWWWWWWWWWWWWWWWWWWXWWWW[ig444461RRRRRRRRRRf^[XX[WWRRRW[W%)Y[ZZ^Z[WWXWRRRRR/54444445235444446ddbXXXWWWWWWWWWWWWWWWWWW/563WWWWWWWWWWWWWWWWWWWWW3561i123.RRRRRRRRRRRhh?WRRRRXRRRRR[[W[[Y^[ZWWW[WY15644444455hddh644444442h4ghddWXWWWXXXXXXWWW^]4445g^WWWWWWWWXXWW%%)^]]44445bbWWWRRRRRRRd15gg???8RRRRRRRRXXW[Z[bbb(DXWZ564444465641hihdb14164644453hdfgg^WWWWWWXWW[Y^[XW050[h]][XXWW)%)))('i5i531//^^YWWWZR]RWcdggggi????dRDRRRRRW.[^IIEEEIIIJg6464446d/56hfeedggdhhg1dg164hhddggg][WXXaXXXXXWWXXXXXXa$XXXX&)))+*ghd[[bcbbbfd]]]]YWRbhggigggh??@IIgIIJJH6666gJHHJJJFehhh565hhddhf33d151hihhhhiccd25gie[W^iR[]gRiRRRWWWXWWWW[ffedddgihhf//22b[ZY_]]]hfRW.RcfgggiihfbRR??IIhhEEIJH666hhhIHJJJhdfhhdgggdhhhdggg445hhdgfaRWWXYY_Y]ZWXc_WWbhaWY]]]]]5g5555555ghhgih5646]]]Y[WWWWXRRX0hgghhhbRWWXRR????hebefYdhhdddhiCGIGdeihheh64444ghddh155dhhg5RRWW[%[WWW]][aXWXRRRWXRRigggg5566gggggedig551//^Z[WWWWWWR15gggbcaRRRRRRRR?????I]_]^[hdhhhhdRRfYY_hehdg55256gdddhfdhfgdh4/RRRRRZWWWW[Y_][WRRRRRRRRRR1555/0/15gihY[WWXWWWWWRXXXXWdggg5gggRRRWWXXXXX????<RR[fYRXcccdRRRR[^YYY^gedeidfididdedhf]Ydhg4RRRRRRR[WWWWWWW[WWWRRRRRXRRRRR]YWXaabRWRXXXWWWWRRRRCIgii^Z[[WXRXXXWRRRRR??;RRXRXWRRRRRRRRRRRR^Y[YYYhhdhhdhdfhgcaRRW[YdhigdRRRRRRRW[%%%W[%WW%))%&$RRR$$$$&W&$XXXXXXXXXXXZGJHHIhhd[[WWWRRRRRRRRRRR;;RRRRRRRRRRRRRRRRRRRRRRRRRfdibfhehgg53XRXWXRdffhggRRRRRRRR&%%%%%%9%%%))))))))%%%%%&%$&$WWWZYR]IIIRRRRRRRRXXXXXXaRRRRRRR?:RRRRRRRRRRRRRRRRRRRRRRRRRRaIgiihchg6IRYYWXRRRRRihJghRRRRRRRR$%(+?'''''(')())))))))%%%'^]_^[RWRRRRRRRRRRRcbbbehhhddefbW?RRRRRRRRRRRRRRRRRRRRRRRRRRRRIIde[XXb[WWXYYXXRRRRRRZdhI]RRRRRRRRXR8WWXX$&&&$$$&%fdigHHggecaaaaaRRRRRcbfhgiiiiiihhhhhhhhi%RRRRRRRRRRRRRRRRRRRRRRRRRRRXZX[XXY[^dWYYZ^YdRRRRRRRWWWZhhIhRRRR[RWWWWWW[[Y^]]IihhhhEEhhhiiiiiiiiihhhhhhhhhhhhhhhhhhhhhh",
    "(;;????????????@@?@@@@@@@@@@@@@>>>@@>>>>@>>>@>>>>>@@>@@@@>@?'??;<?@???????@@@@@???@?@>>>@@>>>>>>>>>>>>6>@>>>>>>>>@@@>@@?''+')??@???@@>I?@5644ghhhg?@>>>>>>>44664444466>>>>>>>>@@>@@?')'');?@@@JIIIHHI5452dedhddhd;>@@>H4444444444H>>>@@@@?@@@???'%(()(??IEIIH45dRRXWRRRbdhdhhd??@JJJHH666HHHJ@>@@??????@????(%))))';EJHH6/WRRRRRRRRRRbfhhhghdhIJHJH66HJJJ@@@@???????????(((())'HHJH665BRRRRRRRRRRXhddhhhhhhIJJH66HHJHJJ>>@@@@@@@@@??$$bbdIIighh66gEghcRRRRRRRIJhhdhhhdhIJJJ66HJHHJHHHJHHJJJJJJJI)^hh^ICdideddhddhh_[RRRRJJJJJJJIhhIJJJJHHHJJJJJJJHHHJJJJJIJJ?dYYZYXRRf^Y^dccacRYRRRRJJJJIJJJJJJJJJJHJJJJJJJJHJJJJJJII46hd[[WWWRRRRY[[Y^^WRRRRRRRGIIIIIIIJJJJJJJJIJJJJJJIIIIIIIE6451[YZ[dWXRRRRRRRRRRRRRR1/0XX[EE???IIIIIIIII????EEFGGGCDC1445dRRYYY^]Y[WWRRRRRXRRR144444/XW[[99%%C%%%CC[9999WW&&&$WY645/WWRRdXXWWXW[[YYRWW0/5446hh4441Y[[WWWWWWWZ]]YWWWWWWW%Y_]_YWXXWWei?^WXXRX[^Y^fdg44gigddhh555ghd]YWXXXWWWWW[XX[fhhdY[[^^YY[figi??hhgggigHgddh51hdhgghhf[WdheW[[^[YY[[edhhhihhidZZZWXW^]dfcR??hddddhhDddhdggghdhhdhYXW[W[YWWXXXW^]gdigheff[WWXWY]]]WWRRR?=WXbRRRXWYfeddhhdhbbfd][XXXWWW[&&W$$$&&$$$XXXXWW^RRZ[WWWXRR)RRRRRRRRRRRRXedhdg[WWWW^_WXXXWWYYY^))))%%%[[ZYY[WaaacWWWWRRWRRRRRRRRRRRRR[[cWYW[[WXXW[dRWWW$&&&%%%)(+,IYWWWW[ZRhhhhhhhh",
    "''?????@@@@@@@@>>>555JI>>@@@@?'';@@IIJ@>?;h??>>>444HH>>>@@@?)));IJICWRRRfdhhhJ666JJI??????%%'III][WRRRRhhhEIJHHHHJJJJII@^)dWC^^[[RRXJJJIIIJHJJJJJJJJJIY[WXXWW[XX0X[IIIIIIIIIIEEdEJ]W[WW[WWXWYg5]Y[WDWWCGDDWb[^^bWW][[Yhdhghhhhe]Y[WWW[[Z^^Z[[YY[?[[Wbddhhee^XX[WWWWZ[[WWWY^WWXWRXRRRaf[YWWWWWWW[%))^[[WW[[[["],
  palermo: ["G7k1m2n3o4r5s0s1", 114, 41,
    "rpppllleffefeffffffdefbfedlllllllllppnnn99999999=99============999=9999999==99=9999=99999999999999noogggpppponn99=plffbccccccc----accca--aacbbfllllllllpllppppoooo9999oonooppppoppllplllllppppppoppppoppplllllllllllllffffbbbfflllpolffbba.------------------accbbmmfbfllllllllpopppp999pplpppppppllllllplllllllppplpppplllllllllllllllbbbbbbbbbbbbblohbccc----------------------------cbbbbbbbbfbflppo999ropppppppppppppppplllllllllllpppoopppllmfmmlffbbbbcbbbbbcbbbblfbca-----------------------------accbbbbbbbbbbbbfffdpoppoonoooonppllllllllllllllmflllplpopdfffeffbbccca.a-accacbbldbc------------------------------ccbbbbbbbcbbbbbbffllleflpplloppplppplllllpppll8ddfd8flmlllfeefbbbbbca---.`----bblba------------------------------cfeffffbfffbffffdllpllffmmfbflpppn999oplpllpo999999999:pl::lpdfffbbbccc-acc..---blc------------------------------bfeeddddfffffddddppnplllllleddllllp9==;EII;qq=999999=9==<=99opr9:lllebbbcbbbb----kl.------------------------------bbeddllefbfffdlpppppnoopppoppllllp:999999999:b9998mlm7b79=9<9::99nppldfbbbbbbc---kl.--------------------------..-..bbfhpphddeeeflnoopoopppppopppponGEG=9=999=:ff88ppopoolmlllpllleelonpdefffbbbb.--kl.-------------------------aaa---..cclnolhdeddlp999nppllponnnrsqEIJJ;<?I??9fbh==9nopppppplplpldffdpnpefddffbbbc.-kl-----------------------.--..c.---..bh::plledllp9999pplllpppppppEIIClpqGDdfffg;===99oppplpppplleeeddeffbbfbcbbb.abl----------------------------c..-...cfgrrpl:pppC9==99ppppppplllprDllppllllddfhEJ;I;=99noo9nooopledefffffbbbbbbbcbbl-------------------------------...bbbbedpnrrqq;;;;;<=9999pppllllllllllprllleddfBCEI;<<F=99noollllldffffbbbfdfbbffp-----------------------------..ccbbbffffff8lllC9=99===;;==999:plllllppprlll8ddllhHH>>IH?;=99npppplldddddedfc---ccl.--------------------------.bbbbbbffffffffllpp:9999999999999999nooorGqrplrMMMrolBBDN<EI==99=9nppoornpffbb.-----..ld0.------------------------cbbbbbbfllpppplplpo999===99====999=EISSEEIINnPTSSSSSPIIIEEF==999:9999opnplmbbc.------kl=WXX/dlkbbff0----------...--ffffefdlllppponn=99<;J;99=<;EEEQPIJJ''J',+++RRRRTSSRHIIIIEE;===999=99npppplfc-..cb-.klVVVXXVVVhdbb.---------------ffbfffllllon9nn99==;FEC9==<EEIHRR+,,,********,,,TSSSSJIIIIIIIII=9==999pppppdfbcbbbbbblVVVXXVXWWVla-----------------bffelllllll8llpr=9olpp9=;;?>TOSR,****************RTSSJJIJTRHJEWV9=;F99oopl8fbbfellemlXXWWWXVWWWW/-----------------.dfdllllllllllpp::oooo99999=GQQQ)******************RTTTSMNLdfBbUWJJIE<9999==999oooppp9WV0----0VW-------------------bllllllllllllpp9=GEIJO9===?J(+,)(+HJ+,+*,,********,RRRM[YbhgggbDEIII;<===999999=GGG=9=V-------W0-----------------.dflloo99GGFrnpGEIIJJSTRR,,+,*,**RSSSS+*,((,***********+*gbbc.1fEIHIEG=9999=====<;;;?==V-------gf-----------------.fEEGG=FEEEIIIE;IIIJSSSTRR,***+++++++,*****++''++*******+bbbbb.-CIIIIIIJIIEF====GFGGEpV/-------/.-----------------.gEEIIIIEIIHIIEGFIIJHSTSTTR+,***********************,,,*%bbbbb../IHHHIJJIIIIIIIIIIIIIb--------.-------------------0WYGIIIEEEJJIJHIIJJIOSSSTTRRR,*********,+RRR*,**,***,,,,bbbbbbb..gPSJHHHHJIJIJJIIJIIIb-------------.-..-----------0XWCIEIGDIIIIIIIJSSSSSSSSTTTRRTRR++++++++RRTTSTRSRRRRRRTfffbbbbbcepIIIIIIIEIIEIEEEIIIb--.------..------------------V[XGIJXXEIHHSSSSSSSSSTTSTRRRRRRRRR,,,,,,RRTTOSTOSSTTTTOfffbbbbbcbllEIIIJGCEIIIEIIIIIXVVVXVUbUVVWXDA.--------------.XXCIFXVCIEQSSTTTSRTTRRSTRRRR,,*++***,,,,ROHOSRQSTSTRSSMWWWWgebbbmoDEIEI=9GIIIIIIIIIVVVVVVfeVVXW[EEQQMMMN/---------fdfehfll9GFEQPQQMEIIOSOSTTSS***RS****,,*+IIIHJEISSTTTTT[WWWhhgifdg=CEHHI==JJIIIIIIIhfehffbbVVXWEIISSSOOSSVbbbb.----cbcbb..0//fbfBVDFIIOOOSSSSSTR+RSR,,,,,RREEEEEEEHRRRRTRLl8ebbfbbbf89III;==;IIIEIIIIfcbcccbVVWWEIIOSSSSSSSQVbhbb------```---`--baUUBDCGFHSSSSSSSSSSSSSSSSSSSSJSSSIEQQQSSSSP9caccccbbbb9==C====GG=9===<c```abVWW[[EEOSTTSSSRRTEDZ[^W----fcd.//f/---1CCEIIJJJSSSSSSSSSSSSTTTTTSTSTTTTSSSSSSSSHJC888bffeffl99:8dh:88l:9====bdeWWEWXX[WWVWMQQOR,,++,HQQRWXWVbicf-adhg.--4[IIIIJJJHSSIOOMMSSSSJSSSSSJJHSSSSSSSSJJIII=999=9npppopnnmbkkkkkpn999=fffVZJ[UUXWW[VWSRO'**,**SQTSXZ_[Uff`.a.cUU--fBDDCGGGGCQEGB.-6EOOIIJRRSOIIIJIOPMQJIIIIEG99999opppponnplhhhhhllp8lpodVXW[G[0UWW[XVVMOQV$***+OSTM,*,VUVX-.a.`b/33/.----cb--..--.---/GGISRRRSHHJIDBb-CIEEIIE99pppllppppppllllfffellffelpW[[WWWW--XW[IVOQBUC[P'*TOOON+*,VVUBA-abbU---------.--------------7MSRTOOIEe``fgopnGGCrpplllllllpplllleffbbbbbbfbflVWVUU[XUUVWWZ[^]VUU[SSRSOQ[Y^'^YZYYZE[WWW------------------------f99M=9CpppmlfbmpppppllllllllpllpplmkbccbbbbbbbfelVVVVVVXVUVXXWXXVVXW5W000VVVXLNLXXCCCCXVVV...fc-------.3------bacffg888:haclllefebfblllmlllllllppllllleffbbcbcbbblpVUUUUUVVVVVVUUVXWVUUU```UUU`aaaaaaacc---````fcbba-----`bbkllbccaaackkkkbbbmlmkkbfbbblppppppplpppllpplllllllfbfbblpXpl/VVVVVVVVllXWXVl.bccbbbbbbcabbbbca---ccabcbbcccb.0.bffllllpphg99ggphg9gpppppgg9gnr999999=9999999999rnnoooppd==9",
    "plfbbbbbbbbbbfelllpponn99999999nnnoon99999nnooppppllllpp9lba-----------.kbbfflll:99:ppppplpplllplp:pllllllfbbkkbklbc-------------aacbbbbbbflplpppopllllllll8lllllmbbcaaaacfc---------------fefffffelpllmmlpp9999rnnng9nopplefbcc.--f---------------.fddeffdppopppplp99999:8:ppmlnnpophfbbb.-f----------------.bppded:nopponnqqE;;989=nppplllllhfefbbaf--------------.-cbdnppn9=99ppplopllp889=;Frnnopllefbbbbbd--------------.bbbfmlpp9====99pplponlllBCII?=9npppdefb.cfl.------------bbbfdpllo9=====9=q(%(%(SSOEEEG9999nolbca-abXXXpl.--------bffllpnnr==9=;?>H,*****,+SHIII?;999oplbbkbfXWVpW3---------flllllp9:99==QQO*********+HEGClBIE=999:oppWU---3---------llonGG9GIJSST,,,+'+*+*****,ThbgDIIF=9==GEE3.---/---------5EEEIIIEIOSTRRRRRRRR*,*****SbbbfIHJJIIIIII--------------.5GICIIISSSSSTR++++++RRTTRRRQfbbchIIIIIIIIIldec0VV.K.-----/CEDFIHSSSTSRRRRRR,RRSSSSSTQWgdbfCEICEIIIIddebVWEOOOQ.----bbbehXXNEIOSSSRTR,RRPPQOTTTVVfdfdFIEEIIIIcacVW[ISSS+IW60-cccbcUVXEIHSSSSSSTTSHHHIISSE8bbffrppoDCG=UVZXVWCQSR*ROSGEfbabf`15FEEOMLMOOSSOJJIIJOI=99npppplffhpnXWWVVWW[XX+,OQHYVUcbbb---------ADSTJIDkpr==nlllppllffffmlVVVVUWW[VXEFWgFWWWggf------.---jmnnomllmlllllllpllmbbbbklVVVVVVUXXU--accaUUU---.baacb0/0llpllllllplononnnnnopppll9",
    "lbccccbfflpg9noopppoooplllllp.------abbkmlllppppplpplmkkab--------.dldoppprqsoopoppdbbb-------.klpn=99poDlpq=9pllfbbe..----.mlp9=9=EI))JE;=9npbabid3----.lllC9=?+****HI=9ECCCof`b----0=EIESTR*,*,*RSbeIIIEIfbVd0--bgCIJSSRRRRSSTOhfgIEIIUVWYSONbccbhQSSSTRSOSSpml=CG<XWXW[]^^ebbblllLMSOnqqnppl88lVVVXVVVVVdca-jkbfplllppppplll"],
  ship: ["k0k1k3m4w4w5y7", 66, 42,
    "VVV0..00.....--#############$.&#######--......0VVVVVVVVVVVV0000...VV..V000.....--##############--#######---....00VVVVVVVVVVV0..0....0.0/V/00.......-#############$-KKKK........0.VVVVXVVVVVVV.......0...00VVUV00...-------..$###$%VXDDCDCCCCCDDM3NXXXXVVXXXVVVV.....0.....0.VVVVVV0..--....000/LNXMQO=<<<;;;;;<===OOCCWMMMMMMXVVVV......-.VVVVVVVVXXVLVVVLLLNMMQQCPO<;?hhhhhhhhd????;;<GGGGPQQMMMMNXVVVV0...NXXXNNMMMMMMXXWMMMQCGGGF;??hhiiiiiiiihh@@?????;EFGGOQQQQQMMXXXVV00MMNMMMMMMMQQQQQCGGGF<EEE??>igggggggggiiiihhh@???EEFGOOPQQMMMMNXVVVMMMMMMMMQQQPOOGFEE;???????higgggggggiiiiiiiih>@??IIESOOOPQMMMMMXVVMMMMMMQQQPOOGFEEE????????hiiiggggiiihhiiiiiiih>@??IGOPPPQQQQQMMMXVMMMMMQMQPOSEEI????@@@>hiiihhhigiiihhhdhhigggggi@??EGQQQQQQQQQMMMNXPCOQQMMMOOFEI????@?@@hhihd;<;dhedh?EFF;hhiiiiih@??;GOQQQQQQQMMMMMMFEEOQMMMQOGFE?????@@hhiiiihd?hgg>?;EEE?hhiiiihh@@??;EFGOOPQQQQQQQQEFGOQMLNMOGEI????@>@hhhhhhhhhhhhh????@>hhhiihhh>>@@??IIEFGOOOOPPPPGGGGPMMLMMGEEI??@>@EFI;??@hhgggggh@@??@hhhhhhhh@@@???IEEEEEFGOOOOOGGSSOQMM.VXCFE;??@;FEEE??@hhggggggi@??hhhggiih>@@@??IEEEFFGGGOOQQQOOOOOQMK/./WGEE?????@?d?@@hggggggghhhiiiiiihhh@@@???EEFGGOOOOPQQMMPPOOOQMU-00VMCOS?????>>>>>iiggggggiiiiihhihh>@@@??IEEFGGOOOPQQMMMMQQQQQQML.---VMQPOS??@>@???hggggggggiiihd?>@@?????;FFFGGOOPPQQMMMMNMMMMMMWV0-##$&XQOOOOO=<?@?>iiihhdhhhdfF;?????;E;SOOOOOOPQQQMMMMMXVMMMMMLV0.####$#%VMQOOSEE??@@@;==GGEEFGGGFEIEEGOOOPPQQPQQMMMMMMXXVVMXXXVV.-$#######VXMMQOGEE?????IIEEEEEFGGGGFGGOPPQQQQQQMMMMXXVVVVVVVVVV0..-########$VXQQOOGGF<;;;EEEEEEEEFGGOOOOPQQQQQMMMMNXVVVVV0...V.--....#########%VXMQMQQCCCCCCGCGGGGGCCQQQQQMMMMMMXXXXVVVVVVV0.0....-----.#########$VVNNMMMMMMMMMMMMMMMMMMMQPMMXXXXXVVVVVVVVXXXN3MM..........##########$.0VVVVVVVXXXXXXNNNNMMQPMXVVVXVVVVUVWWW[[[[[QQ........-0.$##$######$.UVVVVVVVVVXXXWWWMMQQQQMXXVXVXX+%#(N'%LLN,+XVLL0.//0.0/0-$$#########UUUUU-UUUUUVVVXMMMQPQQMUUUUU#######--$$##$QMMQMCCCCQ2/.###########)VKK.0LLLLVVVXXMQOSOPMMNNVVV&$#$###-.$####OOOGGGGGEFCK############V[995QDDMQQMMXXMQOOQOPQQMWWXWXVVVVV0..-#$$OOOSGGGGEEG*###########$M??hdIE;;SOQQMMMMMMMMMMMMXVVVVVVVXVVVVVVVVPPPOOOSSOSSO#########%.1O?>gghh@??;S9QQQMMMMMNNXVXVVVVVVVVVVVVVVVVQQQQQPPPPOOOQ$########.NO;hhggi>?????IIEOQMMMMMXXXXXXVVVVVVVVVVVVVMMMMMQQQQQQQQ.-#######.MO?>gghd?????EIEFSSOOPQQMMMMMMXXVVVVVXVVVVVMMMMMMMMMMMMM0.-#####.35O??IEEE;?EEEEEFGNLMOPPQQQQMMMMWXXXXMQMWXXVXXXXXWXXMMMMW0...$###-.UX=FFGG=GGGFGOOOOMNMOOOPQQQQMMMMMMWWMMMWWWWVVVVVVVVVLVXX/...-###-./WGIhih??EFGOPPPQMMQPQQQQQMMMMMMMMXXXXXXXXV....0000..VVV..---$$&..X[Iiggg>>ISPQQMMMMMMMMMMMMMMMMMMMXXXXXVVVVV...---....-$&--$#####..3WOEdih?EGOOQMMMNNNNXXXNMMMMMMMWXXXVVVV0.00-#####---####$#########$.VMCEGQMVL.(L.-UUUVVVVVVNNNNLLVVV0........$#######################-./MEOMMV.-#$#########$$$U...UU..........--#####################$$$..0MML.-..#############$--.----...--...-$",
    "VVV0...-########UUUUUUUVVVVVV00..VVV0...-##$###%(88XVBVVVVVVVV....0LVVL0.00VXM*Oedddd_E<=PQMWXV/0..NNMMMMMCQO=;?hggiiihhh??;OPQQMNVVMMMMQOG<;???higgggiiiih@?TOOQQMMNQQMQOEI??@>hh??@>?;higg>?=CQQQMMMEGMMQF???@hhi@@>@??hhih>??EFOPQQQGGQXVCE?@;;edhggghdhiih>@?IEESSOQOOPVU/O;?IJ?higgghiiih>@??EGOOQQMQQMXU#)QG;;??hgihihdhh??;SOOPQMMNMM/.$###VCGS??dEFEFG<;=OPQQQMXXVV0..-####&XQPO=GGGGGGOPQQMMMXLVLV...--.#####)LN33BDDMMMPMNXNVVXWM11/0.0.%######UKKKVVXMMQQNVVV-...L0QPOOO+######/333XXXMQOPMXVVV...-#OOOSSO#####%Ehh?;=[MMMMMNVVVVVVVVQQQQPP+####VFHg@?IITOQMMMMXVVVVVVNMMMMWVU##$/OffF<EGONQOQQMMMWWWWX0VLLLVV&$$-0OHHJECQQMWQMMMMMMXNVV--$$$$$####.2G?OMMNLLLLNMMNVVV0..--##########-VQX.$###UUUUUUU....-",
    "VVUU###-77.0VVV..VVXVX9=?@??EOQMV.MMZ<??@>>>ii?OQMXSMP?@?@ihdhh@EGOQOM.O??@>ghhh?EGPMM/##,=??efESOQWXVKK$##'WMMMQMMXVXXQQ*###VNNNQQNVUUUQPZ%#$E]]EPMMNVVVVNX)$$O?EOMQMMWXX#UU###VOV..KLL0.."],
  fishermen: ["G3G4G7M0g7w4w5", 100, 37,
    "aaaaaaaaaaaaaaaa``````````GCCCCDDDBBBABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABDDDBDCCCCCCCCCCCCC``````aaaaaaaaaaaaaaaaa```````````CCCDDDDBBABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABDCCDDCCCCCCCCGC`````aaaaaaaaaaaaaaaaa`````````````GCCCDBBBBBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBABDCCBDCG``````aaaaaaaaaaaaaaaaaaaa``````````aaaaaFDDBDAAAAAAAAAAEHaHHICGBBAAAAAAAAAAAAAAAAAAAAAAAAAAABDDBDC```````aaaaaaaaaaaaaaaaaaa```````````aacccXaHKFGDDBBADAAAEcbbbbaEFCBBAAAAAAAAAAAAAAAAADDDABAAAABCCCC```````aaaaaaaaaaaaaaaaaaaaaa`````````aaaaWbM3//.HH$$HCCGDaHaaa```BAADBDBAAAAAAAAAAAABBBBBBBDDDDC`````````aaaaaaaaaaaaaaaaaaaaaaaaLLaaa````acY'15446551'''[Wc``G`````KEBBGJHHICBAAAAAAABDDBAAAABCCGE`````aaaaaaaaaaaaaaaaaaaaaaaaaacb[[MZ[WWaaaacd'5644>>45,'%WXa`aWbfdQQMMHGGG`aaGDDBAABBABBDBBBBDCFC````````aaaaaa`aaaaaaaaaaaaaaaaaaacccaaXXcaaaaaaX/56>>>>?=WWY(3eWVV`aLMQPbacaa``CCDDBDBBBBDCDDDDGCGGG``````````aaaaaaaaaaaaaaaaaaaaaaaaaaccaaaaaaaac00/9989>>>>;<;551'WaaKKKaaacccaaaEGDCDCDDBCCGCDDCDCCG``````````aaa`aaaaaaaaaaaaaaaaaaaaaaaaaaXcbM166??>>>>>>>>>>>>455+'%MMMNLaaaVaaaaaaa````````EGCCDDDCGC``GG````````aaaaaaaaaaaaaaaaaaaaaaaaaXNY'154@>>>>>>>>>>>>>>>>6511'QMMMNMMNWWcaaaaa`````aa```GGGGGGGG``CCC``````````aXXXcccccaaaaaaaaaaaaWMMQ+644>>>>>>>>>>>>>>>>>444655+''(')MMNWWWXXaaaaaaaaa```````FG````G```````````aXXXcXXWWccaaaaaaacXWNMMM'164>>>>>>>>>>>>>>>>>4446555+'''(QMMMWWWWWcaaaaaaaaaaaa`````````````````a``aXXcaaXWWXaaaaaXXXWWW[MMMQ''+,?>>>>>>>>>>>>>4444446655++'''QMMMWWWWXcaaaaaaaaaaaaaaaaa`````````aaaaaaaacaaXXXXaaacXWWWWWW[MMMM)(''+,5566644>>>>444444445551'''(MMMMNWWWWXcaaaaaaaaaaaaaaaa```aa``aaaaaaaacccaaXXXXXXWXXWWWWWWNMMMQ'+++++5555666444656666446655,+'')MMMMMMWWWWWWWXXccaaaaaaaaaa`````aaaaaaaaaaacaacXXWXXWWXWWWWWWMMMMQ''+++++++5555555555555555555++++''QQMMMMMWWWWWWXXXcaaaaaaaaaaaaaaaaaaaaaaaaaaaaacXXWWWWWWWW[MMMMMMQ''''++++++++++55555++++++++++++++''''(QQMMMWWWWWWWWXaaaaaaaaaaaaaaaaaaaaaaaaaaaaaacXaaaacWW[MMMMMMMM('''(())((''++++++++++++++'+''''''''''QQQMMMMMWWWWWWXXXXXXXccaaaaaaaaaaaaaaaaaccccaaaaaaaaaWMMMMLWWN)''%NWNWWW&&)'''''''33))())(())MMMMMQQQQMMMMMMZ[[[WWWWWWWWXbbbccccccaaaaccaacaaaaaaaaaaaaaaaWWNbXcaabMQMcac[Waaa^,*>*+6465SO+'''''QQQMMMMMMMNNNNNLLLLXXXXXXXXXXXXXVaaaaaaaaaccaabaaaaaaaaaaaaaaaaaaacaaaaaLaaaaaaaaacXW:fbcccccaaaaa$$VaaaaaaaLaaVaaa`aaaaaaaaaaa``FGEGGGF`````aaaaaaaaaaaaaaaaaaaaaaaaaaaa``VUUUVUUUUVVVVV$$caaaaacbcac&&$cccaaaaV``K`aa````````````````CDDBBBBDDDDC```aaaaaaaaaaaaaaaaacaaaaVXW[WXXLLLLLLMN)'+hihdbWWY+++++++''QMM[[[bfM[Wa```aa```````aaaaa````GCGGCGG```aaaaaacWWXWWaaaaacaaaXXW[ZMQMQYMMMMNQ''&X&ccaXXX&'+'+'++'QMZ[WXVVVWWXcacbccaa```aba```aaa```EEEIIa``aaaaccbWWWWWWWWWccacWWWWWNMMMNLKLMQM``aWWVcaa`UV'*+++''(M[WNLXWWWWWWcaaaaaaaaaaaaaaaaaa```a`EGDDBBDDGaaaaaVVVVXXXWWW[fMMMMMMMMMQMXVa``aaaaaXWV````aafMM%[WXLKLW[[WW[WWWXa```aaaaaaaaaaaaaaaa```GCBBBAAABGaa```aaa`aaaVVXXLMMMMOQMLLLLLWXXXWWXW[^OQLVa```aaLWW[[fddMLcaaaVaaXcHCCG``GCGGCGECDGDCCCBGDABABBABBDaa`````````aaaaaaaacXLMQQ[[MM[WWWW[WWW%%MMWWWXaaaW[W[WWLaaaa`a`aaaEGCAAAAAAAAACGBABBAAAADBAAAABAABABaa`a`a``````aaaaaaaaXXWNNNNMQP+_QQQQ('''QMNWW[MQMMWWWWWWcaaGCHHBD`DBBAAAAAAAABCEHGAAAAAAAAAAAAAAAAABaaaa`````````a`````````VUU`aaa$cQPQQ++'(QMQ_^QMMQQ+_O+^Wa`GDBBABBFIGDBAAAAAAAAGCGCCBAAAAAAAAAAABAAABaaaaa````````````````CCCCCCCFa``JLKacbaCEKa`aaKKKHECCIHIEGGEECGBBDBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBDaaaaa``````````````CCCDDBBBBDDBAABBBHaHAAAAGIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBBCaaaaaaaa```````````CCCCDBBBBABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBGaaaaaaaaa```````````GGCCCDDBBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAAABD``aaaaaaaaaaaaaaa```````GCGCCCDDBBBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBBDDCG`a",
    "aaaaaaaa``````CDBBBAAAAAAAAAAAAAAAAABBCCCCCCC```aaaaaaaaa```````ECBBAAAABEFCAAAAAAAAAAAAAAADDC```aaaaaaaaaaa````aaaXH.EFGBCcWVGBAAAAAAAAADBAABC````aaaaaaaaaaaWWWa``b^645+'%VVXWXIGIJCBAABBBABCG```aaaaaaaaaaaaaXXXaaaa01?>?'('WVX[baa`GDDDBDCDCC`````aaaaaaaaaaaaaVVXM16?>>>>>>?53M%Lacaaa```EGCCC```````aaXcccaaaaaVWMS44>>>>>>>4455'()MLWXaaaaa``F````````aXXXXcaaXWWNMQ+*@>>>>>>4445+''MMWWXaaaaaaaa`````aaaccXXXXXWWWMM'++++?64656665+'(MMMWWWXccaaaaa`aaaaaaaacXXWWW[MM('+++++555+++++++'QQMMWWWWXaaaaaaaaaaaaacaaaaVbMNN%'%%WW%++''''(')))QQMMMM[WWWWWWcccaaaacaaaaaaaacaaacVVXVWMP%M%M%NLLLWXXLLKaaaaa```````aaaaaaaaaaaaaaXbXXXWWYMMNWZ^'(Q[WWWWX`aa```a`````CG`aaacbbbccccNW[Y[W[WWLLaaW++'Q[WWXWWaaaaaaaaa``FGCC`a`aaVVXWW[Z[WWLLLLLMLaaVXWWW[WXXVa``````````GDBBADa`a``aaaaaL[[[MQMMMQYWW[[[WWVa`aFCBAAAAGEBAAAAAAAAaa`````````GCGKKNNMNWWWWWWWWIGCBCCAAAAAABAAAAAAAABaaaa```````DBBBBAAGCAAAAAAAAAAAAAAAAAAAAAAAAAAAABCaaaaaa````GCCCBBAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABBCI",
    "aaaa```CBAAAAAAAAAABD```aaaaaaaVHHHHHHFCCAABBC``aaaaaaccXM?>;'WWaJGCGC```aaccaaa[S4>>445')WVaa`````aaccWNMQO?665*+(MWXXaaaaaaaaaWMMMM/511'(QMMWWXcaaaaaaaaaLLWW[W&MMNcaaa`a``F`aaacbf[XWWXVMMWcc`aa`EGBDa````aHW[ZWWWWIGCAABDAAABaa```CDBAAAUUAAAAAAAAAAAC"],
};
// A texel keeps its glyph, and its colour level follows the room light: it shows its palette level in ART_LIGHT, so a
// painting brightens toward the lamp and the fire like the furniture.
const ART_LIGHT = 0.7;
function artTexture([pal, w, h, ...levels]) {
  const entries = [];
  for (let i = 0; i < pal.length; i += 2) {
    for (const ch of ART_GLYPHS) entries.push({ m: pal[i], c: (+pal[i + 1] + 0.5) / 9 / ART_LIGHT, ch });
  }
  return { entries, w, h, levels: levels.map((s) => Uint8Array.from(s, (ch) => ch.charCodeAt(0) - 35 - (ch > "\\"))) };
}
// A box against a wall in wall coordinates: u along the wall to the right as seen from the room, n out from the wall.
// `at` is the wall point [x, z] the coordinates start from and the wall's inward normal [nx, nz].
function wallBox([x, z, nx, nz], u0, u1, n0, n1, y0, y1, mat, o) {
  const xs = [x + nx * n0 - nz * u0, x + nx * n1 - nz * u1], zs = [z + nz * n0 + nx * u0, z + nz * n1 + nx * u1];
  return box(room, Math.min(...xs), y0, Math.min(...zs), Math.max(...xs), y1, Math.max(...zs), mat, o);
}
// viewPoint's output for the painting textures, reused so a cell builds no array.
const ART_VIEW = [0, 0, 0];
// The canvas face of a painting w wide from height y0 to y1. When a glyph cell covers more than about one and a half
// texels, the canvas reads the half or quarter size texture, so a far painting does not break up into noise. The
// size is chosen once a frame from the canvas's middle lines, so one texture covers the whole canvas.
function canvasTexture([px, pz, nx, nz], { entries, w: W, h: H, levels }, w, y0, y1) {
  const ex = -nz * w / 2, ez = nx * w / 2, ym = (y0 + y1) / 2;
  let seen = -1, level, lw, lh;
  return (x, y, z, hx, hy, hz) => {
    if (hx * nx + hz * nz < 0.5) return null;
    if (seen !== renders) {
      const across = Math.abs(viewPoint(px + ex, ym, pz + ez, ART_VIEW)[0] - viewPoint(px - ex, ym, pz - ez, ART_VIEW)[0]);
      const up = Math.abs(viewPoint(px, y0, pz, ART_VIEW)[1] - viewPoint(px, y1, pz, ART_VIEW)[1]);
      const texels = Math.max(W / across, H / up), k = texels < 1.5 ? 0 : texels < 3 ? 1 : 2;
      seen = renders; level = levels[k]; lw = Math.ceil(W / 2 ** k); lh = Math.ceil(H / 2 ** k);
    }
    const u = Math.max(0, (nx * (z - pz) - nz * (x - px)) / w + 0.5), v = Math.max(0, (y1 - y) / (y1 - y0));
    return entries[level[Math.min(lh - 1, v * lh | 0) * lw + Math.min(lw - 1, u * lw | 0)]];
  };
}
// Plaque letters in bright brass, and the blank round them.
const LETTERS = { " ": { m: "o", c: 0, ch: " " } };
// A small brass plaque with its top at y. The title shows on one glyph row, one letter a cell, while it fits and that
// row runs along the plaque's middle from end to end; the row and first column are found once a frame.
function plaque(at, title, y) {
  const [px, pz, nx, nz] = at, w = 0.32, h = 0.07, mid = y - h / 2, ex = -nz * w / 2, ez = nx * w / 2;
  let seen = -1, row = -1, start = 0;
  wallBox(at, -w / 2, w / 2, 0, 0.012, y - h, y, "o", { solid: false, tex: (x, yy, z, hx, hy, hz) => {
    if (hx * nx + hz * nz < 0.5) return null;
    if (seen !== renders) {
      const [left, rowL] = viewPoint(px + ex, mid, pz + ez, ART_VIEW), [right, rowR] = viewPoint(px - ex, mid, pz - ez, ART_VIEW);
      const fits = Math.abs(right - left) >= title.length + 2 && Math.abs(rowR - rowL) <= 0.5;
      seen = renders; row = fits ? Math.floor((rowL + rowR) / 2) : -1; start = Math.round((left + right - title.length) / 2);
    }
    viewPoint(x, yy, z, ART_VIEW);
    if (Math.floor(ART_VIEW[1]) !== row) return null;
    const ch = title[Math.floor(ART_VIEW[0]) - start] || " ";
    return (LETTERS[ch] ||= { m: "o", c: 7.5 / 9 / ART_LIGHT, ch });
  } });
}
// A painting (an ART key) in a moulded frame of `wood` over a soft shadow, with a brass plaque under it. `at` is the
// wall point under the painting's centre and the wall's inward normal; the canvas is w wide and h tall from height y0.
// Paintings do not block walking.
function painting(work, title, at, w, y0, h, wood) {
  const [px, pz, nx, nz] = at, y1 = y0 + h, f = 0.075;
  wallBox(at, -w / 2 - f - 0.03, w / 2 + f + 0.03, 0, 0.004, y0 - f - 0.05, y1 + f + 0.02, "p", { solid: false, dim: 0.12 });
  wallBox(at, -w / 2, w / 2, 0, 0.02, y0, y1, "s", { solid: false, tex: canvasTexture(at, artTexture(ART[work]), w, y0, y1) });
  // A dark groove runs round the front of the frame between its outer and inner mouldings.
  const moulding = { solid: false, tex: (x, y, z, hx, hy, hz) => {
    const out = Math.max(Math.abs(nx * (z - pz) - nz * (x - px)) - w / 2, y0 - y, y - y1);
    return hx * nx + hz * nz > 0.5 && out > 0.03 && out < 0.045 ? "-" : null;
  } };
  for (const [u0, u1, v0, v1] of [[-w / 2 - f, w / 2 + f, y1, y1 + f], [-w / 2 - f, w / 2 + f, y0 - f, y0], [-w / 2 - f, -w / 2, y0, y1], [w / 2, w / 2 + f, y0, y1]]) {
    wallBox(at, u0, u1, 0, 0.06, v0, v1, wood, moulding);
  }
  plaque(at, title, y0 - f - 0.06);
}
// The house room fills the house: its walls stand inside the outside walls, and the house windows open through them.
// Returns the window holes.
const HOUSE_AT = [-5, 1.2, 21];
function buildRoom() {
  const [ox, oy, oz] = HOUSE_AT, y0 = OFFICE_PANES[0] - oy, y1 = OFFICE_PANES[1] - oy;
  const across = officeFrontWindows.map(([a, b]) => [a - ox, b - ox, y0, y1]), along = officeSideWindows.map(([a, b]) => [a - oz, b - oz, y0, y1]);
  box(room, -4, -0.2, -0.2, 4, 0, 7, "o", { tex: roomFloor, dim: 0.4 });
  const plaster = { dim: 0.32 }, holes = [];
  box(room, -4, 3.4, -0.2, 4, 3.6, 7, "s", plaster);
  for (const [bb, windows, inward, door] of [[[-4, 0, 0, -3.8, 3.4, 7], along, 1], [[3.8, 0, 0, 4, 3.4, 7], along, -1],
    [[-3.8, 0, 6.8, 3.8, 3.4, 7], across, -1], [[-4, 0, -0.2, 4, 3.4, 0], across, 1, [-0.7, 0.7, 0, 2.4]]]) {
    holes.push(...cutWall(room, bb, windows, door, "s", plaster));
    for (const h of windows) glazing(room, bb, h, inward, 0.11, 0.15, "o");
  }
  box(room, -0.7, 0, -0.15, 0.7, 2.4, -0.1, "d", { solid: false });
  for (const x of [-0.75, 0.65]) box(room, x, 0, 0, x + 0.1, 2.45, 0.12, "o");
  box(room, -0.75, 2.4, 0, 0.75, 2.5, 0.12, "o");
  box(room, -2.6, 0.9, 2.4, -1.1, 1.05, 3.6, "o");
  for (const x of [-2.5, -1.3]) for (const z of [2.5, 3.4]) box(room, x, 0, z, x + 0.12, 0.9, z + 0.12, "o");
  // The bed stands under the back right window and faces the doorway.
  box(room, 2, 0.3, 4.48, 3.6, 0.6, 6.68, "o");
  box(room, 2, 0.6, 4.48, 3.6, 0.85, 6.68, "b");
  box(room, 2.2, 0.85, 6.08, 3.4, 1.05, 6.53, "s");
  box(room, 1.9, 0.3, 6.68, 3.7, 1.05, 6.8, "o");
  box(room, 1.9, 0.3, 4.36, 3.7, 0.75, 4.48, "o");
  for (const x of [2.05, 3.45]) for (const z of [4.48, 6.58]) box(room, x, 0, z, x + 0.1, 0.3, z + 0.1, "o");
  column(room, -2.2, 2.9, 0.12, 0.1, 1.05, 1.7, "t");
  column(room, -2.2, 2.9, 0.35, 0.2, 1.7, 2.1, "l");
  // Furniture stands against the walls between the windows; the middle of the room and the aisles stay clear.
  fireplace();
  bookcase();
  chair(-1.85, 2.12, 1);
  chair(-1.85, 3.88, -1);
  armchair(1.85, 1.75);
  for (const b of [[2.15, 0, 0.08, 2.85, 0.62, 0.72], [2.25, 0.62, 0.14, 2.75, 1.06, 0.6], [1.5, 0, 0.1, 2.05, 0.5, 0.6]]) {
    box(room, ...b, "o", { tex: crateSlats });
  }
  plant(1.3, 6.4, 0, 1.15);
  plant(-2.85, 6.72, y0, 0.45);
  rug(-0.9, 1.15, 1.3, 2.85);
  painting("palermo", "VERNET", [-3.8, 0.7, 1, 0], 1.1, 1.3, 0.79, "o");
  painting("wave", "HOKUSAI", [3.8, 6.15, -1, 0], 1, 1.4, 0.67, "n");
  painting("ship", "AIVAZOVSKY", [3.8, 0.7, -1, 0], 0.7, 1.8, 0.9, "o");
  painting("fishermen", "TURNER", [0, 6.48, 0, -1], 1, 1.5, 0.74, "o");
  // By the door: a sea chest under the window, and a wall shelf of books and a glass jar over it.
  box(room, -2.5, 0, 0.06, -1.45, 0.42, 0.6, "o", { dim: 0.7, tex: crateSlats });
  box(room, -2.54, 0.42, 0.04, -1.41, 0.52, 0.64, "n");
  box(room, -2.6, 2.65, 0, -1.3, 2.7, 0.28, "o");
  bookRow(-2.55, 2.7, 0.03, -1.75, 0.3, 0.25);
  column(room, -1.5, 0.14, 0.07, 0.06, 2.7, 2.92, "h");
  return holes;
}
const houseHoles = buildRoom();
// A sea chart in its own plane (u, v): a grid and wavy coastlines.
function chartLine(u, v) {
  return (u + 9) % 0.16 < 0.012 || (v + 9) % 0.16 < 0.012 || Math.abs((v + 9) % 0.5 - 0.25 - 0.08 * Math.sin(u * 9)) < 0.015 ? "-" : null;
}
// The cabin under the stern deck: plank walls and deck beams, the cabin's windows, a chart table under a hanging
// lantern, a chair, a bunk along the port wall and a sea chest. Room x runs against the ship's and room z aft from the
// door, so the cabin windows mirror into the room. Returns the window holes.
const CABIN_AT = [SX, DECK, -9];
function buildCabin() {
  const wood = { dim: 0.36, tex: (x, y) => ((y + 9) % 0.22 < 0.02 ? "-" : null) }, [w, py0, py1] = CABIN_PANES, holes = [];
  const hole = (c) => [c - w, c + w, py0 - DECK, py1 - DECK];
  const across = CABIN_WINDOWS.stern.map((u) => hole(-u)), along = CABIN_WINDOWS.side.map((z) => hole(CABIN_AT[2] - z));
  box(cabinRoom, -2.4, -0.2, -0.2, 2.4, 0, 5.4, "o", { tex: roomFloor, dim: 0.4 });
  box(cabinRoom, -2.4, 2.45, -0.2, 2.4, 2.65, 5.4, "o", { dim: 0.28 });
  for (const z of [1.2, 2.5, 3.8]) box(cabinRoom, -2.2, 2.3, z, 2.2, 2.45, z + 0.16, "o", { dim: 0.45 });
  for (const [bb, windows, inward, door] of [[[-2.4, 0, 0, -2.2, 2.45, 5.2], along, 1], [[2.2, 0, 0, 2.4, 2.45, 5.2], along, -1],
    [[-2.2, 0, 5.2, 2.2, 2.45, 5.4], across, -1], [[-2.2, 0, -0.2, 2.2, 2.45, 0], CABIN_WINDOWS.front.map((u) => hole(-u)), 1, [-0.55, 0.55, 0, 1.95]]]) {
    holes.push(...cutWall(cabinRoom, bb, windows, door, "o", wood));
    for (const h of windows) glazing(cabinRoom, bb, h, inward, 0.07, 0.06, "o");
  }
  box(cabinRoom, -0.55, 0, -0.15, 0.55, 1.95, -0.1, "f", { solid: false, tex: (x, y) => ((x + 0.3) ** 2 + (y - 1) ** 2 < 0.0049 ? "y" : null) });
  for (const x of [-0.62, 0.52]) box(cabinRoom, x, 0, 0, x + 0.1, 2.02, 0.1, "o");
  box(cabinRoom, -0.62, 1.95, 0, 0.62, 2.05, 0.1, "o");
  box(cabinRoom, -2.2, 0.95, 2.1, -2.16, 1.75, 3.4, "y", { tex: (x, y, z) => chartLine(z, y), solid: false });
  box(cabinRoom, -0.85, 0.72, 2.7, 0.85, 0.8, 3.7, "o");
  for (const x of [-0.78, 0.7]) for (const z of [2.77, 3.55]) box(cabinRoom, x, 0, z, x + 0.08, 0.72, z + 0.08, "o");
  box(cabinRoom, -0.62, 0.8, 2.82, 0.22, 0.81, 3.42, "y", { tex: (x, y, z) => chartLine(x, z) });
  box(cabinRoom, 0.02, 0.8, 3, 0.66, 0.815, 3.58, "y", { tex: (x, y, z) => chartLine(x + 0.4, z), dim: 0.85 });
  beam(cabinRoom, [-0.7, 0.85, 3.6], [0.05, 0.85, 3.62], "y", {}, 0.035);
  box(cabinRoom, -0.28, 0, 4.05, 0.28, 0.48, 4.55, "o");
  box(cabinRoom, -0.28, 0.48, 4.47, 0.28, 1.1, 4.55, "o");
  beam(cabinRoom, [0, 2.45, 3.2], [0, 2, 3.2], "t", {}, 0.015);
  box(cabinRoom, -0.15, 1.94, 3.05, 0.15, 2, 3.35, "t", { solid: false, swing: 0.48 });
  box(cabinRoom, -0.12, 1.64, 3.08, 0.12, 1.94, 3.32, "l", { solid: false, swing: 0.66 });
  box(cabinRoom, -0.14, 1.58, 3.06, 0.14, 1.64, 3.34, "t", { solid: false, swing: 0.84 });
  box(cabinRoom, 1.35, 0, 0.9, 2.2, 0.42, 2.9, "o", { tex: (x, y, z) => (Math.abs(y - 0.21) < 0.015 || Math.abs(z - 1.9) < 0.015 ? "-" : null) });
  box(cabinRoom, 1.4, 0.42, 0.95, 2.2, 0.58, 2.85, "r");
  box(cabinRoom, 1.5, 0.58, 2.4, 2.15, 0.7, 2.8, "s");
  box(cabinRoom, 1.35, 0.42, 0.9, 1.4, 0.72, 2.9, "o");
  for (const z of [0.9, 2.84]) box(cabinRoom, 1.35, 0.42, z, 2.2, 0.95, z + 0.06, "o");
  box(cabinRoom, -2.15, 0, 1, -1.45, 0.5, 1.6, "o", {
    tex: (x, y, z) => (Math.abs(z - 1.12) < 0.03 || Math.abs(z - 1.48) < 0.03 ? "t" : Math.abs(y - 0.38) < 0.015 ? "-" : null) });
  return holes;
}
const cabinHoles = buildCabin();
// The house and cabin doors are at their room origins; these rooms run along +z. `door` is the outside threshold [x, z, the direction
// you walk along z to enter]; `exit` puts you back outside [x, z, yaw], facing away from the door. `lights` light the
// room without shadow rays: x, y, z, intensity and reach of each (the house's table lamp and hearth fire, the cabin's
// hanging lantern). `at`, `flip` and `ship` place the room in its host frame; `holes` are its window openings, and
// `pane` is the texture of their panes on the outside walls. Each frame, `cam` is the camera in the room's frame and
// `seen` the room's solids that its windows can show (openRooms), and `row` those in the row being cast.
const HOUSE = { solids: room, floorAt: roomFloorAt, light: roomLight, floor: [-3.55, 3.55, 0.25, 6.55], lights: [-2.2, 1.9, 2.9, 0.85, 9, 0, 0.35, 6.3, 0.55, 3.2],
  door: [-5, 20.75, 1], exit: [-5, 20.35, Math.PI], at: HOUSE_AT, holes: houseHoles, pane: "l", cam: {} };
const CABIN = { solids: cabinRoom, floorAt: roomFloorAt, light: roomLight, floor: [-1.95, 1.95, 0.25, 4.95], lights: [0, 1.79, 3.2, 0.85, 9], door: [SX, -8.75, -1], exit: [SX, -8.35, 0],
  at: CABIN_AT, flip: true, ship: true, holes: cabinHoles, pane: "l", cam: {} };
officeBox.room = HOUSE;
cabinBox.room = CABIN;

function roomFloorAt(x, z) {
  const f = interior.floor;
  return x >= f[0] && x <= f[1] && z >= f[2] && z <= f[3] ? 0 : null;
}
// The walls, furniture and fittings of the interior you are in block walking.
function roomBlocked(x, z, fy) {
  return interior.solids.some((s) => walkingSolid(s, fy) && x > walkBound(s.bb, 0) && x < walkBound(s.bb, 3) &&
    z > walkBound(s.bb, 2) && z < walkBound(s.bb, 5));
}
// The room whose outside door the step from (me.x, me.z) to (x, z) walks through, or null.
function doorAhead(x, z) {
  return [HOUSE, CABIN].find(({ door: [dx, dz, dir] }) => Math.abs(x - dx) < 0.42 &&
    dir * (me.z - dz) <= 0 && dir * (z - dz) > 0 && dir * (z - dz) < 0.45) || null;
}
function crossDoor(x, z) {
  if (interior === GUN_DECK) return false;
  const next = !interior ? doorAhead(x, z) : me.z >= 0.35 && z < 0.35 && Math.abs(x) < 0.42 ? null : interior;
  if (next === interior) return false;
  return crossInto(next, next ? { x: 0, z: 0.8, yaw: 0 } : { x: interior.exit[0], z: interior.exit[1], yaw: interior.exit[2] });
}
// A door or hatch crossing draws the scene on the other side, stands you at `place`, and waits for the
// movement keys and touch pad to be released before you move again.
function crossInto(next, place) {
  interior = next;
  Object.assign(me, place, { pitch: 0 });
  probeMs = -1;
  slow = fast = 0; scale = 1;
  layoutDirty = true;
  doorInputHeld = true;

  stopWalk(); forgetTaps();
  walkTo = jumped = null;
  setMap(0); mapBox = null; MAPCELLS = new Map(); LINE.clear();
  moved = dirty = true;
  show(null);
  return true;
}
function movePlayer(x, z) {
  if (doorInputHeld) return;
  const dx = x - me.x, dz = z - me.z, count = Math.max(1, Math.ceil(Math.hypot(dx, dz) / 0.1));
  for (let i = 0; i < count; i++) {
    const nx = me.x + dx / count, nz = me.z + dz / count;
    if (crossDoor(nx, nz) || crossHatch(nx, nz)) return;
    const here = floorAt(me.x, me.z), fy = floorAt(nx, nz);
    if (fy === null || Math.abs(fy - here) > 0.6 || blocked(nx, nz, fy)) return;
    me.x = nx; me.z = nz;
  }
}
// The room fill and each room's lights share the same warm colour.
function roomLight(x, y, z, nx, ny, nz) {
  const L = this.lights;
  let warm = 0.28;
  for (let k = 0; k < L.length; k += 5) {
    const lx = L[k] - x, ly = L[k + 1] - y, lz = L[k + 2] - z, d = Math.sqrt(lx * lx + ly * ly + lz * lz);
    warm += L[k + 3] * Math.max(0, 1 - d / L[k + 4]) * (0.35 + 0.65 * Math.max(0, (nx * lx + ny * ly + nz * lz) / d));
  }
  return warm;
}
// One ray in the room you are inside: its nearest solid, or the outside through a window.
function castRoom(c, i, odd, dx, dy, dz) {
  hitT = Infinity; hitS = null; SP[c] = null;
  trace(rowWorld, i, cam.x, cam.y, cam.z, dx, dy, dz);
  if (hitS) shadeRoomHit(c, odd, dx, dy, dz, interior, 0);
  else if (OUTSIDE.on) lookOut(c, i, odd, dx, dy, dz);
  else shadeSky(c, dx, dy, dz);
}
// A room surface, at least `glow` bright before fog.
function shadeRoomHit(c, odd, dx, dy, dz, R, glow) {
  if (hitS.tex === roomFlame) {
    const [ch, cls] = roomFlame(cam.y + dy * hitT, hitS.bb);
    put(c, ch, cls, hitS.id * 16, hitT);
  } else shadeRoom(c, odd, dx, dy, dz, R, glow);
}
// The camera outside, where the room you are inside stands in the world, and the solids its windows can show.
const OUTSIDE = { on: false, seenWorld: NONE, seenShip: NONE, rowWorld: NONE, rowShip: NONE };
// Out through a window of the room you are inside: the ray goes on from where the room stands in the world, so the
// outside scene shows as it does from there. Its signs do not show inside.
function lookOut(c, i, odd, dx, dy, dz) {
  turn(VIEW, OUTSIDE, dx, dy, dz);
  cam = OUTSIDE;
  castOutside(c, i, odd, TURN[0], TURN[1], TURN[2], OUTSIDE.rowWorld, OUTSIDE.rowShip, false);
  cam = VIEW;
  SP[c] = null;
}
// In through a window pane on a room's outside wall (hitS): the ray goes on through the lit room from where it stands
// in the scene, and, past every solid in it, out through another window to the scene beyond. False for any other
// surface, and while none of the room's windows is on screen.
function lookIn(c, i, odd, dx, dy, dz, ldx, ldy, onShip) {
  const s = hitS, R = s.room, k = hitK, t = hitT;
  if (!R.seen || k < 0) return false;
  const ox = onShip ? cam.lx : cam.x, oy = onShip ? cam.ly : cam.y, vx = onShip ? ldx : dx, vy = onShip ? ldy : dy;
  if (s.tex(ox + vx * t, oy + vy * t, cam.z + dz * t, s.P[k], s.P[k + 1], s.P[k + 2]) !== R.pane) return false;
  turn(VIEW, R.cam, dx, dy, dz);
  cam = R.cam;
  hitT = Infinity; hitS = null;
  trace(R.row, i, cam.x, cam.y, cam.z, TURN[0], TURN[1], TURN[2]);
  // Seen from outside at night, the lit room glows through its windows.
  if (hitS) shadeRoomHit(c, odd, TURN[0], TURN[1], TURN[2], R, ROOM_GLOW);
  cam = VIEW;
  if (!hitS) {
    nearT = exitT(s.P, ox, oy, cam.z, vx, vy, dz);
    castOutside(c, i, odd, dx, dy, dz, rowWorld, rowShip, false);
  }
  SP[c] = s.spot;
  return true;
}
// How far a ray from inside convex solid P goes before it leaves it.
function exitT(P, ox, oy, oz, dx, dy, dz) {
  let tf = Infinity;
  for (let i = 0; i < P.length; i += 4) {
    const den = P[i] * dx + P[i + 1] * dy + P[i + 2] * dz;
    if (den > 0) tf = Math.min(tf, (P[i + 3] - (P[i] * ox + P[i + 1] * oy + P[i + 2] * oz)) / den);
  }
  return tf;
}
// A ray direction seen with camera a, turned to the same cell of camera b's view, in TURN.
const TURN = [0, 0, 0], AXES = ["f", "r", "u"];
function turn(a, b, dx, dy, dz) {
  const f = dx * a.f[0] + dy * a.f[1] + dz * a.f[2], r = dx * a.r[0] + dy * a.r[1] + dz * a.r[2], u = dx * a.u[0] + dy * a.u[1] + dz * a.u[2];
  for (let k = 0; k < 3; k++) TURN[k] = f * b.f[k] + r * b.r[k] + u * b.u[k];
}
// Camera `out` in room R's frame for the camera (cam) outside: the world's frame, or the ship's frame for a ship room.
function roomView(R, out) {
  const s = R.flip ? -1 : 1, a = R.at, x = R.ship ? cam.lx : cam.x, y = R.ship ? cam.ly : cam.y;
  Object.assign(out, { x: s * (x - a[0]), y: y - a[1], z: s * (cam.z - a[2]), tanH: cam.tanH, tanV: cam.tanV });
  for (const k of AXES) {
    const v = cam[k];
    out[k] = R.ship ? [s * (rc * v[0] + rs * v[1]), -rs * v[0] + rc * v[1], s * v[2]] : [s * v[0], v[1], s * v[2]];
  }
}
// Camera `out` in the world, with its origin in the ship's frame (lx, ly), for the camera (cam) inside room R.
function worldView(R, out) {
  const s = R.flip ? -1 : 1, a = R.at, hx = s * cam.x + a[0], hy = cam.y + a[1];
  const x = R.ship ? SX + rc * (hx - SX) - rs * hy : hx, y = R.ship ? rs * (hx - SX) + rc * hy + bob : hy;
  Object.assign(out, { x, y, z: s * cam.z + a[2], tanH: cam.tanH, tanV: cam.tanV,
    lx: R.ship ? hx : rc * (x - SX) + rs * (y - bob) + SX, ly: R.ship ? hy : -rs * (x - SX) + rc * (y - bob) });
  for (const k of AXES) {
    const v = cam[k], vx = s * v[0];
    out[k] = R.ship ? [rc * vx - rs * v[1], rs * vx + rc * v[1], s * v[2]] : [vx, v[1], s * v[2]];
  }
}
// The screen rectangle [i0, i1, j0, j1] that room R's window holes cover, seen with cam in R's frame, or null when
// none of them is on screen.
function holesRect(R) {
  const seen = cull(R.holes, false), edge = (k, f) => f(...seen.map((h) => h[k]));
  return seen.length ? [edge("i0", Math.min), edge("i1", Math.max), edge("j0", Math.min), edge("j1", Math.max)] : null;
}
// Culls what the windows show this frame: from inside a room, the outside scene; from outside, each room with a
// window on screen.
function openRooms() {
  OUTSIDE.on = false;
  for (const R of ROOMS) R.seen = null;
  if (interior) {
    const clip = holesRect(interior);
    if (!clip) return;
    worldView(interior, OUTSIDE);
    cam = OUTSIDE;
    OUTSIDE.seenWorld = cull(world, false, clip); OUTSIDE.seenShip = cull(ship, true, clip);
    groundRings();
    cam = VIEW;
    OUTSIDE.on = true;
    return;
  }
  for (const R of ROOMS) {
    roomView(R, R.cam);
    cam = R.cam;
    const clip = holesRect(R);
    if (clip) R.seen = cull(R.solids, false, clip);
    cam = VIEW;
  }
}
// Interior shading skips exterior motion and shadow rays.
// Keep this per-cell path free of array and string allocations.
const ROOM_GLOW = 0.45;
function shadeRoom(c, odd, dx, dy, dz, R, glow) {
  const s = hitS, k = hitK, t = hitT;
  const nx = k >= 0 ? s.P[k] : hitN[0], ny = k >= 0 ? s.P[k + 1] : hitN[1], nz = k >= 0 ? s.P[k + 2] : hitN[2];
  const x = cam.x + dx * t, y = cam.y + dy * t, z = cam.z + dz * t;
  // A texture returns a material letter, "-" for a darker line, or a painting texel with its colour and glyph.
  const tex = s.tex && s.tex(x, y, z, nx, ny, nz), art = tex && tex.m, mat = art || (tex && tex !== "-" ? tex[0] : s.mat);
  let ch = "@", cls = "l7";
  if (mat !== "l") {
    const warm = R.light(x, y, z, nx, ny, nz), lit = warm + 0.06, dim = art ? tex.c : (tex === "-" ? 0.55 : 1) * (s.dim || 1);
    const ao = ny > 0.7 ? 1 : Math.min(1, 0.55 + 0.5 * y), fog = Math.exp(-t * 0.016);
    const b = Math.max(glow * fog, shipFill(s, tex, (lit * dim * ao * (0.8 + 0.2 * Math.max(0, -(nx * dx + ny * dy + nz * dz)))) * fog + 0.02 * (1 - fog), fog));
    // Keep the bed and blue book spines blue under warm room light.
    cls = CLASS[mat][(mat !== "b" && warm / lit > 0.55 && b > 0.2 ? 8 : 0) + Math.min(7, Math.floor(b * 9))];
    ch = art ? tex.ch : glyph(b, odd);
  }
  put(c, ch, cls, (ny > 0.7 ? -1 : 1) * (s.id * 16 + (k >= 0 ? k >> 2 : 12 - k)), t);
}

// ---- Gun deck: a second interior under the main deck, reached by the hatch and its ladder -----------
// It keeps the ship frame and shares the hull's gentle sway. Planks floor it and line the overhead between dark cross-beams. The hull
// sides lean out as they rise, as outside, and open at the gun ports, where each cannon rests on its carriage with the
// muzzle run out through the port and a rack of round shot beside it. Lanterns hang between the beams by the walkway;
// GUN_DECK_LAMPS holds x, y, z of each lantern in a row.
// Returns the openings to the outside: the gun ports and the hatch.
const GUN_DECK_LAMPS = [], IRON = "f";
function buildGunDeck() {
  const [x0, x1, z0, z1] = HATCH;
  box(gunDeck, SX - 3.1, -0.1, -7.8, SX + 3.1, 0, 5.6, "o", { tex: deckPlanks, dim: 0.7 });
  for (const z of [-7.95, 5.6]) box(gunDeck, SX - 3.1, -0.1, z, SX + 3.1, 2.1, z + 0.15, "o", { tex: (x) => seam(x), dim: 0.4 });
  for (const [a, b, c, d] of [[SX - 3.1, SX + 3.1, -7.8, z0], [SX - 3.1, SX + 3.1, z1, 5.6], [SX - 3.1, x0, z0, z1], [x1, SX + 3.1, z0, z1]]) {
    box(gunDeck, a, 1.95, c, b, 2.1, d, "o", { tex: deckPlanks, dim: 0.35 });
  }
  // Dark cross-beams every metre carry the deck, clear of the main mast and the hatch.
  for (const z of [-6.9, -5.9, -4.9, -3.9, -1.9, -0.9, 0.1, 1.1, 2.1, 3.1, 5.4]) {
    box(gunDeck, SX - 3, 1.78, z - 0.11, SX + 3, 1.95, z + 0.11, "o", { dim: 0.12 });
  }
  column(gunDeck, SX, -3, 0.2, 0.2, 0, 1.95, "o");
  hatchBoards(gunDeck, DECK - 0.1, DECK + 0.3, { fill: 0.4 });
  hatchLadder(gunDeck, [[0, DECK + 0.9, { fill: 0.35 }]], () => ({ dim: 0.8 }));
  const [w, y0, y1] = PORT, holes = [{ bb: [x0, 1.95, z0, x1, DECK + 0.4, z1] }];
  for (const side of [-1, 1]) {
    hullSide(side, -0.1, y0, -7.8, 5.6);
    hullSide(side, y1, 2.05, -7.8, 5.6);
    let from = -7.8;
    for (const z of GUN_PORTS) {
      hullSide(side, y0, y1, from, z - w);
      from = z + w;
      holes.push({ bb: [Math.min(SX + side * 2.1, SX + side * 3), y0, z - w, Math.max(SX + side * 2.1, SX + side * 3), y1, z + w] });
      gun(side, z);
      shotRack(side, z + 0.8);
      gunDeckLantern(SX + side * 1.15, z - 2);
    }
    hullSide(side, y0, y1, from, 5.6);
  }
  return holes;
}
// The hull side between heights y0 and y1, its outer face on the hull's and 0.12 m thick.
function hullSide(side, y0, y1, z0, z1) {
  const inner = SX + side * (2.07 + 0.45 * y0), outer = SX + side * (2.2 + 0.45 * y1);
  solid(gunDeck, [[side, -0.45, 0, SX + side * 3.1, DECK, 0], [-side, 0.45, 0, SX + side * 2.97, DECK, 0],
    [0, 1, 0, 0, y1, 0], [0, -1, 0, 0, y0, 0], [0, 0, 1, 0, 0, z1], [0, 0, -1, 0, 0, z0]],
  [Math.min(inner, outer), y0, z0, Math.max(inner, outer), y1, z1], "o", { tex: (x, y) => seam(y), dim: 0.4 });
}
// A cannon on its carriage at a gun port. The dark barrel tapers from a rounded breech to a ring at the muzzle, run
// out through the port; two stepped wooden cheeks and a bed carry it on four round trucks.
function gun(side, z) {
  const at = (u) => SX + side * u, span = (u0, u1) => [Math.min(at(u0), at(u1)), Math.max(at(u0), at(u1))];
  const iron = { dim: 0.9 }, wood = { dim: 1.4 }, rings = (x) => {
    const u = Math.abs(x - SX);
    return Math.abs(u - 1.45) < 0.03 || Math.abs(u - 2.2) < 0.03 ? "-" : null;
  };
  barOut(side, z, 1.05, 3.2, 0.2, 0.14, { ...iron, tex: rings });
  barOut(side, z, 3, 3.12, 0.17, 0.17, iron);
  blob(gunDeck, at(1.05), GUN_Y, z, 0.16, 0.2, 0.2, IRON, iron);
  for (const [u0, u1, top] of [[1.15, 1.6, 0.66], [1.6, 2.12, 0.86]]) {
    const [a, b] = span(u0, u1);
    for (const dz of [-0.235, 0.235]) box(gunDeck, a, 0.2, z + dz - 0.035, b, top, z + dz + 0.035, "o", wood);
  }
  const [a, b] = span(1.15, 2.12);
  box(gunDeck, a, 0.2, z - 0.2, b, 0.3, z + 0.2, "o", wood);
  for (const [u, r] of [[1.32, 0.14], [1.95, 0.16]]) {
    const x = at(u), hub = (px, py) => (Math.hypot(px - x, py - r) < 0.045 ? "t" : null);
    for (const dz of [-0.31, 0.31]) bar(gunDeck, 2, x, r, z + dz - 0.035, z + dz + 0.035, r, r, "o", { ...wood, tex: hub });
  }
}
// An iron bar at gun height along x on one side of the ship, from u0 to u1 out from the centre line, with radius r0
// at u0 and r1 at u1.
function barOut(side, z, u0, u1, r0, r1, o) {
  const a = SX + side * u0, b = SX + side * u1;
  return side > 0 ? bar(gunDeck, 0, GUN_Y, z, a, b, r0, r1, IRON, o) : bar(gunDeck, 0, GUN_Y, z, b, a, r1, r0, IRON, o);
}
// A rack of round shot against the hull side: three balls in a low tray and two resting on them.
function shotRack(side, z) {
  const a = SX + side * 1.78, b = SX + side * 2.12;
  box(gunDeck, Math.min(a, b), 0, z - 0.3, Math.max(a, b), 0.12, z + 0.3, "o", { dim: 1.4 });
  for (const [dz, y] of [[-0.18, 0.205], [0, 0.205], [0.18, 0.205], [-0.09, 0.352], [0.09, 0.352]]) {
    blob(gunDeck, SX + side * 1.95, y, z + dz, 0.085, 0.085, 0.085, IRON, { dim: 0.9 });
  }
}
// A lantern hangs on a short rod from the planks between two beams, beside the walkway and just clear of the line of
// sight, so its light pools on the planks overhead; the lanterns are the deck's only light.
function gunDeckLantern(x, z) {
  beam(gunDeck, [x, 1.78, z], [x, 1.95, z], "t", {}, 0.015);
  box(gunDeck, x - 0.08, 1.62, z - 0.08, x + 0.08, 1.78, z + 0.08, "l", { solid: false, swing: 0.25 });
  GUN_DECK_LAMPS.push(x, 1.7, z);
}
const gunDeckHoles = buildGunDeck();
function gunDeckFloorAt(x, z) {
  return Math.abs(x - SX) <= 1.8 && z >= -7.55 && z <= 5.35 ? 0 : null;
}
// Dim warm light from the lanterns: a faint glow everywhere, brighter on what faces up, and a warm pool within about
// 3 m of each lantern, without shadow rays.
function gunDeckLight(x, y, z, nx, ny, nz) {
  let warm = 0.11 + 0.16 * Math.max(0, ny);
  for (let i = 0; i < GUN_DECK_LAMPS.length; i += 3) {
    const lz = GUN_DECK_LAMPS[i + 2] - z;
    if (lz * lz >= 10) continue;
    const lx = GUN_DECK_LAMPS[i] - x, ly = GUN_DECK_LAMPS[i + 1] - y, d2 = lx * lx + ly * ly + lz * lz, f = 1 - d2 / 10;
    if (f > 0) warm += 0.9 * f * f * (0.35 + 0.65 * Math.max(0, (nx * lx + ny * ly + nz * lz) / Math.sqrt(d2)));
  }
  return warm;
}
const GUN_DECK = { solids: gunDeck, floorAt: gunDeckFloorAt, light: gunDeckLight, at: [0, 0, 0], ship: true, holes: gunDeckHoles, pane: "p", cam: {} };
for (const s of ship) if (s.hull) s.room = GUN_DECK;
const ROOMS = [HOUSE, CABIN, GUN_DECK];
const ROOM_LANTERNS = [...cabinRoom, ...gunDeck].filter(s => s.swing).map(s => ({ s, base: s.P.slice(), bounds: s.bb.slice() }));
function swingRoomLanterns() {
  for (const { s, base, bounds } of ROOM_LANTERNS) {
    const dx = roll * s.swing, dz = roll * 0.25 * s.swing;
    for (let k = 0; k < s.P.length; k += 4) s.P[k + 3] = base[k + 3] + base[k] * dx + base[k + 2] * dz;
    s.bb[0] = bounds[0] + dx; s.bb[3] = bounds[3] + dx;
    s.bb[2] = bounds[2] + dz; s.bb[5] = bounds[5] + dz;
  }
}
// Walking onto the open hatch climbs down to the foot of the ladder, facing aft along the guns; walking into
// the ladder climbs back up to stand beside the hatch, facing aft along the main deck.
function crossHatch(x, z) {
  const [x0, x1, z0, z1] = HATCH;
  if ((interior && interior !== GUN_DECK) || x < x0 || x >= x1 || z < z0 || z >= z1) return false;
  return crossInto(interior ? null : GUN_DECK, { x: interior ? SX + 1.6 : SX, z: interior ? 4.55 : 3.45, yaw: Math.PI });
}

// ---- Motion state ------------------------------------------------------------------------
let T = 0, bob = 0, roll = 0, rc = 1, rs = 0;
const deckAt = (x) => bob + DECK * rc + rs * (x - SX);
function setGangway() {
  const y0 = deckAt(0.7), y1 = 1.2, dx = 3.1 - 0.7, dy = y1 - y0, l = Math.hypot(dx, dy);
  const nx = -dy / l, ny = dx / l, P = gangway.P;
  P[0] = nx; P[1] = ny; P[3] = nx * 0.7 + ny * y0;
  P[4] = -nx; P[5] = -ny; P[7] = -(nx * 0.7 + ny * (y0 - 0.12));
  gangway.bb[1] = Math.min(y0, y1) - 0.2; gangway.bb[4] = Math.max(y0, y1) + 0.05;
}
// Walkable deck uses the same tapered stations as the hull, inset from the rails.
function shipFloor(x, z) {
  const p = shipProfile(z);
  if (!p || Math.abs(x - SX) > p[0] - 0.25) return null;
  const roof = z >= -14.6 && z < -9 && Math.abs(x - SX) <= 2.1 + (z + 14.6) * 0.08 - 0.25;
  return bob + (roof ? 4.8 : p[1]) * rc + rs * (x - SX);
}
// Walkable areas [x0, x1, z0, z1, height at x]: gangway and dock, and the open hatch with no floor; elsewhere
// deck or island. The hatch's edges keep map walks off it; walking onto it climbs down (crossHatch).
const FLOORS = [
  ...STERN_STEPS,
  [0.45, 3.1, -1.8, -0.6, (x) => deckAt(0.7) + (1.2 - deckAt(0.7)) * Math.min(1, Math.max(0, (x - 0.7) / 2.4))],
  [3, 7, -16, 14, () => 1.2],
  [...HATCH, () => null],
];
function floorAt(x, z) {
  if (interior) return interior.floorAt(x, z);
  const f = FLOORS.find(([x0, x1, z0, z1]) => x >= x0 && x < x1 && z >= z0 && z < z1);
  if (f) return f[4](x, z);
  const deck = shipFloor(x, z);
  if (deck !== null) return deck;
  const y = terrainY(x, z);
  return y > 0.1 ? y : null;
}
// On the ship's deck or stern roof, rather than the island, dock or gangway.
const aboard = (x, z) => shipFloor(x, z) !== null;
const walkBound = (b, k) => b[k] + (k < 3 ? -0.25 : 0.25);
const walkingSolid = (s, fy, lift = 0) => s.solid && s.bb[1] + lift < fy + 1.7 && s.bb[4] + lift > fy + 0.3;
function blocked(x, z, fy) {
  if (interior) return roomBlocked(x, z, fy);
  for (const list of [world, ship]) {
    const lift = list === ship ? bob : 0;
    for (const s of list) {
      const b = s.bb;
      if (walkingSolid(s, fy, lift) && x > walkBound(b, 0) && x < walkBound(b, 3) &&
        z > walkBound(b, 2) && z < walkBound(b, 5)) return true;
    }
  }
  return false;
}

// ---- Tall grass ---------------------------------------------------------------------------
// Grass reads the ground only here: [height, pathMask's road cover, metres outside the nearest way or the plaza
// (negative inside), whether that is paving to grass (the plaza and the wide cart road), rise per metre], or null
// on wet sand, the harbour wall and in the sea. Dry sand above the wash carries dune grass.
function grassGround(x, z) {
  const y = groundHeight(x, z);
  if (y < 0.55 || harbourWall(x, y, z)) return null;
  const way = wayNear(x, z), road = way[0] - way[1], wide = way[1] > 1, plaza = Math.hypot(x - 5, z - 24.6) - 3.2;
  return [y, pathMask(x, z), Math.min(road, plaza), plaza < road || wide, groundSlope(x, z)];
}
// Chance of a clump: none on paving, few on footpaths, most along the edges of the ways and on slopes, patches
// elsewhere.
function grassChance(x, z, cover, edge, paved, slope) {
  if (paved ? edge < 0.3 : cover > 0.5) return paved ? 0 : 0.1;
  const patch = smooth(Math.sin(x * 0.29 + Math.sin(z * 0.21) * 2) * Math.sin(z * 0.33 - x * 0.12) * 2 + 0.3);
  return Math.min(1, 0.06 + 0.8 * patch + 1.2 * Math.exp(-edge * edge) + 3 * slope);
}
// Keep clumps outside solid footprints: walls, hedges, trunks, posts, crates.
const grassFree = (solids, x, y, z) => !solids.some((s) => x > s.bb[0] && x < s.bb[3] && z > s.bb[2] && z < s.bb[5] && walkingSolid(s, y));
// Seeded clumps on a jittered 0.9 m grid, the same on every visit: [x, y, z, height, seed] each.
function plantGrass() {
  const clumps = [], solids = world.filter((s) => s.solid);
  for (let gx = -62; gx < 46; gx += 0.9) {
    for (let gz = -43; gz < 55; gz += 0.9) {
      const x = gx + hash(gx, gz) * 0.9, z = gz + hash(gz, gx) * 0.9, g = grassGround(x, z);
      const p = g ? grassChance(x, z, g[1], g[2], g[3], g[4]) : 0;
      if (hash(x * 1.7, z * 2.3) < p && grassFree(solids, x, g[0], z)) clumps.push(x, g[0], z, 0.4 + 0.6 * p * hash(z, x * 1.3), hash(x * 3.3, z));
    }
  }
  return Float32Array.from(clumps);
}
// Planted once the ground grids are filled, at the end of the file.
let GRASS = new Float32Array(0);
// Colour classes by brightness: dark roots, green blades and pale moonlit tips.
const grassTones = (mat) => Array.from({ length: 8 }, (_, i) => mat + i);
const GRASS_ROOT = grassTones("M"), GRASS_BLADE = grassTones("g"), GRASS_TIP = grassTones("G"), GP = [0, 0, 0];
// Quantize wind time to limit grass animation changes in a still view.
const swayTime = () => Math.floor(T * 12) / 12;
// Project clumps into the depth buffer, like the rigging.
// Cap their height before cell rounding so near grass does not fill the view.
// Moonlight brightens the blades when the moon is behind you; distance dims them.
function drawGrass() {
  const sway = swayTime(), lit = 0.5 - 0.5 * (cam.f[0] * MOON[0] + cam.f[2] * MOON[2]), cap = rows / 14;
  const tall = rows / (2 * cam.tanV), wide = cols / (2 * cam.tanH); // rows and columns per metre, 1 m away
  const across = WIND.x * cam.r[0] + WIND.z * cam.r[2]; // the part of the wind that blows across the view
  for (let k = 0; k < GRASS.length; k += 5) {
    viewPoint(GRASS[k], GRASS[k + 1], GRASS[k + 2], GP);
    const d = GP[2], h = GRASS[k + 3], s = GRASS[k + 4], full = h * tall / d, rise = Math.min(cap, full);
    if (d < 0.5 || full < 1 || GP[1] < 0 || GP[1] - rise > rows) continue;
    const scale = rise / full, half = 0.35 * wide / d * scale, b = (0.42 + 0.12 * lit) * Math.exp(-d * 0.02);
    if (GP[0] + half < -3 || GP[0] - half > cols + 3) continue;
    const gust = Math.round(1.5 + 1.5 * Math.sin(sway * 1.7 - (GRASS[k] * WIND.x + GRASS[k + 2] * WIND.z) * 0.35 + s * 1.2)) / 3;
    drawTuft(s, rise, half, across * h * (0.03 + 0.15 * gust) * wide / d * scale, b, b + 0.35 * Math.exp(-d / 30));
  }
}
// Blades fan out from a tight root, with the tallest blades in the middle.
// Draw outer blades first so middle blades cover them.
// Wind bends each blade more toward its tip; distant tufts use fewer blades.
function drawTuft(s, rise, half, lean, b, pale) {
  const n = Math.min(7 + 2 * Math.floor(s * 3), 1 + 2 * Math.floor(half * 1.2)), tone = Math.min(7, Math.floor(b * 9));
  const root = GRASS_ROOT[tone], blade = GRASS_BLADE[tone], tip = GRASS_TIP[Math.min(7, Math.floor(pale * 9))];
  for (let k = 0; k < n; k++) {
    const u = n > 1 ? (k & 1 ? 1 : -1) * (1 - 2 * (k >> 1) / (n - 1)) : 0;
    const high = Math.max(1, Math.round(rise * (1 - 0.45 * u * u) * (0.7 + 0.3 * ((s * 13 + k * 0.61) % 1))));
    drawGrassBlade(GP[0] + u * half * 0.25, u * half * 0.75, lean * high / rise, high, root, blade, tip);
  }
}
function drawGrassBlade(foot, fan, bend, high, root, blade, tip) {
  const crown = high > 4 ? high - 2 : high - 1;
  for (let r = 0; r < high; r++) {
    const t = (r + 0.5) / high, slope = (fan + 2 * bend * t) / high;
    ropeCell(Math.floor(foot + fan * t + bend * t * t), Math.floor(GP[1]) - r, GP[2], grassBladeGlyph(slope, t, high), r >= crown ? tip : r ? blade : root);
  }
}
function grassBladeGlyph(slope, t, high) {
  const a = Math.abs(slope);
  if (a >= 0.9) return slope > 0 ? "/" : "\\";
  if (a >= 0.45 && t > 0.6 && high > 3) return slope > 0 ? ")" : "(";
  return "|";
}

const me = { x: 6.5, z: -15, yaw: -0.6, pitch: 0.4 };
const keys = new Set();
const stick = { x: 0, y: 0 };
const unseenPresses = new Map(), unseenTaps = new Map();
const TAP_LIMIT_MS = 100;
function pressKey(k, at) {
  if (!keys.has(k)) unseenPresses.set(k, at);
  keys.add(k);
}
function liftKey(k, at) {
  if (unseenPresses.has(k)) unseenTaps.set(k, (unseenTaps.get(k) ?? 0) + at - unseenPresses.get(k));
  unseenPresses.delete(k);
  keys.delete(k);
}
function forgetTaps() {
  unseenPresses.clear();
  unseenTaps.clear();
}
function heldShare(k, dt) {
  if (keys.has(k)) return 1;
  return dt && unseenTaps.has(k) ? Math.min(unseenTaps.get(k), TAP_LIMIT_MS) / 1000 / dt : 0;
}
let moved = false;
let doorInputHeld = false;
function releaseDoorInput() {
  if (!keys.has("f") && !keys.has("b") && !keys.has("l") && !keys.has("r") && !stick.x && !stick.y) doorInputHeld = false;
}

// ---- Ray casting -------------------------------------------------------------------------
let hitT, hitS, hitK;
const hitN = [0, 1, 0], entryN = [0, 1, 0];
// Entry distance of the ray into a bounding box, or Infinity when it misses.
function boxEntry(b, ox, oy, oz, ix, iy, iz) {
  let a = (b[0] - ox) * ix, c = (b[3] - ox) * ix;
  let t0 = Math.min(a, c), t1 = Math.max(a, c);
  a = (b[1] - oy) * iy; c = (b[4] - oy) * iy;
  t0 = Math.max(t0, Math.min(a, c)); t1 = Math.min(t1, Math.max(a, c));
  a = (b[2] - oz) * iz; c = (b[5] - oz) * iz;
  t0 = Math.max(t0, Math.min(a, c)); t1 = Math.min(t1, Math.max(a, c));
  return t1 < 0 || t0 > t1 ? Infinity : t0;
}
// Ray against one convex solid: the last plane it enters before it leaves any plane, or Infinity. Solids the ray
// enters before nearT do not count: past a room seen through a window, the ray goes on beyond the building (lookIn).
let entryK = -1, nearT = 1e-3;
function entry(P, ox, oy, oz, dx, dy, dz) {
  let tn = -Infinity, tf = Infinity;
  for (let i = 0; i < P.length && tn <= tf; i += 4) {
    const den = P[i] * dx + P[i + 1] * dy + P[i + 2] * dz;
    const dist = P[i + 3] - (P[i] * ox + P[i + 1] * oy + P[i + 2] * oz), t = dist / den;
    if (den < 0) { if (t > tn) { tn = t; entryK = i; } } else if (den > 0) tf = Math.min(tf, t);
    else if (dist < 0) tf = -Infinity; // parallel to the plane and outside it
  }
  return tn <= tf && tn > nearT ? tn : Infinity;
}
// Ray against a round column: the side of the cone or one of its caps. Sets entryK (-1 side, -2 top,
// -3 bottom) and entryN (the normal).
function coneEntry(cone, ox, oy, oz, dx, dy, dz) {
  const cx = cone[0], cz = cone[1], a = cone[2], b = cone[3], y0 = cone[4], y1 = cone[5], r0 = cone[6], r1 = cone[7];
  const X = ox - cx, Z = oz - cz, R = a + b * oy, bd = b * dy;
  const A = dx * dx + dz * dz - bd * bd, B = 2 * (X * dx + Z * dz - R * bd), C = X * X + Z * Z - R * R, disc = B * B - 4 * A * C;
  let best = Infinity;
  if (disc >= 0 && Math.abs(A) > 1e-9) {
    const sq = Math.sqrt(disc);
    for (let n = 0; n < 2; n++) {
      const t = (-B + (n ? sq : -sq)) / (2 * A), y = oy + t * dy;
      if (t > 1e-3 && t < best && y >= y0 && y <= y1 && R + t * bd >= 0) {
        const nx = X + t * dx, nz = Z + t * dz, ny = -b * (a + b * y), l = Math.sqrt(nx * nx + ny * ny + nz * nz);
        best = t; entryK = -1; entryN[0] = nx / l; entryN[1] = ny / l; entryN[2] = nz / l;
      }
    }
  }
  for (let n = 0; n < 2 && dy !== 0; n++) {
    const yc = n ? y0 : y1, rr = n ? r0 : r1, t = (yc - oy) / dy, x = X + t * dx, z = Z + t * dz;
    if (t > 1e-3 && t < best && x * x + z * z <= rr * rr) { best = t; entryK = n ? -3 : -2; entryN[0] = 0; entryN[1] = n ? -1 : 1; entryN[2] = 0; }
  }
  return best;
}
function hit(s, ox, oy, oz, dx, dy, dz) {
  if (s.rail) return railEntry(s, ox, oy, oz, dx, dy, dz);
  if (s.hole) return holeEntry(s, ox, oy, oz, dx, dy, dz);
  return curvedEntry(s, ox, oy, oz, dx, dy, dz);
}
function curvedEntry(s, ox, oy, oz, dx, dy, dz) {
  if (s.blob) return blobEntry(s.blob, ox, oy, oz, dx, dy, dz);
  if (s.cone) return coneEntry(s.cone, ox, oy, oz, dx, dy, dz);
  if (s.bar) return barEntry(s, ox, oy, oz, dx, dy, dz);
  if (s.limb) return limbEntry(s.limb, ox, oy, oz, dx, dy, dz);
  if (s.crown) return crownEntry(s, ox, oy, oz, dx, dy, dz);
  return solidEntry(s, ox, oy, oz, dx, dy, dz);
}
function solidEntry(s, ox, oy, oz, dx, dy, dz) {
  if (s.parts) return groupEntry(s, ox, oy, oz, dx, dy, dz);
  if (s.cloth) return clothEntry(s.cloth, ox, oy, oz, dx, dy, dz);
  return entry(s.P, ox, oy, oz, dx, dy, dz);
}
// Ray against a group of solids that casts shadows as one: the nearest hit on a part whose box the ray enters.
function groupEntry(g, ox, oy, oz, dx, dy, dz) {
  const ix = 1 / dx, iy = 1 / dy, iz = 1 / dz;
  let best = Infinity;
  for (const s of g.parts) if (boxEntry(s.bb, ox, oy, oz, ix, iy, iz) < best) best = Math.min(best, hit(s, ox, oy, oz, dx, dy, dz));
  return best;
}
// The hull under the hatch: a ray that enters through the opening in its deck (the first plane) goes on into the well.
function holeEntry(s, ox, oy, oz, dx, dy, dz) {
  const t = entry(s.P, ox, oy, oz, dx, dy, dz), x = ox + dx * t, z = oz + dz * t;
  return entryK === 0 && x > HATCH[0] && x < HATCH[1] && z > HATCH[2] && z < HATCH[3] ? Infinity : t;
}
// Ray against a round bar: coneEntry with the bar's axis swapped in for y, then the normal swapped back.
function barEntry(s, ox, oy, oz, dx, dy, dz) {
  const k = s.axis, t = k ? coneEntry(s.bar, ox, oz, oy, dx, dz, dy) : coneEntry(s.bar, oy, ox, oz, dy, dx, dz), n = entryN[k];
  entryN[k] = entryN[1]; entryN[1] = n;
  return t;
}
// One perforated slab per railing replaces individual posts without filling the open spaces.
function railEntry(s, ox, oy, oz, dx, dy, dz) {
  const t = entry(s.P, ox, oy, oz, dx, dy, dz);
  if (!Number.isFinite(t)) return t;
  const [z0, y0, slope, spacing] = s.rail, z = oz + dz * t - z0;
  const y = oy + dy * t - y0 - slope * z, post = z % spacing;
  return y < 0.06 || y > 0.7 || Math.abs(y - 0.3) < 0.05 || post < 0.05 || post > spacing - 0.05 ? t : Infinity;
}
// Ray against an ellipsoid: solve in the space where it is a unit sphere. Sets entryK -4 and entryN.
function blobEntry(e, ox, oy, oz, dx, dy, dz) {
  const qx = (ox - e[0]) / e[3], qy = (oy - e[1]) / e[4], qz = (oz - e[2]) / e[5], vx = dx / e[3], vy = dy / e[4], vz = dz / e[5];
  const A = vx * vx + vy * vy + vz * vz, B = 2 * (qx * vx + qy * vy + qz * vz), C = qx * qx + qy * qy + qz * qz - 1, disc = B * B - 4 * A * C;
  if (disc < 0) return Infinity;
  const sq = Math.sqrt(disc), t = (-B - sq) / (2 * A) > 1e-3 ? (-B - sq) / (2 * A) : (-B + sq) / (2 * A);
  if (t <= 1e-3) return Infinity;
  const nx = (qx + t * vx) / e[3], ny = (qy + t * vy) / e[4], nz = (qz + t * vz) / e[5], l = Math.sqrt(nx * nx + ny * ny + nz * nz);
  entryK = -4; entryN[0] = nx / l; entryN[1] = ny / l; entryN[2] = nz / l;
  return t;
}
// Ray against a tapered limb: its round side or an end cap, solved across the limb's axis. Sets entryK (-1 side, -2 far
// end, -3 near end) and entryN, like coneEntry.
function limbEntry(L, ox, oy, oz, dx, dy, dz) {
  const wx = L[3], wy = L[4], wz = L[5], k = L[8], qx = ox - L[0], qy = oy - L[1], qz = oz - L[2];
  const qa = qx * wx + qy * wy + qz * wz, da = dx * wx + dy * wy + dz * wz;
  const px = qx - qa * wx, py = qy - qa * wy, pz = qz - qa * wz, ex = dx - da * wx, ey = dy - da * wy, ez = dz - da * wz;
  const r = L[7] + k * qa, kd = k * da, A = ex * ex + ey * ey + ez * ez - kd * kd, B = px * ex + py * ey + pz * ez - r * kd;
  const disc = B * B - A * (px * px + py * py + pz * pz - r * r);
  if (disc < 0) return Infinity; // a ray that never enters the endless cone cannot cross its end caps either
  let best = limbCaps(L, px, py, pz, ex, ey, ez, qa, da);
  if (Math.abs(A) < 1e-9) return best;
  for (let n = -1; n <= 1; n += 2) {
    const t = (-B + n * Math.sqrt(disc)) / A, s = qa + t * da;
    if (t > 1e-3 && t < best && s >= 0 && s <= L[6] && r + t * kd >= 0) { best = t; limbNormal(L, px + t * ex, py + t * ey, pz + t * ez); }
  }
  return best;
}
// The flat ends of limb L, for a ray that starts p across and qa along the axis and moves e across and da along it.
function limbCaps(L, px, py, pz, ex, ey, ez, qa, da) {
  let best = Infinity;
  for (let n = 0; n < 2 && da !== 0; n++) {
    const s = n ? L[6] : 0, r = L[7] + L[8] * s, t = (s - qa) / da, cx = px + t * ex, cy = py + t * ey, cz = pz + t * ez;
    if (t > 1e-3 && t < best && cx * cx + cy * cy + cz * cz <= r * r) {
      best = t; entryK = n ? -2 : -3;
      entryN[0] = n ? L[3] : -L[3]; entryN[1] = n ? L[4] : -L[4]; entryN[2] = n ? L[5] : -L[5];
    }
  }
  return best;
}
// The side normal of limb L where the hit lies c across the axis: out from the axis, tipped by the taper.
function limbNormal(L, cx, cy, cz) {
  const l = Math.sqrt(cx * cx + cy * cy + cz * cz) || 1, nx = cx / l - L[8] * L[3], ny = cy / l - L[8] * L[4], nz = cz / l - L[8] * L[5];
  const m = Math.sqrt(nx * nx + ny * ny + nz * nz);
  entryK = -1; entryN[0] = nx / m; entryN[1] = ny / m; entryN[2] = nz / m;
}
// Smooth 3D value noise in [0, 1], one octave on a unit lattice, for the leaf clumps; LEAF_PERM also picks leaf glyphs.
const LEAF_PERM = new Uint8Array(512), LEAF_VALUES = new Float32Array(256);
for (let i = 0; i < 256; i++) { LEAF_PERM[i] = i; LEAF_VALUES[i] = hash(i, 7.3); }
for (let i = 255; i > 0; i--) {
  const j = Math.floor(hash(i, 1.9) * (i + 1)), p = LEAF_PERM[i];
  LEAF_PERM[i] = LEAF_PERM[j]; LEAF_PERM[j] = p;
}
LEAF_PERM.copyWithin(256, 0, 256);
function leafNoise(x, y, z) {
  const fx = Math.floor(x), fy = Math.floor(y), fz = Math.floor(z), X = fx & 255, Y = fy & 255, Z = fz & 255;
  let u = x - fx, v = y - fy, w = z - fz;
  u = u * u * (3 - 2 * u); v = v * v * (3 - 2 * v); w = w * w * (3 - 2 * w);
  const P = LEAF_PERM, V = LEAF_VALUES, a = P[X] + Y, b = P[X + 1] + Y, aa = P[a] + Z, ab = P[a + 1] + Z, ba = P[b] + Z, bb = P[b + 1] + Z;
  const c00 = V[P[aa]] + (V[P[ba]] - V[P[aa]]) * u, c10 = V[P[ab]] + (V[P[bb]] - V[P[ab]]) * u;
  const c01 = V[P[aa + 1]] + (V[P[ba + 1]] - V[P[aa + 1]]) * u, c11 = V[P[ab + 1]] + (V[P[bb + 1]] - V[P[ab + 1]]) * u;
  const c0 = c00 + (c10 - c00) * v, c1 = c01 + (c11 - c01) * v;
  return c0 + (c1 - c0) * w;
}
let leafN = 0; // the leaf noise at the last clump sample
// How far clump k reaches toward the point (x, y, z) from its centre; leaves the noise there in leafN.
function clumpRadius(k, x, y, z) {
  leafN = leafNoise(x * k[5] + k[6], y * k[5], z * k[5] - k[6]);
  return k[3] + k[4] * Math.min(2 * leafN - 1, 0.6);
}
// Ray against a tree's crown: the leaf clumps the ray reaches, nearest first, until the next one starts beyond the best
// hit. Sets entryN and entryK, -6 - code, where code is 2 * clump (+ 1 for a clump's far side); the crown keeps the leaf
// noise at its hit for shadeLeaf.
const REACH_T = new Float64Array(16), REACH_I = new Int32Array(16), CROWN_N = [0, 0, 0];
function crownEntry(s, ox, oy, oz, dx, dy, dz) {
  const t = s.crown;
  let best = Infinity, code = 0, n = reachClumps(t, ox, oy, oz, dx, dy, dz);
  for (let j = 0; j < n && REACH_T[j] < best; j++) {
    const at = clumpEntry(t.clumps[REACH_I[j]], ox, oy, oz, dx, dy, dz);
    if (at >= best) continue;
    best = at; code = 2 * REACH_I[j] - 6 - entryK; s.leafN = leafN;
    CROWN_N[0] = entryN[0]; CROWN_N[1] = entryN[1]; CROWN_N[2] = entryN[2];
  }
  entryK = -6 - code; entryN[0] = CROWN_N[0]; entryN[1] = CROWN_N[1]; entryN[2] = CROWN_N[2];
  return best;
}
// Puts the clumps of tree t whose outer sphere the ray enters in REACH_I, ordered by where it enters (REACH_T); returns
// how many. Rays from the eye reuse its offsets until the eye or wind moves (eyeClumps).
function reachClumps(t, ox, oy, oz, dx, dy, dz) {
  if (ox === cam.x && oy === cam.y && oz === cam.z) return reachFromEye(eyeClumps(t), dx, dy, dz);
  let n = 0;
  for (let i = 0; i < t.clumps.length; i++) {
    const k = t.clumps[i], X = ox - k[0], Y = oy - k[1], Z = oz - k[2], tc = -(X * dx + Y * dy + Z * dz);
    const h = tc * tc - X * X - Y * Y - Z * Z + k[13] * k[13];
    if (h > 0 && tc > -k[13]) n = keepReach(n, tc - Math.sqrt(h), i);
  }
  return n;
}
// The same for a ray from the eye, over V [offset x, y, z, squared distance less the outer radius squared, outer radius]
// for each clump.
function reachFromEye(V, dx, dy, dz) {
  let n = 0;
  for (let i = 0; i < V.length; i += 5) {
    const tc = -(V[i] * dx + V[i + 1] * dy + V[i + 2] * dz), h = tc * tc - V[i + 3];
    if (h > 0 && tc > -V[i + 4]) n = keepReach(n, tc - Math.sqrt(h), i / 5);
  }
  return n;
}
// Inserts clump i, which the ray enters at `at`, into the n sorted so far.
function keepReach(n, at, i) {
  let j = n;
  for (; j > 0 && REACH_T[j - 1] > at; j--) { REACH_T[j] = REACH_T[j - 1]; REACH_I[j] = REACH_I[j - 1]; }
  REACH_T[j] = at; REACH_I[j] = i;
  return n + 1;
}
// For rays from the eye, each clump of tree t's offset from the eye, its squared distance less its outer radius squared,
// and its outer radius, kept until the eye or the wind moves.
function eyeClumps(t) {
  const at = t.eyeAt;
  if (at[0] === cam.x && at[1] === cam.y && at[2] === cam.z && at[3] === treesSwayedAt) return t.eye;
  at[0] = cam.x; at[1] = cam.y; at[2] = cam.z; at[3] = treesSwayedAt;
  t.clumps.forEach((k, i) => {
    const x = cam.x - k[0], y = cam.y - k[1], z = cam.z - k[2];
    t.eye.set([x, y, z, x * x + y * y + z * z - k[13] * k[13], k[13]], 5 * i);
  });
  return t.eye;
}
// Ray against a leaf clump. One or two noise samples locate the near surface.
// A gap can cause another sample for the far surface, seen from inside, or let the ray through.
// Sets entryK (-6 near side, -7 far side) and entryN.
function clumpEntry(k, ox, oy, oz, dx, dy, dz) {
  const X = ox - k[0], Y = oy - k[1], Z = oz - k[2], tc = -(X * dx + Y * dy + Z * dz), outer = k[13];
  const m2 = X * X + Y * Y + Z * Z - tc * tc; // squared distance from the centre to the ray
  if (m2 >= outer * outer || tc < -outer) return Infinity;
  let rho = k[3];
  // A ray that passes well inside the clump meets it nearly head on, so one sample places the hit.
  for (let i = m2 < 0.36 * rho * rho ? 1 : 0; i < 2; i++) {
    const t = rho * rho > m2 ? tc - Math.sqrt(rho * rho - m2) : tc;
    rho = clumpRadius(k, X + t * dx, Y + t * dy, Z + t * dz);
  }
  if (rho * rho <= m2) return Infinity;
  const t = tc - Math.sqrt(rho * rho - m2);
  return t > 1e-3 && leafN >= k[7] ? leafHit(-6, X, Y, Z, dx, dy, dz, t, rho) : clumpFar(k, X, Y, Z, dx, dy, dz, tc, m2);
}
function clumpFar(k, X, Y, Z, dx, dy, dz, tc, m2) {
  if (k[3] * k[3] <= m2) return Infinity;
  const t0 = tc + Math.sqrt(k[3] * k[3] - m2), rho = clumpRadius(k, X + t0 * dx, Y + t0 * dy, Z + t0 * dz);
  if (rho * rho <= m2 || leafN < k[7] + 0.18) return Infinity;
  const t = tc + Math.sqrt(rho * rho - m2);
  return t > 1e-3 ? leafHit(-7, X, Y, Z, dx, dy, dz, t, -rho) : Infinity;
}
function leafHit(side, X, Y, Z, dx, dy, dz, t, rho) {
  entryK = side; entryN[0] = (X + t * dx) / rho; entryN[1] = (Y + t * dy) / rho; entryN[2] = (Z + t * dz) / rho;
  return t;
}
const RAY = new Float64Array(6); // the ray in the cloth's frame: origin u, v, w, then direction u, v, w
const clothGap = (k, t) => RAY[2] + t * RAY[5] - clothDepth(k, RAY[0] + t * RAY[3], RAY[1] + t * RAY[4]);
function clothEntry(k, ox, oy, oz, dx, dy, dz) {
  const qx = ox - k.at[0], qz = oz - k.at[2], u = qx * k.cu + qz * k.su, v = k.at[1] - oy, w = qz * k.cu - qx * k.su;
  const du = dx * k.cu + dz * k.su, dw = dz * k.cu - dx * k.su, iu = 1 / du, iv = -1 / dy, iw = 1 / dw;
  const u0 = (k.u0 - u) * iu, u1 = (k.u1 - u) * iu, v0 = -v * iv, v1 = (k.v1 - v) * iv, w0 = (k.w0 - w) * iw, w1 = (k.w1 - w) * iw;
  const near = Math.max(1e-3, Math.min(u0, u1), Math.min(v0, v1), Math.min(w0, w1));
  const far = Math.min(Math.max(u0, u1), Math.max(v0, v1), Math.max(w0, w1));
  entryK = -1;
  if (!(near < far)) return Infinity;
  RAY[0] = u; RAY[1] = v; RAY[2] = w; RAY[3] = du; RAY[4] = -dy; RAY[5] = dw;
  const m = (near + far) / 2, fa = clothGap(k, near), fm = clothGap(k, m);
  const slope = k.ripple ? k.ripple * ((k.ku + 2.4) * Math.abs(du) + 0.5 * Math.abs(dy))
    : Math.abs(k.belly) * (1.88 * k.ku * Math.abs(du) + 2.6 * k.kv * Math.abs(dy));
  if (Math.abs(dw) >= slope) {
    if (fa === 0 || fm === 0 || (fa <= 0) !== (fm <= 0)) return clothRoot(k, near, fa, m, fm);
    const fb = clothGap(k, far);
    return fb === 0 || (fm <= 0) !== (fb <= 0) ? clothRoot(k, m, fm, far, fb) : Infinity;
  }
  const p = 2.4 * du - 0.5 * dy, a = du * k.ku, b = dy * k.kv;
  const curve = k.ripple ? k.ripple * (2 * Math.abs(a * p) + p * p)
    : Math.abs(k.belly) * (1.88 * a * a + 10.4 * Math.abs(a * b) + 3 * b * b);
  const jump = k.ripple ? 0 : 1.88 * Math.abs(k.belly * a);
  const first = clothSearch(k, near, fa, m, fm, curve, jump);
  return Number.isFinite(first) ? first : clothSearch(k, m, fm, far, clothGap(k, far), curve, jump);
}
function clothEdgeBends(k, ua, ub, jump) {
  let bends = 0;
  if (jump) {
    const lo = Math.min(ua, ub), hi = Math.max(ua, ub);
    if (lo < -k.half && hi > -k.half) bends += jump;
    if (lo < k.half && hi > k.half) bends += jump;
  }
  return bends;
}
function clothSpanMiss(fa, fb, span, curve, bends) {
  const error = curve * span * span / 8 + bends * span / 4;
  return (fa <= 0) === (fb <= 0) && Math.min(Math.abs(fa), Math.abs(fb)) > error;
}
function clothSearch(k, a, fa, b, fb, curve, jump) {
  const span = b - a, ua = RAY[0] + a * RAY[3], ub = RAY[0] + b * RAY[3];
  const bends = clothEdgeBends(k, ua, ub, jump);
  if (clothSpanMiss(fa, fb, span, curve, bends)) return Infinity;
  if (fa === 0 && clothInside(k, ua, RAY[1] + a * RAY[4])) return a;
  if ((fa <= 0) !== (fb <= 0) && Math.abs(fb - fa) / span > curve * span + 2 * bends) {
    return clothRoot(k, a, fa, b, fb);
  }
  if (span * (Math.abs(RAY[3]) + Math.abs(RAY[4]) + Math.abs(RAY[5])) < 1e-5) {
    return fa === 0 || fb === 0 || (fa <= 0) !== (fb <= 0) ? clothRoot(k, a, fa, b, fb) : Infinity;
  }
  const m = (a + b) / 2, fm = clothGap(k, m);
  const first = clothSearch(k, a, fa, m, fm, curve, jump);
  return Number.isFinite(first) ? first : clothSearch(k, m, fm, b, fb, curve, jump);
}
function clothRoot(k, a, fa, b, fb) {
  if (fa === 0) return clothInside(k, RAY[0] + a * RAY[3], RAY[1] + a * RAY[4]) ? a : Infinity;
  if (fb === 0) return clothInside(k, RAY[0] + b * RAY[3], RAY[1] + b * RAY[4]) ? b : Infinity;
  const h = (a + b) / 2, fh = clothGap(k, h);
  if ((fa <= 0) === (fh <= 0)) { a = h; fa = fh; } else { b = h; fb = fh; }
  const m = a + (b - a) * fa / (fa - fb), fm = clothGap(k, m);
  const t = (fa <= 0) === (fm <= 0) ? m + (b - m) * fm / (fm - fb) : a + (m - a) * fa / (fa - fm);
  const u = RAY[0] + t * RAY[3], v = RAY[1] + t * RAY[4];
  return clothInside(k, u, v) ? t : Infinity;
}
// Which side of cloth k a ray (dx, dy, dz) meets at (u, v), as face 13 or 14 from the sign of the cloth's normal along
// the ray, so an edge marks where the cloth folds out of sight.
function clothSide(k, u, v, dx, dy, dz) {
  clothSlope(k, u, v);
  const du = SLOPE[0];
  return (-du * k.cu - k.su) * dx + SLOPE[1] * dy + (k.cu - du * k.su) * dz > 0 ? 13 : 14;
}
// Solids come nearest first, so once the nearest possible point of the next one is past the hit, none can come closer.
function trace(list, col, ox, oy, oz, dx, dy, dz) {
  const ix = 1 / dx, iy = 1 / dy, iz = 1 / dz;
  for (const s of list) {
    if (s.closest >= hitT) break;
    if (col < s.i0 || col > s.i1 || boxEntry(s.bb, ox, oy, oz, ix, iy, iz) > hitT) continue;
    const t = hit(s, ox, oy, oz, dx, dy, dz);
    if (t < hitT) { hitT = t; hitK = entryK; hitS = s; if (entryK < 0) { hitN[0] = entryN[0]; hitN[1] = entryN[1]; hitN[2] = entryN[2]; } }
  }
}

// ---- Night lighting ----------------------------------------------------------------------
// Lamps, lit windows, the ship's lanterns, and the beacon light what is near them, falling off
// with distance, and the solids near each light cast its shadows. The moon adds a dim, soft fill; the
// lighthouse beam sweeps the harbor.
let shadows = !touchFirst.matches;
// Solids marked shadow: false (thin raised trim) cast no shadows; their shadows are too fine for the glyph grid.
function casters(list, x, y, z, r) {
  return list.filter(({ bb: b, shadow }) => {
    const ex = Math.max(b[0] - x, 0, x - b[3]), ey = Math.max(b[1] - y, 0, y - b[4]), ez = Math.max(b[2] - z, 0, z - b[5]);
    return shadow !== false && ex + ey + ez > 0 && ex * ex + ey * ey + ez * ez < r * r; // near the light but not around it
  });
}
// A lamp that does not shade lights without shadow rays. The ship's lamps meet the hatch as one caster (HATCH_CASTER).
function lamp(x, y, z, i, r, inShip = false, shade = true) {
  const near = shade ? casters(inShip ? SHIP_CASTERS : world, x, y, z, r) : [];
  return { x, y, z, i, r2: r * r, inShip, near, tiles: new Map(), wx: x, wy: y, wz: z };
}
const centre = ({ bb: b }) => [(b[0] + b[3]) / 2, (b[1] + b[4]) / 2, (b[2] + b[5]) / 2];
const SHIP_CASTERS = ship.filter((s) => !HATCH_PARTS.includes(s)).concat([HATCH_CASTER]);
const LIGHTS = [
  ...world.filter((s) => s.mat === "l" && s !== beacon && s !== antennaLamp).map((s) => lamp(...centre(s), 1, 10)),
  ...ship.filter((s) => s.mat === "l").map((s) => {
    const [i, r, shade] = s.light || [0.9, 9, true];
    return lamp(...centre(s), i, r, true, shade);
  }),
  lamp(-7.4, 3, 20.8, 0.22, 2.3), lamp(-2.6, 3, 20.8, 0.22, 2.3), lamp(-0.8, 3, 23.2, 0.22, 2.3), lamp(-0.8, 3, 25.7, 0.22, 2.3),
  lamp(...centre(beacon), 1.1, 16),
];
const BEAM = { x: -36, y: 13.8, z: -24, reach: 95 };
// Lights reaching each 8 m tile of the ground plan, so a point checks only the few lamps near it.
const TILE = 8, LIGHTGRID = new Map();
for (const L of LIGHTS) {
  const r = Math.sqrt(L.r2) + 1;
  fileByTile(LIGHTGRID, TILE, L.x - r, L.z - r, L.x + r, L.z + r, L);
}
// Moves the ship's lights with the ship and turns the beam, once per frame.
function moveLights() {
  for (const L of LIGHTS) {
    if (!L.inShip) continue;
    const lx = L.x - SX;
    L.wx = SX + rc * lx - rs * L.y; L.wy = rs * lx + rc * L.y + bob; L.wz = L.z;
  }
  BEAM.a = T * 0.5; BEAM.dx = Math.cos(BEAM.a); BEAM.dz = Math.sin(BEAM.a);
}
// Light reaching a point with normal n: [brightness, share of it from lamps]. shade = false skips shadow rays.
function lightAt(x, y, z, nx, ny, nz, shade = shadows) {
  const moon = 0.035 + 0.17 * Math.max(0, nx * MOON[0] + ny * MOON[1] + nz * MOON[2]) + 0.04 * Math.max(0, ny);
  let warm = 0;
  for (const L of LIGHTGRID.get(tileKey(TILE, x, z)) || NONE) {
    const lx = L.wx - x, ly = L.wy - y, lz = L.wz - z, d2 = lx * lx + ly * ly + lz * lz;
    if (d2 > L.r2) continue;
    const d = Math.sqrt(d2), ndl = (nx * lx + ny * ly + nz * lz) / d, f = 1 - d2 / L.r2;
    const add = ndl > 0 ? L.i * f * f * (0.35 + 0.65 * ndl) : 0;
    if (add > 0.02 && !(shade && shadowed(L, x + nx * 0.03, y + ny * 0.03, z + nz * 0.03, lx / d, ly / d, lz / d, d))) warm += add;
  }
  const beam = beamOn(x, z) * Math.max(0.3, ny + 0.5);
  return [moon + warm + beam, (warm + beam) / (moon + warm + beam)];
}
// Is the way from a point to a light blocked by one of the solids near the light? Every solid is convex and the light
// faces the point, so the solid being shaded (hitS) cannot block its own light.
function shadowed(L, ox, oy, oz, dx, dy, dz, dist) {
  if (L.inShip) {
    const x = ox - SX, y = oy - bob;
    [ox, oy, dx, dy] = [rc * x + rs * y + SX, -rs * x + rc * y, rc * dx + rs * dy, -rs * dx + rc * dy];
  }
  const ix = 1 / dx, iy = 1 / dy, iz = 1 / dz;
  for (const s of tileCasters(L, ox, oz)) if (s !== hitS && boxEntry(s.bb, ox, oy, oz, ix, iy, iz) < dist && hit(s, ox, oy, oz, dx, dy, dz) < dist) return true;
  return false;
}
// The light's casters that can stand between it and any point above or below the 1 m plan tile at (x, z): those whose box
// meets the plan rectangle spanning the tile and the light. Boxes already allow for swaying and floating.
function tileCasters(L, x, z) {
  const tx = Math.floor(x), tz = Math.floor(z), key = tx * 4096 + tz;
  let list = L.tiles.get(key);
  if (!list) {
    const x0 = Math.min(tx, L.x), x1 = Math.max(tx + 1, L.x), z0 = Math.min(tz, L.z), z1 = Math.max(tz + 1, L.z);
    list = L.near.filter(({ bb: b }) => b[0] <= x1 && b[3] >= x0 && b[2] <= z1 && b[5] >= z0);
    L.tiles.set(key, list);
  }
  return list;
}
// Brightness of the sweeping beam where it falls on the ground at (x, z).
function beamOn(x, z) {
  const hx = x - BEAM.x, hz = z - BEAM.z, d = Math.sqrt(hx * hx + hz * hz);
  if (d < 3 || d > BEAM.reach) return 0;
  const off = Math.abs(hx * BEAM.dz - hz * BEAM.dx) / d, ahead = hx * BEAM.dx + hz * BEAM.dz;
  return ahead > 0 && off < 0.07 ? 0.8 * (1 - off / 0.07) * (1 - d / BEAM.reach) : 0;
}

// Density ramp of shading glyphs, from empty to solid; letters stay for labels and signs only.
const RAMP = " .`',:;~-=+*#%@▒▓█";
// One sparse 8x8 tile keeps intro drawing cheap; frames only shift these cached glyphs.
const INTRO_NOISE = Array.from({ length: 64 }, (_, c) => {
  const seed = (c * 37) % 97;
  return seed % 3 ? " " : RAMP[1 + seed % (RAMP.length - 1)];
});
const RANGE = { lighthouse: 400, nest: 30, office: 40, antenna: 50, lifeboat: 25, tender: 25 };
const MOON = (() => { const v = [0.2, 0.3, 0.93], l = Math.hypot(...v); return v.map((c) => c / l); })();
// Objects whose feature is not in the page's list are scenery.
for (const s of [...world, ...ship]) if (s.spot && !spots[s.spot]) s.spot = null;
const anchors = {};
for (const [list, lift] of [[world, 0], [ship, 1]]) {
  for (const s of list) {
    if (!s.spot || s.anchor === false) continue;
    const b = s.bb, a = (anchors[s.spot] ||= { x: 0, y: 0, z: 0, n: 0, r: 0, ship: lift });
    a.x += (b[0] + b[3]) / 2; a.y += (b[1] + b[4]) / 2; a.z += (b[2] + b[5]) / 2; a.n++;
    a.r = Math.max(a.r, (b[3] - b[0]) / 2, (b[5] - b[2]) / 2, (b[4] - b[1]) / 3);
    if (s.post) (a.posts ||= []).push({ x: (b[0] + b[3]) / 2, y: b[4], z: (b[2] + b[5]) / 2 });
  }
}
for (const a of Object.values(anchors)) {
  a.x /= a.n; a.y /= a.n; a.z /= a.n;
  if (a.posts) a.post = {
    x: a.posts.reduce((n, p) => n + p.x, 0) / a.posts.length,
    y: a.posts.reduce((n, p) => n + p.y, 0) / a.posts.length,
    z: a.posts.reduce((n, p) => n + p.z, 0) / a.posts.length
  };
}

const ZOOM = 0.9; // glyph size relative to the old default, like pressing Cmd-minus once: the same view in 1.23 times the cells
const MAX_CELLS = 76000, FULL_AREA = 2560 * 1440; // rays a frame allowed up to a 2560 by 1440 stage
let cols = 0, rows = 0, cellW = 8, cellH = 13, scale = 1, target = null, padX = 0, padY = 0, aspect = 1, viewW = 0, viewH = 0;
// The grid cell under the pointer while the mouse is free, or -1.
let hover = -1;
const safe = { left: 0, right: 0, top: 0, bottom: 0 };
const MONO = PAGE && getComputedStyle(document.documentElement).getPropertyValue("--mono");
const BASE = { "": "#5c6a88", k: "#e9eefb", w: "#3f78b8", d: "#22406a", m: "#a9c8f0", o: "#dba66b", s: "#efe6cf",
  t: "#a3adc2", l: "#ffd479", r: "#e0705f", b: "#62a8e0", f: "#3a4562", h: "#7ee0c3", g: "#6fbf73", y: "#e3d3a3", n: "#9b8a62",
  G: "#a5d36e", M: "#4f8a4a", p: "#17171c", v: "#10172b" };
// Each colour in four tiers for the night lighting: dark, dim, bright, and warmed by lamplight.
const mix = (a, b, f) => "#" + [1, 3, 5].map((i) => Math.round(parseInt(a.slice(i, i + 2), 16) * (1 - f) + parseInt(b.slice(i, i + 2), 16) * f).toString(16).padStart(2, "0")).join("");
const COLORS = {};
for (const [k, c] of Object.entries(BASE)) {
  // Pitch-dark openings (p: gun ports, the hatch's well) take no warm tint.
  const warm = (v) => (k === "p" ? v : mix(v, "#ffd479", 0.45));
  Object.assign(COLORS, { [k]: c, [k + "w"]: warm(c) });
  // Eight levels from near black to full colour (and a little past it for the brightest), plus warm ones.
  for (let i = 0; i < 8; i++) {
    const lv = i < 7 ? mix("#060a14", c, Math.min(1, 0.12 + (i + 1) * 0.15)) : mix(c, "#ffffff", 0.25);
    Object.assign(COLORS, { [k + i]: lv, [k + "w" + i]: warm(lv) });
  }
}
// Colour class names per material: levels 0 to 7, then the same levels warmed, so room shading builds no strings.
const CLASS = {};
for (const k of Object.keys(BASE)) CLASS[k] = Array.from({ length: 16 }, (_, i) => k + (i > 7 ? "w" : "") + (i & 7));
function measure() {
  // Draw at the display's own pixel ratio so the browser never rescales the canvas; only the backing-store area is capped,
  // because large high-DPR windows otherwise exceed browser canvas limits.
  const w = stage.clientWidth, h = stage.clientHeight;
  dpr = Math.min(devicePixelRatio || 1, Math.sqrt(4096 * 4096 / (w * h)));
  // Reset the backing store only for a real size change, immediately before drawing; flooring keeps the cap.
  if (canvas.width !== Math.floor(w * dpr)) canvas.width = Math.floor(w * dpr);
  if (canvas.height !== Math.floor(h * dpr)) canvas.height = Math.floor(h * dpr);
  // Before the Low multiplier, the base grid grows glyphs above FULL_AREA.
  // Its cell cap falls with the square root of stage area: about 51000 cells at 3840 by 2160.
  // Each cell is about twice as tall as wide.
  const px = Math.max(Math.sqrt(2 * w * h / (MAX_CELLS * Math.min(1, Math.sqrt(FULL_AREA / (w * h))))), ZOOM * Math.max(6.5, Math.min(11, innerWidth * 0.0068)) * scale) * (preferences.graphics === "low" ? COARSEST : 1);
  aspect = w / h;
  viewW = w; viewH = h;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = BACKGROUND; ctx.fillRect(0, 0, canvas.width / dpr, canvas.height / dpr);
  ctx.textBaseline = "top";
  // Whole device pixels per cell, so every glyph lands on the pixel grid: a fractional pitch smears thin strokes at small sizes.
  ctx.font = `${px}px ${MONO}`;
  const advance = ctx.measureText("M").width * dpr, across = Math.max(1, Math.round(advance));
  ctx.font = `${px * across / advance}px ${MONO}`;
  cellW = across / dpr; cellH = Math.max(1, Math.round(px * dpr)) / dpr;
  cols = Math.max(20, Math.floor(w / cellW));
  rows = Math.max(12, Math.floor(h / cellH));
  padX = Math.round((w - cols * cellW) / 2 * dpr) / dpr; padY = Math.round((h - rows * cellH) / 2 * dpr) / dpr;
  const style = getComputedStyle(stage);
  for (const edge of Object.keys(safe)) safe[edge] = parseFloat(style.getPropertyValue(`--safe-${edge}`)) || 0;
  signWidth = 0;
  G = new Array(cols * rows); C = new Array(cols * rows);
  ID = new Int32Array(cols * rows); D = new Float32Array(cols * rows); SP = new Array(cols * rows);
  DG = new Array(cols * rows); DC = new Array(cols * rows);
  dirty = true; // Grid measurement clears the canvas, including an idle room's last frame.
}

// Per-cell glyph, colour class, surface id (solid and face) and depth; the edge pass reads them.
let G, C, ID, D, SP;
// The camera you see the scene with (VIEW); while a ray goes through a window, the camera on the window's other side.
const VIEW = {};
let cam = VIEW;
let renders = 0; // counts render calls, so textures can do per-frame work once
function swayRoomCamera() {
  if (interior === CABIN || interior === GUN_DECK) {
    // Trace the room in its own frame around the player, with the hull's roll and a smaller pitch. They turn the other
    // way in a room that faces aft, so the outside through its windows keeps its horizon.
    const s = interior.flip ? -1 : 1, rl = s * rs, pc = Math.cos(roll * 0.25), ps = s * Math.sin(roll * 0.25);
    for (const v of [cam.f, cam.r, cam.u]) {
      const x = rc * v[0] + rl * v[1], y = -rl * v[0] + rc * v[1], z = v[2];
      v[0] = x; v[1] = pc * y + ps * z; v[2] = -ps * y + pc * z;
    }
  }
}
// The camera, the sky and the solids in view for one frame, before any row is cast; tenths of a second key the sky.
let seenWorld = NONE, seenShip = NONE;
function view(tenths) {
  renders++;
  const tanV = 0.62, tanH = tanV * aspect;
  const cy = Math.cos(me.yaw), sy = Math.sin(me.yaw), cp = Math.cos(me.pitch), sp = Math.sin(me.pitch);
  const fx = sy * cp, fy = sp, fz = cy * cp, rx = cy, rz = -sy, ux = -sp * sy, uy = cp, uz = -sp * cy;
  cam = VIEW;
  Object.assign(cam, { x: me.x, y: me.eye, z: me.z, f: [fx, fy, fz], r: [rx, 0, rz], u: [ux, uy, uz], tanH, tanV });
  swayRoomCamera();
  swingRoomLanterns();
  // Camera origin in the ship frame (rotate by -roll about the ship's long axis, after the bob).
  cam.lx = rc * (me.x - SX) + rs * (me.eye - bob) + SX; cam.ly = -rs * (me.x - SX) + rc * (me.eye - bob);
  gatherClouds(tenths);
  const scenery = interior ? interior.solids : world, vessel = interior ? NONE : ship;
  seenWorld = cull(scenery, false); seenShip = cull(vessel, true);
  if (!interior) groundRings();
  openRooms();
}
// Casts and draws a frame on the page. It is newer than any frame the ray workers still have in hand, so those are
// dropped: they would compose an older moment over it.
function render() {
  if (frames.some((f) => f.settled)) DG.fill(undefined);
  for (const f of frames) for (const [, bmp] of f.bitmaps) bmp.close();
  frames.length = 0;
  view(performance.now() / 100);
  for (let j = 0; j < rows; j++) castRow(j, seenWorld, seenShip);
  draw(compose());
}
// Everything after the cast but the drawing: crests, the projected details, the sign and the map. Returns the middle cell.
function compose() {
  crests();
  // Grass, palms, the fountain, rigging, pennants and gulls show outside, and through the windows of the room you are in.
  if (!interior || OUTSIDE.on) {
    cam = interior ? OUTSIDE : VIEW;
    drawGrass();
    drawPalms();
    drawFountain();
    drawRigging();
    drawPennants();
    gulls();
    cam = VIEW;
  }
  const mid = (rows >> 1) * cols + (cols >> 1);
  // A free pointer over a doc object aims the card at it; otherwise the crosshair cell decides.
  const hovering = hover >= 0 && !document.pointerLockElement && !mapMode, aim = hovering ? hover : mid;
  const spot = SP[aim], looked = spot && D[aim] < (RANGE[spot] || 12);
  show(moved || hovering ? jumped || (looked ? spot : nearby()) : null);
  if (hook?.on) {
    LINE.clear();
    signBox = mapBox = null;
    MAPCELLS = new Map();
    stage.dispatchEvent(new Event("harbor:frame"));
  } else {
    minimap();
    labelTarget(spot, looked);
  }
  return mid;
}
// A hill crest against the sky, the sea or far ground catches the moon: two colour tiers brighter, and a surface id of
// its own, so the edge pass outlines it. Nearer rows of flat ground are never so far apart. It compares each ground
// cell with the cell above, so it runs once every row is cast.
function crests() {
  if (introProgress < 1) return;
  for (let c = cols; c < cols * rows; c++) {
    const t = D[c];
    if ((ID[c] === LAND_ID || ID[c] === -LAND_ID) && t < 70 && D[c - cols] > t * 2 + 5) {
      C[c] = C[c].slice(0, -1) + Math.min(7, Number(C[c].slice(-1)) + 2);
      ID[c] = CREST_ID;
    }
  }
}
function labelTarget(spot, looked) {
  // Seat posted signs on their world-space support tops, not the aimed surface.
  const a = target && anchors[target], post = !interior && a?.post;
  const tops = post && a.posts.map(p => project(p, Math.floor));
  const at = post ? project(post, Math.floor) : looked && spot === target ? [cols >> 1, rows >> 1] : a && project(a);
  const span = at && tops && tops.every(Boolean) ? Math.max(...tops.map(p => Math.abs(p[0] - at[0]))) * 2 + 3 : 0;
  if (span) at[1] = Math.max(...tops.map(p => p[1]));
  label(at, span);
}
// Each tile of one row by TILE_W columns keeps only the solids whose screen rectangle reaches it. What the windows show
// keeps only the row's solids.
function castRow(j, seenWorld, seenShip) {
  const [fx, fy, fz] = cam.f, [rx, ry, rz] = cam.r, [ux, uy, uz] = cam.u;
  const v = (1 - (2 * j + 1) / rows) * cam.tanV, inRow = (s) => s.j0 <= j && j <= s.j1;
  const inRowWorld = seenWorld.filter(inRow), inRowShip = seenShip.filter(inRow);
  if (OUTSIDE.on) { OUTSIDE.rowWorld = OUTSIDE.seenWorld.filter(inRow); OUTSIDE.rowShip = OUTSIDE.seenShip.filter(inRow); }
  for (const R of ROOMS) R.row = R.seen ? R.seen.filter(inRow) : NONE;
  for (let a = 0, c = j * cols; a < cols; a += TILE_W) {
    const b = a + TILE_W - 1;
    rowWorld = inRowWorld.filter((s) => s.i0 <= b && a <= s.i1); rowShip = inRowShip.filter((s) => s.i0 <= b && a <= s.i1);
    for (let i = a; i <= b && i < cols; i++, c++) {
      // Cells behind the noise are not visible yet; cast only the live scene revealed by the sweep.
      if (introProgress < 1 && introDistance(i, j) > 0) {
        put(c, " ", "f", 0, Infinity); SP[c] = null;
        continue;
      }
      const h = ((2 * i + 1) / cols - 1) * cam.tanH;
      const dx = fx + rx * h + ux * v, dy = fy + ry * h + uy * v, dz = fz + rz * h + uz * v, n = Math.sqrt(dx * dx + dy * dy + dz * dz);
      cast(c, i, (i + j) & 1, dx / n, dy / n, dz / n);
    }
  }
}

// Screen rectangle of each solid's bounding box this frame, so a ray only tests solids that can cover its cell,
// and the solids in view, nearest first by the distance from the camera to their box.
let rowWorld = [], rowShip = []; // the solids of the screen tile being cast
const TILE_W = 8;
const boxView = new Float64Array(24), NEAR = 0.01; // per box corner: right and up offsets from the camera, and depth
const rect = [0, 0, 0, 0]; // screen columns and rows a box covers: i0, i1, j0, j1
// Grows `rect` by a point `a` right, `u` up and `d` ahead of the camera.
function grow(a, u, d) {
  const si = (a / d / cam.tanH + 1) * cols / 2, sj = (1 - u / d / cam.tanV) * rows / 2;
  rect[0] = Math.min(rect[0], si); rect[1] = Math.max(rect[1], si); rect[2] = Math.min(rect[2], sj); rect[3] = Math.max(rect[3], sj);
}
// Puts the corners of box b in boxView and grows `rect` by those in front; returns how many are behind the near plane.
function viewCorners(b, inShip) {
  const [f0, f1, f2] = cam.f, [r0, r1, r2] = cam.r, [u0, u1, u2] = cam.u;
  let behind = 0;
  for (let k = 0; k < 8; k++) {
    let x = k & 1 ? b[3] : b[0], y = k & 2 ? b[4] : b[1];
    const z = k & 4 ? b[5] : b[2];
    if (inShip) { const lx = x - SX; x = SX + rc * lx - rs * y; y = rs * lx + rc * y + bob; }
    const px = x - cam.x, py = y - cam.y, pz = z - cam.z, d = px * f0 + py * f1 + pz * f2;
    boxView[k * 3] = px * r0 + py * r1 + pz * r2; boxView[k * 3 + 1] = px * u0 + py * u1 + pz * u2; boxView[k * 3 + 2] = d;
    if (d < NEAR) behind++;
    else grow(boxView[k * 3], boxView[k * 3 + 1], d);
  }
  return behind;
}
// A box partly behind you: the box edges that cross the near plane bound the rest. A box at least 0.2 m away has
// nothing on screen closer than NEAR in depth, so the clipped box covers every cell it can.
function growClipped() {
  for (let k = 0; k < 8; k++) {
    for (let bit = 1; bit < 8; bit <<= 1) {
      const n = k | bit, dk = boxView[k * 3 + 2], dn = boxView[n * 3 + 2], f = (NEAR - dk) / (dn - dk);
      if (n !== k && (dk < NEAR) !== (dn < NEAR)) grow(boxView[k * 3] + f * (boxView[n * 3] - boxView[k * 3]), boxView[k * 3 + 1] + f * (boxView[n * 3 + 1] - boxView[k * 3 + 1]), NEAR);
    }
  }
}
// With `clip` [i0, i1, j0, j1], only solids that reach that screen rectangle count as seen.
function cull(list, inShip, clip = null) {
  const ox = inShip ? cam.lx : cam.x, oy = inShip ? cam.ly : cam.y, oz = cam.z, seen = [];
  for (const s of list) {
    const b = s.bb;
    const ex = Math.max(b[0] - ox, 0, ox - b[3]), ey = Math.max(b[1] - oy, 0, oy - b[4]), ez = Math.max(b[2] - oz, 0, oz - b[5]);
    s.closest = Math.sqrt(ex * ex + ey * ey + ez * ez);
    rect[0] = rect[2] = Infinity; rect[1] = rect[3] = -Infinity;
    const behind = viewCorners(b, inShip);
    if (behind === 8) continue; // wholly behind you
    if (s.closest < 0.2) { s.i0 = s.j0 = -1; s.i1 = cols; s.j1 = rows; } // around you: test everywhere
    else {
      if (behind) growClipped();
      s.i0 = Math.floor(rect[0]) - 1; s.i1 = Math.ceil(rect[1]) + 1; s.j0 = Math.floor(rect[2]) - 1; s.j1 = Math.ceil(rect[3]) + 1;
    }
    if (s.i1 < 0 || s.i0 >= cols || s.j1 < 0 || s.j0 >= rows) continue; // beside, above or below the view
    if (clip && (s.i1 < clip[0] || s.i0 > clip[1] || s.j1 < clip[2] || s.j0 > clip[3])) continue;
    seen.push(s);
  }
  return seen.sort((a, c) => a.closest - c.closest);
}

// A few gulls circle over the harbor, drawn only where they are against the sky.
function gulls() {
  for (let g = 0; g < 5; g++) {
    const a = T * 0.22 + g * 1.3, r = 10 + g * 4;
    const p = project({ x: Math.cos(a) * r - 4, y: 13 + g * 1.6 + Math.sin(T + g), z: 6 + Math.sin(a) * r });
    const c = p && p[0] >= 0 && p[0] < cols && p[1] >= 0 && p[1] < rows ? p[1] * cols + p[0] : -1;
    if (c >= 0 && ID[c] === 0) { G[c] = "^"; C[c] = "k"; }
  }
}

// Screen cell of an anchor (possibly off screen), or null when it is behind you.
function project(a, snap = Math.round) {
  const p = [a.x - cam.x, a.y + (a.ship ? bob : 0) - cam.y, a.z - cam.z];
  const dot = (v) => v[0] * p[0] + v[1] * p[1] + v[2] * p[2], z = dot(cam.f);
  if (z < 0.3) return null;
  return [snap(((dot(cam.r) / z / cam.tanH + 1) / 2) * cols), snap(((1 - dot(cam.u) / z / cam.tanV) / 2) * rows)];
}

// Signs use scene cells.
const LINE = new Map();
let signBox = null, signRows = [], signLinks = [], signWidth = "", signInset = 2;
// `columns` splits stacked touch links into that many columns, if `room` columns of the screen hold them, for a
// board too tall for its supports.
function signLayout(width, mode, available, columns = 1, room = 0) {
  const key = `${width}/${mode}/${available}/${columns}/${room}`;
  if (key === signWidth) return;
  signWidth = key;
  signInset = mode ? 1 : 2;
  signRows = [];
  signLinks = [];
  const wrap = (text, cls) => {
    while (text.length > width) {
      const space = text.lastIndexOf(" ", width);
      const end = space > 0 ? space : width;
      signRows.push([text.slice(0, end), cls]);
      text = text.slice(end).trimStart();
    }
    signRows.push([text, cls]);
  };
  const short = (text, limit = width) => text.length > limit ? text.slice(0, limit - 1) + "…" : text;
  const links = [...card.querySelectorAll("a")];
  const body = mode < 3 || available >= links.length + 4;
  wrap(mode >= 2 ? short(card.querySelector("h3").textContent) : card.querySelector("h3").textContent, "l");
  // The docs board's body is its links, which the sign lists as link rows; the text would repeat them.
  if (body && !card.querySelector("p a")) wrap(mode >= 2 ? short(card.querySelector("p").textContent) : card.querySelector("p").textContent, "k");
  if (touchFirst.matches) {
    signRows.push(["", "t"]);
    const texts = links.map((a) => `[${a.textContent}]`);
    const inline = texts.join(" ").length <= width;
    // A stacked link row is at least 12px tall; one blank row makes a 24px target.
    const rowHeight = inline ? 1 : Math.max(1, 12 / cellH);
    const height = inline ? Math.ceil(44 / cellH) : rowHeight * 2;
    // Columns share the room; a label that does not fit its column is cut short.
    const fitWidth = Math.floor((room - 2 * signInset - columns + 1) / columns);
    const split = columns > 1 && !inline && fitWidth >= 6;
    const colWidth = split ? Math.min(fitWidth, Math.max(...texts.map((text) => short(text).length))) : 0;
    const perColumn = split ? Math.ceil(links.length / columns) : links.length;
    let left = signInset;
    links.forEach((a, n) => {
      const text = short(texts[n], split ? colWidth : width);
      const row = signRows.length + (inline ? 0 : (n % perColumn) * height + (rowHeight - 1) / 2);
      if (split) left = signInset + Math.floor(n / perColumn) * (colWidth + 1);
      signLinks.push({ row, start: row - (height - 1) / 2, height, left, width: text.length, text, a });
      left = inline ? left + text.length + 1 : signInset;
    });
    return;
  }
  if (!mode) signRows.push(["", "t"]);
  for (const a of links) {
    const start = signRows.length;
    wrap(mode === 3 ? short(`[${a.textContent}]`) : `[${a.textContent}]`, "h");
    const height = signRows.length - start;
    signLinks.push({ start, height, a });
  }
}
function label(at, span = 0) {
  LINE.clear();
  signBox = null;
  card.hidden = mapMode === 2;
  if (card.hidden || !card.firstChild) return;
  const {top, right, bottom, left} = safe;
  const i0 = Math.max(1, Math.ceil((left - padX) / cellW));
  const i1 = Math.min(cols - 1, Math.floor((stage.clientWidth - right - padX) / cellW));
  const j0 = Math.max(1, Math.ceil((top - padY) / cellH));
  const j1 = Math.min(rows - 1, Math.floor((stage.clientHeight - bottom - padY) / cellH));
  // The touch pad and the speaker button share the bottom-left corner; signs keep clear of both.
  const shown = [pad, soundButton].filter((el) => el.offsetParent).map((el) => el.getBoundingClientRect());
  const controls = shown.length ? { left: Math.min(...shown.map((r) => r.left)), top: Math.min(...shown.map((r) => r.top)),
    right: Math.max(...shown.map((r) => r.right)), bottom: Math.max(...shown.map((r) => r.bottom)) } : null;
  const padLeft = controls ? Math.floor((controls.left - 12 - padX) / cellW) : i1;
  const padTop = controls ? Math.floor((controls.top - 12 - padY) / cellH) : j1;
  const menuBounds = document.getElementById("menu-open").getBoundingClientRect();
  const menuLeft = Math.floor((menuBounds.left - 12 - padX) / cellW), menuTop = Math.floor((menuBounds.top - 12 - padY) / cellH);
  const below = mapBox ? Math.max(j0, mapBox.oj + mapBox.h + 1) : j0;
  const side = Math.min(i1, mapBox ? mapBox.oi - 1 : i1, padLeft);
  const anchor = at && [Math.max(i0, Math.min(i1 - 1, at[0])), Math.max(j0, Math.min(j1 - 1, at[1]))];
  const areas = [
    [i0, below, i1, Math.min(j1, padTop, menuTop)],
    [i0, below, Math.min(i1, padLeft, menuLeft), j1],
    [i0, j0, Math.min(side, menuLeft), j1]
  ];
  if (span) {
    const obstacles = [[menuLeft, menuTop, Math.ceil((menuBounds.right + 12 - padX) / cellW), Math.ceil((menuBounds.bottom + 12 - padY) / cellH)]];
    if (mapBox) obstacles.push([mapBox.oi - 1, mapBox.oj - 1, mapBox.oi + mapBox.w + 1, mapBox.oj + mapBox.h + 1]);
    if (controls) obstacles.push([padLeft, padTop, Math.ceil((controls.right + 12 - padX) / cellW), Math.ceil((controls.bottom + 12 - padY) / cellH)]);
    signBox = signPlace(at, [[i0, j0, i1, j1]], span, obstacles);
  }
  signBox ||= signPlace(anchor, areas);
  if (!signBox) {
    const clearLeft = controls ? Math.max(i0, Math.ceil((controls.right + 12 - padX) / cellW)) : i0;
    signBox = signFit(anchor, clearLeft, j0, i1, Math.min(j1, menuTop), 3)
      || signFit(anchor, clearLeft, j0, Math.min(i1, menuLeft), j1, 3);
  }
  if (signBox && anchor && !signBox.seated) signLeader(...anchor);
}
function signPlace(at, areas, span = 0, obstacles = []) {
  for (let mode = 0; mode < 3; mode++) {
    for (const area of areas) {
      const fit = signFit(at, ...area, mode, span, obstacles);
      if (fit) return fit;
    }
  }
  return null;
}
// A tall sign that does not fit tries more link columns, as many as touch links can fill.
function signFit(at, i0, j0, i1, j1, mode = 0, span = 0, obstacles = []) {
  let columns = 1, fit = signFitIn(at, i0, j0, i1, j1, mode, span, obstacles, columns);
  while (!fit && touchFirst.matches && columns < signLinks.length) fit = signFitIn(at, i0, j0, i1, j1, mode, span, obstacles, ++columns);
  return fit;
}
function signFitIn(at, i0, j0, i1, j1, mode, span, obstacles, columns) {
  const width = Math.min(52, i1 - i0 - (mode ? 2 : 4));
  if (width < 1 || j1 <= j0) return null;
  signLayout(width, mode, j1 - j0, columns, i1 - i0);
  const w = Math.max(span, ...signRows.map(([text]) => text.length + signInset * 2),
    ...signLinks.map((link) => (link.left || signInset) + (link.width || 0) + signInset));
  const h = Math.ceil(Math.max(signRows.length, ...signLinks.map((link) => link.row === undefined ? link.start + link.height : link.row + 1))) + 2;
  const hitTop = Math.min(0, ...signLinks.map((link) => link.start + 1));
  const hitBottom = Math.max(h, ...signLinks.map((link) => link.start + link.height + 1));
  if (hitBottom - hitTop > j1 - j0) return null;
  if (span) return seatBoard(at, w, h, hitTop, hitBottom, i0, j0, i1, j1, obstacles);
  const [ai, aj] = at || [i0, j0];
  const i = at ? ai + 4 + w > i1 ? ai - 4 - w : ai + 4 : i0;
  const j = at ? aj - h - 2 < j0 ? aj + 2 : aj - h - 2 : j0;
  return { i: Math.max(i0, Math.min(i1 - w, i)), j: Math.max(j0 - hitTop, Math.min(j1 - hitBottom, j)), w, h, overlay: mode === 3, seated: false };
}
function seatBoard(at, w, h, hitTop, hitBottom, i0, j0, i1, j1, obstacles) {
  const i = at[0] - Math.floor(w / 2), j = at[1] - h + 1;
  if (i < i0 || i + w > i1 || j + hitTop < j0 || j + hitBottom > j1) return null;
  if (obstacles.some(([x0, y0, x1, y1]) => i < x1 && i + w > x0 && j + hitTop < y1 && j + hitBottom > y0)) return null;
  return { i, j, w, h, overlay: false, seated: true };
}
function signLeader(ai, aj) {
  const { i, j, w, h } = signBox;
  // Leader from the object to the nearest frame cell.
  const ei = Math.max(i, Math.min(i + w - 1, ai)), ej = Math.max(j, Math.min(j + h - 1, aj));
  let x = ai, y = aj;
  const dx = Math.abs(ei - x), dy = Math.abs(ej - y), sx = Math.sign(ei - x), sy = Math.sign(ej - y);
  LINE.set(y * cols + x, "*");
  for (let err = dx - dy, n = Math.max(dx, dy); n > 1; n--) {
    const e2 = 2 * err, mx = e2 > -dy, my = e2 < dx;
    if (mx) { err -= dy; x += sx; }
    if (my) { err += dx; y += sy; }
    LINE.set(y * cols + x, mx && my ? (sx === sy ? "\\" : "/") : mx ? "-" : "|");
  }
}
function signHit(x, y) {
  if (!signBox) return null;
  const r = canvas.getBoundingClientRect();
  const i = (x - r.left - padX) / cellW - signBox.i;
  const j = (y - r.top - padY) / cellH - signBox.j - 1;
  if (i < 1 || i >= signBox.w - 1) return null;
  return signLinks.find((link) => j >= link.start && j < link.start + link.height
    && (link.left === undefined || i >= link.left && i < link.left + link.width))?.a || null;
}

// ---- Mini map: the island in text, every point of interest, and you; M picks, M again fills the screen.
const ORDER = Object.keys(spots).filter((id) => anchors[id]);
if (ORDER.length < Object.keys(spots).length) console.warn("harbor: no scene object for", Object.keys(spots).filter((id) => !anchors[id]).join(", "));
const WORLD = { x0: -62, x1: 48, z0: -44, z1: 56 };
let MAPCELLS = new Map();
let mapMode = 0, pick = 0, jumped = null, mapBox = null; // mapMode: 0 idle, 1 picking, 2 full screen
function minimap() {
  MAPCELLS = new Map();
  if (interior) { mapBox = null; return; }
  const left = Math.max(1, Math.ceil((safe.left - padX) / cellW)), right = Math.max(1, Math.ceil((safe.right - padX) / cellW));
  const top = Math.max(1, Math.ceil((safe.top - padY) / cellH)), bottom = Math.max(1, Math.ceil((safe.bottom + 72 - padY) / cellH));
  const full = mapMode === 2, w = full ? cols - left - right : Math.min(30, cols - left - right), h = full ? rows - top - bottom : Math.min(15, rows - top - bottom);
  mapBox = { oi: full ? left : cols - w - right, oj: top, w, h, iw: w - 2, ih: h - 3 };
  mapFrame();
  mapTerrain();
  mapMarks();
}
// Puts a glyph at (i, j) of the map box, frame included.
const mapPut = (i, j, ch, cls) => MAPCELLS.set((mapBox.oj + j) * cols + mapBox.oi + i, [ch, cls]);
function mapFrame() {
  const { w, h, iw } = mapBox, full = mapMode === 2;
  for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) mapPut(i, j, j === 0 || j === h - 1 ? "-" : i === 0 || i === w - 1 ? "|" : " ", "t");
  const tip = mapMode ? `< ${spots[ORDER[pick]].title} > Enter` : touchFirst.matches ? "tap: map" : "M: map";
  [...(full ? tip + "   M or Esc closes" : tip).slice(0, iw)].forEach((ch, i) => mapPut(i + 1, h - 2, ch, "h"));
  if (touchFirst.matches) mapPut(w - 2, 0, full ? "x" : "+", "h");
}
function mapTerrain() {
  for (let j = 0; j < mapBox.ih; j++) {
    for (let i = 0; i < mapBox.iw; i++) {
      const [x, z] = fromMap(i + 0.5, j + 0.5), y = groundHeight(x, z);
      let cell = [(i + j) % 6 ? " " : "~", "d"];
      if (y > 1.12) cell = pathMask(x, z) > 0.5 || Math.hypot(x - 5, z - 24.6) < 3.2 ? ["+", "s"] : [",", "g"];
      else if (y > 0) cell = [".", "y"];
      else if (y > -1.2) cell = ["~", "w"];
      mapPut(i + 1, j + 1, ...cell);
    }
  }
}
// Every landmark at its true footprint: buildings and boxes, round things, canopies, rocks, the dock, boats and
// the ship with its deck details; then the points of interest, their names on the big map, and you.
function mapMarks() {
  for (const s of world) footprint(s, s.mat === "l" ? "l" : s.mat);
  for (const s of ship) footprint(s, s.mat === "l" ? "l" : "o");
  const f = toMap(5, 24.6);
  if (mapInside(f)) mapPut(f[0] + 1, f[1] + 1, "O", "w");
  ORDER.forEach(mapPoint);
  if (mapMode === 2) mapLabels();
  if (mapMode) mapPoint(ORDER[pick], pick);
  const p = toMap(me.x, me.z);
  if (mapInside(p)) mapPut(p[0] + 1, p[1] + 1, "^>v<"[Math.round(((me.yaw % 6.283) + 6.283) / 1.5708) % 4], "k");
}
const mapInside = ([i, j]) => i >= 0 && i < mapBox.iw && j >= 0 && j < mapBox.ih;
function footprint(s, cls) {
  const b = s.bb;
  if (s.thin || b[3] - b[0] > 40 || b[4] < 0.5) return;
  const [i0, j0] = toMap(b[0], b[5]), [i1, j1] = toMap(b[3], b[2]);
  const ch = s.blob || s.crown ? (s.mat === "t" ? "@" : "%") : s.cone ? "@" : s.mat === "o" ? "=" : "#";
  for (let j = Math.max(0, j0); j <= Math.min(mapBox.ih - 1, j1); j++) {
    for (let i = Math.max(0, i0); i <= Math.min(mapBox.iw - 1, i1); i++) {
      if (s.hull && !mapHullCell(i, j)) continue;
      mapPut(i + 1, j + 1, ch, cls);
    }
  }
}
function mapHullCell(i, j) {
  const [x, z] = fromMap(i + 0.5, j + 0.5), p = shipProfile(z);
  return p && Math.abs(x - SX) <= p[0];
}
function mapPoint(id, n) {
  const p = toMap(anchors[id].x, anchors[id].z), picked = mapMode && n === pick;
  if (mapInside(p)) mapPut(p[0] + 1, p[1] + 1, picked ? "@" : "*", picked ? "h" : "l");
}
// Names on the big map, right of their point, else left of it, else left out where the ship crowds them.
function mapLabels() {
  const taken = new Set(ORDER.map((id) => toMap(anchors[id].x, anchors[id].z).join()));
  const f = toMap(5, 24.6);
  taken.add(f.join());
  ORDER.forEach((id, n) => {
    const p = toMap(anchors[id].x, anchors[id].z), text = spots[id].title.slice(0, 16);
    const free = (i0) => i0 >= 0 && i0 + text.length < mapBox.iw && [...text].every((_, k) => !taken.has(`${i0 + k},${p[1]}`));
    const places = [p[0] + 2, p[0] - 1 - text.length];
    if (p[1] === f[1]) {
      if (places[0] <= f[0] && f[0] < places[0] + text.length) places[0] = f[0] + 1;
      if (places[1] <= f[0] && f[0] < places[1] + text.length) places[1] = f[0] - text.length;
    }
    const i0 = places.find(free);
    if (!mapInside(p) || i0 === undefined) return;
    [...text].forEach((ch, k) => { taken.add(`${i0 + k},${p[1]}`); mapPut(i0 + k + 1, p[1] + 1, ch, mapMode && n === pick ? "h" : "k"); });
  });
}
const toMap = (x, z) => [Math.floor(((x - WORLD.x0) / (WORLD.x1 - WORLD.x0)) * mapBox.iw), Math.floor(((WORLD.z1 - z) / (WORLD.z1 - WORLD.z0)) * mapBox.ih)];
const fromMap = (i, j) => [WORLD.x0 + (i / mapBox.iw) * (WORLD.x1 - WORLD.x0), WORLD.z1 - (j / mapBox.ih) * (WORLD.z1 - WORLD.z0)];
// Find a free viewing spot on the same level; ship landmarks must fit on the narrow deck.
function standFor(a) {
  for (const r of [2.5, 4, 6, 8, 12, 16].filter((r) => a.ship || r >= Math.min(a.r * 2.5, 16))) {
    for (let k = 0; k < 8; k++) {
      const x = a.x + r * Math.sin(k * 0.785), z = a.z - r * Math.cos(k * 0.785), fy = floorAt(x, z);
      if (fy !== null && aboard(x, z) === !!a.ship && !blocked(x, z, fy)) return [x, z];
    }
  }
  return null;
}
// Walks to a point of interest along the roads (or jumps there with reduced motion), then faces it.
let walkPath = [], walkTo = null;
function standAt(id) {
  return (hook?.on && hook.stands?.[id]) || standFor(anchors[id]);
}
function go(id) {
  const stand = standAt(id);
  setMap(0); moved = true; dirty = true; jumped = null;
  stopWalk(); walkTo = null;
  if (!stand) return;
  if (reduced.matches) { me.x = stand[0]; me.z = stand[1]; me.eye = floorAt(...stand) + 1.6; face(id); return; }
  const path = route(nearestNode(me.x, me.z), nearestNode(...stand));
  if (!path.length) return;
  const points = [[me.x, me.z], ...path, stand];
  const obstacles = routeObstaclesForWalk();
  for (let i = 1; i < points.length; i++) {
    if (!clear(points[i - 1], points[i], obstacles)) {
      if (approachGraph) buildWalk(points, id, approachGraph);
      else requestWalkGraph(points, id);
      return;
    }
  }
  walkPath = points.slice(1);
  walkTo = id;
}
function face(id) {
  const a = anchors[id];
  me.yaw = Math.atan2(a.x - me.x, a.z - me.z);
  me.pitch = Math.max(-1.1, Math.min(1.1, Math.atan2(a.y + (a.ship ? bob : 0) - me.eye, Math.hypot(a.x - me.x, a.z - me.z))));
  jumped = id;
}
function shipDockPoint([x, z]) {
  return x >= SX - 3.1 && x <= 7 && z >= -16 && z < 14;
}
function nearestNode(x, z) {
  if (shipDockPoint([x, z])) return x >= 3 ? 4 : 1;
  return NODES.reduce((b, n, i) => (Math.hypot(n[0] - x, n[1] - z) < Math.hypot(NODES[b][0] - x, NODES[b][1] - z) ? i : b), 0);
}
// Exact slab test against the same open walking bounds used by blocked().
function slabInterval(a, c, b) {
  let enter = 0, exit = 1;
  for (const k of [0, 2]) {
    const p = a[k / 2], d = c[k / 2] - p, low = walkBound(b, k), high = walkBound(b, k + 3);
    if (d === 0) {
      if (p <= low || p >= high) return null;
    } else {
      const t0 = (low - p) / d, t1 = (high - p) / d;
      enter = Math.max(enter, Math.min(t0, t1));
      exit = Math.min(exit, Math.max(t0, t1));
      if (enter >= exit) return null;
    }
  }
  return enter < exit ? [enter, exit] : null;
}
const alongSegment = (a, c, t) => [a[0] + (c[0] - a[0]) * t, a[1] + (c[1] - a[1]) * t];
function edgeCut(a, c, p, q) {
  const dx = c[0] - a[0], dz = c[1] - a[1], ex = q[0] - p[0], ez = q[1] - p[1];
  const det = dx * ez - dz * ex;
  if (det === 0) return null;
  const px = p[0] - a[0], pz = p[1] - a[1];
  const t = (px * ez - pz * ex) / det, u = (px * dz - pz * dx) / det;
  return u >= 0 && u <= 1 ? t : null;
}
function shipFloorEdges() {
  const edges = [];
  const sections = [HULL.map(([z, w]) => [z, w - 0.25]),
    [[-14.6, 2.1 - 0.25], [-9, 2.1 + 5.6 * 0.08 - 0.25]]];
  for (const stations of sections) {
    for (let i = 1; i < stations.length; i++) {
      const [z0, w0] = stations[i - 1], [z1, w1] = stations[i];
      edges.push([[SX - w0, z0], [SX + w0, z0]], [[SX - w1, z1], [SX + w1, z1]]);
      for (const side of [-1, 1]) edges.push([[SX + side * w0, z0], [SX + side * w1, z1]]);
    }
  }
  return edges;
}
const SHIP_FLOOR_EDGES = shipFloorEdges();
function floorCuts(a, c, enter = 0, exit = 1) {
  const cuts = [enter, exit];
  for (const f of FLOORS) {
    for (let k = 0; k < 4; k++) {
      const axis = k >> 1, d = c[axis] - a[axis], t = (f[k] - a[axis]) / d;
      if (d !== 0 && t > enter && t < exit) cuts.push(t);
    }
  }
  if (Math.min(a[0], c[0]) <= SX + 3.1 && Math.max(a[0], c[0]) >= SX - 3.1 &&
      Math.min(a[1], c[1]) <= 13 && Math.max(a[1], c[1]) >= -15) {
    for (const [p, q] of SHIP_FLOOR_EDGES) {
      const t = edgeCut(a, c, p, q);
      if (t !== null && t > enter && t < exit) cuts.push(t);
    }
  }
  return cuts.sort((a, b) => a - b);
}
// The lowest and highest ground along a segment: the shore's from its monotone ramps, plus the relief's bound when
// the walking height matters. Relief never lowers the ground, so coverage checks skip it.
function terrainRange(a, c, withRelief = true) {
  const x = (a[0] + c[0]) / 2, z = (a[1] + c[1]) / 2;
  const radius = Math.hypot(c[0] - a[0], c[1] - a[1]) / 2, [rise, peak] = withRelief ? reliefRange(x, z, radius) : [0, 0];
  const distance = landDistance(x, z), spread = radius * 1.25;
  const low = 1.2 - 2.8 * smooth((distance + spread + 6) / 7.5);
  const high = 1.2 - 2.8 * smooth((distance - spread + 6) / 7.5);
  const x0 = Math.min(a[0], c[0]), x1 = Math.max(a[0], c[0]);
  const wallMin = smooth((x0 + 8) / 1.5) * smooth((9 - x1) / 1.5);
  const wallMax = smooth((x1 + 8) / 1.5) * smooth((9 - x0) / 1.5);
  const y0 = 1.2 - (14 - Math.min(a[1], c[1])) * 1.6;
  const y1 = 1.2 - (14 - Math.max(a[1], c[1])) * 1.6;
  return [Math.max(-1.6, low + Math.min(0, y0 - low) * wallMax) + rise,
    Math.max(-1.6, high + Math.min(0, y1 - high) * wallMin) + peak];
}
function floorRange(a, c, withRelief = true) {
  const [x, z] = alongSegment(a, c, 0.5);
  const f = FLOORS.find(([x0, x1, z0, z1]) => x >= x0 && x < x1 && z >= z0 && z < z1);
  let y0, y1;
  if (f) {
    y0 = f[4](...a); y1 = f[4](...c);
  } else if (shipFloor(x, z) !== null) {
    const roof = z >= -14.6 && z < -9 && Math.abs(x - SX) <= 2.1 + (z + 14.6) * 0.08 - 0.25;
    y0 = bob + (roof ? 4.8 : shipProfile(a[1])[1]) * rc + rs * (a[0] - SX);
    y1 = bob + (roof ? 4.8 : shipProfile(c[1])[1]) * rc + rs * (c[0] - SX);
  } else return terrainRange(a, c, withRelief);
  return [Math.min(y0, y1), Math.max(y0, y1)];
}
function floorIntervalCovered(a, c) {
  if (floorRange(a, c, false)[0] > 0.1) return true;
  const middle = alongSegment(a, c, 0.5);
  if (floorAt(...middle) === null || Math.hypot(c[0] - a[0], c[1] - a[1]) < 1e-7) return false;
  return floorIntervalCovered(a, middle) && floorIntervalCovered(middle, c);
}
function floorCovered(a, c) {
  const cuts = floorCuts(a, c);
  for (let i = 1; i < cuts.length; i++) {
    if (floorAt(...alongSegment(a, c, cuts[i])) === null) return false;
    const before = floorAt(...alongSegment(a, c, Math.max(cuts[i - 1], cuts[i] - 1e-9)));
    const after = floorAt(...alongSegment(a, c, Math.min(1, cuts[i] + 1e-9)));
    if (before === null || after === null || Math.abs(after - before) > 0.6) return false;
    if (!floorIntervalCovered(alongSegment(a, c, cuts[i - 1]), alongSegment(a, c, cuts[i]))) return false;
  }
  return true;
}
function solidInterval(a, c, s, lift) {
  const [low, high] = floorRange(a, c);
  if (s.bb[1] + lift >= high + 1.7 || s.bb[4] + lift <= low + 0.3) return false;
  const middle = alongSegment(a, c, 0.5), fy = floorAt(...middle);
  if (fy !== null && walkingSolid(s, fy, lift)) return true;
  if (Math.hypot(c[0] - a[0], c[1] - a[1]) < 1e-7) return true;
  return solidInterval(a, middle, s, lift) || solidInterval(middle, c, s, lift);
}
function segmentBlocked(a, c, s) {
  const interval = slabInterval(a, c, s.bb);
  if (!interval) return false;
  const cuts = floorCuts(a, c, ...interval), lift = ship.includes(s) ? bob : 0;
  for (const t of cuts) {
    if (t <= interval[0] || t >= interval[1]) continue;
    const fy = floorAt(...alongSegment(a, c, t));
    if (fy !== null && walkingSolid(s, fy, lift)) return true;
  }
  for (let i = 1; i < cuts.length; i++) {
    if (solidInterval(alongSegment(a, c, cuts[i - 1]), alongSegment(a, c, cuts[i]), s, lift)) return true;
  }
  return false;
}
function walkable([x, z]) {
  const fy = floorAt(x, z);
  return fy !== null && !blocked(x, z, fy);
}
function routeObstacle(s, lift) {
  if (!s.solid) return false;
  const b = s.bb, a = [walkBound(b, 0), walkBound(b, 2)], c = [walkBound(b, 3), walkBound(b, 5)];
  let [low, high] = terrainRange(a, c);
  for (const [x0, x1, z0, z1, height] of FLOORS) {
    if (a[0] >= x1 || c[0] < x0 || a[1] >= z1 || c[1] < z0) continue;
    const y0 = height(Math.max(a[0], x0)), y1 = height(Math.min(c[0], x1));
    low = Math.min(low, y0, y1); high = Math.max(high, y0, y1);
  }
  return b[1] + lift < high + 1.7 && b[4] + lift > Math.max(0.1, low) + 0.3;
}
function routeObstacles() {
  return [...world.filter(s => routeObstacle(s, 0)), ...ship.filter(s => s.solid)];
}
function detourCorners(b) {
  const x0 = walkBound(b, 0), x1 = walkBound(b, 3), z0 = walkBound(b, 2), z1 = walkBound(b, 5);
  return [[x0, z0], [x1, z0], [x1, z1], [x0, z1]].filter(walkable);
}
function clear(a, c, obstacles) {
  return walkable(a) && walkable(c) && floorCovered(a, c) && !obstacles.some(s => segmentBlocked(a, c, s));
}
function* linkSteps(nodes, obstacles) {
  const links = [];
  for (let a = 0; a < nodes.length; a++) {
    for (let c = a + 1; c < nodes.length; c++) {
      if (clear(nodes[a], nodes[c], obstacles)) links.push([a, c]);
      yield;
    }
  }
  return links;
}
function clearLinks(nodes, obstacles) {
  const steps = linkSteps(nodes, obstacles);
  let step = steps.next();
  while (!step.done) step = steps.next();
  return step.value;
}
let approachGraph, routeObstacleList, routeJob, routeTimer, pendingWalk;
const ROUTE_SLICE_MS = 24;
function stationaryRoutes(run) {
  const motion = [bob, rc, rs];
  bob = 0; rc = 1; rs = 0;
  try { return run(); }
  finally { [bob, rc, rs] = motion; }
}
function routeObstaclesForWalk() {
  return routeObstacleList ??= stationaryRoutes(routeObstacles);
}
function routeNodes(obstacles) {
  const nodes = NODES.slice(0, JUNCTIONS).filter(walkable);
  nodes.push(...[[5, -15], [5, 0], [5, 10],
    [SX + 1.7, -5.4], [SX + 1.7, -9.2], [SX, -12]].filter(walkable));
  for (const { bb } of obstacles) nodes.push(...detourCorners(bb));
  return nodes;
}
function rebuildRoutes() {
  if (routeTimer) clearTimeout(routeTimer);
  routeTimer = null; routeJob = null;
  return stationaryRoutes(() => {
    const obstacles = routeObstacles();
    routeObstacleList = obstacles;
    const nodes = routeNodes(obstacles);
    approachGraph = { obstacles, nodes, edges: routeEdges(nodes, clearLinks(nodes, obstacles)) };
    return approachGraph;
  });
}
function stopWalk() {
  walkPath = [];
  pendingWalk = null;
  if (routeTimer) clearTimeout(routeTimer);
  routeTimer = null;
}
function nearestClear(point, nodes, obstacles) {
  const order = nodes.map((n, i) => [i, Math.hypot(point[0] - n[0], point[1] - n[1])]);
  order.sort((a, b) => a[1] - b[1]);
  for (const [i] of order) if (clear(point, nodes[i], obstacles)) return i;
  return -1;
}
function approachFromGraph(from, to, { obstacles, nodes, edges }) {
  if (clear(from, to, obstacles)) return [to];
  const a = nearestClear(from, nodes, obstacles), b = nearestClear(to, nodes, obstacles);
  if (a < 0 || b < 0) return [];
  const path = route(a, b, nodes, edges);
  return path.length ? [...path, to] : [];
}
function approach(from, to) {
  return approachFromGraph(from, to, approachGraph ?? rebuildRoutes());
}
function buildWalk(points, id, graph) {
  const steps = [];
  for (let i = 1; i < points.length; i++) {
    const leg = approachFromGraph(points[i - 1], points[i], graph);
    if (!leg.length) return;
    steps.push(...leg);
  }
  walkPath = steps;
  walkTo = id;
}
function routeBuildSlice() {
  routeTimer = null;
  const job = routeJob;
  if (!job || !pendingWalk) return;
  const canDefer = typeof setTimeout === "function";
  let step;
  do {
    const deadline = performance.now() + ROUTE_SLICE_MS;
    step = stationaryRoutes(() => {
      let next;
      do next = job.steps.next(); while (!next.done && performance.now() < deadline);
      return next;
    });
    if (!step.done && canDefer) {
      routeTimer = setTimeout(routeBuildSlice, 0);
      return;
    }
  } while (!step.done && pendingWalk && routeJob === job);
  if (!step.done || routeJob !== job || !pendingWalk) return;
  const { points, id } = pendingWalk;
  approachGraph = { obstacles: job.obstacles, nodes: job.nodes, edges: routeEdges(job.nodes, step.value) };
  routeJob = pendingWalk = null;
  buildWalk(points, id, approachGraph);
}
function requestWalkGraph(points, id) {
  pendingWalk = { points, id };
  if (!routeJob) {
    const obstacles = routeObstaclesForWalk();
    const nodes = stationaryRoutes(() => routeNodes(obstacles));
    routeJob = { obstacles, nodes, steps: linkSteps(nodes, obstacles) };
  }
  if (typeof setTimeout === "function") routeTimer = setTimeout(routeBuildSlice, 0);
  else routeBuildSlice();
}
function routeEdges(nodes, links) {
  const edges = nodes.map(() => []);
  for (const [a, b] of links) {
    const d = Math.hypot(nodes[b][0] - nodes[a][0], nodes[b][1] - nodes[a][1]);
    edges[a].push([b, d]); edges[b].push([a, d]);
  }
  return edges;
}
// Shortest route between two nodes (Dijkstra over weighted edges).
function route(from, to, nodes = NODES, edges = routeEdges(nodes, LINKS)) {
  const dist = nodes.map(() => Infinity), prev = [], todo = new Set(nodes.keys());
  dist[from] = 0;
  while (todo.size) {
    const u = [...todo].reduce((a, b) => (dist[a] < dist[b] ? a : b));
    todo.delete(u);
    if (u === to || dist[u] === Infinity) break;
    for (const [v, length] of edges[u]) {
      const d = dist[u] + length;
      if (todo.has(v) && d < dist[v]) { dist[v] = d; prev[v] = u; }
    }
  }
  if (dist[to] === Infinity) return [];
  const path = [];
  for (let v = to; v !== undefined; v = prev[v]) path.unshift(nodes[v]);
  return path;
}
// One frame of the auto-walk: head for the next waypoint, turning smoothly; face the object on arrival.
function autoStep(dt) {
  const [tx, tz] = walkPath[0], dx = tx - me.x, dz = tz - me.z, d = Math.hypot(dx, dz), v = 4.5 * dt;
  if (d <= v) {
    me.x = tx; me.z = tz; walkPath.shift();
    if (!walkPath.length) face(walkTo);
    return true;
  }
  me.x += (dx / d) * v; me.z += (dz / d) * v;
  const turn = Math.atan2(dx, dz) - me.yaw;
  me.yaw += Math.atan2(Math.sin(turn), Math.cos(turn)) * Math.min(1, dt * 6);
  me.pitch *= 0.9;
  return true;
}
// An open map frees the mouse (no pointer lock, a normal cursor) so you can point at it; walking hides it again.
function setMap(mode) {
  mapMode = mode;
  if (mode && document.pointerLockElement) document.exitPointerLock();
  if (mode) releaseInput();
  stage.classList.toggle("mapping", mode > 0);
}
// M picks on the map, M again fills the screen, M or Escape closes; arrows or the mouse choose, Enter goes.
function mapKey(e) {
  if (hook?.on) return false;
  if (interior) return e.code === "KeyM";
  if (e.code === "KeyM") setMap((mapMode + 1) % 3);
  else if (!mapMode) return false;
  else if (e.key === "Escape") setMap(0);
  else if (e.key === "Enter") go(ORDER[pick]);
  else if (/^Arrow/.test(e.key)) pick = (pick + (/Right|Down/.test(e.key) ? 1 : ORDER.length - 1)) % ORDER.length;
  else return false;
  moved = true; // using the map folds the intro away
  return true;
}
// Map cell under a screen point, or null outside the map.
function mapCell(cx, cy) {
  const b = mapBox, i = b && Math.floor((cx - padX) / cellW) - b.oi, j = b && Math.floor((cy - padY) / cellH) - b.oj;
  return b && i >= 0 && j >= 0 && i < b.w && j < b.h ? [i, j] : null;
}
// Points of interest nearest to a map cell, the closest first (several when they share a cell).
function nearestPoints(i, j) {
  const d = (id) => { const [pi, pj] = toMap(anchors[id].x, anchors[id].z); return Math.hypot(pi - i + 1, (pj - j + 1) * 2); };
  const all = ORDER.map((id, n) => [d(id), n]).sort((p, q) => p[0] - q[0]);
  return all.filter((p) => p[0] <= all[0][0] + 0.01).map(([, n]) => n);
}
// Hovering the open map with the mouse picks the nearest point.
function hoverMap(cx, cy) {
  const at = mapMode && mapCell(cx, cy);
  if (!at || at[1] === 0 || at[1] >= mapBox.h - 2) return;
  const near = nearestPoints(...at);
  if (!near.includes(pick)) { pick = near[0]; dirty = true; }
}
// A tap or click on the map: the corner mark resizes it, the caption goes to the pick, elsewhere picks the nearest point.
function tapMap(cx, cy) {
  const at = mapCell(cx, cy);
  if (!at) return false;
  if (at[1] === 0) setMap(mapMode === 2 ? 0 : 2);
  else if (at[1] >= mapBox.h - 2) go(ORDER[pick]);
  else {
    const near = nearestPoints(...at);
    pick = near[(near.indexOf(pick) + 1) % near.length];
    if (mapMode === 0) setMap(1);
  }
  dirty = true;
  return true;
}

function cast(c, i, odd, dx, dy, dz) {
  if (interior) castRoom(c, i, odd, dx, dy, dz);
  else castOutside(c, i, odd, dx, dy, dz, rowWorld, rowShip, true);
}
// One ray outside: the nearest of the solids (worldRow, shipRow), the moving sea surface and the sky decides the cell.
// With `inward`, a window pane shows the room behind it (lookIn).
function castOutside(c, i, odd, dx, dy, dz, worldRow, shipRow, inward) {
  // A downward ray meets the island or the sea before it sinks below the lowest wave, so no solid past that shows.
  hitT = dy < 0 ? (cam.y + SEA) / -dy : Infinity; hitS = null;
  trace(worldRow, i, cam.x, cam.y, cam.z, dx, dy, dz);
  const wS = hitS;
  const ldx = rc * dx + rs * dy, ldy = -rs * dx + rc * dy;
  const shipNear = boxEntry(SHIP_BOUNDS, cam.lx, cam.ly, cam.z, 1 / ldx, 1 / ldy, 1 / dz);
  // Parallel rays on a box boundary can yield NaN; keep those for the exact part tests.
  if (shipNear < hitT || Number.isNaN(shipNear)) trace(shipRow, i, cam.lx, cam.ly, cam.z, ldx, ldy, dz);
  nearT = 1e-3;
  // The sea cannot come between you and what lies in the hatch's well (dry), which is under the deck.
  const tw = hitS && hitS.dry ? Infinity : surfaceHit(dx, dy, dz, hitS ? hitT : Infinity);
  SP[c] = null;
  if (hitS && hitT < tw) {
    if (!inward || !hitS.room || !lookIn(c, i, odd, dx, dy, dz, ldx, ldy, hitS !== wS)) shadeSolid(c, odd, hitS !== wS, dx, dy, dz, ldx, ldy);
  } else if (tw < Infinity && onLand) shadeLand(c, odd, tw, dx, dy, dz);
  else if (tw < Infinity) shadeWater(c, tw, dx, dy, dz);
  else shadeSky(c, dx, dy, dz);
}
// The island under a ray: its normal from the slope of the height field, then shaded like any solid.
function shadeLand(c, odd, t, dx, dy, dz) {
  const [hx, hz] = groundGradient(cam.x + dx * t, cam.z + dz * t), l = Math.sqrt(hx * hx + 1 + hz * hz);
  hitS = TERRAIN; hitK = -5; hitT = t; hitN[0] = -hx / l; hitN[1] = 1 / l; hitN[2] = -hz / l;
  shadeSolid(c, odd, false, dx, dy, dz, dx, dy);
}
const GRAIN = { _: 1.35, "=": 1.3, "*": 1.5, "~": 1.25, "+": 1.1, "-": 1.1, ".": 1, ",": 0.85, ":": 0.7, ";": 0.8, '"': 0.9, "'": 0.95, "`": 0.9, " ": 1 };
// Ground marks keep their glyph and the least brightness returned here, which decreases in fog: road dirt,
// muted tan earth at grass brightness, foam and paving joints. Other textures shade like the rest of their surface.
function markFloor(s, tex) {
  if (s !== TERRAIN || !tex) return 0;
  return tex[0] === "n" ? 0.04 : tex[0] === "o" ? 0.28 : tex === "k~" ? 0.5 : tex === "s|" || tex === "s-" || tex === "s=" ? 0.35 : 0;
}
function textureColor(s, tex, b, fog, warm) {
  if (s.tex === fountainWater) return tex[0] + tier(Math.max(0.34, b), 0);
  const floor = markFloor(s, tex);
  return floor ? tex[0] + tier(Math.max(b, floor * fog), warm) : null;
}
// Brightness change for a texture's glyph. Ground marks keep one brightness whatever their glyph, so a stretch of
// road or paving stays one text run; road dirt is paler than the grass beside it.
function grainOf(s, tex) {
  if (!tex || tex.length !== 2) return 1;
  return markFloor(s, tex) ? (tex[0] === "o" ? 1.4 : 1) : GRAIN[tex[1]] || 1;
}
function shipFill(s, tex, b, fog) {
  return s.fill ? Math.max(b, s.fill * fog * (tex === "-" ? 0.65 : 1)) : b;
}
// Canvas and the flag use fixed tones, without point-light or shadow work.
function paintShipCloth(c, odd, dx, dy, dz) {
  const s = hitS, k = s.cloth, t = hitT, cell = t * 2 * cam.tanV / rows;
  const qx = cam.lx + dx * t - k.at[0], qz = cam.z + dz * t - k.at[2], u = qx * k.cu + qz * k.su, v = k.at[1] - cam.ly - dy * t;
  const id = s.id * 16 + clothSide(k, u, v, dx, dy, dz);
  if (s.flag) paintFlag(c, id, t, s.tex(u, v, cell), k);
  else paintCanvas(c, odd, id, t, s, k, u, v, qz * k.cu - qx * k.su, cell);
  SP[c] = s.spot;
}
// The black flag leaves its cloth dark, so only its pale outline and the folds of its ripples show around the pale
// Jolly Roger. The bones' slanted glyphs mirror when the flag's u runs to the left on screen.
function paintFlag(c, id, t, mark, k) {
  const mirror = k.cu * cam.r[0] + k.su * cam.r[2] < 0;
  const ch = !mark ? " " : mirror && mark === "/" ? "\\" : mirror && mark === "\\" ? "/" : mark;
  put(c, ch, mark ? "s7" : "t3", id, t);
}
// Canvas brightness follows the belly: brightest where the cloth stands farthest out (w, the hit's depth) and a few glyph
// steps darker toward its edges. The canvas keeps its flat colour tier, so it stays pale and its rows draw in few runs.
function paintCanvas(c, odd, id, t, s, k, u, v, w, cell) {
  const flat = s.fill * Math.exp(-t * 0.016), belly = k.belly ? w / (k.belly * 1.13) : 0;
  const b = flat * (0.88 + 0.3 * belly) * (s.tex(u, v, cell, k) ? 0.85 : 1);
  put(c, glyph(b, odd), CLASS.s[Math.min(7, Math.floor(flat * 9))], id, t);
}
function shadeSolid(c, odd, onShip, dx, dy, dz, ldx, ldy) {
  if (hitS.cloth) paintShipCloth(c, odd, ldx, ldy, dz);
  else if (hitS.crown) shadeLeaf(c, dx, dy, dz);
  else shadeLitSolid(c, odd, onShip, dx, dy, dz, ldx, ldy);
}
function shadeLitSolid(c, odd, onShip, dx, dy, dz, ldx, ldy) {
  const s = hitS, P = s.P, k = hitK, t = hitT;
  const lnx = k >= 0 ? P[k] : hitN[0], lny = k >= 0 ? P[k + 1] : hitN[1], nz = k >= 0 ? P[k + 2] : hitN[2];
  const nx = onShip ? rc * lnx - rs * lny : lnx, ny = onShip ? rs * lnx + rc * lny : lny;
  const px = onShip ? cam.lx + ldx * t : cam.x + dx * t, py = onShip ? cam.ly + ldy * t : cam.y + dy * t, pz = cam.z + dz * t;
  const tex = s.tex && s.tex(px, py, pz, lnx, lny, nz);
  const mat = tex && tex !== "-" ? tex[0] : s.mat, grain = grainOf(s, tex);
  let ch, cls = mat;
  if (mat === "l") {
    const flash = s === beacon ? Math.cos(T * 2.2 + Math.atan2(dx, dz) * 2) > 0.3 : s !== antennaLamp || Math.sin(T * 3) > 0;
    ch = flash ? "@" : "*"; cls = "l7";
  } else {
    const wx = onShip ? SX + rc * (px - SX) - rs * py : px, wy = onShip ? rs * (px - SX) + rc * py + bob : py;
    const dim = (tex === "-" ? 0.55 : 1) * (s.dim || 1) * grain;
    const [moonAndLamps, warm] = lightAt(wx, wy, pz, nx, ny, nz, shadows && !s.dry), lit = groundLight(s, moonAndLamps, warm, nx, ny, nz);
    // Contact shadow: walls darken toward the ground they stand on.
    const ao = ny > 0.7 ? 1 : Math.min(1, 0.55 + 0.5 * (wy - (onShip ? bob + DECK : standing(s, wy))));
    const fog = Math.exp(-t * 0.016);
    const b = shipFill(s, tex, (lit * dim * ao * (0.8 + 0.2 * Math.max(0, -(nx * dx + ny * dy + nz * dz)))) * fog + 0.02 * (1 - fog), fog);
    // Ground marks and fountain water keep their texture glyphs.
    const texture = textureColor(s, tex, b, fog, warm);
    cls = texture || mat + tier(b, warm);
    ch = texture ? tex[1] : s.limb ? barkGlyph(s, tex, b, odd, nx, nz) : surfaceGlyph(s, mat, b, ny, px, pz, odd);
  }
  // Floors get a negative id: they outline what stands on them but draw no edges themselves.
  put(c, ch, cls, (ny > 0.7 ? -1 : 1) * (s.id * 16 + (k >= 0 ? k >> 2 : 12 - k)), t);
  SP[c] = s.spot;
}
// The height a solid stands on, for its contact shadow, read once under its centre; steep ground is its own floor.
function standing(s, y) {
  return s === TERRAIN ? y : (s.ground ??= floorAt((s.bb[0] + s.bb[3]) / 2, (s.bb[2] + s.bb[5]) / 2) ?? 0);
}
// The glyph of an untextured cell: blades that lean with the wind on the grass, else one from the density ramp.
function surfaceGlyph(s, mat, b, ny, x, z, odd) {
  const grass = ny > 0.7 && (mat === "g" || mat === "G" || mat === "M") && s === TERRAIN;
  return grass && b > 0.03 ? blade(x, z, odd, b) : glyph(b, odd);
}
// Glyph for a brightness from the long ramp; the darkest cells thin out to a dither.
const glyph = (b, odd) => (b < 0.035 ? (odd ? " " : b > 0.02 ? "." : " ") : RAMP[Math.min(RAMP.length - 1, 1 + Math.floor(b * (RAMP.length - 2)))]);
// Exaggerated slope lighting makes the hills visible at night.
// The multiplier also brightens flat ground; the warm-light fraction blends it back toward 1.
function groundLight(s, lit, warm, nx, ny, nz) {
  if (s !== TERRAIN) return lit;
  const facing = nx * MOON[0] + ny * MOON[1] + nz * MOON[2] - MOON[1];
  return lit * (warm + (1 - warm) * 1.5 * Math.max(0.5, Math.min(2, 1 + 3.2 * facing)));
}
// Grass uses mostly short marks, fewer gaps and sparse tall blades that lean left or right in the island's gusts.
// Speck bits dither the lean blade by blade; shade increases gaps and reduces tall blades.
function blade(x, z, odd, b) {
  const bits = specks(x, z);
  const t = swayTime(), h = ((bits >>> 20) & 63) / 64, lit = smooth((b - 0.03) / 0.1);
  const gust = Math.sin(t * 1.7 + x * 0.35 + z * 0.22) + 0.5 * Math.sin(t * 3.1 + x * 1.3) + ((bits & 63) / 63 - 0.5) * 1.6;
  const sparse = 0.06 + 0.3 * (1 - lit), tall = sparse + 0.16 * (0.6 + 0.4 * lit), short = 1 - tall;
  if (h < sparse) return odd ? " " : ",";
  if (h < tall) return gust > 0.6 ? "/" : gust < -0.6 ? "\\" : "|";
  return h < tall + short * 0.5 ? "'" : h < tall + short * 0.85 ? "," : '"';
}
// Leaves of the crown's clump that the ray met, near side or far side (inside): the moon lights the tops of the clumps,
// their undersides and the inside of the crown stay dark, and bumps in the leaf noise catch the light while its dips
// stay dark. Lamplight needs no shadow rays here and is compressed, so a lamp under a crown warms the leaves without a
// flat bright patch. Leaf glyphs change from patch to patch and stop short of the solid blocks, and leaves draw no
// outline edges (a negative id), so gaps and the ragged rim stay soft.
function shadeLeaf(c, dx, dy, dz) {
  const s = hitS, t = hitT, ny = hitN[1], code = -6 - hitK, k = s.crown.clumps[code >> 1], inside = code & 1;
  const x = cam.x + dx * t - k[0], y = cam.y + dy * t - k[1], z = cam.z + dz * t - k[2];
  const [lit, warm] = lightAt(x + k[0], y + k[1], z + k[2], hitN[0], ny, hitN[2], false), lamp = lit * warm;
  const deep = Math.sqrt((x * k[12] + k[9]) ** 2 + (y * k[12] + k[10]) ** 2 + (z * k[12] + k[11]) ** 2);
  const relief = 0.6 + 0.6 * Math.max(0, Math.min(1, (s.leafN - k[7]) / 0.3));
  const lift = (inside ? 0.4 : 1) * k[8] * relief * (0.35 + 0.65 * smooth((deep - 0.25) / 0.55));
  const top = inside ? 0.2 : 0.35 + 0.65 * smooth((ny + 0.3) / 1.1);
  const b = Math.min(0.6, 0.16 + lift * (1.7 * top * (lit - lamp - 0.02) + 0.3 * lamp / (lamp + 0.35))) * Math.exp(-t * 0.016);
  const tone = s.leaves[inside || b < 0.2 ? 0 : ny > 0.5 && b > 0.42 ? 2 : 1];
  put(c, leafGlyph(b, x, y, z), tone + tier(b, warm), -(s.id * 16 + 1), t);
  SP[c] = null;
}
// Leaf glyphs from dark to bright, three to a level; the place of a 20 cm patch of leaves picks one, so patches differ.
const LEAF_GLYPHS = [",.:", ";:,", "&;:", "&%;", "&%&", "&%@", "&@%"];
function leafGlyph(b, x, y, z) {
  const P = LEAF_PERM, i = P[P[P[Math.floor(x * 5) & 255] + (Math.floor(y * 5) & 255)] + (Math.floor(z * 5) & 255)];
  return LEAF_GLYPHS[Math.min(6, Math.floor(b * 10))][i % 3];
}
// Bark glyphs follow the limb on screen: cracks and the brightest ridges run along it, rings and birch marks cross it,
// and the sides of an upright trunk round off with ( and ).
function barkGlyph(s, tex, b, odd, nx, nz) {
  if (b < 0.035) return odd ? " " : ".";
  const along = barkStroke(s.limb, false), side = nx * cam.r[0] + nz * cam.r[2];
  if (tex) return tex === "p" || s.grain === "ring" ? barkStroke(s.limb, true) : along;
  if (Math.abs(side) > 0.75 && along === "|") return side < 0 ? "(" : ")";
  return b > 0.36 ? along : ".:;"[Math.floor(b * 8)];
}
// The glyph of a stroke along limb L as it lies on screen, or across it.
function barkStroke(L, across) {
  const r = cam.r, u = cam.u, x = L[3] * r[0] + L[5] * r[2], y = L[3] * u[0] + L[4] * u[1] + L[5] * u[2];
  if (Math.abs(x) < 0.4 * Math.abs(y)) return across ? "=" : "|";
  if (Math.abs(y) < 0.4 * Math.abs(x)) return across ? "|" : "-";
  return (x * y > 0) !== across ? "/" : "\\";
}
// Colour level (0 to 7) for a brightness, warmed when lamplight dominates.
const tier = (b, warm) => (warm > 0.55 && b > 0.2 ? "w" : "") + Math.min(7, Math.floor(b * 9));
// How close water at (x, z) is to the shore, from 0 (deep, the bed 1.6 m down) to 1 (the waterline).
function shallows(x, z) {
  return Math.min(1, Math.max(0, (groundHeight(x, z) + 1.6) / 1.6));
}

// ---- The sea: a height field of summed travelling waves (amplitude, direction, wave number, speed, phase),
// ray marched per cell, with analytic normals for Fresnel reflection, moon and lamp highlights, and foam.
const WAVES = new Float64Array([0.17, 0.8, 0.6, 0.7, 2.6, 0, 0.11, -0.3, 0.95, 1.14, 3.3, 1.7, 0.07, 0.95, -0.3, 1.96, 4.4, 4.1, 0.035, 0.2, 0.98, 3.5, 5.8, 2.3]);
const SEA = 0.17 + 0.11 + 0.07 + 0.035;
const seaN = [0, 1, 0];
function seaHeight(x, z) {
  let h = 0;
  for (let i = 0; i < 24; i += 6) h += WAVES[i] * Math.sin(WAVES[i + 3] * (WAVES[i + 1] * x + WAVES[i + 2] * z) - WAVES[i + 4] * T + WAVES[i + 5]);
  return h;
}
function seaNormal(x, z) {
  let hx = 0, hz = 0;
  for (let i = 0; i < 24; i += 6) {
    const c = WAVES[i] * WAVES[i + 3] * Math.cos(WAVES[i + 3] * (WAVES[i + 1] * x + WAVES[i + 2] * z) - WAVES[i + 4] * T + WAVES[i + 5]);
    hx += c * WAVES[i + 1]; hz += c * WAVES[i + 2];
  }
  const l = Math.sqrt(hx * hx + 1 + hz * hz);
  seaN[0] = -hx / l; seaN[1] = 1 / l; seaN[2] = -hz / l;
}
// Distance along the ray to the island or the sea, whichever it meets first (onLand says which), or
// Infinity if a solid at `limit` comes first. Steps grow with distance; a crossing is refined by bisection.
let onLand = false;
// Is the point below the island or the sea? Waves never rise above SEA, so higher points skip them.
const under = (x, y, z) => y < groundHeight(x, z) || (y < SEA && y < seaHeight(x, z));
// The highest ground or wave crest within each ring around you, from the tile peaks, once per frame, and GROUND_RISE,
// the steepest upward slope (rise over run) at which a ray can still meet any of it.
const RINGS = [2, 4, 8, 14, 24, 40, 70, 120, 260], RINGTOP = new Float64Array(RINGS.length);
let GROUND_RISE = Infinity;
function groundRings() {
  RINGTOP.fill(SEA);
  for (let tk = 0; tk < PH; tk++) {
    for (let ti = 0; ti < PW; ti++) {
      const x0 = HX0 + ti * PEAK_TILE, z0 = HZ0 + tk * PEAK_TILE;
      const ex = Math.max(x0 - cam.x, 0, cam.x - x0 - PEAK_TILE), ez = Math.max(z0 - cam.z, 0, cam.z - z0 - PEAK_TILE);
      let k = 0;
      while (k < RINGS.length && RINGS[k] * RINGS[k] < ex * ex + ez * ez) k++;
      if (k < RINGS.length) RINGTOP[k] = Math.max(RINGTOP[k], PEAKS[tk * PW + ti]);
    }
  }
  GROUND_RISE = RINGTOP[0] >= cam.y ? Infinity : -Infinity;
  for (let k = 1; k < RINGS.length; k++) {
    RINGTOP[k] = Math.max(RINGTOP[k], RINGTOP[k - 1]);
    GROUND_RISE = Math.max(GROUND_RISE, (RINGTOP[k] - cam.y) / RINGS[k - 1]);
  }
}
// How far along the ray the march can start: inside each ring the ray stays above the ring's highest point
// until then. Infinity when it never comes down to any of them.
function marchStart(dy, hd) {
  let near = 0;
  for (let k = 0; k < RINGS.length; k++) {
    const far = RINGS[k] / hd;
    if (RINGTOP[k] >= cam.y + dy * (dy < 0 ? far : near)) return dy < 0 ? Math.max(near, (RINGTOP[k] - cam.y) / dy) : near;
    near = far;
  }
  return Infinity;
}
function surfaceHit(dx, dy, dz, limit) {
  const hd = Math.sqrt(dx * dx + dz * dz);
  // A level ray never reaches the sea, and one rising faster than GROUND_RISE passes over all the ground.
  if (dy > -1e-4 && dy > GROUND_RISE * hd) return Infinity;
  const end = Math.min(limit, 260, dy > 0 ? (RINGTOP[RINGS.length - 1] - cam.y) / dy : Infinity);
  for (let a = marchStart(dy, hd), i = 0; i < 56 && a < end; i++) {
    let b = Math.min(end, a + 0.25 + a * 0.08);
    if (under(cam.x + b * dx, cam.y + b * dy, cam.z + b * dz)) {
      for (let k = 0; k < 5; k++) { const m = (a + b) / 2; if (under(cam.x + m * dx, cam.y + m * dy, cam.z + m * dz)) b = m; else a = m; }
      const x = cam.x + b * dx, z = cam.z + b * dz;
      onLand = groundHeight(x, z) >= seaHeight(x, z);
      return b;
    }
    a = b;
  }
  onLand = false;
  if (dy > -1e-4) return Infinity;
  const t = -cam.y / dy; // beyond the march the sea is flat enough
  return t < limit && t >= end ? t : Infinity;
}
function waterLampSpec(x, h, z, rx, ry, rz) {
  let lampSpec = 0;
  for (const L of LIGHTS) {
    const lx = L.wx - x, ly = L.wy - h, lz = L.wz - z, d2 = lx * lx + ly * ly + lz * lz;
    if (d2 > 3600) continue;
    const d = Math.sqrt(d2), s = (rx * lx + ry * ly + rz * lz) / d;
    if (s > 0.985) lampSpec += L.i * Math.pow(s, 300) * 1.4 / (1 + d2 * 0.006);
  }
  return lampSpec;
}
// Foam on the highest crests, and a broken line where waves wash onto the beaches.
function waterFoam(x, z, h, near) {
  return Math.max(0, (h - SEA * 0.7) / (SEA * 0.3)) * 0.6 + (near > 0.82 && Math.sin(x * 1.3 + z + T * 0.9) > -0.25 ? 0.65 : 0);
}
function waterReflection(lampSpec, moonSpec) {
  if (lampSpec > moonSpec && lampSpec > 0.1) return "l";
  return moonSpec > 0.1 ? "m" : null;
}
function waterGlyph(c, t, foam, lum, fog, mat) {
  if (foam > 0.4) { put(c, "~", "k" + tier(Math.max(lum, 0.5 * fog), 0), -1, t); return; }
  const soft = Math.min(0.78, lum); // highlights stay sparkles, not solid blocks
  put(c, glyph(soft, (c ^ Math.floor(t)) & 1), mat + tier(lum, 0), -1, t);
}
function shadeWater(c, t, dx, dy, dz) {
  const x = cam.x + dx * t, z = cam.z + dz * t, h = seaHeight(x, z), near = shallows(x, z);
  seaNormal(x, z);
  const [nx, ny, nz] = seaN, dn = dx * nx + dy * ny + dz * nz, rx = dx - 2 * dn * nx, ry = dy - 2 * dn * ny, rz = dz - 2 * dn * nz;
  const fresnel = 0.04 + 0.96 * Math.pow(1 - Math.min(1, -dn), 5);
  const moonSpec = Math.pow(Math.max(0, rx * MOON[0] + ry * MOON[1] + rz * MOON[2]), 90) * 1.4;
  const lampSpec = waterLampSpec(x, h, z, rx, ry, rz), foam = waterFoam(x, z, h, near);
  const body = (0.03 + 0.12 * Math.max(0, nx * MOON[0] + ny * MOON[1] + nz * MOON[2])) * (1 + near);
  const fog = Math.exp(-t * 0.014), lum = ((body * (1 - fresnel) + 0.03 * fresnel + moonSpec + lampSpec + foam * 0.35 + beamOn(x, z) * 0.6) * fog) + 0.015 * (1 - fog);
  const mat = waterReflection(lampSpec, moonSpec) || (near > 0.2 ? "w" : "d");
  waterGlyph(c, t, foam, lum, fog, mat);
}
// How close a sky ray passes to the lighthouse beam, as a glow from 0 to 1.
function beamGlow(dx, dy, dz) {
  const ux = BEAM.dx, uy = -0.02, uz = BEAM.dz, wx = cam.x - BEAM.x, wy = cam.y - BEAM.y, wz = cam.z - BEAM.z;
  const b = dx * ux + dy * uy + dz * uz, d = dx * wx + dy * wy + dz * wz, e = ux * wx + uy * wy + uz * wz, den = 1 - b * b;
  const sc = (b * e - d) / den, tc = (e - b * d) / den;
  if (sc < 0 || tc < 2 || tc > BEAM.reach) return 0;
  const gx = wx + sc * dx - tc * ux, gy = wy + sc * dy - tc * uy, gz = wz + sc * dz - tc * uz;
  return Math.max(0, 1 - Math.sqrt(gx * gx + gy * gy + gz * gz) / (0.4 + tc * 0.012)) * (1 - tc / BEAM.reach);
}
// ---- Clouds: three moonlit layers drift with the wind ------------------------------------------------------------
// Each layer is a sheet at its base height. Fractal value noise, stretched along the wind and its domain warped by more
// noise, sets the cloud at each point: cloud fades in above a threshold with a soft ramp, so patches thin out to clear
// sky at their edges and dips in the noise leave holes. Haze hides a sheet beyond 4.5 times its height. The low sheet
// breaks into patches, the middle one into longer streaks and the high one into long thin streaks. A few cumulus
// clumps with flat bases and lumpy tops drift with the low sheet, on billboards that face you.
// Base height (m), drift (m/s), noise scale across the wind (m), stretch along the wind, the noise level where cloud
// starts, the ramp to full cloud and full cloud's density; the nearest layer comes first.
const CLOUD_LAYERS = [
  { base: 260, speed: 5, scale: 100, stretch: 1.4, edge: 0.6, ramp: 0.15, thick: 0.7 },
  { base: 480, speed: 7, scale: 170, stretch: 2, edge: 0.58, ramp: 0.16, thick: 0.6 },
  { base: 900, speed: 10, scale: 320, stretch: 2.8, edge: 0.58, ramp: 0.18, thick: 0.45 },
];
// The seed picks a layout with clouds over the opening view.
const CLOUD_SEED = 2;
// Value noise from 0 to 1 on a unit lattice; the integer hash is cheaper than `hash` in the per-texel cloud work.
function lattice(i, j) {
  const h = Math.imul(Math.imul(i, 374761393) + Math.imul(j, 668265263) ^ CLOUD_SEED, 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967296;
}
function valueNoise(x, y) {
  const i = Math.floor(x), j = Math.floor(y), fx = x - i, fy = y - j, u = fx * fx * (3 - 2 * fx), v = fy * fy * (3 - 2 * fy);
  const a = lattice(i, j), b = lattice(i + 1, j), c = lattice(i, j + 1);
  return a + (b - a) * u + (c - a + (a - b - c + lattice(i + 1, j + 1)) * u) * v;
}
// Fractal value noise about 0: each octave doubles the frequency, keeps 0.55 of the amplitude and turns, so the lattice
// does not show. Octaves after the first fade out as their lattice nears `fine` lattice units, so far cloud does not
// alias in the sky buffer. The sum stops at -1 once the octaves left cannot lift it above `floor`.
function fbm(x, y, octaves, fine, floor = -1) {
  let sum = 0, amp = 0.5, rest = 0.25 * (1 - 0.55 ** octaves) / 0.45;
  for (let o = 0, size = 1; o < octaves && (o === 0 || size > fine); o++, size /= 2, amp *= 0.55) {
    sum += amp * (o ? smooth(size / fine - 1) : 1) * (valueNoise(x, y) - 0.5);
    rest -= amp / 2;
    if (sum + rest <= floor) return -1;
    const t = 1.6 * x + 1.2 * y + 3.1;
    y = 1.6 * y - 1.2 * x + 7.4; x = t;
  }
  return sum;
}
// A few cumulus clumps drift with the low sheet: a lattice of 1 km cells downwind, a third of them filled. Each clump
// keeps 13 numbers: direction, distance, horizontal and upward billboard axes, cosine of the angular radius, length,
// haze and a noise seed.
const CLUMPS = new Float32Array(12 * 13);
let clumpCount = 0;
// Sky texels of 1°, azimuth by elevation, keep the cloud of their direction; SKY_ROW holds each row's refresh key.
const SKY_W = 360, SKY_H = 90, SKY = new Float32Array(SKY_W * SKY_H), SKY_STEP = new Int32Array(SKY_W * SKY_H).fill(-1);
const SKY_RIM = new Float32Array(SKY_W * SKY_H), SKY_RIM_STEP = new Int32Array(SKY_W * SKY_H).fill(-1);
const SKY_ROW = new Int32Array(SKY_H);
let cloudFrame = -1;
// Negative render keys differ from time steps and the initial -1, so reduced-motion frames cannot retain stale camera views.
function gatherClouds(tenths) {
  if (reduced.matches) SKY_ROW.fill(--cloudFrame);
  else for (let j = 0; j < SKY_H; j++) SKY_ROW[j] = Math.floor(tenths + j * 0.618 % 1);
  const { base, speed } = CLOUD_LAYERS[0], reach = 4.5 * base, drift = speed * T;
  const along0 = cam.x * WIND.x + cam.z * WIND.z, across0 = cam.x * WIND.z - cam.z * WIND.x;
  clumpCount = 0;
  for (let i = Math.floor((along0 - drift - reach) / 1000); i * 1000 + drift < along0 + reach; i++) {
    for (let j = Math.floor((across0 - reach) / 1000); j * 1000 < across0 + reach; j++) {
      if (hash(i + CLOUD_SEED, j) < 0.35) placeClump(i, j, base, (i + 0.2 + 0.6 * hash(j, i)) * 1000 + drift, (j + 0.2 + 0.6 * hash(i + 0.5, j)) * 1000);
    }
  }
}
function placeClump(I, J, base, along, across) {
  const x = along * WIND.x + across * WIND.z - cam.x, z = along * WIND.z - across * WIND.x - cam.z, y = base - cam.y;
  const flat = Math.sqrt(x * x + z * z), haze = 1 - smooth(flat / base - 3.5), d = Math.sqrt(flat * flat + y * y);
  if (haze <= 0 || clumpCount === 12) return;
  const length = base * (0.8 + 0.5 * hash(I * 3, J * 5));
  CLUMPS.set([x / d, y / d, z / d, d, z / flat, -x / flat, -y * x / d / flat, flat / d, -y * z / d / flat,
    d / Math.hypot(d, 0.7 * length), length, haze, 50 * hash(J, I)], 13 * clumpCount++);
}
// Cloud (0 to 1) toward a direction: each sheet where the direction meets it, then the clumps.
function cloudDensity(dx, dy, dz) {
  const level = Math.sqrt(1 - dy * dy);
  let cover = 0;
  for (let n = 0; n < CLOUD_LAYERS.length; n++) {
    const { base, speed, scale, stretch, edge, ramp, thick } = CLOUD_LAYERS[n];
    const t = (base - cam.y) / dy, haze = 1 - smooth(t * level / base - 3.5);
    if (haze <= 0) continue;
    // Where the sheet is met, carried back against the wind to the sheet's own frame; noise coordinates run downwind
    // and across the wind. `fine` spans two texels along the view, where texels are longest.
    const x = cam.x + dx * t - speed * T * WIND.x, z = cam.z + dz * t - speed * T * WIND.z, fine = 0.035 * t / dy / scale;
    const u = (x * WIND.x + z * WIND.z) / scale / stretch, v = (x * WIND.z - z * WIND.x) / scale + 40 * n;
    // The ramp widens about its middle where texels grow long, so far cloud thins out as gently as near cloud.
    const soft = ramp + 0.3 * fine, start = edge + (ramp - soft) / 2;
    const noise = 0.5 + fbm(u + 3 * valueNoise(u, v + 5.2) - 1.5, v + 3 * valueNoise(u + 1.3, v) - 1.5, 4, fine, start - 0.5);
    cover += (1 - cover) * thick * haze * smooth((noise - start) / soft);
  }
  for (let o = 0; o < 13 * clumpCount; o += 13) {
    const c = dx * CLUMPS[o] + dy * CLUMPS[o + 1] + dz * CLUMPS[o + 2];
    if (c < CLUMPS[o + 9]) continue;
    const k = CLUMPS[o + 3] / c / CLUMPS[o + 10], x = (dx * CLUMPS[o + 4] + dz * CLUMPS[o + 5]) * k;
    const y = (dx * CLUMPS[o + 6] + dy * CLUMPS[o + 7] + dz * CLUMPS[o + 8]) * k, s = CLUMPS[o + 12];
    // A dome over a flat base, in clump lengths; noise makes the top lumpy, wears the edges and thins the body unevenly.
    const dome = 1 - 4 * x * x;
    if (dome <= 0 || y < -0.03) continue;
    const noise = valueNoise(8 * x + s, s), top = 0.45 * Math.sqrt(dome) * (0.55 + 0.9 * noise);
    const body = 1 - y / top + 0.8 * fbm(4 * x + s, 4 * y, 3, 0.14 * CLUMPS[o + 3] / CLUMPS[o + 10]);
    const side = smooth((0.44 + 0.04 * noise - Math.abs(x)) / 0.12);
    cover += (1 - cover) * 0.8 * CLUMPS[o + 11] * smooth(body / 0.75) * smooth((y + 0.03) / 0.05) * side;
  }
  return cover;
}
function refreshTexel(k, j) {
  SKY_STEP[k] = SKY_ROW[j];
  const a = (k - j * SKY_W + 0.5) * 2 * Math.PI / SKY_W - Math.PI, b = (j + 0.5) * Math.PI / 2 / SKY_H, cb = Math.cos(b);
  SKY[k] = cloudDensity(cb * Math.sin(a), Math.sin(b), cb * Math.cos(a));
}
// Cache the moonward density difference at the same angular and temporal resolution as density.
function refreshRim(k, j) {
  const az = (k - j * SKY_W + 0.5) * 2 * Math.PI / SKY_W - Math.PI, el = (j + 0.5) * Math.PI / 2 / SKY_H;
  SKY_RIM[k] = moonRim(SKY[k], az, el);
  SKY_RIM_STEP[k] = SKY_ROW[j];
}
// Bilinear density read; lighting also gets the cached moon-side rim, without a second direction lookup.
let cloudRim = 0;
function skyClouds(az, el, lighting = false) {
  const u = (az / Math.PI + 3) % 2 * (SKY_W / 2) - 0.5, v = Math.min(SKY_H - 1.001, Math.max(0, el * (SKY_H * 2 / Math.PI) - 0.5));
  const i = Math.floor(u), j = Math.floor(v);
  const i0 = i < 0 ? SKY_W - 1 : i, a = j * SKY_W + i0, b = i0 + 1 < SKY_W ? a + 1 : j * SKY_W, c = a + SKY_W, d = b + SKY_W;
  if (SKY_STEP[a] !== SKY_ROW[j]) refreshTexel(a, j);
  if (SKY_STEP[b] !== SKY_ROW[j]) refreshTexel(b, j);
  if (SKY_STEP[c] !== SKY_ROW[j + 1]) refreshTexel(c, j + 1);
  if (SKY_STEP[d] !== SKY_ROW[j + 1]) refreshTexel(d, j + 1);
  const fu = u - i, fv = v - j, wa = (1 - fu) * (1 - fv), wb = fu * (1 - fv), wc = (1 - fu) * fv, wd = fu * fv;
  const cover = SKY[a] * wa + SKY[b] * wb + SKY[c] * wc + SKY[d] * wd;
  if (lighting) cloudRim = 0;
  // Below this cover, even the largest grain offset cannot draw a cloud glyph.
  if (lighting && cover >= 0.035) {
    if (SKY_RIM_STEP[a] !== SKY_ROW[j]) refreshRim(a, j);
    if (SKY_RIM_STEP[b] !== SKY_ROW[j]) refreshRim(b, j);
    if (SKY_RIM_STEP[c] !== SKY_ROW[j + 1]) refreshRim(c, j + 1);
    if (SKY_RIM_STEP[d] !== SKY_ROW[j + 1]) refreshRim(d, j + 1);
    cloudRim = SKY_RIM[a] * wa + SKY_RIM[b] * wb + SKY_RIM[c] * wc + SKY_RIM[d] * wd;
  }
  return cover;
}
// Glyphs grow denser with the cloud, in the empty sky's dim slate, so cloud and sky share text runs. The moon lights
// only the edges that face it, where the cloud thins toward the moon, and those nearest the moon most.
const CLOUD_RAMP = " .:~-=+*", CLOUD_TONES = ["f", "t2", "k2"];
const MOON_AZ = Math.atan2(MOON[0], MOON[2]), MOON_EL = Math.asin(MOON[1]);
// How much thinner the cloud is 1.5° toward the moon.
function moonRim(cover, az, el) {
  const ce = Math.cos(el), pa = ((MOON_AZ - az + 3 * Math.PI) % (2 * Math.PI) - Math.PI) * ce, pe = MOON_EL - el, l = Math.hypot(pa, pe) || 1;
  return Math.max(0, cover - skyClouds(az + 0.026 * pa / l / Math.max(ce, 0.05), el + 0.026 * pe / l));
}
function shadeCloud(c, grain, m) {
  const light = cloudRim * (5 + 10 * Math.max(0, (m - 0.9) / 0.1) ** 2);
  put(c, CLOUD_RAMP[Math.min(7, Math.floor(grain * 8))], CLOUD_TONES[light < 0.3 ? 0 : light < 0.8 ? 1 : 2], 0, Infinity);
}
// Low hills on the far shore, in radians above the horizon: a smooth ridge, at most 0.05, over the northern and
// eastern sea, with gaps of open sea and both ends sinking into it.
function ridge(az) {
  const w = smooth((az + 0.6) / 0.7) * smooth((2.9 - az) / 0.7);
  return w * Math.max(0, 0.02 + 0.016 * Math.sin(2.3 * az - 0.5) + 0.012 * Math.sin(5.1 * az + 2) + 0.01 * Math.sin(9.7 * az + 1) + 0.006 * Math.sin(17 * az + 3));
}
// The hills hide the stars; cloud hides the stars, and the moon once it is thick; the lighthouse beam passes in front.
function shadeSky(c, dx, dy, dz) {
  const m = dx * MOON[0] + dy * MOON[1] + dz * MOON[2], el = Math.asin(dy), az = Math.atan2(dx, dz), glow = beamGlow(dx, dy, dz);
  const r = hash(Math.floor(az * 150), Math.floor(el * 150)) * 2.5;
  const cover = dy > 0.02 ? skyClouds(az, el, true) : 0, hill = el >= 0 && el < 0.06 && el < ridge(az);
  const grain = cover + 0.072 * r - 0.09; // the star hash breaks bands of one glyph into grain
  if (m > 0.9988 && cover < 0.6) put(c, m > 0.99935 && cover < 0.3 ? "@" : "%", cover < 0.3 ? "k" : "k4", 0, Infinity);
  else if (el > 0.04 && !hill && r < 0.03 && cover < 0.4) put(c, r < 0.006 ? "*" : ".", cover < 0.15 ? "k" : "k1", 0, Infinity);
  else if (glow > 0.15) put(c, glyph(glow * 0.8, 0), "l" + Math.min(7, 2 + Math.floor(glow * 6)), 0, Infinity);
  else if (hill) put(c, "#", "v", 0, Infinity);
  else if (grain >= 0.125) shadeCloud(c, grain, m);
  else put(c, " ", "f", 0, Infinity);
}
function put(c, ch, cls, id, depth) { G[c] = ch; C[c] = cls; ID[c] = id; D[c] = depth; }

// Is neighbour n (inside the grid) another surface at least `min` away?
const beyond = (n, inside, id, min) => inside && ID[n] !== id && D[n] >= min;
const slope = (l, r, u, w) => ((l || r) && (u || w) ? ((u && r) || (w && l) ? "\\" : "/") : l || r ? "|" : u ? "-" : w ? "_" : null);
// Outline glyph where a solid or face meets something farther away, else null.
function edge(c, i, j) {
  const id = ID[c], d = D[c];
  if (id <= 0 || d >= 70) return null;
  // Neighbours left and up must be farther, right and down at least as far, so each seam draws once.
  return slope(beyond(c - 1, i > 0, id, d * 1.03), beyond(c + 1, i < cols - 1, id, d * 0.97),
    beyond(c - cols, j > 0, id, d * 1.03), beyond(c + cols, j < rows - 1, id, d * 0.97));
}
// Silhouette glyph of the object you point at: its cells next to any cell that is not part of it.
function outline(c, i, j) {
  if (!target || SP[c] !== target) return null;
  const off = (n, inside) => !inside || SP[n] !== target;
  return slope(off(c - 1, i > 0), off(c + 1, i < cols - 1), off(c - cols, j > 0), off(c + cols, j < rows - 1));
}
// Keep unchanged rows. Desktop text runs keep their full-row origins; touch glyphs
// have independent positions, so only their changed runs and overhang need clearing.
let DG, DC, dpr = 1;
const BACKGROUND = "#060a14";
const snap = (v) => Math.round(v * dpr) / dpr;
// Puts what cell c shows this frame (the aim mark, the label leader, an outline or edge, else its glyph) in DG and
// DC; true when that changed. The scene leaves the mini map's cells blank.
function update(c, i, j, mid, onMap) {
  const aim = c === mid, hud = onMap && MAPCELLS.has(c);
  const mark = hud ? " " : aim ? "+" : (LINE.size && LINE.get(c)) || outline(c, i, j);
  const cls = hud ? "" : aim ? (target ? "h" : "k") : mark ? "h" : C[c], ch = mark || edge(c, i, j) || G[c];
  if (ch === DG[c] && cls === DC[c]) return false;
  DG[c] = ch; DC[c] = cls;
  return true;
}
// Draws the intro in full, then updates each whole row before painting and draws the mini map and sign above it.
function draw(mid) {
  if (introProgress < 1) {
    ctx.fillStyle = BACKGROUND;
    ctx.fillRect(0, 0, viewW, viewH);
    const tick = Math.floor(introProgress * 24);
    for (let j = 0; j < rows; j++) drawRow(mid, j, tick);
    ctx.fillStyle = "#000";
    ctx.globalAlpha = 1 - introProgress * introProgress;
    ctx.fillRect(0, 0, viewW, viewH);
    ctx.globalAlpha = 1;
    DG.fill(undefined);
    return;
  }
  if (DG[0] === undefined) {
    ctx.fillStyle = BACKGROUND;
    ctx.fillRect(0, 0, viewW, viewH);
  }
  forgetSign();
  const touch = touchFirst.matches;
  for (let j = 0; j < rows; j++) {
    const onMap = mapBox && j >= mapBox.oj && j < mapBox.oj + mapBox.h;
    let first = -1, last = -1;
    for (let i = 0; i < cols; i++) {
      if (!update(j * cols + i, i, j, mid, onMap)) continue;
      // Touch redraws each run of changed cells; runs fewer than five cells apart share one redraw.
      if (touch && first >= 0 && i - last > 4) { redraw(j, Math.max(0, first - 1), last + 1); first = -1; }
      if (first < 0) first = i;
      last = i;
    }
    if (first < 0) continue;
    if (touch) redraw(j, Math.max(0, first - 1), Math.min(cols - 1, last + 1));
    else redraw(j, 0, cols - 1);
  }
  drawMap();
  drawSign();
}
// The sign is drawn over the scene every frame, so the cells it covered draw again once it moves or closes.
let signDrawn = null;
function forgetSign() {
  const b = signDrawn, same = b && signBox && b.i === signBox.i && b.j === signBox.j && b.w === signBox.w && b.h === signBox.h;
  if (b && !same) {
    for (let j = Math.max(0, b.j); j < Math.min(rows, b.j + b.h); j++) DG.fill(undefined, j * cols + Math.max(0, b.i), j * cols + Math.min(cols, b.i + b.w));
  }
  signDrawn = signBox && { ...signBox };
}
function introDistance(i, j) {
  return i / cols * 0.75 + j / rows * 0.25 - (introProgress * 1.35 - 0.2);
}
function drawRow(mid, j, tick) {
  let run = "", cur = C[j * cols], from = 0;
  const tileRow = ((j + tick) & 7) << 3;
  for (let i = 0; i < cols; i++) {
    const c = j * cols + i, aim = c === mid;
    const distance = introDistance(i, j);
    const noise = distance > 0;
    const mark = noise ? null : aim ? "+" : LINE.get(c) || outline(c, i, j);
    const cls = noise ? distance < 0.08 ? "h" : "f" : aim ? (target ? "h" : "k") : mark ? "h" : C[c];
    const ch = noise ? INTRO_NOISE[tileRow + ((i + tick) & 7)] : mark || edge(c, i, j) || G[c];
    // The intro reuses desktop colour runs; touch draws only single glyphs without building runs.
    if (touchFirst.matches) { paint(ch, cls, i, j); continue; }
    if (cls !== cur) { paint(run, cur, from, j); run = ""; cur = cls; from = i; }
    run += ch;
  }
  paint(run, cur, from, j);
}
function redraw(j, i0, i1) {
  const x0 = snap(padX + i0 * cellW), x1 = snap(padX + (i1 + 1) * cellW), y0 = snap(padY + j * cellH), y1 = snap(padY + (j + 1) * cellH);
  ctx.save();
  ctx.beginPath(); ctx.rect(x0, y0, x1 - x0, y1 - y0); ctx.clip();
  ctx.fillStyle = BACKGROUND; ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  const a = Math.max(0, i0 - 1), e = Math.min(cols - 1, i1 + 1);
  let run = "", cur = DC[j * cols + a], from = a;
  for (let i = a, c = j * cols + a; i <= e; i++, c++) {
    if (DC[c] !== cur) { paint(run, cur, from, j); run = ""; cur = DC[c]; from = i; }
    run += DG[c];
  }
  paint(run, cur, from, j);
  ctx.restore();
}
// The scene leaves the map's cells blank, so its backing (the background colour) and glyphs are drawn every frame.
function drawMap() {
  const b = mapBox;
  if (!b) return;
  const x0 = snap(padX + b.oi * cellW), x1 = snap(padX + (b.oi + b.w) * cellW), y0 = snap(padY + b.oj * cellH), y1 = snap(padY + (b.oj + b.h) * cellH);
  ctx.save();
  ctx.beginPath(); ctx.rect(x0, y0, x1 - x0, y1 - y0); ctx.clip();
  ctx.fillStyle = BACKGROUND; ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
  for (let j = b.oj; j < b.oj + b.h; j++) {
    let run = "", cur = "", from = b.oi;
    for (let i = b.oi; i < b.oi + b.w; i++) {
      const [ch, cls] = MAPCELLS.get(j * cols + i);
      if (cls !== cur) { paint(run, cur, from, j); run = ""; cur = cls; from = i; }
      run += ch;
    }
    paint(run, cur, from, j);
  }
  ctx.restore();
}
function drawSign() {
  if (!signBox) return;
  const { i, j, w, h } = signBox;
  ctx.fillStyle = "#060a14";
  ctx.fillRect(padX + i * cellW, padY + j * cellH, w * cellW, h * cellH);
  paint("+" + "-".repeat(w - 2) + "+", "t", i, j);
  const focused = signLinks.find(({ a }) => a.href === document.activeElement?.href);
  for (let n = 1; n < h - 1; n++) {
    paint("|", "t", i, j + n);
    paint("|", "t", i + w - 1, j + n);
  }
  signRows.forEach(([text, cls], n) => {
    const active = !touchFirst.matches && focused && n >= focused.start && n < focused.start + focused.height;
    if (active && signInset === 2) paint(">", "l", i + 1, j + n + 1);
    paint(text, active ? "l" : cls, i + signInset, j + n + 1);
  });
  if (touchFirst.matches) signLinks.forEach((link) => {
    paint(link.text, focused === link ? "l" : "h", i + link.left, j + 1 + link.row);
  });
  paint("+" + "-".repeat(w - 2) + "+", "t", i, j + h - 1);
}
// WebKit keeps every distinct string fillText draws: on iOS Safari runs of glyphs grow the tab by
// about 10 MB a second until iOS kills it. Touch devices draw glyph by glyph, a set of strings that stays small.
function paint(run, cls, i, j) {
  if (!run.trim()) return;
  ctx.fillStyle = COLORS[cls];
  if (!touchFirst.matches) ctx.fillText(run, padX + i * cellW, padY + j * cellH);
  else for (let k = 0; k < run.length; k++) if (run[k] !== " ") ctx.fillText(run[k], padX + (i + k) * cellW, padY + j * cellH);
}

function nearby() {
  if (interior) return null;
  let best = null, bd = 2.2;
  for (const [id, a] of Object.entries(anchors)) {
    const d = Math.hypot(a.x - me.x, a.z - me.z);
    if (d < bd && Math.abs(a.y + (a.ship ? bob : 0) - me.eye) < 5) { bd = d; best = id; }
  }
  return best;
}

// Cards are built from DOM nodes and text, never parsed from strings.
function node(tag, content, cls) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  n.append(...(Array.isArray(content) ? content : [content]));
  return n;
}

let shown;
function show(id) {
  if (id && !spots[id]) return;
  const key = id || (moved ? "" : "welcome");
  if (key === shown) return;
  shown = key;
  target = id;
  signWidth = 0;
  if (!id) {
    if (moved) { card.replaceChildren(); return; }
    card.replaceChildren(
      node("h3", document.querySelector(".top h1").textContent),
      node("p", document.querySelector(".tagline").textContent),
      document.querySelector(".top nav").cloneNode(true));
    return;
  }
  const s = spots[id], doc = s.doc, label = doc ? "Read the docs ->" : id === "docsboard" ? "Docs index" : "Open";
  const link = node("a", label);
  link.setAttribute("aria-label", `${label}: ${s.title}`);
  link.target = "_blank";
  link.rel = "noopener";
  link.href = s.href;
  card.replaceChildren(node("h3", s.title), s.body.cloneNode(true), link);
}

// ---- Input -------------------------------------------------------------------------------
// Ray workers take no input.
let padId = null, lookId = null, lastX = 0, lastY = 0;
if (PAGE) {
  const KEYS = { KeyW: "f", ArrowUp: "f", KeyS: "b", ArrowDown: "b", KeyA: "l", KeyD: "r", ArrowLeft: "tl", ArrowRight: "tr",
    KeyR: "u", KeyF: "d" };
  const open = () => { if (target) window.open(spots[target].href, "_blank", "noopener"); };
  stage.addEventListener("keydown", (e) => {
    if (!exploring || menu.open || settings.open) return;
    if (e.key === "Escape") {
      e.preventDefault();
      if (e.repeat) return;
      if (document.pointerLockElement) document.exitPointerLock();
      else if (mapMode) { setMap(0); dirty = true; }
      else openMenu();
      return;
    }
    if (e.target.closest("a, button, input, select")) return;
    if (mapKey(e)) { e.preventDefault(); dirty = true; return; }
    if (e.key === "Enter" && target && !e.target.closest("a, button")) { e.preventDefault(); open(); return; }
    const k = KEYS[e.code];
    if (!k || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    pressKey(k, e.timeStamp);
  });
  stage.addEventListener("keyup", (e) => { liftKey(KEYS[e.code], e.timeStamp); releaseDoorInput(); });
  stage.addEventListener("blur", () => { keys.clear(); forgetTaps(); releaseDoorInput(); });
  const look = (dx, dy, k) => {
    me.yaw += dx * k;
    me.pitch = Math.max(-1.2, Math.min(1.2, me.pitch - dy * k));
    moved = true; jumped = null; stopWalk();
    dirty = true;
  };
  // The grid cell under a screen point, or -1 off the grid.
  const cellAt = (x, y) => {
    const r = canvas.getBoundingClientRect();
    const i = Math.floor((x - r.left - padX) / cellW), j = Math.floor((y - r.top - padY) / cellH);
    return i < 0 || j < 0 || i >= cols || j >= rows ? -1 : j * cols + i;
  };
  // A free pointer aims at the object under it, so that object's sign card shows.
  const hoverAim = (x, y) => {
    if (signHit(x, y)) return; // A pointer on a sign link keeps that sign, not the object behind it.
    const cell = mapMode ? -1 : cellAt(x, y);
    if (cell !== hover) { hover = cell; dirty = true; }
  };
  // Grid links open on desktop and touch without starting mouse look.
  canvas.addEventListener("click", (e) => {
    if (hook?.on) { stage.focus({ preventScroll: true }); return; }
    const link = signHit(e.clientX, e.clientY);
    if (link) { link.click(); return; }
    const cell = mapMode ? -1 : cellAt(e.clientX, e.clientY), id = cell >= 0 ? SP[cell] : null;
    // A click on the aimed doc object opens its doc; the first click or tap aims at it.
    if (id && spots[id]?.doc && hover === cell) { window.open(spots[id].href, "_blank", "noopener"); return; }
    hoverAim(e.clientX, e.clientY);
    if (!mapMode && !touchFirst.matches && stage.requestPointerLock) stage.requestPointerLock();
    stage.focus({ preventScroll: true });
  });
  canvas.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hoverAim(-1, -1); });
  document.getElementById("page").addEventListener("focusin", (e) => {
    const id = e.target.closest("[data-spot]")?.dataset.spot;
    if (id && anchors[id]) {
      setMap(0); stopWalk(); walkTo = null;
      moved = true; face(id); dirty = true;
    }
  });
  card.addEventListener("focusin", () => {
    setMap(0); stopWalk(); walkTo = null;
    if (target) jumped = target;
    dirty = true;
  });
  document.addEventListener("mousemove", (e) => {
    if (!exploring || menu.open || settings.open) return;
    if (document.pointerLockElement === stage) look(e.movementX, e.movementY, 0.0022);
    else if (!hook?.on || e.target === canvas) { hoverAim(e.clientX, e.clientY); hoverMap(e.clientX, e.clientY); }
  });
  const steer = (e) => {
    const r = pad.getBoundingClientRect(), half = r.width / 2;
    let x = (e.clientX - r.left - half) / half, y = (e.clientY - r.top - half) / half;
    const l = Math.hypot(x, y);
    if (l > 1) { x /= l; y /= l; }
    stick.x = x; stick.y = -y;
    releaseDoorInput();
    knob.style.transform = `translate(${x * half * 0.6}px, ${y * half * 0.6}px)`;
  };
  // Link and button presses do not dismiss the intro or start a touch drag.
  stage.addEventListener("pointerdown", (e) => {
    if (e.target.closest("a, button") || signHit(e.clientX, e.clientY)) return;
    moved = true; dirty = true;
    if (tapMap(e.clientX, e.clientY)) return;
    if (e.pointerType === "mouse" && !hook?.on) return;
    if (pad.contains(e.target)) {
      padId = e.pointerId; steer(e);
    } else { lookId = e.pointerId; lastX = e.clientX; lastY = e.clientY; }
    stage.setPointerCapture(e.pointerId);
    e.preventDefault();
  });
  stage.addEventListener("pointermove", (e) => {
    if (e.pointerId === padId) steer(e);
    else if (e.pointerId === lookId) { look(e.clientX - lastX, e.clientY - lastY, 0.006); lastX = e.clientX; lastY = e.clientY; }
  });
  const release = (e) => {
    if (e.pointerId === padId) { padId = null; stick.x = stick.y = 0; knob.style.transform = ""; }
    if (e.pointerId === lookId) lookId = null;
    releaseDoorInput();
  };
  stage.addEventListener("pointerup", release);
  stage.addEventListener("pointercancel", release);
}


function step(dt) {
  releaseDoorInput();
  const turn = heldShare("tr", dt) - heldShare("tl", dt);
  const tilt = heldShare("u", dt) - heldShare("d", dt);
  const fwd = heldShare("f", dt) - heldShare("b", dt) + stick.y;
  const side = heldShare("r", dt) - heldShare("l", dt) + stick.x;
  if (dt) forgetTaps();
  if (!turn && !tilt && !fwd && !side) return walkPath.length ? autoStep(dt) : false;
  moved = true; jumped = null; stopWalk();
  me.yaw += turn * 1.9 * dt;
  me.pitch = Math.max(-1.2, Math.min(1.2, me.pitch + tilt * 1.2 * dt));
  const c = Math.cos(me.yaw), s = Math.sin(me.yaw), v = 3.4 * dt;
  movePlayer(me.x + (s * fwd + c * side) * v, me.z);
  movePlayer(me.x, me.z + (c * fwd - s * side) * v);
  return true;
}

// ---- Sound -------------------------------------------------------------------------------
// Positional ambient loops start only after Explore. Positions update at most 20 times a second.
const soundButton = PAGE && document.getElementById("sound");
let audio = null, soundOn = false, soundAt = 0, soundPref = null, SHORE = null, TREE_TOPS = null;
if (PAGE) try { soundPref = localStorage.getItem("harbor-sound"); } catch { storageFailed(); }
// Name, loop length in seconds, level, and the distance in metres where fading starts. Each file repeats the last
// and first 0.25 s of its loop around it, so decoder padding cannot put a gap in the loop.
const LOOPS = [["sea", 16, 0.8, 3], ["fountain", 8, 0.7, 2], ["wind", 12, 0.5, 3], ["creak", 16, 0.6, 3],
  ["fire", 8, 0.9, 1.5], ["gulls", 20, 0.35, 12]];
const HEARTH = HOUSE.lights.slice(5, 8); // the fireplace light
// Sea emitters: the island's waterline on a 2 m grid, and both sides of the moored hull.
function shorePoints() {
  const P = [], h = groundHeight;
  for (let z = HZ0 + 2; z < HZ0 + 108; z += 2) for (let x = HX0 + 2; x < HX0 + 128; x += 2) {
    if (h(x, z) >= 0 && Math.min(h(x - 2, z), h(x + 2, z), h(x, z - 2), h(x, z + 2)) < 0) P.push(x, 0, z);
  }
  for (let z = -14; z <= 13; z += 3) P.push(SX - 3.3, 0, z, SX + 3.3, 0, z);
  return P;
}
// The nearest point of a flat x, y, z list on the ground plan.
function nearest(P, x, z) {
  let best = 0, bd = Infinity;
  for (let k = 0; k < P.length; k += 3) {
    const d = (P[k] - x) ** 2 + (P[k + 2] - z) ** 2;
    if (d < bd) { bd = d; best = k; }
  }
  return P.slice(best, best + 3);
}
function startSound() {
  try {
    const ctx = new AudioContext({ latencyHint: "playback", sampleRate: 32000 });
    SHORE = shorePoints();
    TREE_TOPS = TREES.flatMap((t) => [t.x, t.y0 + 0.7 * t.height, t.z]);
    audio = { ctx, nodes: LOOPS.map(([name, loop, level, refDistance]) => {
      const gain = new GainNode(ctx, { gain: 0 });
      const panner = new PannerNode(ctx, { panningModel: "HRTF", distanceModel: "inverse", refDistance });
      gain.connect(panner).connect(ctx.destination);
      // AAC plays in every major browser; Chromium builds without AAC take the Opus copy. A loop that fails stays silent.
      const load = (type) => fetch(`audio/${name}.${type}`).then((r) => r.arrayBuffer()).then((b) => ctx.decodeAudioData(b));
      load("m4a").catch(() => load("webm")).then((buffer) => {
        const source = new AudioBufferSourceNode(ctx, { buffer, loop: true, loopStart: 0.25, loopEnd: 0.25 + loop });
        source.connect(gain);
        source.start(0, 0.25 + Math.random() * loop);
      }).catch(() => {});
      return { gain, panner, level };
    }) };
  } catch {
    soundButton.hidden = true; // no Web Audio
  }
}
function setSound(on) {
  soundOn = on;
  soundButton.setAttribute("aria-pressed", on);
  if (on && exploring && !audio) startSound();
  if (PAGE) document.getElementById("sound-choice").checked = on;
  // A muted, hidden, or paused scene suspends the context.
  if (audio) (on && exploring && !menu.open && !settings.open && !document.hidden ? audio.ctx.resume() : audio.ctx.suspend()).catch(() => {});
}
function savePreferences() {
  try {
    localStorage.setItem("harbor-settings", JSON.stringify(preferences));
    localStorage.setItem("harbor-sound", soundOn ? "on" : "off");
    document.getElementById("save-status").textContent = "";
  } catch { storageFailed(); }
}
function applyPreferences() {
  reduced.matches = preferences.motion === "reduce" || (preferences.motion === "system" && systemMotion.matches);
  scale = 1;
  shadows = preferences.graphics === "high" || (preferences.graphics === "auto" && !touchFirst.matches);
  slow = fast = 0;
  layoutDirty = dirty = true;
}
function releaseInput() {
  keys.clear();
  forgetTaps();
  stick.x = stick.y = 0;
  for (const id of [padId, lookId]) if (id !== null && stage.hasPointerCapture(id)) stage.releasePointerCapture(id);
  padId = lookId = null;
  knob.style.transform = "";
  stopWalk();
  releaseDoorInput();
}
function openMenu() {
  cancelAnimationFrame(frameRequest);
  releaseInput();
  if (exploring) { render(); dirty = layoutDirty; }
  if (document.pointerLockElement) document.exitPointerLock();
  stage.classList.add("menu-active");
  if (hook.on) stage.dispatchEvent(new Event("harbor:menu"));
  else menu.showModal();
  setSound(soundOn);
}
if (PAGE) {
  soundButton.addEventListener("click", () => {
    setSound(!soundOn);
    savePreferences();
  });
  document.addEventListener("visibilitychange", () => audio && setSound(soundOn));
  document.getElementById("menu-open").addEventListener("click", openMenu);
  menu.addEventListener("cancel", (e) => e.preventDefault());
  menu.addEventListener("close", () => {
    if (!hook.on && !menu.open && stage.classList.contains("menu-active") && document.documentElement.classList.contains("js")) openMenu();
  });
  document.getElementById("settings-open").addEventListener("click", () => {
    releaseInput();
    settings.showModal();
  });
  settings.addEventListener("close", () => document.getElementById("settings-open").focus());
  for (const key of ["graphics", "motion"]) {
    const control = document.getElementById(key);
    control.value = preferences[key];
    control.addEventListener("change", () => {
      preferences[key] = control.value;
      applyPreferences();
      savePreferences();
    });
  }
  document.getElementById("sound-choice").addEventListener("change", (e) => {
    setSound(e.target.checked);
    savePreferences();
  });
  document.getElementById("settings-reset").addEventListener("click", () => {
    preferences.graphics = document.getElementById("graphics").value = "auto";
    preferences.motion = document.getElementById("motion").value = "system";
    setSound(true);
    applyPreferences();
    savePreferences();
  });
  document.getElementById("explore").addEventListener("click", () => {
    menu.close();
    stage.classList.remove("menu-active");
    releaseInput();
    if (!exploring) {
      exploring = true;
      introProgress = reduced.matches ? 1 : 0;
      stage.classList.toggle("loading", introProgress < 1);
      for (const event of ["keydown", "pointerdown", "touchstart", "click", "wheel"]) addEventListener(event, finishIntro, { capture: true, passive: true });
      startWorkers();
    }
    last = performance.now();
    frameRequest = requestAnimationFrame(frame);
    setSound(soundOn);
    stage.focus({ preventScroll: true });
  });
}
function jumpTo(id) {
  if (interior) crossInto(null, {});
  const stand = standAt(id);
  if (!stand) return;
  stopWalk(); walkTo = null; moved = dirty = true;
  [me.x, me.z] = stand;
  me.eye = floorAt(...stand) + 1.6;
  face(id);
  releaseDoorInput();
}
const hook = PAGE && (window.harbor = {
  on: window.harbor?.on === true,
  get places() {
    return ORDER.map((id) => ({ id, title: spots[id].title, href: spots[id].href, x: anchors[id].x, z: anchors[id].z }));
  },
  get view() {
    const marks = interior || !cam.f ? [] : ORDER.flatMap((id) => {
      const at = project(anchors[id], (n) => n);
      return at ? [{ id, x: padX + at[0] * cellW, y: padY + at[1] * cellH,
        distance: Math.hypot(anchors[id].x - me.x, anchors[id].z - me.z) }] : [];
    });
    return { target: target || null, marks };
  },
  get player() {
    const pending = !walkPath.length && pendingWalk;
    const path = pending ? pending.points.slice(1) : walkPath;
    return { x: me.x, z: me.z, yaw: me.yaw, to: walkPath.length ? walkTo : pending ? pending.id : null,
      path: path.map(([x, z]) => [x, z]),
      room: !interior ? null : interior === HOUSE ? "house" : interior === CABIN ? "cabin" : "gundeck" };
  },
  walk(id) { if (interior) jumpTo(id); else go(id); },
  jump: jumpTo,
  stop() { stopWalk(); walkTo = null; dirty = true; },
  nearest() {
    const away = ({ x, z }) => Math.hypot(x - me.x, z - me.z);
    return interior ? null : ORDER.reduce((best, id) => (away(anchors[id]) < away(anchors[best]) ? id : best));
  },
});

// Web Audio's z axis points the other way from the scene's.
function place(node, [x, y, z], t) {
  node.positionX.setTargetAtTime(x, t, 0.1);
  node.positionY.setTargetAtTime(y, t, 0.1);
  node.positionZ.setTargetAtTime(-z, t, 0.1);
}
function soundTick(now) {
  if (!soundOn || !audio || now - soundAt < 50) return;
  soundAt = now;
  const { ctx, nodes } = audio, t = ctx.currentTime;
  // The house and cabin are drawn around their own origin: place them at their outside door; the cabin faces the other way.
  const [ox, oz] = interior?.exit || [0, 0], s = interior === CABIN ? -1 : 1;
  const x = ox + s * me.x, z = oz + s * me.z, y = me.eye ?? 1.6, yaw = me.yaw + (s < 0 ? Math.PI : 0);
  ctx.listener.setPosition(x, y, -z);
  ctx.listener.setOrientation(Math.sin(yaw), 0, -Math.cos(yaw), 0, 1, 0);
  const room = interior === HOUSE ? HEARTH : interior === CABIN ? CABIN.lights : interior && nearest(GUN_DECK_LAMPS, x, z);
  const walls = interior === HOUSE ? 0.15 : interior ? 0.4 : 1, a = now / 9000;
  const at = [nearest(SHORE, x, z), [POOL.x, POOL.y, POOL.z], nearest(TREE_TOPS, x, z),
    [SX, DECK, Math.max(-12, Math.min(11, z))], room ? [ox + s * room[0], room[1], oz + s * room[2]] : [x, y, z],
    [25 * Math.cos(a), 18, -35 + 12 * Math.sin(a)]];
  // Rooms muffle the outdoor loops; the ship's rooms keep its creaking, and only rooms play the fire.
  const levels = [walls, walls, walls, interior && interior !== HOUSE ? 1 : walls, room ? 1 : 0, walls];
  nodes.forEach(({ gain, panner, level }, i) => {
    gain.gain.setTargetAtTime(level * levels[i], t, 0.3);
    place(panner, at[i], t);
  });
}

// ---- Loop --------------------------------------------------------------------------------
let last = performance.now(), dirty = true, visible = true, slow = 0, fast = 0, layoutDirty = false, resizeTimer;
let refreshMs = Infinity, paintedLastFrame = false, probeMs = 0;
const resize = PAGE && new ResizeObserver(() => {
  if (stage.clientWidth === viewW && stage.clientHeight === viewH) return;
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    layoutDirty = dirty = true;
    if (!exploring || menu.open) { measure(); render(); layoutDirty = false; }
  }, 120);
});
if (PAGE) {
  new IntersectionObserver(([e]) => { visible = e.isIntersecting; }).observe(stage);
  systemMotion.addEventListener("change", () => {
    reduced.matches = preferences.motion === "reduce" || (preferences.motion === "system" && systemMotion.matches);
    dirty = true;
  });
}
// Auto adapts weak phones; explicit quality choices keep their selected detail.
// Leave time for canvas painting within a 60 Hz display period.
const COARSEST = 1.5;
function adaptResolution(ms, late) {
  if (!touchFirst.matches || preferences.graphics !== "auto") return;
  slow = ms > 10 || late ? slow + 1 : 0;
  fast = ms < 6 && !late ? fast + 1 : 0;
  if (slow > 20 && (shadows || scale < COARSEST)) {
    if (shadows) shadows = false;
    else { scale = Math.min(COARSEST, scale * 1.15); layoutDirty = dirty = true; }
    slow = 0;
  } else if (fast > 90 && scale > 1) {
    scale = Math.max(1, scale / 1.1); layoutDirty = dirty = true; fast = 0;
  }
}
function roomFrameLate(frameMs) {
  if (frameMs > 0) refreshMs = paintedLastFrame ? Math.min(frameMs, refreshMs * 1.001) : frameMs;
  const late = (paintedLastFrame ? frameMs : probeMs) > refreshMs * 1.5;
  probeMs = Math.min(0, probeMs);
  paintedLastFrame = false;
  return late && touchFirst.matches; // only a phone adapts, so only a phone counts missed frames
}
function advanceIntro(now, still) {
  if (introProgress === 1) return;
  if (introStart === null) introStart = now;
  introProgress = Math.min(1, (now - introStart) / 1200);
  if (still || introProgress === 1) finishIntro();
}
// The outside moves while you see it, from a room through its windows too.
function moveOutside() {
  if (interior && !OUTSIDE.on) return;
  setGangway();
  moveLights();
  floatBoats();
  swayTrees();
  billow();
}
// Paints the ray workers' newest finished frame, while it is still the moment it was cast for; an older finished one
// is dropped. True while the frames in hand hold a new frame back: two in hand, or a new layout waiting for them all.
function paintWorkerFrame() {
  let done = 0;
  while (frames[done]?.phase === DONE) done++;
  if (done) {
    const t0 = performance.now(), dropped = frames.splice(0, done), f = dropped.pop();
    for (const g of dropped) for (const [, bmp] of g.bitmaps) bmp.close();
    paintCast(f);
    adaptResolution(f.ms + performance.now() - t0, f.late);
    paintedLastFrame = true;
  }
  return frames.length > 1 || (layoutDirty && frames.length > 0);
}
function frame(now) {
  if (menu.open || settings.open) return;
  // Time waits while frames in hand hold the next one back.
  if (!paintWorkerFrame()) nextFrame(now);
  frameRequest = requestAnimationFrame(frame);
}
function nextFrame(now) {
  const frameMs = now - last;
  const dt = Math.min(0.1, frameMs / 1000);
  const probing = probeMs > 0;
  const late = roomFrameLate(frameMs);
  last = now;
  const still = reduced.matches;
  advanceIntro(now, still);
  if (!still) T += dt;
  // Keep the heavy moored ship independent of the steep wave slopes that tilt the small boats.
  if (still) { bob = 0; roll = 0; } else { roll = WIND.force * (0.02 * Math.sin(T * 0.55) + 0.01 * Math.sin(T * 0.8 + 1.3)); bob = WIND.force * (0.03 * Math.sin(T * 0.55 + 0.8) + 0.015 * Math.sin(T * 0.8 + 2)); }
  rc = Math.cos(roll); rs = Math.sin(roll);
  const walked = step(dt);
  soundTick(now);
  // Ship rooms animate with the hull; the house and reduced-motion views repaint only on input.
  if (visible && cols && (walked || dirty || (!still && interior !== HOUSE))) {
    if (probeMs < 0 || (late && slow % 20 === 0 && !probing)) {
      probeMs = frameMs;
      dirty = true;
      return;
    }
    const measured = layoutDirty;
    if (measured) { measure(); layoutDirty = false; }
    dirty = false;
    moveOutside();
    me.eye = floorAt(me.x, me.z) + 1.6;
    castFrame(late, measured);
  }
}
// Casts this frame on the ray workers, or on the page without them, during the intro or after a new layout.
function castFrame(late, measured) {
  const t0 = performance.now();
  if (!measured && castOnWorkers(t0, late)) return;
  render();
  adaptResolution(performance.now() - t0, late);
  paintedLastFrame = true;
}

// ---- Ray workers --------------------------------------------------------------------------
// Worker copies of this file cast and draw the rows on the other cores; the page keeps input, the projected details,
// signs and the map. For each frame the page posts its moment (time, ship motion, camera, room, shadows, layout) to
// every worker, then hands out bands of rows one at a time as workers come free, oldest frame first, so fast and slow
// cores share the work. A cast band comes back packed: depth, surface id, glyph, colour and spot of each cell. Once a
// frame's bands are all back, and the frames before it are composed, the page composes it at its own moment (crests,
// details, edges, aim, labels), packs what each cell shows, and hands the bands out again to be drawn into bitmaps,
// which it paints on the next animation frame. Two frames are in hand, one drawing while the next casts. With fewer
// than two workers, or once one fails, the page casts alone; when a worker cannot draw text exactly as the page
// does, the page draws. Phones cast alone: in iOS Safari the workers ran at 22 to 26 fps where the page alone holds 60.
let workerCount = PAGE && typeof Worker !== "undefined" && !touchFirst.matches && navigator.hardwareConcurrency > 2 ? Math.min(8, navigator.hardwareConcurrency - 1) : 0;
const rayWorkers = [];
// Frames in hand, oldest first: moment, phase, bands ([j0, j1]), next band, bands out, workers, cast and draw buffers,
// bitmaps, page ms, lateness and middle cell.
const CAST = 0, DRAW = 1, DONE = 2;
const frames = [];
let castId = 0, workersDraw = true;
const CLASS_LIST = Object.keys(COLORS), CLASS_INDEX = new Map(CLASS_LIST.map((k, n) => [k, n]));
const SPOT_LIST = [null, ...Object.keys(spots)], SPOT_INDEX = new Map(SPOT_LIST.map((k, n) => [k, n]));
const GLYPHS = [];
function startWorkers() {
  for (let k = 0; k < workerCount; k++) {
    const w = new Worker("harbor.js", { type: "module", name: JSON.stringify(Object.keys(spots)) });
    w.busy = 0;
    w.onmessage = ({ data }) => {
      if (data.ready) { w.ready = true; workersDraw &&= data.draws; return; }
      w.busy--;
      if ("bmp" in data) drawn(data);
      else banded(data);
      handOut(w);
    };
    w.onerror = (e) => { e.preventDefault(); stopWorkers(); };
    rayWorkers.push(w);
  }
}
function stopWorkers() {
  for (const w of rayWorkers) w.terminate();
  for (const f of frames) for (const [, bmp] of f.bitmaps) bmp.close();
  rayWorkers.length = workerCount = frames.length = 0;
  dirty = true;
  DG?.fill(undefined); // a frame in hand may have composed rows that were never painted
}
// Posts this moment to each ready worker and hands out its first bands; false when the page should cast the frame.
function castOnWorkers(t0, late) {
  const ready = rayWorkers.filter((w) => w.ready);
  if (introProgress < 1 || ready.length < 2) return false;
  const band = Math.ceil(rows / (ready.length * 4)), bands = [];
  for (let j = 0; j < rows; j += band) bands.push([j, Math.min(rows, j + band)]);
  const moment = { id: ++castId, T, bob, roll, me: { ...me }, room: ROOMS.indexOf(interior), shadows, still: reduced.matches,
    tenths: performance.now() / 100, cols, rows, aspect,
    layout: { padX, padY, cellW, cellH, dpr, font: ctx.font, advance: ctx.measureText("M").width } };
  const f = { moment, phase: CAST, bands, next: 0, out: 0, workers: ready, cast: [], draw: null, bitmaps: [], ms: 0, late };
  frames.push(f);
  for (const w of ready) w.postMessage(moment);
  for (const w of ready) handOut(w);
  f.ms += performance.now() - t0;
  return true;
}
// Keeps each worker two bands deep, so it never waits on a busy page for its next band: the next band of the oldest
// frame that has one, to cast it or to draw what its cells show.
function handOut(w) {
  let f;
  while (w.busy < 2 && (f = frames.find((f) => f.phase !== DONE && f.next < f.bands.length && f.workers.includes(w)))) {
    const [j0, j1] = f.bands[f.next], buf = f.draw?.[f.next];
    f.next++; f.out++; w.busy++;
    if (buf) w.postMessage([f.moment.id, j0, j1, buf], [buf]);
    else w.postMessage([f.moment.id, j0, j1]);
  }
}
// A cast band is back: keep it until its frame composes.
function banded({ id, j0, j1, buf }) {
  const f = frames.find((f) => f.moment.id === id);
  if (!f) return;
  f.cast.push([j0, j1, buf]);
  f.out--;
  // Frames compose in order: each once all its bands are back.
  for (const g of frames) {
    if (g.phase !== CAST) continue;
    if (g.next < g.bands.length || g.out) break;
    composeCast(g);
  }
}
// Composes frame f at its own moment, then packs what each cell shows into its bands and hands them out to be drawn.
function composeCast(f) {
  const t0 = performance.now(), live = { T, bob, roll, interior, shadows, me: { ...me } };
  useMoment(f.moment);
  for (const [j0, j1, buf] of f.cast) {
    const a = j0 * cols, n = (j1 - j0) * cols;
    D.set(new Float32Array(buf, 0, n), a);
    ID.set(new Int32Array(buf, n * 4, n), a);
    const g = new Uint16Array(buf, n * 8, n), k = new Uint16Array(buf, n * 10, n), sp = new Uint8Array(buf, n * 12, n);
    for (let c = 0; c < n; c++) {
      G[a + c] = GLYPHS[g[c]] ??= String.fromCharCode(g[c]);
      C[a + c] = CLASS_LIST[k[c]];
      SP[a + c] = SPOT_LIST[sp[c]];
    }
  }
  f.cast = null;
  f.mid = compose();
  f.overlay = { signBox, signRows, signLinks, signInset, mapBox, MAPCELLS };
  if (workersDraw) {
    for (let j = 0, c = 0; j < rows; j++) {
      const onMap = mapBox && j >= mapBox.oj && j < mapBox.oj + mapBox.h;
      for (let i = 0; i < cols; i++, c++) update(c, i, j, f.mid, onMap);
    }
    f.draw = f.bands.map(([j0, j1]) => {
      const a = j0 * cols, n = (j1 - j0) * cols, buf = new ArrayBuffer(n * 4), g = new Uint16Array(buf, 0, n), k = new Uint16Array(buf, n * 2, n);
      for (let c = 0; c < n; c++) { g[c] = DG[a + c].charCodeAt(0); k[c] = CLASS_INDEX.get(DC[a + c]); }
      return buf;
    });
    f.phase = DRAW; f.next = 0; f.settled = true;
  } else f.phase = DONE;
  ({ T, bob, roll, interior, shadows } = live);
  Object.assign(me, live.me);
  rc = Math.cos(roll); rs = Math.sin(roll);
  f.ms += performance.now() - t0;
  for (const w of f.workers) handOut(w);
}
// A drawn band is back; a worker that cannot draw like the page sends no bitmap, and the page draws from then on.
function drawn({ id, j0, bmp }) {
  const f = frames.find((f) => f.moment.id === id);
  if (!f) { bmp?.close(); return; }
  if (bmp) f.bitmaps.push([j0, bmp]);
  else { workersDraw = false; f.next = f.bands.length; }
  f.out--;
  if (f.next >= f.bands.length && !f.out) f.phase = DONE;
}
function paintCast(f) {
  const live = { signBox, signRows, signLinks, signInset, mapBox, MAPCELLS };
  ({ signBox, signRows, signLinks, signInset, mapBox, MAPCELLS } = f.overlay);
  if (f.bitmaps.length && workersDraw) {
    ctx.save();
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    for (const [j0, bmp] of f.bitmaps) ctx.drawImage(bmp, Math.round(padX * dpr), Math.round((padY + j0 * cellH) * dpr));
    ctx.restore();
    drawMap();
    drawSign();
  } else {
    // The cells' final glyphs are already in DG, but no worker drew them: draw every row again.
    if (f.settled) DG.fill(undefined);
    draw(f.mid);
  }
  for (const [, bmp] of f.bitmaps) bmp.close();
  ({ signBox, signRows, signLinks, signInset, mapBox, MAPCELLS } = live);
}
// Sets the world to a frame's moment: time, ship motion, camera, room and shadows, then the motion and the view.
function useMoment(m) {
  ({ T, bob, roll } = m);
  Object.assign(me, m.me);
  rc = Math.cos(roll); rs = Math.sin(roll);
  interior = ROOMS[m.room] ?? null; shadows = m.shadows; aspect = m.aspect;
  if (!PAGE) {
    reduced.matches = m.still;
    if (m.cols !== cols || m.rows !== rows) {
      ({ cols, rows } = m);
      G = new Array(cols * rows); C = new Array(cols * rows); ID = new Int32Array(cols * rows); D = new Float32Array(cols * rows); SP = new Array(cols * rows);
    }
  }
  moveOutside();
  view(m.tenths);
}

// In a ray worker: keeps the page's last few moments, then casts and packs, or draws, each band it is handed.
const moments = new Map();
let castMoment = 0;
function takeMoment(m) {
  moments.set(m.id, m);
  for (const id of moments.keys()) if (id < m.id - 3) moments.delete(id);
}
function castBand(id, j0, j1) {
  if (castMoment !== id) { castMoment = id; useMoment(moments.get(id)); }
  for (let j = j0; j < j1; j++) castRow(j, seenWorld, seenShip);
  const a = j0 * cols, n = (j1 - j0) * cols, buf = new ArrayBuffer(n * 13);
  new Float32Array(buf, 0, n).set(D.subarray(a, a + n));
  new Int32Array(buf, n * 4, n).set(ID.subarray(a, a + n));
  const g = new Uint16Array(buf, n * 8, n), k = new Uint16Array(buf, n * 10, n), sp = new Uint8Array(buf, n * 12, n);
  for (let c = 0; c < n; c++) {
    g[c] = G[a + c].charCodeAt(0);
    k[c] = CLASS_INDEX.get(C[a + c]);
    sp[c] = SPOT_INDEX.get(SP[a + c]) ?? 0;
  }
  postMessage({ id, j0, j1, buf }, [buf]);
}
// Drawing copies the page's text exactly. The page draws each glyph at its cell's corner, in device pixels; the text
// renderer places glyphs to a quarter pixel across and rounds the baseline to a whole pixel. So a worker keeps a sprite
// for each glyph, colour and quarter pixel, drawn by the same renderer with the same font, and lays each sprite at its
// cell, one pixel lower where the corner's fraction rounds the baseline down (lowerFrom). Glyphs blend over the
// background, clipped to their row, left to right as the page draws them.
const sprites = new Map(), BACK = 0xff140a06; // BACKGROUND as little-endian RGBA
let spriteCtx = null, spriteKey = "", spriteDpr = 1, spriteW = 0, spriteH = 0, padS = 0, padT = 2, lowerFrom = 1, canDraw = false;
let pixels = null, bitmapCtx = null;
// Readies the sprites for this layout; false when this worker's text differs from the page's.
function spritesFor({ font, advance, cellW, cellH, dpr }) {
  if (spriteKey === `${font}/${dpr}`) return canDraw;
  spriteKey = `${font}/${dpr}`; spriteDpr = dpr; sprites.clear(); ADVANCE.clear();
  padS = Math.ceil(cellW * dpr); spriteW = 3 * padS; spriteH = Math.ceil(cellH * dpr) + 2 * padT;
  spriteCtx = new OffscreenCanvas(spriteW, spriteH).getContext("2d", { willReadFrequently: true });
  spriteCtx.font = font; spriteCtx.textBaseline = "top";
  canDraw = spriteCtx.measureText("M").width === advance;
  // The first pixel row of "@" drawn at a fraction f of a pixel lower: where it moves down is where rounding starts.
  const topRow = (f) => {
    spriteCtx.setTransform(1, 0, 0, 1, 0, 0); spriteCtx.clearRect(0, 0, spriteW, spriteH);
    spriteCtx.setTransform(dpr, 0, 0, dpr, padS, padT + f); spriteCtx.fillStyle = "#fff"; spriteCtx.fillText("@", 0, 0);
    const d = spriteCtx.getImageData(0, 0, spriteW, spriteH).data;
    for (let p = 3; p < d.length; p += 4) if (d[p]) return Math.floor((p >> 2) / spriteW);
    return -1;
  };
  const first = topRow(0);
  let low = 0, high = 1;
  if (topRow(0.9999) === first) lowerFrom = 1;
  else {
    for (let n = 0; n < 14; n++) { const f = (low + high) / 2; if (topRow(f) > first) high = f; else low = f; }
    lowerFrom = high;
  }
  return canDraw;
}
// The pixels of glyph `code` in colour class `cls` at quarter pixel q: offsets, premultiplied colour and coverage.
function sprite(code, cls, q) {
  const key = (code * CLASS_LIST.length + cls) * 4 + q;
  let s = sprites.get(key);
  if (s) return s;
  spriteCtx.setTransform(1, 0, 0, 1, 0, 0); spriteCtx.clearRect(0, 0, spriteW, spriteH);
  spriteCtx.setTransform(spriteDpr, 0, 0, spriteDpr, padS + q / 4, padT);
  spriteCtx.fillStyle = COLORS[CLASS_LIST[cls]];
  spriteCtx.fillText(String.fromCharCode(code), 0, 0);
  const d = spriteCtx.getImageData(0, 0, spriteW, spriteH).data;
  let n = 0;
  for (let p = 3; p < d.length; p += 4) if (d[p]) n++;
  s = { n, x: new Int16Array(n), y: new Int16Array(n), r: new Uint8Array(n), g: new Uint8Array(n), b: new Uint8Array(n), a: new Uint8Array(n),
    over: new Uint32Array(n) };
  for (let p = 0, k = 0; p < d.length; p += 4) {
    const a = d[p + 3];
    if (!a) continue;
    s.x[k] = (p >> 2) % spriteW; s.y[k] = Math.floor((p >> 2) / spriteW); s.a[k] = a;
    s.r[k] = Math.round(d[p] * a / 255); s.g[k] = Math.round(d[p + 1] * a / 255); s.b[k] = Math.round(d[p + 2] * a / 255);
    const f = (255 - a) << 8, over = (c, v) => Math.min(255, c + BLEND[f | v]); // BACKGROUND is 6, 10, 20
    s.over[k] = (0xff000000 | over(s.b[k], 20) << 16 | over(s.g[k], 10) << 8 | over(s.r[k], 6)) >>> 0;
    k++;
  }
  sprites.set(key, s);
  return s;
}
// BLEND[f << 8 | v]: channel value v times f / 255, rounded, for blending a glyph over what is drawn.
const BLEND = new Uint8Array(PAGE ? 0 : 65536);
for (let f = 0; f < BLEND.length >> 8; f++) for (let v = 0; v < 256; v++) BLEND[f << 8 | v] = Math.round(v * f / 255);
// A glyph's advance in CSS pixels; a glyph from a fallback font can be wider than the cell.
const ADVANCE = new Map();
function glyphAdvance(code) {
  let a = ADVANCE.get(code);
  if (a === undefined) ADVANCE.set(code, a = spriteCtx.measureText(String.fromCharCode(code)).width);
  return a;
}
function drawBand(id, j0, j1, buf) {
  const { layout, cols: width } = moments.get(id);
  if (!spritesFor(layout)) { postMessage({ id, j0, bmp: null }); return; }
  const { padX, padY, cellW, cellH, dpr } = layout, n = (j1 - j0) * width, g = new Uint16Array(buf, 0, n), k = new Uint16Array(buf, n * 2, n);
  const X0 = Math.round(padX * dpr), w = Math.round((padX + width * cellW) * dpr) - X0;
  const Y0 = Math.round((padY + j0 * cellH) * dpr), h = Math.round((padY + j1 * cellH) * dpr) - Y0;
  if (!(pixels?.length >= w * h * 4)) pixels = new Uint8ClampedArray(w * h * 4);
  const px = new Uint8ClampedArray(pixels.buffer, 0, w * h * 4), px32 = new Uint32Array(pixels.buffer, 0, w * h);
  px32.fill(BACK);
  for (let j = j0, c = 0; j < j1; j++) {
    const y = (padY + j * cellH) * dpr, top = Math.round(y) - Y0, bottom = Math.round((padY + (j + 1) * cellH) * dpr) - Y0;
    const oy = Math.floor(y) + (y - Math.floor(y) >= lowerFrom ? 1 : 0) - padT - Y0;
    // Text runs (one colour each) place each glyph at the previous glyph's advance from the run's start, so a wider
    // fallback glyph pushes the rest of its run along.
    let run = -1, x = 0;
    for (let i = 0; i < width; i++, c++) {
      if (k[c] !== run) { run = k[c]; x = (padX + i * cellW) * dpr; }
      const at = x;
      x += glyphAdvance(g[c]) * dpr;
      if (g[c] === 32) continue;
      let left = Math.floor(at), q = Math.floor((at - left) * 4 + 0.5);
      if (q === 4) { left++; q = 0; }
      blit(px, px32, w, sprite(g[c], k[c], q), left - padS - X0, oy, top, bottom);
    }
  }
  const bmp = bitmapOf(px, w, h);
  postMessage({ id, j0, bmp }, [bmp]);
}
// The band's pixels as a bitmap, through one canvas the worker keeps.
function bitmapOf(px, w, h) {
  bitmapCtx ??= new OffscreenCanvas(w, h).getContext("2d");
  const out = bitmapCtx.canvas;
  if (out.width !== w || out.height !== h) { out.width = w; out.height = h; }
  bitmapCtx.putImageData(new ImageData(px, w, h), 0, 0);
  return out.transferToImageBitmap();
}
// Blends sprite s over the band with its corner at (ox, oy), clipped to its row (top to bottom) and the band's width.
function blit(px, px32, w, s, ox, oy, top, bottom) {
  for (let p = 0; p < s.n; p++) {
    const sy = oy + s.y[p], sx = ox + s.x[p];
    if (sy < top || sy >= bottom || sx < 0 || sx >= w) continue;
    const o = sy * w + sx, f = (255 - s.a[p]) << 8;
    if (px32[o] === BACK) { px32[o] = s.over[p]; continue; } // most glyph pixels land on untouched background
    px[4 * o] = s.r[p] + BLEND[f | px[4 * o]]; px[4 * o + 1] = s.g[p] + BLEND[f | px[4 * o + 1]]; px[4 * o + 2] = s.b[p] + BLEND[f | px[4 * o + 2]];
  }
}

// The scenery stands now: fill the height grid around it and plant the grass on it.
fillGround();
if (PAGE) {
  GRASS = plantGrass();
  // A font that fails to load does not stop the scene.
  document.fonts.load(`11px ${MONO}`).catch(() => {}).then(() => document.fonts.ready).then(() => requestAnimationFrame(() => {
    applyPreferences();
    measure();
    resize.observe(stage);
    moveOutside();
    me.eye = floorAt(me.x, me.z) + 1.6;
    render();
    setSound(soundPref !== "off");
    menu.close();
    openMenu();
    document.getElementById("explore").disabled = false;
    document.getElementById("settings-open").disabled = false;
    document.getElementById("explore").focus();
  }));
} else {
  onmessage = ({ data }) => (data.length === 3 ? castBand(...data) : data.length === 4 ? drawBand(...data) : takeMoment(data));
  postMessage({ ready: true, draws: typeof OffscreenCanvas === "function" });
}
