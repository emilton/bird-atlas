"use strict";

function createBooper(atlasRoot) {
  const scene = document.getElementById("booper");
  const glade = scene.querySelector(".booper-glade");
  const player = document.getElementById("booper-call");
  const perches = Array.from({length: 6}, () => glade.appendChild(document.createElement("div")));
  // The release embeds all playable pairs. The source demo uses its own local sample birds.
  const birds = typeof booperBirds === "undefined"
    ? Object.entries(sample.species).map(([code, bird]) => [code, bird.name, bird.massGrams]) : booperBirds;
  let deck = [];
  let singing = null;
  let stalledAt = 0;
  let timer = null;
  let open = false;
  let previousTitle;
  let requestedFullscreen = false;

  function fullscreen() {
    if (requestedFullscreen) return;
    requestedFullscreen = true;
    const root = document.documentElement;
    if (root.requestFullscreen && document.fullscreenEnabled) {
      root.requestFullscreen({navigationUI: "hide"}).catch(() => {});
    } else if (document.webkitFullscreenEnabled && root.webkitRequestFullscreen) {
      root.webkitRequestFullscreen();
    }
  }

  function depart(button) {
    button.classList.add("leaving");
    button.tabIndex = -1;
    setTimeout(() => button.remove(), 280);
  }

  function finish() {
    if (!singing) return;
    depart(singing);
    singing = null;
    player.pause();
  }

  function sing(button, code) {
    if (button === singing || button.classList.contains("leaving")) return;
    finish();
    singing = button;
    button.classList.add("singing");
    stalledAt = performance.now();
    player.src = atlasRoot + "species/audio/" + code + ".mp3";
    player.play().catch(() => { if (singing === button) finish(); });
  }
  player.addEventListener("ended", () => { if (player.ended) finish(); });
  player.addEventListener("error", () => { if (player.error) finish(); });
  player.addEventListener("timeupdate", () => { stalledAt = performance.now(); });

  function nextBird() {
    if (!deck.length) {
      const visible = new Set(Array.from(glade.querySelectorAll("button"), b => b.dataset.code));
      deck = birds.filter(([code]) => !visible.has(code));
    }
    const index = Math.floor(Math.random() * deck.length);
    return deck.splice(index, 1)[0];
  }

  function arrive(perch) {
    const [code, name, massGrams] = nextBird();
    const button = document.createElement("button");
    button.type = "button";
    button.className = "booper-bird";
    button.dataset.code = code;
    // Start at hummingbird size. Each doubling of mass adds four percentage points.
    const headPercent = 30 + 4 * Math.log2(massGrams / 3);
    button.style.setProperty("--head-size", Math.min(78, Math.max(30, headPercent)) + "%");
    button.dataset.expires = performance.now() + 14000 + Math.random() * 8000;
    button.style.setProperty("--x", (10 + Math.random() * 80) + "%");
    button.style.setProperty("--y", (10 + Math.random() * 80) + "%");
    button.setAttribute("aria-label", "Hear " + name);

    const head = document.createElement("img");
    head.alt = "";
    head.draggable = false;
    head.src = atlasRoot + "species/emoji/" + code + ".png";
    head.addEventListener("error", () => { if (singing === button) finish(); else depart(button); });
    const portrait = document.createElement("span");
    portrait.className = "booper-portrait";
    portrait.append(head);
    const label = document.createElement("span");
    label.className = "booper-name";
    label.textContent = name;
    button.append(portrait, label);
    button.onclick = () => sing(button, code);
    perch.append(button);
  }

  function visit() {
    const now = performance.now();
    if (singing && now - stalledAt > 15000) finish();
    for (const bird of glade.querySelectorAll("button:not(.singing):not(.leaving)")) {
      if (now > Number(bird.dataset.expires) && !bird.matches(":focus-visible")) depart(bird);
    }
    const free = perches.filter(perch => !perch.firstChild);
    if (free.length > perches.length - 3) arrive(free[Math.floor(Math.random() * free.length)]);
  }

  function rest() {
    clearInterval(timer);
    timer = null;
    singing = null;
    player.pause();
    player.removeAttribute("src");
    player.load();
    perches.forEach(perch => perch.replaceChildren());
  }

  function wake() {
    if (!open || document.hidden || timer !== null) return;
    visit();
    timer = setInterval(visit, 850);
  }
  document.addEventListener("visibilitychange", () => {
    if (open) { if (document.hidden) rest(); else wake(); }
  });
  window.addEventListener("pagehide", () => { if (open) rest(); });
  window.addEventListener("pageshow", wake);
  scene.addEventListener("click", fullscreen);
  scene.addEventListener("contextmenu", event => event.preventDefault());

  return {
    fullscreen,
    open() {
      if (open) return;
      open = true;
      previousTitle = document.title;
      document.title = "Booper! · Bird Atlas";
      document.documentElement.classList.add("booper-open");
      scene.focus({preventScroll: true});
      wake();
    },
    close() {
      if (!open) return;
      open = false;
      rest();
      document.title = previousTitle;
      document.documentElement.classList.remove("booper-open");
      if (document.fullscreenElement === document.documentElement) document.exitFullscreen().catch(() => {});
      else if (document.webkitFullscreenElement === document.documentElement) document.webkitExitFullscreen();
      requestedFullscreen = false;
      document.getElementById("booper-nav").focus({preventScroll: true});
    }
  };
}
