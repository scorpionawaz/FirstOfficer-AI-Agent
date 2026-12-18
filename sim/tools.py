import asyncio
from typing import Awaitable, Callable, Optional
from google.genai import types

from voice_agent.tools import agent_tools as base_tools
from .msfs_bridge import MSFSBridge
from .vision import capture_msfs_frame

MSFS_TOOL_DECLARATIONS = [
    types.FunctionDeclaration(
        name="get_flight_state",
        description="Reads current A320neo airspeed (IAS), heading, altitude AGL, vertical speed, g-force, flaps step, gear, autobrake, spoilers, and parking brake.",
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="look_outside",
        description=(
            "Captures a live visual frame from the MSFS 2024 cockpit/windshield so the First Officer can see "
            "the runway, PAPI lights (white/red glide slope), outside traffic, or cockpit ECAM/PFD displays on demand. "
            "Call whenever the Captain asks to look outside, spot the runway/PAPI/traffic, or read a cockpit screen."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "focus": types.Schema(
                    type=types.Type.STRING,
                    description="Region to inspect: 'windshield' (runway, PAPI, traffic), 'panel' (PFD, ND, ECAM, MCDU), or 'full'.",
                )
            },
        ),
    ),
    types.FunctionDeclaration(
        name="read_landing_checklist",
        description=(
            "Immediately reads all live landing instrument statuses (gear, flaps, spoilers, autobrake, speed, missing items) "
            "from MSFS so the First Officer can announce the exact status right away without waiting."
        ),
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="read_takeoff_checklist",
        description=(
            "Immediately reads all live takeoff instrument statuses (flaps, autobrake, spoilers, parking brake, missing items) "
            "from MSFS so the First Officer can announce the exact status right away without waiting."
        ),
        parameters=types.Schema(type=types.Type.OBJECT, properties={}),
    ),
    types.FunctionDeclaration(
        name="set_landing_gear",
        description=(
            "MANDATORY tool to raise or lower the A320neo landing gear. "
            "Whenever the Captain says 'gear up', 'gear down', 'retract gear', 'lower gear', or 'landing gear', "
            "you MUST call this tool BEFORE replying."
        ),
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "position": types.Schema(
                    type=types.Type.STRING,
                    description="Target gear position: 'UP' or 'DOWN'.",
                    enum=["UP", "DOWN"],
                )
            },
            required=["position"],
        ),
    ),
    types.FunctionDeclaration(
        name="set_flaps",
        description="Sets A320neo flaps step (0=UP, 1, 2, 3, 4=FULL) after checking VFE speed limits.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "step": types.Schema(
                    type=types.Type.INTEGER,
                    description="Flaps detent: 0 (UP), 1, 2, 3, or 4 (FULL).",
                )
            },
            required=["step"],
        ),
    ),
    types.FunctionDeclaration(
        name="set_autobrake",
        description="Sets A320neo autobrake mode: OFF, LO, MED, or MAX.",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "mode": types.Schema(
                    type=types.Type.STRING,
                    description="Autobrake mode: 'OFF', 'LO', 'MED', or 'MAX'.",
                )
            },
            required=["mode"],
        ),
    ),
    types.FunctionDeclaration(
        name="arm_spoilers",
        description="Arms or disarms the A320neo ground spoilers (blue/armed for takeoff or landing).",
        parameters=types.Schema(
            type=types.Type.OBJECT,
            properties={
                "armed": types.Schema(
                    type=types.Type.BOOLEAN,
                    description="True to arm spoilers, False to disarm.",
                )
            },
            required=["armed"],
        ),
    ),
]


def get_msfs_tools() -> list[types.Tool]:
    """Returns combined base agent tools and MSFS A320neo tools."""
    return [
        types.Tool(
            function_declarations=[
                *base_tools[0].function_declarations,
                *MSFS_TOOL_DECLARATIONS,
            ]
        )
    ]


