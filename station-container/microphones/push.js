"use strict";
(() => {
  const origin = "__PUBLIC_ORIGIN__";
  const starsKey = "bird-atlas-starred", tokenKey = "bird-atlas-push-token", offKey = "bird-atlas-push-off";
  const panel = document.getElementById("push-settings");
  const status = document.getElementById("push-status") || document.getElementById("star-status");
  const enable = document.getElementById("push-enable"), disable = document.getElementById("push-disable");
  const test = document.getElementById("push-test");
  const retry = document.getElementById("push-retry");
  const toggle = document.getElementById("push-enabled"), toggleRow = document.getElementById("push-toggle-row");
  const onlineRow = document.getElementById("push-online-row");
  if (onlineRow) onlineRow.hidden = location.origin === origin;
  const settings = window.birdAtlasSettings;
  const coordinated = !!(panel && toggle && settings);
  let pushLoaded = false, pushDraft, pushEdited = false, reconnect = false;
  let configuration, registration, browserSubscription, token, password, subscribed = false, syncing = false;
  let starSaves = Promise.resolve();
  let watching = false, starting, reloadNeeded = false, optedOut = false, deviceSaving = false, deviceVersion = 0, cleanupWarning = "";
  try { token = localStorage.getItem(tokenKey); optedOut = localStorage.getItem(offKey) === "1"; } catch {}
  const say = text => { if (status) status.textContent = text; };
  const permission = () => typeof Notification === "undefined" ? "default" : Notification.permission;
  async function within(promise, message) {
    let timer;
    try {
      return await Promise.race([promise, new Promise((_, reject) => {
        timer = setTimeout(() => reject(Error(message)), 10000);
      })]);
    } finally { clearTimeout(timer); }
  }
  function readyWorker() {
    const setup = (async () => {
      await navigator.serviceWorker.register("/push-sw.js", {scope: "/", updateViaCache: "none"});
      return navigator.serviceWorker.ready;
    })();
    return within(setup, "Phone alerts are taking too long to start. Reload alert settings to try again.");
  }
  async function readJSON(response, message) {
    try { return await response.json(); }
    catch { throw Error(message); }
  }
  function localStars() {
    try {
      const value = JSON.parse(localStorage.getItem(starsKey) || "[]");
      return Array.isArray(value) ? value.filter(item => typeof item === "string") : [];
    } catch { return []; }
  }
  function applyStars(values) {
    if (!Array.isArray(values) || JSON.stringify(localStars().sort()) === JSON.stringify([...values].sort())) return;
    try { localStorage.setItem(starsKey, JSON.stringify(values)); } catch {}
    window.dispatchEvent(new Event("bird-atlas-stars-changed"));
  }
  function askPassword(retry) {
    return new Promise(resolve => {
      const dialog = document.createElement("dialog"), form = document.createElement("form");
      form.method = "dialog";
      const heading = document.createElement("h2"); heading.textContent = "Bird Atlas alerts";
      const label = document.createElement("label"); label.textContent = retry ? "Incorrect password. Try again." : "Station settings password";
      const input = document.createElement("input"); input.type = "password"; input.autocomplete = "current-password"; input.required = true;
      label.append(input);
      const actions = document.createElement("div"); actions.className = "actions";
      const okay = document.createElement("button"); okay.value = "save"; okay.textContent = "Continue";
      const cancel = document.createElement("button"); cancel.type = "button"; cancel.textContent = "Cancel";
      cancel.onclick = () => dialog.close("cancel");
      actions.append(okay, cancel); form.append(heading, label, actions); dialog.append(form);
      dialog.setAttribute("aria-label", "Station settings password");
      dialog.addEventListener("close", () => {
        const value = dialog.returnValue === "save" ? input.value : null;
        input.value = ""; dialog.remove(); resolve(value);
      }, {once: true});
      document.body.append(dialog); dialog.showModal(); input.focus();
    });
  }
  function request(action, body = {}) {
    const operation = performRequest(action, body);
    const message = "Checking this device’s alert enrollment took too long. Try Reload alert settings.";
    return action === "status" ? within(operation.catch(error => {
      if (error.name === "TimeoutError" || error.name === "AbortError") throw Error(message);
      throw error;
    }), message) : operation;
  }
  async function performRequest(action, body) {
    const headers = new Headers({"Content-Type": "application/json"});
    if (password) headers.set("X-Bird-Atlas-Password", password);
    const options = {method: "POST", headers, body: JSON.stringify({...body, token}), cache: "no-store"};
    if (action === "status" && typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function")
      options.signal = AbortSignal.timeout(8000);
    // This read never needs a settings-password prompt. Only explicit saves may ask.
    const send = action === "status" ? fetch : window.birdAtlasSettingsRequest || fetch;
    let response = await send("/api/push/" + action, options);
    while (response.status === 401 && action !== "status" && !window.birdAtlasSettingsRequest) {
      const value = await askPassword(!!password);
      if (value === null) throw Error("Alert changes were cancelled.");
      password = btoa(String.fromCharCode(...new TextEncoder().encode(value)));
      headers.set("X-Bird-Atlas-Password", password);
      response = await fetch("/api/push/" + action, options);
    }
    if (action === "status" && !response.ok)
      throw Error("Could not check this device’s alert enrollment (HTTP " + response.status + "). Try Reload alert settings.");
    const result = await readJSON(response, "The station returned an unreadable alert response. Please try again.");
    if (!response.ok) throw Error(result.error || "Could not save notification settings.");
    return result;
  }
  window.birdAtlasPush = {
    saveStars(values, change) {
      // Preserve rapid clicks and edits made from another browser.
      starSaves = starSaves.catch(() => {}).then(async () => {
        const result = await request("stars", {stars: values, ...change});
        applyStars(result.stars);
        if (configuration) configuration.stars = result.stars;
        buttons();
        say(result.stars.length ? "Starred birds saved for phone alerts." : "No starred birds. Bird alerts are paused.");
      });
      return starSaves;
    },
    showError(error) { say(error.message); }
  };
  function buttons() {
    if (!panel) return;
    enable.hidden = coordinated || subscribed || !registration; disable.hidden = coordinated || !subscribed; test.hidden = !subscribed;
    if (coordinated) {
      toggleRow.hidden = !pushLoaded || !registration;
      toggle.disabled = deviceSaving || !pushLoaded || !registration || !configuration || (permission() === "denied" && !subscribed);
      toggle.checked = pushDraft ?? subscribed;
    }
    enable.disabled = deviceSaving || !registration || !configuration;
    test.disabled = deviceSaving || (coordinated && pushEdited) || reconnect;
    const count = (configuration?.stars || localStars()).length;
    document.getElementById("push-star-count").textContent = count + (count === 1 ? " starred bird" : " starred birds");
  }
  async function refresh() {
    if (syncing || document.hidden) return;
    syncing = true;
    try {
      const signal = typeof AbortSignal !== "undefined" && typeof AbortSignal.timeout === "function" ? AbortSignal.timeout(8000) : undefined;
      const response = await fetch("/api/push/config", {cache: "no-store", signal});
      if (!response.ok) {
        if (response.status === 429) throw Error("Online alert setup is temporarily rate limited (HTTP 429). Try Reload alert settings shortly.");
        if (response.status === 403) throw Error("The online gateway blocked alert setup (HTTP 403). Reload Bird Atlas, then try Reload alert settings.");
        throw Error("The station could not load phone alert settings (HTTP " + response.status + "). Try Reload alert settings.");
      }
      const result = await readJSON(response, "Phone alert settings could not be read. Reload the online Bird Atlas page, then try Reload alert settings.");
      if (!result || (result.stars !== null && !Array.isArray(result.stars)) || typeof result.publicKey !== "string")
        throw Error("Phone alert settings are incomplete. Try loading them again.");
      configuration = result;
      if (retry) retry.hidden = true;
      applyStars(configuration.stars); buttons();
      return true;
    } catch (error) {
      buttons();
      if (retry) retry.hidden = false;
      say(error.name === "SyntaxError" ? "Phone alert settings could not be read. Try loading them again." :
        error.name === "TimeoutError" || error.name === "AbortError" ? "Phone alert setup did not respond. Try Reload alert settings." : error.message);
      return false;
    }
    finally { syncing = false; }
  }
  function deviceStatus() {
    say(pushEdited ? "Unsaved alert changes. Choose Save changes at the bottom of Settings to turn alerts " + (pushDraft ? "on." : "off.") :
      permission() === "denied" ? "Notifications are blocked. Allow them in this device’s notification settings, then reload alert settings." :
      reconnect ? "This device already allows notifications. Save changes at the bottom of Settings to reconnect its bird alerts." :
      subscribed ? "Alerts are on for starred birds. Choose Send test alert to check delivery on this device." :
      cleanupWarning || (coordinated ? optedOut ? "Alerts are off on this device." :
        "Turn on Alerts on this device below, then choose Save changes at the bottom of Settings." : "Alerts are off on this device."));
  }
  async function start(force = false) {
    if (starting) { if (force) reloadNeeded = true; return starting; }
    starting = (async () => {
      do { reloadNeeded = false; await load(); } while (reloadNeeded && !document.hidden);
    })();
    try { return await starting; } finally { starting = null; }
  }
  async function load() {
    const version = deviceVersion;
    const loaded = await refresh();
    if (!watching) {
      watching = true;
      window.setInterval(() => { if (!document.hidden) (panel ? start() : refresh()); }, 30000);
      document.addEventListener("visibilitychange", () => { if (!document.hidden) (panel ? start() : refresh()); });
    }
    if (!panel || !loaded || deviceSaving || version !== deviceVersion) return;
    if (location.origin !== origin || !window.isSecureContext) {
      say("Open online alert setup on this phone to enable notifications.");
      enable.hidden = true; return;
    }
    const ios = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
    if (ios && !window.matchMedia("(display-mode: standalone)").matches && !navigator.standalone) {
      say("Open Bird Atlas from its Home Screen icon to set up alerts. If it is not installed yet, use Safari’s Share menu, then Add to Home Screen.");
      enable.hidden = true; return;
    }
    if (!("serviceWorker" in navigator) || !("PushManager" in window) || !("Notification" in window)) {
      say("This browser does not support push notifications. Try Safari on iPhone or Chrome on Android.");
      enable.hidden = true; return;
    }
    if (!configuration) return;
    try {
      if (!registration) {
        if (!pushLoaded) say("Starting this device’s notification service…");
        registration = await readyWorker();
      }
      const previousToken = token;
      if (!pushLoaded) say("Checking this device’s saved notification subscription…");
      const current = await within(registration.pushManager.getSubscription(),
        "This device’s saved notification subscription did not respond. Try Reload alert settings.");
      // Safari and an installed Home Screen app can retain different website
      // storage. Verify this browser's endpoint, not merely an old saved token.
      if (!pushLoaded && current && token) say("Checking this device’s saved alert enrollment…");
      const enrolled = !!current && !!token && (await request("status", {subscription:current.toJSON()})).subscribed;
      if (deviceSaving || version !== deviceVersion || previousToken !== token) return;
      browserSubscription = current;
      const dirty = pushEdited || (pushLoaded && pushDraft !== subscribed);
      subscribed = enrolled;
      reconnect = !optedOut && !subscribed && permission() !== "denied" && !!browserSubscription;
      if (!dirty) pushDraft = subscribed || reconnect;
      pushLoaded = true;
      deviceStatus();
      buttons();
    } catch (error) {
      if (deviceSaving || version !== deviceVersion) return;
      if (retry) retry.hidden = false;
      buttons(); say(error.message || "Could not load this device’s alerts. Reload alert settings to try again.");
    }
  }
  function prepareEnable() {
    if (!registration || !configuration) throw Error("Load phone alert settings before saving.");
    const bytes = Uint8Array.from(atob(configuration.publicKey.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - configuration.publicKey.length % 4) % 4)), c => c.charCodeAt(0));
    const existed = browserSubscription;
    // This call, including the browser prompt, starts inside the Save changes tap.
    const promise = existed ? Promise.resolve(existed) : registration.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:bytes});
    return Promise.resolve(promise).then(subscription => ({subscription, existed}));
  }
  async function enableAlerts(prepared) {
    const {subscription} = prepared;
    const result = await request("subscribe", {subscription:subscription.toJSON(), stars:localStars()});
    token = result.token;
    try { localStorage.setItem(tokenKey, token); localStorage.removeItem(offKey); }
    catch {
      await request("unsubscribe").catch(() => {}); token = null;
      throw Error("Allow website storage to save alerts on this device.");
    }
    subscribed = true; pushDraft = true; pushEdited = false; reconnect = false; optedOut = false; cleanupWarning = ""; browserSubscription = subscription;
    await refresh(); buttons(); say("Alerts are on for starred birds.");
  }
  async function disableAlerts() {
    const confirmed = subscribed || optedOut || !browserSubscription;
    if (subscribed) {
      const result = await request("unsubscribe");
      if (result.subscribed !== false) throw Error("The station did not confirm that alerts are off. Try saving again.");
    }
    cleanupWarning = "";
    try {
      const current = await registration.pushManager.getSubscription();
      if (current && await current.unsubscribe() === false) throw Error("The browser retained its notification subscription.");
    } catch {
      if (!confirmed) throw Error("This browser could not remove its notification subscription. Alerts could not be confirmed off; try saving again.");
      cleanupWarning = "Alerts are off. This browser could not remove its notification subscription.";
    }
    subscribed = false; pushDraft = false; pushEdited = false; reconnect = false; optedOut = true;
    browserSubscription = null; token = null;
    try { localStorage.setItem(offKey, "1"); localStorage.removeItem(tokenKey); }
    catch { cleanupWarning = "Alerts are off. Allow website storage to remember this choice on this device."; }
    buttons(); deviceStatus();
    return cleanupWarning || undefined;
  }
  async function saveAlerts(enabled, prepared) {
    deviceSaving = true; deviceVersion++; buttons();
    try { return await (enabled ? enableAlerts(prepared) : disableAlerts()); }
    finally { deviceSaving = false; deviceVersion++; buttons(); }
  }
  function cancelPrepared(prepared) {
    if (prepared?.subscription && !prepared.existed && !subscribed)
      return prepared.subscription.unsubscribe().catch(() => {});
  }
  if (coordinated) {
    toggle.onchange = () => { pushDraft = toggle.checked; pushEdited = true; buttons(); deviceStatus(); };
    settings.register("Phone alerts", {
      changed: () => pushLoaded && (pushEdited || pushDraft !== subscribed),
      validate() {
        if (!registration || !configuration) throw Error("Load phone alert settings before saving.");
        if (pushDraft && permission() === "denied") throw Error("Allow notifications in this device’s notification settings before saving alerts.");
      },
      prepare: () => { deviceVersion++; return pushDraft ? prepareEnable() : undefined; },
      save: prepared => saveAlerts(pushDraft, prepared),
      cancel: cancelPrepared
    });
  }
  if (panel) {
    if (retry) retry.onclick = () => { retry.hidden = true; start(true); };
    enable.onclick = async () => {
      enable.disabled = true;
      let prepared;
      try { prepared = await prepareEnable(); await saveAlerts(true, prepared); }
      catch (error) {
        await cancelPrepared(prepared);
        say(permission() === "denied" ? "Notifications are blocked. Allow them in this device's notification settings, then try again." : error.message);
      } finally { buttons(); }
    };
    disable.onclick = async () => {
      disable.disabled = true;
      try { await saveAlerts(false); }
      catch (error) { say(error.message); }
      finally { disable.disabled = false; buttons(); }
    };
    test.onclick = async () => {
      test.disabled = true;
      try { await request("test"); say("Test alert sent. Tap it to open a saved recording."); }
      catch (error) { say(error.message); }
      finally { buttons(); }
    };
  }
  window.addEventListener?.("storage", event => {
    if (event.key !== tokenKey && event.key !== offKey && event.key !== null) return;
    try { token = localStorage.getItem(tokenKey); optedOut = localStorage.getItem(offKey) === "1"; } catch { token = null; }
    deviceVersion++;
    if (panel) start(true);
  });
  start();
})();
