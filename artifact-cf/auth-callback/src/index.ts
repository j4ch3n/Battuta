import { renderPending } from './pending';

const CALLBACK_PATH = '/api/auth/callback/google';
const PENDING_PATH = '/pending';
const PENDING_CSS_PATH = '/pending.css';

const PENDING_CSP = "default-src 'none'; style-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'";

export default {
	async fetch(request: Request, env: Env): Promise<Response> {
		if (request.method !== 'GET') return notFound();

		const url = new URL(request.url);
		switch (url.pathname) {
			case CALLBACK_PATH:
				return forwardCallback(request, env);
			case PENDING_PATH:
				return pendingPage(url);
			case PENDING_CSS_PATH:
				return withHeaders(await env.ASSETS.fetch(request));
			default:
				return notFound();
		}
	},
} satisfies ExportedHandler<Env>;

// Google's redirect is handed to auth-gateway unmodified; the response is rebuilt
// so every Set-Cookie survives.
async function forwardCallback(request: Request, env: Env): Promise<Response> {
	const upstream = await env.AUTH.fetch(request);
	const headers = new Headers(upstream.headers);
	headers.delete('set-cookie');
	for (const cookie of upstream.headers.getSetCookie()) headers.append('set-cookie', cookie);
	return withHeaders(new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers }), {
		'Cache-Control': 'no-store',
	});
}

function pendingPage(url: URL): Response {
	return withHeaders(new Response(renderPending(url.searchParams), { headers: { 'Content-Type': 'text/html; charset=utf-8' } }), {
		'Cache-Control': 'no-store',
		'Content-Security-Policy': PENDING_CSP,
	});
}

function notFound(): Response {
	return withHeaders(new Response(null, { status: 404 }));
}

function withHeaders(response: Response, extra: Record<string, string> = {}): Response {
	const headers = new Headers(response.headers);
	headers.set('Referrer-Policy', 'no-referrer');
	for (const [name, value] of Object.entries(extra)) headers.set(name, value);
	return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}
