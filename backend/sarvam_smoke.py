"""Make one live Saaras request with synthetic speech generated on Windows."""

import asyncio
import base64
import io
import json
import subprocess

import httpx
from sarvamai import AsyncSarvamAI
from sarvamai.core.api_error import ApiError

from app.config import Settings


def sample_audio() -> bytes:
    command = """
    $ErrorActionPreference = 'Stop'
    Add-Type -AssemblyName System.Speech
    $sample = [IO.MemoryStream]::new()
    $voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
    try {
        $voice.SetOutputToWaveStream($sample)
        $voice.Speak('Two samosas, please.')
        $voice.SetOutputToNull()
        [Convert]::ToBase64String($sample.ToArray())
    } finally {
        $voice.Dispose()
        $sample.Dispose()
    }
    """
    encoded = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command])
    return base64.b64decode(encoded.strip(), validate=True)


async def main() -> None:
    settings = Settings()
    key = settings.sarvam_api_key.get_secret_value()
    if not key.strip() or not settings.sarvam_audio_retention_verified:
        raise SystemExit("Configure the Sarvam key and verify audio retention first.")

    with io.BytesIO(sample_audio()) as audio:
        async with httpx.AsyncClient(timeout=3.0, follow_redirects=False) as transport:
            client = AsyncSarvamAI(api_subscription_key=key, httpx_client=transport, timeout=3.0)
            try:
                response = await client.speech_to_text.transcribe(
                    file=("sample.wav", audio, "audio/wav"), model="saaras:v4", language_code="unknown",
                    mode=settings.sarvam_asr_mode, keyterms=["Samosa", "Ginger Tea"],
                    request_options={"max_retries": 0},
                )
            except ApiError as error:
                raise SystemExit(f"Sarvam returned HTTP {error.status_code}.") from None
            except httpx.HTTPError:
                raise SystemExit("Could not reach Sarvam within the configured timeout.") from None
    print(json.dumps({"transcript": response.transcript, "language_code": response.language_code}))


if __name__ == "__main__":
    asyncio.run(main())
