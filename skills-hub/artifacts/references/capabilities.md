# Libraries and data

This file is the entry point for choosing a catalog library and getting data into a static page or an app.
Per-library recipes are in `dependencies/`. Libraries used together are in [interactions](interactions.md).

## Choose the kind's approach

| Topic                         | Static page                                                                                                                    | App                                                                                                        |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------- |
| How the library loads         | Pinned CDN URL through the inline import map in `index.html`                                                                   | Pinned npm package, bundled. Heavy libraries load on demand with `import()`                                |
| Where the code goes           | `index.js` (ES module)                                                                                                         | A React component. Hold the DOM node with `useRef`, create the library in `useEffect`, clean up on unmount |
| Data the author writes        | Inline in `index.js`, or a JSON file added with `build --file`                                                                 | A `.ts` module or JSON under `src/`, imported directly                                                     |
| Data computed at request time | Not available. A static page has no server code                                                                                | A server function (`createServerFn`). It stores nothing                                                    |
| Data the user supplies        | No storage. Use an app to keep user data                                                                                       | Small values in this browser; shared records in the D1 database (`--database`); files the app keeps in R2 (`--storage`); files in Drive through `gdrive` |
| Asset files (images, models)  | Added with `build --file`, fetched by relative URL. At most 25 MiB each when public                                            | In `public/`, fetched with the base path. Built output has a 20 MB soft budget                             |
| Adding a library later        | Edit the import map and its companion `vendor/importmap.json` by hand, link the CSS, update the file list with `replace-files` | `pnpm add --save-exact`, copy the licence notice, import the CSS                                           |
| When a library fails to load  | The CDN request fails and the library is missing. Keep the text or table so the page still reads                               | Bundled at build time. A missing package fails the build, not the visitor's page                           |

## Styling

Both kinds start from the shared theme: the article layout classes (`page`,
`article-head`, `headline`, `standfirst`, `article-body`, `prose`) and the project
colour as `--paint` and `--ink`. Build on it rather than replacing it.

- **Static page:** the theme loads before the base `styles.css` and each library's
  `vendor/<name>.css`. Base CSS owns the reading layout; each library's stylesheet
  owns its scoped host and controls, and copied styles are editable. Load each
  stylesheet once; do not add duplicate upstream links.
- **App:** `src/styles.css` imports Tailwind, `src/theme.css`, `src/project.css` and
  each `src/vendor/<name>.css`. Use the theme classes for the article layout and the
  Tailwind tokens `paint`, `ink`, `surface` and `rule` (for example `bg-paint
text-ink`) instead of new colours.
- **Both:** keep each library's internal SVG and canvas sizing; no global SVG or
  canvas overrides. CSS and fonts may load eagerly; keep JavaScript lazy.

## Reuse packages

Plan with packages before writing code.

1. **Catalog first.** Add a catalog vendor with `--vendor NAME` at `init`. Apps can add one later with the steps in the table above.
2. **Other packages (apps).** Use a maintained package with a permissive licence. Pin it exactly with
   `pnpm add --save-exact <package>@<version>`, with no `^` or `~`. Copy its licence notice into `public/licenses/`.
   Keep the lockfile; build uses `--frozen-lockfile`. Report the package and its licence in the final report.
3. **Heavy libraries (apps).** Load them with `import()` so they become on-demand chunks.
4. **Types (apps).** Build typechecks the app. A package without its own types needs its `@types/` package pinned to the matching version, as a dev dependency. Leaflet and Three.js need this; their references give the command.

Static pages use the catalog. A library added by hand needs the import-map steps in the table above.

## Libraries

