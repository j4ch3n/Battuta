import { cloudflareTest } from '@cloudflare/vitest-plugin';
import { defineConfig } from 'vitest/config';

export default defineConfig({
	plugins: [
		cloudflareTest({
			wrangler: { configPath: './wrangler.test.jsonc' },
			miniflare: {
				// Stands in for auth-gateway so the AUTH binding resolves without importing the sibling package.
				workers: [
					{
						name: 'auth-gateway',
						modules: true,
						scriptPath: './test/auth-gateway-stub.js',
						compatibilityDate: '2026-12-16',
					},
				],
			},
		}),
	],
});
