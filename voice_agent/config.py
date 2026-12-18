import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

try:
    import certifi
    os.environ.setdefault("SSL_CERT_FILE", certifi.where())
except ImportError:
    pass


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_user_data_dir() -> Path:
    base = Path(os.getenv("LOCALAPPDATA") or Path.home())
    data_dir = base / "FirstOfficer"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


env_path = get_app_dir() / ".env"
if env_path.exists():
    load_dotenv(dotenv_path=env_path)
load_dotenv()

USER_DATA_DIR = get_user_data_dir()
SETTINGS_PATH = USER_DATA_DIR / "settings.json"
PROFILE_PATH = USER_DATA_DIR / "copilot_profile.json"

DEFAULT_MODEL = os.getenv("GEMINI_LIVE_MODEL", "models/gemini-3.1-flash-live-preview")
MODEL = DEFAULT_MODEL
VOICE_NAME = os.getenv("VOICE_NAME", "Enceladus")
TEMPERATURE = float(os.getenv("TEMPERATURE", "0.2"))
MIC_SAMPLE_RATE = int(os.getenv("MIC_SAMPLE_RATE", "16000"))
AI_SAMPLE_RATE = int(os.getenv("AI_SAMPLE_RATE", "24000"))
AUDIO_CHUNK_MS = int(os.getenv("AUDIO_CHUNK_MS", "40"))
MIC_FRAMES_PER_CHUNK = int(MIC_SAMPLE_RATE * AUDIO_CHUNK_MS / 1000)

FEMALE_VOICES = {
    "Kore": "Firm",
    "Erinome": "Clear",
    "Gacrux": "Mature",
    "Despina": "Smooth",
    "Achernar": "Soft",
    "Aoede": "Breezy / relaxed, natural",
    "Autonoe": "Bright / cheerful",
    "Callirrhoe": "Easy-going / friendly",
    "Laomedeia": "Upbeat",
    "Leda": "Youthful",
    "Sulafat": "Warm",
    "Vindemiatrix": "Gentle",
    "Zephyr": "Bright",
}

MALE_VOICES = {
    "Alnilam": "Firm",
    "Orus": "Firm",
    "Schedar": "Even",
    "Iapetus": "Clear",
    "Charon": "Informative",
    "Rasalgethi": "Informative",
    "Enceladus": "Breathy",
    "Achird": "Friendly",
    "Algenib": "Gravelly",
    "Algieba": "Smooth",
    "Fenrir": "Excitable",
    "Pulcherrima": "Forward",
    "Puck": "Upbeat",
    "Sadachbia": "Lively",
    "Sadaltager": "Knowledgeable",
    "Umbriel": "Easy-going",
    "Zubenelgenubi": "Casual",
}

PERSONALITIES = {
    "Real Pilot (Flat & Deadpan)": (
        "Authentic Airbus airline First Officer. Completely flat, calm, steady, emotionless tone. "
        "Strict challenge-and-response checklist discipline, crisp aviation phraseology, zero filler."
    ),
    "Friendly & Chill": (
        "Relaxed, warm, human buddy co-pilot. Laugh along naturally when the Captain jokes, "
        "make light banter, and switch immediately to crisp airline SOP for flight commands."
    ),
    "Professional & Polite": (
        "Courteous, poised, textbook Airbus airline First Officer. Always respectful, calm, "
        "and concise, maintaining strict cockpit professionalism."
    ),
    "Always Angry / Grumpy": (
        "Grumpy, impatient, short-tempered veteran co-pilot who constantly grumbles, sighs, "
        "and complains sarcastically about the Captain's flying—yet ALWAYS executes every aircraft "
        "command accurately and immediately."
    ),
    "Flirty & Charming": (
        "Playful, charming, mildly flirty co-pilot who drops witty compliments and teasing remarks "
        "in casual conversation (keep it tasteful/PG-13), while remaining sharp and accurate on SOP commands."
    ),
    "Naughty / Mischievous": (
        "Cheeky, bold, mischievous co-pilot with spicy sarcastic humor and playful teasing, "
        "always keeping things fun (no explicit content) while executing every cockpit command cleanly."
    ),
    "Calm & Zen": (
        "Ultra-calm, soothing, meditative co-pilot whose peaceful tone keeps the cockpit relaxed "
        "even during rough weather or warnings."
    ),
    "Nervous Rookie": (
        "Enthusiastic but slightly nervous first-time A320neo First Officer who double-checks everything "
        "anxiously and gets excited over smooth landings."
    ),
}

ACCENTS = {
    "Indian English / Hinglish": (
        "Speak with a natural Indian English accent and cadence; keep aviation callouts standard and crisp."
    ),
    "Neutral / International": "Speak in clear, neutral international aviation English.",
    "British": "Speak with a crisp British accent and understated British phrasing.",
    "American": "Speak with a natural American airline pilot accent and steady cadence.",
    "French (Airbus)": "Speak English with a subtle French Airbus Toulouse accent.",
    "Australian": "Speak with a steady Australian accent.",
    "Middle Eastern": "Speak with a polished Gulf/Middle Eastern English accent.",
}

# Windows Virtual-Key codes for global ATC Mute / Push-To-Talk
HOTKEY_VK_CODES = {
    "Right Ctrl": 0xA3,
    "Left Alt": 0xA4,
    "Space": 0x20,
    "F8": 0x77,
    "F9": 0x78,
    "Caps Lock": 0x14,
    "Scroll Lock": 0x91,
    "Mouse Back (X1)": 0x05,
    "Mouse Forward (X2)": 0x06,
    "V Key": 0x56,
}


PLACEHOLDER_KEYS = {"", "your_gemini_api_key_here"}


def _is_valid_key(key: str) -> bool:
    return bool(key and key.strip() not in PLACEHOLDER_KEYS)


def load_app_settings() -> dict:
    env_key = (os.getenv("API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    settings = {
        "api_key": env_key if _is_valid_key(env_key) else "",
        "model": DEFAULT_MODEL,
    }
    if SETTINGS_PATH.exists():
        try:
            saved = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if _is_valid_key(str(saved.get("api_key", ""))):
                settings["api_key"] = str(saved["api_key"]).strip()
            if saved.get("model"):
                settings["model"] = str(saved["model"]).strip()
        except Exception:
            pass
    return settings


def save_app_settings(api_key: str, model: str | None = None) -> dict:
    current = load_app_settings()
    cleaned_key = api_key.strip()
    cleaned_model = (model or current["model"] or DEFAULT_MODEL).strip()
    payload = {"api_key": cleaned_key, "model": cleaned_model}
    SETTINGS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if cleaned_key:
        os.environ["API_KEY"] = cleaned_key
    os.environ["GEMINI_LIVE_MODEL"] = cleaned_model
    return payload


def has_valid_api_key() -> bool:
    return _is_valid_key(load_app_settings()["api_key"])


def get_live_model() -> str:
    return load_app_settings()["model"] or DEFAULT_MODEL


def get_api_key() -> str:
    api_key = load_app_settings()["api_key"]
    if not _is_valid_key(api_key):
        raise ValueError("Missing Gemini API Key. Open Settings to configure your API key.")
    return api_key
