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

	it('shows the same failure message for every cause, including account_not_linked, unknown codes and no code', async () => {
		const generic = await pendingBody('error=state_mismatch&app=notes');
		for (const query of ['error=account_not_linked&app=notes', 'error=made_up_code&app=notes', 'app=notes']) {
			expect(await pendingBody(query)).toBe(generic);
		}
	});

	it('keeps the account_pending waiting page distinct from the failure message', async () => {
		const waiting = await pendingBody('error=account_pending&app=notes');
		const failed = await pendingBody('error=account_not_linked&app=notes');
		expect(waiting).toContain("You're signed up");
		expect(failed).not.toContain("You're signed up");
	});

	it.each([undefined, '', 'account_pending_extra', 'ACCOUNT_PENDING'])('uses the generic message for error=%j', async (error) => {
		const generic = await pendingBody('error=state_mismatch&app=notes');
		const body = await pendingBody(error === undefined ? 'app=notes' : `error=${encodeURIComponent(error)}&app=notes`);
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
	])('returns 404 for a non-slug app value: %j', async (app) => {
		const response = await get(`/pending?error=account_pending&app=${encodeURIComponent(app)}`);
		expect(response.status).toBe(404);
		expect(await response.text()).toBe('');
	});

	it.each(['error=account_pending', 'error=account_pending&app=unknown-app', ''])(
		'returns 404 without a registered app: %j',
		async (query) => {
			expect((await get(`/pending?${query}`)).status).toBe(404);
		},
	);

	it('shows the registered app slug as text', async () => {
		const body = await pendingBody('error=account_pending&app=notes');
		expect(body).toContain('notes');
	});

	it('does not reflect a hostile error value', async () => {
		const body = await pendingBody(`error=${encodeURIComponent('<img src=x onerror=alert(1)>')}&app=notes`);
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
