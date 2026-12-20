# CallMind AI — User Guide

CallMind AI turns recorded customer calls into **transcripts, summaries, quality scores and
team analytics**. Upload a call and the system checks the audio and transcribes it with
speakers labelled. It then finds the customer's issue, sentiment and outcome, scores the agent
against your QA scorecard, and shows the results to the right people.

This guide is for the people who use the app. To install or deploy it, see the
[README](../README.md) and the [deployment guide](deployment-guide.md).

---

## 1. Roles: who sees what

Each person signs in with their own e-mail and password and sees only their own company's
data. Within a company, the role decides what they see:

| Role | Who | Sees calls of | Can do |
|---|---|---|---|
| **Agent** | Call-center agent | Their own calls | Listen to their calls, read transcripts, insights and scores, see their own performance |
| **Supervisor** | Team lead / QA | The teams they lead | Everything an agent can, plus upload calls, review and correct AI scores, see the team dashboard, export reports |
| **Organization admin** | Company owner / manager | The whole company | Everything, plus employees, teams, branches, QA scorecards, company settings and subscription |
| **Platform admin** | The CallMind operator | All companies (support view) | Create companies, change plans, choose AI models, watch and retry processing jobs |

The left-hand menu shows only the screens your role can use.

---

## 2. Getting started

### 2.1 Sign in

1. Open the app address (for example `https://app.yourcompany.com`).
2. Enter your e-mail and password.
3. **Forgot your password?** Use **Forgot password** on the sign-in page. A reset link
   arrives by e-mail and stays valid for 30 minutes.

After 5 wrong passwords, sign-in pauses for a few minutes for safety.

### 2.2 Accept an invitation

New employees get an e-mail invitation from their admin. Click the link, choose a password
(at least 10 characters, not a common one) and you are signed in.

### 2.3 Register a new company

Open **/register**. Enter the company name and your own details. The company starts on a
trial plan, and you become its organization admin.

### 2.4 My account

**My account** lets you change your name and password, see where you are signed in, and
sign out other devices.

---

## 3. Setting up a company (organization admin)

Do these once, in this order.

| Step | Screen | What to do |
|---|---|---|
| 1 | **Organization settings** | Company name, logo, time zone, retention period (how long audio is kept), notification settings (low-score alerts, escalation alerts, low-score threshold) |
| 2 | **Branches** | Add your sites (e.g. *Hyderabad*, code `HYD`) |
| 3 | **Teams** | Create teams in each branch |
| 4 | **Employees** | **Invite** each person with their role, branch and team. You can edit, deactivate or reactivate them later. Deactivated users are signed out at once. |
| 5 | **QA scorecards** | Create the scorecard your QA team uses (section 6) |
| 6 | **Subscription** | Check your plan limits: seats, monthly call minutes and storage |

---

## 4. Uploading calls

**Who:** supervisors and organization admins.

1. Open **Calls** and click **Upload call**.
2. Choose the audio file. Accepted formats: **WAV, MP3, M4A, OGG, Opus, FLAC, WebM**. Calls
   can be up to 4 hours long. Large files upload in parts, so a weak connection can resume.
3. Fill in the call details:
   - the **agent**, which decides who can see the call;
   - **direction** (inbound or outbound);
   - optionally: when the call started, a **customer reference**, the language and tags.
4. Click **Upload**. You can keep working while the file uploads.

Uploading the same audio twice is detected and refused. An upload is also refused if the
company has reached its plan's storage or monthly-minutes limit; the message tells you which.

### 4.1 What happens next

The call moves through these stages on its own. The status updates on screen.

| Status | Meaning |
|---|---|
| Uploading | The file is going to secure storage |
| Checking audio | Confirming it is real, playable audio |
| Waiting for transcription | Queued for speech-to-text |
| Transcribing | Converting speech to text and telling the agent apart from the customer |
| Transcribed / Analyzing | AI reads the conversation |
| Analyzed / Scoring | AI scores the agent against the active QA scorecard |
| **Completed** | Everything is ready |
| Failed | Something went wrong. The reason is shown, and a supervisor or the platform admin can retry. |

A typical call is ready within a few minutes. On a call's page, supervisors can use
**Transcribe again**, **Analyse again** or **Score again**, for example after changing the
scorecard.

---

## 5. Reading a call

Open any call from **Calls**. You can search the list and filter it by status, direction and
team.

| Tab / panel | What it shows |
|---|---|
| **Player** | Play the recording. Playback is logged. Click a transcript line to jump to that moment. |
| **Transcript** | Each line with the speaker (Agent / Customer), time and confidence. Low-confidence lines are marked. |
| **Insights** | Summary, the customer's issue and intent, sentiment (start → end), outcome, action items, escalation risk, compliance flags, and talk-time and silence measurements |
| **Evaluation** | The QA score: total %, each scorecard item with its score and the **exact quote from the call** that supports it |

**Trust indicators:**

- The AI must quote the call to support every finding. If it cannot, the item is marked
  *Insufficient evidence* instead of guessing.
- Numbers such as talk time, silence and interruptions are measured from the audio, not
  estimated by AI.
- Results produced by test or demo models are clearly labelled **Test data**.

---

## 6. QA scorecards (organization admin)

A scorecard is the checklist calls are scored against, for example *Greeting*, *Verified the
customer*, *Showed empathy*, *Resolved the issue* and *Closing*.

