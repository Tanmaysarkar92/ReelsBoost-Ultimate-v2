
from services.database import get_db
from services.token_security import encrypt_token, decrypt_token


SUPPORTED_PLATFORMS = {"facebook", "youtube"}


def save_social_account(
    user_id,
    platform,
    account_name,
    account_id,
    access_token,
):
    """Save or update one user's encrypted social account."""

    platform = str(platform or "").strip().lower()
    account_name = str(account_name or "").strip()
    account_id = str(account_id or "").strip()

    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("Unsupported social platform")

    if not user_id or not account_id or not access_token:
        raise ValueError("Required account information is missing")

    encrypted_token = encrypt_token(access_token)

    with get_db() as db:
        existing = db.execute(
            """
            SELECT id
            FROM social_accounts
            WHERE user_id = %s
              AND platform = %s
              AND account_id = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id, platform, account_id),
        ).fetchone()

        if existing:
            db.execute(
                """
                UPDATE social_accounts
                SET account_name = %s,
                    access_token = %s,
                    connected = 1,
                    connected_at = CURRENT_TIMESTAMP
                WHERE id = %s
                """,
                (account_name, encrypted_token, existing["id"]),
            )
        else:
            db.execute(
                """
                INSERT INTO social_accounts (
                    user_id,
                    platform,
                    account_name,
                    account_id,
                    access_token,
                    connected,
                    connected_at
                )
                VALUES (%s, %s, %s, %s, %s, 1, CURRENT_TIMESTAMP)
                """,
                (
                    user_id,
                    platform,
                    account_name,
                    account_id,
                    encrypted_token,
                ),
            )

    return {"success": True}


def get_social_accounts(user_id):
    """Return connected accounts without exposing tokens."""

    with get_db() as db:
        rows = db.execute(
            """
            SELECT id, platform, account_name, account_id,
                   connected, connected_at
            FROM social_accounts
            WHERE user_id = %s AND connected = 1
            ORDER BY id DESC
            """,
            (user_id,),
        ).fetchall()

    return [dict(row) for row in rows]


def get_social_token(user_id, platform, account_id):
    """Retrieve and decrypt one connected account's token."""

    platform = str(platform or "").strip().lower()

    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("Unsupported social platform")

    with get_db() as db:
        row = db.execute(
            """
            SELECT access_token
            FROM social_accounts
            WHERE user_id = %s
              AND platform = %s
              AND account_id = %s
              AND connected = 1
            ORDER BY id DESC
            LIMIT 1
            """,
            (user_id, platform, account_id),
        ).fetchone()

    if not row or not row["access_token"]:
        return None

    return decrypt_token(row["access_token"])


def disconnect_social_account(user_id, platform, account_id):
    """Disconnect an account and remove its stored token."""

    platform = str(platform or "").strip().lower()

    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError("Unsupported social platform")

    with get_db() as db:
        result = db.execute(
            """
            UPDATE social_accounts
            SET connected = 0,
                access_token = ''
            WHERE user_id = %s
              AND platform = %s
              AND account_id = %s
            """,
            (user_id, platform, account_id),
        )

    return result.rowcount > 0
