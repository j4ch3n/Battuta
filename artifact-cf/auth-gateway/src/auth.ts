import { betterAuth } from 'better-auth';
import { createAuthMiddleware } from 'better-auth/api';
import { oAuthProxy } from 'better-auth/plugins';
import { deriveAppSecret, deriveCallbackSecret } from './secrets';
import { appTables } from './tables';
import { tablePrefix } from './props';
import type { AppProps } from './props';
import type { AppRow } from './registry';

type WaitUntil = { waitUntil(promise: Promise<unknown>): void };

const PROXY_MAX_AGE_SECONDS = 30;

// Built per request, so the after hook's per-request newSession state never leaks between requests.
export async function createAppAuth(env: Env, ctx: WaitUntil, app: AppProps, row: AppRow) {
	const prefix = tablePrefix(app.appId);
	const tables = appTables(env, prefix);
	const pendingURL = `${env.AUTH_CALLBACK_ORIGIN}/pending`;

	return betterAuth({
		...tables,
		secret: await deriveAppSecret(env.AUTH_MASTER_SECRET, app.appId),
		baseURL: app.origin,
		trustedOrigins: [app.origin],
		session: { ...tables.session, cookieCache: { enabled: false } },
		advanced: {
			cookiePrefix: `ba-${prefix}`,
			ipAddress: { ipAddressHeaders: ['cf-connecting-ip'] },
			backgroundTasks: { handler: ctx.waitUntil.bind(ctx) },
		},
		account: { ...tables.account, storeStateStrategy: 'database' },
		socialProviders: {
			// select_account lets a signed-out user pick another Google account.
			google: { clientId: env.GOOGLE_CLIENT_ID, clientSecret: env.GOOGLE_CLIENT_SECRET, prompt: 'select_account' },
		},
		databaseHooks: {
			user: {
				create: {
					before: async (user) => ({
						data: { ...user, enabled: row.default_user_active === 1 },
					}),
				},
			},
		},
		onAPIError: { errorURL: pendingURL },
		plugins: [
			oAuthProxy({
				productionURL: env.AUTH_CALLBACK_ORIGIN,
				currentURL: app.origin,
				secret: env.OAUTH_PROXY_SECRET,
				maxAge: PROXY_MAX_AGE_SECONDS,
			}),
		],
		// A session-hook throw would roll back the new user, so the check runs after the response is built.
		hooks: {
			after: createAuthMiddleware(async (ctx) => {
				const created = ctx.context.newSession;
				if (created && created.user.enabled !== true) {
					await ctx.context.internalAdapter.deleteSession(created.session.token);
					ctx.setCookie(ctx.context.authCookies.sessionToken.name, '', { maxAge: 0, path: '/' });
					throw ctx.redirect(`${pendingURL}?error=account_pending&app=${app.appId}`);
				}
				if (ctx.path === '/get-session') {
					const session = ctx.context.session;
					if (session && session.user.enabled !== true) return ctx.json(null);
				}
			}),
		},
	});
}

// The OAuth callback role only decrypts the proxy package and exchanges Google's code. It creates no
// users or sessions, so it needs no database.
export async function createCallbackAuth(env: Env) {
	return betterAuth({
		baseURL: env.AUTH_CALLBACK_ORIGIN,
		secret: await deriveCallbackSecret(env.AUTH_MASTER_SECRET),
		account: { storeStateStrategy: 'cookie' },
		// Failed callbacks land on the callback host's own pending page; it serves no Better Auth error page.
		onAPIError: { errorURL: `${env.AUTH_CALLBACK_ORIGIN}/pending` },
		socialProviders: {
			google: { clientId: env.GOOGLE_CLIENT_ID, clientSecret: env.GOOGLE_CLIENT_SECRET },
		},
		plugins: [
			oAuthProxy({
				productionURL: env.AUTH_CALLBACK_ORIGIN,
				secret: env.OAUTH_PROXY_SECRET,
				maxAge: PROXY_MAX_AGE_SECONDS,
			}),
		],
	});
}
