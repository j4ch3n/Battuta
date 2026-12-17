export interface FileMetadata {
	name: string;
	contentType: string;
	size: number;
	modifiedTime: string;
}

type RecordFile = {
	id: string;
	name: string;
	mimeType: string;
	parents: string[];
	trashed: boolean;
	size?: string;
	modifiedTime?: string;
};

const folderType = 'application/vnd.google-apps.folder';
const nativePrefix = 'application/vnd.google-apps.';
const fields = 'id,name,mimeType,parents,trashed,size,modifiedTime';
const api = 'https://www.googleapis.com/drive/v3/files';
const googleReasons = new Set([
	'authError',
	'insufficientPermissions',
	'forbidden',
	'notFound',
	'rateLimitExceeded',
	'userRateLimitExceeded',
	'storageQuotaExceeded',
	'dailyLimitExceeded',
	'backendError',
	'invalid',
]);

// Temporary diagnostics can expose credentials and private data.
function logException(context: string, error: unknown): void {
	console.error(context, {
		name: error instanceof Error ? error.name : undefined,
		message: error instanceof Error ? error.message : String(error),
		stack: error instanceof Error ? error.stack : undefined,
		cause: error instanceof Error && error.cause !== undefined ? String(error.cause) : undefined,
	});
}

async function errorReason(response: Response): Promise<string> {
	const reader = response.body?.getReader();
	if (!reader) return 'unknown';
	let text = '';
	let size = 0;
	const decoder = new TextDecoder();
	try {
		while (true) {
			const chunk = await reader.read();
			if (chunk.done) break;
			size += chunk.value.byteLength;
			if (size > 8192) return 'unknown';
			text += decoder.decode(chunk.value, { stream: true });
		}
		const data = JSON.parse(text + decoder.decode()) as { error?: { errors?: { reason?: unknown }[] } };
		const reason = data?.error?.errors?.[0]?.reason;
		return typeof reason === 'string' && googleReasons.has(reason) ? reason : 'unknown';
	} catch (error) {
		logException('Drive error response parsing failed', error);
		return 'unknown';
	} finally {
		void reader.cancel().catch((error) => logException('Drive error response cancellation failed', error));
	}
}

export function validateName(name: unknown): asserts name is string {
	if (typeof name !== 'string' || !name || name === '.' || name === '..' || /[/\\\x00-\x1f\x7f]/.test(name)) {
		throw new Error('Invalid name');
	}
}

