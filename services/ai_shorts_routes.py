
import os
import shutil
import logging
import tempfile
import hmac
import uuid
import threading

from flask import Blueprint, request, session, jsonify, send_file
from PIL import Image

from ai_shorts_generator import generate_ai_short


logger = logging.getLogger("ReelsBoost")

ai_shorts_routes = Blueprint(
    "ai_shorts_routes",
    __name__,
    url_prefix="/api/ai-shorts"
)

MAX_UPLOAD_SIZE = 60 * 1024 * 1024
MAX_IMAGES = 8
MAX_SCRIPT_LENGTH = 10000

ALLOWED_IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp"
}

ALLOWED_AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".aac"
}

# Initial Render Free implementation:
# Keep Gunicorn workers at 1.
JOBS = {}
JOBS_LOCK = threading.Lock()


def allowed_extension(filename, allowed):
    return os.path.splitext(filename.lower())[1] in allowed


def cleanup_folder(folder):
    if folder and os.path.isdir(folder):
        shutil.rmtree(folder, ignore_errors=True)


def is_authorized_owner():
    user_id = str(session.get("user_id") or "")
    owner_id = str(os.getenv("REELSBOOST_OWNER_USER_ID") or "")

    if not user_id or not owner_id:
        return False

    return hmac.compare_digest(user_id, owner_id)


def update_job(job_id, **values):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(values)


def run_generation(
    job_id,
    temp_folder,
    image_paths,
    script,
    music_path,
    subtitle_path,
    duration
):
    output_path = None

    try:
        update_job(
            job_id,
            status="processing",
            message="Generating AI voice and video..."
        )

        output_path = generate_ai_short(
            image_paths=image_paths,
            script=script,
            music_path=music_path,
            subtitle_path=subtitle_path,
            duration=duration
        )

        if not output_path or not os.path.isfile(output_path):
            raise RuntimeError("Video generation failed")

        file_size = os.path.getsize(output_path)

        if file_size <= 0:
            raise RuntimeError("Generated video is empty")

        # Save completed job details before cleaning input files.
        update_job(
            job_id,
            status="completed",
            message="Your video is ready.",
            output_path=output_path,
            file_size=file_size
        )

        logger.info(
            "AI Short job %s completed. Output: %s (%s bytes)",
            job_id,
            output_path,
            file_size
        )

        # The generated MP4 is separate from the input folder.
        # Keep the MP4; remove uploaded source files.
        try:
            if os.path.abspath(output_path).startswith(
                os.path.abspath(temp_folder) + os.sep
            ):
                logger.warning(
                    "Output is inside temp folder; skipping input cleanup."
                )
            else:
                cleanup_folder(temp_folder)
        except Exception:
            logger.exception("Could not clean AI Short input folder")

    except Exception:
        logger.exception("AI Short job %s failed", job_id)

        if output_path and os.path.isfile(output_path):
            try:
                os.remove(output_path)
            except OSError:
                logger.exception("Could not remove failed output")

        cleanup_folder(temp_folder)

        update_job(
            job_id,
            status="failed",
            message="Video generation failed. Please check Render logs.",
            output_path=None,
            file_size=0
        )


