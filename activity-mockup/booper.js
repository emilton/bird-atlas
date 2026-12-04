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
  let effectsContext, effectsOutput, poofBuffer;
  const effectVoices = new Map();

  function releaseEffect(source) {
    const nodes = effectVoices.get(source);
    if (!nodes) return;
    effectVoices.delete(source);
    for (const node of nodes) node.disconnect();
  }
  function stopEffects(suspend = false) {
    for (const source of [...effectVoices.keys()]) {
      try { source.stop(); } catch {}
      releaseEffect(source);
    }
    if (suspend && effectsContext?.state === "running") effectsContext.suspend().catch(() => {});
  }
  function effectVoice(source, nodes, start, end) {
    effectVoices.set(source, [source, ...nodes]);
    source.onended = () => releaseEffect(source);
    source.start(start);
    source.stop(end);
  }
  function playFeedback(correct) {
    if (!open || document.hidden) return;
    const AudioContext = window.AudioContext || window.webkitAudioContext;
    if (!AudioContext) return;
    try {
      if (!effectsContext || effectsContext.state === "closed") {
        effectsContext = new AudioContext({latencyHint: "interactive"});
        effectsOutput = effectsContext.createGain();
        effectsOutput.gain.value = .35;
        effectsOutput.connect(effectsContext.destination);
        poofBuffer = null;
      }
      // This runs in the answer click so Safari can enable sound immediately.
      effectsContext.resume().catch(() => {});
      stopEffects();
      const now = effectsContext.currentTime + .005;
      if (correct) {
        // A brief, gently staggered cluster of metallic windchime tones.
        for (const [index, frequency] of [1046.5, 1568, 2093, 2637].entries()) {
          const start = now + index * .055;
          for (const [ratio, level, decay] of [[1, .18, .48], [2.76, .045, .28], [4.07, .015, .18]]) {
            const tone = effectsContext.createOscillator(), envelope = effectsContext.createGain();
            tone.type = "sine";
            tone.frequency.setValueAtTime(frequency * ratio, start);
            envelope.gain.setValueAtTime(.0001, start);
            envelope.gain.linearRampToValueAtTime(level, start + .004);
            envelope.gain.exponentialRampToValueAtTime(.0001, start + decay);
            tone.connect(envelope);
            envelope.connect(effectsOutput);
            effectVoice(tone, [envelope], start, start + decay + .015);
          }
        }
      } else {
        // A soft puff of filtered air, with no buzzer or harsh impact.
        if (!poofBuffer) {
          poofBuffer = effectsContext.createBuffer(1, Math.ceil(effectsContext.sampleRate * .18), effectsContext.sampleRate);
          const samples = poofBuffer.getChannelData(0);
          for (let i = 0; i < samples.length; i++) samples[i] = Math.random() * 2 - 1;
        }
        const air = effectsContext.createBufferSource(), filter = effectsContext.createBiquadFilter();
        const envelope = effectsContext.createGain();
        air.buffer = poofBuffer;
        filter.type = "lowpass";
        filter.Q.value = .7;
        filter.frequency.setValueAtTime(1600, now);
        filter.frequency.exponentialRampToValueAtTime(260, now + .17);
        envelope.gain.setValueAtTime(.0001, now);
        envelope.gain.linearRampToValueAtTime(.55, now + .012);
        envelope.gain.exponentialRampToValueAtTime(.0001, now + .18);
        air.connect(filter);
        filter.connect(envelope);
        envelope.connect(effectsOutput);
        effectVoice(air, [filter, envelope], now, now + .185);
      }
    } catch {
      // Feedback audio is optional; a browser/audio failure must not stop play.
      stopEffects();
    }
  }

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
    listen.textContent = "Play call again";
  }
  async function play() {
    if (!open || !answer || document.hidden) return;
    stop();
    const version = audioVersion;
    player.currentTime = 0;
    try {
      await player.play();
      if (version !== audioVersion) return;
      listen.textContent = "Play call again";
    } catch (error) {
      if (version === audioVersion && error.name !== "AbortError") {
        listen.textContent = "Play call again";
        message.textContent = error.name === "NotAllowedError" ?
          "Select Play call again to start the call, then choose a bird." : "This recording could not play. Select Play call again to retry.";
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
  function prepareRound(prefetch = false) {
    const pool = birds.filter(([code]) => code !== answer?.[0]);
    const choices = shuffled(pool.length >= 4 ? pool : birds).slice(0, 4);
    const portraits = choices.map(([code]) => {
      const image = new Image(256, 256);
      image.decoding = "async";
      image.fetchPriority = prefetch ? "low" : "auto";
      image.src = atlasRoot + "species/emoji/" + code + ".png";
      image.decode?.().catch(() => {});
      return image;
    });
    return {choices, portraits};
  }
  function round(autoplay = false) {
    cancelNext();
    stop();
    stopEffects();
    const {choices, portraits} = upcoming || prepareRound();
    upcoming = null;
    for (const image of portraits) image.fetchPriority = "auto";
    if (choices.length < 4) {
      message.textContent = "Four bird recordings are needed to play.";
      listen.disabled = true;
      return;
    }
    answer = choices[Math.floor(Math.random() * choices.length)];
    solved = false;
    message.textContent = "Listen to the call, then choose a bird.";
    listen.textContent = "Play call again";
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
        playFeedback(code === answer[0]);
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
          message.textContent = "Try another bird. You can play the call again!";
          if (document.activeElement === button)
            glade.querySelector('button:not([aria-disabled="true"])')?.focus({preventScroll: true});
          return;
        }
        solved = true;
        // Only warm the next round once the player has answered this one.
        upcoming = prepareRound(true);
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
    if (open) message.textContent = "This recording could not load. Select Play call again to retry.";
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { stop(); stopEffects(true); cancelNext(); }
    else scheduleNext();
  });
  window.addEventListener("pagehide", () => { stop(); stopEffects(true); cancelNext(); });
  window.addEventListener("hashchange", event => {
    const oldHash = new URL(event.oldURL).hash;
    if (location.hash === "#booper" && oldHash && oldHash !== "#booper") previousHash = oldHash;
  });
  return {
    fullscreen,
    prepare() {
      if (!open && !upcoming && !document.hidden) upcoming = prepareRound(true);
    },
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
      stopEffects(true);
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
