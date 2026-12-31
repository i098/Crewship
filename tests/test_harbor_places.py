"""The places the new signs, mini map and list show.

Intent: the accepted crewship.si look plan, part "places": 20 numbered places in five groups, the same
number on the map, the list, the sign and the scene; arriving faces the place, never a blank wall.
"""

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
PUBLIC = ROOT / "site/public"

SCENE = r"""
const fs = require('node:fs'), vm = require('node:vm');
const [harbor, mapFile, tourFile, listed] = process.argv.slice(2);
const load = (file) => import('data:text/javascript,' + encodeURIComponent(fs.readFileSync(file, 'utf8')));
(async () => {
  const { MAP, STANDS } = await load(mapFile), { TOUR } = await load(tourFile);
  const ids = JSON.parse(listed);
  const element = {
    classList: { add() {}, remove() {}, toggle() {} }, focus() {}, addEventListener() {}, replaceChildren() {},
    append() {}, firstElementChild: { style: {} }, clientWidth: 1000, clientHeight: 625, style: { setProperty() {} },
    setAttribute() {}, cloneNode() { return element; }, dispatchEvent() {},
    getBoundingClientRect: () => ({ left: 0, top: 0, right: 0, bottom: 0 }),
    getContext: () => ({ setTransform() {}, fillRect() {}, measureText: () => ({ width: 6 }) }),
  };
  const context = vm.createContext({
    document: { getElementById: () => element, createElement: () => element, querySelector: () => element,
      querySelectorAll: () => ids.map((id) => ({ dataset: { spot: id }, querySelector: () => ({ textContent: id, href: id }) })),
      documentElement: {}, addEventListener() {}, fonts: { load: () => Promise.resolve(), ready: Promise.resolve() } },
    matchMedia: () => ({ matches: false, addEventListener() {} }), getComputedStyle: () => ({ getPropertyValue: () => 'monospace' }),
    Event: class {}, devicePixelRatio: 1, innerWidth: 1000, performance: { now: () => 0 },
    IntersectionObserver: class { observe() {} }, ResizeObserver: class { observe() {} },
    requestAnimationFrame() {}, cancelAnimationFrame() {}, console, addEventListener() {}, removeEventListener() {},
    window: { harbor: { on: true } }, STANDS,
  });
  const probe = `
measure();
window.harbor.stands = STANDS;
const start = [me.x, me.z];
JSON.stringify(Object.fromEntries(ORDER.map((id) => {
  [me.x, me.z] = start; me.eye = floorAt(...start) + 1.6;
  window.harbor.walk(id);
  const end = window.harbor.player.path.at(-1) || null;
  window.harbor.stop();
  window.harbor.jump(id);
  view(0);
  let own = 0, close = 0, total = 0;
  for (let j = 0; j < rows; j++) {
    castRow(j, seenWorld, seenShip);
    for (let i = 0; i < cols; i++) {
      total++;
      if (SP[j * cols + i] === id) own++;
      if (j < rows * 0.7 && D[j * cols + i] < 3) close++;
    }
  }
  const mark = window.harbor.view.marks.find((m) => m.id === id);
  return [id, { end, at: [me.x, me.z], anchor: [anchors[id].x, anchors[id].z], own: own / total, close: close / total,
    mark: mark ? [mark.x / 1000, mark.y / 625] : null }];
})));
`;
  const scene = JSON.parse(vm.runInContext(fs.readFileSync(harbor, 'utf8') + '\n' + probe, context));
  console.log(JSON.stringify({ scene, stands: STANDS, pins: MAP.pins, origin: MAP.origin, scale: MAP.scale,
    tour: TOUR.map(([id, area]) => [id, area]) }));
})();
"""


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    spec = importlib.util.spec_from_file_location("site_build", ROOT / "site/build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    page = (module.build(tmp_path_factory.mktemp("site")) / "index.html").read_text()
    return re.findall(r'data-spot="([a-z]+)"', page)


@pytest.fixture(scope="module")
def places(built):
    files = [str(PUBLIC / name) for name in ("harbor.js", "places-map.js", "places.js")]
    result = subprocess.run(
        ["node", "-", *files, json.dumps(built)], input=SCENE, text=True, capture_output=True
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_every_built_place_is_numbered_once_in_five_groups(built, places):
    ids = [place for place, _ in places["tour"]]
    assert len(ids) == len(set(ids)) == 20
    assert set(ids) == set(built)
    groups = [group for _, group in places["tour"]]
    assert len(set(groups)) == 5
    assert groups == sorted(groups, key=groups.index), "a group's numbers must run together"


def test_the_map_data_matches_the_scene(built, places):
    assert set(places["pins"]) == set(places["stands"]) == set(built)
    (west, north), scale = places["origin"], places["scale"]
    for place, seen in places["scene"].items():
        x, z = seen["anchor"]
        assert places["pins"][place][:2] == pytest.approx([(x - west) * scale, (north - z) * scale], abs=0.51), (
            f"{place} moved: run the map generator"
        )


def test_arriving_at_every_place_faces_it(places):
    wrong = {}
    for place, seen in places["scene"].items():
        stand = places["stands"][place]
        problems = []
        if seen["end"] != stand:
            problems.append(f"the walk ends at {seen['end']}, not {stand}")
        if seen["at"] != stand:
            problems.append("skipping ahead lands elsewhere")
        if not seen["mark"] or not (0.3 < seen["mark"][0] < 0.7 and 0.1 < seen["mark"][1] < 0.9):
            problems.append(f"the place is not in front: {seen['mark']}")
        if not seen["own"]:
            problems.append("none of the place shows")
        if seen["own"] > 0.6:
            problems.append(f"it is a wall filling {seen['own']:.0%} of the view")
        if seen["close"] > 0.2:
            problems.append(f"something within 3 m fills {seen['close']:.0%} of the view")
        if problems:
            wrong[place] = problems
    assert not wrong
