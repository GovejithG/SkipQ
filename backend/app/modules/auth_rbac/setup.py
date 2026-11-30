import argparse
from getpass import getpass
from secrets import token_urlsafe

import sqlalchemy as sa
from cryptography.fernet import Fernet

from app.config import ENV_FILE, Settings
from app.db import make_engine
from app.models import Shop, User

from .schemas import normalize_login
from .security import PASSWORD_HASH, Role


def init_local() -> None:
    template = ENV_FILE.with_name(".env.example").read_text(encoding="utf-8")
    values = {
        "APP_ENV": "development",
        "JWT_SECRET": token_urlsafe(48),
        "QR_HMAC_SECRET": token_urlsafe(48),
        "GATEWAY_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    }
    lines = []
    for line in template.splitlines():
        name, _, _ = line.partition("=")
        lines.append(f"{name}={values[name]}" if name in values else line)
    try:
        with ENV_FILE.open("x", encoding="utf-8") as env_file:
            env_file.write("\n".join(lines) + "\n")
    except FileExistsError as error:
        raise SystemExit("The local environment file already exists.") from error
    print("Created the local environment file with distinct random secrets.")


def create_owner(shop_id: str, identifier: str, otp: bool) -> None:
    settings = Settings()
    if otp and not (settings.app_env == "development" and settings.dev_console_otp):
        raise SystemExit("Owner OTP provisioning requires local development console OTP.")
    if "@" in identifier:
        parts = identifier.split("@")
        if len(parts) != 2 or not all(parts) or len(identifier) > 320:
            raise SystemExit("Enter a valid email address.")
        contact = {"email": identifier}
    elif (
        identifier.removeprefix("+").isascii()
        and identifier.removeprefix("+").isdigit()
        and len(identifier) <= 32
    ):
        contact = {"phone": identifier}
    else:
        raise SystemExit("Enter an email address or phone number.")

    password = getpass("Owner password (12–128 characters): ")
    if not 12 <= len(password) <= 128 or password != getpass("Confirm password: "):
        raise SystemExit("Password requirements or confirmation failed.")
    password_hash = PASSWORD_HASH.hash(password)
    engine = make_engine(settings.database_url)
    try:
        with engine.begin() as connection:
            if not connection.scalar(sa.select(Shop.id).where(Shop.id == shop_id, Shop.active)):
                raise SystemExit("Active shop not found. Apply migrations and seed the demo first.")
            users = User.__table__
            field, value = next(iter(contact.items()))
            if connection.scalar(sa.select(users.c.id).where(
                users.c.shop_id == shop_id, users.c[field] == value,
            )):
                raise SystemExit("That identifier already exists for this shop.")
            connection.execute(users.insert().values(
                shop_id=shop_id, role=Role.OWNER, password_hash=password_hash,
                otp_enabled=otp, **contact,
            ))
    finally:
        engine.dispose()
    print("Owner created.")


def main() -> None:
    parser = argparse.ArgumentParser(description="SkipQ authentication setup")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init-local")
    owner = commands.add_parser("create-owner")
    owner.add_argument("shop_id")
    owner.add_argument("identifier")
    owner.add_argument("--otp", action="store_true")
    args = parser.parse_args()
    if args.command == "init-local":
        init_local()
    else:
        create_owner(args.shop_id, normalize_login(args.identifier), args.otp)


if __name__ == "__main__":
    main()
