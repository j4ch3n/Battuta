import { useEffect, useRef, useState, type FormEvent } from "react";

// Google sign-in and email-code sign-in, both through the app's auth route. The gateway sends the code mail;
// this component only calls the routes. Its text does not depend on the address.
export function SignIn() {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [email, setEmail] = useState("");
  // The address the current code was sent to. The code step works from this, not from the editable field.
  const [sentTo, setSentTo] = useState("");
  const [otp, setOtp] = useState("");
  const [codeSent, setCodeSent] = useState(false);
  const [emailBusy, setEmailBusy] = useState(false);
  const [emailFailed, setEmailFailed] = useState(false);
  const [codeBusy, setCodeBusy] = useState(false);
  const [codeFailed, setCodeFailed] = useState(false);
  // The gateway holds a new user until the owner approves; it redirects to the pending page, which the browser
  // cannot read from fetch, so the component shows the same waiting message instead.
  const [waiting, setWaiting] = useState(false);
  const codeInput = useRef<HTMLInputElement>(null);

  // Once a code is sent, the keyboard should be ready for it without another tap.
  useEffect(() => {
    if (codeSent) codeInput.current?.focus();
  }, [codeSent]);

  // The address to send to is passed in, so a new code always goes to the address the code step shows.
  async function sendCode(email: string) {
    setEmailBusy(true);
    setEmailFailed(false);
    try {
      const response = await fetch("/api/auth/email-otp/send-verification-otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ email, type: "sign-in" }),
      });
      if (!response.ok) {
        setEmailFailed(true);
        return;
      }
      setSentTo(email);
      setCodeSent(true);
    } catch {
      setEmailFailed(true);
    } finally {
      setEmailBusy(false);
    }
  }

  // Changing the address or asking for another code makes a typed code stale, so both clear it and its error.
  function changeAddress() {
    setCodeSent(false);
    setOtp("");
    setCodeFailed(false);
    setEmailFailed(false);
  }

  function requestNewCode() {
    setOtp("");
    setCodeFailed(false);
    void sendCode(sentTo);
  }

  async function verifyCode(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    // The code belongs to the address it was sent to, not to whatever the editable field now holds.
    const email = sentTo;
    setCodeBusy(true);
    setCodeFailed(false);
    try {
      const response = await fetch("/api/auth/sign-in/email-otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ email, otp }),
        redirect: "manual",
      });
      if (response.type === "opaqueredirect") {
        setWaiting(true);
        return;
      }
      if (!response.ok) {
        setCodeFailed(true);
        return;
      }
      const data = (await response.json().catch(() => null)) as { url?: string } | null;
      window.location.href = data?.url ?? "/";
    } catch {
      setCodeFailed(true);
    } finally {
      setCodeBusy(false);
    }
  }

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
    <div className="flex w-full flex-col items-stretch gap-3">
      <button
        type="button"
        onClick={signIn}
        disabled={busy}
        className="flex items-center justify-center gap-3 rounded-full border border-rule bg-white px-5 py-3 font-semibold shadow-sm transition duration-150 ease-out hover:-translate-y-px hover:shadow-md active:scale-[0.98] disabled:opacity-60"
      >
        <GoogleMark />
        {busy ? "Opening Google…" : "Continue with Google"}
      </button>
      {failed ? (
        <p role="alert" className="text-center text-sm text-[var(--chili)]">
          Sign-in could not start. Try again.
        </p>
      ) : null}
      <div aria-hidden="true" className="flex items-center gap-3 text-sm opacity-60">
        <span className="h-px flex-1 bg-rule" />
        or
        <span className="h-px flex-1 bg-rule" />
      </div>
      {waiting ? (
        <p role="status" className="text-center text-sm">
          You're signed up. The app owner will let you in soon; try again later.
        </p>
      ) : codeSent ? (
        <form onSubmit={verifyCode} className="flex flex-col items-stretch gap-3">
          <p className="text-center text-sm">
            Code sent to <span className="break-all font-semibold">{sentTo}</span>.{" "}
            <button type="button" onClick={changeAddress} className="underline">
              Change
            </button>
          </p>
          <input
            ref={codeInput}
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            aria-label="6-digit code"
            pattern="[0-9]{6}"
            maxLength={6}
            required
            value={otp}
            onChange={(event) => setOtp(event.target.value.replace(/\D/g, ""))}
            className="rounded-full border border-rule bg-white px-5 py-3 text-center tracking-[0.3em]"
          />
          <button
            type="submit"
            disabled={codeBusy}
            className="rounded-full bg-paint px-5 py-3 font-semibold text-ink shadow-sm transition duration-150 ease-out hover:-translate-y-px hover:shadow-md active:scale-[0.98] disabled:opacity-60"
          >
            {codeBusy ? "Signing in…" : "Sign in"}
          </button>
          {codeFailed ? (
            <p role="alert" className="text-center text-sm text-[var(--chili)]">
              That code didn't work. Check it and try again, or send a new code.
            </p>
          ) : null}
          <button
            type="button"
            onClick={requestNewCode}
            disabled={emailBusy}
            className="text-center text-sm text-[var(--grey)] underline disabled:opacity-60"
          >
            {emailBusy ? "Sending…" : "Send a new code"}
          </button>
          {emailFailed ? (
            <p role="alert" className="text-center text-sm text-[var(--chili)]">
              We couldn't send a code. Wait a minute and try again.
            </p>
          ) : null}
        </form>
      ) : (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            void sendCode(email);
          }}
          className="flex flex-col items-stretch gap-3"
        >
          <input
            type="email"
            aria-label="Email"
            autoComplete="email"
            placeholder="you@example.com"
            required
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className="rounded-full border border-rule bg-white px-5 py-3 text-center"
          />
          <button
            type="submit"
            disabled={emailBusy}
            className="rounded-full border border-rule bg-white px-5 py-3 font-semibold shadow-sm transition duration-150 ease-out hover:-translate-y-px hover:shadow-md active:scale-[0.98] disabled:opacity-60"
          >
            {emailBusy ? "Sending…" : "Email me a code"}
          </button>
          {emailFailed ? (
            <p role="alert" className="text-center text-sm text-[var(--chili)]">
              We couldn't send a code. Wait a minute and try again.
            </p>
          ) : null}
        </form>
      )}
    </div>
  );
}

function GoogleMark() {
  return (
    <svg aria-hidden="true" viewBox="0 0 48 48" className="h-5 w-5">
      <path
        fill="#FFC107"
        d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z"
      />
      <path
        fill="#FF3D00"
        d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.9 1.2 8 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z"
      />
      <path
        fill="#4CAF50"
        d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z"
      />
      <path
        fill="#1976D2"
        d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z"
      />
    </svg>
  );
}
