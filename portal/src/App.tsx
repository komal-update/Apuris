import { ToastProvider } from "@relay/ui";
import { QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { PortalAuthProvider } from "./auth/PortalAuthProvider";
import { ArticlePage } from "./help/ArticlePage";
import { CategoryPage } from "./help/CategoryPage";
import { HelpHomePage } from "./help/HelpHomePage";
import { IssuePage } from "./help/IssuePage";
import { NotFound } from "./help/NotFound";
import { SearchPage } from "./help/SearchPage";
import { TenantLayout } from "./help/TenantLayout";
import { RequireCustomer } from "./pages/RequireCustomer";
import { SignInPage } from "./pages/SignInPage";
import { TicketsPlaceholder } from "./pages/TicketsPlaceholder";
import { makeQueryClient } from "./queryClient";

export function AppRoutes({ hostname }: { hostname?: string }) {
  return (
    <Routes>
      <Route element={<TenantLayout hostname={hostname} />}>
        <Route index element={<HelpHomePage />} />
        <Route path="c/:categorySlug" element={<CategoryPage />} />
        <Route path="i/:issueSlug" element={<IssuePage />} />
        <Route path="a/:articleSlug" element={<ArticlePage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="login" element={<SignInPage />} />
        <Route
          path="tickets/*"
          element={
            <RequireCustomer>
              <TicketsPlaceholder />
            </RequireCustomer>
          }
        />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export function App() {
  const [queryClient] = useState(makeQueryClient);
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <PortalAuthProvider>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </PortalAuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
}
