import { getMigrations } from 'better-auth/db/migration';
import { appTables } from './tables';
import { tablePrefix } from './props';
import type { AppProps } from './props';

export type AppRow = {
	app_id: string;
	origin: string;
	providers_json: string;
	default_user_active: number;
	enabled: number;
};

const ROW_CACHE_MS = 15_000;
const ensured = new Map<string, Promise<void>>();
const rows = new Map<string, { row: AppRow | null; expires: number }>();

const UPSERT_APP = `
INSERT INTO _platform_apps (app_id, origin, providers_json) VALUES (?1, ?2, ?3)
ON CONFLICT(app_id) DO UPDATE SET
  origin = excluded.origin,
  providers_json = excluded.providers_json,
  updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')`;

const SELECT_APP = `
SELECT app_id, origin, providers_json, default_user_active, enabled
FROM _platform_apps WHERE app_id = ?1 LIMIT 1`;

// Creates the app's user pool tables (Better Auth owns the schema) and its registry row once per isolate.
// The upsert never changes default_user_active or enabled, which are owner switches.
export function ensureApp(env: Env, app: AppProps): Promise<void> {
	let pending = ensured.get(app.appId);
	if (!pending) {
		pending = registerApp(env, app).catch((error: unknown) => {
			ensured.delete(app.appId);
			throw error;
		});
		ensured.set(app.appId, pending);
	}
	return pending;
}

export async function registerApp(env: Env, app: AppProps): Promise<void> {
	const migrations = await getMigrations({ ...appTables(env, tablePrefix(app.appId)) } as never);
	await migrations.runMigrations();
	await env.AUTH_DB.prepare(UPSERT_APP).bind(app.appId, app.origin, JSON.stringify(app.providers)).run();
}

export async function loadApp(env: Env, appId: string): Promise<AppRow | null> {
	const cached = rows.get(appId);
	if (cached && cached.expires > Date.now()) return cached.row;
	const row = await env.AUTH_DB.prepare(SELECT_APP).bind(appId).first<AppRow>();
	rows.set(appId, { row, expires: Date.now() + ROW_CACHE_MS });
	return row;
}
