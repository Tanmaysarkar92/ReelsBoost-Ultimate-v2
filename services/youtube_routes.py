
import os
import json
import tempfile
import logging

from flask import Blueprint, request, session, jsonify

from services.youtube_publisher import publish_youtube_video

logger = logging.getLogger("ReelsBoost")

youtube_routes = Blueprint(
    "youtube_routes",
    __name__,
    url_prefix="/api/youtube",
)


@youtube_routes.post("/upload")
def upload_video():
    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "success": False,
            "message": "Please login first",
        }), 401

    # Temporary diagnostic log: numeric account ID only.
    logger.info(
        "YOUTUBE_OWNER_ID_CHECK user_id=%s",
        user_id,
    )

    video = request.files.get("video")

    if not video or not video.filename:
        return jsonify({
            "success": False,
            "message": "Please select an MP4 video",
        }), 400

    if not video.filename.lower().endswith(".mp4"):
        return jsonify({
            "success": False,
            "message": "Only MP4 videos are supported",
        }), 400

    account_id = request.form.get("account_id", "").strip()
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "")
    publish_at = request.form.get("publish_at") or None
    privacy_status = request.form.get(
        "privacy_status", "private"
    )

    if not account_id or not title:
        return jsonify({
            "success": False,
            "message": "Channel ID and video title are required",
        }), 400

    try:
        tags = json.loads(request.form.get("tags", "[]"))

        if not isinstance(tags, list):
            raise ValueError("Tags must be a list")

    except (ValueError, TypeError):
        return jsonify({
            "success": False,
            "message": "Tags must be valid JSON list",
        }), 400

    temp_path = None

    try:
        with tempfile.NamedTemporaryFile(
            suffix=".mp4",
            delete=False,
        ) as temp_file:
            temp_path = temp_file.name
            video.save(temp_path)

        result = publish_youtube_video(
            user_id=user_id,
            account_id=account_id,
            video_path=temp_path,
            title=title,
            description=description,
            tags=tags,
            privacy_status=privacy_status,
            publish_at=publish_at,
        )

        return jsonify(result), 200

    except PermissionError as exc:
        return jsonify({
            "success": False,
            "message": str(exc),
        }), 403

    except (ValueError, FileNotFoundError) as exc:
        return jsonify({
            "success": False,
            "message": str(exc),
        }), 400

    except Exception:
        logger.exception(
            "YouTube upload route failed for user_id=%s",
            user_id,
        )

        return jsonify({
            "success": False,
            "message": "YouTube upload failed. Please try again.",
        }), 500

    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                logger.warning(
                    "Temporary video cleanup failed"
                )

