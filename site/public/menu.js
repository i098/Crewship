const REPO = "https://github.com/i098/Crewship";

export function panelStack({ settled, focus, emptied }) {
  let stack = [], shown = null, running = false, returnTo = null;
  const top = () => stack.at(-1)?.panel ?? null;

  async function sync() {
    if (running) return;
    running = true;
    let entered = null;
    while (shown !== top()) {
      if (shown) {
        const leaving = shown;
        leaving.dataset.state = "closing";
        await settled(leaving);
        if (leaving === top()) { leaving.dataset.state = "open"; continue; }
        leaving.close();
        shown = entered = null;
      } else {
        shown = entered = top();
        shown.dataset.state = "open";
        shown.showModal();
      }
    }
    running = false;
    const target = returnTo;
    returnTo = null;
    if (target) focus(target);
    else if (entered) focus(entered.querySelector("[autofocus]"));
  }

  return {
    open(panel, opener) {
      if (top() === panel) return;
      stack = [...stack.filter((entry) => entry.panel !== panel), { panel, opener }];
      returnTo = null;
      sync();
    },
    back() {
      if (!stack.length) return;
      returnTo = stack.pop().opener;
      if (!stack.length) emptied();
      sync();
    },
    clear(target = stack[0]?.opener) {
      if (!stack.length) return;
      stack = [];
      returnTo = target;
      emptied();
      sync();
    },
    get top() { return top(); },
  };
}

export function setMenuText(menu, tagline, version) {
  menu.querySelector(".line").textContent = tagline;
  if (version) menu.querySelector('[href="/changelog"] .note').textContent = `Version ${version}`;
}

const row = (i, name, note, attributes) => {
  const tag = attributes.startsWith("href") ? "a" : "button";
  return `<li style="--i:${i}"><${tag} class="row" ${attributes}${tag === "button" ? ' type="button"' : ""}><span class="name">${name}</span><span class="note">${note}</span></${tag}></li>`;
};
const external = (href) => `href="${href}" target="_blank" rel="noopener"`;

const rose = `<svg class="rose" viewBox="-100 -100 200 200" aria-hidden="true">${[[45, 56, 8], [135, 56, 8], [225, 56, 8], [315, 56, 8], [0, 96, 12], [90, 96, 12], [180, 96, 12], [270, 96, 12]].map(([turn, long, wide]) =>
  `<path class="shade" d="M0-${long} ${wide}-${wide} 0 0Z" transform="rotate(${turn})"/><path d="M0-${long}-${wide}-${wide} 0 0Z" transform="rotate(${turn})"/>`).join("")}</svg>`;

const choices = (key, label, note, options) => `<fieldset aria-describedby="cs-${key}-note"><legend>${label}</legend><div class="choices">${options.map(([value, text]) =>
  `<label><input type="radio" name="cs-${key}" data-set="${key}" value="${value}"><span>${text}</span></label>`).join("")}</div><p class="about" id="cs-${key}-note">${note}</p></fieldset>`;

const controls = (kind, rows) => `<dl class="${kind}">${rows.map(([key, does]) => `<div><dt>${key}</dt><dd>${does}</dd></div>`).join("")}</dl>`;

