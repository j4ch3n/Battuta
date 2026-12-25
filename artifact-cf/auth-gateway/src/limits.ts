export type EmailCodeLimits = { perAddressPerHour: number; perIpPerHour: number; perDay: number };

// Sends to one address are at least this far apart, whatever the hourly cap allows.
export const MIN_SEND_INTERVAL_MS = 60_000;
const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;

const DEFAULTS = { perAddressPerHour: '5', perIpPerHour: '20', perDay: '80' } as const;

// Reads the caps from settings. An unset setting takes its default; an invalid one fails the send, not sign-in.
export function emailCodeLimits(env: Env): EmailCodeLimits {
	return {
		perAddressPerHour: positiveInteger(env.EMAIL_CODE_MAX_PER_ADDRESS_PER_HOUR ?? DEFAULTS.perAddressPerHour),
		perIpPerHour: positiveInteger(env.EMAIL_CODE_MAX_PER_IP_PER_HOUR ?? DEFAULTS.perIpPerHour),
		perDay: positiveInteger(env.EMAIL_CODE_MAX_PER_DAY ?? DEFAULTS.perDay),
	};
}

function positiveInteger(value: string): number {
	if (!/^[1-9][0-9]*$/.test(value)) throw new Error(`Email code limit must be a positive integer, got ${JSON.stringify(value)}`);
	return Number(value);
}

// Records one send and returns true only if every cap still has room. The check and the insert are one
// statement, so concurrent requests cannot both pass a cap. A refused send is not recorded.
export async function reserveEmailSend(
	db: D1Database,
	request: { address: string; clientIp: string; now: number },
	limits: EmailCodeLimits,
): Promise<boolean> {
	const { address, clientIp, now } = request;
	const dayStart = now - (now % DAY_MS);
	const hourStart = now - HOUR_MS;
	await db.prepare('DELETE FROM _email_sends WHERE sent_at <= ?1').bind(Math.min(dayStart, hourStart)).run();
	const result = await db
		.prepare(
			`INSERT INTO _email_sends (address, client_ip, sent_at)
SELECT ?1, ?2, ?3
WHERE NOT EXISTS (SELECT 1 FROM _email_sends WHERE address = ?1 AND sent_at > ?4)
  AND (SELECT count(*) FROM _email_sends WHERE address = ?1 AND sent_at > ?5) < ?6
  AND (SELECT count(*) FROM _email_sends WHERE client_ip = ?2 AND sent_at > ?5) < ?7
  AND (SELECT count(*) FROM _email_sends WHERE sent_at > ?8) < ?9`,
		)
		.bind(
			address,
			clientIp,
			now,
			now - MIN_SEND_INTERVAL_MS,
			hourStart,
			limits.perAddressPerHour,
			limits.perIpPerHour,
			dayStart,
			limits.perDay,
		)
		.run();
	return result.meta.changes === 1;
}
