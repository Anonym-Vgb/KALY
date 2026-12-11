const NO_CACHE = new Set(["/login", "/register", "/logout", "/suivi-inscription"]);

export default {
  async fetch(request, env) {
    if (!env.ORIGIN_URL) {
      return new Response("KALYTRON Learning : ORIGIN_URL n'est pas configuré dans ce Worker.", {
        status: 503,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" }
      });
    }

    let origin;
    try {
      origin = new URL(env.ORIGIN_URL);
      if (origin.protocol !== "https:") throw new Error("HTTPS required");
    } catch (_) {
      return new Response("Configuration ORIGIN_URL invalide : une URL HTTPS est requise.", {
        status: 500,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" }
      });
    }

    const incoming = new URL(request.url);
    const target = new URL(incoming.pathname + incoming.search, origin);
    const headers = new Headers(request.headers);
    headers.set("X-Forwarded-Host", incoming.host);
    headers.set("X-Forwarded-Proto", "https");
    headers.set("X-Forwarded-For", request.headers.get("CF-Connecting-IP") || "");
    headers.set("X-Kalytron-Edge", "cloudflare-worker");
    headers.delete("host");
    headers.delete("cf-connecting-ip");

    const init = {
      method: request.method,
      headers,
      redirect: "manual"
    };
    if (request.method !== "GET" && request.method !== "HEAD") init.body = request.body;

    let upstream;
    try {
      upstream = await fetch(new Request(target.toString(), init));
    } catch (_) {
      return new Response("Le serveur KALYTRON Learning est momentanément inaccessible.", {
        status: 502,
        headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" }
      });
    }

    const responseHeaders = new Headers(upstream.headers);
    responseHeaders.delete("server");
    responseHeaders.set("X-Content-Type-Options", "nosniff");
    responseHeaders.set("Referrer-Policy", "strict-origin-when-cross-origin");
    responseHeaders.set("X-Frame-Options", "SAMEORIGIN");

    // Never cache authenticated pages, forms, APIs, account responses or media.
    const isDynamic = incoming.pathname.startsWith("/api/") || incoming.pathname.startsWith("/owner/") ||
      incoming.pathname.startsWith("/admin") || NO_CACHE.has(incoming.pathname) ||
      Boolean(request.headers.get("cookie")) || request.method !== "GET";
    if (isDynamic) {
      responseHeaders.set("Cache-Control", "no-store, private");
      responseHeaders.delete("ETag");
      responseHeaders.delete("Last-Modified");
    }
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders
    });
  }
};
