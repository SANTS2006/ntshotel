import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { addressIsLive, platformBase } from "./lib/platformAccess";
import { App } from "./App";
import { AuthProvider } from "./lib/auth";
import "./index.css";

// installable and usable on a poor connection; only in the built site, so development is never served from a cache
if ("serviceWorker" in navigator && import.meta.env.PROD) {
  window.addEventListener("load", () => void navigator.serviceWorker.register("/sw.js").catch(() => {}));
}

/** Inside the platform area the address must still be live. If not, the page is an ordinary, empty 404. */
async function start() {
  const root = createRoot(document.getElementById("root")!);
  if (!(await addressIsLive())) {
    document.title = "Not found";
    root.render(<main style={{ display: "grid", minHeight: "100vh", placeItems: "center", fontFamily: "system-ui" }}><p>404 · Page not found</p></main>);
    return;
  }
  root.render(
    <StrictMode>
      <BrowserRouter basename={platformBase()}>
        <AuthProvider>
          <App />
        </AuthProvider>
      </BrowserRouter>
    </StrictMode>,
  );
}
void start();
