
import os
import uuid
import logging
import subprocess

import imageio_ffmpeg

from voice_generator import generate_mixed_voice

logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"
VIDEO_WIDTH = 1080
VIDEO_HEIGHT = 1920
FPS = 24


def _valid_file(path):
    return bool(path and os.path.isfile(path))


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
    Creates a vertical AI Short using supplied images,
    mixed Bengali-English voice, optional music and subtitles.

    Script example:
    [BN] আজ আমরা একটি নতুন AI টুল সম্পর্কে জানব।
    [EN] This tool can help you create amazing videos.
    """

    audio_files = []

    try:
        # Validate duration
        duration = int(duration)

        if duration < 30 or duration > 60:
            raise ValueError("Duration must be between 30 and 60 seconds")

        # Validate images
        images = [
            path for path in (image_paths or [])
            if _valid_file(path)
        ]

        if not images:
            raise ValueError("At least one valid image is required")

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

        # Generate mixed Bengali-English voice
        voice_path = generate_mixed_voice(script)

        if not _valid_file(voice_path):
            raise RuntimeError("Mixed AI voice generation failed")

        audio_files.append(voice_path)

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

        command = [ffmpeg, "-y"]

        # Divide video duration between images
        image_duration = duration / len(images)

        for image in images:
            command.extend([
                "-loop", "1",
                "-t", str(image_duration),
                "-i", image
            ])

        # Add voice
        voice_index = len(images)
        command.extend(["-i", voice_path])

        # Add optional background music
        music_index = None

        if music_path:
            music_index = voice_index + 1
            command.extend([
                "-stream_loop", "-1",
                "-i", music_path
            ])

        filters = []

        # Prepare each image for vertical video
        for index in range(len(images)):
            filters.append(
                f"[{index}:v]"
                "scale=1080:1920:"
                "force_original_aspect_ratio=increase,"
                "crop=1080:1920,"
                "setsar=1,"
                "fps=24,"
                "format=yuv420p"
                f"[v{index}]"
            )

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

        # Voice audio
        if music_index is not None:
            filters.append(
                f"[{voice_index}:a]"
                "volume=1.0[voice];"
                f"[{music_index}:a]"
                "volume=0.12[music];"
                "[voice][music]"
                "amix=inputs=2:duration=first:"
                "dropout_transition=2,"
                f"atrim=duration={duration}[audio]"
            )
        else:
            filters.append(
                f"[{voice_index}:a]"
                f"apad,atrim=duration={duration}[audio]"
            )

        command.extend([
            "-filter_complex",
            ";".join(filters),

            "-map",
            video_label,

            "-map",
            "[audio]",

            "-t",
            str(duration),

            "-r",
            str(FPS),

            "-c:v",
            "libx264",

            "-preset",
            "ultrafast",

            "-threads",
            "1",

            "-pix_fmt",
            "yuv420p",

            "-c:a",
            "aac",

            "-b:a",
            "128k",

            "-movflags",
            "+faststart",

            output_path
        ])

        logger.info("Starting AI Short rendering")

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=600
        )

        if result.returncode != 0:
            logger.error(
                "AI Short FFmpeg error: %s",
                result.stderr[-5000:]
            )
            return None

        if not _valid_file(output_path):
            raise RuntimeError("AI Short MP4 was not created")

        if os.path.getsize(output_path) == 0:
            raise RuntimeError("Generated MP4 is empty")

        logger.info("AI Short generated: %s", output_path)

        return output_path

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
                logger.warning("Could not remove temporary audio")
                
