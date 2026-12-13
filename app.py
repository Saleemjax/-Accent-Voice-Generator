# app.py

import base64
import asyncio
import hmac
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import wraps
from threading import Lock
from flask import Flask, g, request, jsonify, render_template, Response
from tts_engine import TTSEngine
from voice_config import VOICE_LIBRARY

# --- FLASK APP INITIALIZATION ---
app = Flask(__name__)
tts_engine = TTSEngine()
app_start_time = time.time()

VOICE_IDS = {
    voice["id"]
    for accent_data in VOICE_LIBRARY.values()
    for voice in accent_data["voices"]
}

MAX_TEXT_LENGTH = 2000
RATE_MIN = -50
RATE_MAX = 50
PITCH_MIN = -25
PITCH_MAX = 25
EXPRESSIVENESS_MIN = 0
EXPRESSIVENESS_MAX = 100
STABILITY_MIN = 0
STABILITY_MAX = 100
SENTENCE_PAUSE_MIN = 80
SENTENCE_PAUSE_MAX = 1200
JOB_TTL_SECONDS = 30 * 60
MAX_JOBS = 200

jobs = {}
jobs_lock = Lock()
job_executor = ThreadPoolExecutor(max_workers=2)
api_usage = {
    "key_1": {
        "requests": 0,
        "tts_requests": 0,
        "characters_generated": 0,
        "generation_errors": 0,
    },
    "key_2": {
        "requests": 0,
        "tts_requests": 0,
        "characters_generated": 0,
        "generation_errors": 0,
    },
}
api_usage_lock = Lock()

API_MAX_BODY_BYTES = 16 * 1024
API_VERSION = "1.0"


def _configured_api_key_id(supplied_key):
    if not supplied_key:
        return None

    matched_key_id = None
    for key_id, environment_name in (
        ("key_1", "ACCENT_API_KEY_1"),
        ("key_2", "ACCENT_API_KEY_2"),
    ):
        configured_key = os.environ.get(environment_name, "")
        if configured_key and hmac.compare_digest(
            supplied_key.encode("utf-8"), configured_key.encode("utf-8")
        ):
            if matched_key_id is None:
                matched_key_id = key_id

    return matched_key_id


def _require_api_key(view):
    def authorize_request():
        key_id = _configured_api_key_id(request.headers.get("X-API-Key", ""))
        if key_id is None:
            return jsonify({"error": "A valid API key is required."}), 401

        g.api_key_id = key_id
        with api_usage_lock:
            api_usage[key_id]["requests"] += 1
        return None

    if asyncio.iscoroutinefunction(view):
        @wraps(view)
        async def authenticated_view(*args, **kwargs):
            unauthorized = authorize_request()
            if unauthorized is not None:
                return unauthorized
            return await view(*args, **kwargs)
    else:
        @wraps(view)
        def authenticated_view(*args, **kwargs):
            unauthorized = authorize_request()
            if unauthorized is not None:
                return unauthorized
            return view(*args, **kwargs)

    return authenticated_view