function start() {
  const harbor = window.harbor;
  const byId = (id) => document.getElementById(id);
  const stage = byId("stage");
  const tagline = document.querySelector("#page .tagline").textContent.split(/(?<=\.)\s/)[0];
  const version = document.querySelector('#manifest [data-spot="office"] a')?.textContent.match(/\d+(\.\d+)+/)?.[0];

  const menu = document.createElement("dialog");
  menu.className = "cs cs-panel cs-menu";
  menu.setAttribute("aria-labelledby", "cs-menu-title");
  menu.innerHTML = `${rose}
<header><h2 id="cs-menu-title">Crewship</h2><p class="line"></p></header>
<nav aria-label="Start menu">
<ul>${row(0, "Walk the harbor", "Look around the ship and the dock", 'data-go="walk" autofocus')}${row(1, "Find a place", `All ${harbor.places.length} places on one map`, 'data-go="places"')}</ul>
<ul>${row(2, "Quick start", "Install it on your server", external(`${REPO}#quick-start`))}${row(3, "Docs", "Guides for setup, agents and safety", 'href="/docs"')}${row(4, "What's new", "Every release", 'href="/changelog"')}${row(5, "About", "What it is and who it is for", 'href="/about"')}</ul>
<ul class="small"><li style="--i:6"><button type="button" data-go="settings">Settings</button></li><li style="--i:7"><a ${external(REPO)}>GitHub</a></li></ul>
</nav>`;
  setMenuText(menu, tagline, version);

  const settings = document.createElement("dialog");
  settings.className = "cs cs-panel cs-settings";
  settings.setAttribute("aria-labelledby", "cs-settings-title");
  settings.innerHTML = `<header><h2 id="cs-settings-title">Settings</h2><button type="button" data-go="back" aria-label="Close settings"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m3.5 3.5 9 9m0-9-9 9"/></svg>Close</button></header>
${choices("graphics", "Picture detail", "Low draws bigger letters and saves battery.", [["auto", "Auto"], ["low", "Low"], ["high", "High"]])}
${choices("motion", "Movement", "Less stops the waves and moves you without the walk.", [["system", "Match device"], ["reduce", "Less"], ["full", "Full"]])}
${choices("sound", "Sound", "Waves, wind and gulls.", [["on", "On"], ["off", "Off"]])}
<section aria-labelledby="cs-controls"><h3 id="cs-controls">Controls</h3>
${controls("keys", [["Arrows, W A S D", "Walk, turn"], ["R and F", "Look up, down"], ["Drag", "Look around"], ["Click a number", "Go there"], ["M", "Places"], ["Esc", "Menu"]])}
${controls("touch", [["Left pad", "Walk"], ["Drag", "Look around"], ["Tap a number", "Go there"]])}
</section>
<button type="button" data-go="reset">Put the defaults back</button>
<p class="saved" role="status"></p>`;
  document.body.append(menu, settings);

  const old = { graphics: byId("graphics"), motion: byId("motion"), sound: byId("sound-choice") };
  function read() {
    const now = { graphics: old.graphics.value, motion: old.motion.value, sound: old.sound.checked ? "on" : "off" };
    for (const input of settings.querySelectorAll("input")) input.checked = input.value === now[input.dataset.set];
    settings.querySelector("[autofocus]")?.removeAttribute("autofocus");
    settings.querySelector("input:checked").setAttribute("autofocus", "");
    if (now.motion === "system") delete document.documentElement.dataset.csMotion;
    else document.documentElement.dataset.csMotion = now.motion;
  }
  settings.addEventListener("change", (event) => {
    const { set } = event.target.dataset;
    if (set === "sound") old.sound.checked = event.target.value === "on";
    else old[set].value = event.target.value;
    old[set].dispatchEvent(new Event("change"));
    read();
  });
  const saved = settings.querySelector(".saved"), status = byId("save-status");
  const mirror = () => {
    saved.dataset.on = Boolean(status.textContent);
    if (status.textContent) saved.textContent = status.textContent;
  };
  new MutationObserver(mirror).observe(status, { childList: true });
  mirror();
  read();

  let frozen = false;
  const panels = panelStack({
    settled: (panel) => Promise.all(panel.getAnimations({ subtree: true }).map((animation) => animation.finished.catch(() => {}))),
    focus: (element) => element?.focus({ preventScroll: true }),
    emptied: () => {
      if (!frozen) return;
      frozen = false;
      byId("explore").click();
      menu.querySelector('[data-go="walk"] .name').textContent = "Back to the harbor";
    },
  });
  harbor.panels = panels;

  const actions = {
    walk: () => panels.clear(stage),
    places: (opener) => stage.dispatchEvent(new CustomEvent("harbor:places", { detail: { opener } })),
    settings: (opener) => { read(); panels.open(settings, opener); },
    back: () => panels.back(),
    reset: () => { byId("settings-reset").click(); read(); },
  };
  for (const panel of [menu, settings]) {
    panel.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-go]");
      if (button) actions[button.dataset.go](button);
    });
  }

  menu.addEventListener("keydown", (event) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (!step) return;
    event.preventDefault();
    const items = [...menu.querySelectorAll("nav :is(a, button)")];
    items[(items.indexOf(event.target) + step + items.length) % items.length].focus();
  });

  addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !panels.top) return;
    event.preventDefault();
    event.stopPropagation();
    if (!event.repeat) panels.back();
  }, true);
  addEventListener("cancel", (event) => { if (panels.top) event.preventDefault(); }, true);

  const openMenu = () => {
    frozen = true;
    const active = document.activeElement;
    panels.open(menu, stage.contains(active) ? active : byId("menu-open"));
  };
  stage.addEventListener("harbor:menu", openMenu);
  if (stage.classList.contains("menu-active")) openMenu();
}

if (globalThis.window?.harbor?.on) start();
