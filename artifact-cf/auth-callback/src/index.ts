import { renderPending } from './pending';

const CALLBACK_PATH = '/api/auth/callback/google';
const PENDING_PATH = '/pending';
const PENDING_CSS_PATH = '/pending.css';

const APP_ID_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;

// The only form the page may submit is sign-out on the app's own origin, looked up from the registry.
function pendingCsp(appOrigin: string): string {
	return `default-src 'none'; style-src 'self'; img-src 'self' data:; base-uri 'none'; form-action ${appOrigin}; frame-ancestors 'none'`;
}

type AppOriginLookup = { appOrigin(appId: string): Promise<string | null> };

export default {
	async fetch(request: Request, env: Env): Promise<Response> {
		if (request.method !== 'GET') return notFound();

		const url = new URL(request.url);
		switch (url.pathname) {
			case CALLBACK_PATH:
				return forwardCallback(request, env);
			case PENDING_PATH:
				return pendingPage(url, env);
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

async function pendingPage(url: URL, env: Env): Promise<Response> {
	const appOrigin = await lookupAppOrigin(url.searchParams.get('app'), env);
	// The page exists only for a registered, enabled app.
	if (!appOrigin) return notFound();
	return withHeaders(
		new Response(renderPending(url.searchParams, appOrigin), { headers: { 'Content-Type': 'text/html; charset=utf-8' } }),
		{ 'Cache-Control': 'no-store', 'Content-Security-Policy': pendingCsp(appOrigin) },
	);
}

// The origin comes from auth-gateway's registry, never from the query, so the page cannot point anywhere else.
async function lookupAppOrigin(app: string | null, env: Env): Promise<string | null> {
	if (!app || !APP_ID_PATTERN.test(app)) return null;
	try {
		const origin = await (env.AUTH as unknown as AppOriginLookup).appOrigin(app);
		return typeof origin === 'string' && /^https:\/\/[a-z0-9.-]+$/.test(origin) ? origin : null;
	} catch {
		return null;
	}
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
