import { betterAuth } from 'better-auth';
import { APIError, createAuthMiddleware } from 'better-auth/api';
import { emailOTP, oAuthProxy } from 'better-auth/plugins';
import { emailCodeEnabled, sendEmailCode } from './email';
import { emailCodeLimits, reserveEmailSend } from './limits';
import { deriveAppSecret, deriveCallbackSecret } from './secrets';
import { appTables } from './tables';
import { tablePrefix } from './props';
import type { AppProps } from './props';
import type { AppRow } from './registry';

type WaitUntil = { waitUntil(promise: Promise<unknown>): void };

const PROXY_MAX_AGE_SECONDS = 30;
const EMAIL_OTP_MARKER = 'email-otp';
const EMAIL_SEND_PATH = '/email-otp/send-verification-otp';
const EMAIL_SIGN_IN_PATH = '/sign-in/email-otp';
const EMAIL_CODE_LENGTH = 6;
const EMAIL_CODE_TTL_SECONDS = 600;
const EMAIL_CODE_ALLOWED_ATTEMPTS = 5;
// A Google sign-in whose email Google has not verified is refused with the pending page's neutral refusal message.
const UNVERIFIED_GOOGLE_ERROR = 'account_not_linked';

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
		// Linking a Google account to an existing user only proves the same mailbox, never a different one.
		account: {
			...tables.account,
			storeStateStrategy: 'database',
			accountLinking: {
				enabled: true,
				disableImplicitLinking: false,
				requireLocalEmailVerified: true,
				allowDifferentEmails: false,
				updateUserInfoOnLink: false,
			},
		},
		socialProviders: {
			// select_account lets a signed-out user pick another Google account.
			google: { clientId: env.GOOGLE_CLIENT_ID, clientSecret: env.GOOGLE_CLIENT_SECRET, prompt: 'select_account' },
		},
		// better-auth checks Google's email_verified only when it links to an existing unlinked user. These two hooks
		// cover a new user (before the row exists) and a user whose Google link already exists or is being added.
		// Code-created users are always verified, so only OAuth creation can reach the refusal.
		user: {
			...tables.user,
			validateUserInfo: async ({ user, source }) => {
				if (source.method === 'oauth' && user.emailVerified !== true) return { error: UNVERIFIED_GOOGLE_ERROR };
				return undefined;
			},
		},
		databaseHooks: {
			user: {
				create: {
					before: async (user) => {
						if (user.emailVerified !== true)
							throw new APIError('FORBIDDEN', { code: UNVERIFIED_GOOGLE_ERROR, message: 'Google email is not verified' });
						return { data: { ...user, enabled: row.default_user_active === 1 } };
					},
				},
			},
		},
		onAPIError: { errorURL: pendingURL },
		// The code sign-in plugin is optional: without a Resend key the app still signs in with Google.
		plugins: [
			oAuthProxy({
				productionURL: env.AUTH_CALLBACK_ORIGIN,
				currentURL: app.origin,
				secret: env.OAUTH_PROXY_SECRET,
				maxAge: PROXY_MAX_AGE_SECONDS,
			}),
			...(emailCodeEnabled(env)
				? [
						emailOTP({
							otpLength: EMAIL_CODE_LENGTH,
							expiresIn: EMAIL_CODE_TTL_SECONDS,
							allowedAttempts: EMAIL_CODE_ALLOWED_ATTEMPTS,
							storeOTP: 'hashed',
							sendVerificationOTP: async ({ email, otp }) => sendEmailCode(env, { to: email, code: otp }),
						}),
					]
				: []),
		],
		// Runs before the send is issued and before any code is stored, so a refused send leaves the
		// address's pending code untouched and gets the same response a sent one does.
		hooks: {
			before: createAuthMiddleware(async (ctx) => {
				if (!ctx.path.includes(EMAIL_OTP_MARKER) || ctx.path === EMAIL_SIGN_IN_PATH) return;
				if (ctx.path !== EMAIL_SEND_PATH) throw new APIError('NOT_FOUND');
				const body = ctx.body as { email?: unknown; type?: unknown } | undefined;
				if (body?.type !== 'sign-in') throw new APIError('NOT_FOUND');
				// A non-string email has no address to count, so the plugin rejects it before any send.
				if (typeof body.email !== 'string') return;
				const allowed = await reserveEmailSend(
					env.AUTH_DB,
					{
						address: body.email.trim().toLowerCase(),
						clientIp: ctx.request?.headers.get('cf-connecting-ip') ?? 'unknown',
						now: Date.now(),
					},
					emailCodeLimits(env),
				);
				if (!allowed) return ctx.json({ success: true });
			}),
			// A session-hook throw would roll back the new user, so the check runs after the response is built.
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
		// The callback host serves no Better Auth error page; a failed callback with no app ends on its 404.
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
