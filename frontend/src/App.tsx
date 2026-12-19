import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createBrowserRouter, RouterProvider } from "react-router";

import { SystemStatusPage } from "./pages/SystemStatusPage";

// Feature pages (login, dashboard, calls, …) are added to this router phase by phase.
const router = createBrowserRouter([
  { path: "/", element: <SystemStatusPage /> },
  { path: "/status", element: <SystemStatusPage /> },
]);

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false, retry: 1 } },
});

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
