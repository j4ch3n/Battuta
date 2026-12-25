import { env } from 'cloudflare:workers';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	advanceClock,
	appGateway,
	appRequest,
	completeSignIn,
	cookieHeader,
	freshAppId,
	prepareApp,
	sentEmails,
	sessionCount,
	stubGoogle,
	userRow,
} from './helpers';

const ALICE = { sub: 'google-alice', email: 'alice@example.com', name: 'Alice' };

let ipCounter = 0;
// Each test gets its own client IP so the per-IP cap never leaks between tests.
function nextIp(): string {
	ipCounter += 1;
	return `10.9.${Math.floor(ipCounter / 250)}.${ipCounter % 250}`;
}

function sendCode(appId: string, email: string, ip: string, body: Record<string, unknown> = {}) {
	return appRequest(appId, '/api/auth/email-otp/send-verification-otp', {
		method: 'POST',
		headers: { 'content-type': 'application/json', 'cf-connecting-ip': ip },
		body: JSON.stringify({ email, type: 'sign-in', ...body }),
	});
}

function verifyCode(appId: string, email: string, otp: string) {
	return appRequest(appId, '/api/auth/sign-in/email-otp', {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: JSON.stringify({ email, otp }),
	});
}

function emailedCode(email: string): string {
	const mail = sentEmails.filter((sent) => sent.to.includes(email)).at(-1);
	const match = mail ? /\b(\d{6})\b/.exec(mail.text) : null;
	if (!match) throw new Error(`No code was sent to ${email}`);
	return match[1];
}

function wrongCode(code: string): string {
	return code === '000000' ? '111111' : '000000';
}

// Row switches and the send gap are measured on the test clock, so each test starts from a fresh offset.
beforeEach(() => {
	sentEmails.length = 0;
	stubGoogle(ALICE);
});

afterEach(() => {
	vi.useRealTimers();
	vi.unstubAllGlobals();
});

describe.each([
	[1, 'signs a new code user in with the emailed code'],
	[0, 'holds a new code user pending and creates no session'],
] as const)('new code users with default_user_active = %i', (defaultUserActive, label) => {
	it(`${label}`, async () => {
		const appId = freshAppId(`code-${defaultUserActive}`);
		const email = `new-${defaultUserActive}@example.com`;
		await prepareApp(appId, defaultUserActive);

		expect((await sendCode(appId, email, nextIp())).status).toBe(200);
		const response = await verifyCode(appId, email, emailedCode(email));
		const row = await userRow(appId, email);
		expect(row?.enabled).toBe(defaultUserActive);

		if (defaultUserActive === 1) {
			expect(response.status).toBe(200);
			const session = await appRequest(appId, '/api/auth/get-session', { cookie: cookieHeader(response) });
			expect(await session.json()).toMatchObject({ user: { email } });
		} else {
			expect(response.status).toBe(302);
			expect(response.headers.get('location')).toContain('error=account_pending');
			expect(await sessionCount(appId)).toBe(0);
		}
	});
});

