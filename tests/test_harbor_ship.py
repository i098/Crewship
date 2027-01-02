"""Exercise the pirate ship's walking, ray hits, and map silhouette."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]


def _run_ship_scene(checks):
    subprocess.run(
        ["node", "-", str(ROOT / "site/public/harbor.js"), checks],
        input=r"""
const fs = require('node:fs'), vm = require('node:vm');
const assert = require('node:assert/strict');
const element = {
  hidden: false, classList: { add() {}, remove() {}, toggle() {} }, focus() {}, addEventListener() {}, replaceChildren() {},
  firstElementChild: {style: {}}, clientWidth: 600, clientHeight: 400,
  style: {setProperty() {}}, replaceChildren() {},
  getContext: () => ({setTransform() {}, fillRect() {}, measureText: () => ({width: 6})})
};
const context = Object.assign(vm.createContext(vm.constants.DONT_CONTEXTIFY), {
  document: {getElementById: () => element,
    querySelectorAll: () => ['how', 'spyglass'].map(id => ({
      dataset: {spot: id},
      querySelector: tag => tag === 'a' ? {textContent: id, href: '#'} : {}
    })),
    documentElement: {}, addEventListener() {},
    fonts: { load: () => Promise.resolve(), ready: Promise.resolve() }},
  matchMedia: () => ({matches: false, addEventListener() {}}),
  getComputedStyle: () => ({getPropertyValue: () => 'monospace'}),
  devicePixelRatio: 1, innerWidth: 600, performance: {now: () => 0}, setTimeout: run => run(), clearTimeout() {},
  IntersectionObserver: class {observe() {}}, ResizeObserver: class {observe() {}},
  requestAnimationFrame() {}, console, window: {}, assert, addEventListener() {}, removeEventListener() {}
});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + '\nmeasure();\n' + process.argv[3], context);
""",
        text=True,
        check=True,
        capture_output=True,
    )


def test_map_graph_waits_for_a_walk_and_keeps_the_stationary_topology():
    _run_ship_scene(
        r"""
assert.equal(approachGraph, undefined, 'the start menu must not build the walking graph');
const spawn = {...me};
reduced.matches = true;
go('how');
assert.equal(approachGraph, undefined, 'reduced-motion jumps need no walking graph');
Object.assign(me, spawn);
reduced.matches = false;
const stationary = rebuildRoutes();
approachGraph = undefined;
bob = 0.03; rc = Math.cos(0.025); rs = Math.sin(0.025);
const motion = [bob, rc, rs];
approach([5, 19.6], [-5, 19.6]);
assert.deepEqual(approachGraph.nodes, stationary.nodes, 'first walk must retain the original graph nodes');
assert.deepEqual(approachGraph.edges, stationary.edges, 'first walk must retain the original graph edges');
assert.deepEqual([bob, rc, rs], motion, 'building routes must not change the visible ship motion');
const cached = approachGraph;
approach([5, 19.6], [-5, 19.6]);
assert.equal(approachGraph, cached, 'later walks must reuse the graph');
"""
    )


_DEFERRED_ROUTES = r"""
const queue = [];
let clock = 0;
setTimeout = run => queue.push(run);
clearTimeout = id => { if (id) queue[id - 1] = () => {}; };
performance.now = () => clock++;
const drain = () => { let turns = 0; for (let i = 0; i < queue.length; i++, turns++) queue[i](); queue.length = 0; return turns; };
const stand = () => Object.assign(me, {x: SX, z: 3.6, eye: floorAt(SX, 3.6) + 1.6});
"""


def test_first_map_walk_builds_its_links_in_slices_without_blocking_input():
    """Issue 2019: the first map walk must not block input."""
    _run_ship_scene(
        _DEFERRED_ROUTES
        + r"""
stand();
const goal = standFor(anchors.how);
go('how');
assert.equal(approachGraph, undefined, 'the key press must return before the links are built');
assert.equal(walkPath.length, 0);
const pending = window.harbor.player;
assert.equal(pending.to, 'how', 'the walking bar must show while the links build');
assert.deepEqual(pending.path.at(-1), goal, 'the pending walk must end at the stand');
assert(drain() > 1, 'the link build must yield between slices');
const sliced = {path: walkPath, edges: approachGraph.edges};
assert(sliced.path.length, 'the walk must start once the links are ready');
assert.deepEqual(sliced.edges, rebuildRoutes().edges, 'slicing must keep the graph and its edge order');
assert.deepEqual(window.harbor.player.path, sliced.path.map(([x, z]) => [x, z]));
stand();
go('how');
assert.deepEqual(walkPath, sliced.path, 'a cached graph must give the same path');
"""
    )


def test_input_during_the_link_build_cancels_the_pending_walk():
    """Issue 2019: superseded walks must be cancelled."""
    _run_ship_scene(
        _DEFERRED_ROUTES
        + r"""
for (const cancel of [
  () => { pressKey('tl', 0); step(0.02); liftKey('tl', 20); },
  () => releaseInput(),
  () => stopWalk(),
  () => window.harbor.stop(),
  () => window.harbor.jump('how'),
  () => { crossInto(CABIN, {x: 0, z: 0.8, yaw: 0}); crossInto(null, {x: SX, z: 3.6, yaw: 0}); },
]) {
  approachGraph = undefined;
  stand();
  go('how');
  assert.equal(window.harbor.player.to, 'how', 'the walk is pending before it starts');
  cancel();
  assert.equal(window.harbor.player.to, null, 'a cancelled walk must leave no pending place');
  drain();
  assert.equal(walkPath.length, 0, 'a cancelled walk must not start later');
}
"""
    )


def test_the_route_builder_works_without_browser_timers():
    """Issue 2019: the places test harness has no setTimeout or clearTimeout."""
    _run_ship_scene(
        r"""
