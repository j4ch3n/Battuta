import { describe, expect, it, vi } from 'vitest';
import Gateway from '../src/index';
import { env, exports as workerExports } from 'cloudflare:workers';

vi.mock('../src/oauth', () => ({
	driveFetch: (_env: unknown, url: string, init?: RequestInit) => fetch(url, init),
	safeError: (error: Error) => ({ name: error.name, message: error.message }),
}));

type Item = {
	id: string;
	name: string;
	mimeType: string;
	parents: string[];
	trashed: boolean;
	size?: string;
	modifiedTime?: string;
};
const folder = 'application/vnd.google-apps.folder';
const item = (id: string, name: string, parent: string, data = 'x'): Item => ({
	id,
	name,
	parents: [parent],
	mimeType: 'text/plain',
	trashed: false,
	size: String(new TextEncoder().encode(data).length),
	modifiedTime: '2026-01-01T00:00:00.000Z',
});
const directory = (id: string, name: string): Item => ({
	...item(id, name, 'root'),
	mimeType: folder,
});
const stream = (...chunks: number[][]) =>
	new ReadableStream<Uint8Array>({
		start(controller) {
			for (const chunk of chunks) controller.enqueue(new Uint8Array(chunk));
			controller.close();
		},
	});

function fixture() {
	const files = [
		directory('dir-a', 'app-a'),
		directory('dir-b', 'app-b'),
		item('a', 'same', 'dir-a', 'a'),
		item('b', 'same', 'dir-b', 'bb'),
		item('b-only', 'only-b', 'dir-b', 'b'),
		item('zero', 'zero', 'dir-a', ''),
	];
	const data = new Map([
		['a', 'a'],
		['b', 'bb'],
		['b-only', 'b'],
		['zero', ''],
	]);
	const uploads: number[][] = [];
	const fetch = vi.fn(async (input: string, init?: RequestInit): Promise<Response> => {
		const url = new URL(input);
		if (url.pathname === '/drive/v3/files') {
			if (init?.method === 'POST') {
				const body = JSON.parse(init.body as string);
				const created = { ...directory('created-dir', body.name), parents: body.parents, mimeType: body.mimeType };
				files.push(created);
				return Response.json(created);
			}
			const q = url.searchParams.get('q')!;
			const match = /^'((?:\\.|[^'])*)' in parents and trashed = false(?: and name = '((?:\\.|[^'])*)')?$/.exec(q);
			if (!match) throw new Error('bad query');
			const unquote = (s: string) => s.replace(/\\(.)/g, '$1');
			const parent = unquote(match[1]);
			const name = match[2] === undefined ? undefined : unquote(match[2]);
			return Response.json({
				files: files.filter((f) => f.parents[0] === parent && !f.trashed && (name === undefined || f.name === name)),
			});
		}
		const id = url.pathname.split('/').at(-1)!;
		if (url.searchParams.get('alt') === 'media') {
			return new Response(data.get(id), {
				headers: { 'content-length': String(data.get(id)!.length), 'x-sentinel': 'secret' },
			});
		}
		if (url.pathname.startsWith('/upload/')) {
			const raw = new Uint8Array(await new Response(init!.body).arrayBuffer());
			const bytes = Array.from(raw, (byte) => String.fromCharCode(byte)).join('');
			const json = JSON.parse(bytes.split('\r\n\r\n')[1].split('\r\n--')[0]);
			const start = bytes.indexOf('\r\n\r\n', bytes.indexOf('\r\n\r\n') + 4) + 4;
			const end = bytes.lastIndexOf('\r\n--');
			uploads.push(Array.from(raw.slice(start, end)));
			const file = init!.method === 'PATCH' ? files.find((f) => f.id === id)! : item('created', json.name, json.parents[0]);
			if (init!.method !== 'PATCH') files.push(file);
			file.size = String(end - start);
			file.mimeType = json.mimeType;
			return Response.json(file);
		}
		if (init?.method === 'PATCH') {
			files.find((f) => f.id === id)!.trashed = true;
			return Response.json({});
		}
		throw new Error('unexpected request');
	});
	const gateway = (appId: string) =>
		new Gateway({ props: { appId } } as never, (vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never);
	return { files, fetch, gateway, uploads };
}