describe('code guessing and expiry', () => {
	it('refuses the code a second time once it has been used', async () => {
		const appId = freshAppId('single-use');
		const email = 'single@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, email, nextIp());
		const code = emailedCode(email);
		expect((await verifyCode(appId, email, code)).status).toBe(200);
		expect((await verifyCode(appId, email, code)).status).not.toBe(200);
	});

	it('answers a wrong code the same way, in status and body, for a known and an unknown address', async () => {
		const appId = freshAppId('wrong-same');
		const known = 'wrong-known@example.com';
		const unknown = 'wrong-unknown@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, known, nextIp());
		await verifyCode(appId, known, emailedCode(known));
		advanceClock(61_000);
		await sendCode(appId, unknown, nextIp());

		const knownWrong = await verifyCode(appId, known, wrongCode(emailedCode(known)));
		const unknownWrong = await verifyCode(appId, unknown, wrongCode(emailedCode(unknown)));
		expect(knownWrong.status).not.toBe(200);
		expect(unknownWrong.status).toBe(knownWrong.status);
		expect(await unknownWrong.text()).toBe(await knownWrong.text());
	});

	it('answers a wrong code the same way when both addresses hold a live, unused code', async () => {
		const appId = freshAppId('wrong-live');
		const known = 'live-known@example.com';
		const unknown = 'live-unknown@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, known, nextIp());
		advanceClock(61_000);
		await sendCode(appId, unknown, nextIp());

		const knownWrong = await verifyCode(appId, known, wrongCode(emailedCode(known)));
		const unknownWrong = await verifyCode(appId, unknown, wrongCode(emailedCode(unknown)));
		expect(knownWrong.status).not.toBe(200);
		expect(unknownWrong.status).toBe(knownWrong.status);
		expect(await unknownWrong.text()).toBe(await knownWrong.text());
	});

	it('still accepts the right code after four wrong guesses', async () => {
		const appId = freshAppId('four-wrong');
		const email = 'four@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, email, nextIp());
		const code = emailedCode(email);
		for (let i = 0; i < 4; i += 1) expect((await verifyCode(appId, email, wrongCode(code))).status).not.toBe(200);
		expect((await verifyCode(appId, email, code)).status).toBe(200);
	});

	it('refuses the right code after five wrong guesses', async () => {
		const appId = freshAppId('five-wrong');
		const email = 'five@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, email, nextIp());
		const code = emailedCode(email);
		for (let i = 0; i < 5; i += 1) await verifyCode(appId, email, wrongCode(code));
		expect((await verifyCode(appId, email, code)).status).not.toBe(200);
	});

	it('refuses a code after its ten-minute window', async () => {
		const appId = freshAppId('expiry');
		const email = 'expiry@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, email, nextIp());
		const code = emailedCode(email);
		vi.useFakeTimers({ toFake: ['Date'] });
		vi.setSystemTime(Date.now() + 601_000);
		expect((await verifyCode(appId, email, code)).status).not.toBe(200);
	});
});

describe('send response and caps', () => {
	it('answers a known and an unknown address with the same response', async () => {
		const appId = freshAppId('neutral');
		const known = 'known@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, known, nextIp());
		await verifyCode(appId, known, emailedCode(known));
		advanceClock(61_000);

		const knownResponse = await sendCode(appId, known, nextIp());
		const unknownResponse = await sendCode(appId, 'unknown@example.com', nextIp());
		expect(knownResponse.status).toBe(200);
		expect(unknownResponse.status).toBe(knownResponse.status);
		expect(await unknownResponse.json()).toEqual(await knownResponse.json());
	});

	it('refuses a second code to one address within 60 seconds with the same response and sends nothing', async () => {
		const appId = freshAppId('gap');
		const email = 'gap@example.com';
		await prepareApp(appId, 1);
		const first = await sendCode(appId, email, nextIp());
		const firstBody = await first.json();
		const second = await sendCode(appId, email, nextIp());
		expect(second.status).toBe(200);
		expect(await second.json()).toEqual(firstBody);
		expect(sentEmails.filter((sent) => sent.to.includes(email))).toHaveLength(1);
	});

	it('refuses a code past the per-address hourly cap once the minimum gap is respected', async () => {
		const appId = freshAppId('address-cap');
		const email = 'cap@example.com';
		await prepareApp(appId, 1);
		expect((await sendCode(appId, email, nextIp())).status).toBe(200);
		advanceClock(61_000);
		expect((await sendCode(appId, email, nextIp())).status).toBe(200);
		advanceClock(61_000);
		const refused = await sendCode(appId, email, nextIp());
		expect(refused.status).toBe(200);
		expect(await refused.json()).toEqual({ success: true });
		expect(sentEmails.filter((sent) => sent.to.includes(email))).toHaveLength(2);
	});

	it('refuses a code past the per-IP hourly cap across addresses, with the same response', async () => {
		const appId = freshAppId('ip-cap');
		await prepareApp(appId, 1);
		const ip = nextIp();
		for (const address of ['one', 'two', 'three']) {
			expect((await sendCode(appId, `${address}@example.com`, ip)).status).toBe(200);
		}
		const refused = await sendCode(appId, 'four@example.com', ip);
		expect(refused.status).toBe(200);
		expect(await refused.json()).toEqual({ success: true });
		expect(sentEmails.some((sent) => sent.to.includes('four@example.com'))).toBe(false);
	});
});

