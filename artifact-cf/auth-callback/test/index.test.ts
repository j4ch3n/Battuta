import { describe, expect, it } from 'vitest';
import { env } from 'cloudflare:workers';
import worker from '../src/index';

const ORIGIN = 'https://auth.example.com';
const CALLBACK = '/api/auth/callback/google';

// Redirects stay visible: the callback answers with a 302 that the test runner would otherwise follow.
function get(path: string, init?: RequestInit): Promise<Response> {
	return worker.fetch(new Request(`${ORIGIN}${path}`, { redirect: 'manual', ...init }), env as Env);
}

async function pendingBody(query: string): Promise<string> {
	const response = await get(`/pending?${query}`);
	expect(response.status).toBe(200);
	return response.text();
}

describe('Google callback forwarding', () => {
	it('forwards the request unmodified to AUTH with the oauth-callback role', async () => {
		const response = await get(`${CALLBACK}?code=abc&state=xyz`, { headers: { referer: 'https://google.example/' } });
		expect(response.headers.get('x-stub-path')).toBe(`${CALLBACK}?code=abc&state=xyz`);
		expect(response.headers.get('x-stub-role')).toBe('oauth-callback');
		expect(response.headers.get('x-stub-referer')).toBe('https://google.example/');
	});

	it('keeps every Set-Cookie header from AUTH and the upstream redirect', async () => {
		const response = await get(`${CALLBACK}?code=abc`);
		expect(response.status).toBe(302);
		expect(response.headers.get('location')).toBe('https://app.example.com/');
		expect(response.headers.getSetCookie()).toEqual(['ba-test-a=1; Path=/; HttpOnly; Secure', 'ba-test-b=2; Path=/; HttpOnly; Secure']);
	});

	it('marks the callback response as uncacheable and non-referring', async () => {
		const response = await get(`${CALLBACK}?code=abc`);
		expect(response.headers.get('cache-control')).toBe('no-store');
		expect(response.headers.get('referrer-policy')).toBe('no-referrer');
	});
});

describe('pending page', () => {
	it('shows a different message for account_pending than for other errors', async () => {
		const waiting = await pendingBody('error=account_pending&app=notes');
		const failed = await pendingBody('error=state_mismatch&app=notes');
		expect(waiting).not.toBe(failed);
	});

	it.each([undefined, '', 'account_pending_extra', 'ACCOUNT_PENDING'])('uses the generic message for error=%j', async (error) => {
		const generic = await pendingBody('error=state_mismatch');
		const body = await pendingBody(error === undefined ? '' : `error=${encodeURIComponent(error)}`);
		expect(body).toBe(generic);
	});

	it.each([
		'<script>alert(1)</script>',
		'"><img src=x onerror=alert(1)>',
		'javascript:alert(1)',
		'Notes',
		'-notes',
		'notes--app',
		'notes/../admin',
	])('does not reflect a non-slug app value: %j', async (app) => {
		const body = await pendingBody(`error=account_pending&app=${encodeURIComponent(app)}`);
		expect(body).not.toContain(app);
		expect(body).not.toContain('<script');
		expect(body).not.toContain('onerror');
		expect(body).not.toContain('javascript:');
	});

	it('shows a valid slug app value as text', async () => {
		const body = await pendingBody('error=account_pending&app=team-notes-2');
		expect(body).toContain('team-notes-2');
	});

	it('does not reflect a hostile error value', async () => {
		const body = await pendingBody(`error=${encodeURIComponent('<img src=x onerror=alert(1)>')}`);
		expect(body).not.toContain('onerror');
		expect(body).not.toContain('<img');
	});

	it('serves no JavaScript and restricts its sources', async () => {
		const response = await get('/pending?error=account_pending&app=notes');
		const body = await response.text();
		expect(body).not.toMatch(/<script/i);
		expect(body).toContain('href="/pending.css"');
		expect(response.headers.get('content-security-policy')).toContain("default-src 'none'");
		expect(response.headers.get('cache-control')).toBe('no-store');
		expect(response.headers.get('referrer-policy')).toBe('no-referrer');
	});
});

describe('pending sign-out', () => {
	it("offers sign-out only on the registered app's origin", async () => {
		const response = await get('/pending?error=account_pending&app=notes');
		const body = await response.text();
		expect(body).toContain('action="https://notes.example.com/api/auth/pending-sign-out"');
		expect(response.headers.get('content-security-policy')).toContain('form-action https://notes.example.com');
	});

	it.each(['unknown-app', '', 'Notes', 'notes.evil.example'])('offers no form for app=%j', async (app) => {
		const response = await get(`/pending?error=account_pending&app=${encodeURIComponent(app)}`);
		expect(await response.text()).not.toContain('<form');
		expect(response.headers.get('content-security-policy')).toContain("form-action 'none'");
	});
});

describe('static assets', () => {
	it('serves the pending stylesheet with the no-referrer policy', async () => {
		const response = await get('/pending.css');
		expect(response.status).toBe(200);
		expect(response.headers.get('content-type')).toContain('text/css');
		expect(response.headers.get('referrer-policy')).toBe('no-referrer');
	});
});

describe('everything else', () => {
	it.each(['/', '/pending/', '/pending.html', '/api/auth/callback/github', '/api/auth/session', '/api/auth/callback/google/extra'])(
		'returns 404 for %s',
		async (path) => {
			const response = await get(path);
			expect(response.status).toBe(404);
			expect(response.headers.get('referrer-policy')).toBe('no-referrer');
		},
	);

	it('returns 404 for non-GET requests to the callback path', async () => {
		const response = await get(CALLBACK, { method: 'POST' });
		expect(response.status).toBe(404);
	});
});