describe('Drive isolation', () => {
	it.each([
		[
			'recognized reason',
			JSON.stringify({ error: { errors: [{ reason: 'insufficientPermissions', message: 'secret sentinel' }] } }),
			'insufficientPermissions',
		],
		['unknown reason', JSON.stringify({ error: { errors: [{ reason: 'secret sentinel' }] } }), 'unknown'],
		['malformed body', 'secret sentinel', 'unknown'],
		['oversized body', 'x'.repeat(8193), 'unknown'],
	])('logs HTTP diagnostics for %s', async (_label, body, reason) => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		try {
			const fetch = vi.fn().mockResolvedValue(new Response(body, { status: 403 }));
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'secret-root' }) as never,
			);
			await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
			expect(log).toHaveBeenCalledWith('Drive request failed', { operation: 'search', status: 403, reason });
		} finally {
			log.mockRestore();
		}
	});

	it('identifies the failed upload without logging names or response content', async () => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		try {
			const fetch = vi
				.fn()
				.mockResolvedValueOnce(Response.json({ files: [directory('dir-a', 'app-a')] }))
				.mockResolvedValueOnce(Response.json({ files: [] }))
				.mockResolvedValueOnce(
					Response.json({ error: { errors: [{ reason: 'storageQuotaExceeded', message: 'secret' }] } }, { status: 403 }),
				);
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.uploadFile('private-name', stream([1]), 'text/plain')).rejects.toThrow(/^Drive request failed$/);
			expect(log).toHaveBeenCalledWith('Drive request failed', { operation: 'upload', status: 403, reason: 'storageQuotaExceeded' });
			expect(JSON.stringify(log.mock.calls)).not.toMatch(/private-name|secret/);
		} finally {
			log.mockRestore();
		}
	});

	it('logs transport failures', async () => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		try {
			const fetch = vi.fn().mockRejectedValue(new Error('secret sentinel'));
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
			expect(log).toHaveBeenCalledWith('Drive transport failed', expect.anything());
		} finally {
			log.mockRestore();
		}
	});

	it.each([
		[[directory('one', 'app-a'), directory('two', 'app-a')], 'ambiguous'],
		[[item('one', 'app-a', 'root')], 'not_folder'],
	])('logs application folder resolution failures without private identifiers', async (files, reason) => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		try {
			const fetch = vi.fn().mockResolvedValue(Response.json({ files }));
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
			expect(log).toHaveBeenCalledWith('Drive folder lookup failed', { reason });
		} finally {
			log.mockRestore();
		}
	});

	it('creates a missing application folder once and reuses it', async () => {
		const { gateway, files, fetch } = fixture();
		const a = gateway('new-app');
		expect(await a.listFiles()).toEqual([]);
		expect(await a.listFiles()).toEqual([]);
		expect(files.filter((file) => file.name === 'new-app')).toEqual([directory('created-dir', 'new-app')]);
		const creations = fetch.mock.calls.filter(([, init]) => init?.method === 'POST');
		expect(creations).toHaveLength(1);
		expect(JSON.parse(creations[0][1]!.body as string)).toEqual({ name: 'new-app', mimeType: folder, parents: ['root'] });
	});

	it('rejects an invalid folder creation response', async () => {
		const fetch = vi
			.fn()
			.mockResolvedValueOnce(Response.json({ files: [] }))
			.mockResolvedValueOnce(Response.json(directory('bad', 'other')));
		const a = new Gateway(
			{ props: { appId: 'app-a' } } as never,
			(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
		);
		await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
	});

	it('sanitizes folder creation failures', async () => {
		const log = vi.spyOn(console, 'error').mockImplementation(() => {});
		try {
			const fetch = vi
				.fn()
				.mockResolvedValueOnce(Response.json({ files: [] }))
				.mockResolvedValueOnce(
					Response.json({ error: { errors: [{ reason: 'insufficientPermissions', message: 'private' }] } }, { status: 403 }),
				);
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
			expect(log).toHaveBeenCalledWith('Drive request failed', {
				operation: 'create_folder',
				status: 403,
				reason: 'insufficientPermissions',
			});
			expect(JSON.stringify(log.mock.calls)).not.toContain('private');
		} finally {
			log.mockRestore();
		}
	});

	it('isolates two actual RPC bindings', async () => {
		const { fetch } = fixture();
		vi.stubGlobal('fetch', fetch);
		env.GDRIVE_ARTIFACT_ROOT_FOLDER_ID = 'root' as typeof env.GDRIVE_ARTIFACT_ROOT_FOLDER_ID;
		const a = workerExports.default({ props: { appId: 'app-a' } });
		const b = workerExports.default({ props: { appId: 'app-b' } });
		expect((await a.statFile('same')).size).toBe(1);
		expect((await b.statFile('same')).size).toBe(2);
		expect((await a.listFiles()).map((file) => file.name)).toEqual(['same', 'zero']);
		expect((await b.listFiles()).map((file) => file.name)).toEqual(['same', 'only-b']);
	});
	it("isolates identical names and never resolves another app's files", async () => {
		const { gateway, fetch } = fixture();
		const a = gateway('app-a');
		const b = gateway('app-b');
		expect(await a.statFile('same')).toEqual({
			name: 'same',
			contentType: 'text/plain',
			size: 1,
			modifiedTime: '2026-01-01T00:00:00.000Z',
		});
		expect((await b.statFile('same')).size).toBe(2);
		expect((await a.listFiles()).map((f) => f.name)).toEqual(['same', 'zero']);
		expect((await a.statFile('zero')).size).toBe(0);
		expect(fetch.mock.calls.some(([url]) => new URL(url).searchParams.has('alt'))).toBe(false);
		for (const operation of [() => a.statFile('only-b'), () => a.downloadFile('only-b'), () => a.deleteFile('only-b')]) {
			await expect(operation()).rejects.toThrow('Not found');
		}
		await expect(a.statFile('b')).rejects.toThrow('Not found');
		const response = await b.downloadFile('same');
		expect(response.headers.get('x-sentinel')).toBeNull();
		expect(await response.text()).toBe('bb');
		await a.deleteFile('same');
		expect(await b.statFile('same')).toMatchObject({ size: 2 });
	});

	it('escapes query names and rejects invalid names without calls', async () => {
		const { gateway, files, fetch } = fixture();
		files.push(item('quote', "a' or name = 'b", 'dir-a'));
		const a = gateway('app-a');
		expect((await a.statFile("a' or name = 'b")).name).toBe("a' or name = 'b");
		fetch.mockClear();
		for (const name of ['', '.', '..', 'a/b', 'a\\b', 'a\nb', {}]) {
			await expect(a.statFile(name as string)).rejects.toThrow('Invalid name');
		}
		expect(fetch).not.toHaveBeenCalled();
	});

	it('uploads new and replacement bytes under the selected parent', async () => {
		const { gateway, fetch, uploads: payloads } = fixture();
		const a = gateway('app-a');
		expect(await a.uploadFile('new', stream([0], [255]), 'application/octet-stream')).toMatchObject({ name: 'new', size: 2 });
		expect(await a.uploadFile('same', stream(), 'text/plain')).toMatchObject({
			name: 'same',
			size: 0,
		});
		expect(payloads).toEqual([[0, 255], []]);
		const uploads = fetch.mock.calls.filter(([url]) => new URL(url).pathname.startsWith('/upload/'));
		expect(uploads.map(([url, init]) => [new URL(url).pathname, init?.method])).toEqual([
			['/upload/drive/v3/files', 'POST'],
			['/upload/drive/v3/files/a', 'PATCH'],
		]);
	});

	it('rejects unsupported media and stream values before accessing Drive', async () => {
		const { gateway, fetch } = fixture();
		const a = gateway('app-a');
		for (const type of ['text/plain\r\nx: y', 'application/vnd.google-apps.document', '']) {
			await expect(a.uploadFile('x', stream(), type)).rejects.toThrow('Invalid upload');
		}
		await expect(a.uploadFile('x', {} as never, 'text/plain')).rejects.toThrow('Invalid upload');
		expect(fetch).not.toHaveBeenCalled();
	});

	it('rejects ambiguous, incomplete, malformed and native search results', async () => {
		for (const response of [
			{ files: [directory('dir-a', 'app-a')], nextPageToken: 'second' },
			{ files: [directory('dir-a', 'app-a')], incompleteSearch: true },
			{ files: [{ ...directory('dir-a', 'app-a'), parents: ['wrong'] }] },
			{
				files: [{ ...directory('dir-a', 'app-a'), mimeType: 'application/vnd.google-apps.shortcut' }],
			},
		]) {
			const fetch = vi
				.fn()
				.mockResolvedValueOnce(Response.json(response))
				.mockResolvedValue(Response.json({ files: [directory('dir-duplicate', 'app-a')] }));
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.listFiles()).rejects.toThrow('Drive request failed');
		}
	});

	it('hides upstream errors', async () => {
		const fetch = vi.fn().mockRejectedValue(new Error('secret sentinel'));
		const a = new Gateway(
			{ props: { appId: 'app-a' } } as never,
			(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
		);
		await expect(a.listFiles()).rejects.toThrow(/^Drive request failed$/);
	});

	it('rejects duplicate files on later pages and shortcut targets', async () => {
		for (const shortcut of [false, true]) {
			const fetch = vi
				.fn()
				.mockResolvedValueOnce(Response.json({ files: [directory('dir-a', 'app-a')] }))
				.mockResolvedValueOnce(
					Response.json({
						files: [
							{
								...item('a', 'same', 'dir-a'),
								...(shortcut ? { mimeType: 'application/vnd.google-apps.shortcut' } : {}),
							},
						],
						...(shortcut ? {} : { nextPageToken: 'next' }),
					}),
				)
				.mockResolvedValueOnce(Response.json({ files: [item('a2', 'same', 'dir-a')] }));
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			await expect(a.downloadFile('same')).rejects.toThrow('Drive request failed');
			expect(fetch).toHaveBeenCalledTimes(shortcut ? 2 : 3);
		}
	});

	it('does not reveal upstream media errors', async () => {
		const fetch = vi
			.fn()
			.mockResolvedValueOnce(Response.json({ files: [directory('dir-a', 'app-a')] }))
			.mockResolvedValueOnce(Response.json({ files: [item('a', 'same', 'dir-a')] }))
			.mockResolvedValueOnce(new Response('secret sentinel', { status: 403, headers: { 'x-sentinel': 'secret' } }));
		const a = new Gateway(
			{ props: { appId: 'app-a' } } as never,
			(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
		);
		await expect(a.downloadFile('same')).rejects.toThrow(/^Drive request failed$/);
	});

	it('sanitizes failures occurring while reading the media stream', async () => {
		const fetch = vi
			.fn()
			.mockResolvedValueOnce(Response.json({ files: [directory('dir-a', 'app-a')] }))
			.mockResolvedValueOnce(Response.json({ files: [item('a', 'same', 'dir-a')] }))
			.mockResolvedValueOnce(
				new Response(
					new ReadableStream({
						start(controller) {
							controller.error(new Error('secret sentinel'));
						},
					}),
				),
			);
		const a = new Gateway(
			{ props: { appId: 'app-a' } } as never,
			(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
		);
		const response = await a.downloadFile('same');
		await expect(response.arrayBuffer()).rejects.toThrow(/^Drive request failed$/);
	});

	it('streams uploads before the input closes and fails on interruption without replay', async () => {
		for (const interrupted of [false, true]) {
			let controller!: ReadableStreamDefaultController<Uint8Array>;
			const input = new ReadableStream<Uint8Array>({
				start(c) {
					controller = c;
					c.enqueue(new Uint8Array([1, 2]));
				},
			});
			let sawBytes!: () => void;
			const started = new Promise<void>((resolve) => {
				sawBytes = resolve;
			});
			const fetch = vi
				.fn()
				.mockResolvedValueOnce(Response.json({ files: [directory('dir-a', 'app-a')] }))
				.mockResolvedValueOnce(Response.json({ files: [] }))
				.mockImplementationOnce(async (_url: string, init: RequestInit) => {
					const reader = (init.body as ReadableStream<Uint8Array>).getReader();
					await reader.read();
					expect((await reader.read()).value).toEqual(new Uint8Array([1, 2]));
					sawBytes();
					while (!(await reader.read()).done) {
						/* consume transport */
					}
					return Response.json(item('created', 'new', 'dir-a', '12'));
				});
			const a = new Gateway(
				{ props: { appId: 'app-a' } } as never,
				(vi.stubGlobal('fetch', fetch), { GDRIVE_ARTIFACT_ROOT_FOLDER_ID: 'root' }) as never,
			);
			const result = a.uploadFile('new', input, 'text/plain');
			await started;
			if (interrupted) {
				controller.error(new Error('sentinel'));
				await expect(result).rejects.toThrow(/^Drive request failed$/);
			} else {
				controller.enqueue(new Uint8Array([3]));
				controller.close();
				await expect(result).resolves.toMatchObject({ name: 'new' });
			}
			expect(fetch).toHaveBeenCalledTimes(3);
		}
	});
});
