const harbor = globalThis.harbor;

const AREAS = { start: "Start here", deck: "On deck", dock: "On the dock", square: "Harbor square", head: "The headland" };
export const TOUR = [
  ["gangway", "start", "Quick start", "The install command, and setup with your coding agent."],
  ["sign", "deck", "Crewship on GitHub", "The source code, the issues and the README."],
  ["hold", "deck", "Verified toolchain", "Every tool, package and image, pinned by hash."],
  ["bell", "deck", "iMessage", "Reach your agents from Messages."],
  ["lantern", "deck", "Guards", "Block pkill, gate quality and clean up stray containers."],
  ["strongbox", "deck", "Credentials", "How the fleet signs in to GitHub."],
  ["mast", "deck", "omp agents", "Sign-in, model roles, fallbacks and the advisor."],
  ["nest", "deck", "Rex sidebar", "See each agent's current step and why it waits."],
  ["cabin", "deck", "Security", "The password gateway, Tailscale and credentials."],
  ["helm", "deck", "Configuration", "One file describes a whole host."],
  ["spyglass", "deck", "Upgrade to Rex", "Migrate a running fleet safely."],
  ["tender", "dock", "Agent host move", "Move the agents to a new host, with checks."],
  ["lifeboat", "dock", "Migration and recovery", "New-device steps, desktop access and upgrades."],
  ["barrels", "dock", "Capacity and pruners", "Host sizes per lane count, and cleanup timers."],
  ["how", "square", "How this is built", "How the text scene works."],
  ["docsboard", "square", "More docs", "The full feature list."],
  ["mailbox", "square", "Google Workspace", "Use gws with several Google accounts."],
  ["antenna", "square", "Chat clients", "Discord, Slack and iMessage in the terminal."],
  ["office", "square", "Releases", "Every release and what changed in it."],
  ["lighthouse", "head", "Architecture", "How the host, agents and containers fit together."],
];
const ACTIONS = { how: "Read how it works", office: "See the releases", docsboard: "See all features" };

const ICONS = {
  menu: '<path d="M2 4h12M2 8h12M2 12h12"/>',
  pin: '<path d="M8 14.5S3.5 9.6 3.5 6.2a4.5 4.5 0 0 1 9 0C12.5 9.6 8 14.5 8 14.5Z"/><circle cx="8" cy="6.2" r="1.5"/>',
  sound: '<path d="M2 6v4h2.6L8 13V3L4.6 6Z"/><path class="on" d="M10.5 5.6a3.4 3.4 0 0 1 0 4.8M12.4 3.8a6 6 0 0 1 0 8.4"/><path class="off" d="m10.6 6 3.8 4m0-4-3.8 4"/>',
  close: '<path d="m3.5 3.5 9 9m0-9-9 9"/>',
  arrow: '<path d="M8 14V2.5M3.4 7 8 2.4 12.6 7"/>',
  next: '<path d="M2.5 8h10.9M9 3.4 13.6 8 9 12.6"/>',
};
const icon = (name) => `<svg class="ic" viewBox="0 0 16 16" aria-hidden="true">${ICONS[name]}</svg>`;
const escape = (text) => String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

const settle = (el) => Promise.all(el.getAnimations({ subtree: true })
  .filter((a) => a.effect.getComputedTiming().endTime !== Infinity)
  .map((a) => a.finished.catch(() => {})));

const turns = new WeakMap();
function show(el) {
  turns.set(el, {});
  if (el.hidden) { el.hidden = false; el.dataset.state = "closed"; void el.offsetWidth; }
  el.inert = false;
  el.dataset.state = "open";
}
async function hide(el) {
  if (el.hidden || el.dataset.state === "closing") return;
  const turn = {};
  turns.set(el, turn);
  el.inert = true;
  el.dataset.state = "closing";
  await settle(el);
  if (turns.get(el) !== turn) return;
  el.hidden = true;
  el.dataset.state = "closed";
}

function element(html) {
  const template = document.createElement("template");
  template.innerHTML = html.trim();
  return template.content.firstElementChild;
}

