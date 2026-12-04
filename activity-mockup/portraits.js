"use strict";

// The packager supplies the reviewed wiki photo catalogue above this helper.
const birdPortraitFrames = new WeakMap();

function setBirdPortrait(image, code, root) {
  const photo = Object.hasOwn(birdAtlasPortraits, code) ? birdAtlasPortraits[code] : null;
  let frame = birdPortraitFrames.get(image);
  if (!photo) {
    if (frame) frame.photo = null;
    image.hidden = true;
    image.removeAttribute("src");
    return false;
  }
  if (!frame) {
    frame = {photo};
    frame.position = () => {
      if (!frame.photo) return;
      const [, width, height, x, y] = frame.photo;
      const scale = Math.max(image.clientWidth / width, image.clientHeight / height);
      if (!scale) return;
      const overflowX = width * scale - image.clientWidth;
      const overflowY = height * scale - image.clientHeight;
      // Keep the reviewed face above the title, with room around the beak.
      const position = (focus, size, viewport, overflow, target) => overflow > .01
        ? Math.max(0, Math.min(1, (focus / 100 * size * scale - viewport * target) / overflow)) * 100 : 50;
      image.style.objectPosition = position(x, width, image.clientWidth, overflowX, .5) + "% " +
        position(y, height, image.clientHeight, overflowY, .32) + "%";
    };
    if (typeof ResizeObserver === "function") {
      frame.observer = new ResizeObserver(frame.position);
      frame.observer.observe(image);
    } else window.addEventListener("resize", frame.position);
    birdPortraitFrames.set(image, frame);
  }
  frame.photo = photo;
  image.src = root + photo[0];
  image.hidden = false;
  frame.position();
  return true;
}
