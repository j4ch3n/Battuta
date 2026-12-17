import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

let driveFetch: typeof import('../src/oauth').driveFetch;
beforeEach(async () => {
	vi.resetModules();
	({ driveFetch } = await import('../src/oauth'));
});

const credentials = { GDRIVE_CLIENT_ID: 'client', GDRIVE_CLIENT_SECRET: 'client-secret', GDRIVE_REFRESH_TOKEN: 'refresh-secret' };

afterEach(() => vi.unstubAllGlobals());

describe('OAuth Drive fetch', () => {
	it('shares a refresh and caches the access token', async () => {
		const fetch = vi.fn(async (url: string, init?: RequestInit) => {
			if (url.includes('oauth2.googleapis.com')) {
				expect(new URLSearchParams(init!.body as string).get('grant_type')).toBe('refresh_token');
				return Response.json({ access_token: 'token-one', expires_in: 3600 });
			}
			expect(new Headers(init?.headers).get('Authorization')).toBe('Bearer token-one');
			return new Response('ok');
		});
		vi.stubGlobal('fetch', fetch);
		await Promise.all([driveFetch(credentials, 'https://drive.test/a'), driveFetch(credentials, 'https://drive.test/b')]);
		await driveFetch(credentials, 'https://drive.test/c');
		expect(fetch.mock.calls.filter(([url]) => url.includes('oauth2.googleapis.com'))).toHaveLength(1);
	});

	it('retries a replayable request once after 401', async () => {
		let refresh = 0;
		let requests = 0;
		const fetch = vi.fn(async (url: string) => {
			if (url.includes('oauth2.googleapis.com')) return Response.json({ access_token: `token-${++refresh}`, expires_in: 0 });
			return new Response(null, { status: ++requests === 1 ? 401 : 200 });
		});
		vi.stubGlobal('fetch', fetch);
		expect((await driveFetch(credentials, 'https://drive.test/retry', { body: 'replay', method: 'POST' })).status).toBe(200);
		expect(requests).toBe(2);
		expect(refresh).toBe(2);
	});

	it('does not retry streamed uploads after 401', async () => {
		let requests = 0;
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string) => {
				if (url.includes('oauth2.googleapis.com')) return Response.json({ access_token: 'token-stream', expires_in: 0 });
				requests++;
				return new Response(null, { status: 401 });
			}),
		);
		expect((await driveFetch(credentials, 'https://drive.test/upload', { method: 'POST', body: new ReadableStream() })).status).toBe(401);
		expect(requests).toBe(1);
	});

	it('refreshes early and recovers after a failed token exchange without logging secrets', async () => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		let refresh = 0;
		vi.stubGlobal(
			'fetch',
			vi.fn(async (url: string) => {
				if (!url.includes('oauth2.googleapis.com')) return new Response('ok');
				refresh++;
				if (refresh === 1) return Response.json({ error: 'invalid_grant', error_description: 'refresh-secret' }, { status: 400 });
				return Response.json({ access_token: 'access-secret', expires_in: 60 });
			}),
		);
		try {
			await expect(driveFetch(credentials, 'https://drive.test')).rejects.toThrow('OAuth token request failed');
			await driveFetch(credentials, 'https://drive.test');
			await driveFetch(credentials, 'https://drive.test');
			expect(refresh).toBe(3);
			expect(log).toHaveBeenCalledWith('OAuth token request failed', { status: 400, reason: 'invalid_grant' });
			expect(JSON.stringify(log.mock.calls)).not.toMatch(/refresh-secret|client-secret|access-secret/);
		} finally {
			log.mockRestore();
		}
	});

	it('redacts credentials from transport errors', async () => {
		const { safeError } = await import('../src/oauth');
		expect(safeError(new Error('client-secret refresh-secret'), credentials).message).toBe('[redacted] [redacted]');
	});

	it('does not expose malformed token response contents', async () => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		vi.stubGlobal(
			'fetch',
			vi.fn(async () => new Response('access-secret not json')),
		);
		try {
			await expect(driveFetch(credentials, 'https://drive.test')).rejects.toThrow('Invalid OAuth token response');
			expect(JSON.stringify(log.mock.calls)).not.toContain('access-secret');
		} finally {
			log.mockRestore();
		}
	});
});