if (harbor?.on) {
  const { MAP, STANDS } = await import("./places-map.js");
  harbor.stands = STANDS;

  const stage = document.getElementById("stage");
  const menuButton = document.getElementById("menu-open");
  const soundButton = document.getElementById("sound");
  const explore = document.getElementById("explore");
  const touch = matchMedia("(pointer: coarse)");
  const calm = () => getComputedStyle(document.documentElement).getPropertyValue("--cs-k").trim() === "0";

  const listed = new Map(harbor.places.map((p) => [p.id, p]));
  const places = TOUR.flatMap(([id, area, name, text], n) => {
    const real = listed.get(id);
    if (!real) return [];
    const version = id === "office" && real.title.match(/v\d[\w.]*/)?.[0].slice(1);
    const href = real.href;
    const action = ACTIONS[id] || (new URL(href, location.href).pathname.startsWith("/docs/") ? "Read the guide" : "Open on GitHub");
    return [{ ...real, number: n + 1, area, name, text: version ? `Version ${version} is the latest.` : text, action }];
  });
  const byId = new Map(places.map((p) => [p.id, p]));
  const nextOf = (id) => places[(places.findIndex((p) => p.id === id) + 1) % places.length];

  const mapX = (x) => (x - MAP.origin[0]) * MAP.scale;
  const mapY = (z) => (MAP.origin[1] - z) * MAP.scale;
  function drawMap(big) {
    const layers = [3, 2, 1, 0].map((n) => `<path class="w${n}" d="${MAP.waves[n]}"/>`).join("");
    const pins = places.map((p) => {
      const [x, y, tagX, tagY] = MAP.pins[p.id];
      return big
        ? `<g class="mp" data-id="${p.id}" transform="translate(${tagX} ${tagY})"><g class="tag"><circle r="19"/><text y="6">${p.number}</text></g></g>`
        : `<circle class="dot" cx="${x}" cy="${y}" r="7"/>`;
    }).join("");
    const names = big ? '<g class="names"><text x="96" y="404" transform="rotate(-90 96 404)">Headland path</text><text x="400" y="590">Harbor</text></g>' : "";
    return `<svg class="${big ? "big-map" : "mini-map"}" viewBox="${big ? MAP.view.join(" ") : "60 20 580 590"}" aria-hidden="true">
<path class="sea" d="M-80-80h900v900h-900z"/>${layers}<path class="coast" d="${MAP.coast}"/><path class="grass" d="${MAP.grass}"/><path class="road" d="${MAP.road}"/><path class="tree" d="${MAP.tree}"/><path class="rock" d="${MAP.rock}"/><path class="build" d="${MAP.build}"/><path class="hull" d="${MAP.hull}"/>${names}<path class="trail" d="M0 0"/>${pins}<g class="me"><circle r="${big ? 17 : 24}"/><path d="${big ? "M0-12 9 10 0 5-9 10Z" : "M0-17 12 14 0 7-12 14Z"}"/></g></svg>`;
  }

  const hud = element(`<div class="cs cs-hud">
<div class="cs-pins" aria-hidden="true">${places.map((p) => `<button type="button" tabindex="-1" class="wp" data-go="${p.id}"><b>${p.number}</b><span>${escape(p.name)}</span></button>`).join("")}</div>
<section class="cs-sign" aria-label="Sign" aria-live="polite" hidden data-state="closed"><div class="sg"></div></section>
<p class="here"><span>You are here</span> <b>On the dock</b></p>
<div class="tools" role="group" aria-label="Harbor"></div>
<button type="button" class="mini" data-act="places" aria-label="${places.length} places: open the map and the list">${drawMap(false)}<span>${places.length} places</span></button>
<div class="cs-route" hidden data-state="closed"><i class="prog" aria-hidden="true"><i></i></i><span class="way">${icon("arrow")}</span><span class="rt" role="status"></span><button type="button" data-act="skip">Skip ahead</button><button type="button" data-act="stop">Stop</button></div>
<p class="cs-hint" hidden data-state="closed"><span>${touch.matches ? "Drag to look. Use the left pad to walk. Tap a number to go there." : "Drag to look. Arrow keys walk. Click a number to go there."}</span><button type="button" data-act="hint" aria-label="Hide this hint">${icon("close")}</button></p>
<div class="cs-dim" aria-hidden="true"></div>
</div>`);

  const listing = element(`<dialog class="cs cs-places" aria-labelledby="cs-places-title" data-state="closed">
<div class="pl">
<div class="ph"><h2 id="cs-places-title">Places</h2><button type="button" class="x" data-act="close" aria-label="Close the list of places">${icon("close")}</button></div>
<div class="find"><label for="cs-find">Find a place</label><input id="cs-find" type="search" autocomplete="off" spellcheck="false" placeholder="Type a name" aria-controls="cs-list"></div>
<div class="list" id="cs-list">${Object.entries(AREAS).map(([area, title]) => `<section><div><h3>${title}</h3><ul>${places.filter((p) => p.area === area).map((p) => `<li data-find="${escape(`${p.number} ${p.name} ${p.text} ${p.title}`.toLowerCase())}"><div><button type="button" class="pr" data-go="${p.id}" tabindex="-1"><b>${p.number}</b><span class="t">${escape(p.name)}</span><span class="d">${escape(p.text)}</span></button></div></li>`).join("")}</ul></div></section>`).join("")}<div class="none" data-off="true"><p role="status"></p></div></div>
</div>
<div class="pm">${drawMap(true)}</div>
</dialog>`);

  menuButton.innerHTML = `${icon("menu")}<span>Menu</span>`;
  menuButton.classList.add("tool");
  const placesButton = element(`<button type="button" id="places-open" class="tool" data-act="places" aria-haspopup="dialog">${icon("pin")}<span>Places</span></button>`);
  soundButton.innerHTML = `${icon("sound")}<span>Sound</span>`;
  soundButton.removeAttribute("aria-label");
  soundButton.classList.add("tool");
  hud.querySelector(".tools").append(menuButton, placesButton, soundButton);
  document.getElementById("card").inert = true;
  stage.append(hud);
  document.body.append(listing);

  const $ = (q, el = hud) => el.querySelector(q);
  const $$ = (q, el = hud) => [...el.querySelectorAll(q)];
  const sign = $(".cs-sign"), signBody = $(".sg"), route = $(".cs-route"), hint = $(".cs-hint"), dim = $(".cs-dim");
  const here = $(".here b"), progress = $(".prog i"), arrow = $(".way .ic");
  const search = $("input", listing), none = $(".none", listing), rows = $$("li", listing);
  const arrows = [...$$(".me"), ...$$(".me", listing)], trails = [...$$(".trail"), ...$$(".trail", listing)];
  const pins = $$(".wp");

  let shownSign = null, signTurn = 0, aimed = null, dwell = 0, grace = 0, hold = 0;
  let walking = null, picked = places[0].id, opener = null, hinted = false, stageSize = null;

  const menuUp = () => stage.classList.contains("menu-active");

  async function showSign(id) {
    clearTimeout(grace);
    grace = 0;
    if (shownSign === id) return;
    const place = byId.get(id), next = nextOf(id), turn = ++signTurn;
    shownSign = id;
    const open = !sign.hidden && sign.dataset.state === "open";
    if (open) {
      signBody.dataset.swap = "out";
      await settle(signBody);
      if (turn !== signTurn) return;
    }
    const focused = signBody.contains(document.activeElement);
    show(sign);
    signBody.innerHTML = `<p class="no"><b>${place.number}</b><span>${AREAS[place.area]}</span></p><h2>${escape(place.name)}</h2><p class="tx">${escape(place.text)}</p><div class="acts"><a class="main" target="_blank" rel="noopener" href="${escape(place.href)}">${place.action}</a><button type="button" data-go="${next.id}"><span>Next: ${escape(next.name)}</span>${icon("next")}</button></div>`;
    if (open) {
      signBody.dataset.swap = "in";
      void signBody.offsetWidth;
    }
    delete signBody.dataset.swap;
    hinted = true;
    hide(hint);
    hud.dataset.sign = "";
    if (focused) $(".main", signBody).focus({ preventScroll: true });
    placeSign(harbor.view.marks.find((m) => m.id === id), true);
  }

  function hideSign() {
    shownSign = aimed = null;
    signTurn++;
    clearTimeout(dwell);
    clearTimeout(grace);
    grace = 0;
    delete hud.dataset.sign;
    delete signBody.dataset.swap;
    if (sign.contains(document.activeElement)) stage.focus({ preventScroll: true });
    hide(sign);
  }

  function placeSign(mark, jump) {
    if (sign.hidden || matchMedia("(max-width: 700px), (max-height: 500px)").matches) { sign.style.translate = ""; return; }
    const [width, height] = stageSize, w = sign.offsetWidth, h = sign.offsetHeight, mini = $(".mini"), flag = $(".here");
    const ax = mark ? mark.x : width / 2, ay = mark ? mark.y : height / 2;
    let x = ax + 70;
    if (x + w > width - 20) x = ax - 70 - w;
    x = Math.max(20, Math.min(width - w - 20, x));
    const foot = x + w > width - mini.offsetWidth - 32 ? mini.offsetHeight + 36 : 90;
    const y = Math.max(flag.offsetTop + flag.offsetHeight + 12, Math.min(height - h - foot, ay - h * 0.62));
    const [oldX, oldY] = sign.style.translate.split(" ").map(parseFloat);
    const ease = jump || Number.isNaN(oldX) ? 1 : 0.18;
    sign.style.translate = `${(ease === 1 ? x : oldX + (x - oldX) * ease).toFixed(1)}px ${(ease === 1 ? y : oldY + (y - oldY) * ease).toFixed(1)}px`;
  }

  function endWalk() {
    walking = null;
    if (route.contains(document.activeElement)) stage.focus({ preventScroll: true });
    hide(route);
    for (const trail of trails) trail.setAttribute("d", "M0 0");
  }

  function arrive(id) {
    endWalk();
    aimed = id;
    hold = performance.now() + 900;
    showSign(id);
  }

  function goTo(id) {
    if (listing.open) closePlaces(false);
    if (menuUp()) explore.click();
    stage.focus({ preventScroll: true });
    picked = id;
    hinted = true;
    hide(hint);
    hideSign();
    harbor.walk(id);
    const { to, path } = harbor.player;
    if (!to) {
      harbor.jump(id);
      arrive(id);
      return;
    }
    walking = { id, total: 0, end: path[path.length - 1] };
    show(route);
    $(".rt", route).innerHTML = `Walking to <b>${escape(byId.get(id).name)}</b>`;
    progress.style.transform = "scaleX(0)";
  }

  async function flash(change) {
    if (!calm()) {
      dim.dataset.on = "";
      await settle(dim);
    }
    change();
    delete dim.dataset.on;
  }

  function area({ x, z, room }) {
    if (room) return { house: "Harbor office", cabin: "In the cabin", gundeck: "On the gun deck" }[room];
    if (Math.abs(x + 2.4) < 3.4 && z > -15.5 && z < 13.5) return "On deck";
    return z > 13 ? "Harbor square" : x < -14 ? "The headland" : "On the dock";
  }

  function showWhere(player) {
    const at = area(player);
    if (here.textContent !== at) here.textContent = at;
    hud.toggleAttribute("data-room", !!player.room);
    if (player.room) return;
    const heading = Math.round((player.yaw * 180) / Math.PI);
    for (const me of arrows) me.setAttribute("transform", `translate(${mapX(player.x).toFixed(1)} ${mapY(player.z).toFixed(1)}) rotate(${heading})`);
  }

  function showWay(player) {
    const points = [[player.x, player.z], ...player.path];
    const left = points.slice(1).reduce((sum, p, i) => sum + Math.hypot(p[0] - points[i][0], p[1] - points[i][1]), 0);
    walking.total ||= left;
    progress.style.transform = `scaleX(${Math.max(0, 1 - left / walking.total).toFixed(3)})`;
    const goal = byId.get(walking.id);
    arrow.style.rotate = `${Math.round(((Math.atan2(goal.x - player.x, goal.z - player.z) - player.yaw) * 180) / Math.PI)}deg`;
    const d = `M${points.map(([x, z]) => `${mapX(x).toFixed(0)} ${mapY(z).toFixed(0)}`).join("L")}`;
    for (const trail of trails) trail.setAttribute("d", d);
  }

  function followWalk(player) {
    if (!walking) return;
    if (player.to === walking.id) showWay(player);
    else if (Math.hypot(player.x - walking.end[0], player.z - walking.end[1]) < 0.5) arrive(walking.id);
    else endWalk();
  }

  function placePins(marks) {
    const [width, height] = stageSize;
    const near = marks.filter((m) => byId.has(m.id) && m.distance < 30 && m.x > 14 && m.x < width - 14 && m.y > 14 && m.y < height - 14)
      .sort((a, b) => (b.id === shownSign) - (a.id === shownSign) || a.distance - b.distance);
    const put = new Map();
    for (const mark of near) {
      if (put.size < 8 && ![...put.values()].some((q) => Math.hypot(q.x - mark.x, q.y - mark.y) < 46)) put.set(mark.id, mark);
    }
    for (const pin of pins) {
      const mark = put.get(pin.dataset.go);
      if (mark) pin.style.transform = `translate(${mark.x.toFixed(1)}px, ${mark.y.toFixed(1)}px)`;
      pin.toggleAttribute("data-on", !!mark);
      pin.toggleAttribute("data-now", !!mark && pin.dataset.go === shownSign);
    }
  }

  function aimSign(target) {
    clearTimeout(grace);
    grace = 0;
    if (target !== shownSign && target !== aimed) {
      clearTimeout(dwell);
      dwell = setTimeout(() => !walking && !menuUp() && aimed === target && showSign(target), 180);
    }
    aimed = target;
  }

  function leaveSign() {
    if (aimed !== shownSign) aimed = null;
    const busy = () => sign.matches(":hover, :focus-within");
    if (shownSign && !grace && !busy() && performance.now() > hold) {
      grace = setTimeout(() => { grace = 0; if (!busy()) hideSign(); }, 700);
    }
  }

  function frame() {
    const { target, marks } = harbor.view;
    stageSize = [stage.clientWidth, stage.clientHeight];
    showWhere(harbor.player);
    followWalk(harbor.player);
    placePins(marks);
    if (shownSign) placeSign(marks.find((m) => m.id === shownSign));

    if (!hinted && !menuUp()) {
      hinted = true;
      show(hint);
    }
    if (walking || menuUp()) return;
    if (target && byId.has(target)) aimSign(target);
    else leaveSign();
  }

  const visibleRows = () => rows.filter((li) => !("off" in li.dataset));

  function choose(id, focus) {
    picked = id;
    for (const button of $$(".pr", listing)) {
      const on = button.dataset.go === id;
      button.tabIndex = on ? 0 : -1;
      button.classList.toggle("on", on);
      button.setAttribute("aria-current", on);
      if (on && focus) button.focus({ preventScroll: true });
      if (on && focus !== undefined) button.scrollIntoView({ block: "nearest" });
    }
    for (const pin of $$(".mp", listing)) pin.classList.toggle("on", pin.dataset.id === id);
    const pin = $(`.mp[data-id="${id}"]`, listing);
    pin.parentNode.insertBefore(pin, $(".me", listing));
  }

  function filter() {
    const words = search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
    for (const li of rows) {
      const match = words.every((w) => li.dataset.find.includes(w));
      li.toggleAttribute("data-off", !match);
      li.inert = !match;
    }
    for (const section of $$("section", listing)) section.toggleAttribute("data-off", !$("li:not([data-off])", section));
    const found = visibleRows();
    none.toggleAttribute("data-off", found.length > 0);
    $("p", none).textContent = found.length ? "" : "No place has that name.";
    if (found.length && !found.some((li) => $(".pr", li).dataset.go === picked)) choose($(".pr", found[0]).dataset.go, false);
  }

  function openPlaces(from = document.activeElement) {
    if (listing.open && listing.dataset.state === "open") return;
    opener = from;
    harbor.stop();
    if (walking) endWalk();
    hide(hint);
    search.value = "";
    filter();
    turns.set(listing, {});
    if (!listing.open) listing.showModal();
    void listing.offsetWidth;
    listing.dataset.state = "open";
    choose(picked, true);
  }

  async function closePlaces(restore = true) {
    if (!listing.open) return;
    const turn = {};
    turns.set(listing, turn);
    listing.dataset.state = "closing";
    await settle(listing);
    if (turns.get(listing) !== turn) return;
    listing.close();
    listing.dataset.state = "closed";
    if (!restore) stage.focus({ preventScroll: true });
    else (opener?.isConnected && opener !== document.body ? opener : stage).focus({ preventScroll: true });
  }

  const actions = {
    places: (button) => openPlaces(button),
    close: () => closePlaces(),
    skip: () => {
      const id = walking?.id;
      if (!id) return;
      endWalk();
      flash(() => { harbor.jump(id); arrive(id); });
    },
    stop: () => { harbor.stop(); endWalk(); },
    hint: () => { stage.focus({ preventScroll: true }); hide(hint); },
  };
  for (const root of [hud, listing]) {
    root.addEventListener("click", (e) => {
      const button = e.target.closest("[data-act], [data-go], .mp");
      if (!button || button.closest("[inert]")) return;
      if (button.dataset.act) actions[button.dataset.act](button);
      else goTo(button.dataset.go || button.dataset.id);
    });
  }

  listing.addEventListener("cancel", (e) => { e.preventDefault(); closePlaces(); });
  listing.addEventListener("close", () => { if (listing.dataset.state === "open") { listing.showModal(); closePlaces(); } });
  listing.addEventListener("pointermove", (e) => {
    if (e.pointerType === "touch") return;
    const over = e.target.closest(".pr, .mp");
    const id = over && (over.dataset.go || over.dataset.id);
    if (id && id !== picked) choose(id);
  });
  listing.addEventListener("focusin", (e) => {
    const row = e.target.closest(".pr");
    if (row && row.dataset.go !== picked) choose(row.dataset.go, false);
  });
  search.addEventListener("input", () => {
    filter();
    const first = visibleRows()[0];
    if (first) choose($(".pr", first).dataset.go, false);
  });
  function arrowTo(key, at, count, typing) {
    const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: typing ? undefined : 0, End: typing ? undefined : count - 1 }[key];
    return to === undefined || !count ? undefined : (to + count) % count;
  }

  listing.addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    const typing = e.target === search, ids = visibleRows().map((li) => $(".pr", li).dataset.go);
    const to = arrowTo(e.key, ids.indexOf(picked), ids.length, typing);
    if (e.key === "Escape") closePlaces();
    else if (to !== undefined) choose(ids[to], !typing);
    else if (e.key === "Enter" && typing && ids.length) goTo(picked);
    else if (e.code === "KeyM" && !typing) closePlaces();
    else return;
    e.preventDefault();
  });

  stage.addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.repeat || menuUp()) return;
    if (e.code === "KeyM") openPlaces(stage);
    else if (e.code === "KeyN") goTo(nextOf(shownSign || picked).id);
    else if (e.code === "KeyU") soundButton.click();
    else return;
    e.preventDefault();
  });

  stage.addEventListener("harbor:frame", frame);
  stage.addEventListener("harbor:menu", () => {
    if (walking) endWalk();
    hideSign();
    hide(hint);
  });
  stage.addEventListener("harbor:places", () => openPlaces());
}