describe('blocked OTP routes', () => {
	it.each([
		['the send route for a forget-password code', '/api/auth/email-otp/send-verification-otp', { type: 'forget-password' }],
		['the send route for an email-verification code', '/api/auth/email-otp/send-verification-otp', { type: 'email-verification' }],
		['the change-email route', '/api/auth/email-otp/change-email', {}],
		['the verify-email route', '/api/auth/email-otp/verify-email', { otp: '123456' }],
	])('refuses %s and sends nothing', async (_label, path, extra) => {
		const appId = freshAppId('blocked');
		const email = 'blocked@example.com';
		await prepareApp(appId, 1);
		const response = await appRequest(appId, path, {
			method: 'POST',
			headers: { 'content-type': 'application/json', 'cf-connecting-ip': nextIp() },
			body: JSON.stringify({ email, type: 'sign-in', ...extra }),
		});
		expect(response.status).toBe(404);
		expect(sentEmails.filter((sent) => sent.to.includes(email))).toHaveLength(0);
	});

	// The plugin serves a password-reset code for any existing user, so the send only stays blocked if the hook refuses it.
	it('refuses a password-reset code for an existing user and sends nothing new', async () => {
		const appId = freshAppId('blocked-reset');
		const email = 'reset@example.com';
		await prepareApp(appId, 1);
		await sendCode(appId, email, nextIp());
		expect((await verifyCode(appId, email, emailedCode(email))).status).toBe(200);
		expect(sentEmails.filter((sent) => sent.to.includes(email))).toHaveLength(1);

		const response = await appRequest(appId, '/api/auth/email-otp/request-password-reset', {
			method: 'POST',
			headers: { 'content-type': 'application/json', 'cf-connecting-ip': nextIp() },
			body: JSON.stringify({ email }),
		});
		expect(response.status).toBe(404);
		expect(sentEmails.filter((sent) => sent.to.includes(email))).toHaveLength(1);
	});
});

describe('Google linking to a code user', () => {
	it.each([
		[false, 'refuses to link an email Google has not verified'],
		[true, 'links an email Google has verified'],
	])('%s: %s', async (googleVerified, _label) => {
		const appId = freshAppId(`link-${googleVerified}`);
		// Each case has its own address, so the per-address send gap never carries between them.
		const email = `linked-${googleVerified}@example.com`;
		await appGateway(appId).getSession({});
		await env.AUTH_DB.prepare('UPDATE _platform_apps SET default_user_active = 1 WHERE app_id = ?1').bind(appId).run();
		advanceClock(16_000);
		// The existing user is a real code user: its own OTP sign-in verifies the address.
		await sendCode(appId, email, nextIp());
		expect((await verifyCode(appId, email, emailedCode(email))).status).toBe(200);
		const existing = await userRow(appId, email);
		const prefix = `app_${appId.replaceAll('-', '_')}`;

		const { appResponse } = await completeSignIn(appId, { ...ALICE, email, email_verified: googleVerified });
		const linked = await env.AUTH_DB.prepare(`SELECT count(*) AS n FROM ${prefix}_account WHERE userId = ?1 AND providerId = 'google'`)
			.bind(existing?.id)
			.first<{ n: number }>();
		const users = await env.AUTH_DB.prepare(`SELECT count(*) AS n FROM ${prefix}_user WHERE email = ?1`).bind(email).first<{ n: number }>();

		expect(users?.n).toBe(1);
		if (googleVerified) {
			expect(linked?.n).toBe(1);
		} else {
			expect(linked?.n).toBe(0);
			expect(appResponse.headers.get('location')).toContain('error=account_not_linked');
		}
	});
});