def _validate_versioned_tts_payload(data):
    if not isinstance(data, dict):
        return None, "Request body must be a JSON object."

    allowed_fields = {"text", "voice_id", "rate", "pitch", "natural"}
    if set(data) - allowed_fields:
        return None, "Request contains unsupported fields."

    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return None, "Text must be a non-empty string."
    text = text.strip()
    if len(text) > MAX_TEXT_LENGTH:
        return None, f"Text exceeds the {MAX_TEXT_LENGTH}-character limit."

    voice_id = data.get("voice_id")
    if not isinstance(voice_id, str) or not voice_id.strip():
        return None, "Voice ID must be a non-empty string."
    voice_id = voice_id.strip()
    if voice_id not in VOICE_IDS:
        return None, "Unsupported voice ID."

    for field, minimum, maximum in (
        ("rate", RATE_MIN, RATE_MAX),
        ("pitch", PITCH_MIN, PITCH_MAX),
    ):
        value = data.get(field, 0)
        if isinstance(value, bool) or not isinstance(value, int):
            return None, f"{field} must be an integer."
        if not minimum <= value <= maximum:
            return None, f"{field} must be between {minimum} and {maximum}."

    natural = data.get("natural", {})
    if not isinstance(natural, dict):
        return None, "Natural settings must be a JSON object."
    natural_fields = {
        "enabled",
        "expressiveness",
        "stability",
        "sentence_pause_ms",
        "cleanup_text",
    }
    if set(natural) - natural_fields:
        return None, "Natural settings contain unsupported fields."
    for field in ("enabled", "cleanup_text"):
        if field in natural and not isinstance(natural[field], bool):
            return None, f"natural.{field} must be a boolean."
    for field, minimum, maximum in (
        ("expressiveness", EXPRESSIVENESS_MIN, EXPRESSIVENESS_MAX),
        ("stability", STABILITY_MIN, STABILITY_MAX),
        ("sentence_pause_ms", SENTENCE_PAUSE_MIN, SENTENCE_PAUSE_MAX),
    ):
        if field in natural:
            value = natural[field]
            if isinstance(value, bool) or not isinstance(value, int):
                return None, f"natural.{field} must be an integer."
            if not minimum <= value <= maximum:
                return None, f"natural.{field} must be between {minimum} and {maximum}."

    payload, error = _validate_synthesis_payload(
        {
            "text": text,
            "voice_id": voice_id,
            "rate": data.get("rate", 0),
            "pitch": data.get("pitch", 0),
            "natural": natural,
        }
    )
    return payload, error


def _sanitize_int(value, default, min_value, max_value):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(min(parsed, max_value), min_value)


def _sanitize_bool(value, default=False):
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _validate_synthesis_payload(data):
    if not isinstance(data, dict):
        return None, "Invalid JSON payload."

    text = str(data.get("text", "")).strip()
    voice_id = str(data.get("voice_id", "")).strip()

    if not text:
        return None, "Text is required."
    if len(text) > MAX_TEXT_LENGTH:
        return None, f"Text exceeds {MAX_TEXT_LENGTH} characters."
    if not voice_id:
        return None, "Voice ID is required."
    if voice_id not in VOICE_IDS:
        return None, "Invalid voice ID."

    rate = _sanitize_int(data.get("rate", 0), 0, RATE_MIN, RATE_MAX)
    pitch = _sanitize_int(data.get("pitch", 0), 0, PITCH_MIN, PITCH_MAX)

    natural_input = data.get("natural", {}) or {}
    if not isinstance(natural_input, dict):
        natural_input = {}

    natural = {
        "enabled": _sanitize_bool(natural_input.get("enabled", True), True),
        "expressiveness": _sanitize_int(
            natural_input.get("expressiveness", 60),
            60,
            EXPRESSIVENESS_MIN,
            EXPRESSIVENESS_MAX,
        ),
        "stability": _sanitize_int(
            natural_input.get("stability", 70),
            70,
            STABILITY_MIN,
            STABILITY_MAX,
        ),
        "sentence_pause_ms": _sanitize_int(
            natural_input.get("sentence_pause_ms", 320),
            320,
            SENTENCE_PAUSE_MIN,
            SENTENCE_PAUSE_MAX,
        ),
        "cleanup_text": _sanitize_bool(natural_input.get("cleanup_text", True), True),
    }

    return {
        "text": text,
        "voice_id": voice_id,
        "rate": rate,
        "pitch": pitch,
        "natural": natural,
    }, None


def _prune_jobs_locked(now):
    stale_ids = [
        job_id
        for job_id, job in jobs.items()
        if now - job["created_at"] > JOB_TTL_SECONDS
    ]
    for job_id in stale_ids:
        jobs.pop(job_id, None)

    while len(jobs) > MAX_JOBS:
        oldest_id = min(jobs, key=lambda item: jobs[item]["created_at"])
        jobs.pop(oldest_id, None)


