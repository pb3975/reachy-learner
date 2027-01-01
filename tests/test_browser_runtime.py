from __future__ import annotations

import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from typing import Any, Iterator

import httpx
import pytest
import uvicorn

from reachy_learning.config import Settings
from reachy_learning.robot.behaviors import RobotBehavior
from reachy_learning.web.app import create_app


# A hosted runner starts Chromium far more slowly than a laptop does, and a
# runner without a usable browser must not fail the suite. Both bounds are
# generous and overridable, and the fixture skips (never fails) when the browser
# cannot be driven inside them.
BROWSER_START_TIMEOUT = float(os.environ.get("REACHY_BUDDY_BROWSER_START_TIMEOUT", "60"))
BROWSER_COMMAND_TIMEOUT = float(os.environ.get("REACHY_BUDDY_BROWSER_COMMAND_TIMEOUT", "30"))


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _wait_for_url(url: str, *, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=0.5).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.05)
    raise RuntimeError(f"Timed out waiting for {url}")


class _WebDriver:
    def __init__(self, endpoint: str, session_id: str) -> None:
        self.endpoint = endpoint
        self.session_id = session_id

    def _post(self, path: str, payload: dict[str, Any]) -> Any:
        response = httpx.post(
            f"{self.endpoint}/session/{self.session_id}{path}",
            json=payload,
            timeout=BROWSER_COMMAND_TIMEOUT,
        )
        response.raise_for_status()
        result = response.json()
        if result.get("value") and isinstance(result["value"], dict) and result[
            "value"
        ].get("error"):
            raise RuntimeError(str(result["value"]))
        return result.get("value")

    def navigate(self, url: str) -> None:
        self._post("/url", {"url": url})

    def execute(self, script: str) -> Any:
        return self._post("/execute/sync", {"script": script, "args": []})

    def execute_async(self, script: str) -> Any:
        return self._post("/execute/async", {"script": script, "args": []})

    def install_script(self, script: str) -> None:
        self._post(
            "/goog/cdp/execute",
            {"cmd": "Page.addScriptToEvaluateOnNewDocument", "params": {"source": script}},
        )

    def set_viewport(self, width: int, height: int) -> None:
        self._post(
            "/goog/cdp/execute",
            {
                "cmd": "Emulation.setDeviceMetricsOverride",
                "params": {
                    "width": width,
                    "height": height,
                    "deviceScaleFactor": 1,
                    "mobile": False,
                },
            },
        )
        self.wait_until(
            f"return innerWidth === {width} && innerHeight === {height}"
        )
        self.execute("window.dispatchEvent(new Event('resize')); return true")

    def wait_until(self, script: str, *, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.execute(script):
                return
            time.sleep(0.05)
        raise AssertionError(f"Browser condition did not become true: {script}")


class _LiveAppUrl(str):
    def __new__(cls, value: str, app: Any) -> "_LiveAppUrl":
        instance = str.__new__(cls, value)
        instance.app = app
        return instance


@pytest.fixture(scope="module")
def live_app(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_LiveAppUrl]:
    port = _free_port()
    database = tmp_path_factory.mktemp("browser-runtime") / "runtime.db"
    app = create_app(Settings(
        database_path=database,
        display_adapter="emulator",
        device_heartbeat_seconds=0.2,
        device_stale_seconds=0.6,
        device_ack_timeout_seconds=0.1,
        device_retry_limit=2,
        device_reconnect_base_seconds=0.12,
        device_reconnect_max_seconds=0.18,
    ))
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="critical",
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    try:
        _wait_for_url(f"{base_url}/health")
        yield _LiveAppUrl(base_url, app)
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def browser() -> Iterator[_WebDriver]:
    chromedriver = shutil.which("chromedriver")
    chromium = shutil.which("chromium") or shutil.which("google-chrome")
    if not chromedriver or not chromium:
        pytest.skip("Chromium and chromedriver are required for runtime UI checks")

    port = _free_port()
    endpoint = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [chromedriver, f"--port={port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    session_id: str | None = None
    profile = tempfile.TemporaryDirectory(prefix="rlb-chrome-")
    try:
        try:
            _wait_for_url(f"{endpoint}/status", timeout=BROWSER_START_TIMEOUT)
            response = httpx.post(
                f"{endpoint}/session",
                json={
                    "capabilities": {
                        "alwaysMatch": {
                            "browserName": "chrome",
                            "goog:chromeOptions": {
                                "binary": chromium,
                                "args": [
                                    "--headless=new",
                                    "--no-sandbox",
                                    "--disable-dev-shm-usage",
                                    "--disable-gpu",
                                    # A hosted runner has no writable default
                                    # profile; without this Chromium can hang
                                    # before it ever reports a DevTools port.
                                    f"--user-data-dir={profile.name}",
                                    "--disable-extensions",
                                    "--disable-background-networking",
                                ],
                            },
                        }
                    }
                },
                timeout=BROWSER_START_TIMEOUT,
            )
            response.raise_for_status()
            value = response.json()["value"]
            session_id = str(value["sessionId"])
            driver = _WebDriver(endpoint, session_id)
            # Prove the browser actually executes script before any test relies on it.
            driver.navigate("about:blank")
            if driver.execute("return 1 + 1") != 2:
                raise RuntimeError("Chromium did not evaluate a trivial script")
        except (httpx.HTTPError, KeyError, RuntimeError, ValueError) as exc:
            pytest.skip(
                "Chromium could not drive a page within "
                f"{BROWSER_START_TIMEOUT:.0f}s ({type(exc).__name__}); "
                "set REACHY_BUDDY_BROWSER_START_TIMEOUT to raise the bound"
            )
        yield driver
    finally:
        if session_id is not None:
            try:
                httpx.delete(
                    f"{endpoint}/session/{session_id}", timeout=5
                ).raise_for_status()
            except httpx.HTTPError:
                pass
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        profile.cleanup()


def _post(base_url: str, path: str, **kwargs: Any) -> dict[str, Any]:
    if not path.startswith("/api/session/start") and not path.startswith(
        "/api/presentation/"
    ):
        state = httpx.get(f"{base_url}/api/state", timeout=5).json()
        lifecycle = (state.get("presentation", {}).get("active") or {}).get("lifecycle")
        if lifecycle in {"queued", "speaking", "paused"}:
            httpx.post(
                f"{base_url}/api/presentation/control/stop",
                timeout=5,
            ).raise_for_status()
    response = httpx.post(f"{base_url}{path}", timeout=5, **kwargs)
    response.raise_for_status()
    return response.json()


def test_phonics_to_asl_hides_scored_visual_and_keeps_primary_action_visible(
    live_app: str, browser: _WebDriver
) -> None:
    plan = {
        "math_items": 1,
        "phonics_items": 1,
        "asl_items": 1,
        "review_items": 0,
        "seed": 7,
        "breaks_after": [],
    }
    _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": "runtime", "lesson_type": "mixed", "plan": plan},
    )
    _post(live_app, "/api/session/continue")
    _post(live_app, "/api/control/skip")
    _post(live_app, "/api/session/continue")

    browser.set_viewport(1280, 720)
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return document.querySelector('#visual')?.textContent.trim().length > 0"
    )
    assert browser.execute("return document.querySelector('#visual').hidden") is False

    _post(live_app, "/api/control/skip")
    _post(live_app, "/api/session/continue")
    browser.wait_until(
        "return document.querySelector('#asl-letter')?.textContent === 'A'"
    )
    desktop = browser.execute(
        """
        const visual = document.querySelector('#visual');
        const reference = document.querySelector('#asl-reference');
        const confirm = document.querySelector('#asl-confirm');
        const rect = confirm.getBoundingClientRect();
        return {
          width: innerWidth,
          height: innerHeight,
          visualHidden: visual.hidden,
          visualDisplay: getComputedStyle(visual).display,
          referenceHidden: reference.hidden,
          referenceDisplay: getComputedStyle(reference).display,
          confirmTop: rect.top,
          confirmBottom: rect.bottom,
          confirmVisible: rect.top >= 0 && rect.bottom <= innerHeight,
          horizontalOverflow: document.body.scrollWidth > innerWidth,
        };
        """
    )
    assert desktop["width"] == 1280
    assert desktop["height"] == 720
    assert desktop["visualHidden"] is True
    assert desktop["visualDisplay"] == "none"
    assert desktop["referenceHidden"] is False
    assert desktop["referenceDisplay"] == "block"
    assert desktop["confirmTop"] >= 0
    assert desktop["confirmBottom"] <= desktop["height"]
    assert desktop["confirmVisible"] is True
    assert desktop["horizontalOverflow"] is False

    browser.set_viewport(390, 844)
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return document.querySelector('#asl-letter')?.textContent === 'A'"
    )
    narrow = browser.execute(
        """
        const confirm = document.querySelector('#asl-confirm');
        const rect = confirm.getBoundingClientRect();
        return {
          width: innerWidth,
          height: innerHeight,
          confirmVisible: rect.top >= 0 && rect.bottom <= innerHeight,
          horizontalOverflow: document.body.scrollWidth > innerWidth,
        };
        """
    )
    assert narrow == {
        "width": 390,
        "height": 844,
        "confirmVisible": True,
        "horizontalOverflow": False,
    }


