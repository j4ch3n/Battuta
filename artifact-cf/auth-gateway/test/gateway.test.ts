import { env, exports } from 'cloudflare:workers';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
	CALLBACK_ORIGIN,
	advanceClock,
	appGateway,
	appProps,
	appRequest,
	callbackGateway,
	completeSignIn,
	cookieHeader,
	freshAppId,
	originFor,
	prepareApp,
	sessionCount,
	setSwitch,
	userRow,
} from './helpers';
import { registerApp } from '../src/registry';
import { createAppAuth } from '../src/auth';

afterEach(() => {
	vi.unstubAllGlobals();
});

async function rejectionOf(promise: Promise<unknown>): Promise<unknown> {
	return promise.then(
		() => undefined,
		(error: unknown) => error,
	);
}

const ALICE = { sub: 'google-alice', email: 'alice@example.com', name: 'Alice' };

describe('app registration', () => {
	it('creates the user pool and registry row once, and stays idempotent', async () => {
		const appId = freshAppId('reg');
		await appGateway(appId).getSession({});
		await appGateway(appId).getSession({});

		const tables = await env.AUTH_DB.prepare("SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE ?1 ORDER BY name")
			.bind(`app_${appId.replaceAll('-', '_')}_%`)
			.all<{ name: string }>();
		expect(tables.results.map((row) => row.name)).toEqual(
			expect.arrayContaining([
				`app_${appId.replaceAll('-', '_')}_user`,
				`app_${appId.replaceAll('-', '_')}_session`,
				`app_${appId.replaceAll('-', '_')}_account`,
				`app_${appId.replaceAll('-', '_')}_verification`,
			]),
		);

		const registry = await env.AUTH_DB.prepare('SELECT origin, providers_json FROM _platform_apps WHERE app_id = ?1').bind(appId).all();
		expect(registry.results).toEqual([{ origin: originFor(appId), providers_json: '["google"]' }]);
	});

	it('keeps owner switches when an app is registered again', async () => {
		const appId = freshAppId('keep');
		await prepareApp(appId, 1);
		await setSwitch(appId, 'enabled', 1);
		await registerApp(env, appProps(appId));
		const row = await env.AUTH_DB.prepare('SELECT default_user_active, enabled FROM _platform_apps WHERE app_id = ?1')
			.bind(appId)
			.first<{ default_user_active: number; enabled: number }>();
		expect(row).toEqual({ default_user_active: 1, enabled: 1 });
	});

	it('refuses HTTP and returns no session once the owner disables the app', async () => {
		const appId = freshAppId('off');
		await prepareApp(appId, 1);
		await setSwitch(appId, 'enabled', 0);
		const response = await appRequest(appId, '/api/auth/get-session');
		expect(response.status).toBe(403);
		expect(await appGateway(appId).getSession({})).toBeNull();
	});

	it.each([
		['missing props', undefined],
		['a bad slug', { ...appProps('ok'), appId: 'Bad_Slug' }],
		['an origin outside the public domain', { ...appProps('ok'), origin: 'https://ok.evil.com' }],
		['an unknown provider', { ...appProps('ok'), providers: ['github'] }],
	])('rejects %s at the RPC boundary', async (_label, props) => {
		const gateway = exports.AuthGateway({ props: props as never });
		expect(await rejectionOf(gateway.getSession({}))).toBeInstanceOf(Error);
	});
});

describe('new users with default_user_active = 0', () => {
	it('stores the user disabled, ignores a client-sent enabled flag, creates no session and goes to pending', async () => {
		const appId = freshAppId('pend');
		await prepareApp(appId, 0);
		const { appResponse } = await completeSignIn(appId, ALICE, { enabled: true });

		expect(appResponse.status).toBe(302);
		expect(appResponse.headers.get('location')).toBe(`${CALLBACK_ORIGIN}/pending?error=account_pending&app=${appId}`);
		expect((await userRow(appId, ALICE.email))?.enabled).toBe(0);
		expect(await sessionCount(appId)).toBe(0);
		expect(appResponse.headers.getSetCookie().some((cookie) => cookie.includes('.session_token=;'))).toBe(true);
	});

	it('signs the user in once the owner activates them by SQL', async () => {
		const appId = freshAppId('act');
		await prepareApp(appId, 0);
		await completeSignIn(appId, ALICE);
		const user = await userRow(appId, ALICE.email);
		await env.AUTH_DB.prepare(`UPDATE app_${appId.replaceAll('-', '_')}_user SET enabled = 1 WHERE id = ?1`)
			.bind(user?.id)
			.run();

		const { appResponse } = await completeSignIn(appId, ALICE);
		expect(appResponse.headers.get('location')).toBe(`${originFor(appId)}/`);
		expect(await sessionCount(appId)).toBe(1);
	});

	it('makes getSession return null after the owner disables an active user', async () => {
		const appId = freshAppId('dis');
		await prepareApp(appId, 0);
		await completeSignIn(appId, ALICE);
		const prefix = appId.replaceAll('-', '_');
		const user = await userRow(appId, ALICE.email);
		await env.AUTH_DB.prepare(`UPDATE app_${prefix}_user SET enabled = 1 WHERE id = ?1`).bind(user?.id).run();
		const signedIn = await completeSignIn(appId, ALICE);
		const cookie = cookieHeader(signedIn.appResponse);
		expect(await appGateway(appId).getSession({ cookie })).not.toBeNull();

		await env.AUTH_DB.prepare(`UPDATE app_${prefix}_user SET enabled = 0 WHERE id = ?1`).bind(user?.id).run();
		expect(await appGateway(appId).getSession({ cookie })).toBeNull();
		const body = await (await appRequest(appId, '/api/auth/get-session', { cookie })).text();
		expect(body).toBe('null');
	});
});

