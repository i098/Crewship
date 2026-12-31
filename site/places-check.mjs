// Loads the built page (dist/) in Playwright Chromium with the new look switched on and fails when the
// signs, mini map, places list, walking bar or scene buttons break: keyboard use, the same number in
// every place, an enter and an exit animation (none with reduced motion), accessible names, or parts
// that leave the screen or cover each other. Run site/build.py first.
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "playwright";

const dist = new URL("dist/", import.meta.url);
const browser = await chromium.launch();
const PLACES = ["gangway", "sign", "hold", "bell", "lantern", "strongbox", "mast", "nest", "cabin", "helm", "spyglass",
  "tender", "lifeboat", "barrels", "how", "docsboard", "mailbox", "antenna", "office", "lighthouse"];
const SIZES = {
  computer: { viewport: { width: 1000, height: 625 } },
  "short computer": { viewport: { width: 800, height: 450 } },
  phone: { viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true },
  "phone 500 px high": { viewport: { width: 360, height: 500 }, hasTouch: true, isMobile: true },
  "phone, larger text": { viewport: { width: 390, height: 780 }, hasTouch: true, isMobile: true, text: "125%" },
  "phone 500 px high, larger text": { viewport: { width: 360, height: 500 }, hasTouch: true, isMobile: true, text: "125%" },
};

async function open({ text, ...options }, { on = true } = {}) {
  const context = await browser.newContext(options);
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(`uncaught: ${e.message}`));
  page.on("console", (m) => m.type() === "error" && errors.push(`console: ${m.text()}`));
  await page.route("http://harbor.test/**", async (route) => {
    const path = new URL(route.request().url()).pathname.slice(1) || "index.html";
    const type = { html: "text/html", js: "text/javascript", css: "text/css", woff2: "font/woff2" }[path.split(".").pop()];
    try {
      await route.fulfill({ body: await readFile(new URL(path, dist)), contentType: type });
    } catch {
      await route.fulfill({ status: 404, body: "" });
    }
  });
  if (on) await page.addInitScript(() => { window.harbor = { on: true }; });
  await page.addInitScript(() => {
    window.started = [];
    addEventListener("transitionrun", (e) => window.started.push(e.target), true);
  });
  await page.goto("http://harbor.test/");
  if (options.javaScriptEnabled === false) return { context, page, errors };
  if (text) await page.addStyleTag({ content: `html { font-size: ${text} }` });
  await page.waitForFunction(() => !document.getElementById("explore").disabled);
  await page.evaluate(() => document.getElementById("explore").click());
  if (on) await page.locator(".cs-hud .tools").waitFor();
  await page.waitForFunction(() => !document.getElementById("stage").classList.contains("loading"));
  return { context, page, errors };
}

const focused = (page) => page.evaluate(() => {
  const at = document.activeElement;
  return at.id || at.dataset.go || at.dataset.act || at.textContent.trim();
});
const forget = (page) => page.evaluate(() => { window.started.length = 0; });
const animated = (page, selector) => page.waitForFunction((selector) => window.started.some((el) => el.closest(selector)), selector,
  { timeout: 5000 }).then(() => true, () => false);
const shown = (page, selector) => page.locator(selector).waitFor({ state: "visible" });
const gone = (page, selector) => page.locator(selector).waitFor({ state: "hidden" });
const still = (page, selector) => page.waitForFunction((selector) => !document.querySelector(selector)
  .getAnimations({ subtree: true }).some((a) => a.playState === "running"), selector);

async function inside(page, selectors) {
  const { width, height } = page.viewportSize();
  const boxes = [];
  for (const selector of selectors) {
    await still(page, selector);
    const part = page.locator(selector);
    const box = (await part.isVisible()) && (await part.boundingBox());
    if (!box) continue;
    assert(box.x >= -0.5 && box.y >= -0.5 && box.x + box.width <= width + 0.5 && box.y + box.height <= height + 0.5,
      `${selector} leaves the screen: ${JSON.stringify(box)}`);
    for (const [other, o] of boxes) {
      const covers = box.x < o.x + o.width - 1 && o.x < box.x + box.width - 1 && box.y < o.y + o.height - 1 && o.y < box.y + box.height - 1;
      assert(!covers, `${selector} covers ${other}`);
    }
    boxes.push([selector, box]);
  }
}

