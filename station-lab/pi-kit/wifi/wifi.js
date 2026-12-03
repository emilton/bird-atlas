(() => {
  const el = id => document.getElementById(id);
  const button = el("wifi-join");
  async function refresh() {
    try {
      const response = await fetch("/api/wifi", {cache:"no-store"});
      if (!response.ok) throw Error();
      const data = await response.json();
      el("wifi-state").textContent = data.mode === "hotspot" ? "The BirdAtlas setup hotspot is active." :
        data.mode === "home" ? "The station is on home Wi-Fi." :
        data.mode === "joining" ? "The station is switching networks." : "Preparing the station’s radio.";
      el("wifi-owner-row").hidden = !data.ownerRequired;
      el("wifi-owner").required = data.ownerRequired;
      el("wifi-networks").replaceChildren(...(data.networks || []).map(name => new Option(name,name)));
      if (data.message) el("wifi-result").textContent = data.message;
      button.disabled = !["home","hotspot"].includes(data.mode);
      if (button.disabled) setTimeout(refresh,4000);
    } catch { el("wifi-state").textContent = "Wi-Fi setup is unavailable. Reopen Settings after the station starts."; }
  }
  el("wifi-form").addEventListener("submit", async e => {
    e.preventDefault(); button.disabled = true;
    try {
      const r = await fetch("/api/wifi/join", {method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({ssid:el("wifi-ssid").value,password:el("wifi-password").value,
          hidden:el("wifi-hidden").checked,owner:el("wifi-owner").value})});
      const result = await r.json();
      if (!r.ok) throw Error(result.error || "The request could not be saved.");
      el("wifi-password").value = ""; el("wifi-owner").value = "";
      el("wifi-result").textContent = result.message + " If joining fails, scan the same QR code to return to setup.";
    } catch (err) { button.disabled = false; el("wifi-result").textContent = err.message; }
  });
  refresh();
})();