def test_console_result_uses_latest_scored_event_after_earlier_asl_practice(
    live_app: str, browser: _WebDriver
) -> None:
    plan = {
        "math_items": 1,
        "phonics_items": 1,
        "asl_items": 1,
        "review_items": 1,
        "seed": 7,
        "breaks_after": [],
    }
    _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": "runtime", "lesson_type": "mixed", "plan": plan},
    )
    math = _post(live_app, "/api/session/continue?developer=true")
    _post(live_app, "/api/answer", json={"answer": "wrong"})
    phonics = _post(live_app, "/api/session/continue?developer=true")
    _post(
        live_app,
        "/api/answer",
        json={"answer": phonics["question"]["expected_answer"]},
    )
    asl = _post(live_app, "/api/session/continue?developer=true")
    _post(
        live_app,
        "/api/asl/confirm",
        json={"activity_id": asl["asl_card"]["id"]},
    )
    review = _post(live_app, "/api/session/continue?developer=true")
    assert review["question"]["id"] == math["question"]["id"]
    _post(live_app, "/api/answer", json={"answer": "wrong"})

    browser.set_viewport(1280, 720)
    browser.navigate(f"{live_app}/console")
    browser.wait_until(
        "return document.querySelector('#state')?.textContent === 'SESSION_SUMMARY'"
    )
    assert browser.execute(
        "return document.querySelector('#result').textContent"
    ) == "Incorrect"