async function accessible(page, include) {
  await still(page, include);
  const { violations } = await new AxeBuilder({ page }).include(include).analyze();
  assert.deepEqual(violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target).join(" ")}`), [], `axe in ${include}`);
}

// A walk ends on its own, so the scene's loop is held still while a slow check reads the walking bar.
async function frozen(page, check) {
  await page.evaluate(() => {
    window.realFrame = window.requestAnimationFrame;
    window.requestAnimationFrame = (frame) => { window.heldFrame = frame; return 0; };
  });
  await page.waitForFunction(() => window.heldFrame);
  await check();
  await page.evaluate(() => {
    window.requestAnimationFrame = window.realFrame;
    requestAnimationFrame(window.heldFrame);
    delete window.heldFrame;
  });
}

async function parts(name, options) {
  const { context, page, errors } = await open(options);
  for (const [id, word] of [["menu-open", "Menu"], ["places-open", "Places"], ["sound", "Sound"]]) {
    assert.equal((await page.locator(`.cs-hud #${id}`).innerText()).trim(), word);
    await shown(page, `.cs-hud #${id} span`);
  }
  await inside(page, [".cs-hud .here", ".cs-hud .tools", ".cs-hud .mini", ".cs-hud .cs-hint"]);
  await accessible(page, ".cs-hud");
  await page.evaluate(() => window.harbor.jump("cabin"));
  await shown(page, ".cs-sign");
  await gone(page, ".cs-hint");

  await page.locator("#places-open").focus();
  await forget(page);
  await page.keyboard.press("Enter");
  await shown(page, ".cs-places");
  assert(await animated(page, ".cs-places"), "the list has no enter animation");
  await still(page, ".cs-places");
  await inside(page, [".cs-places"]);
  await accessible(page, ".cs-places");
  const rows = await page.locator(".cs-places .pr").evaluateAll((all) => all.map((b) => [b.dataset.go, b.querySelector("b").textContent]));
  assert.deepEqual(rows.map(([id]) => id), PLACES);
  assert.deepEqual(rows.map(([, n]) => Number(n)), Array.from({ length: 20 }, (_, i) => i + 1));
  assert.equal(await page.locator(".cs-places h3").count(), 5);
  for (const [id, number] of rows) {
    assert.equal(await page.locator(`.cs-places .mp[data-id="${id}"] text`).textContent(), number, `map number of ${id}`);
    assert.equal(await page.locator(`.cs-pins .wp[data-go="${id}"] b`).textContent(), number, `scene number of ${id}`);
  }
  assert.equal(await focused(page), rows[0][0]);
  await page.keyboard.press("ArrowDown");
  assert.equal(await focused(page), rows[1][0]);
  await page.keyboard.press("End");
  assert.equal(await focused(page), rows[19][0]);
  await page.keyboard.press("ArrowDown");
  assert.equal(await focused(page), rows[0][0]);
  await page.keyboard.press("Home");

  await page.locator("#cs-find").fill("zzz");
  await page.getByText("No place has that name.").waitFor();
  await page.locator("#cs-find").fill("config");
  await gone(page, '.cs-places .pr[data-go="gangway"]');
  await shown(page, '.cs-places .pr[data-go="helm"]');

  await forget(page);
  await page.keyboard.press("Escape");
  assert(await animated(page, ".cs-places"), "the list has no exit animation");
  await gone(page, ".cs-places");
  assert.equal(await focused(page), "places-open", "focus did not return to the button");

  await page.locator("#stage").focus();
  await page.keyboard.press("m");
  await shown(page, ".cs-places");
  await page.locator("#cs-find").fill("lighthouse architecture");
  await page.locator("#cs-find").fill("architecture");
  await forget(page);
  await page.locator("#cs-find").press("Enter");
  await shown(page, ".cs-route");
  assert(await animated(page, ".cs-route"), "the walking bar has no enter animation");
  assert.match(await page.locator(".cs-route [role=status]").textContent(), /Walking to Architecture/);
  const start = await page.evaluate(() => window.harbor.player);
  await page.waitForFunction(({ x, z }) => Math.hypot(window.harbor.player.x - x, window.harbor.player.z - z) > 0.3, start);
  await frozen(page, async () => {
    await inside(page, [".cs-hud .here", ".cs-hud .tools", ".cs-hud .mini", ".cs-hud .cs-route"]);
    await accessible(page, ".cs-route");
  });
  await forget(page);
  await page.getByRole("button", { name: "Stop" }).press("Enter");
  assert(await animated(page, ".cs-route"), "the walking bar has no exit animation");
  await gone(page, ".cs-route");
  assert.equal(await page.evaluate(() => window.harbor.player.to), null);

  await page.locator("#places-open").click();
  await page.locator('.cs-places .pr[data-go="helm"]').click();
  await forget(page);
  await page.getByRole("button", { name: "Skip ahead" }).press("Enter");
  await shown(page, ".cs-sign");
  assert(await animated(page, ".cs-sign"), "the sign has no enter animation");
  await still(page, ".cs-sign");
  assert.equal(await page.locator(".cs-sign:visible").count(), 1);
  assert.equal(await page.locator(".cs-sign h2").textContent(), "Configuration");
  assert.equal(await page.locator(".cs-sign .no b").textContent(), "10");
  assert.match(await page.locator(".cs-sign .tx").textContent(), /^[A-Z].*\.$/);
  assert.equal(await page.locator(".cs-sign .main").count(), 1);
  assert.equal(await page.locator(".cs-sign .main").getAttribute("href"),
    await page.evaluate(() => window.harbor.places.find((p) => p.id === "helm").href));
  await inside(page, [".cs-hud .here", ".cs-hud .tools", ".cs-hud .cs-sign"]);
  await inside(page, [".cs-hud .mini", ".cs-hud .cs-sign"]);
  await accessible(page, ".cs-sign");

  await page.locator("#stage").focus();
  await page.keyboard.press("n");
  await shown(page, ".cs-route");
  assert.match(await page.locator(".cs-route [role=status]").textContent(), /Walking to Upgrade to Rex/);
  await page.getByRole("button", { name: "Skip ahead" }).click();
  await page.waitForFunction(() => document.querySelector(".cs-sign h2")?.textContent === "Upgrade to Rex");

  const sound = await page.locator("#sound").getAttribute("aria-pressed");
  await page.locator("#stage").focus();
  await page.keyboard.press("u");
  assert.notEqual(await page.locator("#sound").getAttribute("aria-pressed"), sound);

  await forget(page);
  await page.keyboard.press("Escape");
  assert(await animated(page, ".cs-hud"), "the parts have no exit animation");
  await gone(page, ".cs-hud .tools");

  assert.deepEqual(errors, [], "errors on the page");
  await context.close();
  console.log(`places: ${name} passed`);
}