export function validateUpload(content: unknown, contentType: unknown): asserts content is ReadableStream<Uint8Array> {
	if (
		!(content instanceof ReadableStream) ||
		content.locked ||
		typeof contentType !== 'string' ||
		!/^[!#$%&'*+.^_`|~0-9a-z-]+\/[!#$%&'*+.^_`|~0-9a-z-]+$/i.test(contentType) ||
		contentType.toLowerCase().startsWith(nativePrefix)
	) {
		throw new Error('Invalid upload');
	}
}

function quote(value: string): string {
	return value.replace(/\\/g, '\\\\').replace(/'/g, "\\'");
}

function metadata(file: RecordFile): FileMetadata {
	const size = Number(file.size);
	const time = typeof file.modifiedTime === 'string' ? new Date(file.modifiedTime) : new Date(NaN);
	if (
		typeof file.size !== 'string' ||
		!/^\d+$/.test(file.size) ||
		!Number.isSafeInteger(size) ||
		!Number.isFinite(time.getTime()) ||
		typeof file.mimeType !== 'string' ||
		!/^[!#$%&'*+.^_`|~0-9a-z-]+\/[!#$%&'*+.^_`|~0-9a-z-]+$/i.test(file.mimeType)
	) {
		throw new Error('Drive request failed');
	}
	return { name: file.name, contentType: file.mimeType, size, modifiedTime: time.toISOString() };
}

function verified(file: RecordFile, parent: string, name?: string): void {
	if (
		!file ||
		typeof file.id !== 'string' ||
		!/^[A-Za-z0-9_-]+$/.test(file.id) ||
		typeof file.name !== 'string' ||
		(name !== undefined && file.name !== name) ||
		!Array.isArray(file.parents) ||
		file.parents.length !== 1 ||
		file.parents[0] !== parent ||
		file.trashed !== false ||
		typeof file.mimeType !== 'string'
	) {
		throw new Error('Drive request failed');
	}
}

export class Drive {
	constructor(
		private binding: GcpCredentialBinding,
		private root: string,
		private appId: string,
	) {}

	async #fetch(
		operation: 'search' | 'download' | 'upload' | 'delete' | 'create_folder',
		url: string,
		init?: RequestInit,
	): Promise<Response> {
		let response: Response;
		try {
			response = await this.binding.fetch(url, init);
		} catch (error) {
			// Temporary diagnostics: transport errors may contain credentials or private data.
			console.error('Drive transport failed', {
				operation,
				name: error instanceof Error ? error.name : undefined,
				message: error instanceof Error ? error.message : String(error),
				stack: error instanceof Error ? error.stack : undefined,
				cause: error instanceof Error && error.cause !== undefined ? String(error.cause) : undefined,
			});
			throw new Error('Drive request failed');
		}
		if (!response.ok) {
			console.error('Drive request failed', { operation, status: response.status, reason: await errorReason(response) });
			throw new Error('Drive request failed');
		}
		return response;
	}

	async #search(parent: string, name?: string): Promise<RecordFile[]> {
		const found: RecordFile[] = [];
		const seenPages = new Set<string>();
		let page: string | undefined;
		do {
			const url = new URL(api);
			url.searchParams.set(
				'q',
				`'${quote(parent)}' in parents and trashed = false${name === undefined ? '' : ` and name = '${quote(name)}'`}`,
			);
			url.searchParams.set('fields', `nextPageToken,incompleteSearch,files(${fields})`);
			url.searchParams.set('supportsAllDrives', 'true');
			url.searchParams.set('includeItemsFromAllDrives', 'true');
			url.searchParams.set('pageSize', '1000');
			if (page) url.searchParams.set('pageToken', page);
			let result: { files?: RecordFile[]; nextPageToken?: string; incompleteSearch?: boolean };
			try {
				result = await (await this.#fetch('search', url.toString())).json();
			} catch (error) {
				logException('Drive search failed', error);
				throw new Error('Drive request failed');
			}
			if (
				!result ||
				!Array.isArray(result.files) ||
				result.incompleteSearch ||
				(result.nextPageToken !== undefined &&
					(typeof result.nextPageToken !== 'string' || !result.nextPageToken || seenPages.has(result.nextPageToken)))
			) {
				throw new Error('Drive request failed');
			}
			for (const file of result.files) {
				verified(file, parent, name);
				found.push(file);
			}
			page = result.nextPageToken;
			if (page) seenPages.add(page);
		} while (page);
		return found;
	}

	async #folder(): Promise<string> {
		const folders = await this.#search(this.root, this.appId);
		if (folders.length === 0) {
			const url = new URL(api);
			url.searchParams.set('supportsAllDrives', 'true');
			url.searchParams.set('fields', fields);
			let created: RecordFile;
			try {
				created = await (
					await this.#fetch('create_folder', url.toString(), {
						method: 'POST',
						headers: { 'Content-Type': 'application/json' },
						body: JSON.stringify({ name: this.appId, mimeType: folderType, parents: [this.root] }),
					})
				).json();
				verified(created, this.root, this.appId);
				if (created.mimeType !== folderType) throw new Error();
			} catch (error) {
				console.error('Drive folder creation failed');
				logException('Drive folder creation exception', error);
				throw new Error('Drive request failed');
			}
			// shortcut: concurrent first calls can create duplicates; add coordination if this becomes frequent.
			return created.id;
		}
		if (folders.length !== 1 || folders[0].mimeType !== folderType) {
			console.error('Drive folder lookup failed', {
				reason: folders.length > 1 ? 'ambiguous' : 'not_folder',
			});
			throw new Error('Drive request failed');
		}
		return folders[0].id;
	}

	async #find(parent: string, name: string): Promise<RecordFile | undefined> {
		const files = await this.#search(parent, name);
		if (files.length > 1) throw new Error('Drive request failed');
		const file = files[0];
		if (file?.mimeType.startsWith(nativePrefix)) throw new Error('Drive request failed');
		return file;
	}

	async listFiles(): Promise<FileMetadata[]> {
		const parent = await this.#folder();
		const files = await this.#search(parent);
		const names = new Set<string>();
		const result: FileMetadata[] = [];
		for (const file of files) {
			if (names.has(file.name)) throw new Error('Drive request failed');
			names.add(file.name);
			if (file.mimeType.startsWith(nativePrefix)) continue;
			validateName(file.name);
			result.push(metadata(file));
		}
		return result;
	}

	async #required(parent: string, name: string): Promise<RecordFile> {
		const file = await this.#find(parent, name);
		if (!file) throw new Error('Not found');
		return file;
	}

	async statFile(name: string): Promise<FileMetadata> {
		const parent = await this.#folder();
		return metadata(await this.#required(parent, name));
	}

	async downloadFile(name: string): Promise<Response> {
		const parent = await this.#folder();
		const file = await this.#required(parent, name);
		const info = metadata(file);
		const url = new URL(`${api}/${file.id}`);
		url.searchParams.set('alt', 'media');
		url.searchParams.set('supportsAllDrives', 'true');
		const response = await this.#fetch('download', url.toString());
		const headers = new Headers({
			'Content-Type': info.contentType,
			'Last-Modified': new Date(info.modifiedTime).toUTCString(),
		});
		if (response.headers.get('content-length') === String(info.size) && !response.headers.has('content-encoding')) {
			headers.set('Content-Length', String(info.size));
		}
		const reader = response.body?.getReader();
		const body =
			reader &&
			new ReadableStream<Uint8Array>({
				async pull(controller) {
					try {
						const chunk = await reader.read();
						if (chunk.done) controller.close();
						else controller.enqueue(chunk.value);
					} catch (error) {
						logException('Drive download stream failed', error);
						controller.error(new Error('Drive request failed'));
					}
				},
				async cancel() {
					await reader.cancel().catch((error) => logException('Drive download cancellation failed', error));
				},
			});
		return new Response(body, { headers });
	}

	async uploadFile(name: string, content: ReadableStream<Uint8Array>, contentType: string): Promise<FileMetadata> {
		const parent = await this.#folder();
		const existing = await this.#find(parent, name);
		const boundary = `gateway_${crypto.randomUUID().replace(/-/g, '')}`;
		const encoder = new TextEncoder();
		const reader = content.getReader();
		let stage = 0;
		let done!: () => void;
		let fail!: (error: unknown) => void;
		const finished = new Promise<void>((resolve, reject) => {
			done = resolve;
			fail = reject;
		});
		const body = new ReadableStream<Uint8Array>({
			async pull(controller) {
				try {
					if (stage === 0) {
						stage = 1;
						controller.enqueue(
							encoder.encode(
								`--${boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n${JSON.stringify(existing ? { mimeType: contentType } : { name, parents: [parent], mimeType: contentType })}\r\n--${boundary}\r\nContent-Type: ${contentType}\r\n\r\n`,
							),
						);
						return;
					}
					const chunk = await reader.read();
					if (chunk.done) {
						controller.enqueue(encoder.encode(`\r\n--${boundary}--\r\n`));
						controller.close();
						done();
					} else {
						if (!(chunk.value instanceof Uint8Array)) throw new Error();
						controller.enqueue(chunk.value);
					}
				} catch (error) {
					logException('Drive upload stream failed', error);
					fail(error);
					controller.error(error);
				}
			},
			cancel(reason) {
				fail(reason);
				return reader.cancel(reason);
			},
		});
		// The request can fail before the transport consumes the stream.
		void finished.catch((error) => logException('Drive upload completion failed', error));
		const url = new URL(`https://www.googleapis.com/upload/drive/v3/files${existing ? `/${existing.id}` : ''}`);
		url.searchParams.set('uploadType', 'multipart');
		url.searchParams.set('supportsAllDrives', 'true');
		url.searchParams.set('fields', fields);
		try {
			const response = await this.#fetch('upload', url.toString(), {
				method: existing ? 'PATCH' : 'POST',
				headers: { 'Content-Type': `multipart/related; boundary=${boundary}` },
				body,
			});
			await finished;
			const saved = (await response.json()) as RecordFile;
			verified(saved, parent, name);
			if (saved.mimeType.startsWith(nativePrefix) || (existing && saved.id !== existing.id)) throw new Error();
			return metadata(saved);
		} catch (error) {
			logException('Drive upload failed', error);
			throw new Error('Drive request failed');
		}
	}

	async deleteFile(name: string): Promise<void> {
		const parent = await this.#folder();
		const file = await this.#required(parent, name);
		const url = new URL(`${api}/${file.id}`);
		url.searchParams.set('supportsAllDrives', 'true');
		await this.#fetch('delete', url.toString(), {
			method: 'PATCH',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify({ trashed: true }),
		});
	}
}
