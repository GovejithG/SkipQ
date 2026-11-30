"""Start isolated mock services for the local Playwright rehearsal."""

import os
import sqlite3
import sys
from pathlib import Path
from secrets import token_urlsafe

import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet

from app.db import make_engine
from app.models import User
from app.modules.auth_rbac.security import PASSWORD_HASH
from app.seed import DEMO_SHOP_ID, seed_demo


def main() -> None:
    database = Path(os.environ["SKIPQ_E2E_DB"]).resolve()
    if database.name != "skipq.db" or not database.parent.name.startswith("skipq-e2e-"):
        raise SystemExit("Expected the isolated Playwright database")
    if len(sys.argv) == 3 and sys.argv[1] == "expire":
        with sqlite3.connect(database.as_uri() + "?mode=rw", uri=True) as connection:
            changed = connection.execute(
                "UPDATE checkout_attempts SET expires_at = CURRENT_TIMESTAMP WHERE order_id = ?",
                (sys.argv[2],),
            ).rowcount
            if changed != 1:
                raise SystemExit("Expected one checkout to expire")
        return

    with database.open("xb"):
        pass
    os.environ.update(
        DATABASE_URL=f"sqlite:///{database.as_posix()}", APP_ENV="development",
        ALLOWED_ORIGINS="http://127.0.0.1:5177", VOICE_PROVIDER="mock", PAYMENT_PROVIDER="mock",
        DEV_CONSOLE_OTP="false", DAILY_VOICE_CAP_PER_SHOP="500",
        JWT_SECRET=token_urlsafe(48), QR_HMAC_SECRET=token_urlsafe(48),
        GATEWAY_ENCRYPTION_KEY=Fernet.generate_key().decode(),
    )
    command.upgrade(Config("alembic.ini"), "head")
    engine = make_engine(os.environ["DATABASE_URL"])
    with engine.begin() as connection:
        seed_demo(connection)
        connection.execute(User.__table__.insert().values(
            shop_id=DEMO_SHOP_ID, role="OWNER", email="owner@example.test",
            password_hash=PASSWORD_HASH.hash("Playwright fixture password 42!"),
        ))
    engine.dispose()
    uvicorn.run("app.main:app", host="127.0.0.1", port=8017, log_level="warning")


if __name__ == "__main__":
    main()