setTimeout = undefined;
clearTimeout = undefined;
Object.assign(me, {x: SX, z: 3.6, eye: floorAt(SX, 3.6) + 1.6});
const goal = standFor(anchors.how);
go('how');
assert.equal(walkTo, 'how', 'the walk must be ready without timers');
assert.deepEqual(walkPath.at(-1), goal, 'the walk must end at the stand');
assert((approachGraph?.edges?.length ?? 0) > 0, 'the graph must be built');
"""
    )


def test_arrow_taps_released_between_frames_still_move_once():
    """Issue 2019: no short arrow tap may be lost when frames are slow."""
    _run_ship_scene(
        r"""
const yaw = me.yaw;
pressKey('tr', 1000);
liftKey('tr', 1060);
step(0.1);
assert(Math.abs(me.yaw - yaw - 1.9 * 0.06) < 1e-9, 'a 60 ms tap must turn for 60 ms');
step(0.1);
assert(Math.abs(me.yaw - yaw - 1.9 * 0.06) < 1e-9, 'a tap must be consumed once');
pressKey('tl', 2000);
step(0.02);
liftKey('tl', 2060);
step(0.1);
assert(Math.abs(me.yaw - yaw - 1.9 * 0.04) < 1e-9, 'a press a frame already saw must not be replayed');
pressKey('tr', 3000);
liftKey('tr', 3060);
releaseInput();
step(0.1);
assert(Math.abs(me.yaw - yaw - 1.9 * 0.04) < 1e-9, 'a menu or blur must drop unconsumed taps');
"""
    )


_SEEDED = r"""
let seed = 568;
const random = n => (seed = (seed * 48271) % 2147483647) % n;
"""


def test_every_tap_sequence_turns_once_for_the_time_the_key_was_down():
    """Issue 2019: no short arrow tap may be lost, whatever the frame timing."""
    _run_ship_scene(
        _SEEDED
        + r"""
for (let run = 0; run < 2000; run++) {
  releaseInput();
  const held = new Map(), owed = {tl: 0, tr: 0};
  let at = 1000, want = me.yaw;
  const trace = [];
  for (let op = 0; op < 30; op++) {
    at += 1 + random(80);
    const k = random(2) ? 'tr' : 'tl', kind = random(10);
    trace.push(kind, k, at);
    if (kind < 3) {
      if (!held.has(k)) held.set(k, {at, seen: false});
      pressKey(k, at);
    } else if (kind < 6) {
      const press = held.get(k);
      if (press && !press.seen) owed[k] += at - press.at;
      held.delete(k);
      liftKey(k, at);
    } else if (kind < 9) {
      const dt = (1 + random(150)) / 1000;
      const time = key => held.has(key) ? dt : Math.min(owed[key], 100) / 1000;
      want += 1.9 * (time('tr') - time('tl'));
      for (const press of held.values()) press.seen = true;
      owed.tl = owed.tr = 0;
      step(dt);
    } else {
      held.clear();
      owed.tl = owed.tr = 0;
      releaseInput();
    }
    assert(Math.abs(me.yaw - want) < 1e-9, `run ${run}: ${trace}`);
  }
}
"""
    )


def test_cancelled_walks_never_start_however_the_link_build_is_sliced():
    """Issue 2019: superseded walks must be cancelled and the graph kept the same."""
    _run_ship_scene(
        _DEFERRED_ROUTES
        + _SEEDED
        + r"""
performance.now = () => clock += 1 + random(4);
const runSlice = () => { const next = queue.shift(); if (next) next(); };
let cancels = 0;
while (!approachGraph) {
  stand();
  go(random(2) ? 'how' : 'spyglass');
  for (let i = random(60); i && !approachGraph; i--) runSlice();
  if (approachGraph) break;
  stopWalk();
  cancels++;
  drain();
  assert.equal(walkPath.length, 0, 'a cancelled walk must not start');
}
assert(cancels > 20, `only ${cancels} cancels reached the build`);
const sliced = approachGraph.edges;
assert.deepEqual(sliced, rebuildRoutes().edges, 'cancels and slice sizes must keep the graph');
"""
    )


def test_ship_wheel_faces_aft_across_the_keel():
    _run_ship_scene(
        r"""
const start = ship.length;
shipWheel(HELM);
const wheel = ship.splice(start);
const depth = (x, y, z, dz) => Math.min(...wheel.map(s => hit(s, x, y, z, 0, 0, dz)));
const [cx, cy, cz] = HELM;
for (const dz of [-1, 1]) {
  const z = cz - dz * 2;
  const left = depth(cx - 0.5, cy, z, dz), right = depth(cx + 0.5, cy, z, dz);
  assert(Number.isFinite(left) && Number.isFinite(right), 'both level spokes must face fore and aft');
  assert(Math.abs(left - right) < 1e-6, 'the wheel plane must run across the keel');
}
for (let k = 0; k < 8; k++) {
  const a = k * Math.PI / 4;
  const x = cx + 0.85 * Math.cos(a), y = cy + 0.85 * Math.sin(a);
  const aft = depth(x, y, cz - 0.2, 1), bow = depth(x, y, cz + 0.2, -1);
  assert(Number.isFinite(aft) && Number.isFinite(bow),
    'each of the eight spokes must have a handle beyond the rim');
  assert(aft < bow, 'each handle must project aft toward the helmsman');
}
assert(Number.isFinite(depth(cx, 5, cz + 2, -1)), 'the upright wheel must stand on its pedestal');
assert(Math.abs(depth(cx + 0.08, cy, cz - 2, 1) - 1.8) < 1e-6, 'the hub cap must face aft');
assert(!blocked(cx, cz - 0.55, 4.8), 'the helmsman must have room aft of the wheel');
"""
    )


def test_companionway_movement_does_not_skip_treads_during_slow_frames():
    _run_ship_scene(
        r"""
