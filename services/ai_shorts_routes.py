
import os
import shutil
import logging
import tempfile
import hmac

from flask import (
    Blueprint,
    request,
    session,
    jsonify,
    send_file
)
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


@ai_shorts_routes.route("/generate", methods=["POST"])
def generate_short():

    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    # Owner-only internal testing.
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
    output_path = None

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

        if duration < 30 or duration > 60:
            raise ValueError("Duration must be between 30 and 60 seconds")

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

            image_path = os.path.join(
                temp_folder,
                f"image_{index}.jpg"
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

            music_path = os.path.join(
                temp_folder,
                "background_music" +
                os.path.splitext(music_file.filename.lower())[1]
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

        logger.info(
            "AI Short generation requested by owner user %s",
            session.get("user_id")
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

        if os.path.getsize(output_path) == 0:
            raise RuntimeError("Generated video is empty")

        response = send_file(
            output_path,
            mimetype="video/mp4",
            as_attachment=True,
            download_name="reelsboost_ai_short.mp4"
        )

        response.call_on_close(
            lambda: cleanup_folder(temp_folder)
        )

        response.call_on_close(
            lambda: os.path.exists(output_path) and os.remove(output_path)
        )

        return response

    except ValueError as exc:

        cleanup_folder(temp_folder)

        return jsonify({
            "success": False,
            "error": str(exc)
        }), 400

    except Exception:

        logger.exception("AI Short generation failed")

        cleanup_folder(temp_folder)

        if output_path and os.path.isfile(output_path):
            try:
                os.remove(output_path)
            except OSError:
                pass

        return jsonify({
            "success": False,
            "error": "AI Short generation failed. Please check Render logs."
        }), 500
        
