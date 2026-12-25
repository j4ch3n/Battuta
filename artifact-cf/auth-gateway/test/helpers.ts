import { env, exports } from 'cloudflare:workers';
import { vi } from 'vitest';

export const PUBLIC_DOMAIN = 'example.com';
export const CALLBACK_ORIGIN = 'https://auth.example.com';
export const GOOGLE_CLIENT_ID = 'test-client-id.apps.googleusercontent.com';
const KID = 'test-kid';

export function originFor(appId: string): string {
	return `https://${appId}.${PUBLIC_DOMAIN}`;
}

export function appProps(appId: string) {
	return { role: 'app' as const, appId, origin: originFor(appId), providers: ['google'] as ['google'] };
}

export function appGateway(appId: string) {
	return exports.AuthGateway({ props: appProps(appId) });
}

export function callbackGateway() {
	return exports.AuthGateway({ props: { role: 'oauth-callback' } });
}

// Google's ID token is RS256; the test key is generated once and served from a stubbed JWKS endpoint.
type GoogleKey = { privateKey: CryptoKey; jwk: JsonWebKey };
let keyPair: Promise<GoogleKey> | undefined;
function googleKey(): Promise<GoogleKey> {
	keyPair ??= (async () => {
		const pair = (await crypto.subtle.generateKey(
			{ name: 'RSASSA-PKCS1-v1_5', modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: 'SHA-256' },
			true,
			['sign', 'verify'],
		)) as CryptoKeyPair;
		const jwk = (await crypto.subtle.exportKey('jwk', pair.publicKey)) as JsonWebKey;
		return { privateKey: pair.privateKey, jwk: { ...jwk, kid: KID, alg: 'RS256', use: 'sig' } };
	})();
	return keyPair;
}

const b64url = (input: string | ArrayBuffer) => {
	const bytes = typeof input === 'string' ? new TextEncoder().encode(input) : new Uint8Array(input);
	let binary = '';
	for (const byte of bytes) binary += String.fromCharCode(byte);
	return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
};

export async function signIdToken(claims: Record<string, unknown>): Promise<string> {
	const { privateKey } = await googleKey();
	const now = Math.floor(Date.now() / 1000);
	const header = b64url(JSON.stringify({ alg: 'RS256', kid: KID, typ: 'JWT' }));
	const payload = b64url(
		JSON.stringify({
			iss: 'https://accounts.google.com',
			aud: GOOGLE_CLIENT_ID,
			iat: now,
			exp: now + 300,
			...claims,
		}),
	);
	const signature = await crypto.subtle.sign('RSASSA-PKCS1-v1_5', privateKey, new TextEncoder().encode(`${header}.${payload}`));
	return `${header}.${payload}.${b64url(signature)}`;
}

export type GoogleUser = { sub: string; email: string; email_verified?: boolean; name?: string; picture?: string };

// Every email the gateway sends through Resend, captured instead of delivered.
export type SentEmail = { from: string; to: string[]; subject: string; text: string };
export const sentEmails: SentEmail[] = [];

// Stubs Google's token and certificate endpoints and captures Resend sends. Any other URL goes to the real fetch,
// which tests must not reach.
export function stubGoogle(user: GoogleUser) {
	const realFetch = globalThis.fetch;
	const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
		const url = new URL(input instanceof Request ? input.url : input.toString());
		if (url.hostname === 'api.resend.com' && url.pathname === '/emails') {
			sentEmails.push(JSON.parse(String(init?.body)) as SentEmail);
			return Response.json({ id: `email-${sentEmails.length}` });
		}
		if (url.hostname === 'oauth2.googleapis.com' && url.pathname === '/token') {
			const idToken = await signIdToken({ email_verified: true, name: 'Test User', picture: null, ...user });
			return Response.json({ access_token: 'google-access', token_type: 'Bearer', expires_in: 3600, id_token: idToken });
		}
		if (url.hostname === 'www.googleapis.com' && url.pathname === '/oauth2/v3/certs') {
			const { jwk } = await googleKey();
			return Response.json({ keys: [jwk] });
		}
		if (url.hostname.endsWith('.invalid') || url.hostname.endsWith('.example.com') || url.hostname === 'auth.example.com') {
			return realFetch(input, init);
		}
		throw new Error(`Unexpected network call in test: ${url.origin}`);
	});
	vi.stubGlobal('fetch', fetchMock);
	return fetchMock;
}