for (const dt of [0.02, 0.1]) {
  for (const channel of ['keyboard', 'touch']) {
    for (const up of [true, false]) {
      keys.clear(); stick.x = stick.y = 0;
      me.x = SX + 1.7; me.z = up ? -7.1 : -10; me.yaw = 5 * Math.PI / 4;
      if (channel === 'keyboard') {
        keys.add(up ? 'f' : 'b'); keys.add(up ? 'l' : 'r');
      } else {
        stick.y = up ? 1 : -1; stick.x = up ? -1 : 1;
      }
      for (let i = 0; i < Math.ceil(0.8 / dt); i++) step(dt);
      assert(up ? me.z < -10.5 : me.z > -6.5, `${channel}: slow diagonal movement must traverse the ladder`);
      assert(Math.abs(floorAt(me.x, me.z) - (up ? 4.8 : DECK)) < 1e-6);
      assert(!blocked(me.x, me.z, floorAt(me.x, me.z)));
    }
  }
}
keys.clear(); stick.x = stick.y = 0;
me.x = SX + 1; me.z = -8.9;
movePlayer(me.x, -9.3);
assert.equal(me.z, -8.9, 'subdivision must not allow climbing a wall higher than 0.6');
for (const direction of [-1, 1]) {
  me.x = HELM[0]; me.z = HELM[2] + direction;
  movePlayer(me.x, HELM[2] - direction);
  assert(direction * (me.z - HELM[2]) > 0, 'neither direction may pass through the wheel');
  me.x = SX + 1.7; me.z = HELM[2] + direction;
  movePlayer(me.x, HELM[2] - direction);
  assert(Math.abs(me.z - (HELM[2] - direction)) < 1e-6, 'the wheel must remain bypassable');
}
"""
    )


def test_ship_deck_ports_and_map_match_the_hull():
    _run_ship_scene(
        r"""
