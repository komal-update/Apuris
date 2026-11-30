import { ToastProvider } from "@apuris/ui";
import { QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { PortalAuthProvider } from "./auth/PortalAuthProvider";
import { ChatPage, WidgetPage } from "./chat/ChatPage";
import { ArticlePage } from "./help/ArticlePage";
import { CategoryPage } from "./help/CategoryPage";
import { HelpHomePage } from "./help/HelpHomePage";
import { IssuePage } from "./help/IssuePage";
import { NotFound } from "./help/NotFound";
import { SearchPage } from "./help/SearchPage";
import { TenantLayout } from "./help/TenantLayout";
import { RequireCustomer } from "./pages/RequireCustomer";
import { makeQueryClient } from "./queryClient";
import { MyTicketsPage } from "./tickets/MyTicketsPage";
import { NewTicketPage } from "./tickets/NewTicketPage";
import { TicketDetailPage } from "./tickets/TicketDetailPage";
import { CsatPage } from "./tickets/CsatPage";
import { NotificationPreferencesPage } from "./tickets/NotificationPreferencesPage";

// Sign-in pulls in the form libraries; most visitors never need them.
const SignInPage = lazy(() =>
  import("./pages/SignInPage").then((m) => ({ default: m.SignInPage })),
);

export function AppRoutes({ hostname }: { hostname?: string }) {
  return (
    <Routes>
      <Route path="widget/frame" element={<WidgetPage />} />
      <Route element={<TenantLayout hostname={hostname} />}>
        <Route index element={<HelpHomePage />} />
        <Route path="c/:categorySlug" element={<CategoryPage />} />
        <Route path="i/:issueSlug" element={<IssuePage />} />
        <Route path="a/:articleSlug" element={<ArticlePage />} />
        <Route path="search" element={<SearchPage />} />
        <Route path="chat" element={<ChatPage />} />
        <Route path="rating" element={<CsatPage />} />
        <Route
          path="login"
          element={
            <Suspense fallback={<p role="status">Loading…</p>}>
              <SignInPage />
            </Suspense>
          }
        />
        <Route
          path="tickets"
          element={
            <RequireCustomer>
              <MyTicketsPage />
            </RequireCustomer>
          }
        />
        <Route
          path="tickets/new"
          element={
            <RequireCustomer>
              <NewTicketPage />
            </RequireCustomer>
          }
        />
        <Route
          path="tickets/notifications"
          element={
            <RequireCustomer>
              <NotificationPreferencesPage />
            </RequireCustomer>
          }
        />
        <Route
          path="tickets/:ticketId"
          element={
            <RequireCustomer>
              <TicketDetailPage />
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
