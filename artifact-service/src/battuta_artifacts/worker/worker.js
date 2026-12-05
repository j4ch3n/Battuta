// Front Worker: serves `<label>.<DOMAIN>` from ASSETS at `/<label><pathname>`.
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const suffix = `.${env.DOMAIN}`;
    if (!url.hostname.endsWith(suffix)) return notFound();

    const label = url.hostname.slice(0, -suffix.length);
    if (!label || label.includes(".")) return notFound();

    const prefix = `/${label}`;
    const assetUrl = new URL(`${prefix}${url.pathname}`, url.origin);
    const response = await env.ASSETS.fetch(new Request(assetUrl, request));

    const location = response.headers.get("Location");
    if (location === prefix || location?.startsWith(`${prefix}/`)) {
      const headers = new Headers(response.headers);
      headers.set("Location", location.slice(prefix.length) || "/");
      return new Response(response.body, {
        status: response.status,
        statusText: response.statusText,
        headers,
      });
    }
    return response;
  },
};

function notFound() {
  return new Response("Not found", { status: 404 });
}
