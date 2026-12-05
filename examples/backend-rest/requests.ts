// Follow the requests your app created for a person: every page, newest first.
import { RhoverForPerson } from "@rhover/sdk";

const rhover = new RhoverForPerson({
  // A function is called for every request, so it can return a refreshed token.
  accessToken: async () => process.env.RHOVER_ACCESS_TOKEN ?? "",
});

const counts = new Map<string, number>();
for await (const request of rhover.paginate("request.own.list", { limit: 10 })) {
  counts.set(request.state, (counts.get(request.state) ?? 0) + 1);
  const lawyer = request.lawyerName ? ` with ${request.lawyerName}` : "";
  console.log(`${request.createdAt}  ${request.practiceArea} in ${request.jurisdiction}: ${request.state}${lawyer}`);
}
console.log(Object.fromEntries(counts));