1. Open **QA scorecards** and click **New scorecard**.
2. Add sections and items. For each item, set:
   - the question the AI answers;
   - the points;
   - whether it is **critical**: failing a critical item fails the whole call (e.g. "Did not
     verify identity");
   - whether *Not applicable* is allowed.
3. **Publish.** New calls are scored with it from then on.

Editing a published scorecard creates a **new version**. Calls already scored keep the
version they were scored with, so old scores never change behind your back. You can archive a
scorecard you no longer use.

---

## 7. Reviewing AI scores (supervisor)

**QA reviews** is the supervisor's work queue: calls whose AI score needs a human look.
Examples are low scores, critical failures and items with insufficient evidence.

1. Open a call from the queue and go to **Evaluation**.
2. For any item, **override** the score and write a reason, for example *"Agent did verify
   identity at 02:15"*.
3. Click **Finalize**. The call's final score becomes the reviewed one, and the agent sees it.

Every change is kept in an append-only history: who changed what, when and why. The AI's
original score is never lost. The dashboard compares AI and human scores, which shows how far
the AI can be trusted.

---

## 8. Dashboard and analytics

**Home** shows the dashboard for the calls your role can see:

- **Headline numbers:** calls, average QA score, resolution rate, escalations, average call
  length.
- **Trends** over the chosen date range.
- **Sentiment** and **outcome** breakdowns, and the most common customer issues.
- **Agent leaderboard** and **team comparison** (supervisors and admins).
- **Calls needing attention** (low scores, critical failures, escalation risk).

Use the date range and filters at the top. Agents see only their own numbers. Supervisors
see their teams; admins see the whole company. **Teams › a team** shows that team's
performance per agent.

---

## 9. Notifications

The bell at the top shows new alerts; **Notifications** lists them all. You can be told when:

- your call has finished processing, or failed;
- a call scored below the company's threshold, or failed a critical item;
- a call shows escalation risk;
- the company is near a plan limit, or the trial is ending.

Important alerts are also sent by e-mail. Admins choose which alerts the company uses in
**Organization settings**.

---

## 10. Reports and exports (supervisor, admin)

**Reports** offers CSV downloads (open them in Excel or Google Sheets) for any date range:

| Report | Contents |
|---|---|
| Calls | One row per call: agent, team, date, duration, status, sentiment, outcome, score |
| Agent / team breakdown | Calls, average score, resolution and escalation rates per agent or team |
| Quality | Score distribution, the most-failed scorecard items, critical failures |

Each export is logged. Exports are limited to 20 a minute per person.

---

## 11. Subscription and usage (organization admin)

**Subscription** shows:

- your **plan** and its status (trial, active, expired);
- **seats used** out of the allowed number;
- **call minutes** processed this month, and **storage** used;
- six months of usage history.

To change plans, contact your CallMind provider; the platform admin applies the change.
Billing is by invoice.

---

## 12. Platform administration (platform admin only)

| Screen | Use it to |
|---|---|
| **Organizations** | See every company with its plan and usage. Create a company, change its plan, extend a trial, suspend or reactivate it. A plan that is too small for a company's current seats or storage is refused. |
| **AI settings** | Choose the speech-to-text model and the analysis model (section 12.1) |
| **Processing jobs** | Watch failed jobs across all companies and **Retry** them |
| **System status** | Check that the database, queue and storage are healthy |

### 12.1 Choosing AI models

CallMind does not tie you to one AI vendor. Any OpenAI-compatible service works: OpenAI, the
Hugging Face router, or your own Whisper / vLLM / Ollama server.

1. The server operator adds the provider's key to the server settings as `AI_KEY_<NAME>`
   (for example `AI_KEY_OPENAI`). Keys are never typed into or shown in the browser.
2. In **AI settings**, click **Add model**, pick a preset, enter the model name (and its
   prices for cost tracking) and choose the key by its name.
3. Click **Test connection**, then **Select** it for transcription or analysis.

For analysis, pick a model with a large context window (64,000 tokens or more), because a
one-hour call is about 50,000 tokens. Until real models are selected, calls wait at *Waiting
for transcription*. In demo setups, test models produce clearly labelled sample results.

---

## 13. Privacy and security

- **Companies are walled off from each other** in the database itself, not only in the
  screens.
- **Recordings** are stored privately. They play only through short-lived links, after a
  permission check, and every playback is logged.
- **Audio retention:** recordings are deleted automatically after the period set in
  Organization settings. Transcripts and scores follow their own retention rules.
- Sign-ins, role changes, exports, overrides and deletions are recorded in an **audit log**.
- Make sure callers are told the call is recorded and analysed, as your local law requires.

---

## 14. Quick help

| Problem | What to do |
|---|---|
| Call stuck at *Waiting for transcription* | No speech-to-text model is selected yet. Ask the platform admin. |
| Call shows *Failed* | Open it to see the reason, then use **Transcribe again**. If it fails again, ask the platform admin to check **Processing jobs**. |
| Upload refused: limit reached | The plan's storage or minutes are used up. Delete old calls or ask for a bigger plan. |
| Can't see a call | Agents see only their own calls, and supervisors only their teams' calls. Check the call's agent. |
| No invitation e-mail | Check spam. The admin can re-send it from **Employees**. |
| Too many requests (429) | You did the same thing very often in a short time. Wait a minute. |
