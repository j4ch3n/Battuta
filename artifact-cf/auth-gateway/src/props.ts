export const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const MAX_APP_ID_LENGTH = 51;
const DNS_LABEL = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;

export type AppProps = {
	role: 'app';
	appId: string;
	origin: string;
	providers: ['google'];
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
	if (!Array.isArray(providers) || providers.length !== 1 || providers[0] !== 'google') throw new Error('Unsupported providers');
	return { role: 'app', appId, origin, providers: ['google'] };
}

function isAppOrigin(origin: string, publicDomain: string): boolean {
	const match = /^https:\/\/([^/.]+)\.(.+)$/.exec(origin);
	return match !== null && match[2] === publicDomain && DNS_LABEL.test(match[1]);
}

export function tablePrefix(appId: string): string {
	if (!SLUG.test(appId) || appId.length > MAX_APP_ID_LENGTH) throw new Error('Invalid app id');
	return `app_${appId.replaceAll('-', '_')}`;
}
