// A React page with Rhover's button and help picker (@rhover/react).
import { RhoverButton, RhoverHelpPicker } from "@rhover/react";
import { useState } from "react";
import { createRoot } from "react-dom/client";

const PUBLISHABLE_KEY = "YOUR_PUBLISHABLE_KEY"; // rho_test_pk_... from the developer console
const API_ORIGIN = "YOUR_SANDBOX_API_ORIGIN"; // the sandbox API origin; leave it out with a live key

function App() {
  const [status, setStatus] = useState("");
  return (
    <main>
      <h1>Protect your brand</h1>
      <p>Registering a trademark? A lawyer licensed in your state can file it for you.</p>
      <RhoverButton
        publishableKey={PUBLISHABLE_KEY}
        apiOrigin={API_ORIGIN}
        practiceArea="trademark_registration"
        onOpen={() => setStatus("Rhover opened in a new tab.")}
        onError={(reason) => setStatus(`Rhover could not start (${reason}).`)}
      />
      <h2>Something else?</h2>
      <RhoverHelpPicker publishableKey={PUBLISHABLE_KEY} apiOrigin={API_ORIGIN} />
      <p role="status">{status}</p>
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
