// Try the examples in your own browser against the local mocks:
//   npm run build -w @rhover/embed && npm run demo -w @rhover/embed
import { configure, start } from "./harness.mjs";

const ctx = await start();
await configure(ctx);
console.log(
  `Examples:      ${ctx.host}/html/partner.html (also help-picker, suggest, lawyer-site, firm-site, quickstart)`,
);
console.log(`React example: ${ctx.host}/react/index.html (after npm run build -w @rhover/react and the bundle step)`);
console.log("Press Ctrl+C to stop.");
for (const signal of ["SIGINT", "SIGTERM"]) {
  process.on(signal, () => {
    ctx.stop();
    process.exit(0);
  });
}