const spawn = [me.x, me.z];
keys.add('f'); step(0.1); keys.clear();
assert(Math.hypot(me.x - spawn[0], me.z - spawn[1]) > 0.2, 'the default view must start on clear walking ground');
assert.equal(floorAt(-5, 0), DECK, 'the wider waist must support walking');
assert.equal(floorAt(-5, 11), null, 'the bow must not leave an invisible square deck');
assert(floorAt(SX, 11) > DECK, 'the bow sheer must rise above the waist');
assert(blocked(SX, 6, floorAt(SX, 6)), 'the foremast must block walking through its base');
const mast = ship.find(s => s.cone && s.bb[1] === DECK && s.bb[4] > 18);
const lowerPole = hit(mast, SX + 2, 3, -3, -1, 0, 0);
const upperPole = hit(mast, SX + 2, 20, -3, -1, 0, 0);
assert(Math.abs(lowerPole - upperPole) < 1e-6 && 2 - lowerPole < 0.3, 'the main mast must remain a thin straight pole');
assert(blocked(SX, -12, DECK), 'the cabin walls must still block walking through their lower level');
me.x = SX + 1.7; me.z = -4.8; me.yaw = Math.PI;
keys.add('f');
for (let i = 0; i < 100; i++) step(0.02);
keys.clear();
assert(me.z < -11.5, 'the stairs must let a visitor reach the stern deck');
assert(Math.abs(floorAt(me.x, me.z) - 4.8) < 1e-6, 'the stern floor must match the castle roof');
assert(!blocked(me.x, me.z, floorAt(me.x, me.z)), 'the castle roof must provide a clear walking surface');
assert(blocked(HELM[0], HELM[2], 4.8), 'the wheel must block walking through it on the stern deck');
me.yaw = 0; keys.add('f');
for (let i = 0; i < 100; i++) step(0.02);
keys.clear();
assert(me.z > -5 && Math.abs(floorAt(me.x, me.z) - DECK) < 1e-6, 'the stairs must let a visitor descend to the main deck');
me.x = SX + 0.5; me.z = 10; me.yaw = Math.PI / 2;
keys.add('f');
for (let i = 0; i < 200; i++) step(0.02);
keys.clear();
assert(me.x > SX + 0.5, 'the bow deck must allow lateral walking');
assert(me.x < SX + shipProfile(10)[0] - 0.2, 'walking must stop before the tapered rail');
me.x = 0; me.z = -1.2; me.yaw = Math.PI / 2;
keys.add('f');
for (let i = 0; i < 70; i++) step(0.02);
keys.clear();
assert(me.x > 4, 'the open rail and gangway must join the ship to the dock');
const hull = ship.filter(s => s.hull);
const waistHit = Math.min(...hull.map(s => hit(s, 3, 1.02, 0.6, -1, 0, 0)));
const bowHit = Math.min(...hull.map(s => hit(s, 3, 2.5, 11, -1, 0, 0)));
assert(bowHit > waistHit, 'a side ray must see the narrowing bow');
const barrelHit = Math.min(...ship.filter(s => !s.hull).map(s => hit(s, 3, 1.02, 0.6, -1, 0, 0)));
assert(barrelHit < waistHit, 'the cannon must emerge from the side gun port');
for (const origin of [[25,5,0], [-25,5,0], [SX,5,-24], [SX,5,24], [SX,30,0], [0,3.6,-7.4]]) {
  for (const s of ship) {
    const b = s.bb, delta = [0,1,2].map(k => (b[k] + b[k+3]) / 2 - origin[k]);
    const length = Math.hypot(...delta), ray = delta.map(v => v / length);
    const t = hit(s, ...origin, ...ray);
    if (!Number.isFinite(t)) continue;
    const envelope = boxEntry(SHIP_BOUNDS, ...origin, ...ray.map(v => 1 / v));
    assert(envelope <= t + 1e-6 || Number.isNaN(envelope), 'the aggregate bounds must not hide a visible ship part');
  }
}
const rail = ship.find(s => s.rail && s.bb[2] < -4 && s.bb[5] > -4 && s.bb[0] > SX);
assert.equal(hit(rail, 3, 2.55, -4, -1, 0, 0), Infinity, 'the railing must leave open space between its bars');
assert(Number.isFinite(hit(rail, 3, 2.3, -4, -1, 0, 0)), 'the railing crossbar must remain visible');
cols = rows = 3; G = Array(9).fill(' '); C = Array(9).fill(''); SP = Array(9).fill(null);
ID = new Int32Array(9); D = new Float32Array(9).fill(Infinity);
cam.tanH = cam.tanV = 0.62; G[4] = '@'; D[4] = 5;
drawRope([-100, 1.5, 10], [100, 1.5, 10]);
assert.equal(G[3], '-', 'an off-screen stay must enter the visible grid');
assert.equal(G[4], '@', 'a stay must not draw through a nearer hull');
assert.equal(G[5], '-', 'an off-screen stay must reach the opposite grid edge');
cols = 240; rows = 120; mapMode = 2;
mapBox = {oi:1,oj:1,w:238,h:118,iw:236,ih:115};
mapTerrain();
for (const s of hull) footprint(s, 'o');
const cell = (x,z) => {
  const [i,j] = toMap(x,z);
  return MAPCELLS.get((mapBox.oj+j+1)*cols+mapBox.oi+i+1);
};
assert.equal(cell(-5,0)[1], 'o', 'the map must include the wider hull');
assert.notEqual(cell(-5,11)[1], 'o', 'the map must leave water beside the narrowing bow');
assert.equal(cell(SX,11)[1], 'o', 'the map must retain the raised bow');
"""
    )


def test_ship_canvas_stays_pale_and_flag_stays_black_at_night():
    _run_ship_scene(
        r"""
function paintPart(s, y, x = (s.bb[0] + s.bb[3]) / 2) {
  cam.x = cam.lx = x;
  cam.y = cam.ly = y; cam.z = s.bb[2] - 4; cam.r = [1, 0, 0]; cam.tanV = 0.62;
  hitS = s; hitT = hit(s, cam.lx, cam.ly, cam.z, 0, 0, 1); hitK = entryK;
  shadeSolid(0, 0, true, 0, 0, 1, 0, 0);
  return COLORS[C[0]].slice(1).match(/../g).map(v => parseInt(v, 16));
}
const canvasPart = ship.find(s => s.tex === sailTexture);
const pale = paintPart(canvasPart, (canvasPart.bb[1] + canvasPart.bb[4]) / 2);
assert(pale.every(v => v > 150), 'the canvas must remain pale under night lighting');
const flag = ship.find(s => s.flag);
paintPart(flag, FLAG.at[1] - 2.8);
assert.equal(G[0], ' ', 'the black flag must leave its cloth dark');
const skull = paintPart(flag, FLAG.at[1] - 1.12, FLAG.at[0] + 2.5 * FLAG.cu);
assert(G[0] === '@' && skull.every(v => v > 150), 'the skull must stand out pale on the black flag');
const wood = paintPart(ship.find(s => s.hull), 0.15);
assert(wood[0] - wood[1] > 20 && wood[1] - wood[2] > 20, 'the hull must keep its warm wood tone instead of using the cloth paint');
"""
    )


def test_sails_fill_downwind_and_their_sheets_follow_the_corners():
    _run_ship_scene(
        r"""
