const stationOrigin = "__STATION_ORIGIN__";
const publicPaths = [
  /^\/(?:index\.html|activity\.css|activity\.js|station-feed\.js)?$/,
  /^\/assets\/(?:[a-z0-9-]+\.png|artwork\.txt)$/,
  /^\/atlas\/(?:(?:index(?:-chicago|-boston)?|about|status|settings)\.html|(?:articles|credits)\.json|guide-[a-f0-9]{16}\.(?:js|css)|README\.txt)$/,
  /^\/atlas\/species\/[a-z0-9-]+\.html$/,
  /^\/atlas\/species\/emoji\/[a-z0-9]+(?:-32)?\.png$/,
  /^\/atlas\/species\/(?:audio\/[a-z0-9-]+\.mp3|images\/[a-z0-9-]+\.jpg)$/,
  /^\/api\/activity\/(?:day|register|calls|recordings\/[0-9]{1,18})$/,
  /^\/api\/(?:status|display\/current\.png)$/,
  /^\/api\/detector(?:\/history)?$/,
];

export default {
  async fetch(request) {
    const url = new URL(request.url);
    const save = request.method === "POST" && url.pathname === "/api/detector";
    if (!save && request.method !== "GET" && request.method !== "HEAD") {
      return new Response(null, { status: 405, headers: { Allow: "GET, HEAD" } });
    }

    if (save && request.headers.get("Origin") !== url.origin) return new Response(null, {status: 403});
    const pathname = url.pathname.replace(/^\/birds(?:\/|$)/, "/").replace(/^\/atlas\/?$/, "/atlas/index.html");
    if (!publicPaths.some(pattern => pattern.test(pathname))) {
      return new Response("Page not found", { status: 404 });
    }
    if (pathname !== url.pathname) {
      url.pathname = pathname;
      return Response.redirect(url.href, 302);
    }

    const headers = new Headers();
    if (save) {
      for (const name of ["Origin", "Content-Type", "If-Match", "X-Bird-Atlas-Password"]) {
        if (request.headers.has(name)) headers.set(name, request.headers.get(name));
      }
    }
    for (const name of ["Range", "If-Range", "If-None-Match", "If-Modified-Since"]) {
      if (request.headers.has(name)) headers.set(name, request.headers.get(name));
    }
    try {
      const upstream = await fetch(stationOrigin + (save ? "/settings-save" : pathname + url.search), {
        method: request.method,
        body: save ? request.body : undefined,
        headers,
        redirect: "manual",
      });
      if (upstream.status >= 300 && upstream.status < 400 && upstream.status !== 304) {
        return new Response("Bird Atlas is temporarily unavailable.", { status: 502 });
      }
      return upstream;
    } catch {
      return new Response("Bird Atlas is temporarily unavailable.", { status: 502 });
    }
  },
};
