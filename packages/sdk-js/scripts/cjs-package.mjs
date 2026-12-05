// Mark dist/cjs as CommonJS: the package itself is "type": "module", so Node
// would otherwise read the CommonJS build's .js files as ES modules.
import { writeFileSync } from "node:fs";

writeFileSync(new URL("../dist/cjs/package.json", import.meta.url), `${JSON.stringify({ type: "commonjs" })}\n`);
