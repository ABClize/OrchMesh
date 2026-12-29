import { createRoot } from "react-dom/client";
import { Prototype } from "./Prototype";

if (import.meta.env.DEV || import.meta.env.MODE === "workflow-preview")
  createRoot(document.getElementById("root")!).render(<Prototype />);
