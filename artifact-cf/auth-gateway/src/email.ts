export type EmailCodeMessage = { to: string; code: string };

// Both settings are required for every gateway: the code sign-in plugin is always installed, so a missing sender
// stops the gateway with a server-side error that names the setting. The error never carries a value.
const REQUIRED_EMAIL_SETTINGS = ['RESEND_API_KEY', 'AUTH_EMAIL_FROM'] as const;

export function assertEmailSettings(env: Env): void {
	for (const name of REQUIRED_EMAIL_SETTINGS) {
		if (!env[name]) throw new Error(`${name} is not configured`);
	}
}

export async function sendEmailCode(env: Env, message: EmailCodeMessage): Promise<void> {
	if (!env.RESEND_API_KEY) throw new Error('Email code sender is not configured');
	const response = await fetch('https://api.resend.com/emails', {
		method: 'POST',
		headers: { authorization: `Bearer ${env.RESEND_API_KEY}`, 'content-type': 'application/json' },
		body: JSON.stringify({
			from: env.AUTH_EMAIL_FROM,
			to: [message.to],
			subject: 'Your sign-in code',
			text: `Your sign-in code is ${message.code}. It expires in 10 minutes and works once.`,
		}),
	});
	if (!response.ok) throw new Error(`Email code send failed with status ${response.status}`);
}
