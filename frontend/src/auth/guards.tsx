import type { ReactNode } from "react";
import { Navigate, useLocation, useSearchParams } from "react-router";

import { useAuth } from "./AuthContext";
import { safeNext } from "./redirect";

function FullPageStatus({ text }: { text: string }) {
  return (
    <p role="status" className="p-12 text-center text-sm text-slate-500">
      {text}
    </p>
  );
}

/** Signed-in pages. Remembers where the user was going and returns there after sign-in. */
export function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullPageStatus text="Loading…" />;
  if (status === "anonymous") {
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }
  return <>{children}</>;
}

/** Sign-in / register pages: a signed-in user goes on to the app (or to `?next=`). */
export function RedirectIfAuthenticated({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const [params] = useSearchParams();
  if (status === "loading") return <FullPageStatus text="Loading…" />;
  if (status === "authenticated") return <Navigate to={safeNext(params.get("next"))} replace />;
  return <>{children}</>;
}

/** A page that needs a permission the user lacks. */
export function RequirePermission({
  permission,
  children,
}: {
  permission: string;
  children: ReactNode;
}) {
  const { can } = useAuth();
  if (!can(permission)) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-8 text-center">
        <h1 className="text-lg font-semibold">You don't have access to this page</h1>
        <p className="mt-2 text-sm text-slate-600">
          Ask your organization admin if you need it.
        </p>
      </div>
    );
  }
  return <>{children}</>;
}
