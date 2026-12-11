import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ErrorBoundary } from "./components/common/error-boundary";
import { AuthGate } from "./features/auth/auth-context";
import { JobsProvider } from "./features/jobs/jobs-context";
import { ThemeProvider } from "./hooks/use-theme";
import "./index.css";
import { router } from "./router";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <ErrorBoundary>
      <ThemeProvider>
        <main className="text-foreground">
          <AuthGate>
            <JobsProvider>
              <RouterProvider router={router} />
            </JobsProvider>
          </AuthGate>
        </main>
      </ThemeProvider>
    </ErrorBoundary>
  </StrictMode>,
);
