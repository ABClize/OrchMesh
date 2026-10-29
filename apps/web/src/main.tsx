import { LeaveConfirmation } from "./components/LeaveConfirmation";
import { PageErrorBoundary } from "./components/PageErrorBoundary";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "./index.css";
import App from "./App.tsx";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <PageErrorBoundary>
      <App />
    </PageErrorBoundary>
    <LeaveConfirmation />
  </StrictMode>,
);