async function reducedMotion() {
  const { context, page, errors } = await open({ ...SIZES.computer, reducedMotion: "reduce" });
  await forget(page);
  await page.locator("#places-open").click();
  await page.locator('.cs-places .pr[data-go="helm"]').click();
  await shown(page, ".cs-sign");
  await page.locator("#places-open").click();
  await page.keyboard.press("Escape");
  await gone(page, ".cs-places");
  assert.deepEqual(await page.evaluate(() => window.started.filter((el) => el.closest(".cs")).map((el) => el.className.baseVal ?? el.className)),
    [], "reduced motion still animates");
  assert.deepEqual(errors, [], "errors on the page");
  await context.close();
  console.log("places: reduced motion passed");
}

async function withoutTheLook() {
  const plain = await open({ ...SIZES.computer, javaScriptEnabled: false });
  for (const id of PLACES) {
    const link = plain.page.locator(`li[data-spot="${id}"] a`).first();
    assert(await link.isVisible() && await link.getAttribute("href"), `no plain link for ${id}`);
  }
  await plain.context.close();
  const off = await open(SIZES.computer, { on: false });
  assert.equal(await off.page.locator(".cs-hud, .cs-places, #places-open").count(), 0, "parts show with the switch off");
  assert.deepEqual(off.errors, [], "errors on the page");
  await off.context.close();
  console.log("places: plain links and switched off passed");
}

try {
  for (const [name, options] of Object.entries(SIZES)) await parts(name, options);
  await reducedMotion();
  await withoutTheLook();
} finally {
  await browser.close();
}
