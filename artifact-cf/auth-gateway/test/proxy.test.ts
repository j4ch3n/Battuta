import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	CALLBACK_ORIGIN,
	advanceClock,
	appRequest,
	callbackGateway,
	cookieHeader,
	freshAppId,
	originFor,
	sessionCount,
	startSignIn,
	stubGoogle,
	userRow,
	appGateway,
	completeSignIn,
	env,
} from './helpers';

afterEach(() => {
	vi.unstubAllGlobals();
});

const ALICE = { sub: 'google-alice', email: 'alice@example.com', name: 'Alice' };

async function prepareApp(appId: string) {
	await appGateway(appId).getSession({});
	await env.AUTH_DB.prepare('UPDATE _platform_apps SET default_user_active = 1 WHERE app_id = ?1').bind(appId).run();
	advanceClock(16_000);
}

// Runs the sign-in up to the proxy hop and returns the app-bound URL that auth-callback hands back.
async function proxyHop(appId: string) {
	stubGoogle(ALICE);
	const { cookie, googleUrl } = await startSignIn(appId);
	const callback = new URL(`${CALLBACK_ORIGIN}/api/auth/callback/google`);
	callback.search = new URLSearchParams({ code: 'test-code', state: googleUrl.searchParams.get('state') ?? '' }).toString();
	const forwarded = await callbackGateway().fetch(new Request(callback, { headers: { cookie }, redirect: 'manual' }));
	const location = forwarded.headers.get('location');
	if (!location) throw new Error(`No proxy redirect (status ${forwarded.status})`);
	return { cookie, location: new URL(location) };
}

function hasSessionCookie(response: Response) {
	return response.headers.getSetCookie().some((cookie) => cookie.includes('.session_token=') && !cookie.includes('Max-Age=0'));
}

describe('oAuth proxy profile', () => {
	it('refuses a profile issued for app A at app B', async () => {
		const appA = freshAppId('pa');
		const appB = freshAppId('pb');
		await prepareApp(appA);
		await prepareApp(appB);
		const { location } = await proxyHop(appA);

		const onB = new URL(location.toString());
		onB.host = new URL(originFor(appB)).host;
		const response = await appRequest(appB, `${onB.pathname}${onB.search}`);

		expect(hasSessionCookie(response)).toBe(false);
		expect(await sessionCount(appB)).toBe(0);
	});

	it('refuses a tampered profile', async () => {
		const appId = freshAppId('tamper');
		await prepareApp(appId);
		const { cookie, location } = await proxyHop(appId);
		const profile = location.searchParams.get('profile') ?? '';
		const flipped = profile.slice(0, -1) + (profile.endsWith('0') ? '1' : '0');
		location.searchParams.set('profile', flipped);

		const response = await appRequest(appId, `${location.pathname}${location.search}`, { cookie });
		expect(response.headers.get('location')).toContain('error=');
		expect(hasSessionCookie(response)).toBe(false);
		expect(await sessionCount(appId)).toBe(0);
	});

	it('refuses an expired profile', async () => {
		const appId = freshAppId('expire');
		await prepareApp(appId);
		const { cookie, location } = await proxyHop(appId);

		advanceClock(31_000);
		const response = await appRequest(appId, `${location.pathname}${location.search}`, { cookie });
		expect(response.headers.get('location')).toContain('error=');
		expect(hasSessionCookie(response)).toBe(false);
	});

	it('accepts a fresh profile for the app that issued it', async () => {
		const appId = freshAppId('fresh');
		await prepareApp(appId);
		const { appResponse } = await completeSignIn(appId, ALICE);
		expect(appResponse.headers.get('location')).toBe(`${originFor(appId)}/`);
		expect((await userRow(appId, ALICE.email))?.status).toBe('active');
	});
});

describe('callback host', () => {
	it('never sets a session cookie on the auth host', async () => {
		const appId = freshAppId('cookies');
		await prepareApp(appId);
		stubGoogle(ALICE);
		const { cookie, googleUrl } = await startSignIn(appId);
		const callback = new URL(`${CALLBACK_ORIGIN}/api/auth/callback/google`);
		callback.search = new URLSearchParams({ code: 'test-code', state: googleUrl.searchParams.get('state') ?? '' }).toString();
		const forwarded = await callbackGateway().fetch(new Request(callback, { headers: { cookie }, redirect: 'manual' }));
		expect(forwarded.status).toBe(302);
		expect(hasSessionCookie(forwarded)).toBe(false);
		expect(cookieHeader(forwarded)).not.toContain('session_token');
	});

	it('sends a callback without valid state to the pending page', async () => {
		const forwarded = await callbackGateway().fetch(
			new Request(`${CALLBACK_ORIGIN}/api/auth/callback/google?code=x&state=forged`, { redirect: 'manual' }),
		);
		expect(forwarded.status).toBe(302);
		expect(new URL(forwarded.headers.get('location') ?? '').href.startsWith(`${CALLBACK_ORIGIN}/pending`)).toBe(true);
	});
});