def _run_synthesis_job(job_id, payload):
    start = time.time()
    try:
        audio_data = asyncio.run(
            tts_engine.process_tts_request(payload["text"], payload["voice_id"], payload["rate"], payload["pitch"], options=payload["natural"])
        )
        encoded_audio = base64.b64encode(audio_data).decode("utf-8")
        with jobs_lock:
            job = jobs.get(job_id)
            if job:
                job.update(
                    {
                        "status": "completed",
                        "audio": f"data:audio/mp3;base64,{encoded_audio}",
                        "completed_at": time.time(),
                        "duration_ms": int((time.time() - start) * 1000),
                    }
                )
    except Exception as exc:
        with jobs_lock:
            job = jobs.get(job_id)
            if job:
                job.update(
                    {
                        "status": "failed",
                        "error": str(exc),
                        "completed_at": time.time(),
                        "duration_ms": int((time.time() - start) * 1000),
                    }
                )

# --- API ENDPOINTS ---
@app.route('/')
def index():
    """Serves the main HTML user interface."""
    return render_template("index.html")


@app.route('/api/health')
def api_health():
    return jsonify({"status": "ok", "uptime_seconds": int(time.time() - app_start_time)})


@app.route('/api/stats')
def api_stats():
    with jobs_lock:
        now = time.time()
        _prune_jobs_locked(now)
        queued = sum(1 for job in jobs.values() if job["status"] == "queued")
        completed = sum(1 for job in jobs.values() if job["status"] == "completed")
        failed = sum(1 for job in jobs.values() if job["status"] == "failed")

    return jsonify(
        {
            "uptime_seconds": int(time.time() - app_start_time),
            "voices_available": len(VOICE_IDS),
            "jobs": {
                "total": queued + completed + failed,
                "queued": queued,
                "completed": completed,
                "failed": failed,
                "ttl_seconds": JOB_TTL_SECONDS,
                "max_jobs": MAX_JOBS,
            },
            "engine": tts_engine.get_stats(),
        }
    )


@app.route('/api/voices')
def get_voices():
    """Provides the structured voice library to the frontend."""
    return jsonify(VOICE_LIBRARY)