// Sending mail needs both settings, so a gateway missing either one refuses to serve at all instead of
// silently running without email sign-in.
const UNSET_STATES = [
	['missing', undefined],
	['empty', ''],
] as const;
const GATEWAY_CALLS = {
	'an app route': (appId: string) => appRequest(appId, '/api/auth/get-session'),
	'the session call': (appId: string) => appGateway(appId).getSession({}),
} as const;

describe.each(['RESEND_API_KEY', 'AUTH_EMAIL_FROM'] as const)('gateway with %s unset', (setting) => {
	const settings = env as unknown as Record<string, string | undefined>;
	let saved: string | undefined;

	beforeEach(() => {
		saved = settings[setting];
	});

	afterEach(() => {
		settings[setting] = saved;
	});

	const cases = Object.entries(GATEWAY_CALLS).flatMap(([route, call]) =>
		UNSET_STATES.map(([state, value]) => [route, state, value, call] as const),
	);

	it.each(cases)('refuses %s (%s) with an error that names the setting and no secret', async (_route, _state, value, call) => {
		const appId = freshAppId(`unset-${setting.toLowerCase().replaceAll('_', '-')}`);
		if (value === undefined) delete settings[setting];
		else settings[setting] = value;

		const error = await call(appId).then(
			() => null,
			(caught: unknown) => caught,
		);
		expect(error).toBeInstanceOf(Error);
		const message = (error as Error).message;
		expect(message).toContain(setting);
		for (const secret of [env.AUTH_MASTER_SECRET, env.OAUTH_PROXY_SECRET, env.GOOGLE_CLIENT_SECRET]) {
			expect(message).not.toContain(secret);
		}
		expect(sentEmails).toHaveLength(0);
	});
});

// Guards our dependence on better-auth's revokeUnprovenAccountAccess (1.7.31): a Google link made before the address
// was proven must not survive a code sign-in that proves it. If a library upgrade drops this behaviour, this test fails.
describe('revoking Google links made before the address was proven', () => {
	it('strips the unverified Google link when a code sign-in proves the address', async () => {
		const appId = freshAppId('revoke-google');
		const email = 'revoke@example.com';
		await prepareApp(appId, 1);
		const prefix = `app_${appId.replaceAll('-', '_')}`;

		// Google's unverified email is refused for a new user, so the link is made by a verified sign-in. The address is
		// then marked unproven in the database, the state an older unverified row is left in.
		const { appResponse: googleSession } = await completeSignIn(appId, { ...ALICE, email, email_verified: true });
		const googleCookie = cookieHeader(googleSession);
		await env.AUTH_DB.prepare(`UPDATE ${prefix}_user SET emailVerified = 0 WHERE email = ?1`).bind(email).run();
		expect(await appGateway(appId).getSession({ cookie: googleCookie })).not.toBeNull();
		const before = await env.AUTH_DB.prepare(`SELECT id, emailVerified FROM ${prefix}_user WHERE email = ?1`)
			.bind(email)
			.first<{ id: string; emailVerified: number }>();
		const linkedBefore = await env.AUTH_DB.prepare(
			`SELECT count(*) AS n FROM ${prefix}_account WHERE userId = ?1 AND providerId = 'google'`,
		)
			.bind(before?.id)
			.first<{ n: number }>();
		expect(before?.emailVerified).toBe(0);
		expect(linkedBefore?.n).toBe(1);

		expect((await sendCode(appId, email, nextIp())).status).toBe(200);
		expect((await verifyCode(appId, email, emailedCode(email))).status).toBe(200);

		const after = await env.AUTH_DB.prepare(`SELECT id, emailVerified FROM ${prefix}_user WHERE email = ?1`)
			.bind(email)
			.first<{ id: string; emailVerified: number }>();
		const accountsAfter = await env.AUTH_DB.prepare(`SELECT count(*) AS n FROM ${prefix}_account WHERE userId = ?1`)
			.bind(after?.id)
			.first<{ n: number }>();
		expect(after?.id).toBe(before?.id);
		expect(after?.emailVerified).toBe(1);
		expect(accountsAfter?.n).toBe(0);
		// revokeUnprovenAccountAccess also deletes the sessions the unproven address already holds.
		expect(await appGateway(appId).getSession({ cookie: googleCookie })).toBeNull();
		expect(await sessionCount(appId)).toBe(1);
	});
});