const part = cloth => ship.find(s => s.cloth === cloth);
const corner = (sail, side) => clothPoint(sail, side * sail.half, clothFoot(sail, side * sail.half));
for (const sail of SAILS) {
  // Rays along the canvas normal: the foot sags below its corners in the middle, and the leeches bow out.
  const s = part(sail), low = (clothFoot(sail, sail.half) + sail.v1) / 2;
  const at = (u, v) => { const p = clothPoint(sail, u, v); return hit(s, p[0] + 10 * sail.su, p[1], p[2] - 10 * sail.cu, -sail.su, 0, sail.cu); };
  assert(Number.isFinite(at(0, low)), 'the foot must sag below the corners in the middle');
  assert.equal(at(0.95 * sail.half, low), Infinity, 'the foot must rise to the corners');
  assert(Number.isFinite(at(1.03 * sail.half, clothFoot(sail, sail.half) / 2)), 'the leeches must bow out');
}
for (const sail of SAILS) {
  // A ray along the wind, aimed past the mast, meets the canvas well downwind of the yard.
  const from = [sail.at[0] - 20 * WIND.x, sail.at[1] - sail.v1 * 0.7, sail.at[2] - 20 * WIND.z];
  const t = hit(part(sail), ...from, WIND.x, 0, WIND.z);
  assert(Number.isFinite(t) && t - 20 > 1, 'each sail must belly at least a metre downwind');
}
const fly = clothPoint(FLAG, FLAG.u1, FLAG.v1 / 2), hoist = clothPoint(FLAG, 0, FLAG.v1 / 2);
assert((fly[0] - hoist[0]) * WIND.x + (fly[2] - hoist[2]) * WIND.z > 3, 'the flag must stream downwind of its staff');
T = 0; billow();
const still = SAILS.flatMap(sail => [corner(sail, -1), corner(sail, 1)]);
let breath = 0;
for (let time = 0.25; time < 6; time += 0.25) {
  T = time; billow();
  for (const sail of [...SAILS, FLAG]) {
    const box = part(sail).bb;
    for (let i = 0; i <= 10; i++) for (let j = 0; j <= 10; j++) {
      const u = sail.u0 + (sail.u1 - sail.u0) * i / 10, p = clothPoint(sail, u, clothFoot(sail, u) * j / 10);
      assert(p.every((v, k) => v >= box[k] - 1e-9 && v <= box[k + 3] + 1e-9), 'the culling box must hold the moving cloth');
    }
  }
  SAILS.flatMap(sail => [corner(sail, -1), corner(sail, 1)]).forEach((p, i) => {
    assert(RIGGING.some(([a]) => Math.hypot(a[0] - p[0], a[1] - p[1], a[2] - p[2]) < 1e-9), 'a sheet must stay on each moving sail corner');
    breath = Math.max(breath, Math.hypot(...p.map((v, k) => v - still[i][k])));
  });
}
assert(breath > 0.05, 'the sails must breathe over time');
"""
    )


def test_cloth_hits_find_the_nearest_valid_grazing_crossing():
    _run_ship_scene(
        r"""
const part = k => ship.find(s => s.cloth === k);
function reference(k, origin, direction) {
  const local = t => {
    const x = origin[0] + t * direction[0] - k.at[0], z = origin[2] + t * direction[2] - k.at[2];
    return [x * k.cu + z * k.su, k.at[1] - origin[1] - t * direction[1], z * k.cu - x * k.su];
  };
  const gap = t => { const [u, v, w] = local(t); return w - clothDepth(k, u, v); };
  let a = 0.001, fa = gap(a), rejected = false;
  for (let b = a + 0.002; b <= 40; b += 0.002) {
    const fb = gap(b);
    if ((fa <= 0) !== (fb <= 0)) {
      let lo = a, hi = b, flo = fa;
      for (let i = 0; i < 30; i++) {
        const m = (lo + hi) / 2, fm = gap(m);
        if ((flo <= 0) === (fm <= 0)) { lo = m; flo = fm; } else hi = m;
      }
      const t = (lo + hi) / 2, [u, v, w] = local(t);
      if (u >= k.u0 && u <= k.u1 && v >= 0 && v <= k.v1 && w >= k.w0 && w <= k.w1) {
        if (clothInside(k, u, v)) return {t, rejected};
        rejected = true;
      }
    }
    a = b; fa = fb;
  }
  return {t: Infinity, rejected};
}
function check(k, origin, direction) {
  const expected = reference(k, origin, direction), actual = hit(part(k), ...origin, ...direction);
  if (Number.isFinite(expected.t)) {
    assert(Number.isFinite(actual) && Math.abs(actual - expected.t) < 0.001,
      `the nearest valid cloth crossing must remain visible: ${actual} vs ${expected.t}`);
  } else assert.equal(actual, Infinity, 'a ray without a valid crossing must miss');
  return expected;
}
function localRay(k, u, v, w, du, dv, dw) {
  return [[k.at[0] + u * k.cu - w * k.su, k.at[1] - v, k.at[2] + u * k.su + w * k.cu],
    [du * k.cu - dw * k.su, -dv, du * k.su + dw * k.cu]];
}
FLAG.phase = 3.18715;
// The reported dock ray, given in the flag's own frame so that it grazes the cloth for any wind direction.
const [origin, direction] = localRay(FLAG, -10.175203, 20.1, 1.201647, 0.546364, -0.835938, -0.051905);
assert(Number.isFinite(check(FLAG, origin, direction).t), 'the reported dock ray must intersect the flag');
check(FLAG, origin.map((v, i) => v + 40 * direction[i]), direction.map(v => -v));
for (const sail of SAILS) {
  for (const side of [-1, 1]) {
    const ray = localRay(sail, side * (sail.half * 1.08 + 1), sail.v1 * 0.65, sail.belly * 0.6, -side, 0, 0);
    assert(Number.isFinite(check(sail, ...ray).t), 'both directions must hit every curved sail');
  }
}
let laterValidCrossing = false;
for (const phase of [0, 1, 2, 3.18715, 4, 5]) {
  FLAG.phase = phase;
  for (const v of [0.2, 1.5, 2.8]) for (const side of [-1, 1]) {
    const expected = check(FLAG, ...localRay(FLAG, side < 0 ? -1 : 6.2, v, 0.08, -side, 0, 0));
    laterValidCrossing ||= expected.rejected && Number.isFinite(expected.t);
  }
}
assert(laterValidCrossing, 'a crossing beyond the fly must not hide a later crossing inside the flag');
const depth = clothDepth;
let evaluations = 0;
clothDepth = (...args) => { evaluations++; return depth(...args); };
const miss = hit(part(FLAG), ...localRay(FLAG, 0.05, -1, 0.14, 0, 1, 0).flat());
clothDepth = depth;
assert.equal(miss, Infinity, 'the ray must clear the small ripples at the hoist');
assert.equal(evaluations, 3, 'samples that prove a miss must not need more gap evaluations');
"""
    )


def test_hatch_ladder_reaches_gun_deck_and_back():
    _run_ship_scene(
        r"""