def test_voice_runtime_controls_selection_stale_callbacks_and_audio_turn_cleanup(
    live_app: str, browser: _WebDriver
) -> None:
    browser.install_script(
        """
        (() => {
          const listeners = new Map();
          class FakeUtterance {
            constructor(text) { this.text = text; }
          }
          class FakeRecorder {
            static isTypeSupported() { return true; }
            constructor(stream, options) {
              this.stream = stream;
              this.mimeType = options.mimeType;
              this.state = 'inactive';
              this.listeners = new Map();
              window.__audioStub.recorders.push(this);
            }
            addEventListener(name, callback) {
              const callbacks = this.listeners.get(name) || [];
              callbacks.push(callback);
              this.listeners.set(name, callbacks);
            }
            emit(name, event = {}) {
              (this.listeners.get(name) || []).forEach((callback) => callback(event));
            }
            start() { this.state = 'recording'; }
            stop() {
              if (this.state !== 'recording') return;
              this.state = 'inactive';
              queueMicrotask(() => {
                this.emit('dataavailable', { data: new Blob(['voice']), size: 5 });
                this.emit('stop');
              });
            }
          }
          const speech = {
            voices: [
              { name: 'Zed English', lang: 'en-GB', localService: true, default: true },
              { name: 'Alpha English', lang: 'en-US', localService: true, default: false },
              { name: 'Remote English', lang: 'en-US', localService: false, default: false },
            ],
            calls: [], speaking: false, pending: false, paused: false,
            getVoices() { return this.voices; },
            speak(utterance) {
              this.calls.push(utterance);
              this.speaking = true;
              queueMicrotask(() => utterance.onstart?.());
            },
            pause() { this.paused = true; },
            resume() { this.paused = false; },
            cancel() { this.speaking = false; this.pending = false; this.paused = false; },
            addEventListener(name, callback) { listeners.set(name, callback); },
            removeEventListener(name, callback) {
              if (listeners.get(name) === callback) listeners.delete(name);
            },
            dispatch(name) { listeners.get(name)?.(); },
          };
          const originalFetch = window.fetch.bind(window);
          window.fetch = (input, options) => {
            const url = typeof input === 'string' ? input : input.url;
            if (url.endsWith('/api/stt/status')) {
              return Promise.resolve(new Response(JSON.stringify({
                backend: 'runtime-fake', available: true, detail: 'ready'
              }), { status: 200, headers: { 'Content-Type': 'application/json' } }));
            }
            return originalFetch(input, options);
          };
          window.__audioStub = { speech, streams: [], recorders: [] };
          Object.defineProperty(window, 'SpeechSynthesisUtterance', { value: FakeUtterance });
          Object.defineProperty(window, 'speechSynthesis', { value: speech });
          Object.defineProperty(window, 'MediaRecorder', { value: FakeRecorder });
          Object.defineProperty(navigator, 'mediaDevices', { value: {
            getUserMedia: async () => {
              const track = { stopped: false, stop() { this.stopped = true; } };
              const stream = { track, getTracks() { return [track]; } };
              window.__audioStub.streams.push(stream);
              return stream;
            }
          }});
        })();
        """
    )
    started = _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": "voice-runtime", "lesson_type": "math"},
    )
    first_revision = started["presentation"]["active"]["revision"]
    browser.set_viewport(1280, 720)
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return document.querySelector('#voice-status')?.textContent.includes('speaking')"
    )
    assert browser.execute("return window.__audioStub.speech.calls.length") == 1
    assert browser.execute(
        "return window.__audioStub.speech.calls[0].voice.name"
    ) == "Alpha English"
    voice_snapshot = httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()
    assert voice_snapshot["presentation"]["resolved_browser_voice"] == {
        "name": "Alpha English",
        "lang": "en-US",
        "local_service": True,
        "default": False,
        "selection": "local_english",
    }
    desktop = browser.execute(
        """
        const buttons = [...document.querySelectorAll('#voice-controls button:not([hidden])')];
        return {
          inputDisabled: document.querySelector('#answer').disabled,
          pauseVisible: !document.querySelector('#pause-voice').hidden,
          overflow: document.body.scrollWidth > innerWidth,
          controlsFit: buttons.every((button) => {
            const rect = button.getBoundingClientRect();
            return rect.left >= 0 && rect.right <= innerWidth && rect.bottom <= innerHeight;
          }),
        };
        """
    )
    assert desktop == {
        "inputDisabled": True,
        "pauseVisible": True,
        "overflow": False,
        "controlsFit": True,
    }

    browser.execute("document.querySelector('#pause-voice').click(); return true")
    browser.wait_until(
        "return document.querySelector('#voice-status').textContent.includes('paused')"
    )
    assert browser.execute("return document.querySelector('#answer').disabled") is True
    assert browser.execute("return window.__audioStub.speech.paused") is True
    time.sleep(4.3)
    held_pause = httpx.get(f"{live_app}/api/state", timeout=5).json()
    assert held_pause["presentation"]["active"]["revision"] == first_revision
    assert held_pause["presentation"]["active"]["lifecycle"] == "paused"
    assert browser.execute("return document.querySelector('#answer').disabled") is True
    assert browser.execute("return window.__audioStub.speech.calls.length") == 1
    assert browser.execute(
        "return speechWatchdog === null && speechWatchdogRemaining > 0"
    ) is True
    browser.execute("document.querySelector('#resume-voice').click(); return true")
    browser.wait_until(
        "return document.querySelector('#voice-status').textContent.includes('speaking')"
    )
    assert browser.execute(
        "return speechWatchdog !== null && speechWatchdogDeadline > Date.now()"
    ) is True
    browser.execute("document.querySelector('#stop-voice').click(); return true")
    browser.wait_until(
        "return document.querySelector('#voice-status').textContent.includes('interrupted')"
    )
    assert browser.execute("return document.querySelector('#answer').disabled") is False

    browser.execute("document.querySelector('#microphone').click(); return true")
    browser.wait_until("return window.__audioStub.recorders.at(-1)?.state === 'recording'")
    browser.execute("document.querySelector('#repeat').click(); return true")
    browser.wait_until("return window.__audioStub.speech.calls.length === 2")
    browser.wait_until(
        f"return document.querySelector('#voice-status').textContent.includes('Presentation {first_revision + 1}')"
    )
    assert browser.execute("return window.__audioStub.streams.at(-1).track.stopped") is True
    assert browser.execute("return window.__audioStub.recorders.at(-1).state") == "inactive"

    browser.execute(
        "window.__audioStub.speech.calls[0].onend?.(); return true"
    )
    time.sleep(0.1)
    current = httpx.get(f"{live_app}/api/state", timeout=5).json()
    assert current["presentation"]["active"]["revision"] == first_revision + 1
    assert current["presentation"]["active"]["lifecycle"] == "speaking"
    browser.execute(
        "window.__audioStub.speech.speaking = false; window.__audioStub.speech.calls[1].onend(); return true"
    )
    browser.wait_until(
        "return document.querySelector('#voice-status').textContent.includes('completed')"
    )
    time.sleep(1.1)
    assert browser.execute("return window.__audioStub.speech.calls.length") == 2

    browser.set_viewport(390, 844)
    narrow = browser.execute(
        """
        const controls = document.querySelector('#voice-controls').getBoundingClientRect();
        return {
          width: innerWidth,
          height: innerHeight,
          overflow: document.body.scrollWidth > innerWidth,
          controlsVisible: controls.left >= 0 && controls.right <= innerWidth && controls.bottom <= innerHeight,
        };
        """
    )
    assert narrow == {
        "width": 390,
        "height": 844,
        "overflow": False,
        "controlsVisible": True,
    }

    exact = browser.execute(
        """
        return window.reachyVoiceDiagnostics.deterministicVoiceSelection(
          window.__audioStub.speech.voices,
          { locale: 'en-US', preferred_voice_name: 'Zed English' }
        ).diagnostic;
        """
    )
    assert exact["selection"] == "exact_override"
    assert exact["name"] == "Zed English"
    fallback = browser.execute(
        """
        return window.reachyVoiceDiagnostics.deterministicVoiceSelection(
          [{ name: 'Remote', lang: 'en-US', localService: false, default: true }],
          { locale: 'en-US', preferred_voice_name: null }
        ).diagnostic;
        """
    )
    assert fallback == {
        "name": None,
        "lang": None,
        "local_service": None,
        "default": None,
        "selection": "browser_default",
    }
    delayed = browser.execute_async(
        """
        const done = arguments[arguments.length - 1];
        const speech = window.__audioStub.speech;
        speech.voices = [];
        window.setTimeout(() => {
          speech.voices = [{ name: 'Delayed Local', lang: 'en-US', localService: true, default: true }];
          speech.dispatch('voiceschanged');
        }, 20);
        window.reachyVoiceDiagnostics.resolveBrowserVoice(
          { locale: 'en-US', preferred_voice_name: null }, 200
        ).then((result) => done(result.diagnostic));
        """
    )
    assert delayed["selection"] == "local_english"
    assert delayed["name"] == "Delayed Local"

    coordinator = live_app.app.state.engine.presentation
    original_watchdog_seconds = coordinator.watchdog_seconds
    coordinator.watchdog_seconds = 0.3
    try:
        queued_first = coordinator.enqueue(
            kind="runtime_watchdog_first",
            spoken_text="First queued runtime event.",
            display_text="First queued runtime event.",
            robot_behavior=RobotBehavior.LISTEN,
            replace_active=True,
        )
        queued_second = coordinator.enqueue(
            kind="runtime_watchdog_second",
            spoken_text="Second queued runtime event.",
            display_text="Second queued runtime event.",
            robot_behavior=RobotBehavior.ENCOURAGE,
        )
        browser.execute_async(
            """
            const done = arguments[arguments.length - 1];
            refresh().then(() => done(true));
            """
        )
        browser.wait_until(
            "return window.__audioStub.speech.calls.at(-1)?.text === 'First queued runtime event.'"
        )
        time.sleep(0.4)
        coordinator.expire_watchdog()

        recovered = coordinator.snapshot()
        assert recovered["active"]["revision"] == queued_second.revision
        # The browser polls once a second and may already have started the
        # successor; either lifecycle proves the watchdog activated it.
        assert recovered["active"]["lifecycle"] in {"queued", "speaking"}
        assert recovered["queue_depth"] == 0
        assert recovered["last_error"]["revision"] == queued_first.revision
        assert "watchdog expired" in recovered["last_error"]["detail"]

        browser.execute_async(
            """
            const done = arguments[arguments.length - 1];
            refresh().then(() => done(true));
            """
        )
        browser.wait_until(
            "return window.__audioStub.speech.calls.at(-1)?.text === 'Second queued runtime event.'"
        )
        browser.execute(
            "window.__audioStub.speech.calls.at(-1).onend(); return true"
        )
        browser.wait_until(
            "return document.querySelector('#voice-status').textContent.includes('completed')"
        )
    finally:
        coordinator.watchdog_seconds = original_watchdog_seconds


