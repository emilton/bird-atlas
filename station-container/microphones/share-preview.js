"use strict";
(() => {
  const imageTag = document.querySelector('meta[property="og:image"]');
  if (!imageTag) return;
  const defaultImage = imageTag.dataset.birdAtlasDefaultImage || imageTag.content;
  const titleTag = document.querySelector('meta[property="og:title"]');

  function currentPhoto() {
    const clip = document.getElementById("clip-photo");
    const image = clip || document.getElementById("photo");
    const generalView = /^#(?:booper$|[^/]+\/register(?:\?|$))/.test(location.hash);
    if (!image || image.hidden || generalView || document.getElementById("detail")?.hidden) return null;
    try {
      const url = new URL(image.getAttribute("src"), location.href);
      const match = /\/atlas\/species\/images\/([a-z0-9]+-[a-f0-9]{16})\.jpg$/.exec(url.pathname);
      return url.origin === location.origin && match ? match[1] : null;
    } catch { return null; }
  }

  function apply(url) {
    const bird = currentPhoto();
    if (bird) url.searchParams.set("bird", bird);
    else url.searchParams.delete("bird");
    return url;
  }

  function sync() {
    const bird = currentPhoto();
    // Preserve an incoming preview while the station is still loading it.
    const pendingClip = document.getElementById("clip-state");
    const pendingActivity = document.getElementById("detail");
    const generalView = /^#(?:booper$|[^/]+\/register(?:\?|$))/.test(location.hash);
    if (!bird && !generalView && ((pendingClip && !pendingClip.hidden) ||
        (pendingActivity && !pendingActivity.hidden && !document.getElementById("photo")?.hidden &&
          !document.getElementById("photo")?.getAttribute("src")))) return;
    const url = apply(new URL(location.href));
    if (url.href !== location.href) history.replaceState(history.state, "", url);
    const preview = new URL(defaultImage, location.href);
    if (bird) {
      preview.pathname = "/atlas/species/images/" + bird + ".jpg";
      preview.search = "";
    }
    if (imageTag.content !== preview.href) imageTag.content = preview.href;
    if (titleTag) titleTag.content = document.title.replace(/ · Bird Atlas$/, "");
    const share = document.getElementById("share-clip");
    if (share?.hasAttribute("href")) {
      const target = apply(new URL(share.href));
      if (share.href !== target.href) share.href = target.href;
    }
  }

  window.birdAtlasSharePreview = {apply, sync};
  function start() {
    const observer = new MutationObserver(sync);
    for (const id of ["photo", "clip-photo", "detail", "clip-state", "share-clip"])
      if (document.getElementById(id)) observer.observe(document.getElementById(id), {
        attributes:true, attributeFilter:["src", "hidden", "href"]
      });
    if (document.querySelector("title")) observer.observe(document.querySelector("title"), {
      subtree:true, childList:true, characterData:true
    });
    window.addEventListener("hashchange", sync);
    window.addEventListener("popstate", sync);
    sync();
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start, {once:true});
  else start();
})();