const reset = () => { keys.clear(); stick.x = stick.y = 0; step(0); };
const hold = (channel, key, axis, value) => { if (channel === 'keyboard') keys.add(key); else stick[axis] = value; };
const DECK_SIDE = [SX + 1.6, 4.55, Math.PI], LADDER_FOOT = [SX, 3.45, Math.PI];
for (const channel of ['keyboard', 'touch']) {
  for (const below of [false, true]) {
    reset();
    interior = below ? GUN_DECK : null;
    Object.assign(me, {x: SX, z: below ? 3.45 : 3.6, yaw: 0});
    hold(channel, 'f', 'y', 1);
    for (let i = 0; i < 100; i++) step(0.02);
    assert.equal(interior, below ? null : GUN_DECK, `${channel}: walking into the hatch or ladder must cross it`);
    assert.deepEqual([me.x, me.z, me.yaw], below ? DECK_SIDE : LADDER_FOOT, `${channel}: held input must cross only once`);
    const fy = floorAt(me.x, me.z);
    assert(below ? fy > DECK - 0.01 : fy === 0, `${channel}: the crossing must land on the next floor`);
    assert(!blocked(me.x, me.z, fy), `${channel}: the crossing must land on clear floor`);
    reset();
    // After the climb up, the hatch opening is on your right; after the climb down, the ladder is behind you.
    if (below) hold(channel, 'r', 'x', 1);
    else hold(channel, 'b', 'y', -1);
    for (let i = 0; i < 100; i++) step(0.02);
    assert.equal(interior, below ? GUN_DECK : null, `${channel}: released input must permit the next crossing`);
  }
}
reset();
interior = GUN_DECK;
mapKey({code: 'KeyM'});
minimap();
assert.equal(mapMode, 0, 'the island map must stay closed below deck');
assert.equal(mapBox, null);
const walk = (x, z, yaw) => { reset(); Object.assign(me, {x, z, yaw}); keys.add('f'); for (let i = 0; i < 150; i++) step(0.02); reset(); };
walk(SX, 3.45, Math.PI);
assert(me.z > -2.6 && me.z < -2.4, 'the main mast must stop the walk aft');
for (const side of [-1, 1]) {
  walk(SX, 0.6, side * Math.PI / 2);
  assert(Math.abs(me.x - SX) < 1, 'each gun must block walking into it');
}
assert.equal(interior, GUN_DECK, 'walls and guns must keep the visitor below deck');
// Each gun points out of a hull gun port: the port is open above its barrel and the hull is closed between ports.
function nearest(origin, ray) {
  let best = [Infinity, null];
  for (const s of gunDeck) {
    const t = hit(s, ...origin, ...ray);
    if (t < best[0]) best = [t, s];
  }
  return best;
}
for (const side of [-1, 1]) {
  for (const z of GUN_PORTS) {
    assert.equal(nearest([SX + side * 4, GUN_Y, z], [-side, 0, 0])[1].mat, IRON, 'each gun must run its muzzle out through its port');
    assert.equal(nearest([SX, 1.3, z], [side, 0, 0])[0], Infinity, 'each port must open above its barrel');
    const wall = nearest([SX, 1.3, z + 1.5], [side, 0, 0])[0];
    assert(wall > 2.5 && wall < 2.7, 'the hull side must stay closed between the ports');
  }
}
// The deck stays open over the hatch: a ray down through the opening goes on below the deck into the well.
const down = (x, z) => Math.min(...ship.map((s) => hit(s, x, 3, z, 0, -1, 0)));
assert(down(SX - 0.5, 4.3) > 1.5, 'a ray down the hatch must go on below the deck into its well');
assert(down(SX - 0.9, 4.3) < 1, 'the deck must stay closed beside the hatch');
"""
    )


def test_map_walks_use_supported_ship_and_dock_connections():
    _run_ship_scene(
        r"""
