
import json
import logging
import os
import uuid
from datetime import datetime, timedelta, timezone

from services.database import get_db
from services.social_accounts import get_social_accounts
from services.youtube_publisher import (
    check_youtube_auto_post_plan,
    publish_youtube_video,
)

logger = logging.getLogger("ReelsBoost")

MAX_ATTEMPTS = 4
RETRY_MINUTES = (2, 10, 30, 120)
STALE_PROCESSING_MINUTES = 30


def _utc_now():
    return datetime.now(timezone.utc)


def _as_utc(value):
    """Accept an aware datetime or ISO-8601 string; reject naive times."""
    if isinstance(value, str):
        value = value.strip().replace("Z", "+00:00")
        value = datetime.fromisoformat(value)

    if not isinstance(value, datetime):
        raise ValueError(
            "publish_at must be a timezone-aware datetime or ISO string"
        )

    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "publish_at must include a timezone, e.g. +05:30"
        )

    return value.astimezone(timezone.utc)


def init_youtube_automation_tables():
    """Create the persistent queue table; safe to call more than once."""

    statement = """
    CREATE TABLE IF NOT EXISTS youtube_publish_jobs (
        id UUID PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        account_id TEXT NOT NULL,
        video_uri TEXT NOT NULL,
        title VARCHAR(100) NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        tags JSONB NOT NULL DEFAULT '[]'::jsonb,
        publish_at TIMESTAMPTZ NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'queued',
        attempts INTEGER NOT NULL DEFAULT 0,
        next_attempt_at TIMESTAMPTZ NOT NULL,
        youtube_video_id TEXT,
        last_error TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
        completed_at TIMESTAMPTZ
    )
    """

    index_statement = """
    CREATE INDEX IF NOT EXISTS idx_youtube_publish_jobs_due
    ON youtube_publish_jobs (status, next_attempt_at, publish_at)
    """

    with get_db() as db:
        db.execute(statement)
        db.execute(index_statement)


def enqueue_video(
    user_id,
    video_uri,
    title,
    publish_at,
    description="",
    tags=None,
    account_id=None,
    idempotency_key=None,
):
    """
    Add an existing MP4/video URI to the persistent schedule queue.

    video_uri must be a durable object-storage URI, or a local path
    guaranteed to survive until processing.
    """

    if not user_id:
        raise ValueError("user_id is required")

    video_uri = str(video_uri or "").strip()
    title = str(title or "").strip()
    description = str(description or "")
    tags = tags or []

    if not video_uri:
        raise ValueError("video_uri is required")

    if not title or len(title) > 100:
        raise ValueError("title must contain 1-100 characters")

    if not isinstance(tags, list) or any(
        not isinstance(tag, str) for tag in tags
    ):
        raise ValueError("tags must be a list of strings")

    scheduled_time = _as_utc(publish_at)

    if scheduled_time <= _utc_now() + timedelta(minutes=2):
        raise ValueError(
            "publish_at must be at least 2 minutes in the future"
        )

    plan_result = check_youtube_auto_post_plan(str(user_id))

    if isinstance(plan_result, tuple):
        allowed = bool(plan_result[0])
        reason = plan_result[1] if len(plan_result) > 1 else None
    else:
        allowed = bool(plan_result)
        reason = None

    if not allowed:
        raise PermissionError(
            "YouTube Auto Post is not enabled for this account: "
            + str(reason or "plan restriction")
        )

    if not account_id:
        accounts = get_social_accounts(user_id)

        youtube_accounts = [
            item for item in accounts
            if item.get("platform") == "youtube"
            and item.get("connected")
        ]

        if not youtube_accounts:
            raise RuntimeError("No connected YouTube channel found")

        account_id = youtube_accounts[0].get("account_id")

    if not account_id:
        raise RuntimeError("YouTube account_id is missing")

    job_id = str(uuid.uuid4())

    with get_db() as db:

        if idempotency_key:
            existing = db.execute(
                """
                SELECT id
                FROM youtube_publish_jobs
                WHERE user_id = %s
                  AND video_uri = %s
                  AND title = %s
                  AND publish_at = %s
                  AND status IN ('queued', 'processing', 'published')
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (
                    user_id,
                    video_uri,
                    title,
                    scheduled_time,
                ),
            ).fetchone()

            if existing:
                return {
                    "success": True,
                    "job_id": str(existing["id"]),
                    "duplicate": True,
                }

        db.execute(
            """
            INSERT INTO youtube_publish_jobs (
                id,
                user_id,
                account_id,
                video_uri,
                title,
                description,
                tags,
                publish_at,
                status,
                attempts,
                next_attempt_at
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                %s::jsonb, %s, 'queued', 0,
                CURRENT_TIMESTAMP
            )
            """,
            (
                job_id,
                user_id,
                str(account_id),
                video_uri,
                title,
                description,
                json.dumps(tags),
                scheduled_time,
            ),
        )

    return {
        "success": True,
        "job_id": job_id,
        "duplicate": False,
    }


def recover_stale_jobs():
    """Recover jobs stuck in processing."""

    cutoff = _utc_now() - timedelta(
        minutes=STALE_PROCESSING_MINUTES
    )

    with get_db() as db:
        result = db.execute(
            """
            UPDATE youtube_publish_jobs
            SET status = 'queued',
                next_attempt_at = CURRENT_TIMESTAMP,
                last_error = COALESCE(last_error, '') ||
                    '\nRecovered after stale processing lock.',
                updated_at = CURRENT_TIMESTAMP
            WHERE status = 'processing'
              AND updated_at < %s
              AND attempts < %s
            """,
            (cutoff, MAX_ATTEMPTS),
        )

        return result.rowcount


def _claim_one_due_job():
    """
    Atomically claim one job.
    SKIP LOCKED prevents multiple workers claiming the same row.
    """

    with get_db() as db:
        row = db.execute(
            """
            SELECT *
            FROM youtube_publish_jobs
            WHERE status = 'queued'
              AND next_attempt_at <= CURRENT_TIMESTAMP
              AND publish_at > CURRENT_TIMESTAMP
            ORDER BY publish_at ASC, created_at ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """
        ).fetchone()

        if not row:
            return None

        db.execute(
            """
            UPDATE youtube_publish_jobs
            SET status = 'processing',
                attempts = attempts + 1,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (row["id"],),
        )

        claimed = dict(row)
        claimed["attempts"] = int(row["attempts"]) + 1

        return claimed


