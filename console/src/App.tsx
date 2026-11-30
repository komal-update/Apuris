import { ToastProvider } from "@apuris/ui";
import { QueryClientProvider } from "@tanstack/react-query";
import { lazy, Suspense, useState } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";

import { AuthProvider } from "./auth/AuthProvider";
import { PublicOnly, RequireAuth } from "./auth/guards";
import { AppShell } from "./layout/AppShell";
import { AcceptInvitePage } from "./pages/auth/AcceptInvitePage";
import { ForgotPasswordPage } from "./pages/auth/ForgotPasswordPage";
import { LoginPage } from "./pages/auth/LoginPage";
import { ResetPasswordPage } from "./pages/auth/ResetPasswordPage";
import { SignupPage } from "./pages/auth/SignupPage";
import { DashboardPage } from "./pages/DashboardPage";
import { AnalyticsAlertsPage } from "./pages/AnalyticsAlertsPage";
import { KbEditorPage } from "./pages/kb/KbEditorPage";
import { KbListPage } from "./pages/kb/KbListPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { OnboardingPage } from "./pages/onboarding/OnboardingPage";
import { UploadDetailPage } from "./pages/onboarding/UploadDetailPage";
import { SettingsPage } from "./pages/SettingsPage";
import { TeamPage } from "./pages/TeamPage";
import { IssueTreePage } from "./pages/tree/IssueTreePage";
import { TicketDetailPage } from "./pages/tickets/TicketDetailPage";
import { TicketListPage } from "./pages/tickets/TicketListPage";
import { RoutingPage } from "./pages/RoutingPage";
import { SlaSettingsPage } from "./pages/SlaSettingsPage";
import { makeQueryClient } from "./queryClient";

// Component gallery for checking tokens, focus states and both themes; dev builds only.
const UiGallery = import.meta.env.DEV ? lazy(() => import("./pages/UiGallery")) : null;

export function AppRoutes() {
  return (
    <Routes>
      <Route
        path="/login"
        element={
          <PublicOnly>
            <LoginPage />
          </PublicOnly>
        }
      />
      <Route
        path="/signup"
        element={
          <PublicOnly>
            <SignupPage />
          </PublicOnly>
        }
      />
      <Route
        path="/forgot-password"
        element={
          <PublicOnly>
            <ForgotPasswordPage />
          </PublicOnly>
        }
      />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route
        path="/accept-invite"
        element={
          <PublicOnly>
            <AcceptInvitePage />
          </PublicOnly>
        }
      />
      <Route
        element={
          <RequireAuth>
            <AppShell />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="analytics/alerts" element={<AnalyticsAlertsPage />} />
        <Route path="onboarding" element={<OnboardingPage />} />
        <Route path="onboarding/uploads/:uploadId" element={<UploadDetailPage />} />
        <Route path="issue-tree" element={<IssueTreePage />} />
        <Route path="kb" element={<KbListPage />} />
        <Route path="kb/:articleId" element={<KbEditorPage />} />
        <Route path="tickets" element={<TicketListPage />} />
        <Route path="tickets/:ticketId" element={<TicketDetailPage />} />
        <Route path="routing" element={<RoutingPage />} />
        <Route path="sla" element={<SlaSettingsPage />} />
        <Route path="team" element={<TeamPage />} />
        <Route path="settings" element={<SettingsPage />} />
      </Route>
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
        <AuthProvider>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </AuthProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
}
