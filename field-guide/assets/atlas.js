(() => {
  "use strict";
  const catalog = JSON.parse(document.getElementById("catalog").textContent);
  const normalize = value => value.toLowerCase().normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "").replace(/[’']/g, "").replace(/[-–]/g, " ").trim();
  const indexed = catalog.map(bird => ({
    ...bird, key: normalize([bird.name, bird.latin, bird.code, ...bird.aliases, bird.family].join(" "))
  }));
  const termsFor = value => normalize(value).split(/\s+/).filter(Boolean);
  const matches = (bird, terms) => terms.every(term => bird.key.includes(term));
  // The combined dashboard and guide carry the originating view through ordinary
  // links. This works in shared URLs, new tabs, and offline file copies.
  const activityLink = document.querySelector(".activity-link");
  const originView = new URLSearchParams(location.search).get("activity");
  const validView = /^(?:chicago|boston)\/(?:day|register(?:\?[a-z0-9=&%-]+)?|hour-(?:[01]\d|2[0-3]))$/;
  const view = activityLink && (validView.test(originView) ? originView : activityLink.hash.slice(1));
  function guideURL(path) {
    if (!view) return path;
    const url = new URL(path, location.href);
    url.searchParams.set("activity", view);
    return url.href;
  }
  if (activityLink) {
    const region = view.split("/")[0];
    activityLink.hash = region + "/day";
    document.querySelector(".register-nav").hash = view.startsWith(region + "/register") ? view : region + "/register";
    document.querySelector(".mast .brand").href = activityLink.href;
    for (const anchor of document.querySelectorAll("a[href]")) {
      const href = anchor.getAttribute("href");
      if (!anchor.closest(".mast") && /^(?:\.\.\/)?(?:species\/)?[a-z0-9-]+\.html(?:[?#]|$)/.test(href))
        anchor.href = guideURL(href);
    }
  }
  const speciesDir = document.body.dataset.root ? "" : "species/";
  const articleURL = code => guideURL(speciesDir + encodeURIComponent(code) + ".html");
  const form = document.querySelector(".search-box");
  form.hidden = false;
  const field = form.elements.q;
  const directory = document.getElementById("directory");

  function queryFragment(value) {
    return "#q=" + encodeURIComponent(value);
  }

  if (directory) {
    const query = new URLSearchParams(location.search);
    const tabs = Array.from(document.querySelectorAll(".regions a"), link => ({
      link, page: link.getAttribute("href")
    }));
    const legacyRegion = tabs.find(({link}) => link.dataset.region === query.get("region"));
    const fragmentQuery = () => new URLSearchParams(location.hash.slice(1)).get("q");
    const initialSearch = () => fragmentQuery() ?? query.get("q") ?? query.get("species") ?? "";
    if (legacyRegion && legacyRegion.link.dataset.region !== directory.dataset.region) {
      const target = new URL(legacyRegion.page, location.href);
      query.delete("region");
      target.search = query.toString();
      target.hash = location.hash;
      location.replace(target.href);
      return;
    }
    const species = query.get("species");
    if (species && fragmentQuery() === null) {
      const name = normalize(species);
      const exact = indexed.filter(bird =>
        [bird.name, bird.code, bird.latin, ...bird.aliases].some(value => normalize(value) === name));
      if (exact.length === 1) {
        location.replace(articleURL(exact[0].code));
        return;
      }
    }

    const status = document.querySelector(".count");
    const featured = document.querySelector(".featured");
    const byCode = new Map(indexed.map(bird => [bird.code, bird]));
    const groups = Array.from(directory.querySelectorAll(".letter-group"), group => ({
      group,
      letter: document.querySelector('.letters a[href="#' + group.id + '"]'),
      rows: Array.from(group.querySelectorAll("li[data-code]"), item => [item, byCode.get(item.dataset.code)])
    }));

    function randomizeFeatured() {
      if (!featured) return;
      const pool = JSON.parse(featured.dataset.birds);
      const cards = [];
      // A partial Fisher-Yates shuffle samples without replacement. It runs
      // locally on every visit, including an offline or cached copy.
      for (let index = 0; index < Math.min(3, pool.length); index++) {
        const pick = index + Math.floor(Math.random() * (pool.length - index));
        [pool[index], pool[pick]] = [pool[pick], pool[index]];
        const candidate = pool[index], bird = byCode.get(candidate.code);
        const original = directory.querySelector('li[data-code="' + bird.code + '"] a');
        const link = document.createElement("a");
        link.href = articleURL(bird.code);
        const image = document.createElement("img");
        image.src = candidate.photo;
        image.width = 160; image.height = 116;
        image.alt = bird.name; image.title = candidate.credit;
        const label = document.createElement("span");
        for (const node of original.childNodes) label.append(node.cloneNode(true));
        const latin = document.createElement("i");
        latin.textContent = bird.latin;
        label.append(latin); link.append(image, label); cards.push(link);
      }
      featured.replaceChildren(...cards);
    }

    function filter(remember) {
      const value = field.value.trim();
      const terms = termsFor(value);
      let count = 0;
      for (const {group, letter, rows} of groups) {
        let visible = 0;
        for (const [item, bird] of rows) {
          item.hidden = !matches(bird, terms);
          if (!item.hidden) visible++;
        }
        group.hidden = letter.hidden = visible === 0;
        // A real link keeps both the search and the letter when bookmarked.
        const page = form.getAttribute("action");
        letter.href = value || query.has("q") || query.has("species")
          ? guideURL(page + "?q=" + encodeURIComponent(value) + "#" + group.id) : "#" + group.id;
        count += visible;
      }
      if (featured) featured.hidden = Boolean(terms.length);
      for (const {link, page} of tabs) link.href = guideURL(page + (value ? queryFragment(value) : ""));
      status.textContent = count ? count + " species" : "No species match. Try another name or select all regions.";
      if (remember) {
        // A fragment stays within the same local file, including in Safari.
        const hash = value || location.search ? queryFragment(value) : "";
        if (location.hash !== hash) {
          const address = location.href.split("#")[0] + hash;
          try {
            history.replaceState(null, "", address);
          } catch {
            location.replace(address);
          }
        }
      }
    }
    function restore() {
      field.value = initialSearch();
      filter(false);
    }
    field.addEventListener("input", () => filter(true));
    form.addEventListener("submit", event => { event.preventDefault(); filter(true); });
    window.addEventListener("hashchange", restore);
    window.addEventListener("pageshow", event => {
      if (event.persisted) randomizeFeatured();
      restore();
    });
    randomizeFeatured();
    restore();
    return;
  }

  const choices = form.querySelector(".picklist");
  function suggest() {
    const terms = termsFor(field.value);
    choices.replaceChildren();
    if (terms.length) {
      for (const bird of indexed.filter(bird => matches(bird, terms)).slice(0, 7)) {
        const link = document.createElement("a");
        link.href = articleURL(bird.code);
        const latin = document.createElement("small");
        latin.textContent = bird.latin;
        const emoji = document.createElement("img");
        emoji.className = "species-emoji";
        emoji.alt = "";
        emoji.width = emoji.height = 32;
        emoji.src = speciesDir + "emoji/" + encodeURIComponent(bird.code) + "-32.png";
        link.append(bird.name, emoji, latin);
        choices.append(link);
      }
    }
    choices.hidden = !choices.childElementCount;
  }
  field.addEventListener("input", suggest);
  field.addEventListener("focus", suggest);
  let picking = false;
  function startPick(event) {
    if (event.target.closest("a")) picking = true;
  }
  for (const event of ["pointerdown", "mousedown", "touchstart"])
    choices.addEventListener(event, startPick, {passive:true});
  // Safari can blur the input without focusing a tapped link. Keep its hit
  // target present until the native click, including touch and modified clicks.
  form.addEventListener("focusout", event => {
    if (!picking && !form.contains(event.relatedTarget)) choices.hidden = true;
  });
  for (const event of ["click", "auxclick"]) choices.addEventListener(event, () => { picking = false; });
  function outsidePress(event) {
    if (!form.contains(event.target)) { picking = false; choices.hidden = true; }
  }
  for (const event of ["pointerdown", "mousedown", "touchstart"])
    document.addEventListener(event, outsidePress, {capture:true, passive:true});
  function cancelPick(event) {
    if (choices.contains(event.target) && !event.type.endsWith("cancel")) return;
    picking = false;
    if (!form.contains(document.activeElement)) choices.hidden = true;
  }
  for (const event of ["pointerup", "mouseup", "touchend", "pointercancel", "touchcancel"])
    document.addEventListener(event, cancelPick, {passive:true});
  form.addEventListener("submit", event => {
    event.preventDefault();
    const value = field.value.trim();
    location.assign(guideURL(form.getAttribute("action") + (value ? queryFragment(value) : "")));
  });
  form.addEventListener("keydown", event => {
    picking = false;
    if (event.key === "Escape") { field.focus(); choices.hidden = true; return; }
    if (choices.hidden || !["ArrowDown", "ArrowUp"].includes(event.key)) return;
    event.preventDefault();
    const links = Array.from(choices.children);
    const from = links.indexOf(document.activeElement);
    const next = event.key === "ArrowDown" ? (from + 1) % links.length : (from <= 0 ? links.length - 1 : from - 1);
    links[next].focus();
  });
})();
