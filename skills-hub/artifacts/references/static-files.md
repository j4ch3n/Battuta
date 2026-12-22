# Data and asset files

Use data and asset files for charts, figures, models, images and other files the
page loads. Static pages and apps both support them, with different steps.

## Static page

Add each file to the working set with `build --file`, then fetch it by relative URL.

```sh
battuta-artifact build --project procurement --artifact sizing --file data.json --json
```

```js
// index.js
const data = await (await fetch("./data.json")).json();
```

Each file is at most 25 MiB on a public static page. Flags are in [commands](commands.md).

## App

Put the file in `public/` and build the URL from the base path. Do not hard-code the
path.

```ts
const url = `${import.meta.env.BASE_URL}data/sales.json`;
const sales = await (await fetch(url)).json();
```

Built output has a 20 MB soft budget; the build warns above it. For large media, use an
existing, stable CDN URL. Never load the app's own scripts from a CDN.

## Data the author writes

For an app, a `.ts` module or JSON under `src/` can be imported directly. If typecheck
rejects a JSON import, add `"resolveJsonModule": true` to `compilerOptions` in
`tsconfig.json`.
