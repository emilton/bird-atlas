"use strict";

// Retain the original fragment so existing bookmarks still open the game.
function createBooper(atlasRoot) {
  const scene = document.getElementById("booper");
  const glade = scene.querySelector(".booper-glade");
  const message = scene.querySelector(".booper-message");
  const player = document.getElementById("booper-call");
  const listen = document.getElementById("calling-listen");
  const next = document.getElementById("calling-next");
  const birds = typeof booperBirds === "undefined"
    ? Object.entries(sample.species).map(([code, bird]) => [code, bird.name, bird.massGrams]) : booperBirds;
  let open = false;
  let answer = null;
  let solved = false;
  let previousTitle;
  let previousHash = "#station/day";
  let audioVersion = 0;
  let nextTimer;
  let upcoming;

  function cancelNext() {
    clearTimeout(nextTimer);
    next.textContent = "Next bird";
  }
  function advance() {
    round(true);
    listen.focus({preventScroll: true});
  }
  function scheduleNext() {
    cancelNext();
    if (!open || !solved || document.hidden) return;
    const deadline = Date.now() + 2000;
    function tick() {
      if (!open || document.hidden) return;
      const remaining = deadline - Date.now();
      if (remaining <= 0) { advance(); return; }
      next.textContent = "Next bird (" + Math.ceil(remaining / 1000) + ")";
      nextTimer = setTimeout(tick, Math.min(1000, remaining));
    }
    tick();
  }

  function stop() {
    audioVersion++;
    player.pause();
    listen.textContent = "Listen again";
  }
  async function play() {
    if (!open || !answer || document.hidden) return;
    stop();
    const version = audioVersion;
    player.currentTime = 0;
    try {
      await player.play();
      if (version !== audioVersion) return;
      listen.textContent = "Replay the call";
    } catch (error) {
      if (version === audioVersion && error.name !== "AbortError") {
        listen.textContent = "Listen to the call";
        message.textContent = error.name === "NotAllowedError" ?
          "Tap Listen to start the call, then choose a bird." : "This recording could not play. Try Listen again.";
      }
    }
  }
  function shuffled(items) {
    const copy = [...items];
    for (let i = copy.length - 1; i > 0; i--) {
      const j = Math.floor(Math.random() * (i + 1));
      [copy[i], copy[j]] = [copy[j], copy[i]];
    }
    return copy;
  }
  function prepareRound() {
    const pool = birds.filter(([code]) => code !== answer?.[0]);
    const choices = shuffled(pool.length >= 4 ? pool : birds).slice(0, 4);
    const portraits = choices.map(([code]) => {
      const image = new Image(256, 256);
      image.decoding = "async";
      image.src = atlasRoot + "species/emoji/" + code + ".png";
      image.decode?.().catch(() => {});
      return image;
    });
    return {choices, portraits};
  }
  function round(autoplay = false) {
    cancelNext();
    stop();
    const {choices, portraits} = upcoming || prepareRound();
    upcoming = null;
    if (choices.length < 4) {
      message.textContent = "Four bird recordings are needed to play.";
      listen.disabled = true;
      return;
    }
    answer = choices[Math.floor(Math.random() * choices.length)];
    solved = false;
    message.textContent = "Listen to the call, then choose a bird.";
    listen.textContent = "Listen to the call";
    player.src = atlasRoot + "species/audio/" + answer[0] + ".mp3";
    glade.replaceChildren(...choices.map(([code, name, mass], index) => {
      const perch = document.createElement("div");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "booper-bird";
      button.dataset.code = code;
      button.setAttribute("aria-label", name);
      const portrait = document.createElement("span");
      portrait.className = "booper-portrait";
      const head = portraits[index];
      head.alt = "";
      head.draggable = false;
      head.style.width = Math.min(94, Math.max(70, 70 + 2 * Math.log2((mass || 30) / 3))) + "%";
      portrait.append(head);
      const label = document.createElement("span");
      label.className = "booper-name";
      label.textContent = name;
      const labelSlot = document.createElement("span");
      labelSlot.className = "booper-label";
      labelSlot.append(label);
      button.append(portrait, labelSlot);
      button.onclick = () => {
        if (solved || button.getAttribute("aria-disabled") === "true") return;
        if (code !== answer[0]) {
          const cloud = document.createElement("span");
          cloud.className = "calling-cloud";
          cloud.setAttribute("aria-hidden", "true");
          for (const [x, y, size, turn, delay] of [
            [-42, -46, 56, -14, 0], [28, -58, 50, 18, 20],
            [68, -22, 54, 32, 10], [58, 38, 58, -16, 35],
            [12, 70, 52, 22, 45], [-48, 54, 56, -28, 15],
            [-74, 2, 52, 14, 30], [-10, -4, 74, -10, 0]
          ]) {
            const puff = document.createElement("span");
            puff.style.cssText = `--x:${x}%;--y:${y}%;--size:${size}%;--turn:${turn}deg;--delay:${delay}ms`;
            cloud.append(puff);
          }
          let remainingPuffs = cloud.childElementCount;
          cloud.addEventListener("animationend", () => { if (--remainingPuffs === 0) cloud.remove(); });
          portrait.append(cloud);
          button.classList.add("calling-tried");
          button.setAttribute("aria-disabled", "true");
          button.tabIndex = -1;
          message.textContent = "Try another bird. You can listen again!";
          if (document.activeElement === button)
            glade.querySelector('button:not([aria-disabled="true"])')?.focus({preventScroll: true});
          return;
        }
        solved = true;
        // Let the current call continue through the two-second answer reveal.
        if (player.paused || player.ended) play();
        button.classList.add("calling-correct");
        message.textContent = "That’s right! It’s the " + name + ".";
        for (const choice of glade.querySelectorAll("button")) choice.setAttribute("aria-disabled", "true");
        next.focus({preventScroll: true});
        scheduleNext();
      };
      perch.append(button);
      return perch;
    }));
    if (autoplay) play();
    upcoming = prepareRound();
  }
  function fullscreen() {
    const root = document.documentElement;
    if (root.requestFullscreen && document.fullscreenEnabled && !document.fullscreenElement)
      root.requestFullscreen({navigationUI: "hide"}).catch(() => {});
  }
  listen.onclick = play;
  next.onclick = advance;
  document.getElementById("calling-exit").onclick = () => { cancelNext(); location.hash = previousHash; };
  player.addEventListener("ended", () => {
    if (open && solved && !document.hidden) play();
    else stop();
  });
  player.addEventListener("error", () => {
    stop();
    if (open) message.textContent = "This recording could not load. Try Listen again.";
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { stop(); cancelNext(); }
    else scheduleNext();
  });
  window.addEventListener("pagehide", () => { stop(); cancelNext(); });
  window.addEventListener("hashchange", event => {
    const oldHash = new URL(event.oldURL).hash;
    if (location.hash === "#booper" && oldHash && oldHash !== "#booper") previousHash = oldHash;
  });
  return {
    fullscreen,
    open() {
      if (open) return;
      open = true;
      previousTitle = document.title;
      previousHash = typeof currentViewHash === "function" && station ? currentViewHash() :
        document.body.dataset.source === "station" ? "#station/day" : "#chicago/day";
      document.title = "Who’s Calling? · Bird Atlas";
      document.documentElement.classList.add("booper-open");
      scene.focus({preventScroll: true});
      round(true);
    },
    close() {
      if (!open) return;
      open = false;
      cancelNext();
      stop();
      player.removeAttribute("src");
      player.load();
      document.title = previousTitle;
      document.documentElement.classList.remove("booper-open");
      window.dispatchEvent(new Event("bird-atlas-game-closed"));
      if (document.fullscreenElement === document.documentElement) document.exitFullscreen().catch(() => {});
      document.getElementById("booper-nav")?.focus({preventScroll: true});
    }
  };
}
