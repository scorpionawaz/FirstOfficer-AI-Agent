import asyncio
import ctypes
import sys
import threading
import time
import sounddevice as sd
from google import genai
from google.genai import types

from .config import (
    AI_SAMPLE_RATE,
    HOTKEY_VK_CODES,
    MIC_FRAMES_PER_CHUNK,
    MIC_SAMPLE_RATE,
    TEMPERATURE,
    VOICE_NAME,
    get_api_key,
    get_live_model,
)
from .tools import agent_tools

_USER32 = ctypes.windll.user32 if sys.platform == "win32" else None


def _enable_windows_ansi() -> None:
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_ulong()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


_enable_windows_ansi()


def _is_key_down(vk_code: int | None) -> bool:
    if _USER32 is None or vk_code is None:
        return False
    return bool(_USER32.GetAsyncKeyState(vk_code) & 0x8000)


def _enqueue_drop_oldest(queue: asyncio.Queue[bytes], item: bytes) -> None:
    if queue.full():
        try:
            queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
    try:
        queue.put_nowait(item)
    except asyncio.QueueFull:
        pass


class AudioPlaybackBuffer:
    """Lock-protected byte ring buffer for low-RAM 24kHz PCM playback."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self._lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self._lock:
            self._buf.extend(data)

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def read_into(self, outdata: bytearray, num_bytes: int) -> None:
        with self._lock:
            available = len(self._buf)
            if available >= num_bytes:
                outdata[:num_bytes] = self._buf[:num_bytes]
                del self._buf[:num_bytes]
            elif available > 0:
                outdata[:available] = self._buf
                outdata[available:num_bytes] = b"\x00" * (num_bytes - available)
                self._buf.clear()
            else:
                outdata[:num_bytes] = b"\x00" * num_bytes


class BaseVoiceAgent:
    """Low-RAM, real-time Gemini Live voice agent with ATC mute & PTT support."""

    def __init__(
        self,
        model: str | None = None,
        voice_name: str = VOICE_NAME,
        temperature: float = TEMPERATURE,
        mic_mode: str = "open",
        hotkey_name: str = "Right Ctrl",
    ) -> None:
        self.model = model or get_live_model()
        self.voice_name = voice_name
        self.temperature = temperature
        self.mic_mode = mic_mode  # "open", "atc_mute", "ptt"
        self.hotkey_vk = HOTKEY_VK_CODES.get(hotkey_name)
        self._manual_mute = False
        self._last_muted_state: bool | None = None
        self._silence_tail_chunks = 0

        self.stop_event = asyncio.Event()
        self._session = None
        self._send_lock: asyncio.Lock | None = None
        self._resume_handle: str | None = None
        self.last_activity_time = time.monotonic()

    def set_manual_mute(self, muted: bool) -> None:
        self._manual_mute = muted

    def is_mic_muted(self) -> bool:
        if self._manual_mute:
            return True
        if self.mic_mode == "atc_mute":
            return _is_key_down(self.hotkey_vk)
        if self.mic_mode == "ptt":
            return not _is_key_down(self.hotkey_vk)
        return False

    def get_system_prompt(self) -> str:
        """Override in subclasses to customize the agent's persona."""
        return (
            "You are a fast, helpful voice assistant. "
            "Keep responses concise, natural, and conversational. "
            "Respond in the user's language (English, Hindi, or Hinglish). "
            "When the user indicates they are finished (e.g., 'bye', 'goodbye', 'bas itna hi'), "
            "say a brief goodbye and immediately call the end_call tool."
        )

    def on_status(self, status: str) -> None:
        print(f"[STATUS] {status}")

    def on_mute_change(self, muted: bool) -> None:
        pass

    def on_user_transcript(self, text: str) -> None:
        print(f"You: {text}")

    def on_ai_transcript(self, text: str) -> None:
        print(f"AI: {text}", end="", flush=True)

    def on_turn_complete(self) -> None:
        print()

    def on_interrupted(self) -> None:
        print(" [interrupted]")

    def format_tool_event(self, name: str, args: dict, result: dict) -> tuple[str, str]:
        """Formats tool execution into plain human-readable text and severity ('ok'|'warn'|'error')."""
        clean_name = name.replace("_", " ").title()
        if isinstance(result, dict):
            status = str(result.get("status", "ok")).lower()
            level = "error" if status in ("error", "rejected") else ("warn" if status == "unverified" else "ok")
            msg = result.get("message") or result.get("error")
            return (f"{clean_name} — {msg}" if msg else f"{clean_name} completed"), level
        return f"{clean_name} completed", "ok"

    def on_tool_event(self, name: str, args: dict, result: dict) -> None:
        summary, level = self.format_tool_event(name, args, result)
        color = "\033[91m" if level == "error" else ("\033[33m" if level == "warn" else "\033[93m")
        reset = "\033[0m"
        print(f"\n{color}[ACTION] {summary}{reset}")

    def get_tools(self) -> list[types.Tool]:
        """Override in subclasses to provide additional tool declarations."""
        return agent_tools

    async def handle_tool_call(self, name: str, args: dict) -> dict:
        """Override in subclasses to execute custom tools."""
        return {"error": f"Unknown tool: {name}"}

    async def send_system_alert(self, text: str) -> None:
        """Pushes an edge-triggered system alert or prompt to the live session."""
        session = self._session
        if session and not self.stop_event.is_set():
            self.last_activity_time = time.monotonic()
            try:
                if self._send_lock is not None:
                    async with self._send_lock:
                        await session.send_realtime_input(text=text)
                else:
                    await session.send_realtime_input(text=text)
            except Exception:
                pass

    async def send_user_text(self, text: str) -> None:
        """Sends manual text input from UI/CLI into the live session."""
        session = self._session
        if session and not self.stop_event.is_set():
            self.last_activity_time = time.monotonic()
            try:
                if self._send_lock is not None:
                    async with self._send_lock:
                        await session.send_realtime_input(text=text)
                else:
                    await session.send_realtime_input(text=text)
            except Exception:
                pass

    async def send_video_frame(self, jpeg_bytes: bytes) -> None:
        """Streams an on-demand JPEG frame to Gemini Live for visual inspection."""
        session = self._session
        if session and not self.stop_event.is_set() and jpeg_bytes:
            self.last_activity_time = time.monotonic()
            try:
                if self._send_lock is not None:
                    async with self._send_lock:
                        await session.send_realtime_input(
                            video={"data": jpeg_bytes, "mime_type": "image/jpeg"}
                        )
                else:
                    await session.send_realtime_input(
                        video={"data": jpeg_bytes, "mime_type": "image/jpeg"}
                    )
                await asyncio.sleep(0.15)
            except Exception:
                pass

    def stop(self) -> None:
        self.stop_event.set()

    async def on_session_start(self) -> None:
        """Optional hook called once the live session is connected."""

    async def on_session_end(self) -> None:
        """Optional hook called when the live session ends."""

    def build_live_config(self, resume_handle: str | None = None) -> types.LiveConnectConfig:
        resumption = (
            types.SessionResumptionConfig(handle=resume_handle)
            if resume_handle
            else types.SessionResumptionConfig()
        )
        return types.LiveConnectConfig(
            response_modalities=["AUDIO"],
            media_resolution="MEDIA_RESOLUTION_MEDIUM",
            thinking_config=types.ThinkingConfig(thinking_budget=0),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=self.voice_name
                    )
                ),
            ),
            temperature=self.temperature,
            context_window_compression=types.ContextWindowCompressionConfig(
                trigger_tokens=25600,
                sliding_window=types.SlidingWindow(target_tokens=12800),
            ),
            session_resumption=resumption,
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=False),
                activity_handling=types.ActivityHandling.START_OF_ACTIVITY_INTERRUPTS,
                turn_coverage=types.TurnCoverage.TURN_INCLUDES_AUDIO_ACTIVITY_AND_ALL_VIDEO,
            ),
            tools=self.get_tools(),
            system_instruction=types.Content(
                parts=[types.Part.from_text(text=self.get_system_prompt())],
            ),
            input_audio_transcription=types.AudioTranscriptionConfig(),
            output_audio_transcription=types.AudioTranscriptionConfig(),
        )

    @staticmethod
    def _is_fatal_session_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(
            tok in msg
            for tok in ("api_key_invalid", "invalid api key", "permission_denied", "401", "403")
        )

    @staticmethod
    def _open_audio_streams(
        mic_index: int | None,
        mic_callback,
        speaker_callback,
    ) -> tuple[sd.RawInputStream, sd.RawOutputStream]:
        out_blocksize = int(AI_SAMPLE_RATE * 0.04)  # 40ms frames -> rapid interruption flush
        try:
            in_stream = sd.RawInputStream(
                samplerate=MIC_SAMPLE_RATE,
                blocksize=MIC_FRAMES_PER_CHUNK,
                device=mic_index,
                channels=1,
                dtype="int16",
                latency="low",
                callback=mic_callback,
            )
            out_stream = sd.RawOutputStream(
                samplerate=AI_SAMPLE_RATE,
                blocksize=out_blocksize,
                channels=1,
                dtype="int16",
                latency="low",
                callback=speaker_callback,
            )
            return in_stream, out_stream
        except Exception:
            in_stream = sd.RawInputStream(
                samplerate=MIC_SAMPLE_RATE,
                blocksize=MIC_FRAMES_PER_CHUNK,
                device=mic_index,
                channels=1,
                dtype="int16",
                callback=mic_callback,
            )
            out_stream = sd.RawOutputStream(
                samplerate=AI_SAMPLE_RATE,
                channels=1,
                dtype="int16",
                callback=speaker_callback,
            )
            return in_stream, out_stream

    async def _run_single_session(
        self,
        session,
        mic_queue: asyncio.Queue[bytes],
        playback: AudioPlaybackBuffer,
    ) -> bool:
        """
        Runs send/receive loops on an active Live session.
        Returns True if caller should reconnect/continue the session cleanly.
        """
        self._session = session
        self._send_lock = asyncio.Lock()
        pending_tools: dict[str, asyncio.Task] = {}
        cancelled_tool_ids: set[str] = set()
        reconnect_requested = False

        async def _execute_and_reply(fc) -> None:
            should_stop = fc.name == "end_call"
            try:
                if should_stop:
                    resp = {"status": "closing"}
                else:
                    try:
                        resp = await self.handle_tool_call(fc.name, fc.args or {})
                    except Exception as exc:
                        resp = {"status": "error", "error": str(exc)}

                if fc.id in cancelled_tool_ids:
                    cancelled_tool_ids.discard(fc.id)
                    return

                self.on_tool_event(fc.name, fc.args or {}, resp)
                fn_resp = types.FunctionResponse(id=fc.id, name=fc.name, response=resp)
                if self._send_lock is not None:
                    async with self._send_lock:
                        await session.send_tool_response(function_responses=[fn_resp])
                else:
                    await session.send_tool_response(function_responses=[fn_resp])
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            finally:
                pending_tools.pop(fc.id, None)
                if should_stop:
                    self.stop_event.set()

        async def send_mic_audio() -> None:
            while not self.stop_event.is_set():
                chunk = await mic_queue.get()
                if self._send_lock is not None:
                    async with self._send_lock:
                        await session.send_realtime_input(
                            audio={"data": chunk, "mime_type": "audio/pcm"}
                        )
                else:
                    await session.send_realtime_input(
                        audio={"data": chunk, "mime_type": "audio/pcm"}
                    )

        async def receive_from_gemini() -> None:
            nonlocal reconnect_requested
            while not self.stop_event.is_set():
                async for response in session.receive():
                    if getattr(response, "session_resumption_update", None):
                        upd = response.session_resumption_update
                        if getattr(upd, "resumable", False) and getattr(upd, "new_handle", None):
                            self._resume_handle = upd.new_handle

                    if getattr(response, "go_away", None):
                        reconnect_requested = True
                        return

                    if getattr(response, "tool_call_cancellation", None):
                        for cid in (response.tool_call_cancellation.ids or []):
                            cancelled_tool_ids.add(cid)
                            task = pending_tools.pop(cid, None)
                            if task and not task.done():
                                task.cancel()

                    if response.data:
                        playback.write(response.data)

                    sc = response.server_content
                    if sc:
                        if sc.interrupted:
                            playback.clear()
                            self.on_interrupted()
                        if sc.input_transcription and sc.input_transcription.text:
                            self.last_activity_time = time.monotonic()
                            self.on_user_transcript(sc.input_transcription.text)
                        if sc.output_transcription and sc.output_transcription.text:
                            self.last_activity_time = time.monotonic()
                            self.on_ai_transcript(sc.output_transcription.text)
                        if getattr(sc, "turn_complete", False):
                            self.last_activity_time = time.monotonic()
                            self.on_turn_complete()

                    if response.tool_call:
                        self.last_activity_time = time.monotonic()
                        for fc in response.tool_call.function_calls:
                            cancelled_tool_ids.discard(fc.id)
                            pending_tools[fc.id] = asyncio.create_task(_execute_and_reply(fc))

        send_task = asyncio.create_task(send_mic_audio())
        recv_task = asyncio.create_task(receive_from_gemini())
        stop_wait = asyncio.create_task(self.stop_event.wait())
        try:
            done, _ = await asyncio.wait(
                {send_task, recv_task, stop_wait},
                return_when=asyncio.FIRST_COMPLETED,
            )
            for t in done:
                if t is not stop_wait and not t.cancelled():
                    exc = t.exception()
                    if exc is not None:
                        raise exc
            return reconnect_requested and not self.stop_event.is_set()
        finally:
            self._session = None
            for task in (send_task, recv_task, stop_wait):
                task.cancel()
            for tool_task in list(pending_tools.values()):
                tool_task.cancel()
            await asyncio.gather(
                send_task, recv_task, stop_wait, *pending_tools.values(), return_exceptions=True
            )

    async def run(self, mic_index: int | None = None) -> None:
        client = genai.Client(
            http_options={"api_version": "v1beta"},
            api_key=get_api_key(),
        )
        loop = asyncio.get_running_loop()

        mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=25)
        playback = AudioPlaybackBuffer()
        self.stop_event.clear()
        self.last_activity_time = time.monotonic()
        self._last_muted_state = None
        self._silence_tail_chunks = 0
        self._resume_handle = None

        def mic_callback(indata, frames, time_info, status):
            if self.stop_event.is_set():
                return

            muted = self.is_mic_muted()
            if muted != self._last_muted_state:
                self._last_muted_state = muted
                if muted:
                    # Send 240ms of clean silence so Gemini VAD closes any partial speech cleanly
                    self._silence_tail_chunks = 6
                loop.call_soon_threadsafe(self.on_mute_change, muted)

            if muted:
                if self._silence_tail_chunks > 0:
                    self._silence_tail_chunks -= 1
                    loop.call_soon_threadsafe(
                        _enqueue_drop_oldest, mic_queue, b"\x00" * len(indata)
                    )
                return

            loop.call_soon_threadsafe(_enqueue_drop_oldest, mic_queue, bytes(indata))

        def speaker_callback(outdata, frames, time_info, status):
            playback.read_into(outdata, len(outdata))

        self.on_status(f"Connecting ({self.voice_name})...")
        in_stream, out_stream = self._open_audio_streams(mic_index, mic_callback, speaker_callback)
        session_started = False
        consecutive_failures = 0

        try:
            with in_stream, out_stream:
                while not self.stop_event.is_set():
                    connected_at = time.monotonic()
                    config = self.build_live_config(resume_handle=self._resume_handle)
                    try:
                        # Drain stale mic chunks before connecting/reconnecting
                        while not mic_queue.empty():
                            try:
                                mic_queue.get_nowait()
                            except asyncio.QueueEmpty:
                                break

                        async with client.aio.live.connect(model=self.model, config=config) as session:
                            if not session_started:
                                session_started = True
                                await self.on_session_start()
                            self.on_status("Connected")
                            should_continue = await self._run_single_session(session, mic_queue, playback)
                            if (time.monotonic() - connected_at) >= 15.0:
                                consecutive_failures = 0
                            if not should_continue or self.stop_event.is_set():
                                break
                            self.on_status("Reconnecting...")
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        playback.clear()
                        self.on_interrupted()
                        if (time.monotonic() - connected_at) >= 15.0:
                            consecutive_failures = 0
                        consecutive_failures += 1
                        if self._is_fatal_session_error(exc) or consecutive_failures > 6:
                            self.on_status(f"Session error: {exc}")
                            self.stop_event.set()
                            break
                        delay = min(0.5 * (2 ** (consecutive_failures - 1)), 4.0)
                        self.on_status(f"Reconnecting ({consecutive_failures})...")
                        try:
                            await asyncio.wait_for(self.stop_event.wait(), timeout=delay)
                        except asyncio.TimeoutError:
                            pass
        finally:
            self._session = None
            if session_started:
                await self.on_session_end()
            self.on_status("Disconnected")
