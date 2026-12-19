import { WorkerEntrypoint } from 'cloudflare:workers';
import { createAppAuth, createCallbackAuth } from './auth';
import { ensureApp, loadApp } from './registry';
import { SLUG, parseProps, tablePrefix } from './props';
import type { AppProps, GatewayProps } from './props';

const CALLBACK_PATH = '/api/auth/callback/google';
const PENDING_SIGN_OUT_PATH = '/api/auth/pending-sign-out';
// Every cookie Better Auth may set for an app, cleared on pending sign-out.
const AUTH_COOKIES = ['session_token', 'session_data', 'account_data', 'dont_remember', 'state'];
const MAX_USER_IDS = 100;

export type Session = {
	user: { id: string; name: string; email: string; image: string | null };
	session: { id: string; expiresAt: string };
};

export type PlatformUser = { id: string; name: string; image: string | null; enabled: boolean };

export default {
	// Auth has no public route. A caller that reaches this handler is misbound.
	fetch(): Response {
		return new Response(null, { status: 404 });
	},
} satisfies ExportedHandler<Env>;

export class AuthGateway extends WorkerEntrypoint<Env, GatewayProps> {
	#props(): GatewayProps {
		return parseProps(this.ctx.props, this.env.PUBLIC_DOMAIN);
	}

	#appProps(): AppProps {
		const props = this.#props();
		if (props.role !== 'app') throw new Error('Caller is not an app gateway');
		return props;
	}

	// Ensures the app's tables and returns its row, or null when the owner disabled the app.
	async #activeApp(app: AppProps) {
		await ensureApp(this.env, app);
		const row = await loadApp(this.env, app.appId);
		return row && row.enabled === 1 ? row : null;
	}

	async fetch(request: Request): Promise<Response> {
		const props = this.#props();
		if (props.role === 'oauth-callback') {
			return this.#callback(request);
		}
		const row = await this.#activeApp(props);
		if (!row) return new Response('Forbidden', { status: 403 });
		const url = new URL(request.url);
		if (url.pathname === PENDING_SIGN_OUT_PATH) return pendingSignOut(request, props);
		const auth = await createAppAuth(this.env, this.ctx, props, row);
		return auth.handler(request);
	}

	async #callback(request: Request): Promise<Response> {
		if (request.method !== 'GET' || new URL(request.url).pathname !== CALLBACK_PATH) {
			return new Response(null, { status: 404 });
		}
		const upstream = await (await createCallbackAuth(this.env)).handler(request);
		const headers = new Headers(upstream.headers);
		headers.delete('set-cookie');
		for (const cookie of upstream.headers.getSetCookie()) headers.append('set-cookie', cookie);
		headers.set('Referrer-Policy', 'no-referrer');
		headers.set('Cache-Control', 'no-store');
		return new Response(upstream.body, { status: upstream.status, statusText: upstream.statusText, headers });
	}

	// The callback host's pending page asks for an app's origin by slug to offer sign-out there. The origin
	// comes from the registry, never from the page's query, so the page cannot be made to point elsewhere.
	async appOrigin(appId: string): Promise<string | null> {
		const props = this.#props();
		if (props.role !== 'oauth-callback') throw new Error('Caller is not the callback host');
		if (typeof appId !== 'string' || !SLUG.test(appId)) return null;
		const row = await loadApp(this.env, appId);
		return row && row.enabled === 1 ? row.origin : null;
	}

	async getSession(input: { cookie?: string; authorization?: string }): Promise<Session | null> {
		const app = this.#appProps();
		const row = await this.#activeApp(app);
		if (!row) return null;
		const headers = new Headers();
		if (input.cookie) headers.set('cookie', input.cookie);
		if (input.authorization) headers.set('authorization', input.authorization);
		const auth = await createAppAuth(this.env, this.ctx, app, row);
		const result = await auth.api.getSession({ headers });
		if (!result || result.user.enabled !== true) return null;
		const { user, session } = result;
		return {
			user: { id: user.id, name: user.name, email: user.email, image: user.image ?? null },
			session: { id: session.id, expiresAt: session.expiresAt.toISOString() },
		};
	}

	async getUsersByIds(ids: string[]): Promise<PlatformUser[]> {
		const app = this.#appProps();
		const unique = [...new Set(ids)];
		if (unique.length > MAX_USER_IDS) throw new RangeError(`At most ${MAX_USER_IDS} user ids`);
		if (!unique.every((id) => typeof id === 'string')) throw new TypeError('User ids must be strings');
		if (unique.length === 0) return [];
		const row = await this.#activeApp(app);
		if (!row) return [];
		const placeholders = unique.map((_, index) => `?${index + 1}`).join(', ');
		const table = `${tablePrefix(app.appId)}_user`;
		const result = await this.env.AUTH_DB.prepare(`SELECT id, name, image, enabled FROM "${table}" WHERE id IN (${placeholders})`)
			.bind(...unique)
			.all<Omit<PlatformUser, 'enabled'> & { enabled: number }>();
		return result.results.map((user) => ({ ...user, enabled: user.enabled === 1 }));
	}
}

// Reached from the pending page's form, a cross-site POST that carries no cookies, so every Better Auth cookie for
// the app is cleared by name. Clearing cookies is all it does; it needs no session.
function pendingSignOut(request: Request, app: AppProps): Response {
	if (request.method !== 'POST') return new Response(null, { status: 405, headers: { Allow: 'POST' } });
	const headers = new Headers({ Location: `${app.origin}/`, 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer' });
	for (const name of AUTH_COOKIES) {
		headers.append('set-cookie', `__Secure-ba-${tablePrefix(app.appId)}.${name}=; Max-Age=0; Path=/; HttpOnly; Secure; SameSite=Lax`);
	}
	return new Response(null, { status: 303, headers });
}
