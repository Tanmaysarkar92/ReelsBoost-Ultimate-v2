
import os
import uuid
import logging
import subprocess

import imageio_ffmpeg

from voice_generator import generate_mixed_voice

logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"

# Lightweight vertical video settings
VIDEO_WIDTH = 720
VIDEO_HEIGHT = 1280
FPS = 20


def _valid_file(path):
    return bool(path and os.path.isfile(path) and os.path.getsize(path) > 0)


def _escape_subtitle_path(path):
    return (
        os.path.abspath(path)
        .replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )


def generate_ai_short(
    image_paths,
    script,
    music_path=None,
    subtitle_path=None,
    duration=45
):
    """
    Creates a lightweight 9:16 AI Short.

    Supports:
    - Bengali + English mixed AI voice
    - 1 to 8 supplied images
    - Optional background music
    - Optional SRT subtitles
    """

    audio_files = []
    output_path = None

    try:
        duration = int(duration)

        if duration < 30 or duration > 60:
            raise ValueError("Duration must be between 30 and 60 seconds")

        images = [
            path for path in (image_paths or [])
            if _valid_file(path)
        ]

        if not images:
            raise ValueError("At least one valid image is required")

        if len(images) > 8:
            raise ValueError("Maximum 8 images are allowed")

        if not script or not script.strip():
            raise ValueError("Video script is required")

        if not _valid_file(music_path):
            music_path = None

        if not _valid_file(subtitle_path):
            subtitle_path = None

        os.makedirs(OUTPUT_FOLDER, exist_ok=True)

        output_path = os.path.join(
            OUTPUT_FOLDER,
            f"ai_short_{uuid.uuid4().hex[:12]}.mp4"
        )

        # Generate Bengali + English AI voice
        logger.info("Generating mixed Bengali-English voice")

        voice_path = generate_mixed_voice(script)

        if not _valid_file(voice_path):
            raise RuntimeError("Mixed AI voice generation failed")

        audio_files.append(voice_path)

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

        command = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel", "error",
            "-filter_complex_threads", "1"
        ]

        # Divide video duration equally between images
        image_duration = duration / len(images)

        for image in images:
            command.extend([
                "-loop", "1",
                "-framerate", str(FPS),
                "-t", str(image_duration),
                "-i", image
            ])

        # Voice input
        voice_index = len(images)
        command.extend(["-i", voice_path])

        # Optional background music
        music_index = None

        if music_path:
            music_index = voice_index + 1

            command.extend([
                "-stream_loop", "-1",
                "-i", music_path
            ])

        filters = []

        # Resize images to lightweight vertical resolution
        for index in range(len(images)):
            filters.append(
                f"[{index}:v]"
                f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:"
                "force_original_aspect_ratio=increase,"
                f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
                "setsar=1,"
                f"fps={FPS},"
                "format=yuv420p"
                f"[v{index}]"
            )

        # Join all image clips
        image_inputs = "".join(
            f"[v{index}]"
            for index in range(len(images))
        )

        filters.append(
            f"{image_inputs}"
            f"concat=n={len(images)}:v=1:a=0"
            "[base]"
        )

        video_label = "[base]"

        # Optional subtitles
        if subtitle_path:
            safe_path = _escape_subtitle_path(subtitle_path)

            filters.append(
                f"[base]"
                f"subtitles='{safe_path}',"
                "format=yuv420p[vout]"
            )

            video_label = "[vout]"

        # Make voice last for the full video duration
        if music_index is not None:
            filters.append(
                f"[{voice_index}:a]"
                "volume=1.0,"
                f"apad,atrim=duration={duration}"
                "[voice];"
                f"[{music_index}:a]"
                "volume=0.12,"
                f"atrim=duration={duration}"
                "[music];"
                "[voice][music]"
                "amix=inputs=2:duration=longest:"
                "dropout_transition=2,"
                f"atrim=duration={duration}"
                "[audio]"
            )
        else:
            filters.append(
                f"[{voice_index}:a]"
                f"apad,atrim=duration={duration}"
                "[audio]"
            )

        command.extend([
            "-filter_complex",
            ";".join(filters),

            "-map", video_label,
            "-map", "[audio]",

            "-t", str(duration),
            "-r", str(FPS),

            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "28",
            "-threads", "1",

            "-pix_fmt", "yuv420p",

            "-c:a", "aac",
            "-b:a", "96k",

            "-max_muxing_queue_size", "512",
            "-movflags", "+faststart",

            output_path
        ])

        logger.info(
            "Starting lightweight AI Short rendering: %s seconds",
            duration
        )

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=600
        )

        if result.returncode != 0:
            logger.error(
                "FFmpeg rendering failed: %s",
                (result.stderr or "")[-5000:]
            )
            return None

        if not _valid_file(output_path):
            raise RuntimeError("Generated MP4 is missing or empty")

        file_size = os.path.getsize(output_path)

        logger.info(
            "AI Short generated successfully: %s (%s bytes)",
            output_path,
            file_size
        )

        return output_path

    except subprocess.TimeoutExpired:
        logger.exception("AI Short rendering exceeded 600 seconds")
        return None

    except Exception:
        logger.exception("AI Short generation failed")
        return None

    finally:
        # Remove temporary generated voice
        for path in audio_files:
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                logger.warning("Could not remove temporary voice file")


                
