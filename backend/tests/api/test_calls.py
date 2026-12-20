"""Recording upload, validation, playback and deletion (REC-01 to REC-08, REC-10).

Everything runs against the real services: files are PUT to the real S3-compatible storage with
the signed URLs the API returns, and validation runs real ffprobe on them (inline dispatch runs
the worker code in-process after the response).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.config import Settings
from app.integrations.storage.s3 import S3ObjectStorage
from tests.api.conftest import (
    API,
    Account,
    Mailpit,
    invite_member,
    put_file,
    register,
    set_plan,
    upload_body,
    upload_call,
)
from tests.media import encoded, wav_bytes


@pytest.fixture(autouse=True)
def _bucket(storage: S3ObjectStorage) -> None:
    """Every test here needs the test bucket (created once per session)."""


@pytest.fixture
async def org(client: AsyncClient, settings: Settings, mailpit: Mailpit) -> dict[str, Any]:
    """Admin; team Alpha (supervisor sup1, agents ravi and priya); team Beta (sup2, agent zed)."""
    admin = await register(client, settings)
    await set_plan(settings, admin.organization_id, "growth")
    people: dict[str, tuple[str, Account]] = {}
    for name, role in (("sup1", "supervisor"), ("sup2", "supervisor")):
        people[name] = await invite_member(
            client, settings, mailpit, admin, f"{name}@acme.example.com", role
        )
    for name in ("ravi", "priya", "zed"):
        people[name] = await invite_member(
            client, settings, mailpit, admin, f"{name}@acme.example.com"
        )
    teams = {}
    for team_name, members in (
        ("Alpha", (("sup1", "supervisor"), ("ravi", "agent"), ("priya", "agent"))),
        ("Beta", (("sup2", "supervisor"), ("zed", "agent"))),
    ):
        r = await client.post(f"{API}/teams", headers=admin.headers, json={"name": team_name})
        teams[team_name] = r.json()["id"]
        for person, role in members:
            r = await client.post(
                f"{API}/teams/{teams[team_name]}/members",
                headers=admin.headers,
                json={"user_id": people[person][0], "role": role},
            )
            assert r.status_code == 200, r.text
    return {"admin": admin, "teams": teams, **people}


def uid(org: dict[str, Any], name: str) -> str:
    return str(org[name][0])


def acct(org: dict[str, Any], name: str) -> Account:
    account: Account = org[name][1]
    return account


async def keys(owner_engine: AsyncEngine, call_id: str) -> tuple[str, str]:
    async with owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text("SELECT storage_key, upload_key FROM recordings WHERE call_id = :id"),
                {"id": call_id},
            )
        ).one()
    return row.storage_key, row.upload_key


async def audit_actions(owner_engine: AsyncEngine, call_id: str) -> list[str]:
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT action FROM audit_logs WHERE resource_id = :id "
                "OR metadata->>'call_id' = :id ORDER BY created_at"
            ),
            {"id": call_id},
        )
    return [r.action for r in rows]


# --- the happy path ------------------------------------------------------------------------


async def test_upload_validates_and_plays_back(
    client: AsyncClient, org: dict[str, Any], storage: S3ObjectStorage, owner_engine: AsyncEngine
) -> None:
    admin = org["admin"]
    data = wav_bytes(3.0)
    r = await upload_call(
        client,
        admin,
        uid(org, "ravi"),
        data,
        "Morning call.WAV",
        customer_ref="CRM-1042",
        language="te",
        tags=["Billing", "billing", "Escalation"],
        started_at="2026-12-18T09:30:00+05:30",
    )
    assert r.status_code == 200, r.text
    call_id = r.json()["id"]

    call = (await client.get(f"{API}/calls/{call_id}", headers=admin.headers)).json()
    assert call["status"] == "queued", call  # validated; waits for transcription (Phase 6)
    assert call["team"]["name"] == "Alpha"  # snapshot of the agent's team
    assert call["tags"] == ["billing", "escalation"]
    assert call["duration_seconds"] == "3.000"
    assert call["consent_confirmed_by"]["id"] == str(admin.user_id)
    rec = call["recording"]
    assert rec["status"] == "verified"
    assert (rec["container_format"], rec["codec"], rec["channels"], rec["sample_rate"]) == (
        "wav",
        "pcm_s16le",
        1,
        8000,
    )
    assert rec["size_bytes"] == len(data)
    assert call["can_play"] is True
    assert [p["status"] for p in call["processing"]] == ["succeeded"]

    # The audio moved from the browser-writable staging key to the final key.
    final, staging = await keys(owner_engine, call_id)
    assert await storage.head(staging) is None
    assert (await storage.head(final)).size == len(data)  # type: ignore[union-attr]

    r = await client.post(f"{API}/calls/{call_id}/recording/playback", headers=admin.headers)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    play = r.json()
    async with httpx.AsyncClient() as http:
        audio = await http.get(play["url"])
    assert audio.content == data
    assert audio.headers["content-type"] == "audio/wav"
    assert audio.headers["content-disposition"].startswith("inline")
    actions = await audit_actions(owner_engine, call_id)
    assert actions == [
        "call.upload_started",
        "call.uploaded",
        "call.validated",
        "recording.accessed",
    ]


@pytest.mark.parametrize("fmt", ["mp3", "ogg", "flac", "m4a", "webm"])
async def test_each_supported_format_is_accepted(
    client: AsyncClient, org: dict[str, Any], fmt: str
) -> None:
    data = encoded(fmt, 2.0, tone=300 + len(fmt))
    r = await upload_call(client, org["admin"], uid(org, "ravi"), data, f"call.{fmt}")
    assert r.status_code == 200, r.text
    call = (await client.get(f"{API}/calls/{r.json()['id']}", headers=org["admin"].headers)).json()
    assert call["status"] == "queued", call
    assert 1.5 < float(call["duration_seconds"]) < 2.5


async def test_multipart_upload_for_large_files(
    client: AsyncClient, app: Any, org: dict[str, Any], settings: Settings
) -> None:
    app.state.settings = settings.model_copy(
        update={"upload_multipart_threshold_mb": 5, "upload_part_size_mb": 5}
    )
    from app.api.deps import get_settings_dep

    app.dependency_overrides[get_settings_dep] = lambda: app.state.settings
    try:
        data = wav_bytes(400, rate=8000)  # ≈ 6.4 MB → two parts
        admin = org["admin"]
        r = await client.post(
            f"{API}/calls/uploads", headers=admin.headers, json=upload_body(uid(org, "ravi"), data)
        )
        ticket = r.json()
        assert ticket["method"] == "multipart"
        assert len(ticket["parts"]) == 2
        # Completing before every part has arrived is refused and changes nothing.
        first = {**ticket, "parts": ticket["parts"][:1]}
        await put_file(first, data)
        r = await client.post(
            f"{API}/calls/{ticket['call_id']}/upload/complete", headers=admin.headers
        )
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "upload_incomplete"
        await put_file(ticket, data)
        r = await client.post(
            f"{API}/calls/{ticket['call_id']}/upload/complete", headers=admin.headers
        )
        assert r.status_code == 200, r.text
        call = (await client.get(f"{API}/calls/{ticket['call_id']}", headers=admin.headers)).json()
        assert call["status"] == "queued"
        assert call["recording"]["size_bytes"] == len(data)
    finally:
        app.dependency_overrides.clear()


async def test_complete_is_idempotent(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    data = wav_bytes(1.0, tone=500)
    r = await client.post(
        f"{API}/calls/uploads", headers=admin.headers, json=upload_body(uid(org, "ravi"), data)
    )
    ticket = r.json()
    await put_file(ticket, data)
    url = f"{API}/calls/{ticket['call_id']}/upload/complete"
    first = await client.post(url, headers=admin.headers)
    second = await client.post(url, headers=admin.headers)
    assert first.status_code == second.status_code == 200
    call = (await client.get(f"{API}/calls/{ticket['call_id']}", headers=admin.headers)).json()
    assert len(call["processing"]) == 1  # one job, not two


# --- rejections ------------------------------------------------------------------------------


async def test_spoofed_file_is_rejected_and_deleted(
    client: AsyncClient, org: dict[str, Any], storage: S3ObjectStorage, owner_engine: AsyncEngine
) -> None:
    """A Windows executable renamed to .wav never reaches validation."""
    data = b"MZ\x90\x00" + b"\x00" * 2000
    r = await upload_call(client, org["admin"], uid(org, "ravi"), data, "invoice.wav")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "not_audio"
    call_id = r.request.url.path.split("/")[-3]
    call = (await client.get(f"{API}/calls/{call_id}", headers=org["admin"].headers)).json()
    assert (call["status"], call["failure_code"]) == ("failed", "not_audio")
    _, staging = await keys(owner_engine, call_id)
    assert await storage.head(staging) is None


async def test_audio_signature_with_garbage_fails_ffprobe(
    client: AsyncClient, org: dict[str, Any], storage: S3ObjectStorage, owner_engine: AsyncEngine
) -> None:
    """A WAV header in front of junk passes the signature check but not ffprobe."""
    data = b"RIFF\x24\x08\x00\x00WAVE" + bytes(range(256)) * 20
    r = await upload_call(client, org["admin"], uid(org, "ravi"), data)
    assert r.status_code == 200
    call_id = r.json()["id"]
    call = (await client.get(f"{API}/calls/{call_id}", headers=org["admin"].headers)).json()
    assert call["status"] == "failed"
    assert call["failure_code"] in ("invalid_audio", "invalid_duration", "no_audio")
    assert call["recording"]["status"] == "rejected"
    # ffprobe's error text is stored and shown: it must never contain the signed URL.
    assert "X-Amz" not in str(call["failure_details"])
    assert "http" not in str(call["failure_details"])
    final, staging = await keys(owner_engine, call_id)
    assert await storage.head(final) is None
    assert await storage.head(staging) is None
    r = await client.post(f"{API}/calls/{call_id}/recording/playback", headers=org["admin"].headers)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "recording_unavailable"


async def test_content_must_match_extension(client: AsyncClient, org: dict[str, Any]) -> None:
    """An Ogg file named .mp3 fails the signature check against its declared format."""
    r = await upload_call(client, org["admin"], uid(org, "ravi"), encoded("ogg"), "call.mp3")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "not_audio"


async def test_size_must_match_declaration(client: AsyncClient, org: dict[str, Any]) -> None:
    data = wav_bytes(1.0, tone=700)
    r = await upload_call(client, org["admin"], uid(org, "ravi"), data, size_bytes=len(data) + 100)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "size_mismatch"


async def test_duplicates_are_detected(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    data = wav_bytes(1.5, tone=880)
    first = (await upload_call(client, admin, uid(org, "ravi"), data)).json()
    r = await upload_call(client, admin, uid(org, "priya"), data, "copy.wav")
    call = (await client.get(f"{API}/calls/{r.json()['id']}", headers=admin.headers)).json()
    assert (call["status"], call["failure_code"]) == ("failed", "duplicate_recording")
    assert call["failure_details"]["existing_call_id"] == first["id"]
    # Deleting the original makes the same audio acceptable again.
    assert (
        await client.delete(f"{API}/calls/{first['id']}", headers=admin.headers)
    ).status_code == 204
    r = await upload_call(client, admin, uid(org, "ravi"), data, "again.wav")
    again = (await client.get(f"{API}/calls/{r.json()['id']}", headers=admin.headers)).json()
    assert again["status"] == "queued"


async def test_upload_request_validation(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    data = wav_bytes(1.0)
    cases: list[tuple[dict[str, Any], int, str]] = [
        (upload_body(uid(org, "ravi"), data, "setup.exe"), 422, "unsupported_format"),
        (
            upload_body(uid(org, "ravi"), data, content_type="video/mp4"),
            422,
            "content_type_mismatch",
        ),
        (
            upload_body(uid(org, "ravi"), data, consent_statement_version="old"),
            422,
            "consent_outdated",
        ),
        (upload_body(uid(org, "ravi"), data, language="ta"), 422, "language_not_allowed"),
        (upload_body(uid(org, "sup1"), data), 422, "not_an_agent"),
        (upload_body(str(admin.user_id), data), 422, "not_an_agent"),
        (upload_body(uid(org, "ravi"), data, size_bytes=600 * 1024 * 1024), 422, "file_too_large"),
    ]
    for body, status, code in cases:
        r = await client.post(f"{API}/calls/uploads", headers=admin.headers, json=body)
        assert (r.status_code, r.json()["error"]["code"]) == (status, code), body
    for bad in (
        {"consent_confirmed": False},
        {"customer_ref": "+91 98765 43210"},
        {"customer_ref": "asha@example.com"},
        {"tags": ["x" * 40]},
        {"started_at": "2099-01-01T00:00:00+00:00"},
        {"started_at": "2026-12-01T10:00:00"},  # no timezone
        {"direction": "sideways"},
    ):
        body = {**upload_body(uid(org, "ravi"), data), **bad}
        r = await client.post(f"{API}/calls/uploads", headers=admin.headers, json=body)
        assert r.status_code == 422, bad
    r = await client.post(
        f"{API}/calls/uploads",
        headers=admin.headers,
        json=upload_body(uid(org, "ravi"), data, external_id="TKT-1"),
    )
    assert r.status_code == 201
    r = await client.post(
        f"{API}/calls/uploads",
        headers=admin.headers,
        json=upload_body(uid(org, "ravi"), data, external_id="TKT-1"),
    )
    assert r.json()["error"]["code"] == "external_id_taken"


# --- plan limits -----------------------------------------------------------------------------


async def test_plan_minutes_and_storage_limits(
    client: AsyncClient, org: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    """Growth plan: 15000 minutes a month, 250 GB. Usage is arranged directly in the database."""
    admin = org["admin"]
    first = await upload_call(client, admin, uid(org, "ravi"), wav_bytes(2.0, tone=1000))
    first_id = first.json()["id"]

    async def arrange(sql: str) -> None:
        async with owner_engine.begin() as conn:
            await conn.execute(text(sql), {"id": first_id})

    # 14999.98 minutes used: a new upload may start, but its real duration (2 s) doesn't fit.
    await arrange("UPDATE recordings SET duration_seconds = 899999 WHERE call_id = :id")
    options = (await client.get(f"{API}/calls/upload-options", headers=admin.headers)).json()
    assert options["minutes_remaining"] == 0
    r = await upload_call(client, admin, uid(org, "ravi"), wav_bytes(2.0, tone=1100))
    call = (await client.get(f"{API}/calls/{r.json()['id']}", headers=admin.headers)).json()
    assert (call["status"], call["failure_code"]) == ("failed", "monthly_minutes_exceeded")

    # All minutes used: uploads are refused before any file is sent.
    await arrange("UPDATE recordings SET duration_seconds = 900000 WHERE call_id = :id")
    body = upload_body(uid(org, "ravi"), wav_bytes(1.0))
    r = await client.post(f"{API}/calls/uploads", headers=admin.headers, json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "monthly_minutes_exhausted")

    # Storage full.
    await arrange(
        "UPDATE recordings SET duration_seconds = 2, size_bytes = 250 * 1024::bigint ^ 3 "
        "WHERE call_id = :id"
    )
    r = await client.post(f"{API}/calls/uploads", headers=admin.headers, json=body)
    assert (r.status_code, r.json()["error"]["code"]) == (409, "storage_limit_reached")


async def test_uploads_started_together_cannot_overfill_storage(
    client: AsyncClient, org: dict[str, Any], owner_engine: AsyncEngine
) -> None:
    """Room for one more file only: of four upload starts at the same moment, one is accepted."""
    admin = org["admin"]
    first = await upload_call(client, admin, uid(org, "ravi"), wav_bytes(2.0, tone=1000))
    files = [wav_bytes(3.0, tone=600 + 50 * i) for i in range(4)]
    size = len(files[0])
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE recordings SET size_bytes = :s WHERE call_id = :id"),
            {"s": 250 * 1024**3 - int(size * 1.5), "id": first.json()["id"]},
        )
    results = await asyncio.gather(
        *(
            client.post(
                f"{API}/calls/uploads", headers=admin.headers, json=upload_body(uid(org, "ravi"), f)
            )
            for f in files
        )
    )
    codes = sorted(r.status_code for r in results)
    assert codes == [201, 409, 409, 409], [r.text for r in results]


# --- scope and permissions --------------------------------------------------------------------


async def test_supervisor_and_agent_scope(client: AsyncClient, org: dict[str, Any]) -> None:
    admin, sup1, sup2 = org["admin"], acct(org, "sup1"), acct(org, "sup2")
    ravi, zed = acct(org, "ravi"), acct(org, "zed")
    # A supervisor uploads for agents of their own teams only.
    r = await upload_call(client, sup1, uid(org, "ravi"), wav_bytes(1.0, tone=1200))
    alpha_call = r.json()["id"]
    r = await client.post(
        f"{API}/calls/uploads", headers=sup1.headers, json=upload_body(uid(org, "zed"), b"x" * 10)
    )
    assert r.json()["error"]["code"] == "invalid_agent"
    beta_call = (
        await upload_call(client, admin, uid(org, "zed"), wav_bytes(1.0, tone=1300))
    ).json()["id"]

    def ids(r: httpx.Response) -> set[str]:
        return {c["id"] for c in r.json()["items"]}

    assert ids(await client.get(f"{API}/calls", headers=admin.headers)) == {alpha_call, beta_call}
    assert ids(await client.get(f"{API}/calls", headers=sup1.headers)) == {alpha_call}
    assert ids(await client.get(f"{API}/calls", headers=sup2.headers)) == {beta_call}
    assert ids(await client.get(f"{API}/calls", headers=ravi.headers)) == {alpha_call}
    assert ids(await client.get(f"{API}/calls", headers=zed.headers)) == {beta_call}
    for account, call_id in ((sup2, alpha_call), (zed, alpha_call), (sup1, beta_call)):
        assert (
            await client.get(f"{API}/calls/{call_id}", headers=account.headers)
        ).status_code == 404
        r = await client.post(f"{API}/calls/{call_id}/recording/playback", headers=account.headers)
        assert r.status_code == 404
    # Agents may play their own calls; supervisors and agents can't delete.
    r = await client.post(f"{API}/calls/{alpha_call}/recording/playback", headers=ravi.headers)
    assert r.status_code == 200
    for account in (sup1, ravi):
        assert (
            await client.delete(f"{API}/calls/{alpha_call}", headers=account.headers)
        ).status_code == 403
    # Agents can't upload unless the organization allows it.
    r = await client.post(
        f"{API}/calls/uploads", headers=ravi.headers, json=upload_body(uid(org, "ravi"), b"x" * 10)
    )
    assert r.status_code == 403


async def test_agents_can_upload_their_own_calls_when_allowed(
    client: AsyncClient, org: dict[str, Any]
) -> None:
    admin, ravi = org["admin"], acct(org, "ravi")
    r = await client.patch(
        f"{API}/organization", headers=admin.headers, json={"settings": {"agents_can_upload": True}}
    )
    assert r.status_code == 200
    me = (await client.get(f"{API}/me", headers=ravi.headers)).json()
    assert "calls:upload" in me["permissions"]
    r = await upload_call(client, ravi, uid(org, "ravi"), wav_bytes(1.0, tone=1400))
    assert r.status_code == 200
    r = await client.post(
        f"{API}/calls/uploads", headers=ravi.headers, json=upload_body(uid(org, "priya"), b"x" * 9)
    )
    assert r.json()["error"]["code"] == "invalid_agent"


async def test_only_the_uploader_completes_or_cancels(
    client: AsyncClient, org: dict[str, Any], storage: S3ObjectStorage, owner_engine: AsyncEngine
) -> None:
    admin, sup1 = org["admin"], acct(org, "sup1")
    data = wav_bytes(1.0, tone=1500)
    ticket = (
        await client.post(
            f"{API}/calls/uploads", headers=sup1.headers, json=upload_body(uid(org, "ravi"), data)
        )
    ).json()
    await put_file(ticket, data)
    call_id = ticket["call_id"]
    for action in ("complete", "cancel"):
        r = await client.post(f"{API}/calls/{call_id}/upload/{action}", headers=admin.headers)
        assert r.status_code == 403
    r = await client.post(f"{API}/calls/{call_id}/upload/cancel", headers=sup1.headers)
    assert r.status_code == 204
    _, staging = await keys(owner_engine, call_id)
    assert await storage.head(staging) is None
    assert (await client.get(f"{API}/calls/{call_id}", headers=sup1.headers)).status_code == 404


async def test_delete_removes_audio_and_is_audited(
    client: AsyncClient, org: dict[str, Any], storage: S3ObjectStorage, owner_engine: AsyncEngine
) -> None:
    admin = org["admin"]
    call_id = (
        await upload_call(client, admin, uid(org, "ravi"), wav_bytes(1.0, tone=1600))
    ).json()["id"]
    final, _ = await keys(owner_engine, call_id)
    assert await storage.head(final) is not None
    assert (await client.delete(f"{API}/calls/{call_id}", headers=admin.headers)).status_code == 204
    assert await storage.head(final) is None
    assert (await client.get(f"{API}/calls/{call_id}", headers=admin.headers)).status_code == 404
    assert (await client.delete(f"{API}/calls/{call_id}", headers=admin.headers)).status_code == 404
    assert (await audit_actions(owner_engine, call_id))[-1] == "call.deleted"


async def test_list_filters_and_search(client: AsyncClient, org: dict[str, Any]) -> None:
    admin = org["admin"]
    a = (
        await upload_call(
            client, admin, uid(org, "ravi"), wav_bytes(1.0, tone=1700), customer_ref="CRM-77_x"
        )
    ).json()["id"]
    b = (
        await upload_call(
            client,
            admin,
            uid(org, "zed"),
            wav_bytes(1.0, tone=1800),
            direction="outbound",
            external_id="TKT-9",
        )
    ).json()["id"]

    async def find(**params: Any) -> list[str]:
        r = await client.get(f"{API}/calls", headers=admin.headers, params=params)
        assert r.status_code == 200, r.text
        return [c["id"] for c in r.json()["items"]]

    assert await find() == [b, a]  # newest first
    assert await find(direction="outbound") == [b]
    assert await find(team_id=org["teams"]["Alpha"]) == [a]
    assert await find(agent_id=uid(org, "zed")) == [b]
    assert await find(q="crm-77") == [a]
    assert await find(q="TKT") == [b]
    assert await find(q="Ravi") == [a]  # agent name
    assert await find(q="%") == []  # wildcards match literally
    assert await find(q="77_x") == [a]
    assert await find(status="failed") == []
    assert await find(date_from="2099-01-01T00:00:00Z") == []


# --- organization logo (ORG-01) ---------------------------------------------------------------

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def test_logo_upload_validation_and_signed_url(
    client: AsyncClient, org: dict[str, Any], settings: Settings
) -> None:
    admin, ravi = org["admin"], acct(org, "ravi")
    empty = (await client.get(f"{API}/organization/logo-url", headers=admin.headers)).json()
    assert empty["url"] is None
    put = {**admin.headers, "Content-Type": "image/png"}
    r = await client.put(f"{API}/organization/logo", headers=put, content=PNG)
    assert r.status_code == 200, r.text
    async with httpx.AsyncClient() as http:
        image = await http.get(r.json()["url"])
    assert image.content == PNG
    assert image.headers["content-type"] == "image/png"
    assert (await client.get(f"{API}/organization", headers=admin.headers)).json()["has_logo"]
    # Everyone in the organization can see it; only admins change it.
    assert (await client.get(f"{API}/organization/logo-url", headers=ravi.headers)).json()["url"]
    r = await client.put(
        f"{API}/organization/logo",
        headers={**ravi.headers, "Content-Type": "image/png"},
        content=PNG,
    )
    assert r.status_code == 403
    for content_type, body, code in (
        ("image/svg+xml", b"<svg onload=alert(1)>", "unsupported_image"),
        ("image/jpeg", PNG, "image_type_mismatch"),
        ("image/png", b"GIF89a" + b"\x00" * 20, "unsupported_image"),
    ):
        r = await client.put(
            f"{API}/organization/logo",
            headers={**admin.headers, "Content-Type": content_type},
            content=body,
        )
        assert (r.status_code, r.json()["error"]["code"]) == (422, code)
    big = PNG + b"\x00" * settings.logo_max_bytes
    r = await client.put(f"{API}/organization/logo", headers=put, content=big)
    assert r.status_code == 413
    assert (
        await client.delete(f"{API}/organization/logo", headers=admin.headers)
    ).status_code == 204
    assert (await client.get(f"{API}/organization/logo-url", headers=admin.headers)).json()[
        "url"
    ] is None
