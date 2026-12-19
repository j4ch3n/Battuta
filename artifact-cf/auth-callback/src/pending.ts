const APP_ID_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;

const WAITING_MESSAGE = 'Your account is waiting for approval';
const FAILED_MESSAGE = "Sign-in didn't complete, please try again";

// The Worker renders the page so the query can be read server-side; the page
// itself carries no JavaScript and no links built from query values.
export function renderPending(searchParams: URLSearchParams): string {
	const message = searchParams.get('error') === 'account_pending' ? WAITING_MESSAGE : FAILED_MESSAGE;
	const app = searchParams.get('app') ?? '';
	const appLine = APP_ID_PATTERN.test(app) ? `<p class="app">${escapeHtml(app)}</p>` : '';
	return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Battuta sign-in</title>
<link rel="stylesheet" href="/pending.css">
</head>
<body>
<main>
<h1>${message}</h1>
${appLine}
</main>
</body>
</html>
`;
}

function escapeHtml(value: string): string {
	return value.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);
}
