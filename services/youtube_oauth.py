
import os
import secrets
import logging

from flask import (
    Blueprint,
    redirect,
    request,
    session,
    jsonify,
)

from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

from services.social_accounts import (
    save_social_account,
    get_social_accounts,
)

logger = logging.getLogger("ReelsBoost")

youtube_oauth = Blueprint(
    "youtube_oauth",
    __name__,
    url_prefix="/api/social/youtube",
)

CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")

REDIRECT_URI = os.getenv(
    "GOOGLE_REDIRECT_URI",
    "https://reelsboost-ultimate-v2.onrender.com/api/social/youtube/callback",
)

SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def get_client_config():
    if not CLIENT_ID or not CLIENT_SECRET:
        raise RuntimeError(
            "Google OAuth credentials are missing"
        )

    return {
        "web": {
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [REDIRECT_URI],
        }
    }


def create_flow(state=None, code_verifier=None):
    flow = Flow.from_client_config(
        get_client_config(),
        scopes=SCOPES,
        state=state,
        code_verifier=code_verifier,
    )

    flow.redirect_uri = REDIRECT_URI
    return flow


@youtube_oauth.get("/connect")
def connect_youtube():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "success": False,
            "message": "Please login first",
        }), 401

    state = secrets.token_urlsafe(32)
    session["youtube_oauth_state"] = state

    flow = create_flow(state=state)

    authorization_url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
    )

    # Save PKCE verifier for the callback
    session["youtube_oauth_code_verifier"] = (
        flow.code_verifier
    )

    return redirect(authorization_url)


@youtube_oauth.get("/callback")
def youtube_callback():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "success": False,
            "message": "Login session expired",
        }), 401

    expected_state = session.pop(
        "youtube_oauth_state",
        None,
    )

    received_state = request.args.get("state")

    if not expected_state or not received_state:
        return jsonify({
            "success": False,
            "message": "OAuth state missing",
        }), 400

    if not secrets.compare_digest(
        expected_state,
        received_state,
    ):
        return jsonify({
            "success": False,
            "message": "Invalid OAuth state",
        }), 400

    if request.args.get("error"):
        session.pop("youtube_oauth_code_verifier", None)

        return jsonify({
            "success": False,
            "message": (
                "YouTube authorization was cancelled or denied"
            ),
        }), 400

    try:
        code_verifier = session.pop(
            "youtube_oauth_code_verifier",
            None,
        )

        if not code_verifier:
            return jsonify({
                "success": False,
                "message": (
                    "OAuth code verifier missing. "
                    "Please reconnect."
                ),
            }), 400

        flow = create_flow(
            state=expected_state,
            code_verifier=code_verifier,
        )

        flow.fetch_token(
            authorization_response=request.url,
        )

        credentials = flow.credentials

        youtube = build(
            "youtube",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )

        response = youtube.channels().list(
            part="snippet",
            mine=True,
        ).execute()

        channels = response.get("items", [])

        if not channels:
            return jsonify({
                "success": False,
                "message": "No YouTube channel found",
            }), 400

        channel = channels[0]

        channel_id = channel["id"]
        channel_name = channel["snippet"]["title"]

        save_social_account(
            user_id=user_id,
            platform="youtube",
            account_name=channel_name,
            account_id=channel_id,
            access_token=credentials.to_json(),
        )

        logger.info(
            "YouTube account connected for user_id=%s",
            user_id,
        )

        return redirect(
            "/dashboard?youtube=connected"
        )

    except Exception:
        logger.exception(
            "YouTube OAuth callback failed"
        )

        return jsonify({
            "success": False,
            "message": (
                "YouTube connection failed. Please try again."
            ),
        }), 500


@youtube_oauth.get("/status")
def youtube_status():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "success": False,
            "message": "Please login first",
        }), 401

    accounts = get_social_accounts(user_id)

    youtube_accounts = [
        {
            "platform": account["platform"],
            "account_name": account["account_name"],
            "account_id": account["account_id"],
            "connected": bool(account["connected"]),
        }
        for account in accounts
        if account["platform"] == "youtube"
    ]

    return jsonify({
        "success": True,
        "accounts": youtube_accounts,
    })
