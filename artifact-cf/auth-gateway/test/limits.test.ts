import { env } from 'cloudflare:workers';
import { describe, expect, it } from 'vitest';
import { emailCodeLimits, reserveEmailSend } from '../src/limits';

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

// Each test owns a UTC day far from the others, so the shared table never leaks counts between tests.
let dayCounter = 0;
function freshDay(): number {
	dayCounter += 1;
	return Date.UTC(2040, 0, 1) + dayCounter * DAY;
}

let addressCounter = 0;
function freshAddress(): string {
	addressCounter += 1;
	return `person${addressCounter}-${dayCounter}@example.com`;
}

const LIMITS = { perAddressPerHour: 5, perIpPerHour: 20, perDay: 80 };

function send(address: string, clientIp: string, now: number, limits = LIMITS) {
	return reserveEmailSend(env.AUTH_DB, { address, clientIp, now }, limits);
}

describe('reserveEmailSend minimum interval', () => {
	it('refuses a second send to the same address within 60 seconds and allows one after', async () => {
		const start = freshDay() + HOUR;
		const address = freshAddress();
		expect(await send(address, '10.0.0.1', start)).toBe(true);
		expect(await send(address, '10.0.0.1', start + 59_000)).toBe(false);
		expect(await send(address, '10.0.0.1', start + MINUTE)).toBe(true);
	});

	it('does not count a refused send, so the interval runs from the last allowed send', async () => {
		const start = freshDay() + HOUR;
		const address = freshAddress();
		expect(await send(address, '10.0.0.2', start)).toBe(true);
		expect(await send(address, '10.0.0.2', start + 30_000)).toBe(false);
		expect(await send(address, '10.0.0.2', start + MINUTE)).toBe(true);
	});

	it('does not apply the interval across different addresses', async () => {
		const start = freshDay() + HOUR;
		expect(await send(freshAddress(), '10.0.0.3', start)).toBe(true);
		expect(await send(freshAddress(), '10.0.0.3', start + 1_000)).toBe(true);
	});
});

describe('reserveEmailSend caps', () => {
	it('refuses the send after the per-address cap within an hour and allows it once the oldest send falls out', async () => {
		const start = freshDay() + HOUR;
		const address = freshAddress();
		for (let i = 0; i < LIMITS.perAddressPerHour; i += 1) {
			expect(await send(address, `10.1.${i}.1`, start + i * MINUTE)).toBe(true);
		}
		expect(await send(address, '10.1.9.1', start + 10 * MINUTE)).toBe(false);
		expect(await send(address, '10.1.9.2', start + HOUR)).toBe(true);
	});

	it('refuses the send after the per-IP cap within an hour, across addresses', async () => {
		const start = freshDay() + HOUR;
		const limits = { ...LIMITS, perIpPerHour: 3 };
		for (let i = 0; i < limits.perIpPerHour; i += 1) {
			expect(await send(freshAddress(), '10.2.0.1', start + i * 1_000, limits)).toBe(true);
		}
		expect(await send(freshAddress(), '10.2.0.1', start + 10_000, limits)).toBe(false);
		expect(await send(freshAddress(), '10.2.0.2', start + 10_000, limits)).toBe(true);
	});

	it('refuses the send after the global daily cap across addresses and IPs, and resets at the next UTC day', async () => {
		const day = freshDay();
		const limits = { ...LIMITS, perDay: 3 };
		for (let i = 0; i < limits.perDay; i += 1) {
			expect(await send(freshAddress(), `10.3.0.${i}`, day + HOUR + i * 1_000, limits)).toBe(true);
		}
		expect(await send(freshAddress(), '10.3.1.1', day + 23 * HOUR, limits)).toBe(false);
		expect(await send(freshAddress(), '10.3.1.1', day + DAY + MINUTE, limits)).toBe(true);
	});
});

describe('emailCodeLimits', () => {
	it('reads each cap from its setting', () => {
		expect(
			emailCodeLimits({
				EMAIL_CODE_MAX_PER_ADDRESS_PER_HOUR: '2',
				EMAIL_CODE_MAX_PER_IP_PER_HOUR: '7',
				EMAIL_CODE_MAX_PER_DAY: '9',
			} as unknown as Env),
		).toEqual({ perAddressPerHour: 2, perIpPerHour: 7, perDay: 9 });
	});

	it.each(['0', '-1', '1.5', 'many', ''])('refuses the invalid cap value %j', (value) => {
		expect(() => emailCodeLimits({ EMAIL_CODE_MAX_PER_DAY: value } as unknown as Env)).toThrow();
	});
});
