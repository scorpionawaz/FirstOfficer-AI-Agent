import asyncio
import json
import pkgutil
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

import sounddevice as sd
import webview

from voice_agent.config import (
    ACCENTS,
    FEMALE_VOICES,
    HOTKEY_VK_CODES,
    MALE_VOICES,
    PERSONALITIES,
    PROFILE_PATH,
    SETTINGS_PATH,
    VOICE_NAME,
    has_valid_api_key,
    load_app_settings,
    save_app_settings,
)


def _list_input_mics() -> list[dict]:
    mics: list[dict] = [{"index": None, "label": "System Default Microphone"}]
    try:
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] > 0:
                mics.append({"index": idx, "label": f"[{idx}] {dev['name']}"})
    except Exception:
        pass
    return mics


def _load_html_asset() -> str:
    if not getattr(sys, "frozen", False):
        disk_path = Path(__file__).resolve().parent / "web" / "index.html"
        if disk_path.exists():
            return disk_path.read_text(encoding="utf-8")
    raw = pkgutil.get_data("ui", "web/index.html")
    if raw is not None:
        return raw.decode("utf-8")
    raise FileNotFoundError("Missing ui/web/index.html asset")


class CockpitBridgeAPI:
    """JS-Python bridge exposed to Edge WebView2."""

    def __init__(self, agent_factory: Callable[..., object]) -> None:
        self.agent_factory = agent_factory
        self._window: Optional[webview.Window] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._agent = None
        self._bridge = None
        self._running = False
        self._closing = False
        self._stop_requested = False
        self._session_lock = threading.Lock()
        self._manual_muted = False
        self._mics = _list_input_mics()
        self._copilot_name = "Aarav"

    def attach_window(self, window: webview.Window) -> None:
        self._window = window

    def _eval(self, js_expr: str) -> None:
        if self._window is not None and not self._closing:
            try:
                self._window.evaluate_js(js_expr)
            except Exception:
                pass

    def _load_profile(self) -> dict:
        default = {
            "copilot_name": "Aarav",
            "gender": "Male",
            "voice_name": VOICE_NAME if VOICE_NAME in MALE_VOICES else "Alnilam",
            "personality": "Real Pilot (Flat & Deadpan)",
            "accent": "Indian English / Hinglish",
            "flat_tone": True,
            "vision_approach": True,
            "self_talkative": False,
            "chatter_interval_sec": 35,
            "custom_notes": "",
            "mic_label": "System Default Microphone",
            "mic_mode": "atc_mute",
            "hotkey_name": "Right Ctrl",
        }
        if PROFILE_PATH.exists():
            try:
                default.update(json.loads(PROFILE_PATH.read_text(encoding="utf-8")))
            except Exception:
                pass
        return default

    def _save_profile(self, settings: dict) -> None:
        try:
            PROFILE_PATH.write_text(json.dumps(settings, indent=2), encoding="utf-8")
        except Exception:
            pass

    def get_init_data(self) -> dict:
        return {
            "profile": self._load_profile(),
            "female_voices": FEMALE_VOICES,
            "male_voices": MALE_VOICES,
            "personalities": list(PERSONALITIES.keys()),
            "accents": list(ACCENTS.keys()),
            "mics": self._mics,
            "hotkeys": list(HOTKEY_VK_CODES.keys()),
            "has_api_key": has_valid_api_key(),
            "settings_path": str(SETTINGS_PATH),
        }

    def get_app_settings(self) -> dict:
        return load_app_settings()

    def save_app_settings(self, api_key: str, model: str) -> dict:
        cleaned = (api_key or "").strip()
        if not cleaned or cleaned == "your_gemini_api_key_here":
            return {"ok": False, "error": "Please enter a valid Gemini API Key."}
        save_app_settings(cleaned, (model or "").strip() or None)
        self._eval(
            f"window.__fo.addLog('sys', 'SYSTEM', {json.dumps('API Key & model saved.')})"
        )
        return {"ok": True}

    def set_manual_mute(self, muted: bool) -> dict:
        self._manual_muted = bool(muted)
        if self._agent:
            self._agent.set_manual_mute(self._manual_muted)
        self._eval(f"window.__fo.setMute({json.dumps(self._manual_muted)})")
        return {"muted": self._manual_muted}

    def start_session(self, settings: dict) -> dict:
        with self._session_lock:
            if self._running or self._closing:
                return {"ok": True}
            if self._worker_thread is not None and self._worker_thread.is_alive():
                return {"ok": False, "error": "Session is still closing, retry in a moment."}
            if not has_valid_api_key():
                self._eval(
                    f"window.__fo.addLog('sys', 'SETUP', {json.dumps('Configure Gemini API Key first.')})"
                )
                return {"ok": False, "needs_api_key": True}

            mic_label = settings.get("mic_label", "")
            mic_index = next((m["index"] for m in self._mics if m["label"] == mic_label), None)
            settings["mic_index"] = mic_index
            self._save_profile(settings)

            self._copilot_name = settings.get("copilot_name") or "First Officer"
            self._running = True
            self._stop_requested = False
            label = f"{self._copilot_name} • {settings.get('voice_name')} ({settings.get('personality')})"
            self._eval(f"window.__fo.setRunning(true, {json.dumps(label)})")
            self._eval(
                f"window.__fo.addLog('sys', 'SYSTEM', {json.dumps(f'Connecting {label}...')})"
            )

            def _worker() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                try:
                    agent, bridge = self.agent_factory(
                        settings=settings,
                        on_status=lambda s: self._eval(f"window.__fo.setStatus({json.dumps(s)})"),
                        on_mute=lambda m: self._eval(f"window.__fo.setMute({json.dumps(bool(m))})"),
                        on_user_text=lambda t: self._eval(
                            f"window.__fo.addLog('captain', 'Captain', {json.dumps(t)})"
                        ),
                        on_ai_text=lambda t: self._eval(
                            f"window.__fo.appendAi({json.dumps(self._copilot_name)}, {json.dumps(t)})"
                        ),
                        on_turn_done=lambda: self._eval("window.__fo.endAiTurn()"),
                        on_interrupted=lambda: self._eval("window.__fo.endAiTurn()"),
                        on_tool=lambda summary, level: self._eval(
                            f"window.__fo.addLog({json.dumps('tool-err' if level == 'error' else ('tool-warn' if level == 'warn' else 'tool'))}, 'ACTION', {json.dumps(summary)})"
                        ),
                        on_telemetry=lambda st, mk: self._eval(
                            f"window.__fo.setTelemetry({json.dumps(st)}, {json.dumps(bool(mk))})"
                        ),
                        on_vision=lambda focus, b64: self._eval(
                            f"window.__fo.addVision({json.dumps(focus)}, {json.dumps(b64)})"
                        ),
                        on_alert=lambda msg: self._eval(
                            f"window.__fo.addLog('sys', 'SIM', {json.dumps(msg)})"
                        ),
                    )
                    agent.set_manual_mute(self._manual_muted)
                    self._agent = agent
                    self._bridge = bridge
                    if not self._stop_requested and not self._closing:
                        loop.run_until_complete(agent.run(mic_index=mic_index))
                except Exception as exc:
                    self._eval(
                        f"window.__fo.addLog('sys', 'ERROR', {json.dumps(str(exc))})"
                    )
                finally:
                    if self._bridge is not None:
                        self._bridge.close()
                        self._bridge = None
                    self._agent = None
                    self._loop = None
                    loop.close()
                    self._running = False
                    self._eval("window.__fo.setRunning(false, 'Ready')")
                    self._eval("window.__fo.setStatus('Offline')")

            self._worker_thread = threading.Thread(target=_worker, daemon=True)
            self._worker_thread.start()
            return {"ok": True}

    def stop_session(self) -> dict:
        self._stop_requested = True
        if self._agent and self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._agent.stop)
        return {"ok": True}

    def send_user_text(self, text: str) -> dict:
        if not self._running or not self._agent or not self._loop:
            self._eval(
                f"window.__fo.addLog('sys', 'INFO', {json.dumps('Start Co-Pilot session first.')})"
            )
            return {"ok": False}
        self._eval(f"window.__fo.addLog('captain', 'Captain', {json.dumps(text)})")
        asyncio.run_coroutine_threadsafe(self._agent.send_user_text(text), self._loop)
        return {"ok": True}

    def trigger_vision(self, focus: str = "windshield") -> dict:
        if not self._running or not self._agent or not self._loop:
            self._eval(
                f"window.__fo.addLog('sys', 'INFO', {json.dumps('Start Co-Pilot session first.')})"
            )
            return {"ok": False}
        self._eval(
            f"window.__fo.addLog('sys', 'VISION', {json.dumps(f'Capturing {focus} view...')})"
        )
        asyncio.run_coroutine_threadsafe(self._agent.inspect_view_now(focus), self._loop)
        return {"ok": True}

    def on_closing(self) -> None:
        self._closing = True
        self.stop_session()


class FirstOfficerApp:
    """Native Edge WebView2 application wrapper (zero Tkinter)."""

    def __init__(self, agent_factory: Callable[..., object]) -> None:
        self.api = CockpitBridgeAPI(agent_factory=agent_factory)
        self.window = webview.create_window(
            title="First Officer • A320neo Co-Pilot",
            html=_load_html_asset(),
            js_api=self.api,
            width=1160,
            height=800,
            min_size=(980, 700),
            background_color="#060911",
        )
        self.api.attach_window(self.window)
        self.window.events.closing += self.api.on_closing

    def mainloop(self) -> None:
        from voice_agent.config import get_app_dir
        base = Path(getattr(sys, "_MEIPASS", get_app_dir()))
        icon_file = base / "assets" / "first_officer.ico"
        icon_arg = str(icon_file) if icon_file.exists() else None
        webview.start(gui="edgechromium", debug=False, icon=icon_arg)
