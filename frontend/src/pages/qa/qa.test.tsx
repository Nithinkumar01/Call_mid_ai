import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";

import { setAccessToken } from "../../auth/session";
import { AGENT_ME, apiError, makeMe, mockApi, renderApp, signedIn } from "../../test/api";
import { jsonResponse } from "../../test/utils";
import type { CallDetail } from "../../types/calls";
import type { Evaluation, Template } from "../../types/qa";

afterEach(() => setAccessToken(null));

const QA_PERMISSIONS = ["qa_templates:read", "qa_templates:manage", "evaluations:read", "evaluations:review"];
const ADMIN = makeMe({ permissions: [...makeMe().permissions, ...QA_PERMISSIONS] });

const TEMPLATE: Template = {
  id: "t-1",
  name: "Support calls",
  description: "",
  status: "active",
  is_default: true,
  current_version: 2,
  version_id: "v-2",
  criteria: [
    {
      key: "greeting",
      title: "Greets the customer",
      description: "",
      guidance: "",
      kind: "yes_no",
      max_points: 5,
      allow_na: false,
      critical: false,
      compliance: false,
    },
  ],
  critical_fail_mode: "zero",
  cap_percent: null,
  max_score: 5,
  created_at: "2026-12-20T05:00:00Z",
  updated_at: "2026-12-20T05:00:00Z",
  versions: [],
  evaluations: 3,
};

function call(overrides: Partial<CallDetail> = {}): CallDetail {
  return {
    id: "c-1",
    status: "completed",
    direction: "inbound",
    started_at: "2026-12-18T04:00:00Z",
    duration_seconds: "185.000",
    language: "en",
    tags: [],
    customer_ref: null,
    external_id: null,
    agent: { id: "u-1", full_name: "Ravi Kumar" },
    team: null,
    failure_code: null,
    failure_message: null,
    created_at: "2026-12-18T05:00:00Z",
    branch_id: null,
    uploaded_by: { id: "u-admin", full_name: "Asha Admin" },
    failure_details: null,
    consent_confirmed_by: { id: "u-admin", full_name: "Asha Admin" },
    consent_confirmed_at: "2026-12-18T05:00:00Z",
    consent_statement_version: "2026-12-v1",
    recording: null,
    processing: [],
    can_play: false,
    has_transcript: false,
    has_insights: false,
    can_reanalyze: false,
    can_reprocess: false,
    has_evaluation: true,
    can_reevaluate: false,
    ...overrides,
  };
}

function evaluation(overrides: Partial<Evaluation> = {}): Evaluation {
  return {
    id: "e-1",
    call_id: "c-1",
    template_id: "t-1",
    template_name: "Support calls",
    template_version: 2,
    status: "ai_completed",
    needs_review: true,
    ai_points: "6.00",
    ai_max_points: "15.00",
    ai_percent: "40.00",
    ai_critical_failed: false,
    final_points: "6.00",
    final_max_points: "15.00",
    final_percent: "40.00",
    final_critical_failed: false,
    critical_fail_mode: "cap",
    cap_percent: 50,
    reviewed_by: null,
    finalized_at: null,
    is_test_data: false,
    model: "local-model",
    prompt_version: "2026-12-qa-v1",
    evidence_dropped: 1,
    created_at: "2026-12-20T05:00:00Z",
    scores: [
      {
        criterion_key: "solved",
        title: "Resolves the issue",
        kind: "scored",
        max_points: 10,
        allow_na: false,
        critical: false,
        compliance: false,
        ai_result: "partially_met",
        ai_points: "6.00",
        ai_explanation: "Corrected the bill but didn't confirm.",
        evidence: [{ segment: 2, quote: "I have corrected the bill", speaker: "agent", start_ms: 9000 }],
        final_result: "partially_met",
        final_points: "6.00",
        overridden: false,
      },
      {
        criterion_key: "disclosure",
        title: "Reads the recording disclosure",
        kind: "yes_no",
        max_points: 5,
        allow_na: false,
        critical: true,
        compliance: true,
        ai_result: "insufficient_evidence",
        ai_points: null,
        ai_explanation: "No quote found.",
        evidence: [],
        final_result: "insufficient_evidence",
        final_points: null,
        overridden: false,
      },
    ],
    history: [],
    can_review: true,
    can_reopen: false,
    estimated_cost_usd: "0.002",
    ...overrides,
  };
}