// Sends an app request through its gateway, with the Origin header a browser would send.
export function appRequest(appId: string, path: string, init: RequestInit & { cookie?: string } = {}) {
	const headers = new Headers(init.headers);
	headers.set('origin', originFor(appId));
	if (init.cookie) headers.set('cookie', init.cookie);
	return appGateway(appId).fetch(new Request(`${originFor(appId)}${path}`, { ...init, headers, redirect: 'manual' }));
}

export function cookieHeader(response: Response): string {
	return response.headers
		.getSetCookie()
		.map((cookie) => cookie.split(';')[0])
		.join('; ');
}

// Row switches are set by SQL, then the cache is moved past its window.
export async function prepareApp(appId: string, defaultUserActive: 0 | 1) {
	await appGateway(appId).getSession({});
	await setSwitch(appId, 'default_user_active', defaultUserActive);
}

export async function startSignIn(appId: string, extra: Record<string, unknown> = {}) {
	const response = await appRequest(appId, '/api/auth/sign-in/social', {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ provider: 'google', callbackURL: `${originFor(appId)}/`, ...extra }),
	});
	const body = (await response.json()) as { url: string };
	return { cookie: cookieHeader(response), googleUrl: new URL(body.url) };
}

// Completes a Google sign-in: auth-callback forwards Google's redirect, then the app finishes the proxy hop.
export async function completeSignIn(appId: string, user: GoogleUser, extra: Record<string, unknown> = {}) {
	stubGoogle(user);
	const { cookie, googleUrl } = await startSignIn(appId, extra);
	const callbackUrl = new URL(`${CALLBACK_ORIGIN}/api/auth/callback/google`);
	callbackUrl.search = new URLSearchParams({ code: 'test-code', state: googleUrl.searchParams.get('state') ?? '' }).toString();
	const proxied = await callbackGateway().fetch(new Request(callbackUrl, { headers: { cookie }, redirect: 'manual' }));
	const location = proxied.headers.get('location');
	if (!location) throw new Error(`Callback did not redirect (status ${proxied.status})`);
	const appResponse = await appRequest(appId, new URL(location).pathname + new URL(location).search, {
		headers: { cookie },
	});
	return { proxied, appResponse };
}

// Row switches are cached for 15 seconds per isolate, so tests move the clock past that window.
const realNow = Date.now.bind(Date);
let clockOffset = 0;
export function advanceClock(ms: number) {
	clockOffset += ms;
	vi.spyOn(Date, 'now').mockImplementation(() => realNow() + clockOffset);
}

export async function setSwitch(appId: string, column: 'default_user_active' | 'enabled', value: 0 | 1) {
	await env.AUTH_DB.prepare(`UPDATE _platform_apps SET ${column} = ?1 WHERE app_id = ?2`).bind(value, appId).run();
	advanceClock(16_000);
}

export async function sessionCount(appId: string): Promise<number> {
	const row = await env.AUTH_DB.prepare(`SELECT count(*) AS n FROM app_${appId.replaceAll('-', '_')}_session`).first<{ n: number }>();
	return row?.n ?? 0;
}

export async function userRow(appId: string, email: string) {
	return env.AUTH_DB.prepare(`SELECT id, email, enabled FROM app_${appId.replaceAll('-', '_')}_user WHERE email = ?1`)
		.bind(email)
		.first<{ id: string; email: string; enabled: number }>();
}

let appCounter = 0;
// A slug unique to one test, so per-isolate registry state never carries between tests.
export function freshAppId(label: string): string {
	appCounter += 1;
	return `${label}-${Date.now().toString(36)}${appCounter}`;
}

export { env };
