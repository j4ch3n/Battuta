# Routes and server functions

Use client routes for pages that respond to the reader, and server functions for
code that runs on the app's Worker. Available to private and public apps
(`init --kind app`). Server functions store nothing on their own; add the
[database](database.md) for records or [gdrive](gdrive.md) for files.

## Routes

- Put pages in `src/routes/` (file-based TanStack routes).
- Mark each route `ssr: false`. The shell must stay route-neutral: without the flag,
  unknown deep links fail to hydrate.

## Server functions

- Put server code in `src/server/`. Define each function with `createServerFn`, and
  check its input with `.validator()`.
- The starter's example returns the server time and stores nothing:

```ts
// src/server/time.ts
import { createServerFn } from "@tanstack/react-start";

export const getServerTime = createServerFn({ method: "GET" }).handler(() =>
  new Date().toISOString(),
);
```

- Call it from a component in an effect: `getServerTime().then(setTime);`.
- Server functions run in the app's Worker. A private app's server functions reach the
  Worker only through the private link, behind Cloudflare Access. Browsers calling
  them from another site are refused.