def test_parent_portal_profile_race_accessibility_responsive_and_export_download(
    live_app: str, browser: _WebDriver
) -> None:
    _post(live_app, "/api/session/stop")
    browser.install_script(
        """
        window.__parentErrors = [];
        window.addEventListener('error', (event) => window.__parentErrors.push(event.message));
        window.addEventListener('unhandledrejection', (event) => window.__parentErrors.push(String(event.reason)));
        """
    )
    browser.set_viewport(1280, 720)
    browser.navigate(f"{live_app}/console")
    browser.wait_until("return document.querySelector('#profile-select')?.options.length > 0")

    browser.execute(
        """
        document.querySelector('#new-nickname').value = 'Portal Åda';
        document.querySelector('#create-profile-form').requestSubmit();
        return true;
        """
    )
    browser.wait_until("return document.querySelector('#profile-status').textContent === 'Profile created.'")
    first = browser.execute(
        """
        const option = [...document.querySelector('#profile-select').options]
          .find((item) => item.textContent.startsWith('Portal Åda'));
        return { id: Number(option.value), text: option.textContent };
        """
    )
    assert first["text"].startswith("Portal Åda")

    browser.execute(
        """
        document.querySelector('#new-nickname').value = 'Portal Bea';
        document.querySelector('#create-profile-form').requestSubmit();
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#profile-status').textContent === 'Profile created.' "
        "&& document.querySelector('#selected-nickname').textContent === 'Portal Bea'"
    )
    second = browser.execute(
        """
        const option = [...document.querySelector('#profile-select').options]
          .find((item) => item.textContent.startsWith('Portal Bea'));
        return { id: Number(option.value) };
        """
    )
    browser.execute("document.querySelector('#activate-profile').click(); return true")
    browser.wait_until(
        "return document.querySelector('#profile-status').textContent.includes('child view now uses')"
    )

    profiles = httpx.get(f"{live_app}/api/parent/profiles", timeout=5).json()["profiles"]
    second_profile = next(item for item in profiles if item["id"] == second["id"])
    started = _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": second_profile["slug"], "lesson_type": "math"},
    )
    browser.execute(
        f"""
        const select = document.querySelector('#profile-select');
        select.value = '{first['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return Number(document.querySelector('#profile-select').value) === "
        f"{first['id']} && !document.querySelector('#activate-profile').disabled"
    )
    browser.execute("document.querySelector('#activate-profile').click(); return true")
    browser.wait_until(
        "return document.querySelector('#profile-status').textContent.includes("
        "'Stop the active session')"
    )
    browser.execute("document.querySelector('#archive-profile').click(); return true")
    browser.wait_until(
        "return document.querySelector('#profile-status').textContent.includes("
        "'Stop the active session before archiving')"
    )
    assert httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()[
        "session_id"
    ] == started["session_id"]
    browser.execute(
        f"""
        const select = document.querySelector('#profile-select');
        select.value = '{second['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return Number(document.querySelector('#profile-select').value) === "
        f"{second['id']}"
    )
    _post(
        live_app,
        "/api/answer",
        json={"answer": started["question"]["expected_answer"]},
    )
    _post(live_app, "/api/session/stop")
    browser.execute_async(
        """
        const done = arguments[arguments.length - 1];
        window.parentPortal.loadSelectedProfile().then(() => done(true));
        """
    )
    browser.wait_until("return document.querySelectorAll('.mastery-bar').length > 0")

    browser.execute(
        f"""
        const original = window.fetch.bind(window);
        window.fetch = (input, options) => {{
          const url = typeof input === 'string' ? input : input.url;
          if (url.includes('/learners/{first['id']}/dashboard')) {{
            return new Promise((resolve, reject) => window.setTimeout(
              () => original(input, options).then(resolve, reject), 350
            ));
          }}
          return original(input, options);
        }};
        const select = document.querySelector('#profile-select');
        select.value = '{first['id']}';
        select.dispatchEvent(new Event('change'));
        select.value = '{second['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#selected-nickname').textContent === 'Portal Bea'"
    )
    time.sleep(0.5)
    assert browser.execute(
        "return document.querySelector('#selected-nickname').textContent"
    ) == "Portal Bea"

    desktop = browser.execute(
        """
        return {
          overflow: document.body.scrollWidth > innerWidth,
          caption: document.querySelector('#mastery-table caption').textContent,
          chartLabel: document.querySelector('.mastery-bar').getAttribute('aria-label'),
          chartTabIndex: document.querySelector('.mastery-bar').tabIndex,
          fieldsets: document.querySelectorAll('#curriculum-form fieldset').length,
        };
        """
    )
    assert desktop["overflow"] is False
    assert desktop["caption"] == "Current mastery data table"
    assert "mastery" in desktop["chartLabel"]
    assert desktop["chartTabIndex"] == 0
    assert desktop["fieldsets"] == 4  # enabled lessons, mixed lengths, breaks, geography

    browser.set_viewport(390, 844)
    narrow = browser.execute(
        """
        const selector = document.querySelector('#profile-select').getBoundingClientRect();
        const curriculum = document.querySelector('#curriculum-form').getBoundingClientRect();
        return {
          width: innerWidth,
          height: innerHeight,
          overflow: document.body.scrollWidth > innerWidth,
          selectorFits: selector.left >= 0 && selector.right <= innerWidth,
          curriculumFits: curriculum.left >= 0 && curriculum.right <= innerWidth,
        };
        """
    )
    assert narrow == {
        "width": 390,
        "height": 844,
        "overflow": False,
        "selectorFits": True,
        "curriculumFits": True,
    }

    browser.execute(
        """
        window.__download = null;
        URL.createObjectURL = (blob) => { window.__exportBlob = blob; return 'blob:parent-export'; };
        URL.revokeObjectURL = () => {};
        HTMLAnchorElement.prototype.click = function() {
          window.__download = { download: this.download, href: this.href };
        };
        document.querySelector('#export-data').click();
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#export-status').textContent === 'Export downloaded.'"
    )
    download = browser.execute_async(
        """
        const done = arguments[arguments.length - 1];
        window.__exportBlob.arrayBuffer().then((buffer) => done({
          name: window.__download.download,
          size: buffer.byteLength,
          signature: [...new Uint8Array(buffer.slice(0, 4))],
        }));
        """
    )
    assert download["name"].startswith("reachy-learner-portal-bea")
    assert download["size"] > 500
    assert download["signature"] == [80, 75, 3, 4]
    assert browser.execute("return window.__parentErrors") == []


def test_parent_profile_actions_ignore_delayed_responses_after_selection_change(
    live_app: str, browser: _WebDriver
) -> None:
    _post(live_app, "/api/session/stop")
    first = httpx.post(
        f"{live_app}/api/parent/profiles",
        json={"nickname": "Delayed Action Ada"},
        timeout=5,
    ).json()["profile"]
    archived = httpx.post(
        f"{live_app}/api/parent/profiles",
        json={"nickname": "Delayed Action Bea"},
        timeout=5,
    ).json()["profile"]
    httpx.post(
        f"{live_app}/api/parent/profiles/{archived['id']}/archive",
        json={"replacement_id": None},
        timeout=5,
    ).raise_for_status()

    browser.navigate(f"{live_app}/console")
    browser.wait_until("return document.querySelector('#profile-select')?.options.length > 0")
    browser.execute(
        f"""
        const select = document.querySelector('#profile-select');
        select.value = '{first['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#selected-nickname').textContent === "
        "'Delayed Action Ada' && "
        "!document.querySelector(\"#curriculum-form button[type='submit']\").disabled"
    )
    browser.execute(
        f"""
        const originalFetch = window.fetch.bind(window);
        window.__downloadCount = 0;
        window.fetch = (input, options = {{}}) => {{
          const url = typeof input === 'string' ? input : input.url;
          const delayedSave = url.includes('/learners/{first['id']}/curriculum')
            && options.method === 'PUT';
          const delayedExport = url.includes('/learners/{first['id']}/export');
          if (delayedSave || delayedExport) {{
            const detachedOptions = {{ ...options }};
            delete detachedOptions.signal;
            return new Promise((resolve, reject) => window.setTimeout(
              () => originalFetch(input, detachedOptions).then(resolve, reject), 350
            ));
          }}
          return originalFetch(input, options);
        }};
        URL.createObjectURL = () => 'blob:stale-export';
        URL.revokeObjectURL = () => {{}};
        HTMLAnchorElement.prototype.click = function() {{ window.__downloadCount += 1; }};
        document.querySelector('#math-items').value = '2';
        document.querySelector('#curriculum-form').requestSubmit();
        const select = document.querySelector('#profile-select');
        select.value = '{archived['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#selected-nickname').textContent === "
        "'Delayed Action Bea' && "
        "document.querySelector('#curriculum-status').textContent === "
        "'Archived profiles are read-only.'"
    )
    time.sleep(0.55)
    after_save = browser.execute(
        """
        return {
          selected: Number(document.querySelector('#profile-select').value),
          nickname: document.querySelector('#selected-nickname').textContent,
          curriculumStatus: document.querySelector('#curriculum-status').textContent,
          saveDisabled: document.querySelector("#curriculum-form button[type='submit']").disabled,
          renameDisabled: document.querySelector('#rename-profile-form button').disabled,
          archiveDisabled: document.querySelector('#archive-profile').disabled,
        };
        """
    )
    assert after_save == {
        "selected": archived["id"],
        "nickname": "Delayed Action Bea",
        "curriculumStatus": "Archived profiles are read-only.",
        "saveDisabled": True,
        "renameDisabled": True,
        "archiveDisabled": True,
    }
    assert httpx.get(
        f"{live_app}/api/parent/learners/{first['id']}/curriculum", timeout=5
    ).json()["mixed"]["math_items"] == 2

    browser.execute(
        f"""
        const select = document.querySelector('#profile-select');
        select.value = '{first['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#selected-nickname').textContent === "
        "'Delayed Action Ada' && !document.querySelector('#export-data').disabled"
    )
    browser.execute(
        f"""
        document.querySelector('#export-data').click();
        const select = document.querySelector('#profile-select');
        select.value = '{archived['id']}';
        select.dispatchEvent(new Event('change'));
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#selected-nickname').textContent === "
        "'Delayed Action Bea' && "
        "document.querySelector('#curriculum-status').textContent === "
        "'Archived profiles are read-only.'"
    )
    time.sleep(0.55)
    after_export = browser.execute(
        """
        return {
          selected: Number(document.querySelector('#profile-select').value),
          nickname: document.querySelector('#selected-nickname').textContent,
          exportStatus: document.querySelector('#export-status').textContent,
          downloads: window.__downloadCount,
          saveDisabled: document.querySelector("#curriculum-form button[type='submit']").disabled,
          renameDisabled: document.querySelector('#rename-profile-form button').disabled,
          archiveDisabled: document.querySelector('#archive-profile').disabled,
        };
        """
    )
    assert after_export == {
        "selected": archived["id"],
        "nickname": "Delayed Action Bea",
        "exportStatus": "",
        "downloads": 0,
        "saveDisabled": True,
        "renameDisabled": True,
        "archiveDisabled": True,
    }


def test_child_active_profile_curriculum_and_stale_config_response(
    live_app: str, browser: _WebDriver
) -> None:
    _post(live_app, "/api/session/stop")
    created = httpx.post(
        f"{live_app}/api/parent/profiles",
        json={"nickname": "Child Config Learner"},
        timeout=5,
    ).json()["profile"]
    httpx.post(
        f"{live_app}/api/parent/profiles/{created['id']}/activate", timeout=5
    ).raise_for_status()
    httpx.put(
        f"{live_app}/api/parent/learners/{created['id']}/curriculum",
        json={
            "enabled_lessons": ["phonics", "asl"],
            "default_lesson": "asl",
            "mixed": {
                "math_items": 1,
                "phonics_items": 2,
                "asl_items": 3,
                "review_items": 0,
                "breaks_after": ["phonics"],
            },
        },
        timeout=5,
    ).raise_for_status()

    browser.set_viewport(390, 844)
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return document.querySelector('#active-learner')?.textContent === "
        "'Learning with Child Config Learner'"
    )
    choices = browser.execute(
        """
        return Object.fromEntries([...document.querySelectorAll('[data-start-lesson]')]
          .map((button) => [button.dataset.startLesson, {
            hidden: button.hidden,
            default: button.classList.contains('default-choice'),
            label: button.getAttribute('aria-label'),
          }]));
        """
    )
    assert choices["math"]["hidden"] is True
    assert choices["mixed"]["hidden"] is True
    assert choices["phonics"]["hidden"] is False
    assert choices["asl"] == {
        "hidden": False,
        "default": True,
        "label": "Hand letters (default)",
    }

    browser.execute(
        """
        const original = window.fetch.bind(window);
        let configCalls = 0;
        window.fetch = (input, options) => {
          const url = typeof input === 'string' ? input : input.url;
          if (url.endsWith('/api/child/config') && configCalls++ < 2) {
            const oldPayload = { learner: { nickname: 'Stale Learner' }, curriculum: {
              enabled_lessons: ['math'], default_lesson: 'math', mixed: {
                math_items: 2, phonics_items: 2, asl_items: 2, review_items: 3,
                breaks_after: ['phonics']
              }
            }};
            const newPayload = { learner: { nickname: 'Newest Learner' }, curriculum: {
              enabled_lessons: ['asl'], default_lesson: 'asl', mixed: {
                math_items: 1, phonics_items: 1, asl_items: 1, review_items: 0,
                breaks_after: []
              }
            }};
            const response = (payload) => new Response(JSON.stringify(payload), {
              status: 200, headers: { 'Content-Type': 'application/json' }
            });
            if (configCalls === 1) return new Promise((resolve) => setTimeout(() => resolve(response(oldPayload)), 350));
            return Promise.resolve(response(newPayload));
          }
          return original(input, options);
        };
        refreshChildConfiguration();
        refreshChildConfiguration();
        return true;
        """
    )
    browser.wait_until(
        "return document.querySelector('#active-learner').textContent === 'Learning with Newest Learner'"
    )
    time.sleep(0.5)
    stale_safe = browser.execute(
        """
        return {
          learner: document.querySelector('#active-learner').textContent,
          mathHidden: document.querySelector('[data-start-lesson="math"]').hidden,
          aslHidden: document.querySelector('[data-start-lesson="asl"]').hidden,
          selected: selectedLessonType,
          overflow: document.body.scrollWidth > innerWidth,
        };
        """
    )
    assert stale_safe == {
        "learner": "Learning with Newest Learner",
        "mathHidden": True,
        "aslHidden": False,
        "selected": "asl",
        "overflow": False,
    }


def test_esp32_emulator_logical_viewport_display_only_actions_and_recovery(
    live_app: str, browser: _WebDriver
) -> None:
    _post(live_app, "/api/session/stop")
    browser.set_viewport(390, 844)
    browser.navigate(f"{live_app}/emulator/esp32?mode=display_only")
    browser.wait_until("return document.querySelector('#connection-state')?.textContent === 'connected'")
    reconnect_configuration = browser.execute(
        """
        return {
          base: window.reachyEmulatorDiagnostics.reconnectBaseMilliseconds,
          maximum: window.reachyEmulatorDiagnostics.reconnectMaxMilliseconds,
          delays: [0, 1, 2].map(window.reachyEmulatorDiagnostics.reconnectDelayForAttempt),
        };
        """
    )
    assert reconnect_configuration == {
        "base": 120,
        "maximum": 180,
        "delays": [120, 180, 180],
    }
    narrow = browser.execute(
        """
        const screen = document.querySelector('#device-screen');
        const rect = screen.getBoundingClientRect();
        return {
          logicalWidth: screen.offsetWidth,
          logicalHeight: screen.offsetHeight,
          renderedWidth: Math.round(rect.width),
          hostWidth: innerWidth,
          internalHorizontalOverflow: screen.scrollWidth > screen.clientWidth,
          internalVerticalOverflow: screen.scrollHeight > screen.clientHeight,
          actions: document.querySelector('#device-actions').children.length,
          mode: document.querySelector('#mode').value,
        };
        """
    )
    assert narrow == {
        "logicalWidth": 480,
        "logicalHeight": 480,
        "renderedWidth": 362,
        "hostWidth": 390,
        "internalHorizontalOverflow": False,
        "internalVerticalOverflow": False,
        "actions": 0,
        "mode": "display_only",
    }
    before = httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()
    browser.execute("document.querySelector('#stale-action').click(); return true")
    time.sleep(0.15)
    after = httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()
    assert after["state"] == before["state"]

    started = _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": "esp32-runtime", "lesson_type": "math"},
    )
    _post(live_app, "/api/presentation/control/stop")
    browser.navigate(f"{live_app}/emulator/esp32?mode=touch")
    browser.wait_until(
        f"return document.querySelector('#frame-revision')?.textContent === 'r{started['lesson_event']['revision']}'"
    )
    browser.wait_until("return [...document.querySelectorAll('#device-actions button')].some((button) => button.textContent.includes('hint'))")
    browser.execute(
        """
        [...document.querySelectorAll('#device-actions button')]
          .find((button) => button.textContent.includes('hint')).click();
        return true;
        """
    )
    browser.wait_until("return document.querySelector('#transport-result').textContent.includes('accepted')")
    assert httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()["hint_position"] == 1
    browser.execute("document.querySelector('#duplicate-action').click(); return true")
    browser.wait_until("return document.querySelector('#transport-result').textContent === 'Duplicate action ignored'")
    assert httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()["hint_position"] == 1
    browser.execute("document.querySelector('#stale-action').click(); return true")
    browser.wait_until("return document.querySelector('#transport-result').textContent === 'Action revision is stale'")
    assert httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()["state"] == "WAITING_FOR_ANSWER"

    browser.execute("document.querySelector('#disconnect').click(); return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'disconnected'")
    disconnected_state = httpx.get(f"{live_app}/api/state?developer=true", timeout=5).json()
    assert disconnected_state["state"] == "WAITING_FOR_ANSWER"
    current_revision = disconnected_state["lesson_event"]["revision"]
    browser.execute("document.querySelector('#reconnect').click(); return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'connected'")
    browser.wait_until(f"return document.querySelector('#frame-revision').textContent === 'r{current_revision}'")

    _post(live_app, "/api/presentation/control/stop")
    browser.wait_until("return [...document.querySelectorAll('#device-actions button')].some((button) => button.textContent === 'Hear it again')")
    browser.execute("document.querySelector('#drop-ack').checked = true; return true")
    browser.execute(
        """
        [...document.querySelectorAll('#device-actions button')]
          .find((button) => button.textContent === 'Hear it again').click();
        return true;
        """
    )
    browser.wait_until(f"return document.querySelector('#frame-revision').textContent === 'r{current_revision + 1}'")
    time.sleep(0.4)
    dropped = httpx.get(f"{live_app}/api/device/diagnostics", timeout=5).json()
    active_connection = next(item for item in dropped["transport"]["connections"] if item["lifecycle"] != "disconnected")
    assert active_connection["retry_count"] == 2
    assert "retry limit" in active_connection["last_error"]

    browser.execute("document.querySelector('#drop-ack').checked = false; document.querySelector('#disconnect').click(); return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'disconnected'")
    browser.execute("document.querySelector('#reconnect').click(); return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'connected'")
    browser.wait_until(f"return document.querySelector('#last-ack').textContent === 'r{current_revision + 1}'")
    browser.execute("document.querySelector('#timeout-transport').checked = true; return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'stale/timed-out'", timeout=2)
    timed_out = httpx.get(f"{live_app}/api/device/diagnostics", timeout=5).json()
    active_connection = next(item for item in timed_out["transport"]["connections"] if item["lifecycle"] != "disconnected")
    assert active_connection["lifecycle"] == "stale/timed-out"
    browser.execute("document.querySelector('#timeout-transport').click(); return true")
    browser.wait_until("return document.querySelector('#connection-state').textContent === 'connected'")

    browser.set_viewport(1280, 720)
    desktop = browser.execute(
        """
        const screen = document.querySelector('#device-screen');
        const rect = screen.getBoundingClientRect();
        return {
          logicalWidth: screen.offsetWidth,
          logicalHeight: screen.offsetHeight,
          renderedWidth: Math.round(rect.width),
          renderedHeight: Math.round(rect.height),
          internalHorizontalOverflow: screen.scrollWidth > screen.clientWidth,
          internalVerticalOverflow: screen.scrollHeight > screen.clientHeight,
        };
        """
    )
    assert desktop["logicalWidth"] == desktop["logicalHeight"] == 480
    assert desktop["renderedWidth"] == desktop["renderedHeight"]
    assert desktop["renderedWidth"] >= 480
    assert desktop["internalHorizontalOverflow"] is False
    assert desktop["internalVerticalOverflow"] is False


# The page adds the picture and its text together, but the picture loads later.
GEOGRAPHY_PICTURE_LOADED = """
const image = document.querySelector('#visual .geo-picture img');
return Boolean(image && image.complete && image.naturalWidth > 0);
"""


def test_child_page_renders_geography_picture_choices_and_place_pictures(
    live_app: str, browser: _WebDriver
) -> None:
    """The geography visual kinds draw a local picture beside the named choice cards."""
    started = _post(
        live_app,
        "/api/session/start?developer=true",
        json={"learner": "geo-runtime", "lesson_type": "geography"},
    )
    visual = started["question"]["visual"]
    assert visual["kind"] == "picture_choice"
    browser.set_viewport(1280, 720)
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return document.querySelectorAll('#visual .geo-choices li').length >= 2"
    )
    browser.wait_until(GEOGRAPHY_PICTURE_LOADED)
    rendered = browser.execute(
        """
        const image = document.querySelector('#visual .geo-picture img');
        const cards = [...document.querySelectorAll('#visual .geo-choices li')].map((item) => item.textContent);
        return {
          geography: document.querySelector('#visual').classList.contains('geography'),
          source: image ? image.getAttribute('src') : null,
          loaded: image ? image.complete && image.naturalWidth > 0 : false,
          cards,
          skill: document.querySelector('#skill').textContent,
          inputMode: document.querySelector('#answer').inputMode,
          horizontalOverflow: document.body.scrollWidth > innerWidth,
        };
        """
    )
    assert rendered["geography"] is True
    assert rendered["source"] == f"/static/geography/{visual['picture']}." + ("jpg" if visual["picture"].startswith("landmark-") else "png")
    assert rendered["loaded"] is True
    assert rendered["cards"] == visual["choices"]
    assert rendered["skill"] == started["question"]["skill"].replace("_", " ")
    assert rendered["inputMode"] == "text"
    assert rendered["horizontalOverflow"] is False

    # A spoken capital-naming question shows the outline or flag beside the place name.
    learner = httpx.get(f"{live_app}/api/parent/profiles", timeout=5).json()["profiles"]
    learner_id = next(item["id"] for item in learner if item["slug"] == "geo-runtime")
    _post(live_app, "/api/session/stop")
    httpx.put(
        f"{live_app}/api/parent/learners/{learner_id}/curriculum",
        json={
            "enabled_lessons": ["math", "phonics", "geography", "asl", "mixed"],
            "default_lesson": "geography",
            "mixed": {"math_items": 1, "phonics_items": 1, "geography_items": 1, "asl_items": 1, "review_items": 0, "breaks_after": []},
            "geography": {"naming": True},
        },
        timeout=5,
    ).raise_for_status()
    for _ in range(40):
        state = _post(live_app, "/api/session/start?developer=true", json={"learner": "geo-runtime", "lesson_type": "geography"})
        if state["question"]["visual"]["kind"] == "place_picture":
            break
        while state["question"]["visual"]["kind"] != "place_picture" and state["state"] == "WAITING_FOR_ANSWER":
            state = _post(live_app, "/api/control/skip")
            if state["question"] and state["question"]["visual"]["kind"] == "place_picture":
                break
        if state["question"]["visual"]["kind"] == "place_picture":
            break
    assert state["question"]["visual"]["kind"] == "place_picture"
    browser.navigate(f"{live_app}/child")
    browser.wait_until(
        "return (document.querySelector('#visual .geo-name')?.textContent || '').length > 0"
    )
    browser.wait_until(GEOGRAPHY_PICTURE_LOADED)
    naming = browser.execute(
        """
        const image = document.querySelector('#visual .geo-picture img');
        return {
          name: document.querySelector('#visual .geo-name').textContent,
          loaded: image ? image.complete && image.naturalWidth > 0 : false,
          cards: document.querySelectorAll('#visual .geo-choices li').length,
        };
        """
    )
    assert naming == {"name": state["question"]["visual"]["name"], "loaded": True, "cards": 0}
    _post(live_app, "/api/session/stop")
