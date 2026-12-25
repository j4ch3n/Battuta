export const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const MAX_APP_ID_LENGTH = 51;
const DNS_LABEL = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;

export type AppProps = {
	role: 'app';
	appId: string;
	origin: string;
	// Unused for behaviour: there is no per-app provider setting. Email-code is offered only when a Resend key is set
	// (emailCodeEnabled), and Google is always offered. The list is validated and stored in the registry only.
	providers: ['google'] | ['google', 'email-code'];
};

export type CallbackProps = { role: 'oauth-callback' };

export type GatewayProps = AppProps | CallbackProps;

export function parseProps(props: unknown, publicDomain: string): GatewayProps {
	if (!props || typeof props !== 'object') throw new Error('Invalid gateway props');
	const value = props as Record<string, unknown>;
	if (value.role === 'oauth-callback') return { role: 'oauth-callback' };
	if (value.role !== 'app') throw new Error('Invalid gateway role');

	const { appId, origin, providers } = value;
	if (typeof appId !== 'string' || appId.length > MAX_APP_ID_LENGTH || !SLUG.test(appId)) throw new Error('Invalid app id');
	if (typeof origin !== 'string' || !isAppOrigin(origin, publicDomain)) throw new Error('Invalid app origin');
	return { role: 'app', appId, origin, providers: parseProviders(providers) };
}

// Google is required; email-code is optional. Anything else, or a repeated provider, is rejected.
function parseProviders(providers: unknown): AppProps['providers'] {
	if (!Array.isArray(providers) || providers.length < 1 || providers.length > 2) throw new Error('Unsupported providers');
	if (!providers.every((provider) => provider === 'google' || provider === 'email-code')) throw new Error('Unsupported providers');
	if (new Set(providers).size !== providers.length || !providers.includes('google')) throw new Error('Unsupported providers');
	return providers.length === 2 ? ['google', 'email-code'] : ['google'];
}

function isAppOrigin(origin: string, publicDomain: string): boolean {
	const match = /^https:\/\/([^/.]+)\.(.+)$/.exec(origin);
	return match !== null && match[2] === publicDomain && DNS_LABEL.test(match[1]);
}

export function tablePrefix(appId: string): string {
	if (!SLUG.test(appId) || appId.length > MAX_APP_ID_LENGTH) throw new Error('Invalid app id');
	return `app_${appId.replaceAll('-', '_')}`;
}
