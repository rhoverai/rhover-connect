// The page learns only that Rhover opened, or why it could not: never a handoff id or anything about the person.
const status = document.getElementById("rhover-status");
document.addEventListener("rhover:open", () => {
  status.textContent = "Rhover opened in a new tab.";
});
document.addEventListener("rhover:error", (event) => {
  status.textContent = `Rhover could not start (${event.detail.reason}).`;
});
