import math
import time
from typing import Any, Optional

try:
    from SimConnect import AircraftEvents, AircraftRequests, SimConnect
    from SimConnect.EventList import Event
    from SimConnect.RequestList import Request
    HAS_SIMCONNECT = True
except ImportError:
    HAS_SIMCONNECT = False
    Event = None  # type: ignore
    Request = None  # type: ignore


# A320neo speed limits (knots)
VFE_LIMITS = {
    0: 999,
    1: 230,
    2: 200,
    3: 185,
    4: 177,
}
VLO_GEAR_DOWN = 250
VLO_GEAR_UP = 220
VMO_OVERSPEED = 350
TOUCHDOWN_CALLOUT_DELAY_SEC = 1.0
_MISSING = object()

# Standard MSFS SimConnect AUTO_BRAKE_SWITCH_CB / SET_AUTOBRAKE_CONTROL mapping
# (canonical, standard_msfs_cb_value, inibuilds_lvar_value)
AUTOBRAKE_MODES = {
    "OFF": ("OFF", 1, 0),
    "LO": ("LO", 2, 1),
    "LOW": ("LO", 2, 1),
    "MED": ("MED", 3, 2),
    "MEDIUM": ("MED", 3, 2),
    "MAX": ("MAX", 4, 3),
    "FULL": ("MAX", 4, 3),
}
AUTOBRAKE_CB_READ_MAP = {0: "RTO", 1: "OFF", 2: "LO", 3: "MED", 4: "MAX", 5: "MAX"}
AUTOBRAKE_INI_READ_MAP = {0: "OFF", 1: "LO", 2: "MED", 3: "MAX"}


