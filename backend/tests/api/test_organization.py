"""Organization profile and settings (ORG-01, ORG-02) and branches (ORG-03)."""

from __future__ import annotations

from typing import Any

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.models import AuditLog
from tests.api.conftest import API, Mailpit, invite_member, register, set_plan

Sessions = async_sessionmaker[AsyncSession]


async def test_profile_and_defaults_respect_the_plan(
    client: AsyncClient, settings: Settings
) -> None:
    admin = await register(client, settings, org="Acme BPO")
    org = (await client.get(f"{API}/organization", headers=admin.headers)).json()
    assert org["name"] == "Acme BPO"
    assert org["status"] == "trial"
    assert org["max_retention_days"] == 30  # trial plan
    # New organizations never start above the plan's retention limit.
    assert (org["retention_days_audio"], org["retention_days_transcript"]) == (30, 30)
    assert org["settings"] == {
        "allowed_languages": ["en", "hi", "te"],
        "agents_can_upload": False,
        "stereo_agent_channel": "left",
        "intent_taxonomy": [
            "billing",
            "technical_support",
            "account_change",
            "cancellation",
            "complaint",
            "sales_inquiry",
            "order_status",
            "general_inquiry",
        ],
        "tracked_phrases": [],
        "notifications": {
            "evaluation_ready": True,
            "processing_failed": True,
            "weekly_summary": False,
            "low_score": True,
            "escalation": True,
        },
        "low_score_threshold": 60,
    }


