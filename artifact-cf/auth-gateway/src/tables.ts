// Per-app Better Auth tables. getMigrations() derives the schema from these names and the
// `status` field, and createAppAuth() uses the same names at runtime, so both stay in step.
export function appTables(env: Env, prefix: string) {
	return {
		database: env.AUTH_DB,
		user: {
			modelName: `${prefix}_user`,
			additionalFields: { status: { type: 'string', defaultValue: 'disabled', input: false } },
		},
		session: { modelName: `${prefix}_session` },
		account: { modelName: `${prefix}_account` },
		verification: { modelName: `${prefix}_verification` },
	} as const;
}
