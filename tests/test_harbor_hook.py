"""The hook page elements use to stand in for the scene's own signs, map and start menu.

Intent: the accepted crewship.si look plan, part "base": other scripts get the places, the view, the
player's position, and walk, jump, stop and nearest place; switched on, the scene draws no sign or map
and opens no menu of its own; switched off, it behaves as before.
"""

import json
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]

SCENE = r"""
const fs = require('node:fs'), vm = require('node:vm');
const assert = require('node:assert/strict');
const fired = [];
let modals = 0;
const element = {
  hidden: false, classList: { add() {}, remove() {}, toggle() {} }, focus() {}, addEventListener() {},
  replaceChildren() {}, append() {}, firstElementChild: {style: {}}, clientWidth: 1200, clientHeight: 800,
  style: {setProperty() {}}, offsetParent: null, setAttribute() {}, cloneNode() { return element; },
  dispatchEvent(event) { fired.push(event.type); }, hasPointerCapture: () => false, showModal() { modals++; },
  getBoundingClientRect: () => ({left: 0, top: 0, right: 0, bottom: 0}),
  getContext: () => ({setTransform() {}, fillRect() {}, measureText: () => ({width: 6})}),
};
const listed = ['how', 'spyglass'];
const context = Object.assign(vm.createContext(vm.constants.DONT_CONTEXTIFY), {
  document: {getElementById: () => element, createElement: () => element, querySelector: () => element,
    querySelectorAll: () => listed.map(id => ({
      dataset: {spot: id},
      querySelector: tag => tag === 'a' ? {textContent: id + ' title', href: '/' + id} : element,
    })),
    documentElement: {}, addEventListener() {},
    fonts: { load: () => Promise.resolve(), ready: Promise.resolve() }},
  matchMedia: () => ({matches: false, addEventListener() {}}),
  getComputedStyle: () => ({getPropertyValue: () => 'monospace'}),
  Event: class { constructor(type) { this.type = type; } },
  devicePixelRatio: 1, innerWidth: 1200, performance: {now: () => 0}, setTimeout: run => run(), clearTimeout() {},
  IntersectionObserver: class {observe() {}}, ResizeObserver: class {observe() {}},
  requestAnimationFrame() {}, cancelAnimationFrame() {}, console, assert, fired,
  modals: () => modals, window: JSON.parse(process.argv[4]), addEventListener() {}, removeEventListener() {},
});
vm.runInContext(fs.readFileSync(process.argv[2], 'utf8') + '\nmeasure();\n' + process.argv[3], context);
"""


def run(checks, window):
    result = subprocess.run(
        ["node", "-", str(ROOT / "site/public/harbor.js"), checks, json.dumps(window)],
        input=SCENE,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("window", [{}, {"harbor": {"on": "yes"}}])
def test_hook_is_off_and_the_scene_keeps_its_map_and_menu(window):
    run(
        r"""
assert.equal(window.harbor.on, false);
view(0);
compose();
assert.notEqual(mapBox, null, 'the scene draws its mini map');
openMenu();
assert.equal(modals(), 1, 'the scene opens its own start menu');
assert.equal(mapKey({code: 'KeyM'}), true);
assert.deepEqual([...fired], []);
""",
        window,
    )


def test_switched_on_hook_replaces_the_sign_map_and_menu():
    run(
        r"""
face('how');
jumped = 'how'; moved = true;
view(0);
compose();
assert.equal(signBox, null, 'no sign drawn');
assert.equal(LINE.size, 0, 'no sign leader drawn');
assert.equal(mapBox, null, 'no mini map drawn');
assert.equal(MAPCELLS.size, 0);
assert.equal(window.harbor.view.target, 'how');
assert.equal(mapKey({code: 'KeyM'}), false, 'M is left to the page');
assert.equal(mapMode, 0);
openMenu();
assert.equal(modals(), 0, 'the old start menu stays shut');
assert.deepEqual([...fired], ['harbor:frame', 'harbor:menu']);
""",
        {"harbor": {"on": True}},
    )


def test_hook_reports_places_and_moves_the_player():
    run(
        r"""
const api = window.harbor, plain = (value) => JSON.parse(JSON.stringify(value));
assert.deepEqual(plain(api.places.map(({id, title, href}) => [id, title, href])),
  [['how', 'how title', '/how'], ['spyglass', 'spyglass title', '/spyglass']]);

api.jump('how');
assert.deepEqual([api.player.x, api.player.z], plain(standFor(anchors.how)));
assert.equal(api.nearest(), 'how');
assert.deepEqual(plain(api.view.marks), [], 'no marks before the first frame');
measure();
view(0);
compose();
assert(api.view.marks.some(({id}) => id === 'how'), 'the faced place has a mark on the stage');
const mark = api.view.marks.find(({id}) => id === 'how');
assert(mark.x >= 0 && mark.x <= 1200 && mark.y >= 0 && mark.y <= 800, `mark off the stage: ${mark.x},${mark.y}`);
assert(mark.distance > 0);

api.walk('spyglass');
assert.equal(api.player.to, 'spyglass');
assert(api.player.path.length > 0);
api.stop();
assert.deepEqual([api.player.to, api.player.path.length], [null, 0]);

crossInto(HOUSE, {x: HOUSE.door[0], z: HOUSE.door[1] + 1});
assert.equal(api.player.room, 'house');
assert.equal(api.nearest(), null);
assert.deepEqual(plain(api.view.marks), []);
api.walk('how');
assert.equal(api.player.room, null, 'a walk asked for inside a room leaves it');
assert.deepEqual([api.player.x, api.player.z], plain(standFor(anchors.how)));
""",
        {},
    )
