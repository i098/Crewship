import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { argv } from "node:process";
import { pathToFileURL } from "node:url";

// Run with the page adapter from chrome-devtools-axi run.
export async function checkMenu(page, origin) {
  await page.open(origin);
  await page.eval(() => {
    localStorage.removeItem("harbor-settings");
    localStorage.removeItem("harbor-sound");
  });
  await page.open(origin);
  await page.wait("#explore:not([disabled])");
  const image = () => page.eval(() => document.querySelector("canvas").toDataURL());
  const focus = () => page.eval(() => document.activeElement.id || document.activeElement.textContent);
  const choose = (id, value) => page.eval(`() => {
    const control = document.getElementById(${JSON.stringify(id)});
    control.value = ${JSON.stringify(value)};
    control.dispatchEvent(new Event("change", { bubbles: true }));
  }`);
  const initial = await image();
  await page.wait(300);
  assert.equal(await image(), initial, "The start view must stay still");
  assert.equal(await page.eval(() => performance.getEntriesByType("resource").some(e => e.name.includes("/audio/"))), false);
  assert.equal(await focus(), "explore");
  await page.press("Escape");
  await page.wait("#menu[open]");
  assert.equal(await focus(), "explore");
  await page.press("Tab");
  assert.equal(await focus(), "GitHub");
  await page.press("Tab");
  assert.equal(await focus(), "About");
  await page.press("Tab");
  assert.equal(await focus(), "Docs");
  await page.press("Tab");
  assert.equal(await focus(), "settings-open");
  await page.press("Enter");
  for (const value of ["low", "high", "auto"]) {
    await choose("graphics", value);
    assert.equal(await page.eval(() => JSON.parse(localStorage.getItem("harbor-settings")).graphics), value);
  }
  for (const value of ["full", "system", "reduce"]) {
    await choose("motion", value);
    assert.equal(await page.eval(() => JSON.parse(localStorage.getItem("harbor-settings")).motion), value);
  }
  await choose("graphics", "low");
  await page.click("#sound-choice");
  assert.equal(await page.eval(() => localStorage.getItem("harbor-sound")), "off");
  await page.press("Escape");
  assert.equal(await focus(), "settings-open");
  await page.open(origin);
  await page.wait("#explore:not([disabled])");
  await page.click("#settings-open");
  assert.deepEqual(await page.eval(() => [document.querySelector("#graphics").value, document.querySelector("#motion").value, document.querySelector("#sound-choice").checked]), ["low", "reduce", false]);
  await page.click("summary");
  assert.equal(await page.eval(() => document.querySelector("details").open), true);
  await page.press("Escape");
  await page.click("#explore");
  assert.equal(await focus(), "stage");
  await page.wait(500);
  const reduced = await image();
  await page.wait(300);
  assert.equal(await image(), reduced, "Reduced motion must stop idle animation");
  await page.eval(() => document.querySelector("#stage").dispatchEvent(new KeyboardEvent("keydown", { code: "KeyW", key: "w", bubbles: true })));
  await page.click("#menu-open");
  await page.click("#explore");
  await page.wait(500);
  const stopped = await image();
  await page.wait(300);
  assert.equal(await image(), stopped, "Opening the menu must release held movement");
  await page.press("m");
  assert.equal(await page.eval(() => document.querySelector("#stage").classList.contains("mapping")), true);
  await page.press("Escape");
  assert.equal(await page.eval(() => document.querySelector("#menu").open), false);
  await page.press("Escape");
  assert.equal(await page.eval(() => document.querySelector("#menu").open), true);
  await page.click("#settings-open");
  await page.click("#settings-reset");
  assert.deepEqual(await page.eval(() => [document.querySelector("#graphics").value, document.querySelector("#motion").value, document.querySelector("#sound-choice").checked]), ["auto", "system", true]);
  await page.press("Escape");
  await page.click("#explore");
  await page.click("#menu-open");
  assert.equal(await page.eval(() => document.querySelector("#menu").open), true);
  await page.click("#settings-open");
  await page.eval(() => {
    const setItem = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key === "harbor-settings" && JSON.parse(value).graphics === "high") throw new DOMException("Full", "QuotaExceededError");
      return setItem.call(this, key, value);
    };
  });
  await choose("graphics", "high");
  assert.match(await page.eval(() => document.querySelector("#save-status").textContent), /cannot be saved/);
  await choose("graphics", "low");
  assert.equal(await page.eval(() => document.querySelector("#save-status").textContent), "");
  assert.equal(await page.eval(() => JSON.parse(localStorage.getItem("harbor-settings")).graphics), "low");
  await page.press("Escape");
  await page.click("#menu a[href='/about']");
  assert.equal(await page.eval(() => location.pathname), "/about");
  await page.open(origin);
  await page.wait("#explore:not([disabled])");
  await page.click("#menu a[href='https://github.com/i098/Crewship']");
  assert.equal(await page.eval(() => location.href.split(/[?#]/)[0]), "https://github.com/i098/Crewship");
  await page.open(origin);
  await page.wait("#explore:not([disabled])");
  return "Menu, all preferences, reload, motion, Escape, focus, links, and blocked writes passed";
}

const OPENERS = { menu: "Menu", settings: "Settings", places: "Places" };
const MOVES = [...Object.keys(OPENERS), "escape", "clear", "animationEnds"];

export async function checkPanels(depth = 7, file = new URL("public/menu.js", import.meta.url)) {
  const { panelStack } = await import(`data:text/javascript,${encodeURIComponent(await readFile(file, "utf8"))}`);
  const rest = async () => { for (let i = 0; i < 6; i++) await null; };
  let cases = 0;
  async function run(moves) {
    const open = new Set();
    let focused = null, finish = null, model = [], returns = null, most = 0;
    const panels = Object.fromEntries(Object.keys(OPENERS).map((name) => [name, {
      name, dataset: {}, querySelector: () => `first control of ${name}`,
      showModal() { open.add(this); most = Math.max(most, open.size); },
      close() { open.delete(this); },
    }]));
    const stack = panelStack({
      settled: () => new Promise((resolve) => { finish = resolve; }),
      focus: (element) => { focused = element; },
      emptied: () => {},
    });
    const settle = async () => {
      await rest();
      while (finish) { const end = finish; finish = null; end(); await rest(); }
    };
    for (const move of moves) {
      if (move === "escape") {
        returns = model.at(-1)?.opener ?? returns;
        model = model.slice(0, -1);
        stack.back();
      } else if (move === "clear") {
        returns = model[0]?.opener ?? returns;
        model = [];
        stack.clear();
      } else if (move === "animationEnds") {
        const end = finish;
        finish = null;
        end?.();
      } else {
        if (model.at(-1)?.name !== move) {
          model = [...model.filter((entry) => entry.name !== move), { name: move, opener: OPENERS[move] }];
          returns = null;
        }
        stack.open(panels[move], OPENERS[move]);
      }
      await rest();
      assert(most <= 1, `${moves}: ${most} panels open at once`);
    }
    await settle();
    assert(most <= 1, `${moves}: ${most} panels open at once`);
    const top = model.at(-1)?.name ?? null;
    assert.deepEqual([...open].map((panel) => panel.name), top ? [top] : [], `${moves}: wrong panel open`);
    assert.equal(stack.top?.name ?? null, top, `${moves}: Escape would close the wrong panel`);
    if (returns) assert.equal(focused, returns, `${moves}: focus not back on the opener`);
    cases++;
  }
  async function every(moves) {
    if (moves.length === depth) return run(moves);
    for (const move of MOVES) await every([...moves, move]);
  }
  await every([]);
  return `Panel rule held in all ${cases} orders of ${depth} moves`;
}

export async function checkNewMenu(browser, origin, { width, height, fontScale = 1, motion = "no-preference", touch = false }) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: motion, hasTouch: touch, isMobile: touch });
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.addInitScript((scale) => {
    window.harbor = { on: true };
    if (scale !== 1) document.addEventListener("DOMContentLoaded", () => { document.documentElement.style.fontSize = `${scale * 100}%`; });
  }, fontScale);
  await page.goto(origin);
  const panel = () => page.evaluate(() => [...document.querySelectorAll("dialog[open]")].map((d) => d.querySelector("h2").textContent));
  const focus = () => page.evaluate(() => {
    const at = document.activeElement;
    return at.id || at.value || at.querySelector(".name")?.textContent || at.textContent.trim();
  });
  const settledOn = async (name) => {
    await page.waitForFunction((title) => {
      const open = [...document.querySelectorAll("dialog[open]")];
      return (open[0]?.querySelector("h2").textContent ?? null) === title && !document.getAnimations().some((a) => a.effect.target.closest("dialog"));
    }, name);
  };
  await page.locator(".cs-menu[open]").waitFor();
  await settledOn("Crewship");
  assert.equal(await focus(), "Walk the harbor");
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll(".cs-menu nav .name, .cs-menu .small li")].map((e) => e.textContent)),
    ["Walk the harbor", "Find a place", "Quick start", "Docs", "What's new", "About", "Settings", "GitHub"]);
  const links = await page.evaluate(() => [...document.querySelectorAll(".cs-menu a")].map((a) => a.getAttribute("href")));
  assert.equal(new Set(links).size, links.length, `a link shows twice: ${links}`);
  assert.equal(await page.locator(".cs-menu .line").textContent(), "Run many coding agents in parallel on your own server.");
  const hidden = await page.evaluate(() => [...document.querySelectorAll(".cs-menu .row, .cs-menu .small li")].filter((e) => {
    const box = e.getBoundingClientRect();
    return box.top < 0 || box.bottom > innerHeight || box.right > innerWidth;
  }).map((e) => e.textContent));
  if (fontScale === 1) assert.deepEqual(hidden, [], "every start menu row shows without scrolling");
  const cut = () => page.evaluate(() => [...document.querySelectorAll("dialog[open] *:not(.rose, .rose *)")].filter((e) => {
    const box = e.getBoundingClientRect(), panel = e.closest("dialog").getBoundingClientRect();
    return box.width && (box.left < panel.left - 1 || box.right > panel.right + 1);
  }).map((e) => e.textContent));
  assert.deepEqual(await cut(), [], "nothing is cut off at the side");

  for (const [key, row] of [["ArrowDown", "Find a place"], ["ArrowUp", "Walk the harbor"], ["ArrowUp", "GitHub"], ["ArrowDown", "Walk the harbor"]]) {
    await page.keyboard.press(key);
    assert.equal(await focus(), row, `${key} moves along the start menu and wraps, as in the approved preview`);
  }

  for (let step = 0; step < 6; step++) await page.keyboard.press("Tab");
  assert.equal(await focus(), "Settings");
  await page.evaluate(() => {
    window.moved = new Set();
    addEventListener("transitionrun", (event) => { if (event.target.matches(".cs-panel")) window.moved.add(event.target.className); }, true);
  });
  await page.keyboard.press("Enter");
  await settledOn("Settings");
  assert.deepEqual(await panel(), ["Settings"]);
  assert.deepEqual(await page.evaluate(() => [...window.moved].sort()),
    motion === "reduce" ? [] : ["cs cs-panel cs-menu", "cs cs-panel cs-settings"], "the menu leaves and settings enters");
  assert.equal(await focus(), "auto");
  assert.deepEqual(await cut(), [], "nothing is cut off at the side");
  await page.keyboard.press("ArrowRight");
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem("harbor-settings")).graphics), "low");
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowRight");
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem("harbor-settings")).motion), "reduce");
  assert.equal(await page.evaluate(() => getComputedStyle(document.documentElement).getPropertyValue("--cs-k").trim()), "0");
  await page.keyboard.press("Tab");
  await page.keyboard.press("ArrowRight");
  assert.equal(await page.evaluate(() => localStorage.getItem("harbor-sound")), "off");
  await page.locator('[data-go="reset"]').click();
  assert.deepEqual(await page.locator(".cs-settings input:checked").evaluateAll((all) => all.map((i) => i.value)), ["auto", "system", "on"]);
  await page.keyboard.press("Escape");
  await settledOn("Crewship");
  assert.equal(await focus(), "Settings");

  await page.keyboard.press("Escape");
  await settledOn(null);
  assert.equal(await focus(), "menu-open");
  await page.locator("#menu-open").press("Enter");
  await settledOn("Crewship");
  assert.equal(await page.locator(".cs-menu .row .name").first().textContent(), "Back to the harbor");
  await page.keyboard.press("Enter");
  await settledOn(null);
  assert.equal(await focus(), "stage");
  await page.keyboard.press("Escape");
  await settledOn("Crewship");
  await page.keyboard.press("Escape");
  await settledOn(null);
  assert.equal(await focus(), "stage");

  await page.keyboard.press("Escape");
  await settledOn("Crewship");
  const before = await page.evaluate(() => {
    const { x, z } = window.harbor.player;
    window.harbor.panels.clear();
    window.harbor.walk("lighthouse");
    return [x, z];
  });
  await settledOn(null);
  await page.waitForTimeout(300);
  const after = await page.evaluate(() => [window.harbor.player.x, window.harbor.player.z]);
  assert.notDeepEqual(after, before, "a walk asked for as the panels close still happens");
  assert.deepEqual(errors, []);
  await context.close();
}