const dock = [me.x, me.z];
// [SX, 3.6] stands between the hold and the open hatch, so its walks must route around the opening.
const starts = [dock, [-4,7], [-2.95,-3.5], [-4,2], [-5.1,1.2], [SX, 3.6]];
function checkSegment(a, b) {
  const samples = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / 0.01));
  let previous = floorAt(...a);
  for (let i = 0; i <= samples; i++) {
    const x = a[0] + (b[0] - a[0]) * i / samples;
    const z = a[1] + (b[1] - a[1]) * i / samples;
    const height = floorAt(x, z);
    assert.notEqual(height, null, `map walk crosses water at ${x},${z}`);
    assert(!blocked(x, z, height), `map walk crosses a solid at ${x},${z}`);
    assert(Math.abs(height - previous) <= 0.6, `map walk skips a height transition at ${x},${z}`);
    previous = height;
  }
}
function walk(id, start, dt) {
  me.x = start[0]; me.z = start[1]; me.eye = floorAt(...start) + 1.6;
  const destination = standFor(anchors[id]);
  go(id);
  assert(walkPath.length, `no route from ${start} to ${id}`);
  let previous = start;
  for (const waypoint of walkPath) {
    checkSegment(previous, waypoint);
    previous = waypoint;
  }
  let frames = 0;
  while (walkPath.length && frames++ < 10000) {
    const before = [me.x, me.z];
    step(dt);
    checkSegment(before, [me.x, me.z]);
  }
  assert.equal(walkPath.length, 0, 'map walk did not finish');
  assert.equal(jumped, id, 'map walk did not face the destination');
  assert.deepEqual([me.x, me.z], destination, 'map walk missed the destination');
  return destination;
}
for (const dt of [0.02, 0.1]) {
  for (const start of starts) {
    assert(!blocked(...start, floorAt(...start)), 'the deck start must be reachable');
    anchors.return = {x: start[0], y: floorAt(...start), z: start[1] + 2.5, r: 0,
      ship: floorAt(...start) > 1.6};
    for (const id of ['how', 'spyglass']) {
      const end = walk(id, start, dt);
      if (id === 'spyglass') assert.equal(floorAt(...end), 4.8, 'the spyglass walk must reach the stern roof');
      const returned = walk('return', end, dt);
      assert(Math.hypot(returned[0] - start[0], returned[1] - start[1]) < 1e-9,
        'the return walk must reach the original start');
    }
  }
}
"""
    )


def test_cabin_door_leads_into_a_furnished_room_and_back_to_the_deck():
    _run_ship_scene(
        r"""
function walk(channel, yaw, frames) {
  me.yaw = yaw;
  if (channel === 'keyboard') keys.add('f'); else stick.y = 1;
  for (let i = 0; i < frames; i++) step(0.02);
  keys.clear(); stick.y = 0; step(0);
}
for (const channel of ['keyboard', 'touch']) {
  Object.assign(me, {x: SX, z: -8.4});
  walk(channel, Math.PI, 6);
  assert.equal(interior, CABIN, `${channel}: the cabin door must lead inside`);
  assert.deepEqual([me.x, me.z, me.yaw], [0, 0.8, 0], 'entry must face into the cabin');
  assert(floorAt(me.x, me.z) === 0 && !blocked(me.x, me.z, 0), 'entry must leave the player clear of the furniture');
  mapKey({code: 'KeyM'});
  minimap();
  assert.equal(mapMode, 0, 'the island map must not open inside');
  assert.equal(mapBox, null);
  walk(channel, Math.PI, 8);
  assert.equal(interior, null, `${channel}: the inside door must lead back out`);
  assert.deepEqual([me.x, me.z, me.yaw], [SX, -8.35, 0], 'the exit must face the bow just outside the door');
  const deck = floorAt(me.x, me.z);
  assert(deck > 1.6 && !blocked(me.x, me.z, deck), 'the exit must land on clear deck');
}
for (const x of [SX - 0.6, SX + 0.6]) {
  Object.assign(me, {x, z: -8.4});
  walk('keyboard', Math.PI, 20);
  assert.equal(interior, null, 'walking into the cabin front beside the door must not enter');
  assert(me.z >= -8.75, 'the cabin front must still block walking');
}
Object.assign(me, {x: SX, z: -4});
walk('keyboard', Math.PI, 100);
assert.equal(interior, CABIN, 'a straight walk aft along the deck must reach the cabin door');
interior = CABIN;
for (const [x, z] of [[0, 3.2], [0, 4.3], [1.8, 1.9], [-1.8, 1.3]]) {
  assert(blocked(x, z, 0), `the table, chair, bunk and chest must block walking at ${x},${z}`);
}
for (const [x, z] of [[0, 1.6], [1.6, 4.6], [-1.6, 4.6]]) {
  assert(floorAt(x, z) === 0 && !blocked(x, z, 0), `the aisles must reach the stern windows at ${x},${z}`);
}
assert.equal(floorAt(0, 5.1), null, 'the stern wall must bound the cabin floor');
"""
    )


def test_stair_treads_sit_where_the_walking_lane_puts_your_feet():
    _run_ship_scene(
        r"""
let previous = DECK;
for (const [x0, x1, z0, z1] of STERN_STEPS) {
  const x = (x0 + x1) / 2, z = (z0 + z1) / 2, height = floorAt(x, z);
  const tread = 9 - Math.min(...ship.map(s => hit(s, x, 9, z, 0, -1, 0)));
  assert(Math.abs(tread - height) < 1e-9, `the tread at z ${z} must be at the walking height`);
  assert(Math.abs(height - previous - 0.28) < 1e-9, 'every step must rise by one equal riser');
  previous = height;
}
assert(Math.abs(previous - 4.8) < 1e-9, 'the top step must be level with the stern roof');
"""
    )


def test_ship_interiors_repaint_with_gentle_sway_and_stop_for_reduced_motion():
    _run_ship_scene(
        r"""
