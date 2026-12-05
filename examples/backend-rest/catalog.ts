// Read your app's own record and the catalog it may use, with the app's secret key.
// Run from your server: RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> node catalog.ts
import { Rhover } from "@rhover/sdk";

const rhover = new Rhover(); // reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)

const app = await rhover.app.get();
console.log(`${app.name}: ${app.status} (${app.mode}), up to ${app.requestsPerMinute} requests a minute`);

for (const profession of (await rhover.profession.list()).items) {
  const areas = await rhover.specialty.list({ profession: profession.id });
  const places = await rhover.jurisdiction.list({ profession: profession.id });
  console.log(`${profession.label}: ${areas.items.length} practice areas in ${places.items.length} jurisdictions`);
  for (const area of areas.items) console.log(`  ${area.id}  ${area.label}`);
}
