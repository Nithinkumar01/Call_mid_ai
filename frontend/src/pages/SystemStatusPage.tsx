import { useReadiness } from "../hooks/useReadiness";
import { ApiError } from "../services/api";

const LABELS: Record<string, string> = {
  database: "Database (PostgreSQL)",
  redis: "Queue & cache (Redis)",
  storage: "Recording storage (S3)",
};

export function SystemStatusPage() {
  const { data, error, isPending, isFetching, refetch } = useReadiness();

  return (
    <main className="mx-auto max-w-2xl px-4 py-12">
      <header className="mb-8">
        <p className="text-sm font-semibold tracking-wide text-indigo-600 uppercase">CallMind AI</p>
        <h1 className="mt-1 text-2xl font-semibold">System status</h1>
        <p className="mt-2 text-sm text-slate-600">
          Live readiness of the platform services. Refreshes every 15 seconds.
        </p>
      </header>

      <section aria-labelledby="services-heading" className="rounded-xl border border-slate-200 bg-white shadow-sm">
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
          <h2 id="services-heading" className="font-medium">
            Services
          </h2>
          <button
            type="button"
            onClick={() => void refetch()}
            disabled={isFetching}
            className="rounded-md border border-slate-300 px-3 py-1.5 text-sm font-medium hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-indigo-600 disabled:opacity-50"
          >
            {isFetching ? "Checking…" : "Check now"}
          </button>
        </div>

        {isPending && (
          <p role="status" className="px-5 py-6 text-sm text-slate-500">
            Checking services…
          </p>
        )}

        {error && (
          <div role="alert" className="px-5 py-6 text-sm text-red-700">
            <p className="font-medium">Could not load status.</p>
            <p className="mt-1">{error.message}</p>
            {error instanceof ApiError && error.requestId && (
              <p className="mt-1 text-xs text-red-600">Reference: {error.requestId}</p>
            )}
          </div>
        )}

        {data && (
          <>
            <p
              role="status"
              className={`px-5 pt-4 text-sm font-medium ${data.status === "ok" ? "text-emerald-700" : "text-amber-700"}`}
            >
              {data.status === "ok" ? "All systems operational" : "Some services are unavailable"}
              <span className="ml-2 font-normal text-slate-500">v{data.version}</span>
            </p>
            <ul className="divide-y divide-slate-100 px-5 py-2">
              {Object.entries(data.checks).map(([name, check]) => (
                <li key={name} className="flex items-center justify-between py-3 text-sm">
                  <span>{LABELS[name] ?? name}</span>
                  <span className="flex items-center gap-2">
                    <span className="text-xs text-slate-500">{check.latency_ms.toFixed(0)} ms</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                        check.status === "ok" ? "bg-emerald-50 text-emerald-700" : "bg-red-50 text-red-700"
                      }`}
                    >
                      {check.status === "ok" ? "Operational" : "Unavailable"}
                    </span>
                  </span>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
    </main>
  );
}