describe('new users with default_user_active = 1', () => {
	it('stores the user active and creates a session immediately', async () => {
		const appId = freshAppId('live');
		await prepareApp(appId, 1);
		const { appResponse } = await completeSignIn(appId, ALICE);

		expect((await userRow(appId, ALICE.email))?.enabled).toBe(1);
		expect(appResponse.headers.get('location')).toBe(`${originFor(appId)}/`);
		expect(await sessionCount(appId)).toBe(1);
		const session = await appGateway(appId).getSession({ cookie: cookieHeader(appResponse) });
		expect(session?.user.email).toBe(ALICE.email);
	});

	it('refuses a brand-new Google user whose email Google has not verified, with no enabled user and no session', async () => {
		const appId = freshAppId('unverified');
		await prepareApp(appId, 1);
		const email = 'unverified@example.com';
		const { appResponse } = await completeSignIn(appId, { ...ALICE, email, email_verified: false });

		expect(appResponse.headers.get('location')).toContain('error=account_not_linked');
		expect(await userRow(appId, email)).toBeNull();
		expect(await sessionCount(appId)).toBe(0);
	});

	it('uses host-only ba- cookies with no Domain attribute', async () => {
		const appId = freshAppId('ck');
		await prepareApp(appId, 1);
		const { appResponse } = await completeSignIn(appId, ALICE);
		const cookies = appResponse.headers.getSetCookie();
		expect(cookies.length).toBeGreaterThan(0);
		for (const cookie of cookies) {
			expect(cookie).toMatch(new RegExp(`^__Secure-ba-app_${appId.replaceAll('-', '_')}\\.`));
			expect(cookie).toMatch(/;\s*HttpOnly/i);
			expect(cookie).toMatch(/;\s*Secure/i);
			expect(cookie).not.toMatch(/;\s*domain=/i);
		}
	});

	it('does not accept a session cookie from app A on app B', async () => {
		const appA = freshAppId('ia');
		const appB = freshAppId('ib');
		await prepareApp(appA, 1);
		await prepareApp(appB, 1);
		const { appResponse } = await completeSignIn(appA, ALICE);
		expect(await appGateway(appA).getSession({ cookie: cookieHeader(appResponse) })).not.toBeNull();
		expect(await appGateway(appB).getSession({ cookie: cookieHeader(appResponse) })).toBeNull();
	});
});

describe('account linking policy', () => {
	it('sets the linking policy explicitly rather than inheriting the library default', async () => {
		const appId = freshAppId('linking');
		const row = { default_user_active: 1, enabled: 1 } as Parameters<typeof createAppAuth>[3];
		const auth = await createAppAuth(env, { waitUntil: () => {} }, appProps(appId), row);
		expect(auth.options.account?.accountLinking).toMatchObject({ enabled: true, allowDifferentEmails: false });
	});
});

describe('existing users whose Google email is unverified', () => {
	it('refuses the Google sign-in of a user whose Google link is already in place, and starts no new session', async () => {
		const appId = freshAppId('unverified-linked');
		await prepareApp(appId, 1);
		const email = 'linked-unverified@example.com';
		await completeSignIn(appId, { ...ALICE, email, email_verified: true });
		expect(await sessionCount(appId)).toBe(1);

		const { appResponse } = await completeSignIn(appId, { ...ALICE, email, email_verified: false });
		expect(appResponse.headers.get('location')).toContain('error=account_not_linked');
		expect(await sessionCount(appId)).toBe(1);
		expect((await userRow(appId, email))?.enabled).toBe(1);
	});
});