| Library                                      | Use for                               | Data                                      | Static page source                                      | App source                                                                       |
| -------------------------------------------- | ------------------------------------- | ----------------------------------------- | ------------------------------------------------------- | -------------------------------------------------------------------------------- |
| [Chart.js](dependencies/chartjs.md)          | Quantitative charts                   | Labels, series, units, source             | Inline in `index.js`, or a JSON file via `build --file` | Imported JSON or TS, a server function, or saved browser data                    |
| [Three.js](dependencies/three.md)            | Spatial relationships that need 3D    | Geometry built in code, or glTF/GLB files | Model via `build --file`, loaded by relative URL        | `public/models/` with the base path; a stable CDN URL when large                 |
| [Mermaid](dependencies/mermaid.md)           | Static text-defined diagrams          | Diagram source text                       | Source in `index.js` or the page                        | Source string in a component                                                     |
| [live-diagram](dependencies/live-diagram.md) | Flowchart or state status, and replay | Diagram source and timeline events        | Same as Mermaid                                         | Same as Mermaid. Needs `mermaid` installed too                                   |
| [PhotoSwipe](dependencies/photoswipe.md)     | Image inspection and galleries        | Images with real pixel width and height   | Each image via `build --file`                           | `public/` with the base path, or imported images                                 |
| [KaTeX](dependencies/katex.md)               | Mathematical notation                 | TeX expressions                           | TeX in `index.js`, rendered by KaTeX                    | TeX string rendered with `katex.renderToString`                                  |
| [Anime.js](dependencies/animejs.md)          | Motion on the author's own elements   | None                                      | Target elements in the page                             | Target refs in an effect                                                         |
| [Leaflet](dependencies/leaflet.md)           | Maps of places, routes and trails     | Map JSON from the location service        | `add-map --map-id` only                                 | Copy `/maps/<map_id>` JSON into `src/maps/` before build, then draw with Leaflet |

## Getting data in

### Static page

Add the file to the working set with `build --file`, then fetch it by relative URL.

```sh
battuta-artifact build --project P --artifact A --file data.json
```

```js
// index.js
const response = await fetch("./data.json");
const data = await response.json();
```

Flags are in [commands](commands.md).

### App: data the author writes

```ts
import sales from "./data/sales.json";
```

If typecheck rejects the JSON import, add `"resolveJsonModule": true` to `compilerOptions` in `tsconfig.json`.

### App: files in `public/`

Build the URL from the base path. Do not hard-code the path.

```ts
const url = `${import.meta.env.BASE_URL}data/sales.json`;
const sales = await (await fetch(url)).json();
```

### App: data computed at request time

```ts
// src/server/time.ts
import { createServerFn } from "@tanstack/react-start";

export const serverTime = createServerFn({ method: "GET" }).handler(async () =>
  new Date().toISOString(),
);
```

Call it from a component in an effect: `serverTime().then(setTime);`. The function stores nothing. There is no database.

### App: data the user supplies

- **Small values:** keep them in this browser with the `useLocalStorage` pattern. See [browser storage](browser-storage.md).
- **Shared records:** keep them in the app's D1 database. See [database](database.md).
- **Files the app keeps:** turn on `--storage` and call the app's file routes; 25 MB per file is recommended. See [file storage](file-storage.md).
- **Files in Drive:** when the owner wants them in Drive, upload and download through `env.GDRIVE` from server code. See [Drive files](gdrive.md).

### Location data (maps)

Get map data from a location search with the `geo-service` skill. The search returns a `map_id`, which expires after 7 days.

The location service runs only on this machine. A visitor's browser cannot reach it, so copy the data in while you author.

- **Static page:** `battuta-artifact add-map --project P --artifact A --map-id ID`. Requires `--vendor leaflet` at `init`. See [commands](commands.md).
- **App:** copy the map JSON into `src/maps/`, then import it and draw it with Leaflet.

```sh
curl -fsS http://127.0.0.1:8904/maps/<map_id> -o src/maps/main.json
```

## Rules for all libraries

- Never put the owner's coordinates, place IDs, keys or secrets in data or code.
- Label every data set as illustrative, measured or live.
- Keep a text or table equivalent of every chart or figure.
- Data and asset files count towards size limits: 25 MiB per file on a public static page, and a 20 MB soft budget on an app's built output.
  For large media in an app, use a stable CDN URL. Never load the app's own scripts from a CDN.
- Keep attribution and licence notices visible, including the map `attribution` entries and the notices in `public/licenses/`.