@ai_shorts_routes.route("/generate", methods=["POST"])
def generate_short():

    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    if not is_authorized_owner():
        return jsonify({
            "success": False,
            "error": "AI Shorts testing is currently restricted."
        }), 403

    if request.content_length and request.content_length > MAX_UPLOAD_SIZE:
        return jsonify({
            "success": False,
            "error": "Total upload size must be under 60 MB"
        }), 413

    temp_folder = None
    job_id = str(uuid.uuid4())

    try:
        script = (request.form.get("script") or "").strip()

        if not script:
            raise ValueError("Please enter your video script")

        if len(script) > MAX_SCRIPT_LENGTH:
            raise ValueError("Script is too long")

        try:
            duration = int(request.form.get("duration", 45))
        except (TypeError, ValueError):
            raise ValueError("Invalid video duration")

        if duration not in (30, 45, 60):
            raise ValueError("Duration must be 30, 45 or 60 seconds")

        image_files = request.files.getlist("images")

        if not image_files or len(image_files) > MAX_IMAGES:
            raise ValueError("Upload between 1 and 8 images")

        os.makedirs("outputs", exist_ok=True)

        temp_folder = tempfile.mkdtemp(
            prefix="ai_short_",
            dir="outputs"
        )

        image_paths = []

        for index, image_file in enumerate(image_files):

            if not image_file or not image_file.filename:
                continue

            if not allowed_extension(
                image_file.filename,
                ALLOWED_IMAGE_EXTENSIONS
            ):
                raise ValueError(
                    "Only JPG, PNG and WEBP images are allowed"
                )

            extension = os.path.splitext(
                image_file.filename.lower()
            )[1]

            image_path = os.path.join(
                temp_folder,
                f"image_{index}{extension}"
            )

            image_file.save(image_path)

            try:
                with Image.open(image_path) as img:
                    img.verify()
            except Exception:
                raise ValueError(
                    "One of the uploaded image files is invalid"
                )

            image_paths.append(image_path)

        if not image_paths:
            raise ValueError("Please upload at least one valid image")

        music_path = None
        music_file = request.files.get("music")

        if music_file and music_file.filename:

            if not allowed_extension(
                music_file.filename,
                ALLOWED_AUDIO_EXTENSIONS
            ):
                raise ValueError(
                    "Music must be MP3, WAV, M4A or AAC"
                )

            music_extension = os.path.splitext(
                music_file.filename.lower()
            )[1]

            music_path = os.path.join(
                temp_folder,
                "background_music" + music_extension
            )

            music_file.save(music_path)

        subtitle_path = None
        subtitle_file = request.files.get("subtitles")

        if subtitle_file and subtitle_file.filename:

            if not subtitle_file.filename.lower().endswith(".srt"):
                raise ValueError("Subtitles must be an SRT file")

            subtitle_path = os.path.join(
                temp_folder,
                "subtitles.srt"
            )

            subtitle_file.save(subtitle_path)

        owner_id = str(session.get("user_id"))

        # Allow only one active render at a time on the Free instance.
        with JOBS_LOCK:
            active_job = any(
                job.get("status") in ("queued", "processing")
                for job in JOBS.values()
            )

            if active_job:
                cleanup_folder(temp_folder)
                temp_folder = None

                return jsonify({
                    "success": False,
                    "error": (
                        "Another AI Short is still processing. "
                        "Please wait until it finishes."
                    )
                }), 429

            JOBS[job_id] = {
                "owner_id": owner_id,
                "status": "queued",
                "message": "Your video is queued.",
                "output_path": None,
                "file_size": 0
            }

        worker = threading.Thread(
            target=run_generation,
            args=(
                job_id,
                temp_folder,
                image_paths,
                script,
                music_path,
                subtitle_path,
                duration
            ),
            daemon=True
        )

        try:
            worker.start()
        except Exception:
            with JOBS_LOCK:
                JOBS.pop(job_id, None)
            raise

        logger.info(
            "AI Short job %s started by owner user %s",
            job_id,
            owner_id
        )

        return jsonify({
            "success": True,
            "job_id": job_id,
            "status": "queued",
            "message": "Your video generation has started."
        }), 202

    except ValueError as exc:

        cleanup_folder(temp_folder)

        return jsonify({
            "success": False,
            "error": str(exc)
        }), 400

    except Exception:

        logger.exception("Could not start AI Short job")

        cleanup_folder(temp_folder)

        return jsonify({
            "success": False,
            "error": "Could not start video generation."
        }), 500


@ai_shorts_routes.route("/status/<job_id>", methods=["GET"])
def get_job_status(job_id):

    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    if not is_authorized_owner():
        return jsonify({
            "success": False,
            "error": "Access denied"
        }), 403

    with JOBS_LOCK:
        job = JOBS.get(job_id)

        if (
            not job
            or job.get("owner_id") != str(session.get("user_id"))
        ):
            return jsonify({
                "success": False,
                "error": "Job not found. It may have been lost after a server restart."
            }), 404

        result = {
            "success": True,
            "job_id": job_id,
            "status": job.get("status", "unknown"),
            "message": job.get("message", ""),
            "file_size": job.get("file_size", 0)
        }

    if result["status"] == "completed":
        result["download_url"] = (
            f"/api/ai-shorts/download/{job_id}"
        )

    return jsonify(result), 200


@ai_shorts_routes.route("/download/<job_id>", methods=["GET"])
def download_short(job_id):

    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    if not is_authorized_owner():
        return jsonify({
            "success": False,
            "error": "Access denied"
        }), 403

    with JOBS_LOCK:
        job = JOBS.get(job_id)

        if (
            not job
            or job.get("owner_id") != str(session.get("user_id"))
        ):
            return jsonify({
                "success": False,
                "error": "Job not found"
            }), 404

        if job.get("status") != "completed":
            return jsonify({
                "success": False,
                "error": "Video is not ready yet"
            }), 409

        output_path = job.get("output_path")

    if not output_path or not os.path.isfile(output_path):
        return jsonify({
            "success": False,
            "error": "Generated video is no longer available."
        }), 404

    try:
        response = send_file(
            output_path,
            mimetype="video/mp4",
            as_attachment=True,
            download_name="reelsboost_ai_short.mp4"
        )

        def cleanup_download():
            try:
                if os.path.isfile(output_path):
                    os.remove(output_path)
            except OSError:
                logger.exception("Could not remove downloaded video")
            finally:
                with JOBS_LOCK:
                    JOBS.pop(job_id, None)

        response.call_on_close(cleanup_download)

        return response

    except Exception:
        logger.exception("AI Short download failed")

        return jsonify({
            "success": False,
            "error": "Could not download generated video."
        }), 500
        

