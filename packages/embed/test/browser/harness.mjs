// The local stand-ins the examples and browser tests run against:
//
// - two mocks of Rhover's API (`uv run rc-sdk mock`), the sandbox (test keys)
//   and production (live keys, Website links), on 127.0.0.1;
// - Rhover's website, serving the built script at its versioned address with
//   the headers rhover-web serves it with, on localhost;
// - the host site, serving examples/embed/ with a strict Content Security
//   Policy and the most revealing referrer policy (unsafe-url), on another
//   localhost port.
//
// Three different origins, as in production: the host page loads the script
// from the website and the script calls only the API.
//
// Examples are written for developers to copy, with placeholders. Serving one
// replaces exactly these: the script's address on rhover.ai (with the current
// build's integrity hash, which the browser checks), YOUR_PUBLISHABLE_KEY,
// YOUR_SANDBOX_API_ORIGIN and YOUR_WEBSITE_LINK; a live (production) widget is
// pointed at the local production mock with api-origin.
import { spawn } from "node:child_process";
import { createHash, randomInt } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

export const repo = fileURLToPath(new URL("../../../../", import.meta.url));
const embed = new URL("../../", import.meta.url);
const pkg = JSON.parse(readFileSync(new URL("package.json", embed), "utf8"));
export const VERSION = pkg.version;
export const SCRIPT_PATH = `/embed/v${VERSION}/rhover.js`;

const B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
/** A made-up key of the right shape (no real key is ever in the repository). */
export function makeKey(mode, kind = "pk") {
  return `rho_${mode}_${kind}_${Array.from({ length: 43 }, () => B62[randomInt(62)]).join("")}`;
}
export const PROFESSIONAL_LINK = "4f6c2a1e-8b3d-4c5e-9f7a-1b2c3d4e5f60";
export const FIRM_LINK = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d";

/** The Content Security Policy every example page is served with. */
export function hostPolicy(website, apis) {
  return [
    "default-src 'none'",
    `script-src 'self' ${website}`,
    `connect-src ${apis.join(" ")}`,
    "style-src 'self'",
    "img-src 'none'",
    "font-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "require-trusted-types-for 'script'",
    "trusted-types 'none'",
  ].join("; ");
}

function startMock(mode) {
  const child = spawn("uv", ["run", "--frozen", "rc-sdk", "mock", "--port", "0", "--mode", mode], {
    cwd: repo,
    stdio: ["ignore", "pipe", "inherit"],
  });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`the ${mode} mock did not start within 60 s`)), 60_000);
    createInterface({ input: child.stdout }).on("line", (line) => {
      const match = /^listening (http:\/\/\S+)$/.exec(line);
      if (match) {
        clearTimeout(timer);
        resolve({ url: match[1], child });
      }
    });
    child.on("exit", (code) => reject(new Error(`the ${mode} mock exited (${code}) before listening`)));
  });
}

function listen(handler) {
  const server = createServer(handler);
  return new Promise((resolve) => {
    server.listen(0, "localhost", () => resolve({ server, url: `http://localhost:${server.address().port}` }));
  });
}

function builtScript() {
  const file = new URL("dist/script/rhover.js", embed);
  if (!existsSync(file)) throw new Error("dist/script/rhover.js is missing: run npm run build first");
  return readFileSync(file);
}

export function integrity(bytes) {
  return `sha384-${createHash("sha384").update(bytes).digest("base64")}`;
}

/** Start everything; returns the origins and a stop function. */
export async function start() {
  const [sandbox, production] = await Promise.all([startMock("test"), startMock("live")]);
  const website = await listen((req, res) => {
    if (req.method === "GET" && req.url === SCRIPT_PATH) {
      // The headers rhover-web serves the files under /embed/ with (D-284).
      res.writeHead(200, {
        "Content-Type": "text/javascript; charset=utf-8",
        "Cache-Control": "public, max-age=31536000, immutable",
        "Cross-Origin-Resource-Policy": "cross-origin",
        "Access-Control-Allow-Origin": "*",
        "X-Content-Type-Options": "nosniff",
      });
      res.end(builtScript());
      return;
    }
    res.writeHead(404).end();
  });
  const context = {
    sandbox: sandbox.url,
    production: production.url,
    website: website.url,
    host: "",
    sandboxKey: makeKey("test"),
    productionKey: makeKey("live"),
  };
  // The bundle stays in this process: the context goes to the test workers
  // through one environment variable, which Linux caps at 128 KiB.
  const reactApp = await bundleReactExample();
  const host = await listen((req, res) => serveExample(req, res, context, reactApp));
  context.host = host.url;
  return {
    ...context,
    stop() {
      sandbox.child.kill();
      production.child.kill();
      website.server.close();
      host.server.close();
    },
  };
}

