import { WorkerEntrypoint } from 'cloudflare:workers';

// Contract-faithful stand-in for auth-gateway's AuthGateway entrypoint. Plain JavaScript because
// Miniflare loads auxiliary workers without transpiling. It returns several Set-Cookie headers and
// reports what it received so tests can assert forwarding.
export class AuthGateway extends WorkerEntrypoint {
	async fetch(request) {
		const url = new URL(request.url);
		const headers = new Headers({
			'content-type': 'text/plain',
			'x-stub-path': url.pathname + url.search,
			'x-stub-role': String(this.ctx.props?.role),
			'x-stub-referer': request.headers.get('referer') ?? '',
		});
		headers.append('set-cookie', 'ba-test-a=1; Path=/; HttpOnly; Secure');
		headers.append('set-cookie', 'ba-test-b=2; Path=/; HttpOnly; Secure');
		headers.set('location', 'https://app.example.com/');
		return new Response('stub', { status: 302, headers });
	}

	// Registered apps the stub knows; anything else is unknown.
	async appOrigin(appId) {
		return appId === 'notes' ? 'https://notes.example.com' : null;
	}
}

export default {
	fetch() {
		return new Response(null, { status: 404 });
	},
};
