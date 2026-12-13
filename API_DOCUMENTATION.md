# Accent Voice Generator API

## Base URL

Use your deployed Render service URL as the base URL:

```text
https://<your-render-service>.onrender.com/api/v1
```

The API uses the existing Accent Voice Generator voices and synthesis engine.
The versioned API's endpoints, except health, require an API key in the
`X-API-Key` header.

## Endpoints

### `GET /health`

Public health check. Returns API status and version without exposing
configuration:

```json
{"status": "ok", "version": "1.0"}
```

### `GET /voices`

Requires authentication. Returns supported voices and their accent, name,
gender, and style:

```json
{
  "voices": [
    {
      "accent": "English (United States)",
      "id": "en-US-JennyNeural",
      "name": "Jenny",
      "gender": "Female",
      "style": "Conversational, Friendly"
    }
  ]
}
```

### `POST /tts`

Requires authentication and a JSON request body. Text is limited to 2,000
characters. Success returns MP3 audio (`audio/mpeg`), not JSON.

```json
{
  "text": "Hello from Accent Voice Generator.",
  "voice_id": "en-US-JennyNeural",
  "rate": 0,
  "pitch": 0
}
```

`voice_id` must match an ID returned by `/voices`. `rate` is an integer from
-50 to 50 and `pitch` is an integer from -25 to 25; both default to 0.
Optional `natural` settings are `enabled` (boolean), `expressiveness`
(integer 0–100), `stability` (integer 0–100), `sentence_pause_ms` (integer
80–1200), and `cleanup_text` (boolean).

Example response headers:

```text
HTTP/1.1 200 OK
Content-Type: audio/mpeg
Content-Disposition: attachment; filename="speech.mp3"
```

### `GET /usage`

Requires authentication. Returns counters only for the key used in the
request. Counters are process-local in-memory values, reset when the server
restarts, and are not shared across multiple Render instances; they are basic
usage information, not durable billing records.

## Authentication

Send one of your configured keys in the `X-API-Key` request header. Keep the
keys private and do not include them in URLs, source control, or logs. Missing,
empty, or invalid keys return `401 Unauthorized`.

## Errors

Errors are JSON objects with an `error` message.

| HTTP status | Meaning |
| --- | --- |
| `400` | Malformed JSON, invalid fields, empty text, unsupported voice, or invalid voice settings |
| `401` | Missing, empty, or invalid API key |
| `413` | Request body exceeds the API body-size limit |
| `502` | Speech generation failed; internal engine details are not returned |

## Render configuration

In **Render Dashboard → your service → Environment**, add both variables:

- `ACCENT_API_KEY_1`
- `ACCENT_API_KEY_2`

Generate two different, strong random values locally (run the command twice):

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

Add one generated value to each Render environment variable, save the changes,
and let Render redeploy. Never paste the keys into this repository.

No deployment or startup files were changed. Keep the currently working Render
start command. If the Render Dashboard command does not already specify the
public interface and Render port, configure it as:

```text
gunicorn app:app --bind 0.0.0.0:$PORT
```

Render supplies `PORT` to the service; do not hardcode a port for production.

## Python client

Install `requests` in your client environment, set `ACCENT_API_KEY_1` securely
in that environment, and run:

```python
import os
import requests

base_url = "https://<your-render-service>.onrender.com/api/v1"
headers = {"X-API-Key": os.environ["ACCENT_API_KEY_1"]}
payload = {
    "text": "Hello from the API.",
    "voice_id": "en-US-JennyNeural",
    "rate": 0,
    "pitch": 0,
}

response = requests.post(
    f"{base_url}/tts",
    headers=headers,
    json=payload,
    timeout=60,
)
response.raise_for_status()
with open("speech.mp3", "wb") as audio_file:
    audio_file.write(response.content)
```

For key 2, use `os.environ["ACCENT_API_KEY_2"]` instead.

## Mobile-app guidance

Do not embed either permanent API key in a mobile application. App packages
can be reverse-engineered, exposing any embedded key. For production mobile
apps, have the app authenticate to a backend you control; that backend should
keep the Render API key server-side and proxy authorized requests to this API.

The existing browser UI continues to use its original `/api/*` routes; those
routes are intentionally unchanged for compatibility. Use the authenticated
versioned `/api/v1/*` endpoints for external app integrations.

## Testing after deployment
 
1. Check public health: `GET https://<your-render-service>.onrender.com/api/v1/health`.
2. Call `/api/v1/voices` with each key to confirm both authenticate.
3. Send a short `/api/v1/tts` request and save the binary response as an MP3.
4. Call `/api/v1/usage` with each key and confirm its counters are separate.
5. Try an invalid key and an unsupported voice; expect `401` and `400`
   respectively.
