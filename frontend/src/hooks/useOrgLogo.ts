import { useQuery } from "@tanstack/react-query";

import { useAuth } from "../auth/AuthContext";
import { organizationApi } from "../services/organization";

/** The organization's logo as a short-lived signed URL (refreshed before it expires). */
export function useOrgLogo() {
  const { user, can } = useAuth();
  const logo = useQuery({
    queryKey: ["organization", "logo"],
    queryFn: organizationApi.logoUrl,
    enabled: !!user?.organization && can("organization:read"),
    staleTime: 30 * 60 * 1000,
    refetchInterval: 45 * 60 * 1000, // signed URLs live for an hour
  });
  return logo.data?.url ?? null;
}