@app.route('/api/preview_voice')
async def api_preview_voice():
    """Generates and returns a preview of a specific voice."""
    voice_id = request.args.get('voice_id', '').strip()
    if not voice_id:
        return jsonify({"error": "Voice ID is required"}), 400
    if voice_id not in VOICE_IDS:
        return jsonify({"error": "Invalid voice ID"}), 400

    try:
        audio_data = await tts_engine.preview_voice(voice_id)
        encoded_audio = base64.b64encode(audio_data).decode('utf-8')
        return jsonify({"audio": f"data:audio/mp3;base64,{encoded_audio}"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/api/synthesize', methods=['POST'])
async def api_synthesize():
    """Generates speech from user text and selected settings."""
    payload, error = _validate_synthesis_payload(request.get_json(silent=True) or {})
    if error:
        return jsonify({"error": error}), 400

    start = time.time()
    try:
        audio_data = await tts_engine.process_tts_request(
            payload["text"],
            payload["voice_id"],
            payload["rate"],
            payload["pitch"],
            options=payload["natural"],
        )
        encoded_audio = base64.b64encode(audio_data).decode('utf-8')
        return jsonify(
            {
                "audio": f"data:audio/mp3;base64,{encoded_audio}",
                "meta": {
                    "duration_ms": int((time.time() - start) * 1000),
                    "text_length": len(payload["text"]),
                    "voice_id": payload["voice_id"],
                    "rate": payload["rate"],
                    "pitch": payload["pitch"],
                    "natural": payload["natural"],
                },
            }
        )
    except Exception as e:
        return jsonify({"error": str(e)}), 500
@app.route('/api/synthesize_async', methods=['POST'])
def api_synthesize_async():
    """Queues speech generation and returns a job ID for polling."""
    payload, error = _validate_synthesis_payload(request.get_json(silent=True) or {})
    if error:
        return jsonify({"error": error}), 400

    job_id = str(uuid.uuid4())
    now = time.time()
    with jobs_lock:
        _prune_jobs_locked(now)
        jobs[job_id] = {
            "status": "queued",
            "created_at": now,
            "completed_at": None,
            "duration_ms": None,
            "error": None,
            "audio": None,
            "input": {
                "text_length": len(payload["text"]),
                "voice_id": payload["voice_id"],
                "rate": payload["rate"],
                "pitch": payload["pitch"],
                "natural": payload["natural"],
            },
        }

    job_executor.submit(_run_synthesis_job, job_id, payload)
    return jsonify({"job_id": job_id, "status": "queued"}), 202


@app.route('/api/jobs/<job_id>')
def api_job_status(job_id):
    with jobs_lock:
        _prune_jobs_locked(time.time())
        job = jobs.get(job_id)
        if not job:
            return jsonify({"error": "Job not found or expired."}), 404

        response = {
            "job_id": job_id,
            "status": job["status"],
            "created_at": job["created_at"],
            "completed_at": job["completed_at"],
            "duration_ms": job["duration_ms"],
            "input": job["input"],
        }

        if job["status"] == "completed":
            response["audio"] = job["audio"]
        elif job["status"] == "failed":
            response["error"] = job["error"]

        return jsonify(response)


@app.route('/api/v1/health')
def api_v1_health():
    return jsonify({"status": "ok", "version": API_VERSION})


@app.route('/api/v1/voices')
@_require_api_key
def api_v1_voices():
    voices = [
        {
            "accent": accent,
            "id": voice["id"],
            "name": voice["name"],
            "gender": voice["gender"],
            "style": voice["style"],
        }
        for accent, accent_data in VOICE_LIBRARY.items()
        for voice in accent_data["voices"]
    ]
    return jsonify({"voices": voices})


@app.route('/api/v1/tts', methods=['POST'])
@_require_api_key
async def api_v1_tts():
    if request.content_length is not None and request.content_length > API_MAX_BODY_BYTES:
        return jsonify({"error": "Request body is too large."}), 413
    if not request.is_json:
        return jsonify({"error": "Content-Type must be application/json."}), 400

    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"error": "Request body must be valid JSON."}), 400

    payload, error = _validate_versioned_tts_payload(data)
    if error:
        return jsonify({"error": error}), 400

    key_id = g.api_key_id
    with api_usage_lock:
        api_usage[key_id]["tts_requests"] += 1

    try:
        audio_data = await tts_engine.process_tts_request(
            payload["text"],
            payload["voice_id"],
            payload["rate"],
            payload["pitch"],
            options=payload["natural"],
        )
        if not audio_data:
            raise RuntimeError("The speech engine returned no audio.")
        with api_usage_lock:
            api_usage[key_id]["characters_generated"] += len(payload["text"])
        return Response(
            audio_data,
            mimetype="audio/mpeg",
            headers={"Content-Disposition": 'attachment; filename="speech.mp3"'},
        )
    except Exception:
        with api_usage_lock:
            api_usage[key_id]["generation_errors"] += 1
        return jsonify({"error": "Speech generation failed."}), 502


@app.route('/api/v1/usage')
@_require_api_key
def api_v1_usage():
    key_id = g.api_key_id
    with api_usage_lock:
        usage = dict(api_usage[key_id])
    return jsonify(
        {
            "key_id": key_id,
            "period": "since process start",
            "storage": "in-memory; resets on restart and is local to this server instance",
            "usage": usage,
        }
    )


# --- MAIN EXECUTION ---
if __name__ == '__main__':
    # Pre-cache all voice previews on startup for instant playback.
    # This is a one-time operation.
    try:
        asyncio.run(tts_engine.precache_previews())
    except Exception as e:
        print(f"Error during preview pre-caching: {e}")

    # Note: For production, a proper ASGI server like Gunicorn with Uvicorn workers is recommended.
    app.run(host='127.0.0.1', port=5000, debug=True)








