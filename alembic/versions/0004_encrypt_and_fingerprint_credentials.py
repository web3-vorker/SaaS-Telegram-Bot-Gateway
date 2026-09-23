"""encrypt credentials and add token fingerprint

Revision ID: 0004_encrypt_and_fingerprint_credentials
Revises: 0003_encrypt_telegram_credentials
Create Date: 2026-09-13
"""
from typing import Sequence, Union
import hashlib
import os

from alembic import op
import sqlalchemy as sa
from cryptography.fernet import Fernet, InvalidToken


revision: str = "0004_encrypt_and_fingerprint_credentials"
down_revision: Union[str, Sequence[str], None] = "0003_encrypt_telegram_credentials"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _cipher() -> Fernet:
    key = os.getenv("GATEWAY_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("GATEWAY_ENCRYPTION_KEY is required for credential migration")
    try:
        return Fernet(key.encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise RuntimeError(
            "GATEWAY_ENCRYPTION_KEY must be a valid Fernet key; "
            "generate one with Fernet.generate_key()"
        ) from exc


def _encrypt_if_needed(cipher: Fernet, value: str) -> str:
    try:
        cipher.decrypt(value.encode("utf-8"))
        return value
    except InvalidToken:
        if value.startswith(("$2a$", "$2b$", "$2y$")):
            raise RuntimeError(
                "Cannot migrate bcrypt credential; re-register the affected bot"
            )
        return cipher.encrypt(value.encode("utf-8")).decode("utf-8")


def _fingerprint(value: str) -> str:
    key = os.environ["GATEWAY_ENCRYPTION_KEY"]
    return hashlib.sha256(key.encode("utf-8") + b":" + value.encode("utf-8")).hexdigest()


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    columns = {column["name"] for column in inspector.get_columns("telegram_bots")}
    if "bot_token_fingerprint" not in columns:
        op.add_column(
            "telegram_bots",
            sa.Column("bot_token_fingerprint", sa.String(length=64), nullable=True),
        )

    rows = connection.execute(
        sa.text(
            "SELECT id, bot_token_encrypted, api_key_encrypted "
            "FROM telegram_bots"
        )
    ).mappings().all()
    cipher = _cipher()
    for row in rows:
        token = _encrypt_if_needed(cipher, row["bot_token_encrypted"])
        api_key = _encrypt_if_needed(cipher, row["api_key_encrypted"])
        try:
            plain_token = cipher.decrypt(token.encode("utf-8")).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError("Unable to decrypt migrated bot token") from exc
        connection.execute(
            sa.text(
                "UPDATE telegram_bots SET bot_token_encrypted=:token, "
                "api_key_encrypted=:api_key, bot_token_fingerprint=:fingerprint "
                "WHERE id=:id"
            ),
            {
                "id": row["id"],
                "token": token,
                "api_key": api_key,
                "fingerprint": _fingerprint(plain_token),
            },
        )

    with op.batch_alter_table("telegram_bots") as batch:
        batch.alter_column("bot_token_fingerprint", nullable=False)

    index_names = {
        index["name"] for index in sa.inspect(connection).get_indexes("telegram_bots")
    }
    if "ix_telegram_bots_bot_token_fingerprint" not in index_names:
        op.create_index(
            "ix_telegram_bots_bot_token_fingerprint",
            "telegram_bots",
            ["bot_token_fingerprint"],
            unique=True,
        )


def downgrade() -> None:
    op.drop_index(
        "ix_telegram_bots_bot_token_fingerprint",
        table_name="telegram_bots",
    )
    op.drop_column("telegram_bots", "bot_token_fingerprint")
