// Build the hosted script: one self-contained, minified file per version
// (dist/script/rhover.js), checked against its size budget.
//
//   node scripts/bundle.mjs            build and check
//   node scripts/bundle.mjs --release  also write releases/<version>/rhover.js and
//                                      its entry in releases/manifest.json (use
//                                      rc-release --target embed build, which refuses
//                                      a tagged version: a released file never changes)
//
// The file is served by Rhover's website at /embed/v<version>/rhover.js and
// loaded with its Subresource Integrity hash. esbuild is pinned, so the same
// sources always give the same bytes; CI rebuilds the current version, tagged
// or not, and compares it with its release file (rc-release --target embed check).
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { build } from "esbuild";

const root = new URL("../", import.meta.url);
const pkg = JSON.parse(readFileSync(new URL("package.json", root), "utf8"));
const version = pkg.version;
const declared = /export const VERSION = "([^"]+)"/.exec(readFileSync(new URL("src/version.ts", root), "utf8"))?.[1];
if (declared !== version) {
  throw new Error(`src/version.ts says ${declared}, package.json says ${version}: run rc-release --target embed bump`);
}

/** The largest the gzip-compressed script may be (D-284 allows 15 KB; this budget is stricter). */
export const BUDGET_GZIP_BYTES = 8 * 1024;

const result = await build({
  entryPoints: [new URL("src/script.ts", root).pathname],
  bundle: true,
  format: "iife",
  platform: "browser",
  target: ["es2022", "chrome105", "firefox110", "safari16.4"],
  minify: true,
  legalComments: "none",
  charset: "utf8",
  write: false,
  banner: { js: `/*! Rhover embed ${version} | Apache-2.0 | github.com/rhoverai/rhover-connect */` },
});
const bytes = Buffer.from(result.outputFiles[0].contents);
const gzip = gzipSync(bytes, { level: 9 }).length;
if (gzip > BUDGET_GZIP_BYTES) {
  throw new Error(`the script is ${gzip} bytes gzip-compressed, over its budget of ${BUDGET_GZIP_BYTES}`);
}
mkdirSync(new URL("dist/script/", root), { recursive: true });
writeFileSync(new URL("dist/script/rhover.js", root), bytes);
const entry = {
  file: `releases/${version}/rhover.js`,
  path: `/embed/v${version}/rhover.js`,
  integrity: `sha384-${createHash("sha384").update(bytes).digest("base64")}`,
  sha256: createHash("sha256").update(bytes).digest("hex"),
  bytes: bytes.length,
  gzipBytes: gzip,
};
console.log(
  `dist/script/rhover.js: ${entry.bytes} bytes, ${gzip} gzip (budget ${BUDGET_GZIP_BYTES}), ${entry.integrity}`,
);

if (process.argv.includes("--release")) {
  const manifestUrl = new URL("releases/manifest.json", root);
  let manifest = { versions: {} };
  try {
    manifest = JSON.parse(readFileSync(manifestUrl, "utf8"));
  } catch {
    // The first release writes the manifest.
  }
  mkdirSync(new URL(`releases/${version}/`, root), { recursive: true });
  writeFileSync(new URL(entry.file, root), bytes);
  manifest.versions[version] = entry;
  manifest.versions = Object.fromEntries(Object.entries(manifest.versions).sort(([a], [b]) => compare(a, b)));
  writeFileSync(manifestUrl, `${JSON.stringify(manifest, null, 2)}\n`);
  console.log(`wrote ${entry.file} and its entry in releases/manifest.json`);
}

function compare(a, b) {
  const pa = a.split(/[.-]/).map((p) => Number(p));
  const pb = b.split(/[.-]/).map((p) => Number(p));
  for (let i = 0; i < 3; i++) if (pa[i] !== pb[i]) return pa[i] - pb[i];
  return 0;
}
