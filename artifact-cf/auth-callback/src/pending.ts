const APP_ID_PATTERN = /^[a-z0-9]+(-[a-z0-9]+)*$/;

const WAITING_TITLE = 'Your account is waiting for approval';
const WAITING_BODY = "You're signed up. The app owner will let you in soon; try again later.";
const FAILED_TITLE = "Sign-in didn't complete";
const FAILED_BODY = 'Please go back to the app and try again.';
// A refused link must not reveal whether an account exists or suggest a fix.
const REFUSED_BODY = "This Google sign-in couldn't be completed.";

// The Worker renders the page so the query can be read server-side; the page itself carries no JavaScript.
// The only link is the sign-out form, whose origin comes from the registry, never from the query.
export function renderPending(searchParams: URLSearchParams, appOrigin: string): string {
	const error = searchParams.get('error');
	const waiting = error === 'account_pending';
	const refused = error === 'account_not_linked';
	const body = waiting ? WAITING_BODY : refused ? REFUSED_BODY : FAILED_BODY;
	const app = searchParams.get('app') ?? '';
	const appLine = APP_ID_PATTERN.test(app) ? `<p class="app">${escapeHtml(app)}</p>` : '';
	const signOut = `<form method="post" action="${escapeHtml(appOrigin)}/api/auth/pending-sign-out"><button type="submit">Sign out</button></form>`;
	return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>${waiting ? 'Waiting for approval' : 'Sign-in'}</title>
<link rel="stylesheet" href="/pending.css">
</head>
<body>
<main class="card">
<div class="chips" aria-hidden="true"><span></span><span></span><span></span></div>
${appLine}
<h1>${waiting ? WAITING_TITLE : FAILED_TITLE}</h1>
<p class="body">${body}</p>
${signOut}
</main>
</body>
</html>
`;
}

function escapeHtml(value: string): string {
	return value.replace(/[&<>"']/g, (char) => `&#${char.charCodeAt(0)};`);
}