async def test_admin_updates_profile_and_settings_merge(
    client: AsyncClient, settings: Settings, owner_sessions: Sessions
) -> None:
    admin = await register(client, settings)
    r = await client.patch(
        f"{API}/organization",
        headers=admin.headers,
        json={
            "name": "Acme Contact Centre",
            "timezone": "Asia/Dubai",
            "retention_days_audio": 14,
            "settings": {"agents_can_upload": True, "notifications": {"weekly_summary": True}},
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["name"], body["timezone"], body["retention_days_audio"]) == (
        "Acme Contact Centre",
        "Asia/Dubai",
        14,
    )
    # Partial settings merge: untouched keys keep their values.
    assert body["settings"]["agents_can_upload"] is True
    assert body["settings"]["notifications"] == {
        "evaluation_ready": True,
        "processing_failed": True,
        "weekly_summary": True,
        "low_score": True,
        "escalation": True,
    }
    assert body["slug"].startswith("acme-bpo")  # renaming keeps the slug stable

    async with owner_sessions() as s:
        log = await s.scalar(select(AuditLog).where(AuditLog.action == "organization.updated"))
    assert log is not None
    assert log.details["fields"] == ["name", "retention_days_audio", "settings", "timezone"]


async def test_settings_validation(client: AsyncClient, settings: Settings) -> None:
    admin = await register(client, settings)

    async def patch(body: dict[str, Any]) -> Any:
        return await client.patch(f"{API}/organization", headers=admin.headers, json=body)

    r = await patch({"retention_days_audio": 31})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "retention_exceeds_plan"
    assert r.json()["error"]["details"] == {"max_retention_days": 30}

    r = await patch({"default_language": "ta"})
    assert r.json()["error"]["code"] == "default_language_not_allowed"
    r = await patch({"default_language": "ta", "settings": {"allowed_languages": ["ta", "en"]}})
    assert r.status_code == 200
    assert r.json()["default_language"] == "ta"
    # Removing the default language from the allowed list is refused.
    r = await patch({"settings": {"allowed_languages": ["en"]}})
    assert r.json()["error"]["code"] == "default_language_not_allowed"

    for bad in (
        {"timezone": "Mars/Olympus"},
        {"settings": {"allowed_languages": ["xx"]}},
        {"settings": {"allowed_languages": []}},
        {"settings": {"unknown": 1}},
        {"country": "india"},
        {"name": None},
        {"slug": "new-slug"},  # not editable
        {"status": "active"},  # not editable by tenants
    ):
        assert (await patch(bad)).status_code == 422, bad

    await set_plan(settings, admin.organization_id, "growth")  # max 365
    assert (await patch({"retention_days_transcript": 365})).status_code == 200


async def test_only_admins_edit_the_organization(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    _, agent = await invite_member(client, settings, mailpit, admin, "a@acme.example.com")
    assert (await client.get(f"{API}/organization", headers=agent.headers)).status_code == 200
    r = await client.patch(f"{API}/organization", headers=agent.headers, json={"name": "Mine"})
    assert r.status_code == 403


async def test_registration_rejects_unknown_timezone(client: AsyncClient) -> None:
    r = await client.post(
        f"{API}/auth/register",
        json={
            "organization_name": "Tz Co",
            "full_name": "T",
            "email": "tz@tz.example.com",
            "password": "Correct-Horse-Battery-42",
            "accept_terms": True,
            "timezone": "Not/AZone",
        },
    )
    assert r.status_code == 422


# --- Branches ----------------------------------------------------------------------------------


async def test_branch_crud_search_and_codes(client: AsyncClient, settings: Settings) -> None:
    admin = await register(client, settings)
    h = admin.headers
    r = await client.post(
        f"{API}/branches",
        headers=h,
        json={"name": "Hyderabad", "code": "HYD", "city": "Hyderabad", "timezone": "Asia/Kolkata"},
    )
    assert r.status_code == 201, r.text
    hyd = r.json()
    assert (hyd["employee_count"], hyd["team_count"]) == (0, 0)
    await client.post(f"{API}/branches", headers=h, json={"name": "Bengaluru", "code": "BLR"})

    dup = await client.post(f"{API}/branches", headers=h, json={"name": "Other", "code": "HYD"})
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "branch_code_taken"
    bad = await client.post(f"{API}/branches", headers=h, json={"name": "X", "code": "has space"})
    assert bad.status_code == 422

    listing = (await client.get(f"{API}/branches", headers=h)).json()
    assert [b["code"] for b in listing["items"]] == ["BLR", "HYD"]  # by name
    search = (await client.get(f"{API}/branches", headers=h, params={"q": "hyder"})).json()
    assert [b["code"] for b in search["items"]] == ["HYD"]

    r = await client.patch(
        f"{API}/branches/{hyd['id']}", headers=h, json={"phone": "+91 40 1234 5678"}
    )
    assert r.json()["phone"] == "+91 40 1234 5678"

    assert (await client.delete(f"{API}/branches/{hyd['id']}", headers=h)).status_code == 204
    assert (await client.get(f"{API}/branches/{hyd['id']}", headers=h)).status_code == 404
    # A deleted branch's code can be reused.
    again = await client.post(f"{API}/branches", headers=h, json={"name": "Hyd 2", "code": "HYD"})
    assert again.status_code == 201


async def test_branch_in_use_cannot_be_deleted(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    h = admin.headers
    branch = (
        await client.post(f"{API}/branches", headers=h, json={"name": "H", "code": "H"})
    ).json()
    user_id, _ = await invite_member(
        client, settings, mailpit, admin, "b@acme.example.com", branch_id=branch["id"]
    )
    team = (
        await client.post(f"{API}/teams", headers=h, json={"name": "T", "branch_id": branch["id"]})
    ).json()
    counts = (await client.get(f"{API}/branches/{branch['id']}", headers=h)).json()
    assert (counts["employee_count"], counts["team_count"]) == (1, 1)

    r = await client.delete(f"{API}/branches/{branch['id']}", headers=h)
    assert r.status_code == 409
    assert r.json()["error"] == {
        **r.json()["error"],
        "code": "branch_in_use",
        "details": {"employees": 1, "teams": 1},
    }
    await client.patch(f"{API}/users/{user_id}", headers=h, json={"branch_id": None})
    await client.post(f"{API}/teams/{team['id']}/archive", headers=h)
    assert (await client.delete(f"{API}/branches/{branch['id']}", headers=h)).status_code == 204


async def test_branch_permissions(
    client: AsyncClient, settings: Settings, mailpit: Mailpit
) -> None:
    admin = await register(client, settings)
    _, sup = await invite_member(
        client, settings, mailpit, admin, "s@acme.example.com", "supervisor"
    )
    _, agent = await invite_member(client, settings, mailpit, admin, "a@acme.example.com")
    assert (await client.get(f"{API}/branches", headers=sup.headers)).status_code == 200
    r = await client.post(f"{API}/branches", headers=sup.headers, json={"name": "X", "code": "X"})
    assert r.status_code == 403
    assert (await client.get(f"{API}/branches", headers=agent.headers)).status_code == 403


async def test_analysis_settings_are_saved_and_validated(
    client: AsyncClient, settings: Settings
) -> None:
    admin = await register(client, settings)
    r = await client.patch(
        f"{API}/organization",
        headers=admin.headers,
        json={
            "settings": {
                "intent_taxonomy": ["Billing", "network issue"],
                "tracked_phrases": ["cancel my account", "  thank you   for calling "],
            }
        },
    )
    assert r.status_code == 200, r.text
    saved = r.json()["settings"]
    assert saved["intent_taxonomy"] == ["billing", "network_issue"]
    assert saved["tracked_phrases"] == ["cancel my account", "thank you for calling"]
    assert saved["allowed_languages"] == ["en", "hi", "te"]  # other settings untouched (merge)
    for bad in (
        {"intent_taxonomy": ["other"]},
        {"intent_taxonomy": []},
        {"tracked_phrases": ["x"]},
    ):
        r = await client.patch(f"{API}/organization", headers=admin.headers, json={"settings": bad})
        assert r.status_code == 422, bad
