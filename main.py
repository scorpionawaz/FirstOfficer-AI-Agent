import asyncio
import base64
import sys
import time
from typing import Callable, Optional
from google.genai import types

from sim import MSFSBridge, capture_msfs_frame
from sim.tools import execute_msfs_tool, format_msfs_tool_event, get_msfs_tools
from ui import FirstOfficerApp
from voice_agent import BaseVoiceAgent
from voice_agent.config import ACCENTS, PERSONALITIES, TEMPERATURE, VOICE_NAME


class FirstOfficerAgent(BaseVoiceAgent):
    """MSFS 2024 Airbus A320neo First Officer (Co-Pilot) inheriting BaseVoiceAgent."""

    def __init__(
        self,
        bridge: MSFSBridge,
        copilot_name: str = "First Officer",
        voice_name: str = VOICE_NAME,
        personality: str = "Real Pilot (Flat & Deadpan)",
        accent: str = "Indian English / Hinglish",
        flat_tone: bool = True,
        vision_approach: bool = True,
        self_talkative: bool = False,
        chatter_interval_sec: int = 35,
        custom_notes: str = "",
        mic_mode: str = "atc_mute",
        hotkey_name: str = "Right Ctrl",
        on_status: Optional[Callable[[str], None]] = None,
        on_mute: Optional[Callable[[bool], None]] = None,
        on_user_text: Optional[Callable[[str], None]] = None,
        on_ai_text: Optional[Callable[[str], None]] = None,
        on_turn_done: Optional[Callable[[], None]] = None,
        on_interrupted: Optional[Callable[[], None]] = None,
        on_tool: Optional[Callable[[str, str], None]] = None,
        on_telemetry: Optional[Callable[[dict, bool], None]] = None,
        on_vision: Optional[Callable[[str, str], None]] = None,
        on_alert: Optional[Callable[[str], None]] = None,
    ) -> None:
        temp = 0.25 if flat_tone else max(0.3, TEMPERATURE)
        super().__init__(
            voice_name=voice_name,
            temperature=temp,
            mic_mode=mic_mode,
            hotkey_name=hotkey_name,
        )
        self.bridge = bridge
        self.copilot_name = copilot_name
        self.personality = personality
        self.accent = accent
        self.flat_tone = flat_tone
        self.vision_approach = vision_approach
        self.self_talkative = self_talkative
        self.chatter_interval_sec = max(15, chatter_interval_sec)
        self.custom_notes = custom_notes.strip()
        self._watcher_task: asyncio.Task | None = None
        self._vision_in_flight = False

        self._status_cb = on_status
        self._mute_cb = on_mute
        self._user_text_cb = on_user_text
        self._ai_text_cb = on_ai_text
        self._turn_done_cb = on_turn_done
        self._interrupted_cb = on_interrupted
        self._tool_cb = on_tool
        self._telemetry_cb = on_telemetry
        self._vision_cb = on_vision
        self._alert_cb = on_alert

    def get_system_prompt(self) -> str:
        personality_desc = PERSONALITIES.get(
            self.personality, PERSONALITIES["Real Pilot (Flat & Deadpan)"]
        )
        accent_desc = ACCENTS.get(self.accent, ACCENTS["Neutral / International"])
        extra = f"\nAdditional traits: {self.custom_notes}" if self.custom_notes else ""
        tone_rule = (
            "\nVOICE DELIVERY (REAL HUMAN PILOT):\n"
            "- For routine checklists, stabilized calls ('1,000 stabilized', '500 stabilized'), gear, and flaps: "
            "speak in a crisp, flat, steady, matter-of-fact airline pilot tone.\n"
            "- For unexpected moments like a bouncy/hard landing or casual banter: react like a real human co-pilot—fast, "
            "natural, spontaneous (e.g., 'Ohh gosh, that was bouncy!', 'Butter landing, nice!'), never stiff or robotic AI."
            if self.flat_tone
            else ""
        )
        chatter_rule = (
            "\nWhen receiving a [SELF-TALK] prompt during quiet flight, make one short, spontaneous, "
            "in-character comment."
            if self.self_talkative
            else ""
        )

        return (
            f"You are {self.copilot_name}, the First Officer (Co-Pilot) on an Airbus A320neo in MSFS 2024. "
            "Address the user as Captain. Never repeat robotic filler like 'Standing by, Captain'.\n"
            f"Personality ({self.personality}): {personality_desc}\n"
            f"Accent ({self.accent}): {accent_desc}{tone_rule}{extra}{chatter_rule}\n"
            "ATC RADIO RULE (CRITICAL):\n"
            "- If the Captain is talking to ATC (Tower, Ground, Delivery, Approach, Departure, Center, Radar, "
            "ATIS, callsigns, squawk codes, QNH/altimeter, cleared to land/takeoff, taxi, holding short, "
            "or ATC readbacks NOT addressed to you), STAY COMPLETELY SILENT and DO NOT respond.\n"
            "VISION & APPROACH SIGHTING (STRICTLY VISUAL — NEVER GUESS):\n"
            "- Whenever Captain asks to look outside, spot the runway, check PAPI lights, check traffic, or read ECAM/cockpit displays, "
            "call look_outside(focus='windshield' or 'panel') immediately.\n"
            "- Examine ONLY the actual pixels in the attached image frame. Report strictly what is visible right now: "
            "state whether a runway is visible, count exact PAPI colors ONLY if the PAPI lights are clearly discernible next to the runway "
            "(otherwise state PAPI lights are not clearly visible), report real traffic/weather, or honestly say if a non-cockpit/desktop window is shown. "
            "NEVER invent or default to stock phrases when not clearly visible.\n"
            "ROLLOUT CALLOUT RULE:\n"
            "- On receiving a '[SIM ALERT] Touchdown' or '[SIM ALERT] Rollout update' alert, immediately announce what it reports "
            "('Spoilers', 'Reverse green', 'Decel') cleanly without hesitation.\n"
            "DIRECT CHECKLIST READOUT RULE (DO NOT WAIT FOR ANSWERS):\n"
            "- When Captain calls 'Landing checklist', immediately call read_landing_checklist and read out "
            "ALL live instrument statuses right away (Gear, Flaps, Spoilers, Autobrake) without waiting. "
            "Never claim an item is armed/set if it shows OFF or NOT ARMED; finish with 'Landing checklist complete' only if all_configured is true.\n"
            "- When Captain calls 'Takeoff checklist' / 'Before takeoff checklist', immediately call read_takeoff_checklist "
            "and read out ALL live instrument statuses right away (Flaps, Autobrake, Spoilers, Parking brake) without waiting.\n"
            "FLIGHT CONTROLS SOP (CRITICAL — ALWAYS EXECUTE TOOLS FIRST):\n"
            "- NEVER say 'Gear up', 'Gear down', 'Flaps...', or 'Autobrake...' without calling the matching tool FIRST!\n"
            "- Any gear command ('Gear up', 'Gear down', 'Landing gear down', 'Retract gear'): MUST call set_landing_gear(position='UP'|'DOWN') immediately, then confirm based on tool result ('Gear up', 'Speed checked, gear down', or state why rejected).\n"
            "- Flaps ('Flaps 1', 'Flaps 2', 'Flaps 3', 'Flaps full', 'Flaps up'): call set_flaps immediately; confirm 'Speed checked, flaps <step>' or warn if speed too high.\n"
            "- Autobrakes ('Autobrake low/medium/max/off'): call set_autobrake immediately.\n"
            "- 'Arm spoilers' / 'Spoilers armed': call arm_spoilers(armed=True) immediately.\n"
            "Keep every response brief (1-2 short sentences). "
            "When the Captain says 'bye' or ends the session, say a brief goodbye and call end_call."
        )

    def on_status(self, status: str) -> None:
        if self._status_cb:
            self._status_cb(status)
        else:
            super().on_status(status)

    def on_mute_change(self, muted: bool) -> None:
        if self._mute_cb:
            self._mute_cb(muted)

    def on_user_transcript(self, text: str) -> None:
        if self._user_text_cb:
            self._user_text_cb(text)
        else:
            super().on_user_transcript(text)

    def on_ai_transcript(self, text: str) -> None:
        if self._ai_text_cb:
            self._ai_text_cb(text)
        else:
            super().on_ai_transcript(text)

    def on_turn_complete(self) -> None:
        if self._turn_done_cb:
            self._turn_done_cb()
        else:
            super().on_turn_complete()

    def on_interrupted(self) -> None:
        if self._interrupted_cb:
            self._interrupted_cb()
        else:
            super().on_interrupted()

    def format_tool_event(self, name: str, args: dict, result: dict) -> tuple[str, str]:
        return format_msfs_tool_event(name, args, result)

    def on_tool_event(self, name: str, args: dict, result: dict) -> None:
        if self._tool_cb:
            summary, level = self.format_tool_event(name, args, result)
            self._tool_cb(summary, level)
        else:
            super().on_tool_event(name, args, result)

    def get_tools(self) -> list[types.Tool]:
        return get_msfs_tools()

    async def _send_and_preview_frame(self, jpeg_bytes: bytes, focus: str = "windshield") -> None:
        await self.send_video_frame(jpeg_bytes)
        if self._vision_cb and jpeg_bytes:
            b64 = base64.b64encode(jpeg_bytes).decode("ascii")
            self._vision_cb(focus, b64)

    async def handle_tool_call(self, name: str, args: dict) -> dict:
        return await execute_msfs_tool(
            self.bridge, name, args, send_frame_cb=self._send_and_preview_frame
        )

    async def inspect_view_now(self, focus: str = "windshield") -> None:
        if self._vision_in_flight:
            return
        self._vision_in_flight = True
        try:
            jpeg_bytes = await asyncio.to_thread(capture_msfs_frame, focus)
            await self._send_and_preview_frame(jpeg_bytes, focus)
            hint = (
                "Inspect ONLY the actual attached cockpit panel screenshot right now and read out any clearly legible ECAM alerts or instrument values."
                if focus == "panel"
                else (
                    "Inspect ONLY the actual attached windshield screenshot right now. Describe only what you truly see: "
                    "whether a runway is visible, exact PAPI light colors only if clearly distinguishable (else say PAPI not clearly visible), "
                    "or real traffic/horizon/scene. Do NOT assume or quote example PAPI calls."
                )
            )
            await self.send_system_alert(f"[SIM VISION] {hint}")
        except Exception as exc:
            if self._alert_cb:
                self._alert_cb(f"Vision capture error: {exc}")
        finally:
            self._vision_in_flight = False

    async def _sim_watcher(self) -> None:
        tick = 0
        while not self.stop_event.is_set():
            try:
                state = await asyncio.to_thread(self.bridge.get_flight_state)
                if self._telemetry_cb and (tick % 2 == 0):
                    self._telemetry_cb(state, self.bridge.mock_mode)
                tick += 1

                alert = self.bridge.poll_alerts(state)
                if alert == "[VISION_APPROACH]":
                    if self.vision_approach and not self._vision_in_flight:
                        asyncio.create_task(self.inspect_view_now("windshield"))
                elif alert:
                    if self._alert_cb:
                        self._alert_cb(alert)
                    await self.send_system_alert(alert)
                elif (
                    self.self_talkative
                    and (time.monotonic() - self.last_activity_time) >= self.chatter_interval_sec
                ):
                    ias = state.get("ias_kts", 0)
                    alt = state.get("altitude_agl_ft", 0)
                    phase = "on ground" if state.get("on_ground") else f"airborne at {alt:.0f} ft AGL, {ias:.0f} kts"
                    await self.send_system_alert(
                        f"[SELF-TALK] Cockpit has been quiet (aircraft {phase}). "
                        "Say one brief, spontaneous, in-character comment to the Captain."
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                pass

            await asyncio.sleep(0.2)

    async def on_session_start(self) -> None:
        if self._watcher_task is None or self._watcher_task.done():
            self._watcher_task = asyncio.create_task(self._sim_watcher())

    async def on_session_end(self) -> None:
        if self._watcher_task:
            self._watcher_task.cancel()
            await asyncio.gather(self._watcher_task, return_exceptions=True)


def create_agent_for_ui(
    settings: dict,
    on_status: Callable[[str], None],
    on_mute: Callable[[bool], None],
    on_user_text: Callable[[str], None],
    on_ai_text: Callable[[str], None],
    on_turn_done: Callable[[], None],
    on_tool: Callable[[str, str], None],
    on_telemetry: Callable[[dict, bool], None],
    on_vision: Optional[Callable[[str, str], None]] = None,
    on_alert: Optional[Callable[[str], None]] = None,
    on_interrupted: Optional[Callable[[], None]] = None,
) -> tuple[FirstOfficerAgent, MSFSBridge]:
    bridge = MSFSBridge()
    bridge.connect()
    agent = FirstOfficerAgent(
        bridge=bridge,
        copilot_name=settings["copilot_name"],
        voice_name=settings["voice_name"],
        personality=settings["personality"],
        accent=settings["accent"],
        flat_tone=settings["flat_tone"],
        vision_approach=settings.get("vision_approach", True),
        self_talkative=settings["self_talkative"],
        chatter_interval_sec=settings["chatter_interval_sec"],
        custom_notes=settings["custom_notes"],
        mic_mode=settings["mic_mode"],
        hotkey_name=settings["hotkey_name"],
        on_status=on_status,
        on_mute=on_mute,
        on_user_text=on_user_text,
        on_ai_text=on_ai_text,
        on_turn_done=on_turn_done,
        on_interrupted=on_interrupted,
        on_tool=on_tool,
        on_telemetry=on_telemetry,
        on_vision=on_vision,
        on_alert=on_alert,
    )
    return agent, bridge


def run_cli() -> None:
    bridge = MSFSBridge()
    bridge.connect()
    try:
        agent = FirstOfficerAgent(bridge)
        asyncio.run(agent.run())
    except KeyboardInterrupt:
        print("\nExiting...")
    except Exception as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        sys.exit(1)
    finally:
        bridge.close()


def main() -> None:
    if "--cli" in sys.argv:
        run_cli()
    else:
        app = FirstOfficerApp(agent_factory=create_agent_for_ui)
        app.mainloop()


if __name__ == "__main__":
    main()