describe("QA scorecards", () => {
  it("lists scorecards and creates one", async () => {
    const calls = mockApi({
      ...signedIn(ADMIN),
      "GET /api/v1/qa/templates": () => jsonResponse([TEMPLATE]),
      "POST /api/v1/qa/templates": () => jsonResponse({ ...TEMPLATE, id: "t-2", name: "Sales" }, 201),
    });
    renderApp("/qa/scorecards");
    expect(await screen.findByRole("heading", { name: /Support calls/ })).toBeInTheDocument();
    expect(screen.getByText("Default")).toBeInTheDocument();
    expect(screen.getByText(/version 2 · used by 3 evaluations/)).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "New scorecard" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Sales");
    await user.type(within(dialog).getByLabelText("Title"), "Offers the upgrade");
    await user.selectOptions(within(dialog).getByLabelText("When a critical criterion is not met"), "cap");
    await user.click(within(dialog).getByRole("button", { name: "Create scorecard" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/api/v1/qa/templates")).toBe(true));
    const body = calls.find((c) => c.method === "POST" && c.path === "/api/v1/qa/templates")!.body;
    expect(body).toMatchObject({
      name: "Sales",
      critical_fail_mode: "cap",
      cap_percent: 50,
      criteria: [{ key: "offers_the_upgrade", title: "Offers the upgrade", kind: "scored", max_points: 10 }],
    });
  });

  it("is hidden from agents", async () => {
    mockApi({ ...signedIn(AGENT_ME) });
    renderApp("/qa/scorecards");
    expect(await screen.findByText(/don.t have (access|permission)/i)).toBeInTheDocument();
  });
});

describe("QA evaluation on the call page", () => {
  it("shows the AI draft and records a reviewer's correction", async () => {
    const calls = mockApi({
      ...signedIn(ADMIN),
      "GET /api/v1/calls/c-1": () => jsonResponse(call()),
      "GET /api/v1/calls/c-1/evaluation": () => jsonResponse(evaluation()),
      "POST /api/v1/evaluations/e-1/scores/disclosure/override": () =>
        jsonResponse(
          evaluation({
            status: "in_review",
            needs_review: false,
            final_percent: "40.00",
            final_critical_failed: true,
            scores: [
              evaluation().scores[0]!,
              { ...evaluation().scores[1]!, final_result: "not_met", final_points: "0", overridden: true },
            ],
            history: [
              {
                action: "override",
                criterion_key: "disclosure",
                before: { result: "insufficient_evidence", points: null },
                after: { result: "not_met", points: "0" },
                reason: "Never read",
                actor: "Asha Admin",
                created_at: "2026-12-20T06:00:00Z",
              },
            ],
          }),
        ),
    });
    renderApp("/calls/c-1");
    const panel = await screen.findByRole("region", { name: "QA evaluation" });
    expect(await within(panel).findByText("40%")).toBeInTheDocument();
    expect(within(panel).getByText("AI draft — not reviewed")).toBeInTheDocument();
    expect(within(panel).getByText("AI-generated assessment")).toBeInTheDocument();
    expect(within(panel).getByText("Adherence indicator")).toBeInTheDocument();
    expect(within(panel).getByText(/1 criterion had no supporting evidence/)).toBeInTheDocument();
    expect(within(panel).getByRole("button", { name: "Finalize" })).toBeDisabled();
    expect(within(panel).getByText(/estimated cost \$0.002/)).toBeInTheDocument();

    const user = userEvent.setup();
    const row = within(panel).getByText("Reads the recording disclosure").closest("li")!;
    await user.click(within(row as HTMLElement).getByRole("button", { name: "Correct" }));
    const dialog = await screen.findByRole("dialog");
    // A yes/no criterion offers no "partly met"; N/A isn't allowed here.
    const options = within(within(dialog).getByLabelText("Result")).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual(["Met", "Not met"]);
    await user.selectOptions(within(dialog).getByLabelText("Result"), "not_met");
    await user.type(within(dialog).getByLabelText("Reason"), "Never read");
    await user.click(within(dialog).getByRole("button", { name: "Save correction" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/override"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/override"))!.body).toEqual({
      result: "not_met",
      points: null,
      reason: "Never read",
    });
    expect(await within(panel).findByText("In review")).toBeInTheDocument();
    expect(within(panel).getByText(/A critical criterion was not met: the score is capped at 50%/)).toBeInTheDocument();
    expect(within(panel).getByText(/changed “Reads the recording disclosure” from Insufficient evidence to Not met/)).toBeInTheDocument();
    expect(within(panel).getByText(/Corrected by a reviewer. AI said Insufficient evidence/)).toBeInTheDocument();
  });

  it("tells an agent the evaluation appears once finalized", async () => {
    mockApi({
      ...signedIn(AGENT_ME),
      "GET /api/v1/calls/c-1": () => jsonResponse(call()),
      "GET /api/v1/calls/c-1/evaluation": () => apiError(404, "no_evaluation", "This call hasn't been scored yet."),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByText(/visible here once a reviewer finalizes it/)).toBeInTheDocument();
  });

  it("explains a failed scoring and offers to score again", async () => {
    const calls = mockApi({
      ...signedIn(ADMIN),
      "GET /api/v1/calls/c-1": () =>
        jsonResponse(
          call({
            status: "analyzed",
            has_evaluation: false,
            can_reevaluate: true,
            failure_code: "evaluation_invalid_output",
            failure_message: "The model's scorecard answer couldn't be used.",
          }),
        ),
      "POST /api/v1/calls/c-1/evaluation/retry": () => jsonResponse(call({ status: "evaluating", has_evaluation: false })),
    });
    renderApp("/calls/c-1");
    expect(await screen.findByText(/QA scoring didn.t complete: The model's scorecard answer/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Score now" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/evaluation/retry"))).toBe(true));
    expect(await screen.findAllByText(/Scoring the call against your QA scorecard/)).not.toHaveLength(0);
  });
});

describe("QA reviews", () => {
  it("lists what needs review first", async () => {
    const calls = mockApi({
      ...signedIn(ADMIN),
      "GET /api/v1/evaluations": () =>
        jsonResponse({
          items: [
            {
              id: "e-1",
              call_id: "c-1",
              agent_name: "Ravi Kumar",
              template_name: "Support calls",
              status: "ai_completed",
              needs_review: true,
              final_percent: "73.33",
              final_critical_failed: false,
              is_test_data: true,
              created_at: "2026-12-20T05:00:00Z",
            },
          ],
          total: 1,
          page: 1,
          page_size: 25,
        }),
    });
    renderApp("/qa/reviews");
    expect(await screen.findByRole("link", { name: "Ravi Kumar" })).toHaveAttribute("href", "/calls/c-1");
    expect(screen.getByText("73.3%")).toBeInTheDocument();
    expect(screen.getByText("Test data")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/api/v1/evaluations")!.search.get("needs_review")).toBe("true");
  });
});
