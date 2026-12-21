
import os
import uuid
import shutil
import logging
import tempfile
import subprocess

import imageio_ffmpeg

from voice_generator import generate_mixed_voice

logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"

# Low-memory vertical video settings
VIDEO_WIDTH = 480
VIDEO_HEIGHT = 854
FPS = 15
MAX_IMAGES = 8
RENDER_TIMEOUT = 600


def _valid_file(path):
    return bool(
        path
        and os.path.isfile(path)
        and os.path.getsize(path) > 0
    )


def _escape_subtitle_path(path):
    return (
        os.path.abspath(path)
        .replace("\\", "/")
        .replace(":", "\\:")
        .replace("'", "\\'")
    )


def _run_ffmpeg(command, description):
    logger.info("%s started", description)

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=RENDER_TIMEOUT
    )

    if result.returncode != 0:
        logger.error(
            "%s failed: %s",
            description,
            (result.stderr or "")[-3000:]
        )
        raise RuntimeError(description + " failed")

    return True


def generate_ai_short(
    image_paths,
    script,
    music_path=None,
    subtitle_path=None,
    duration=45
):
    """
    Low-memory AI Shorts generator.

    Features:
    - Bengali + English mixed AI voice
    - Sequential image rendering
    - Optional background music
    - Optional SRT subtitles
    - Vertical MP4 output
    """

    voice_path = None
    output_path = None
    temp_folder = None

    try:
        duration = int(duration)

        if duration < 30 or duration > 60:
            raise ValueError(
                "Duration must be between 30 and 60 seconds"
            )

        images = [
            path for path in (image_paths or [])
            if _valid_file(path)
        ]

        if not images:
            raise ValueError(
                "At least one valid image is required"
            )

        if len(images) > MAX_IMAGES:
            raise ValueError(
                "Maximum 8 images are allowed"
            )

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

        temp_folder = tempfile.mkdtemp(
            prefix="short_",
            dir=OUTPUT_FOLDER
        )

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

        # Generate mixed Bengali-English voice
        logger.info("Generating mixed Bengali-English voice")

        voice_path = generate_mixed_voice(script)

        if not _valid_file(voice_path):
            raise RuntimeError(
                "Mixed AI voice generation failed"
            )

        # Render each image separately.
        # This avoids keeping all image streams in memory.
        segment_paths = []
        image_duration = duration / len(images)

        for index, image_path in enumerate(images):

            segment_path = os.path.join(
                temp_folder,
                f"segment_{index:02d}.mp4"
            )

            segment_command = [
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel", "error",

                "-threads", "1",
                "-filter_threads", "1",

                "-loop", "1",
                "-framerate", str(FPS),
                "-i", image_path,

                "-t", str(image_duration),

                "-vf",
                (
                    f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:"
                    "force_original_aspect_ratio=increase,"
                    f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
                    "setsar=1,"
                    f"fps={FPS},"
                    "format=yuv420p"
                ),

                "-an",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "30",
                "-threads", "1",
                "-pix_fmt", "yuv420p",

                "-movflags", "+faststart",
                segment_path
            ]

            _run_ffmpeg(
                segment_command,
                f"Rendering image {index + 1}"
            )

            if not _valid_file(segment_path):
                raise RuntimeError(
                    f"Image segment {index + 1} failed"
                )

            segment_paths.append(segment_path)

            logger.info(
                "Image segment %s/%s completed",
                index + 1,
                len(images)
            )

        # Create concat list
        concat_file = os.path.join(
            temp_folder,
            "concat.txt"
        )

        with open(
            concat_file,
            "w",
            encoding="utf-8"
        ) as file:

            for segment in segment_paths:
                safe_segment = (
                    os.path.abspath(segment)
                    .replace("\\", "/")
                    .replace("'", "'\\''")
                )

                file.write(
                    f"file '{safe_segment}'\n"
                )

        # Final video + audio mux
        command = [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel", "error",

            "-threads", "1",
            "-filter_threads", "1",

            "-f", "concat",
            "-safe", "0",
            "-i", concat_file,

            "-i", voice_path
        ]

        music_index = None

        if music_path:
            music_index = 2

            command.extend([
                "-stream_loop", "-1",
                "-i", music_path
            ])

        filters = []

        if music_index is not None:
            filters.append(
                "[1:a]"
                "volume=1.0,"
                f"apad,atrim=duration={duration}"
                "[voice]"
            )

            filters.append(
                f"[{music_index}:a]"
                "volume=0.12,"
                f"atrim=duration={duration}"
                "[music]"
            )

            filters.append(
                "[voice][music]"
                "amix=inputs=2:duration=longest:"
                "dropout_transition=2,"
                f"atrim=duration={duration}"
                "[audio]"
            )

            command.extend([
                "-filter_complex",
                ";".join(filters),
                "-map", "0:v:0",
                "-map", "[audio]"
            ])

        else:
            command.extend([
                "-map", "0:v:0",
                "-map", "1:a:0",
                "-af",
                f"apad,atrim=duration={duration}"
            ])

        # Burn subtitles only when supplied
        if subtitle_path:
            safe_subtitle = _escape_subtitle_path(
                subtitle_path
            )

            command.extend([
                "-vf",
                f"subtitles='{safe_subtitle}'",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "30",
                "-threads", "1"
            ])

        else:
            # Segments already contain encoded video
            command.extend([
                "-c:v", "copy"
            ])

        command.extend([
            "-t", str(duration),

            "-c:a", "aac",
            "-b:a", "80k",

            "-movflags", "+faststart",
            output_path
        ])

        _run_ffmpeg(
            command,
            "Final video and audio processing"
        )

        if not _valid_file(output_path):
            raise RuntimeError(
                "Generated MP4 is missing or empty"
            )

        logger.info(
            "AI Short generated successfully: %s (%s bytes)",
            output_path,
            os.path.getsize(output_path)
        )

        return output_path

    except subprocess.TimeoutExpired:
        logger.exception(
            "AI Short rendering exceeded time limit"
        )
        return None

    except Exception:
        logger.exception("AI Short generation failed")
        return None

    finally:
        # Remove generated voice
        try:
            if _valid_file(voice_path):
                os.remove(voice_path)
        except OSError:
            logger.warning("Could not remove temporary voice")

        # Remove intermediate video segments
        try:
            if temp_folder and os.path.isdir(temp_folder):
                shutil.rmtree(
                    temp_folder,
                    ignore_errors=True
                )
        except OSError:
            logger.warning("Could not clean temporary folder")
