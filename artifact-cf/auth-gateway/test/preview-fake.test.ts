import { createExecutionContext } from 'cloudflare:test';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthGateway } from '../../../artifact-service/src/battuta_artifacts/authoring/gateways/auth/fake';

const BASE = 'http://preview.local';

function postJson(path: string, body?: unknown): Request {
	return new Request(`${BASE}${path}`, {
		method: 'POST',
		headers: { 'content-type': 'application/json' },
		body: body === undefined ? undefined : JSON.stringify(body),
	});
}

async function call(request: Request): Promise<Response> {
	const gateway = new AuthGateway(createExecutionContext(), { appId: 'preview' });
	return gateway.fetch(request);
}

const SEND_PATH = '/api/auth/email-otp/send-verification-otp';
const SIGN_IN_PATH = '/api/auth/sign-in/email-otp';

afterEach(() => {
	vi.restoreAllMocks();
});

describe('preview auth fake: email-code send', () => {
	it.each(['preview@example.com', 'nobody-with-account@example.com'])(
		'answers a sign-in code request for %s with the neutral success body and sends nothing',
		async (email) => {
			const outbound = vi.spyOn(globalThis, 'fetch');

			const response = await call(postJson(SEND_PATH, { email, type: 'sign-in' }));

			expect(response.status).toBe(200);
			expect(await response.json()).toEqual({ success: true });
			expect(outbound).not.toHaveBeenCalled();
		},
	);

	it('gives an identical response whether or not the address has an account', async () => {
		const known = await call(postJson(SEND_PATH, { email: 'preview@example.com', type: 'sign-in' }));
		const unknown = await call(postJson(SEND_PATH, { email: 'nobody@example.com', type: 'sign-in' }));

		expect(unknown.status).toBe(known.status);
		expect(await unknown.text()).toBe(await known.text());
	});

	it('does not answer the send route for other code types', async () => {
		const response = await call(postJson(SEND_PATH, { email: 'preview@example.com', type: 'forget-password' }));

		expect(response.status).toBe(404);
	});
});

describe('preview auth fake: email-code sign-in', () => {
	it('signs in the fixed preview user with the same success shape as social sign-in and sends nothing', async () => {
		const outbound = vi.spyOn(globalThis, 'fetch');

		const emailCode = await call(postJson(SIGN_IN_PATH, { email: 'preview@example.com', otp: '123456' }));
		const social = await call(postJson('/api/auth/sign-in/social', { provider: 'google' }));

		expect(emailCode.status).toBe(200);
		expect(await emailCode.json()).toEqual(await social.json());
		expect(outbound).not.toHaveBeenCalled();
	});
});

describe('preview auth fake: unsupported email-code routes', () => {
	it.each([
		'/api/auth/email-otp/forget-password',
		'/api/auth/email-otp/email-verification',
		'/api/auth/email-otp/change-email',
		'/api/auth/email-otp/verify-email',
	])('returns 404 for %s', async (path) => {
		const response = await call(postJson(path, { email: 'preview@example.com' }));

		expect(response.status).toBe(404);
	});
});
