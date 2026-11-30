from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = BACKEND_DIR.parent / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///./skipq.db"
    voice_provider: Literal["mock", "sarvam"] = "mock"
    daily_voice_cap_per_shop: int = Field(default=500, ge=0)
    sarvam_api_key: SecretStr = SecretStr("")
    sarvam_asr_mode: Literal["codemix", "translate"] = "codemix"
    sarvam_audio_retention_verified: bool = False
    payment_provider: Literal["mock", "razorpay"] = "mock"
    app_env: Literal["development", "production"] = "production"
    dev_console_otp: bool = False
    allowed_origins: str = "https://localhost:5173,https://127.0.0.1:5173"
    jwt_secret: SecretStr = SecretStr("")
    qr_hmac_secret: SecretStr = SecretStr("")
    gateway_encryption_key: SecretStr = SecretStr("")

    def cors_origins(self) -> list[str]:
        origins = list(dict.fromkeys(origin.strip() for origin in self.allowed_origins.split(",")))
        for origin in origins:
            parts = urlsplit(origin)
            if (
                "*" in origin
                or parts.scheme not in {"http", "https"}
                or not parts.hostname
                or parts.username is not None
                or parts.path
                or parts.query
                or parts.fragment
                or origin != f"{parts.scheme}://{parts.netloc}"
                or any(character.isspace() for character in origin)
            ):
                raise ValueError("ALLOWED_ORIGINS must contain explicit HTTP(S) origins")
            _ = parts.port
        return origins

    def validate_auth_settings(self) -> None:
        jwt_key = self.jwt_secret.get_secret_value()
        qr_key = self.qr_hmac_secret.get_secret_value()
        if (
            any(len(key.encode()) < 32 or key.startswith("replace-") for key in (jwt_key, qr_key))
            or jwt_key == qr_key
        ):
            raise ValueError("JWT_SECRET and QR_HMAC_SECRET must be distinct random secrets")
        if self.dev_console_otp and self.app_env != "development":
            raise ValueError("DEV_CONSOLE_OTP requires APP_ENV=development")
