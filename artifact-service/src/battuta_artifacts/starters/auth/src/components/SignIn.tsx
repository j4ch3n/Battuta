import { useState } from "react";

// Starts Google sign-in through the app's auth route; the gateway answers with the provider URL to visit.
export function SignIn() {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  async function signIn() {
    setBusy(true);
    setFailed(false);
    const response = await fetch("/api/auth/sign-in/social", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ provider: "google", callbackURL: "/" }),
    });
    const data = (await response.json().catch(() => null)) as { url?: string } | null;
    if (!response.ok || !data?.url) {
      setBusy(false);
      setFailed(true);
      return;
    }
    window.location.href = data.url;
  }

  return (
    <div className="flex flex-col items-start gap-2">
      <button type="button" onClick={signIn} disabled={busy} className="border px-4 py-2">
        {busy ? "Opening Google…" : "Sign in with Google"}
      </button>
      {failed ? <p role="alert">Sign-in could not start. Try again.</p> : null}
    </div>
  );
}
