import { describe, expect, it } from 'vitest';
import { parseProps, tablePrefix } from '../src/props';
import { deriveAppSecret, deriveCallbackSecret } from '../src/secrets';

const DOMAIN = 'example.com';
const validApp = { role: 'app', appId: 'notes', origin: 'https://notes.example.com', providers: ['google'] };

describe('parseProps', () => {
	it('accepts an app role and the oauth-callback role', () => {
		expect(parseProps(validApp, DOMAIN)).toEqual({
			role: 'app',
			appId: 'notes',
			origin: 'https://notes.example.com',
			providers: ['google'],
		});
		expect(parseProps({ role: 'oauth-callback' }, DOMAIN)).toEqual({ role: 'oauth-callback' });
	});

	it.each([
		[['google'], ['google']],
		[
			['google', 'email-code'],
			['google', 'email-code'],
		],
		[
			['email-code', 'google'],
			['google', 'email-code'],
		],
	])('accepts providers %j and normalises them to %j', (providers, expected) => {
		expect(parseProps({ ...validApp, providers }, DOMAIN)).toMatchObject({ providers: expected });
	});

	it.each([
		['missing props', undefined],
		['null props', null],
		['a string', 'app'],
		['an unknown role', { ...validApp, role: 'admin' }],
		['an uppercase slug', { ...validApp, appId: 'Notes' }],
		['a leading hyphen', { ...validApp, appId: '-notes' }],
		['a double hyphen', { ...validApp, appId: 'no--tes' }],
		['an underscore', { ...validApp, appId: 'no_tes' }],
		['an empty slug', { ...validApp, appId: '' }],
		['a slug over 51 characters', { ...validApp, appId: 'a'.repeat(52), origin: `https://${'a'.repeat(52)}.example.com` }],
		['an origin on another domain', { ...validApp, origin: 'https://notes.evil.com' }],
		['an http origin', { ...validApp, origin: 'http://notes.example.com' }],
		['an origin with a path', { ...validApp, origin: 'https://notes.example.com/app' }],
		['an origin with a nested label', { ...validApp, origin: 'https://a.notes.example.com' }],
		['an origin with a port', { ...validApp, origin: 'https://notes.example.com:8443' }],
		['providers with another provider', { ...validApp, providers: ['github'] }],
		['empty providers', { ...validApp, providers: [] }],
		['duplicate google providers', { ...validApp, providers: ['google', 'google'] }],
		['email-code without google', { ...validApp, providers: ['email-code'] }],
		['duplicate email-code providers', { ...validApp, providers: ['google', 'email-code', 'email-code'] }],
		['an unknown provider beside google', { ...validApp, providers: ['google', 'github'] }],
	])('rejects %s', (_label, props) => {
		expect(() => parseProps(props, DOMAIN)).toThrow();
	});
});

describe('tablePrefix', () => {
	it('maps hyphens to underscores under the app_ prefix', () => {
		expect(tablePrefix('my-notes')).toBe('app_my_notes');
	});

	it('refuses ids that are not slugs', () => {
		expect(() => tablePrefix('Bad_Id')).toThrow();
	});
});

describe('deriveAppSecret', () => {
	it('is stable for one app and differs between apps and master secrets', async () => {
		const first = await deriveAppSecret('master-a', 'notes');
		expect(await deriveAppSecret('master-a', 'notes')).toBe(first);
		expect(await deriveAppSecret('master-a', 'tasks')).not.toBe(first);
		expect(await deriveAppSecret('master-b', 'notes')).not.toBe(first);
	});
});

describe('deriveCallbackSecret', () => {
	it.each(['oauth-callback', 'callback', 'better-auth-oauth-callback'])('differs from the secret of app %s', async (appId) => {
		expect(await deriveCallbackSecret('master-a')).not.toBe(await deriveAppSecret('master-a', appId));
	});
});
