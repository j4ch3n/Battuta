async function hmacHex(masterSecret: string, label: string): Promise<string> {
	const encoder = new TextEncoder();
	const key = await crypto.subtle.importKey('raw', encoder.encode(masterSecret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
	const signature = await crypto.subtle.sign('HMAC', key, encoder.encode(label));
	return [...new Uint8Array(signature)].map((byte) => byte.toString(16).padStart(2, '0')).join('');
}

export function deriveAppSecret(masterSecret: string, appId: string): Promise<string> {
	return hmacHex(masterSecret, `better-auth:${appId}`);
}

// The callback instance needs a main secret distinct from the proxy secret (GHSA-r4xp-prcw-77qf). The label
// has no colon after "better-auth", so no app id can derive the same value.
export function deriveCallbackSecret(masterSecret: string): Promise<string> {
	return hmacHex(masterSecret, 'better-auth-oauth-callback');
}
