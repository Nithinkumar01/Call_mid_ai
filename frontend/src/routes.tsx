import { Outlet, type RouteObject } from "react-router";

import { AuthProvider } from "./auth/AuthContext";
import { RedirectIfAuthenticated, RequireAuth, RequirePermission } from "./auth/guards";
import { AppLayout } from "./layouts/AppLayout";
import { AccountPage } from "./pages/AccountPage";
import { ForgotPasswordPage } from "./pages/auth/ForgotPasswordPage";
import { LoginPage } from "./pages/auth/LoginPage";
import { RegisterPage } from "./pages/auth/RegisterPage";
import { SetPasswordPage } from "./pages/auth/SetPasswordPage";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { SystemStatusPage } from "./pages/SystemStatusPage";
import { CallDetailPage } from "./pages/calls/CallDetailPage";
import { CallsPage } from "./pages/calls/CallsPage";
import { BranchesPage } from "./pages/organization/BranchesPage";
import { OrganizationPage } from "./pages/organization/OrganizationPage";
import { ReportsPage } from "./pages/billing/ReportsPage";
import { SubscriptionPage } from "./pages/billing/SubscriptionPage";
import { AISettingsPage } from "./pages/platform/AISettingsPage";
import { JobsPage } from "./pages/platform/JobsPage";
import { OrganizationsPage } from "./pages/platform/OrganizationsPage";
import { ReviewsPage } from "./pages/qa/ReviewsPage";
import { ScorecardsPage } from "./pages/qa/ScorecardsPage";
import { NotificationsPage } from "./pages/notifications/NotificationsPage";
import { TeamDetailPage } from "./pages/teams/TeamDetailPage";
import { TeamsPage } from "./pages/teams/TeamsPage";
import { UsersPage } from "./pages/users/UsersPage";

// Feature pages (dashboard, calls, …) are added to this router phase by phase.
export const routes: RouteObject[] = [
  {
    element: (
      <AuthProvider>
        <Outlet />
      </AuthProvider>
    ),
    children: [
      {
        element: (
          <RedirectIfAuthenticated>
            <Outlet />
          </RedirectIfAuthenticated>
        ),
        children: [
          { path: "/login", element: <LoginPage /> },
          { path: "/register", element: <RegisterPage /> },
        ],
      },
      // Reachable whether or not someone is signed in (links arrive by email).
      { path: "/forgot-password", element: <ForgotPasswordPage /> },
      { path: "/reset-password", element: <SetPasswordPage mode="reset" /> },
      { path: "/accept-invite", element: <SetPasswordPage mode="invite" /> },
      {
        element: (
          <RequireAuth>
            <AppLayout />
          </RequireAuth>
        ),
        children: [
          { path: "/", element: <HomePage /> },
          {
            path: "/calls",
            element: (
              <RequirePermission permission="calls:read">
                <CallsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/calls/:callId",
            element: (
              <RequirePermission permission="calls:read">
                <CallDetailPage />
              </RequirePermission>
            ),
          },
          {
            path: "/qa/scorecards",
            element: (
              <RequirePermission permission="qa_templates:read">
                <ScorecardsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/qa/reviews",
            element: (
              <RequirePermission permission="evaluations:read">
                <ReviewsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/users",
            element: (
              <RequirePermission permission="users:read">
                <UsersPage />
              </RequirePermission>
            ),
          },
          {
            path: "/organization",
            element: (
              <RequirePermission permission="organization:update">
                <OrganizationPage />
              </RequirePermission>
            ),
          },
          {
            path: "/branches",
            element: (
              <RequirePermission permission="branches:read">
                <BranchesPage />
              </RequirePermission>
            ),
          },
          {
            path: "/teams",
            element: (
              <RequirePermission permission="teams:read">
                <TeamsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/teams/:teamId",
            element: (
              <RequirePermission permission="teams:read">
                <TeamDetailPage />
              </RequirePermission>
            ),
          },
          {
            path: "/platform/organizations",
            element: (
              <RequirePermission permission="platform:organizations.manage">
                <OrganizationsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/platform/ai",
            element: (
              <RequirePermission permission="platform:config.manage">
                <AISettingsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/notifications",
            element: (
              <RequirePermission permission="notifications:read">
                <NotificationsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/reports",
            element: (
              <RequirePermission permission="reports:export">
                <ReportsPage />
              </RequirePermission>
            ),
          },
          {
            path: "/subscription",
            element: (
              <RequirePermission permission="subscription:read">
                <SubscriptionPage />
              </RequirePermission>
            ),
          },
          {
            path: "/platform/jobs",
            element: (
              <RequirePermission permission="platform:jobs.manage">
                <JobsPage />
              </RequirePermission>
            ),
          },
          { path: "/account", element: <AccountPage /> },
          { path: "/status", element: <SystemStatusPage /> },
        ],
      },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];
