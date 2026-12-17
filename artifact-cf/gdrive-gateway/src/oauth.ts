type Credentials = { [Key in 'GDRIVE_CLIENT_ID' | 'GDRIVE_CLIENT_SECRET' | 'GDRIVE_REFRESH_TOKEN']: string };

let cached: { token: string; expires: number } | undefined;
let pending: Promise<string> | undefined;

export function safeError(error: unknown, env: Credentials): { name: string; message: string } {
	const secrets = [env.GDRIVE_CLIENT_SECRET, env.GDRIVE_REFRESH_TOKEN, cached?.token]
		.filter((value): value is string => !!value)
		.flatMap((value) => [value, encodeURIComponent(value), new URLSearchParams({ value }).toString().slice(6)]);
	const clean = (value: string) => secrets.reduce((text, secret) => text.split(secret).join('[redacted]'), value);
	return {
		name: clean(error instanceof Error ? error.name : 'Error'),
		message: clean(error instanceof Error ? error.message : String(error)),
	};
}

async function accessToken(env: Credentials): Promise<string> {
	if (cached && Date.now() < cached.expires) return cached.token;
	if (!pending) {
		pending = (async () => {
			let response: Response;
			try {
				response = await fetch('https://oauth2.googleapis.com/token', {
					method: 'POST',
					headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
					body: new URLSearchParams({
						client_id: env.GDRIVE_CLIENT_ID,
						client_secret: env.GDRIVE_CLIENT_SECRET,
						refresh_token: env.GDRIVE_REFRESH_TOKEN,
						grant_type: 'refresh_token',
					}).toString(),
				});
			} catch (error) {
				console.error('OAuth token transport failed', safeError(error, env));
				throw new Error('OAuth token request failed');
			}
			if (!response.ok) {
				let reason = 'unknown';
				try {
					const data = (await response.json()) as { error?: unknown };
					if (
						typeof data.error === 'string' &&
						[
							'invalid_request',
							'invalid_client',
							'invalid_grant',
							'unauthorized_client',
							'unsupported_grant_type',
							'invalid_scope',
						].includes(data.error)
					)
						reason = data.error;
				} catch {
					/* Response content is untrusted. */
				}
				console.error('OAuth token request failed', { status: response.status, reason });
				throw new Error('OAuth token request failed');
			}
			let data: { access_token?: unknown; expires_in?: unknown };
			try {
				data = await response.json();
			} catch {
				console.error('OAuth token response invalid', { status: response.status, reason: 'invalid_json' });
				throw new Error('Invalid OAuth token response');
			}
			if (
				!data ||
				typeof data.access_token !== 'string' ||
				!data.access_token ||
				typeof data.expires_in !== 'number' ||
				!Number.isFinite(data.expires_in)
			) {
				console.error('OAuth token response invalid', { status: response.status, reason: 'missing_token_or_expiry' });
				throw new Error('Invalid OAuth token response');
			}
			cached = { token: data.access_token, expires: Date.now() + Math.max(0, data.expires_in - 60) * 1000 };
			return cached.token;
		})().finally(() => {
			pending = undefined;
		});
	}
	return pending;
}

export async function driveFetch(env: Credentials, url: string, init: RequestInit = {}): Promise<Response> {
	const token = await accessToken(env);
	const headers = new Headers(init.headers);
	headers.set('Authorization', `Bearer ${token}`);
	const response = await fetch(url, { ...init, headers });
	if (response.status !== 401) return response;
	if (cached?.token === token) cached = undefined;
	if (init.body instanceof ReadableStream) return response;
	const next = await accessToken(env);
	headers.set('Authorization', `Bearer ${next}`);
	return fetch(url, { ...init, headers });
}
