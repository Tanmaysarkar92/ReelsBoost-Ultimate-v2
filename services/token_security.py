
import os
import base64
import logging

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger("ReelsBoost")


def get_cipher():
    key = os.getenv("SOCIAL_TOKEN_ENCRYPTION_KEY")

    if not key:
        raise RuntimeError(
            "SOCIAL_TOKEN_ENCRYPTION_KEY is not configured"
        )

    try:
        return Fernet(key.encode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            "Invalid social token encryption key"
        ) from exc


def encrypt_token(token):
    if not token:
        raise ValueError("Token cannot be empty")

    cipher = get_cipher()

    encrypted = cipher.encrypt(
        token.encode("utf-8")
    )

    return encrypted.decode("utf-8")


def decrypt_token(encrypted_token):
    if not encrypted_token:
        return None

    cipher = get_cipher()

    try:
        decrypted = cipher.decrypt(
            encrypted_token.encode("utf-8")
        )

        return decrypted.decode("utf-8")

    except InvalidToken:
        logger.error("Social token decryption failed")
        raise ValueError("Unable to decrypt social token")
