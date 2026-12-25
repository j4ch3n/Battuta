export type EmailCodeMessage = { to: string; code: string };

// The code sign-in plugin is installed only when a Resend key is configured, so Google sign-in never depends on it.
export function emailCodeEnabled(env: Env): boolean {
	return Boolean(env.RESEND_API_KEY);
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
