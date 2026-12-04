const stationOrigin = "__STATION_ORIGIN__";
// The build primes immutable artwork using the exact home-site bytes and hash.
const primedArtwork = /* BIRD_ATLAS_ARTWORK */ {};
const decodedArtwork = new Map();
const publicPaths = [
  /^\/(?:index\.html|activity\.css|activity\.js|station-feed\.js|clip\.(?:html|js|css))?$/,
  /^\/(?:push\.js|push-sw\.js|portal-presence\.js|manifest\.json)$/,
  /^\/api\/push\/(?:config|subscribe|unsubscribe|stars|test|status)$/,
  /^\/assets\/(?:[a-z0-9-]+\.png|artwork\.txt)$/,
  /^\/assets\/ios-alerts-example\.jpg$/,
  /^\/atlas\/(?:(?:index(?:-chicago|-boston)?|about|status|settings)\.html|(?:articles|credits)\.json|preview-portraits\.js|guide-[a-f0-9]{16}\.(?:js|css)|README\.txt)$/,
  /^\/atlas\/species\/[a-z0-9-]+\.html$/,
  /^\/atlas\/species\/emoji\/[a-z0-9]+(?:-32)?\.png$/,
  /^\/atlas\/species\/(?:audio\/[a-z0-9-]+\.mp3|images\/[a-z0-9-]+\.jpg)$/,
  /^\/api\/activity\/(?:day|register|calls|recordings\/[0-9]{1,18})$/,
  /^\/api\/activity\/clips\/[0-9]{1,18}$/,
  /^\/api\/(?:status|display\/current\.png)$/,
  /^\/api\/detector(?:\/history)?$/,
  /^\/api\/microphones\/(?:stations|settings|listen|stop|presence|(?:primary|all|[a-f0-9]{16})\/(?:day|register|calls|recordings\/[0-9]{1,18})|live\/[A-Za-z0-9_-]{32})$/,
  /^\/api\/microphones\/(?:primary|[a-f0-9]{16})\/clips\/[0-9]{1,18}$/,
];

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const save = request.method === "POST" && url.pathname === "/api/detector";
    const control = request.method === "POST" && /^\/api\/microphones\/(?:settings|listen|stop)$/.test(url.pathname);
    const push = request.method === "POST" && /^\/api\/push\/(?:subscribe|unsubscribe|stars|test|status)$/.test(url.pathname);
    const presence = request.method === "POST" && url.pathname === "/api/microphones/presence";
    const write = save || control || push || presence;
    if (!write && request.method !== "GET" && request.method !== "HEAD") {
      return new Response(null, { status: 405, headers: { Allow: "GET, HEAD" } });
    }

    if (write && request.headers.get("Origin") !== url.origin) return new Response(null, {status: 403});
    const pathname = url.pathname.replace(/^\/birds(?:\/|$)/, "/").replace(/^\/atlas\/?$/, "/atlas/index.html");
    if (!publicPaths.some(pattern => pattern.test(pathname))) {
      return new Response("Page not found", { status: 404 });
    }
    if (pathname !== url.pathname) {
      url.pathname = pathname;
      return Response.redirect(url.href, 302);
    }

    // Only content-versioned public artwork belongs in the shared edge cache.
    const version = url.searchParams.get("v");
    const artwork = /^(?:GET|HEAD)$/.test(request.method)
      && /^\/assets\/[a-z0-9-]+\.png$/.test(pathname)
      && [...url.searchParams].length === 1 && /^[a-f0-9]{16}$/.test(version || "")
      && !request.headers.has("Range") && !request.headers.has("If-Range");
    const primed = artwork && primedArtwork[pathname + "?v=" + version];
    if (primed) {
      let bytes = decodedArtwork.get(version);
      if (!bytes) {
        bytes = Uint8Array.from(atob(primed.data), character => character.charCodeAt(0));
        decodedArtwork.set(version, bytes);
      }
      const etag = '"' + primed.sha256 + '"';
      const unchanged = request.headers.get("If-None-Match") === etag;
      const response = new Response(request.method === "HEAD" || unchanged ? null : bytes, {
        status: unchanged ? 304 : 200,
        headers: {"Content-Type":"image/png", "Cache-Control":"public, max-age=31536000, immutable",
          "ETag":etag, "X-Bird-Atlas-Cache":"HIT", "X-Bird-Atlas-Cache-Tier":"prewarmed",
          "X-Content-Type-Options":"nosniff", "Referrer-Policy":"no-referrer", "X-Frame-Options":"DENY"}
      });
      if (!unchanged) response.headers.set("Content-Length", String(bytes.length));
      return response;
    }
    const cache = artwork ? globalThis.caches?.default : null;
    const key = cache ? new Request(url.href) : null;
    if (cache) {
      const cached = await cache.match(key).catch(() => undefined);
      if (cached) {
        const response = new Response(request.method === "HEAD" ? null : cached.body, cached);
        response.headers.set("X-Bird-Atlas-Cache", "HIT");
        return response;
      }
    }

    const headers = new Headers();
    headers.set("Cache-Control", "no-cache");
    if (write) {
      for (const name of ["Origin", "Content-Type", "If-Match", "X-Bird-Atlas-Password"]) {
        if (request.headers.has(name)) headers.set(name, request.headers.get(name));
      }
    }
    for (const name of ["Range", "If-Range", "If-None-Match", "If-Modified-Since", "Accept"]) {
      if (request.headers.has(name)) headers.set(name, request.headers.get(name));
    }
    try {
      const upstream = await fetch(stationOrigin + (save ? "/settings-save" : pathname + url.search), {
        method: request.method,
        body: write ? request.body : undefined,
        headers,
        redirect: "manual",
      });
      if (upstream.status >= 300 && upstream.status < 400 && upstream.status !== 304) {
        return new Response("Bird Atlas is temporarily unavailable.", { status: 502 });
      }
      let response = new Response(upstream.body, upstream);
      if (artwork) response.headers.set("X-Bird-Atlas-Cache", "MISS");
      const size = Number(response.headers.get("Content-Length"));
      if (cache && request.method === "GET" && response.status === 200
          && response.headers.get("Content-Type")?.split(";")[0] === "image/png"
          && !response.headers.has("Set-Cookie") && size > 0 && size <= 2 * 1024 * 1024) {
        const bytes = await response.arrayBuffer();
        const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", bytes))]
          .map(byte => byte.toString(16).padStart(2, "0")).join("");
        response = new Response(bytes, response);
        if (hash.startsWith(version)) {
          response.headers.set("Cache-Control", "public, max-age=31536000, immutable");
          for (const name of ["Expires", "CDN-Cache-Control", "Cloudflare-CDN-Cache-Control", "Pragma"])
            response.headers.delete(name);
          const saving = cache.put(key, response.clone()).catch(error => {
            console.warn("Bird Atlas artwork cache storage failed", error.message);
          });
          if (ctx?.waitUntil) ctx.waitUntil(saving);
          else await saving;
        }
      }
      if (upstream.status >= 400 || /^\/(?:push(?:-sw)?\.js|manifest\.json)$/.test(pathname)) {
        response.headers.set("Cache-Control", "no-store");
        response.headers.delete("Expires");
      }
      return response;
    } catch {
      return new Response("Bird Atlas is temporarily unavailable.", { status: 502 });
    }
  },
};
