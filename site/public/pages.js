const all = (selector, root = document) => [...root.querySelectorAll(selector)];
const count = document.querySelector("output");

function swap(apply) {
  if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(apply).ready.catch(() => {});
  else apply();
}

document.querySelector(".find input")?.addEventListener("input", ({ target }) => {
  const words = target.value.toLowerCase().split(/\s+/);
  let shown = 0;
  for (const group of all(".group")) {
    const guides = all("li", group);
    for (const guide of guides) guide.inert = !words.every((word) => guide.dataset.find.includes(word));
    const left = guides.filter((guide) => !guide.inert).length;
    group.querySelector("h2 span").textContent = left;
    group.inert = !left;
    shown += left;
  }
  document.querySelector(".none").hidden = shown > 0;
  count.textContent = shown === 1 ? "1 guide" : `${shown} guides`;
});

function pressTab(target) {
  for (const tab of all(".tabs button")) tab.setAttribute("aria-pressed", tab === target);
}

function showKind(kind) {
  for (const section of all(".notes section")) section.hidden = kind !== "all" && section.dataset.kind !== kind;
}

function showReleases() {
  const releases = all(".release");
  all(".side li").forEach((link, index) => {
    link.hidden = releases[index].hidden = !releases[index].querySelector("section:not([hidden])");
  });
  return releases;
}

function openShown(releases) {
  const shown = releases.filter((release) => !release.hidden);
  if (shown.length && !shown.some((release) => release.open)) shown[0].open = true;
  return shown;
}

function showCount(shown) {
  const changes = all(".release:not([hidden]) section:not([hidden]) li").length;
  count.textContent = `${changes} changes in ${shown.length} versions`;
}

document.querySelector(".tabs")?.addEventListener("click", ({ target }) => {
  const { kind } = target.dataset;
  if (!kind) return;
  swap(() => {
    pressTab(target);
    showKind(kind);
    showCount(openShown(showReleases()));
  });
});