export async function checkMenuText() {
  const { setMenuText } = await import(`data:text/javascript,${encodeURIComponent(await readFile(new URL("public/menu.js", import.meta.url), "utf8"))}`);
  const writes = {};
  const menu = {
    innerHTML: "built",
    querySelector(selector) {
      return { set textContent(value) { writes[selector] = value; } };
    },
  };
  const tagline = 'Run <img src=x onerror="fail()"> many agents.';
  setMenuText(menu, tagline, "9.9.9");
  assert.equal(writes[".line"], tagline);
  assert.equal(writes['[href="/changelog"] .note'], "Version 9.9.9");
  assert.equal(menu.innerHTML, "built");
  delete writes['[href="/changelog"] .note'];
  setMenuText(menu, tagline, undefined);
  assert.equal(writes[".line"], tagline);
  assert.equal('[href="/changelog"] .note' in writes, false);
  return "Menu text is set with textContent, not HTML";
}

if (argv[1] && import.meta.url === pathToFileURL(argv[1]).href) {
  console.log(await checkPanels());
  console.log(await checkMenuText());
  if (argv[2]) {
    const { chromium, webkit } = await import("playwright");
    for (const engine of [chromium, webkit]) {
      const browser = await engine.launch();
      for (const [name, options] of [
        ["computer", { width: 1440, height: 900 }],
        ["phone", { width: 390, height: 844, touch: true }],
        ["short phone", { width: 390, height: 500, touch: true }],
        ["phone sideways", { width: 874, height: 402, touch: true }],
        ["larger text", { width: 1000, height: 700, fontScale: 1.5 }],
        ["larger text phone", { width: 320, height: 640, fontScale: 1.5, touch: true }],
        ["reduced motion", { width: 1440, height: 900, motion: "reduce" }],
      ]) {
        await checkNewMenu(browser, argv[2], options);
        console.log(`${engine.name()} ${name}: passed`);
      }
      await browser.close();
    }
  }
}
