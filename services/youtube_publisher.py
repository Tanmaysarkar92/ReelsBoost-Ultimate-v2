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


def is_youtube_owner_admin(user_id):
    """
    Trusted server-side owner access.
    Owner ID must be configured in Render environment.
    """

    owner_user_id = os.environ.get(
        "YOUTUBE_OWNER_USER_ID", ""
    ).strip()

    if not owner_user_id or user_id is None:
        return False

    return str(user_id).strip() == owner_user_id


def check_youtube_auto_post_plan(user_id):
    """
    Allow trusted owner admin access.
    Other users require an active Pro or Business subscription.
    """

    if is_youtube_owner_admin(user_id):
        logger.info(
            "YouTube owner admin access granted for user_id=%s",
            user_id,
        )
        return "owner_admin"

    with get_db() as db:
        user = db.execute(
            """
            SELECT
                u.plan AS user_plan,
                s.plan AS subscription_plan,
                s.status AS subscription_status
            FROM users u
            LEFT JOIN LATERAL (
                SELECT plan, status
                FROM subscriptions
                WHERE user_id = u.id
                ORDER BY created_at DESC
                LIMIT 1
            ) s ON TRUE
            WHERE u.id = %s
            """,
            (user_id,),
        ).fetchone()

    if not user:
        raise ValueError("User not found")

    subscription_plan = user["subscription_plan"]
    subscription_status = user["subscription_status"]

    if subscription_plan is not None:
        if str(subscription_status or "").lower() != "active":
            raise PermissionError(
                "An active Pro or Business subscription is required"
            )

        plan_name = str(subscription_plan).lower()

    else:
        plan_name = str(user["user_plan"] or "free").lower()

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
                    "YouTube refresh token is unavailable. "
                    "Please reconnect YouTube."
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

    Scheduled videos are uploaded as private with a future
    publishAt timestamp.
    """

    # Backend plan verification, including trusted owner access.
    check_youtube_auto_post_plan(user_id)

    # Validate video
    video_file = Path(video_path)

    if not video_file.is_file():
        raise FileNotFoundError("Video file not found")

    if video_file.suffix.lower() != ".mp4":
        raise ValueError("Only MP4 video files are supported")

    if not title or not str(title).strip():
        raise ValueError("Video title is required")

    title = str(title).strip()

    if len(title) > 100:
        raise ValueError("YouTube title cannot exceed 100 characters")

    tags = tags or []

    if not isinstance(tags, list):
        raise ValueError("Tags must be provided as a list")

    # Validate scheduled publishing time
    scheduled_time = None

    if publish_at:
        if isinstance(publish_at, str):
            try:
                scheduled_time = datetime.fromisoformat(
                    publish_at.replace("Z", "+00:00")
                )
            except ValueError as exc:
                raise ValueError(
                    "Invalid scheduled publishing time"
                ) from exc

        elif isinstance(publish_at, datetime):
            scheduled_time = publish_at

        else:
            raise ValueError(
                "Invalid scheduled publishing time"
            )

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
        "title": title,
        "description": str(description or ""),
        "categoryId": str(category_id),
    }

    if tags:
        snippet["tags"] = [
            str(tag).strip()
            for tag in tags
            if str(tag).strip()
        ]

    # Do not force a Made for Kids declaration.
    # YouTube will use its applicable audience-setting behavior.
    status = {
        "privacyStatus": privacy_status,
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

        
