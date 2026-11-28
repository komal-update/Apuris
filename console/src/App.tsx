import { ToastProvider } from "@relay/ui";
import { QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { makeQueryClient } from "./queryClient";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";

// Component gallery for checking tokens, focus states and both themes; dev builds only.
const UiGallery = import.meta.env.DEV ? lazy(() => import("./pages/UiGallery")) : null;

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<HomePage />} />
      {UiGallery && (
        <Route
          path="/dev/ui"
          element={
            <Suspense fallback={null}>
              <UiGallery />
            </Suspense>
          }
        />
      )}
      <Route path="*" element={<NotFoundPage />} />
    </Routes>
  );
}

export function App() {
  const [queryClient] = useState(makeQueryClient);
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  );
}