const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css" };

/** Serve examples/embed/<path> with the placeholders filled in; /__blank/ serves a page from the query. */
function serveExample(req, res, ctx, reactApp) {
  const url = new URL(req.url, ctx.host);
  const policy = hostPolicy(ctx.website, [ctx.sandbox, ctx.production]);
  if (url.pathname === "/__page") {
    // A page made by a test, served with the policy the test asks for (the quickstart and CSP tests).
    res.writeHead(200, {
      "Content-Type": "text/html; charset=utf-8",
      "Content-Security-Policy": url.searchParams.get("csp") ?? policy,
      "Referrer-Policy": "unsafe-url",
    });
    res.end(fill(url.searchParams.get("html") ?? "", ctx));
    return;
  }
  if (url.pathname === "/react/app.js") {
    res.writeHead(200, { "Content-Type": TYPES[".js"], "Content-Security-Policy": policy });
    res.end(fill(reactApp, ctx));
    return;
  }
  const rel = url.pathname.replace(/^\/+/, "");
  const file = new URL(`examples/embed/${rel}`, new URL(`file://${repo}`));
  const type = TYPES[rel.slice(rel.lastIndexOf("."))];
  if (rel.includes("..") || !type || !existsSync(file)) {
    res.writeHead(404).end();
    return;
  }
  res.writeHead(200, { "Content-Type": type, "Content-Security-Policy": policy, "Referrer-Policy": "unsafe-url" });
  res.end(type.startsWith("text/html") ? fill(readFileSync(file, "utf8"), ctx) : readFileSync(file));
}

/** The React example as a browser bundle (@rhover/react must be built). */
async function bundleReactExample() {
  const result = await build({
    entryPoints: [`${repo}examples/embed/react/app.tsx`],
    bundle: true,
    format: "esm",
    platform: "browser",
    jsx: "automatic",
    write: false,
    define: { "process.env.NODE_ENV": '"production"' },
    logLevel: "error",
  });
  return result.outputFiles[0].text;
}

export function fill(html, ctx) {
  const sri = integrity(builtScript());
  return html
    .replace(
      /https:\/\/rhover\.ai\/embed\/v[^/]+\/rhover\.js" integrity="sha384-[^"]*"/g,
      `${ctx.website}${SCRIPT_PATH}" integrity="${sri}"`,
    )
    .replaceAll("YOUR_PUBLISHABLE_KEY", ctx.sandboxKey)
    .replaceAll("YOUR_SANDBOX_API_ORIGIN", ctx.sandbox)
    .replaceAll(
      'website-link="YOUR_WEBSITE_LINK"',
      `website-link="${PROFESSIONAL_LINK}" api-origin="${ctx.production}"`,
    )
    .replaceAll('website-link="YOUR_FIRM_WEBSITE_LINK"', `website-link="${FIRM_LINK}" api-origin="${ctx.production}"`);
}

/** Configure both mocks for the host origin, as a developer does in the console. */
export async function configure(ctx, extra = {}) {
  const post = (base, body) =>
    fetch(`${base}${body ? "/__mock/embed" : "/__mock/reset"}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body ?? {}),
    });
  await Promise.all([post(ctx.sandbox), post(ctx.production)]);
  const links = {
    [PROFESSIONAL_LINK]: { origin: ctx.host, target: "professional", label: "Avery Example" },
    [FIRM_LINK]: { origin: ctx.host, target: "firm", label: "Example Law Group" },
  };
  await Promise.all([
    post(ctx.sandbox, { appOrigins: [ctx.host], ...extra }),
    post(ctx.production, { appOrigins: [ctx.host], websiteLinks: links, ...extra }),
  ]);
}
