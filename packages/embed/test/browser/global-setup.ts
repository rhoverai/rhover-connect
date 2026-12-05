// Starts the mocks, the website stand-in and the host site once for the run
// (see harness.mjs) and hands their origins to the tests through the
// environment. Returns the teardown.
import { start } from "./harness.mjs";

export default async function globalSetup(): Promise<() => void> {
  const ctx = await start();
  process.env.RHOVER_EMBED_TEST = JSON.stringify({ ...ctx, stop: undefined });
  return () => ctx.stop();
}
