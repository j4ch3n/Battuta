import { build } from "esbuild";
import { existsSync } from "node:fs";
import { readFile, readdir } from "node:fs/promises";
import { resolve, dirname, join } from "node:path";
import { createRequire } from "node:module";

const [source, destination] = process.argv.slice(2).map((path) => resolve(path));
if (!source || !destination) throw new Error("Usage: build-bots.mjs SOURCE DESTINATION");
const entries = {
  "memory-client/configure-scheduler.mjs": "bots/_shared/memory-client/dist/configure-scheduler.js",
  "memory-client/configure-dream.mjs": "bots/_shared/memory-client/dist/configure-dream.js",
};
const builds = Object.entries(entries).map(([entry, output]) => ({ entry, output }));
// Every staged profile records its extensions; other folders under bots/ (such as _shared) have none.
const profiles = (await readdir(join(destination, "bots"), { withFileTypes: true }))
  .filter(
    (entry) =>
      entry.isDirectory() &&
      existsSync(join(destination, "bots", entry.name, ".pi/extension-build.json")),
  )
  .map((entry) => entry.name);
for (const profile of profiles) {
  const map = JSON.parse(
    await readFile(join(destination, "bots", profile, ".pi/extension-build.json"), "utf8"),
  );
  for (const { name, source: entry } of map) {
    builds.push({ entry, output: `bots/${profile}/.pi/extensions/${name}/dist/index.js` });
    // The worker extension starts delegated harnesses through the launcher, and Claude and agy through their
    // proxies, all from beside its bundle.
    if (name === "assignment-worker")
      for (const script of ["claude-proxy", "agy-proxy", "harness-launcher"])
        builds.push({
          entry: `assignment-worker/${script}.ts`,
          output: `bots/${profile}/.pi/extensions/${name}/dist/${script}.js`,
        });
  }
}
for (const { entry, output } of builds) {
  const outfile = join(destination, output);
  const result = await build({
    entryPoints: [join(source, entry)],
    outfile,
    bundle: true,
    packages: "external",
    plugins: [
      {
        name: "bundle-workspace",
        setup(build) {
          build.onResolve({ filter: /^@battuta\// }, (args) => ({
            path: createRequire(args.importer).resolve(args.path),
          }));
        },
      },
    ],
    platform: "node",
    format: "esm",
    target: "node24",
    sourcemap: false,
    metafile: true,
    write: true,
  });
  const owner = dirname(dirname(outfile));
  const manifest = JSON.parse(await readFile(join(owner, "package.json"), "utf8"));
  for (const item of Object.values(result.metafile.outputs)) {
    for (const imported of item.imports.filter((value) => value.external)) {
      if (imported.path.startsWith("node:")) continue;
      const name = imported.path.startsWith("@")
        ? imported.path.split("/").slice(0, 2).join("/")
        : imported.path.split("/")[0];
      if (!manifest.dependencies?.[name])
        throw new Error(`Undeclared runtime dependency ${name} for ${output}`);
    }
  }
}
