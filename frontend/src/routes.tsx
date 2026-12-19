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
            path: "/users",
            element: (
              <RequirePermission permission="users:read">
                <UsersPage />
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
