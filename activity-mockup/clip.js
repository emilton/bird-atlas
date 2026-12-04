"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const atlas = document.body.dataset.atlas || "../field-guide/dist/";
  const params = new URL(location.href).searchParams;
  const key = params.get("clip") || (params.has("id") ? [params.get("source"), params.get("id")].filter(Boolean).join("/") : "");
  const match = /^(?:(station|primary|[a-f0-9]{16})\/)?([1-9][0-9]{0,17})$/.exec(key);
  const state = $("clip-state");
  if (!match) {
    state.textContent = key ? "This recording link is invalid." : "Choose Share clip beside a saved station recording to open its link.";
    return;
  }
  const source = match[1] || (document.body.hasAttribute("data-microphones") ? "primary" : "station"), id = match[2];
  const endpoint = source && source !== "station" ? "/api/microphones/" + source + "/clips/" + id : "/api/activity/clips/" + id;
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 10000);

  function localURL(value) {
    if (typeof value !== "string" || !value) return null;
    try {
      const url = new URL(value, location.href);
      return url.origin === location.origin && /^https?:$/.test(url.protocol) ? url.href : null;
    } catch { return null; }
  }

  function shareURL() {
    let url = new URL("clip.html", location.href);
    try {
      const origin = new URL(document.body.dataset.publicOrigin);
      if (origin.protocol === "https:" && !origin.username && !origin.password && origin.pathname === "/" &&
          !origin.search && !origin.hash && origin.hostname !== "example.invalid") url = new URL("/clip.html", origin);
    } catch {}
    url.searchParams.set("clip", source === "station" ? id : source + "/" + id);
    return url.href;
  }

  function render(clip) {
    if (!clip || typeof clip.common_name !== "string" || typeof clip.scientific_name !== "string") throw Error();
    $("clip-bird").textContent = clip.common_name;
    $("clip-latin").textContent = clip.scientific_name;
    document.title = clip.common_name + " recording · Bird Atlas";
    const guide = typeof clip.guide_code === "string" && /^[a-z0-9_-]+$/.test(clip.guide_code) ? clip.guide_code : null;
    if (guide) {
      const wiki = atlas + "species/" + encodeURIComponent(guide) + ".html";
      $("clip-bird").href = wiki;
      $("clip-photo").alt = clip.common_name;
      $("clip-photo").onerror = () => {
        $("clip-photo").hidden = true;
        $("shared-recording").classList.add("no-photo");
      };
      $("clip-photo").src = atlas + "species/images/" + encodeURIComponent(guide) + ".jpg";
      $("clip-photo").hidden = false;
      $("shared-recording").classList.remove("no-photo");
      const credit = document.createElement("a");
      credit.href = wiki;
      credit.textContent = "Photo and species information in the bird guide";
      $("clip-credit").replaceChildren(credit);
      $("clip-credit").hidden = false;
    }
    const date = /^\d{4}-\d{2}-\d{2}$/.test(clip.date || "") ? new Date(clip.date + "T12:00:00Z") : null;
    let dateText = date && Number.isFinite(date.getTime()) ? new Intl.DateTimeFormat("en-US", {dateStyle:"long", timeZone:"UTC"}).format(date) : "";
    const time = /^(\d{2}):(\d{2})(?::\d{2})?$/.exec(clip.time || "");
    if (time) {
      const hour = Number(time[1]);
      dateText += (dateText ? " · " : "") + (hour % 12 || 12) + ":" + time[2] + (hour < 12 ? " AM" : " PM") + (clip.zone ? " " + clip.zone : "");
    }
    $("clip-when").textContent = dateText;
    $("clip-station").textContent = [clip.station_name, clip.microphone_name].filter(Boolean).join(" · ");
    if (Number.isFinite(clip.confidence)) {
      $("clip-confidence").textContent = (clip.confidence * 100).toFixed(1) + "% confidence";
      $("clip-confidence").hidden = false;
    }
    const audio = $("clip-audio"), audioURL = localURL(clip.audio_url), downloadURL = localURL(clip.download_url);
    if (clip.available && audioURL) {
      audio.src = audioURL;
      audio.hidden = false;
      audio.setAttribute("aria-label", clip.common_name + " saved recording");
      if (downloadURL) {
        $("clip-save").href = downloadURL;
        $("clip-save").hidden = false;
      }
      const spectrumURL = localURL(clip.spectrogram_url);
      if (spectrumURL) {
        const spectrum = $("clip-spectrogram"), plot = $("clip-spectrum"), playhead = $("clip-playhead");
        let frame = null, leftPage = false;
        function stopFrames() {
          if (frame !== null) cancelAnimationFrame(frame);
          frame = null;
        }
        function updatePlayhead() {
          const valid = Number.isFinite(audio.duration) && audio.duration > 0 && Number.isFinite(audio.currentTime);
          const progress = valid ? Math.max(0, Math.min(1, audio.currentTime / audio.duration)) : 0;
          playhead.style.left = (progress * 100) + "%";
          playhead.hidden = !valid || plot.hidden || spectrum.hidden;
          return valid;
        }
        function syncPlayhead() {
          const valid = updatePlayhead();
          if (valid && !leftPage && !document.hidden && !plot.hidden && !spectrum.hidden && !audio.paused && !audio.ended && !audio.error) {
            if (frame === null) frame = requestAnimationFrame(() => { frame = null; syncPlayhead(); });
          } else stopFrames();
        }
        for (const event of ["timeupdate", "seeking", "seeked", "loadedmetadata", "durationchange", "ended", "play", "playing", "pause", "error"])
          audio.addEventListener(event, syncPlayhead);
        audio.addEventListener("emptied", () => {
          stopFrames(); playhead.style.left = "0%"; playhead.hidden = true;
        });
        document.addEventListener("visibilitychange", syncPlayhead);
        window.addEventListener("pagehide", () => { leftPage = true; stopFrames(); });
        window.addEventListener("pageshow", () => { leftPage = false; syncPlayhead(); });
        spectrum.alt = "Spectrogram of this " + clip.common_name + " station recording. Time increases to the right and frequency increases from 0 to 8 kHz upwards.";
        spectrum.onerror = () => {
          spectrum.hidden = plot.hidden = playhead.hidden = true;
          spectrum.removeAttribute("src"); stopFrames();
        };
        spectrum.src = spectrumURL;
        spectrum.hidden = plot.hidden = false;
        syncPlayhead();
      }
    } else {
      $("clip-unavailable").textContent = "This saved recording is no longer available. Its detection is still in the station log.";
      $("clip-unavailable").hidden = false;
    }
    audio.addEventListener("error", () => {
      $("clip-unavailable").textContent = "This recording could not be played. Try Save clip or return to the station later.";
      $("clip-unavailable").hidden = false;
    });
    const url = shareURL();
    $("clip-link").value = url;
    $("clip-copy").hidden = false;
    $("clip-copy").onclick = async () => {
      try {
        if (!navigator.clipboard?.writeText) throw Error();
        await navigator.clipboard.writeText(url);
        $("copy-status").textContent = "Link copied.";
      } catch {
        $("clip-link-label").hidden = false;
        $("clip-link").focus();
        $("clip-link").select();
        $("copy-status").textContent = "Copy the recording link below.";
      }
    };
    $("shared-recording").hidden = false;
    state.hidden = true;
  }

  fetch(endpoint, {cache:"no-store", signal:controller.signal}).then(async response => {
    if (!response.ok) {
      state.textContent = response.status === 404 ? "This recording was not found. Check the link or return to Activity." :
        "The station could not load this recording. Try again when it is available.";
      return;
    }
    render(await response.json());
  }).catch(() => {
    state.textContent = "The station could not load this recording. Check the connection and try again.";
  }).finally(() => clearTimeout(timeout));
})();
