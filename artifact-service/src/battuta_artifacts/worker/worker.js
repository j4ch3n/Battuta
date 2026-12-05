// Front Worker: serves `<label>.<DOMAIN>` from ASSETS at `/<label><pathname>`.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const suffix = `.${env.DOMAIN}`;
    if (!url.hostname.endsWith(suffix)) return notFound();

    const label = url.hostname.slice(0, -suffix.length);
    if (!label || label.includes(".")) return notFound();
    // Encoded separators would be decoded by the asset store and could escape `/<label>/`.
    if (/%2f|%5c/i.test(url.pathname)) return notFound();

    const prefix = `/${label}`;
    const assetUrl = new URL(`${prefix}${url.pathname}`, url.origin);
    const response = await env.ASSETS.fetch(new Request(assetUrl, request));

    const location = response.headers.get("Location");
    const target = location && new URL(location, assetUrl);
    if (target && target.origin === assetUrl.origin && isUnderPrefix(target.pathname, prefix)) {
      const headers = new Headers(response.headers);
      const path = target.pathname.slice(prefix.length) || "/";
      headers.set("Location", `${path}${target.search}${target.hash}`);
      return new Response(response.body, {
        status: response.status,
        statusText: response.statusText,
        headers,
      });
    }
    return response;
  },
};

function isUnderPrefix(pathname, prefix) {
  return pathname === prefix || pathname.startsWith(`${prefix}/`);
}

function notFound() {
  return new Response("Not found", { status: 404 });
}