describe('code format and the route-level daily cap', () => {
	it('emails a code of exactly six digits', async () => {
		const appId = freshAppId('six-digits');
		const email = 'six@example.com';
		await prepareApp(appId, 1);

		expect((await sendCode(appId, email, nextIp())).status).toBe(200);
		expect(emailedCode(email)).toMatch(/^\d{6}$/);
	});

	describe('global daily cap', () => {
		const DAY_MS = 86_400_000;
		const DAILY_CAP = 4;
		// The test config sets the day cap to 1000, so the cap is lowered here for this block only.
		const capEnv = env as { EMAIL_CODE_MAX_PER_DAY?: string };
		let savedCap: string | undefined;

		beforeEach(() => {
			savedCap = capEnv.EMAIL_CODE_MAX_PER_DAY;
			capEnv.EMAIL_CODE_MAX_PER_DAY = String(DAILY_CAP);
		});

		afterEach(() => {
			capEnv.EMAIL_CODE_MAX_PER_DAY = savedCap;
		});

		it('refuses the send through the route after the global daily cap across addresses', async () => {
			const appId = freshAppId('day-cap');
			await prepareApp(appId, 1);
			// Earlier tests in this file already counted sends on today's UTC day. Moving the clock a full day
			// forward starts a window that holds none of them.
			advanceClock(DAY_MS);

			for (let i = 0; i < DAILY_CAP; i += 1) {
				expect((await sendCode(appId, `day-${i}@example.com`, nextIp())).status).toBe(200);
			}
			expect(sentEmails).toHaveLength(DAILY_CAP);

			const refused = await sendCode(appId, 'day-over@example.com', nextIp());
			expect(refused.status).toBe(200);
			expect(await refused.json()).toEqual({ success: true });
			expect(sentEmails).toHaveLength(DAILY_CAP);
			expect(sentEmails.some((sent) => sent.to.includes('day-over@example.com'))).toBe(false);
		});

		// The cap is reserved before the send is issued, so a send Resend refuses still uses a slot.
		it('counts a send that Resend refused toward the daily cap', async () => {
			const appId = freshAppId('failed-send');
			await prepareApp(appId, 1);
			advanceClock(DAY_MS);
			vi.mocked(globalThis.fetch).mockResolvedValueOnce(new Response('unavailable', { status: 500 }));

			await sendCode(appId, 'failed@example.com', nextIp());
			expect(sentEmails.some((sent) => sent.to.includes('failed@example.com'))).toBe(false);

			for (let i = 0; i < DAILY_CAP - 1; i += 1) {
				expect((await sendCode(appId, `after-failure-${i}@example.com`, nextIp())).status).toBe(200);
			}
			expect(sentEmails).toHaveLength(DAILY_CAP - 1);

			const refused = await sendCode(appId, 'after-failure-over@example.com', nextIp());
			expect(refused.status).toBe(200);
			expect(await refused.json()).toEqual({ success: true });
			expect(sentEmails).toHaveLength(DAILY_CAP - 1);
		});
	});
});
