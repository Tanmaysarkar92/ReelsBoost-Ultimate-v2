
import os
import json
import logging

from pathlib import Path
from datetime import datetime, timezone

from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from services.database import get_db
from services.plans import has_feature
from services.social_accounts import (
    get_social_accounts,
    get_social_token,
    save_social_account,
)

logger = logging.getLogger("ReelsBoost")

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def check_youtube_auto_post_plan(user_id):
    """Allow YouTube Auto Post only for Pro and Business."""

    with get_db() as db:
        user = db.execute(
            "SELECT plan FROM users WHERE id = %s",
            (user_id,),
        ).fetchone()

    if not user:
        raise ValueError("User not found")

    plan_name = str(user["plan"] or "free").lower()

    if not has_feature(plan_name, "youtube_auto_post"):
        raise PermissionError(
            "YouTube Auto Post requires a Pro or Business plan"
        )

    return plan_name


def get_customer_youtube_service(user_id, account_id):
    """Load and refresh the customer's saved YouTube credentials."""

    accounts = get_social_accounts(user_id)

    account = next(
        (
            item for item in accounts
            if item["platform"] == "youtube"
            and item["account_id"] == account_id
            and item["connected"]
        ),
        None,
    )

    if not account:
        raise ValueError("Connected YouTube account not found")

    token_json = get_social_token(
        user_id=user_id,
        platform="youtube",
        account_id=account_id,
    )

    if not token_json:
        raise ValueError("YouTube credentials not found")

    try:
        token_info = json.loads(token_json)

        credentials = Credentials.from_authorized_user_info(
            token_info,
            scopes=YOUTUBE_SCOPES,
        )

        if credentials.expired:
            if not credentials.refresh_token:
                raise ValueError(
                    "YouTube refresh token is unavailable. Reconnect YouTube."
                )

            credentials.refresh(Request())

            save_social_account(
                user_id=user_id,
                platform="youtube",
                account_name=account["account_name"],
                account_id=account_id,
                access_token=credentials.to_json(),
            )

        return build(
            "youtube",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )

    except Exception:
        logger.exception(
            "Unable to prepare YouTube service for user_id=%s",
            user_id,
        )
        raise


def publish_youtube_video(
    user_id,
    account_id,
    video_path,
    title,
    description="",
    tags=None,
    privacy_status="public",
    publish_at=None,
    category_id="22",
):
    """
    Upload a video to the customer's connected YouTube channel.

    publish_at:
        Optional future datetime or ISO-8601 datetime string.
        Scheduled videos are uploaded as private and published later.
    """

    # Check plan permission
    check_youtube_auto_post_plan(user_id)

    # Validate video file
    video_file = Path(video_path)

    if not video_file.is_file():
        raise FileNotFoundError("Video file not found")

    if video_file.suffix.lower() != ".mp4":
        raise ValueError("Only MP4 video files are supported")

    if not title or not str(title).strip():
        raise ValueError("Video title is required")

    tags = tags or []

    if not isinstance(tags, list):
        raise ValueError("Tags must be provided as a list")

    # Validate publishing time
    scheduled_time = None

    if publish_at:
        if isinstance(publish_at, str):
            scheduled_time = datetime.fromisoformat(
                publish_at.replace("Z", "+00:00")
            )
        elif isinstance(publish_at, datetime):
            scheduled_time = publish_at
        else:
            raise ValueError("Invalid scheduled publishing time")

        if scheduled_time.tzinfo is None:
            raise ValueError(
                "Scheduled publishing time must include a timezone"
            )

        scheduled_time = scheduled_time.astimezone(timezone.utc)

        if scheduled_time <= datetime.now(timezone.utc):
            raise ValueError(
                "Scheduled publishing time must be in the future"
            )

        privacy_status = "private"

    if privacy_status not in ("public", "private", "unlisted"):
        raise ValueError("Invalid YouTube privacy status")

    # Get customer-specific YouTube service
    youtube = get_customer_youtube_service(
        user_id=user_id,
        account_id=account_id,
    )

    snippet = {
        "title": str(title).strip(),
        "description": str(description or ""),
        "categoryId": str(category_id),
    }

    if tags:
        snippet["tags"] = [str(tag) for tag in tags]

    status = {
        "privacyStatus": privacy_status,
        "selfDeclaredMadeForKids": False,
    }

    if scheduled_time:
        status["publishAt"] = (
            scheduled_time.isoformat(timespec="seconds")
            .replace("+00:00", "Z")
        )

    body = {
        "snippet": snippet,
        "status": status,
    }

    media = MediaFileUpload(
        str(video_file),
        mimetype="video/mp4",
        resumable=True,
    )

    try:
        upload_request = youtube.videos().insert(
            part="snippet,status",
            body=body,
            media_body=media,
        )

        response = upload_request.execute()

        video_id = response.get("id")

        if not video_id:
            raise RuntimeError(
                "YouTube did not return a video ID"
            )

        logger.info(
            "YouTube video uploaded for user_id=%s",
            user_id,
        )

        return {
            "success": True,
            "platform": "youtube",
            "video_id": video_id,
            "channel_id": account_id,
            "privacy_status": privacy_status,
            "scheduled": bool(scheduled_time),
            "publish_at": (
                scheduled_time.isoformat()
                if scheduled_time else None
            ),
            "video_url": (
                f"https://www.youtube.com/watch?v={video_id}"
            ),
        }

    except Exception:
        logger.exception(
            "YouTube video upload failed for user_id=%s",
            user_id,
        )
        raise
        
