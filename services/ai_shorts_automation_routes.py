
import json
from datetime import datetime

from flask import Blueprint, request, jsonify
from flask_login import login_required, current_user

from services.ai_shorts_automation import (
    enqueue_video,
    init_youtube_automation_tables,
)
from services.database import get_db


ai_shorts_automation_routes = Blueprint(
    "ai_shorts_automation_routes",
    __name__,
    url_prefix="/api/ai-shorts/automation",
)


def _user_id():
    return int(current_user.get_id())


def _ensure_tables():
    init_youtube_automation_tables()


@ai_shorts_automation_routes.route("/schedule", methods=["POST"])
@login_required
def schedule_video():
    try:
        _ensure_tables()

        data = request.get_json(silent=True) or {}

        account_id = data.get("account_id")
        video_uri = data.get("video_uri")
        title = data.get("title")
        description = data.get("description", "")
        tags = data.get("tags", [])
        publish_at = data.get("publish_at")

        if not all([account_id, video_uri, title, publish_at]):
            return jsonify({
                "success": False,
                "error": "account_id, video_uri, title and publish_at are required"
            }), 400

        if not isinstance(tags, list):
            return jsonify({
                "success": False,
                "error": "tags must be a list"
            }), 400

        try:
            scheduled_time = datetime.fromisoformat(
                publish_at.replace("Z", "+00:00")
            )
        except (ValueError, TypeError):
            return jsonify({
                "success": False,
                "error": "publish_at must be a valid ISO 8601 datetime"
            }), 400

        result = enqueue_video(
            user_id=_user_id(),
            account_id=str(account_id),
            video_uri=str(video_uri),
            title=str(title),
            description=str(description),
            tags=tags,
            publish_at=scheduled_time,
        )

        return jsonify({
            "success": True,
            "message": "Video scheduling request submitted",
            "result": result,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500


@ai_shorts_automation_routes.route("/jobs", methods=["GET"])
@login_required
def list_jobs():
    try:
        _ensure_tables()

        with get_db() as conn:
            cursor = conn.execute(
                """
                SELECT
                    id,
                    account_id,
                    video_uri,
                    title,
                    publish_at,
                    status,
                    attempts,
                    youtube_video_id,
                    last_error,
                    created_at,
                    updated_at
                FROM youtube_publish_jobs
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 50
                """,
                (_user_id(),),
            )

            columns = [item.name for item in cursor.description]
            rows = [
                dict(zip(columns, row))
                for row in cursor.fetchall()
            ]

        return jsonify({
            "success": True,
            "jobs": rows,
        }), 200

    except Exception as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 500