Object.assign(ctx, {save() {}, restore() {}, beginPath() {}, rect() {}, clip() {}, fillText() {}});
finishIntro();
let now = 2000;
function tick() {
  dirty = false; layoutDirty = false; probeMs = 0; slow = fast = 0;
  frame(now += 16);
}
for (const [room, place] of [[CABIN, {x: 0, z: 0.8, yaw: 0}], [GUN_DECK, {x: SX, z: 3.45, yaw: Math.PI}]]) {
  crossInto(room, place); step(0);
  const lamp = room.solids.find(s => s.mat === 'l');
  const bounds = lamp.bb.slice();
  for (const yaw of [0, Math.PI / 2, Math.PI, -Math.PI / 2]) {
    me.yaw = yaw; me.pitch = 0.2;
    T = 1; tick();
    assert(paintedLastFrame, 'a stationary ship room must repaint while swaying');
    const first = Array.from(D), firstBasis = cam.u.slice();
    const firstLamp = lamp.bb.slice();
    T = 6; tick();
    assert(Math.abs(roll) < 2 * Math.PI / 180, 'the hull roll must stay gentle');
    assert(Math.abs(roll * 0.25) < Math.PI / 180, 'the room pitch must stay below one degree');
    assert.notDeepEqual(cam.u, firstBasis, 'the stationary view must follow the hull');
    assert.notDeepEqual(Array.from(D), first, 'the room must rock around the player');
    assert.notDeepEqual(lamp.bb, firstLamp, 'the room lantern must swing');
    for (const v of [cam.f, cam.r, cam.u]) assert(Math.abs(Math.hypot(...v) - 1) < 1e-12);
    for (let j = 0; j < rows; j += 5) for (let i = 0; i < cols; i += 5) {
      const h = ((2 * i + 1) / cols - 1) * cam.tanH, v = (1 - (2 * j + 1) / rows) * cam.tanV;
      const ray = cam.f.map((f, k) => f + cam.r[k] * h + cam.u[k] * v);
      const length = Math.hypot(...ray);
      const distance = Math.min(...room.solids.map(s => hit(s, cam.x, cam.y, cam.z, ...ray.map(n => n / length))));
      if (Number.isFinite(distance)) assert(Math.abs(D[j * cols + i] - distance) < 1e-4, 'rolled rays and culling must agree with the complete room');
    }
  }
  reduced.matches = true; dirty = true; frame(now += 16);
  assert.equal(roll, 0);
  assert.deepEqual(lamp.bb, bounds, 'reduced motion must restore the lantern');
  const still = Array.from(D), time = T;
  tick(); tick();
  assert(!paintedLastFrame, 'a stationary reduced-motion room must not repaint');
  assert.deepEqual(Array.from(D), still);
  assert.equal(T, time);
  reduced.matches = false;
  WIND.force = 0; tick();
  assert(roll === 0, 'calm wind must stop the room sway');
  WIND.force = 1;
  crossInto(null, {x: SX, z: -8.35, yaw: 0}); step(0);
  assert.equal(interior, null, 'the room must still exit to the deck');
}
crossInto(HOUSE, {x: 0, z: 0.8, yaw: 0}); step(0);
dirty = true; frame(now += 16); tick();
assert(!paintedLastFrame, 'the house must remain idle');
"""
    )


def test_only_phones_trade_detail_and_never_past_one_and_a_half():
    _run_ship_scene(
        r"""
const slowFrames = () => { for (let i = 0; i < 400; i++) adaptResolution(40, false); measure(); };
const fastFrames = () => { for (let i = 0; i < 2000; i++) adaptResolution(1, false); measure(); };
const base = cellH, baseRows = rows, canvasSize = [canvas.width, canvas.height];
// A desktop keeps every cell and every shadow, outdoors and in rooms, however slow its frames are.
for (const room of [null, HOUSE]) {
  interior = room; shadows = true; scale = 1;
  slowFrames();
  assert(shadows && scale === 1 && cellH === base, 'a desktop must keep full detail on slow frames');
  refreshMs = 1000 / 60; paintedLastFrame = true;
  for (let i = 0; i < 21; i++) adaptResolution(1, roomFrameLate(1000 / 30));
  assert(shadows && scale === 1, 'missed desktop frames must not reduce detail');
}
interior = null;
// A phone turns shadows off first, then grows glyphs up to COARSEST and no further, in any scene.
touchFirst.matches = true;
for (const room of [null, HOUSE]) {
  interior = room; shadows = true; scale = 1; slow = fast = 0;
  for (let i = 0; i < 21; i++) adaptResolution(40, false);
  assert(!shadows && scale === 1, 'shadows must go off before glyphs grow');
  slowFrames();
  assert(scale === COARSEST && cellH > base && cellH <= base * COARSEST + 1, 'slow phone frames must grow glyphs to COARSEST and no further');
  assert.deepEqual([canvas.width, canvas.height], canvasSize, 'adaptive detail must not grow the canvas memory');
  fastFrames();
  assert(scale === 1 && cellH === base && rows === baseRows, 'fast phone frames must shrink glyphs back to the base size');
}
interior = null;
refreshMs = 1000 / 60; paintedLastFrame = true;
const late = roomFrameLate(1000 / 30);
assert(late, 'missed phone frames must count even when render CPU time is low');
shadows = false; slow = 0;
for (let i = 0; i < 21; i++) adaptResolution(1, late);
assert(scale > 1, 'missed phone frames must reduce detail');
// Doors start each scene at the base glyph size.
interior = HOUSE; scale = COARSEST; measure();
crossInto(null, {x: -5, z: 20.6, yaw: 0});
measure();
assert(scale === 1 && cellH === base, 'leaving a grown room must start outdoors at the base glyph size');
touchFirst.matches = false;
"""
    )