class MSFSBridge:
    """
    Lightweight MSFS 2024 SimConnect bridge for A320neo First Officer.
    Supports both iniBuilds A320neo V2 (LVARs) and standard MSFS SimVars/Events,
    with automatic MOCK fallback if MSFS is not running.
    """

    def __init__(self, alert_cooldown_sec: float = 15.0) -> None:
        self.sm = None
        self.aq = None
        self.ae = None
        self.mock_mode = False
        self.alert_cooldown_sec = alert_cooldown_sec
        self._custom_events: dict[str, Any] = {}
        self._aircraft_title = ""
        self._is_inibuilds = False
        self._lvar_autobrake = None
        self._lvar_spoilers_armed = None

        # Edge-trigger state latches
        self._last_alert_time: dict[str, float] = {}
        self._gear_reminder_sent = False
        self._takeoff_climb_armed = False
        self._in_real_flight = False
        self._was_on_ground: Optional[bool] = None
        self._touchdown_time: Optional[float] = None
        self._rollout_callout_sent = False
        self._last_airborne_vs = 0.0
        self._touchdown_vs = 0.0
        self._max_touchdown_g = 1.0
        self._bounce_count = 0
        self._in_post_touchdown_bounce = False
        self._gate_1000_done = False
        self._gate_500_done = False
        self._approach_vision_done = False
        self._prev_alt_agl: Optional[float] = None
        self._above_1000_ticks = 0
        self._below_1000_ticks = 0
        self._above_500_ticks = 0
        self._below_500_ticks = 0
        self._airborne_above_80_ticks = 0
        self._prev_state_time: Optional[float] = None
        self._prev_gs_kts: Optional[float] = None
        self._rollout_spoilers_seen = False
        self._rollout_rev_seen = False
        self._rollout_decel_seen = False
        self._rollout_spoilers_called = False
        self._rollout_rev_called = False
        self._rollout_decel_called = False
        self._last_rollout_alert_time = 0.0
        self._last_good_state: dict[str, Any] = {}

        # Mock state for offline testing
        self._mock_state = {
            "ias_kts": 145.0,
            "ground_speed_kts": 145.0,
            "heading_deg": 270.0,
            "altitude_agl_ft": 1200.0,
            "vertical_speed_fpm": 1500.0,
            "g_force": 1.0,
            "flaps_index": 1,
            "gear_down": True,
            "on_ground": False,
            "autobrake": "OFF",
            "spoilers_armed": False,
            "spoilers_deployed": False,
            "reverse_green": False,
            "decel": False,
            "parking_brake": False,
        }

    def connect(self) -> None:
        if not HAS_SIMCONNECT:
            self.mock_mode = True
            print("[SimConnect] Package not installed. Running in MOCK mode.")
            return

        try:
            self.sm = SimConnect()
            self.aq = AircraftRequests(self.sm, _time=100)
            self.ae = AircraftEvents(self.sm)
            self.mock_mode = False

            raw_title = self._safe_get("TITLE", b"")
            if isinstance(raw_title, bytes):
                self._aircraft_title = raw_title.decode("utf-8", errors="ignore").strip("\x00 ")
            else:
                self._aircraft_title = str(raw_title or "")

            upper_title = self._aircraft_title.upper()
            self._is_inibuilds = "V2" in upper_title or "INIBUILDS" in upper_title or "INI" in upper_title

            if Request is not None:
                self._lvar_autobrake = Request(
                    (b"L:INI_AUTOBRAKE_LEVEL", b"Number"), self.sm, _time=100, _settable=True
                )
                self._lvar_spoilers_armed = Request(
                    (b"L:INI_SPOILERS_ARMED", b"Number"), self.sm, _time=100, _settable=True
                )

            print(f"[SimConnect] Connected to MSFS 2024 (Aircraft: {self._aircraft_title or 'Unknown'}).")
        except Exception as exc:
            self.mock_mode = True
            print(f"[SimConnect] MSFS not detected ({exc}). Running in MOCK mode.")

    def close(self) -> None:
        self._custom_events.clear()
        self._lvar_autobrake = None
        self._lvar_spoilers_armed = None
        if self.sm is not None:
            try:
                self.sm.exit()
            except Exception:
                pass
            self.sm = None

    def _read_simvar(self, name: str, fresh: bool = False) -> Any:
        try:
            if fresh:
                req = self.aq.find(name)
                if req is not None:
                    req.LastData = 0
            val = self.aq.get(name)
            return _MISSING if val is None else val
        except Exception:
            return _MISSING

    def _safe_get(self, name: str, default: Any = 0.0, fresh: bool = False) -> Any:
        val = self._read_simvar(name, fresh=fresh)
        return default if val is _MISSING else val

    def _read_lvar(self, req: Any, default: float = 0.0) -> float:
        if req is None:
            return default
        try:
            req.LastData = 0
            val = req.value
            return default if val is None else float(val)
        except Exception:
            return default

    def _fire_event(self, event_name: str, value: int = 0) -> None:
        event = self.ae.find(event_name)
        if event is None:
            if event_name not in self._custom_events:
                if Event is None or self.sm is None:
                    raise RuntimeError(f"SimConnect event '{event_name}' unavailable.")
                self._custom_events[event_name] = Event(event_name.encode("ascii"), self.sm)
            event = self._custom_events[event_name]
        event(value)

    def get_flight_state(self) -> dict:
        if self.mock_mode:
            return dict(self._mock_state)

        try:
            raw_ias = self._read_simvar("AIRSPEED_INDICATED")
            raw_hdg = self._read_simvar("PLANE_HEADING_DEGREES_MAGNETIC")
            raw_ra = self._read_simvar("RADIO_HEIGHT")
            if raw_ra is _MISSING:
                raw_ra = self._read_simvar("PLANE_ALT_ABOVE_GROUND")
            raw_vs = self._read_simvar("VERTICAL_SPEED")
            raw_flaps = self._read_simvar("FLAPS_HANDLE_INDEX")
            raw_gear = self._read_simvar("GEAR_HANDLE_POSITION")
            raw_ground = self._read_simvar("SIM_ON_GROUND")

            # Do NOT fabricate 0/False when SimConnect transiently drops a read
            if any(v is _MISSING for v in (raw_ias, raw_ra, raw_vs, raw_flaps, raw_gear, raw_ground)):
                if self._last_good_state:
                    stale = dict(self._last_good_state)
                    stale["_stale"] = True
                    return stale
                return {"status": "error", "message": "Waiting for valid SimConnect telemetry."}

            ias = float(raw_ias)
            hdg_rad = float(0.0 if raw_hdg is _MISSING else raw_hdg)
            alt_agl = float(raw_ra)
            vs_fpm = float(raw_vs)
            flaps_idx = int(raw_flaps)
            gear_pos = bool(raw_gear)
            on_ground = bool(raw_ground)
            spoilers_pos = float(self._safe_get("SPOILERS_HANDLE_POSITION", 0.0))
            spoilers_left = float(self._safe_get("SPOILERS_LEFT_POSITION", 0.0))
            spoilers_right = float(self._safe_get("SPOILERS_RIGHT_POSITION", 0.0))
            spoilers_deployed = max(spoilers_pos, spoilers_left, spoilers_right) > 0.1

            if self._is_inibuilds and self._lvar_autobrake is not None:
                ab_ini = int(self._read_lvar(self._lvar_autobrake, 0.0))
                autobrake_str = AUTOBRAKE_INI_READ_MAP.get(ab_ini, f"INI_{ab_ini}")
                spoilers_armed = bool(self._safe_get("SPOILERS_ARMED", False)) or bool(
                    self._read_lvar(self._lvar_spoilers_armed, 0.0)
                )
            else:
                ab_raw = int(self._safe_get("AUTO_BRAKE_SWITCH_CB", 1))
                autobrake_str = AUTOBRAKE_CB_READ_MAP.get(ab_raw, f"CB_{ab_raw}")
                spoilers_armed = bool(self._safe_get("SPOILERS_ARMED", False))

            thr1 = float(self._safe_get("GENERAL_ENG_THROTTLE_LEVER_POSITION:1", 0.0))
            thr2 = float(self._safe_get("GENERAL_ENG_THROTTLE_LEVER_POSITION:2", 0.0))
            rev1 = float(self._safe_get("TURB_ENG_REVERSE_NOZZLE_PERCENT:1", 0.0))
            rev2 = float(self._safe_get("TURB_ENG_REVERSE_NOZZLE_PERCENT:2", 0.0))
            reverse_active = thr1 < -0.01 or thr2 < -0.01 or rev1 > 0.5 or rev2 > 0.5
            parking_brake = bool(self._safe_get("BRAKE_PARKING_INDICATOR", False))
            g_force = float(self._safe_get("G_FORCE", 1.0))

            gs_kts = float(self._safe_get("GROUND_VELOCITY", ias))
            accel_z = float(self._safe_get("ACCELERATION_BODY_Z", 0.0))
            antiskid = bool(self._safe_get("ANTISKID_BRAKES_ACTIVE", False))
            brake_l = float(self._safe_get("BRAKE_LEFT_POSITION", 0.0))
            brake_r = float(self._safe_get("BRAKE_RIGHT_POSITION", 0.0))

            now = time.monotonic()
            decel_kts_s = 0.0
            if self._prev_gs_kts is not None and self._prev_state_time is not None:
                dt = now - self._prev_state_time
                if 0.05 <= dt <= 2.0:
                    decel_kts_s = (self._prev_gs_kts - gs_kts) / dt
            self._prev_gs_kts = gs_kts
            self._prev_state_time = now

            decel_active = bool(
                on_ground
                and gs_kts > 15.0
                and (
                    accel_z < -2.0
                    or decel_kts_s >= 1.2
                    or antiskid
                    or (autobrake_str != "OFF" and gs_kts > 30.0 and (brake_l > 0.05 or brake_r > 0.05))
                )
            )

            state = {
                "ias_kts": round(ias, 1),
                "ground_speed_kts": round(gs_kts, 1),
                "heading_deg": round(math.degrees(hdg_rad), 1),
                "altitude_agl_ft": round(alt_agl, 0),
                "vertical_speed_fpm": round(vs_fpm, 0),
                "g_force": round(g_force, 2),
                "flaps_index": flaps_idx,
                "gear_down": gear_pos,
                "on_ground": on_ground,
                "autobrake": autobrake_str,
                "spoilers_armed": spoilers_armed,
                "spoilers_deployed": spoilers_deployed,
                "reverse_green": reverse_active,
                "decel": decel_active,
                "parking_brake": parking_brake,
            }
            self._last_good_state = dict(state)
            return state
        except Exception as exc:
            return {"status": "error", "message": f"Failed to read flight state: {exc}"}

    def get_landing_status(self) -> dict:
        """Returns immediate live instrument status for Landing Checklist (no waiting)."""
        state = self.get_flight_state()
        if state.get("status") == "error":
            return state

        flaps_idx = int(state["flaps_index"])
        flaps_label = "FULL" if flaps_idx == 4 else ("UP" if flaps_idx == 0 else f"FLAPS {flaps_idx}")
        gear_label = "DOWN" if state["gear_down"] else "UP"
        spoilers_label = (
            "DEPLOYED"
            if state["spoilers_deployed"]
            else ("ARMED" if state["spoilers_armed"] else "NOT ARMED")
        )
        autobrake_label = str(state["autobrake"])

        missing = []
        if not state["gear_down"]:
            missing.append("gear is UP")
        if flaps_idx not in (3, 4):
            missing.append(f"flaps at {flaps_label}")
        if not state["spoilers_armed"]:
            missing.append("spoilers NOT ARMED")
        if autobrake_label == "OFF":
            missing.append("autobrake OFF")

        return {
            "checklist": "Landing",
            "gear": gear_label,
            "flaps": flaps_label,
            "spoilers": spoilers_label,
            "autobrake": autobrake_label,
            "ias_kts": state["ias_kts"],
            "altitude_agl_ft": state["altitude_agl_ft"],
            "all_configured": len(missing) == 0,
            "missing_or_off": missing,
        }

    def get_takeoff_status(self) -> dict:
        """Returns immediate live instrument status for Takeoff Checklist (no waiting)."""
        state = self.get_flight_state()
        if state.get("status") == "error":
            return state

        flaps_idx = int(state["flaps_index"])
        flaps_label = "UP (0)" if flaps_idx == 0 else ("FULL (4)" if flaps_idx == 4 else f"CONFIG {flaps_idx}")
        spoilers_label = "ARMED" if state["spoilers_armed"] else "NOT ARMED"
        autobrake_label = str(state["autobrake"])
        park_label = "SET" if state.get("parking_brake") else "RELEASED"

        missing = []
        if flaps_idx not in (1, 2, 3):
            missing.append(f"flaps {flaps_label}")
        if not state["spoilers_armed"]:
            missing.append("spoilers NOT ARMED")
        if autobrake_label not in ("MAX", "RTO"):
            missing.append(f"autobrake {autobrake_label} (not MAX)")

        return {
            "checklist": "Takeoff",
            "flaps": flaps_label,
            "autobrake": autobrake_label,
            "spoilers": spoilers_label,
            "parking_brake": park_label,
            "all_configured": len(missing) == 0,
            "missing_or_off": missing,
        }

    def set_landing_gear(self, position: str) -> dict:
        try:
            pos = position.strip().upper()
            if pos not in ("UP", "DOWN"):
                return {"status": "error", "message": "Position must be 'UP' or 'DOWN'."}

            state = self.get_flight_state()
            if state.get("status") == "error":
                return state
            ias = state["ias_kts"]

            if pos == "UP":
                if state["on_ground"]:
                    return {"status": "rejected", "message": "Cannot retract gear while on ground."}
                if ias > VLO_GEAR_UP:
                    return {
                        "status": "rejected",
                        "message": f"Speed too high ({ias} kts). Max gear retraction speed is {VLO_GEAR_UP} kts.",
                    }
            if pos == "DOWN" and ias > VLO_GEAR_DOWN:
                return {
                    "status": "rejected",
                    "message": f"Speed too high ({ias} kts). Max gear extension speed is {VLO_GEAR_DOWN} kts.",
                }

            if self.mock_mode:
                self._mock_state["gear_down"] = pos == "DOWN"
                return {"status": "success", "gear": pos, "ias_kts": ias}

            self._fire_event("GEAR_UP" if pos == "UP" else "GEAR_DOWN")
            time.sleep(0.12)
            actual = bool(self._safe_get("GEAR_HANDLE_POSITION", pos == "DOWN", fresh=True))
            want_down = pos == "DOWN"
            if actual != want_down:
                self._fire_event("GEAR_SET", 1 if want_down else 0)
                time.sleep(0.12)
                actual = bool(self._safe_get("GEAR_HANDLE_POSITION", want_down, fresh=True))

            return {
                "status": "success" if actual == want_down else "unverified",
                "gear": pos,
                "lever": "DOWN" if actual else "UP",
                "ias_kts": ias,
            }
        except Exception as exc:
            return {"status": "error", "message": f"Gear control failed: {exc}"}

    def set_flaps(self, step: int) -> dict:
        try:
            if step not in VFE_LIMITS:
                return {"status": "error", "message": "Flaps step must be 0 (UP), 1, 2, 3, or 4 (FULL)."}

            state = self.get_flight_state()
            if state.get("status") == "error":
                return state
            ias = state["ias_kts"]
            max_vfe = VFE_LIMITS[step]

            if ias > max_vfe:
                return {
                    "status": "rejected",
                    "message": f"Speed too high ({ias} kts) for Flaps {step}. Max VFE is {max_vfe} kts.",
                }

            if self.mock_mode:
                self._mock_state["flaps_index"] = step
            else:
                event_map = {
                    0: "FLAPS_UP",
                    1: "FLAPS_1",
                    2: "FLAPS_2",
                    3: "FLAPS_3",
                    4: "FLAPS_DOWN",
                }
                self._fire_event(event_map[step])

            return {"status": "success", "flaps_step": step, "ias_kts": ias}
        except Exception as exc:
            return {"status": "error", "message": f"Flaps control failed: {exc}"}

    def set_autobrake(self, mode: str) -> dict:
        try:
            key = mode.strip().upper()
            if key not in AUTOBRAKE_MODES:
                return {"status": "error", "message": "Autobrake must be OFF, LO, MED, or MAX."}

            canonical, target_cb, target_ini = AUTOBRAKE_MODES[key]

            if self.mock_mode:
                self._mock_state["autobrake"] = canonical
                return {"status": "success", "autobrake": canonical}

            # 1. iniBuilds A320neo V2 uses L:INI_AUTOBRAKE_LEVEL (0=OFF, 1=LOW, 2=MED, 3=MAX)
            if self._is_inibuilds and self._lvar_autobrake is not None:
                self._lvar_autobrake.value = float(target_ini)
                time.sleep(0.15)
                actual_ini = int(self._read_lvar(self._lvar_autobrake, -1.0))
                if actual_ini == target_ini:
                    return {"status": "success", "autobrake": canonical, "lvar": actual_ini}

            # 2. Standard MSFS SimConnect events (for default/non-iniBuilds aircraft)
            discrete_events = {
                "OFF": "AUTOBRAKE_DISARM",
                "LO": "AUTOBRAKE_LO_SET",
                "MED": "AUTOBRAKE_MED_SET",
                "MAX": "AUTOBRAKE_HI_SET",
            }
            for fn in (
                lambda: self._fire_event(discrete_events[canonical], 0),
                lambda: self._fire_event("SET_AUTOBRAKE_CONTROL", target_cb),
            ):
                try:
                    fn()
                except Exception:
                    pass

            time.sleep(0.15)
            current_cb = int(self._safe_get("AUTO_BRAKE_SWITCH_CB", -1, fresh=True))

            if current_cb != target_cb and current_cb >= 0:
                delta = target_cb - current_cb
                step_event = (
                    "INCREASE_AUTOBRAKE_CONTROL" if delta > 0 else "DECREASE_AUTOBRAKE_CONTROL"
                )
                for _ in range(min(abs(delta), 5)):
                    self._fire_event(step_event)
                    time.sleep(0.06)
                time.sleep(0.1)
                current_cb = int(self._safe_get("AUTO_BRAKE_SWITCH_CB", -1, fresh=True))

            if current_cb == target_cb:
                return {"status": "success", "autobrake": canonical, "simvar_cb": current_cb}

            return {
                "status": "unverified",
                "autobrake": canonical,
                "actual_simvar": AUTOBRAKE_CB_READ_MAP.get(current_cb, f"CB_{current_cb}"),
                "message": "Autobrake command sent, please verify on pedestal.",
            }
        except Exception as exc:
            return {"status": "error", "message": f"Autobrake control failed: {exc}"}

    def arm_spoilers(self, armed: bool = True) -> dict:
        try:
            if self.mock_mode:
                self._mock_state["spoilers_armed"] = armed
            else:
                self._fire_event("SPOILERS_ARM_ON" if armed else "SPOILERS_ARM_OFF")
                if self._is_inibuilds and self._lvar_spoilers_armed is not None:
                    self._lvar_spoilers_armed.value = 1.0 if armed else 0.0
            return {"status": "success", "spoilers_armed": armed}
        except Exception as exc:
            return {"status": "error", "message": f"Spoilers arming failed: {exc}"}

    def _can_alert(self, key: str) -> bool:
        now = time.monotonic()
        last = self._last_alert_time.get(key, 0.0)
        if now - last >= self.alert_cooldown_sec:
            self._last_alert_time[key] = now
            return True
        return False

    def poll_alerts(self, state: Optional[dict] = None) -> Optional[str]:
        """
        Checks SimVars locally and returns a concise system alert string
        ONLY when a critical threshold/transition occurs.
        """
        try:
            if state is None:
                state = self.get_flight_state()
            if state.get("status") == "error" or state.get("_stale"):
                return None

            ias = state["ias_kts"]
            alt_agl = state["altitude_agl_ft"]
            vs_fpm = state["vertical_speed_fpm"]
            g_force = float(state.get("g_force", 1.0))
            on_ground = state["on_ground"]

            if self._was_on_ground is None:
                self._was_on_ground = on_ground
            if self._prev_alt_agl is None:
                self._prev_alt_agl = alt_agl

            prev_alt = self._prev_alt_agl
            self._prev_alt_agl = alt_agl
            alt_step = abs(prev_alt - alt_agl)

            # Track genuine flight + actual flare VS (above bounce/taxi flicker thresholds)
            if not on_ground and alt_agl >= 2 and ias >= 55:
                self._last_airborne_vs = vs_fpm
            if not on_ground and (alt_agl >= 25 or ias >= 65):
                self._in_real_flight = True

            # Arm takeoff positive-rate detection only on ground -> airborne liftoff
            if self._was_on_ground and not on_ground and ias >= 80:
                self._takeoff_climb_armed = True
                self._gear_reminder_sent = False

            prev_on_ground = self._was_on_ground
            self._was_on_ground = on_ground

            # Reset rollout state after genuine airborne climb-out (>=80 ft AGL for 2 ticks, safe above bounces)
            if not on_ground and alt_agl >= 80:
                self._airborne_above_80_ticks += 1
                if self._airborne_above_80_ticks >= 2 and self._touchdown_time is not None:
                    self._touchdown_time = None
                    self._rollout_callout_sent = False
                    self._rollout_spoilers_seen = False
                    self._rollout_rev_seen = False
                    self._rollout_decel_seen = False
                    self._rollout_spoilers_called = False
                    self._rollout_rev_called = False
                    self._rollout_decel_called = False
            else:
                self._airborne_above_80_ticks = 0

            # Reset approach gates above 1150 ft AGL (climb / go-around)
            if not on_ground and alt_agl >= 1150:
                self._gate_1000_done = False
                self._gate_500_done = False
                self._approach_vision_done = False
                self._below_1000_ticks = 0
                self._below_500_ticks = 0

            # Track sustained altitude bands (rejects single-frame spikes like 2000 -> 0)
            if not on_ground and alt_agl > 1030:
                self._above_1000_ticks = min(self._above_1000_ticks + 1, 10)
                self._below_1000_ticks = 0
            elif not on_ground and 750 <= alt_agl <= 1000 and alt_step <= 150:
                self._below_1000_ticks += 1
            else:
                self._below_1000_ticks = 0

            if not on_ground and alt_agl > 530:
                self._above_500_ticks = min(self._above_500_ticks + 1, 10)
                self._below_500_ticks = 0
            elif not on_ground and 280 <= alt_agl <= 500 and alt_step <= 150:
                self._below_500_ticks += 1
            else:
                self._below_500_ticks = 0

            # 1. Positive rate / gear retraction reminder (takeoff climb only)
            if (
                self._takeoff_climb_armed
                and not on_ground
                and state["gear_down"]
                and 50 < alt_agl < 1500
                and vs_fpm > 200
            ):
                if not self._gear_reminder_sent:
                    self._gear_reminder_sent = True
                    return (
                        f"[SIM ALERT] Positive rate of climb ({vs_fpm} fpm, "
                        f"IAS {ias} kts) with landing gear still DOWN. Inform Captain briefly."
                    )
            elif not state["gear_down"] or alt_agl >= 1500:
                self._takeoff_climb_armed = False
                self._gear_reminder_sent = False

            # 2. Approach Stabilization Gate (debounced 2-tick crossing, smooth descent, <210 kts)
            if (
                self._in_real_flight
                and not on_ground
                and not self._takeoff_climb_armed
                and vs_fpm <= -50
                and ias <= 210
            ):
                if (
                    not self._gate_1000_done
                    and self._above_1000_ticks >= 2
                    and self._below_1000_ticks >= 2
                ):
                    self._gate_1000_done = True
                    return self._evaluate_stabilization(1000, state)
                if (
                    not self._approach_vision_done
                    and state["gear_down"]
                    and state["flaps_index"] >= 3
                    and alt_step <= 150
                    and 550 < alt_agl <= 720
                ):
                    self._approach_vision_done = True
                    return "[VISION_APPROACH]"
                if (
                    not self._gate_500_done
                    and self._above_500_ticks >= 2
                    and self._below_500_ticks >= 2
                ):
                    self._gate_500_done = True
                    return self._evaluate_stabilization(500, state)

            # 3. Overspeed warning
            if ias > VMO_OVERSPEED:
                if self._can_alert("overspeed"):
                    return f"[SIM ALERT] Overspeed warning: {ias} kts (VMO {VMO_OVERSPEED} kts). Warn Captain."

            # 4. Touchdown & Bounce Detection + 1s Rollout Callout (Spoilers, Reverse Green, Decel)
            gs_kts = float(state.get("ground_speed_kts", ias))
            if on_ground:
                self._takeoff_climb_armed = False
                if not prev_on_ground and self._in_real_flight:
                    self._in_real_flight = False
                    self._touchdown_time = time.monotonic()
                    self._rollout_callout_sent = False
                    self._rollout_spoilers_seen = bool(state.get("spoilers_deployed"))
                    self._rollout_rev_seen = bool(state.get("reverse_green"))
                    self._rollout_decel_seen = bool(state.get("decel"))
                    self._rollout_spoilers_called = False
                    self._rollout_rev_called = False
                    self._rollout_decel_called = False
                    self._last_rollout_alert_time = 0.0
                    self._touchdown_vs = self._last_airborne_vs
                    self._max_touchdown_g = g_force
                    self._bounce_count = 0
                    self._in_post_touchdown_bounce = False
                elif self._touchdown_time is not None:
                    now_t = time.monotonic()
                    elapsed = now_t - self._touchdown_time
                    spoilers_now = bool(state.get("spoilers_deployed"))
                    rev_now = bool(state.get("reverse_green"))
                    decel_now = bool(state.get("decel"))

                    if gs_kts > 25:
                        if spoilers_now:
                            self._rollout_spoilers_seen = True
                        if rev_now:
                            self._rollout_rev_seen = True
                        if decel_now:
                            self._rollout_decel_seen = True

                    if not self._rollout_callout_sent:
                        self._max_touchdown_g = max(self._max_touchdown_g, g_force)
                        if self._in_post_touchdown_bounce:
                            self._bounce_count += 1
                            self._in_post_touchdown_bounce = False

                        if elapsed >= TOUCHDOWN_CALLOUT_DELAY_SEC:
                            self._rollout_callout_sent = True
                            self._last_rollout_alert_time = now_t

                            say_items: list[str] = []
                            if self._rollout_spoilers_seen:
                                say_items.append("Spoilers")
                                self._rollout_spoilers_called = True
                            if self._rollout_rev_seen:
                                say_items.append("Reverse green")
                                self._rollout_rev_called = True
                            if self._rollout_decel_seen:
                                say_items.append("Decel")
                                self._rollout_decel_called = True

                            call_text = ", ".join(say_items) if say_items else "No spoilers, no reverse, no decel"
                            if self._rollout_spoilers_seen and not self._rollout_rev_seen and not self._rollout_decel_seen:
                                call_text = "Spoilers"

                            live_info = (
                                f"Spoilers={'DEPLOYED' if self._rollout_spoilers_seen else 'NOT DEPLOYED'}, "
                                f"Reverse={'GREEN' if self._rollout_rev_seen else 'IDLE'}, "
                                f"Decel={'ACTIVE' if self._rollout_decel_seen else 'NONE'}, "
                                f"VS={self._touchdown_vs:.0f} fpm, G={self._max_touchdown_g:.2f}"
                            )

                            if self._bounce_count >= 1 or self._max_touchdown_g >= 1.9 or self._touchdown_vs <= -600:
                                return (
                                    f"[SIM ALERT] Touchdown (+1s, BOUNCY/HARD, bounces={self._bounce_count} | {live_info}): "
                                    f"React naturally ('Ohh gosh, that was bouncy!') and immediately call out: '{call_text}.'"
                                )
                            if self._touchdown_vs >= -160 and self._bounce_count == 0:
                                return (
                                    f"[SIM ALERT] Touchdown (+1s, BUTTER | {live_info}): "
                                    f"Call out fast: '{call_text}' with a brief natural compliment."
                                )
                            return (
                                f"[SIM ALERT] Touchdown (+1s | {live_info}): "
                                f"Call out immediately crisp and flat: '{call_text}.'"
                            )
                    elif elapsed <= 6.0 and gs_kts > 30 and (now_t - self._last_rollout_alert_time) >= 0.7:
                        # Any rollout items that came online slightly after the 1s mark (e.g. reverse spool-up or autobrake decel)
                        new_items: list[str] = []
                        if not self._rollout_spoilers_called and spoilers_now:
                            self._rollout_spoilers_called = True
                            new_items.append("Spoilers")
                        if not self._rollout_rev_called and rev_now:
                            self._rollout_rev_called = True
                            new_items.append("Reverse green")
                        if not self._rollout_decel_called and decel_now:
                            self._rollout_decel_called = True
                            new_items.append("Decel")
                        if new_items:
                            self._last_rollout_alert_time = now_t
                            spoken = ", ".join(new_items)
                            return f"[SIM ALERT] Rollout update: Call out crisp and fast: '{spoken}.'"
            elif self._touchdown_time is not None and not self._rollout_callout_sent and ias > 45 and alt_agl < 40:
                self._in_post_touchdown_bounce = True

            return None
        except Exception:
            return None

    @staticmethod
    def _evaluate_stabilization(gate_ft: int, state: dict) -> str:
        flaps_idx = int(state.get("flaps_index", 0))
        flaps_str = "FULL" if flaps_idx == 4 else f"Flaps {flaps_idx}"
        gear_str = "DOWN" if state.get("gear_down") else "UP"
        spoilers_str = "ARMED" if state.get("spoilers_armed") else "NOT ARMED"
        ab_str = str(state.get("autobrake", "OFF"))
        vs = float(state.get("vertical_speed_fpm", 0))
        ias = float(state.get("ias_kts", 0))

        live_summary = (
            f"Live: IAS={ias:.0f} kts, V/S={vs:.0f} fpm, Gear={gear_str}, "
            f"Flaps={flaps_str}, Spoilers={spoilers_str}, Autobrake={ab_str}"
        )

        unstable_reasons = []
        if not state.get("gear_down"):
            unstable_reasons.append("gear is UP")
        if flaps_idx < 3:
            unstable_reasons.append(f"flaps at {flaps_idx} (need 3 or FULL)")
        if vs < -1100:
            unstable_reasons.append(f"high sink rate {abs(vs):.0f} fpm")
        if ias > 175:
            unstable_reasons.append(f"speed high {ias:.0f} kts")
        elif ias < 110:
            unstable_reasons.append(f"speed low {ias:.0f} kts")

        if unstable_reasons:
            reason = ", ".join(unstable_reasons)
            go_around = "—go around!" if gate_ft == 500 else ""
            return (
                f"[SIM ALERT] {gate_ft}ft Gate ({live_summary}): UNSTABLE ({reason}). "
                f"Warn Captain fast: '{gate_ft}, unstable, {reason}{go_around}'"
            )

        notes = []
        if not state.get("spoilers_armed"):
            notes.append("spoilers not armed")
        if notes:
            note_str = ", ".join(notes)
            return (
                f"[SIM ALERT] {gate_ft}ft Gate ({live_summary}): STABILIZED, check {note_str}. "
                f"Call out crisp: '{gate_ft}, stabilized, check {note_str}.'"
            )
        return (
            f"[SIM ALERT] {gate_ft}ft Gate ({live_summary}): STABILIZED. "
            f"Call out crisp and flat: '{gate_ft}, stabilized.'"
        )