describe('getUsersByIds', () => {
	it('deduplicates ids and returns no email', async () => {
		const appId = freshAppId('users');
		await prepareApp(appId, 1);
		await completeSignIn(appId, ALICE);
		await completeSignIn(appId, { sub: 'google-bob', email: 'bob@example.com', name: 'Bob' });
		const alice = await userRow(appId, ALICE.email);
		const bob = await userRow(appId, 'bob@example.com');

		const users = await appGateway(appId).getUsersByIds([alice!.id, alice!.id, bob!.id]);
		expect(users).toHaveLength(2);
		for (const user of users) expect(Object.keys(user).sort()).toEqual(['enabled', 'id', 'image', 'name']);
	});

	it('refuses more than 100 distinct ids and accepts 100 with duplicates', async () => {
		const appId = freshAppId('cap');
		await prepareApp(appId, 1);
		const many = Array.from({ length: 101 }, (_, index) => `id-${index}`);
		expect(await rejectionOf(appGateway(appId).getUsersByIds(many))).toBeInstanceOf(RangeError);
		const duplicated = Array.from({ length: 150 }, (_, index) => `id-${index % 100}`);
		await expect(appGateway(appId).getUsersByIds(duplicated)).resolves.toEqual([]);
	});

	it('binds ids as values rather than building SQL from them', async () => {
		const appId = freshAppId('bind');
		await prepareApp(appId, 1);
		await completeSignIn(appId, ALICE);
		await expect(appGateway(appId).getUsersByIds(["x' OR '1'='1"])).resolves.toEqual([]);
	});
});

describe('oauth-callback role', () => {
	it('forwards the Google callback with no-store headers and keeps other paths and methods closed', async () => {
		const gateway = callbackGateway();
		const ok = await gateway.fetch(new Request(`${CALLBACK_ORIGIN}/api/auth/callback/google?state=invalid`, { redirect: 'manual' }));
		expect(ok.headers.get('referrer-policy')).toBe('no-referrer');
		expect(ok.headers.get('cache-control')).toBe('no-store');

		expect((await gateway.fetch(new Request(`${CALLBACK_ORIGIN}/api/auth/sign-in/social`))).status).toBe(404);
		expect((await gateway.fetch(new Request(`${CALLBACK_ORIGIN}/api/auth/callback/google`, { method: 'POST' }))).status).toBe(404);
	});

	it('refuses app-only RPC methods', async () => {
		const gateway = callbackGateway();
		expect(await rejectionOf(gateway.getSession({}))).toBeInstanceOf(Error);
		expect(await rejectionOf(gateway.getUsersByIds(['x']))).toBeInstanceOf(Error);
	});
});

describe('unbound entrypoint', () => {
	it('returns 404 from the default export', async () => {
		const response = await exports.default.fetch(new Request('https://auth-gateway.invalid/'));
		expect(response.status).toBe(404);
	});
});

describe('pending sign-out', () => {
	it('clears every auth cookie for the app and redirects to its home', async () => {
		const appId = freshAppId('leave');
		await prepareApp(appId, 0);
		const response = await appRequest(appId, '/api/auth/pending-sign-out', { method: 'POST' });
		expect(response.status).toBe(303);
		expect(response.headers.get('location')).toBe(`${originFor(appId)}/`);
		const cleared = response.headers.getSetCookie();
		const prefix = `__Secure-ba-app_${appId.replaceAll('-', '_')}.`;
		expect(cleared.some((cookie) => cookie.startsWith(`${prefix}session_token=;`))).toBe(true);
		expect(cleared.every((cookie) => cookie.startsWith(prefix) && cookie.includes('Max-Age=0'))).toBe(true);
	});

	it('refuses other methods', async () => {
		const appId = freshAppId('leave-get');
		await prepareApp(appId, 0);
		expect((await appRequest(appId, '/api/auth/pending-sign-out')).status).toBe(405);
	});
});

describe('appOrigin', () => {
	it('returns a registered app origin to the callback host only', async () => {
		const appId = freshAppId('origin');
		await prepareApp(appId, 0);
		expect(await callbackGateway().appOrigin(appId)).toBe(originFor(appId));
		expect(await rejectionOf(appGateway(appId).appOrigin(appId))).toBeInstanceOf(Error);
	});

	it.each(['unknown-app', '../x', 'Bad'])('returns null for %s', async (appId) => {
		expect(await callbackGateway().appOrigin(appId)).toBeNull();
	});

	it('returns null for a disabled app', async () => {
		const appId = freshAppId('origin-off');
		await prepareApp(appId, 0);
		await setSwitch(appId, 'enabled', 0);
		expect(await callbackGateway().appOrigin(appId)).toBeNull();
	});
});
