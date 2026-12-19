import { useQuery } from "@tanstack/react-query";

import { useAuth } from "../auth/AuthContext";
import { branchesApi, teamsApi } from "../services/organization";

/** Active teams and branches for pickers (only fetched when the user may read them). */
export function useOrgOptions() {
  const { can } = useAuth();
  const teams = useQuery({
    queryKey: ["teams", "options"],
    queryFn: () => teamsApi.list({ status: "active", page_size: 100 }),
    enabled: can("teams:read"),
  });
  const branches = useQuery({
    queryKey: ["branches", "options"],
    queryFn: () => branchesApi.list({ page_size: 100 }),
    enabled: can("branches:read"),
  });
  return { teams: teams.data?.items ?? [], branches: branches.data?.items ?? [] };
}
