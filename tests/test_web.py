from pathlib import Path
import pytest

from fastapi.testclient import TestClient

from reachy_learning.config import Settings
from reachy_learning.web.app import create_app


def finish_presentation(client: TestClient, state: dict) -> dict:
    return client.post(
        "/api/presentation/ack?developer=true",
        json={
            "revision": state["presentation"]["active"]["revision"],
            "action": "error",
            "client_id": "test-display",
            "detail": "test browser fallback",
        },
    ).json()


def test_browser_api_vertical_slice(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "web.db"))
    with TestClient(app) as client:
        assert client.get("/child").status_code == 200
        assert client.get("/console").status_code == 200

        started = client.post(
            "/api/session/start?developer=true", json={"learner": "grace"}
        ).json()
        expected = started["question"]["expected_answer"]
        finish_presentation(client, started)
        answered = client.post(
            "/api/answer?developer=true", json={"answer": expected}
        ).json()

        assert answered["latest_result"] is True
        assert answered["attempts"] == 1
        assert answered["progress"][0]["mastery_score"] == 0.12


def test_api_and_child_ui_select_phonics_while_math_stays_default(
    tmp_path: Path,
) -> None:
    app = create_app(Settings(database_path=tmp_path / "selection.db"))
    with TestClient(app) as client:
        child_html = client.get("/child").text
        child_script = client.get("/static/child.js").text
        assert 'data-start-lesson="phonics"' in child_html
        assert 'inputmode="text"' in child_html
        assert 'answerInput.inputMode = activeDomain === "phonics" || activeDomain === "geography" ? "text" : "numeric"' in child_script
        assert "activePresentation?.display_text" in child_script

        default_session = client.post(
            "/api/session/start?developer=true", json={"learner": "grace"}
        ).json()
        assert default_session["lesson_type"] == "math"
        assert default_session["question"]["domain"] == "math"

        client.post("/api/session/stop")
        phonics_session = client.post(
            "/api/session/start?developer=true",
            json={"learner": "grace", "lesson_type": "phonics"},
        ).json()
        assert phonics_session["lesson_type"] == "phonics"
        assert phonics_session["question"]["domain"] == "phonics"
        assert phonics_session["speech"]["text"] == phonics_session["lesson_event"]["text"]


def test_asl_browser_flow_and_child_control_gating(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "asl-web.db"))
    with TestClient(app) as client:
        child_html = client.get("/child").text
        child_script = client.get("/static/child.js").text
        console_html = client.get("/console").text

        assert 'data-start-lesson="asl"' in child_html
        assert 'id="asl-confirm"' in child_html
        assert 'id="scored-answer-controls"' in child_html
        assert 'id="skip"' in child_html
        assert 'scoredAnswerControls.hidden = isAsl' in child_script
        assert "aslConfirmButton.disabled = !awaiting || presentationIsGating()" in child_script
        assert "deterministicVoiceSelection" in child_script
        assert 'navigator.mediaDevices.getUserMedia({' in child_script
        assert "video:" not in child_script
        assert 'data-lesson="asl"' in console_html
        assert "Self-reported practice" in console_html

        started = client.post(
            "/api/session/start?developer=true",
            json={"learner": "grace", "lesson_type": "asl"},
        ).json()
        assert started["state"] == "WAITING_FOR_CONFIRMATION"
        assert started["asl_card"]["letter"] == "A"
        assert started["question"] is None
        finish_presentation(client, started)

        confirmed = client.post(
            "/api/asl/confirm?developer=true",
            json={"activity_id": started["asl_card"]["id"]},
        ).json()
        assert confirmed["asl_card"]["letter"] == "B"
        assert confirmed["last_practice"]["outcome"] == "self_reported"
        assert confirmed["progress"] == []

        duplicate = client.post(
            "/api/asl/confirm",
            json={"activity_id": started["asl_card"]["id"]},
        )
        assert duplicate.status_code == 409


def test_asl_confirmation_endpoint_rejects_when_math_is_waiting(tmp_path: Path) -> None:
    app = create_app(Settings(database_path=tmp_path / "guard-web.db"))
    with TestClient(app) as client:
        started = client.post(
            "/api/session/start", json={"learner": "grace"}
        ).json()
        finish_presentation(client, started)
        response = client.post(
            "/api/asl/confirm", json={"activity_id": "asl-fingerspelling-a"}
        )

    assert response.status_code == 409
    assert response.json()["detail"] == "No ASL card is awaiting manual confirmation"


def test_health_reports_non_secret_source_commit(tmp_path: Path) -> None:
    from reachy_learning.version import deployment_revision

    revision = deployment_revision()
    assert revision == "unknown" or (len(revision) == 40 and int(revision, 16) >= 0)
    app = create_app(Settings(database_path=tmp_path / "health.db"))
    with TestClient(app) as client:
        payload = client.get("/health").json()
    assert payload["status"] == "ok"
    assert payload["robot"] == "mock"
    assert payload["source_commit"] == revision
    assert set(payload) == {"status", "robot", "source_commit"}


def test_tailnet_identity_allowlist_limits_proxied_callers(tmp_path):
    from reachy_learning.config import Settings
    from reachy_learning.web.app import create_app

    with pytest.raises(ValueError, match="login"):
        Settings(database_path=tmp_path / "t.db", tailnet_allowed_logins=("bad login",))
    app = create_app(Settings(database_path=tmp_path / "t.db", tailnet_allowed_logins=("owner@example.com",), speech_provider="mock"))
    with TestClient(app) as client:
        assert client.get("/api/state").status_code == 200  # loopback caller, no identity header
        assert client.get("/api/state", headers={"tailscale-user-login": "Owner@Example.com"}).status_code == 200
        blocked = client.get("/api/state", headers={"tailscale-user-login": "someone@example.com"})
        assert blocked.status_code == 403 and "tailnet" in blocked.json()["detail"]
        assert client.get("/child", headers={"tailscale-user-login": "someone@example.com"}).status_code == 403
        assert client.get("/health", headers={"tailscale-user-login": "someone@example.com"}).status_code == 200
        who = client.get("/api/parent/whoami", headers={"tailscale-user-login": "owner@example.com"}).json()
        assert who == {"via_tailnet": True, "identity_checked": True, "allowed": True}
        assert client.get("/api/parent/whoami").json() == {"via_tailnet": False, "identity_checked": True, "allowed": True}
        assert "owner@example.com" not in client.get("/api/parent/whoami").text
        with client.websocket_connect("/api/speech/realtime", headers={"tailscale-user-login": "someone@example.com"}) as socket:
            assert socket.receive_json()["code"] == "speech_unavailable"
    open_app = create_app(Settings(database_path=tmp_path / "u.db"))
    with TestClient(open_app) as client:
        assert client.get("/api/state", headers={"tailscale-user-login": "anyone@example.com"}).status_code == 200
