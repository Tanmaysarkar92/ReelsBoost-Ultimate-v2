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

VIDEO_WIDTH = 480
VIDEO_HEIGHT = 854
FPS = 15

MAX_IMAGES = 8
RENDER_TIMEOUT = 600


def get_ffmpeg():
    return imageio_ffmpeg.get_ffmpeg_exe()


def run_ffmpeg(command, timeout=RENDER_TIMEOUT):
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            check=False
        )

        if result.returncode != 0:
            logger.error(
                "FFmpeg error: %s",
                result.stderr[-4000:]
            )
            raise RuntimeError("FFmpeg rendering failed")

        return True

    except subprocess.TimeoutExpired:
        logger.error("FFmpeg rendering timed out")
        raise RuntimeError("Video rendering timed out")


def valid_file(path):
    return (
        bool(path)
        and os.path.isfile(path)
        and os.path.getsize(path) > 0
    )


def escape_subtitle_path(path):
    path = os.path.abspath(path)
    path = path.replace("\\", "/")
    path = path.replace(":", "\\:")
    path = path.replace("'", "\\'")
    path = path.replace(",", "\\,")
    path = path.replace("[", "\\[")
    path = path.replace("]", "\\]")
    return path


def generate_ai_short(
    image_paths,
    script,
    music_path=None,
    subtitle_path=None,
    duration=45
):
    os.makedirs(OUTPUT_FOLDER, exist_ok=True)

    if not isinstance(script, str) or not script.strip():
        logger.error("Empty video script")
        return None

    if not image_paths or len(image_paths) > MAX_IMAGES:
        logger.error("Invalid image count")
        return None

    if duration not in (30, 45, 60):
        logger.error("Invalid video duration")
        return None

    for image_path in image_paths:
        if not valid_file(image_path):
            logger.error("Invalid image: %s", image_path)
            return None

    if music_path and not valid_file(music_path):
        music_path = None

    if subtitle_path and not valid_file(subtitle_path):
        subtitle_path = None

    job_id = uuid.uuid4().hex

    output_path = os.path.join(
        OUTPUT_FOLDER,
        f"ai_short_{job_id}.mp4"
    )

    work_folder = tempfile.mkdtemp(
        prefix="render_",
        dir=OUTPUT_FOLDER
    )

    voice_path = None

    try:
        ffmpeg = get_ffmpeg()

        logger.info("Generating Bengali-English AI voice")

        voice_path = generate_mixed_voice(script)

        if not valid_file(voice_path):
            raise RuntimeError("AI voice generation failed")

        image_count = len(image_paths)

        # Allocate each image an equal portion of the video.
        segment_duration = duration / image_count

        # Keep fade short to avoid excessive overlap.
        fade_duration = min(
            0.6,
            segment_duration / 4
        )

        segment_paths = []

        logger.info(
            "Rendering %s images with smooth fade transitions",
            image_count
        )

        # Render individual image segments.
        for index, image_path in enumerate(image_paths):

            segment_path = os.path.join(
                work_folder,
                f"segment_{index}.mp4"
            )

            command = [
                ffmpeg,
                "-y",
                "-loop", "1",
                "-i", image_path,
                "-t", str(segment_duration),
                "-vf",
                (
                    f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:"
                    "force_original_aspect_ratio=increase,"
                    f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
                    f"fps={FPS},"
                    "format=yuv420p"
                ),
                "-an",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "30",
                "-movflags", "+faststart",
                segment_path
            ]

            run_ffmpeg(command)

            if not valid_file(segment_path):
                raise RuntimeError("Image segment rendering failed")

            segment_paths.append(segment_path)

        # Combine segments using FFmpeg xfade.
        inputs = []

        for segment_path in segment_paths:
            inputs.extend(["-i", segment_path])

        filter_parts = []

        if image_count == 1:
            filter_parts.append("[0:v]format=yuv420p[vout]")
        else:
            previous = "[0:v]"

            for index in range(1, image_count):
                output_label = f"[fade{index}]"

                offset = (
                    segment_duration * index
                    - fade_duration * index
                )

                filter_parts.append(
                    f"{previous}[{index}:v]"
                    f"xfade=transition=fade:"
                    f"duration={fade_duration}:"
                    f"offset={offset:.3f}"
                    f"{output_label}"
                )

                previous = output_label

            filter_parts.append(
                f"{previous}format=yuv420p[vout]"
            )

        video_filter = ";".join(filter_parts)

        transition_path = os.path.join(
            work_folder,
            "transition.mp4"
        )

        transition_command = [
            ffmpeg,
            "-y",
            *inputs,
            "-filter_complex",
            video_filter,
            "-map", "[vout]",
            "-an",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "30",
            "-r", str(FPS),
            "-pix_fmt", "yuv420p",
            "-t", str(duration),
            transition_path
        ]

        run_ffmpeg(transition_command)

        if not valid_file(transition_path):
            raise RuntimeError("Transition rendering failed")

        # Prepare final voice and optional background music.
        final_command = [
            ffmpeg,
            "-y",
            "-i", transition_path,
            "-i", voice_path
        ]

        if music_path:
            final_command.extend([
                "-stream_loop", "-1",
                "-i", music_path
            ])

        if music_path:
            audio_filter = (
                "[1:a]volume=1.0[voice];"
                "[2:a]volume=0.12[music];"
                "[voice][music]"
                "amix=inputs=2:duration=longest:"
                "dropout_transition=2,"
                f"apad,atrim=duration={duration}[aout]"
            )
        else:
            audio_filter = (
                "[1:a]"
                f"apad,atrim=duration={duration}[aout]"
            )

        final_command.extend([
            "-filter_complex",
            audio_filter,
            "-map", "0:v",
            "-map", "[aout]"
        ])

        # Optional SRT subtitles.
        if subtitle_path:
            subtitle_filter = (
                "subtitles='"
                f"{escape_subtitle_path(subtitle_path)}'"
            )

            final_command.extend([
                "-vf", subtitle_filter
            ])

        final_command.extend([
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "30",
            "-c:a", "aac",
            "-b:a", "128k",
            "-pix_fmt", "yuv420p",
            "-r", str(FPS),
            "-t", str(duration),
            "-movflags", "+faststart",
            output_path
        ])

        logger.info("Creating final AI Short")

        run_ffmpeg(final_command)

        if not valid_file(output_path):
            raise RuntimeError("Final video was not created")

        logger.info(
            "AI Short completed successfully: %s",
            output_path
        )

        return output_path

    except Exception:
        logger.exception("AI Short generation failed")

        if os.path.isfile(output_path):
            try:
                os.remove(output_path)
            except OSError:
                logger.exception("Could not remove failed output")

        return None

    finally:
        if voice_path and os.path.isfile(voice_path):
            try:
                os.remove(voice_path)
            except OSError:
                logger.warning("Could not remove temporary voice")

        shutil.rmtree(work_folder, ignore_errors=True)

