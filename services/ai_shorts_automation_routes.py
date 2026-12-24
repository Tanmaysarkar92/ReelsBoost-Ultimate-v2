
import hmac
import logging
import os

from flask import Blueprint, request, jsonify, session

from services.ai_shorts_automation import (
    enqueue_video,
    init_youtube_automation_tables,
    recover_stale_jobs,
    process_due_jobs,
)
from services.database import get_db


logger = logging.getLogger("ReelsBoost")

ai_shorts_automation_routes = Blueprint(
    "ai_shorts_automation_routes",
    __name__,
)


def _get_user_id():
    """Use the existing ReelsBoost Flask session authentication."""
    user_id = session.get("user_id")

    if not user_id:
        return None

    try:
        return int(user_id)
    except (TypeError, ValueError):
        return None


def _ensure_tables():
    init_youtube_automation_tables()


@ai_shorts_automation_routes.route(
    "/api/ai-shorts/automation/schedule",
    methods=["POST"],
)
def schedule_youtube_video():

    user_id = _get_user_id()

    if not user_id:
        return jsonify({
            "success": False,
            "error": "Authentication required",
        }), 401

    try:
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
                "error": "Missing required scheduling fields",
            }), 400

        if not isinstance(tags, list):
            return jsonify({
                "success": False,
                "error": "Tags must be a list",
            }), 400

        _ensure_tables()

        result = enqueue_video(
            user_id=user_id,
            account_id=account_id,
            video_uri=video_uri,
            title=title,
            description=description,
            tags=tags,
            publish_at=publish_at,
        )

        return jsonify(result), 200

    except PermissionError as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 403

    except ValueError as exc:
        return jsonify({
            "success": False,
            "error": str(exc),
        }), 400

    except Exception:
        logger.exception("YouTube automation scheduling failed")

        return jsonify({
            "success": False,
            "error": "Unable to schedule video",
        }), 500


@ai_shorts_automation_routes.route(
    "/api/ai-shorts/automation/jobs",
    methods=["GET"],
)
def get_automation_jobs():

    user_id = _get_user_id()

    if not user_id:
        return jsonify({
            "success": False,
            "error": "Authentication required",
        }), 401

    try:
        _ensure_tables()

        with get_db() as db:
            rows = db.execute(
                """
                SELECT *
                FROM youtube_publish_jobs
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT 50
                """,
                (user_id,),
            ).fetchall()

        jobs = []

        for row in rows:
            job = dict(row)

            if job.get("id") is not None:
                job["id"] = str(job["id"])

            jobs.append(job)

        return jsonify({
            "success": True,
            "jobs": jobs,
        }), 200

    except Exception:
        logger.exception("Unable to retrieve YouTube automation jobs")

        return jsonify({
            "success": False,
            "error": "Unable to retrieve automation jobs",
        }), 500


@ai_shorts_automation_routes.route(
    "/api/internal/youtube-worker/run",
    methods=["POST"],
)
def run_youtube_worker():

    expected_secret = os.environ.get(
        "REELSBOOST_WORKER_SECRET",
        "",
    )

    supplied_secret = request.headers.get(
        "X-ReelsBoost-Worker-Secret",
        "",
    )

    if (
        not expected_secret
        or not supplied_secret
        or not hmac.compare_digest(
            expected_secret,
            supplied_secret,
        )
    ):
        return jsonify({
            "success": False,
            "error": "Unauthorized",
        }), 401

    try:
        _ensure_tables()

        recovered = recover_stale_jobs()

        results = process_due_jobs(limit=2)

        return jsonify({
            "success": True,
            "recovered_jobs": recovered,
            "processed_count": len(results),
            "results": results,
        }), 200

    except Exception:
        logger.exception("YouTube worker execution failed")

        return jsonify({
            "success": False,
            "error": "Worker execution failed",
        }), 500