def _mark_failed(job, error):
    attempts = int(job.get("attempts") or 1)

    if attempts >= MAX_ATTEMPTS:
        status = "failed"
        next_attempt = _utc_now()
    else:
        status = "queued"

        delay = RETRY_MINUTES[
            min(attempts - 1, len(RETRY_MINUTES) - 1)
        ]

        next_attempt = _utc_now() + timedelta(minutes=delay)

    with get_db() as db:
        db.execute(
            """
            UPDATE youtube_publish_jobs
            SET status = %s,
                next_attempt_at = %s,
                last_error = %s,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (
                status,
                next_attempt,
                str(error)[:4000],
                job["id"],
            ),
        )


def _mark_published(job, result):
    video_id = (
        result.get("video_id")
        if isinstance(result, dict)
        else None
    )

    with get_db() as db:
        db.execute(
            """
            UPDATE youtube_publish_jobs
            SET status = 'published',
                youtube_video_id = %s,
                last_error = NULL,
                completed_at = CURRENT_TIMESTAMP,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
            """,
            (video_id, job["id"]),
        )


def process_due_jobs(limit=1):
    """
    Process up to limit due jobs.

    The stored video_uri must currently be a local readable file.
    Cloud object storage support requires a downloader.
    """

    try:
        limit = max(1, min(int(limit), 5))
    except (TypeError, ValueError):
        limit = 1

    results = []

    for _ in range(limit):
        job = _claim_one_due_job()

        if not job:
            break

        try:
            video_path = str(job["video_uri"])

            if not os.path.isfile(video_path):
                raise FileNotFoundError(
                    "Scheduled video file is unavailable. "
                    "Use durable object storage; Render Free local "
                    "files may disappear after restart."
                )

            publish_at = job["publish_at"]

            if publish_at.tzinfo is None:
                publish_at = publish_at.replace(
                    tzinfo=timezone.utc
                )

            result = publish_youtube_video(
                user_id=str(job["user_id"]),
                account_id=str(job["account_id"]),
                video_path=video_path,
                title=job["title"],
                description=job["description"] or "",
                tags=(
                    job["tags"]
                    if isinstance(job["tags"], list)
                    else json.loads(job["tags"] or "[]")
                ),
                privacy_status="private",
                publish_at=publish_at,
            )

            if (
                not isinstance(result, dict)
                or not result.get("success")
            ):
                raise RuntimeError(
                    (
                        result or {}
                    ).get(
                        "error",
                        "YouTube upload failed",
                    )
                    if isinstance(result, dict)
                    else "Unexpected YouTube publisher response"
                )

            _mark_published(job, result)

            results.append({
                "job_id": str(job["id"]),
                "status": "published",
                "video_id": result.get("video_id"),
            })

        except Exception as exc:
            logger.exception(
                "Scheduled YouTube job failed: job_id=%s",
                job.get("id"),
            )

            _mark_failed(job, exc)

            results.append({
                "job_id": str(job["id"]),
                "status": (
                    "retrying"
                    if int(job.get("attempts") or 1) < MAX_ATTEMPTS
                    else "failed"
                ),
                "error": str(exc)[:500],
            })

    return results