async def execute_msfs_tool(
    bridge: MSFSBridge,
    name: str,
    args: dict,
    send_frame_cb: Optional[Callable[[bytes, str], Awaitable[None]]] = None,
) -> dict:
    """Executes an MSFS tool call against the SimConnect bridge or vision module."""
    if name == "get_flight_state":
        return await asyncio.to_thread(bridge.get_flight_state)
    if name == "look_outside":
        focus = str(args.get("focus") or "windshield")
        jpeg_bytes = await asyncio.to_thread(capture_msfs_frame, focus)
        if send_frame_cb is not None:
            await send_frame_cb(jpeg_bytes, focus)
        return {
            "status": "frame_captured",
            "focus": focus,
            "instruction": (
                "Analyze ONLY the actual pixels in the attached live screenshot right now. "
                "Describe genuinely what you observe: if inspecting the windshield, state whether a runway is visible "
                "and count exact PAPI light colors ONLY if the PAPI light bar is clearly visible next to the runway "
                "(otherwise explicitly say PAPI lights are not clearly visible), plus any real traffic or weather/horizon seen. "
                "If inspecting the panel, read only clearly legible instrument or ECAM values. "
                "If the image shows desktop/app windows instead of a cockpit view, say so honestly. "
                "NEVER invent or default to standard callouts that you cannot visually verify in this frame."
            ),
        }
    if name == "read_landing_checklist":
        return await asyncio.to_thread(bridge.get_landing_status)
    if name == "read_takeoff_checklist":
        return await asyncio.to_thread(bridge.get_takeoff_status)
    if name == "set_landing_gear":
        return await asyncio.to_thread(bridge.set_landing_gear, args.get("position", ""))
    if name == "set_flaps":
        return await asyncio.to_thread(bridge.set_flaps, int(args.get("step", 0)))
    if name == "set_autobrake":
        return await asyncio.to_thread(bridge.set_autobrake, args.get("mode", "MED"))
    if name == "arm_spoilers":
        return await asyncio.to_thread(bridge.arm_spoilers, bool(args.get("armed", True)))
    return {"error": f"Unknown tool: {name}"}


def format_msfs_tool_event(name: str, args: dict, result: dict) -> tuple[str, str]:
    """Converts any MSFS tool execution into clean plain-English text and severity ('ok'|'warn'|'error')."""
    if not isinstance(result, dict):
        return f"{name.replace('_', ' ').title()}: {result}", "ok"

    status = str(result.get("status", "ok")).lower()
    level = "error" if status in ("error", "rejected") else ("warn" if status == "unverified" else "ok")

    if name == "set_landing_gear":
        pos = str(args.get("position") or result.get("gear") or "").upper()
        if status == "success":
            return f"Landing Gear set to {pos}", "ok"
        if status == "unverified":
            return f"Landing Gear {pos} command sent (verify lever position)", "warn"
        return f"Landing Gear {pos} — {result.get('message', 'Command rejected')}", "error"

    if name == "set_flaps":
        step_raw = args.get("step", result.get("flaps_step", ""))
        step_label = {"0": "UP", "4": "FULL"}.get(str(step_raw), str(step_raw))
        if status == "success":
            return f"Flaps set to {step_label}", "ok"
        return f"Flaps {step_label} — {result.get('message', 'Command rejected')}", "error"

    if name == "set_autobrake":
        mode = str(result.get("autobrake") or args.get("mode") or "").upper()
        if status == "success":
            return f"Autobrake set to {mode}", "ok"
        if status == "unverified":
            return f"Autobrake {mode} command sent (verify on pedestal)", "warn"
        return f"Autobrake — {result.get('message', 'Failed')}", "error"

    if name == "arm_spoilers":
        armed = bool(result.get("spoilers_armed", args.get("armed", True)))
        if status == "success":
            return "Speedbrake Spoilers Armed" if armed else "Speedbrake Spoilers Disarmed", "ok"
        return f"Spoilers — {result.get('message', 'Failed')}", "error"

    if name == "read_landing_checklist":
        if status == "error":
            return f"Landing Checklist unavailable — {result.get('message', 'Telemetry error')}", "error"
        lvl = "ok" if result.get("all_configured") else "warn"
        return (
            f"Landing Checklist — Gear {result.get('gear')}, Flaps {result.get('flaps')}, "
            f"Spoilers {result.get('spoilers')}, Autobrake {result.get('autobrake')}"
        ), lvl

    if name == "read_takeoff_checklist":
        if status == "error":
            return f"Takeoff Checklist unavailable — {result.get('message', 'Telemetry error')}", "error"
        lvl = "ok" if result.get("all_configured") else "warn"
        return (
            f"Takeoff Checklist — Flaps {result.get('flaps')}, Autobrake {result.get('autobrake')}, "
            f"Spoilers {result.get('spoilers')}, Parking Brake {result.get('parking_brake')}"
        ), lvl

    if name == "get_flight_state":
        if status == "error":
            return f"Telemetry unavailable — {result.get('message', 'Waiting for SimConnect')}", "error"
        return (
            f"Checked Live Telemetry — {result.get('ias_kts', 0):.0f} kts IAS, "
            f"{result.get('altitude_agl_ft', 0):.0f} ft AGL, {result.get('vertical_speed_fpm', 0):.0f} fpm"
        ), "ok"

    if name == "look_outside":
        focus = str(result.get("focus") or args.get("focus") or "windshield").lower()
        target = "Cockpit Panel" if focus == "panel" else ("Windshield" if focus == "windshield" else "Full View")
        return f"Visual Scan — Captured {target} view", "ok"

    if name == "end_call":
        return "Ending Co-Pilot session", "ok"

    clean_name = name.replace("_", " ").title()
    msg = result.get("message") or result.get("error")
    return (f"{clean_name} — {msg}" if msg else f"{clean_name} completed"), level
