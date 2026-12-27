import os
import uuid
import shutil
import logging
import tempfile
import subprocess
import math

import imageio_ffmpeg

from voice_generator import generate_mixed_voice


logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"

VIDEO_WIDTH = 480
VIDEO_HEIGHT = 854
FPS = 15

MAX_IMAGES = 8
RENDER_TIMEOUT = 600

# Cinematic settings
ZOOM_LEVEL = 1.12
FADE_SECONDS = 0.8
ZOOM_STEP = 0.0013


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


def get_motion_filter(index, frame_count):
    frames = max(2, frame_count)
    motion_type = index % 4

    if motion_type == 0:
        zoom = f"min(1+on*{ZOOM_STEP},{ZOOM_LEVEL})"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"

    elif motion_type == 1:
        zoom = f"max({ZOOM_LEVEL}-on*{ZOOM_STEP},1.0)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"

    elif motion_type == 2:
        zoom = str(ZOOM_LEVEL)
        x = f"(iw-iw/zoom)*on/{frames}"
        y = "ih/2-(ih/zoom/2)"

    else:
        zoom = str(ZOOM_LEVEL)
        x = f"(iw-iw/zoom)*(1-on/{frames})"
        y = "ih/2-(ih/zoom/2)"

    return (
        f"zoompan="
        f"z='{zoom}':"
        f"x='{x}':"
        f"y='{y}':"
        f"d=1:"
        f"s={VIDEO_WIDTH}x{VIDEO_HEIGHT}:"
        f"fps={FPS},"
        "format=yuv420p"
    )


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
        total_frames = duration * FPS

        fade_frames = min(
            int(FADE_SECONDS * FPS),
            max(1, int((duration / image_count / 4) * FPS))
        )

        fade_duration = fade_frames / FPS

        segment_frames = math.ceil(
            (
                total_frames
                + fade_frames * (image_count - 1)
            ) / image_count
        )

        segment_duration = segment_frames / FPS

        segment_paths = []

        logger.info(
            "Rendering %s cinematic image segments",
            image_count
        )

        # Render each image with its own camera movement.
        for index, image_path in enumerate(image_paths):

            segment_path = os.path.join(
                work_folder,
                f"segment_{index}.mp4"
            )

            motion_filter = get_motion_filter(
                index,
                segment_frames
            )

            video_filter = (
                f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:"
                "force_original_aspect_ratio=increase,"
                f"crop={VIDEO_WIDTH}:{VIDEO_HEIGHT},"
                f"{motion_filter},"
                "setpts=PTS-STARTPTS"
            )

            command = [
                ffmpeg,
                "-y",
                "-loop", "1",
                "-framerate", str(FPS),
                "-i", image_path,
                "-vf", video_filter,
                "-frames:v", str(segment_frames),
                "-an",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "28",
                "-pix_fmt", "yuv420p",
                "-r", str(FPS),
                "-movflags", "+faststart",
                segment_path
            ]

            run_ffmpeg(command)

            if not valid_file(segment_path):
                raise RuntimeError(
                    "Cinematic image rendering failed"
                )

            segment_paths.append(segment_path)

        transition_path = os.path.join(
            work_folder,
            "transition.mp4"
        )

        # One image: no transition is needed.
        if image_count == 1:

            transition_command = [
                ffmpeg,
                "-y",
                "-i", segment_paths[0],
                "-t", str(duration),
                "-an",
                "-c:v", "libx264",
                "-preset", "ultrafast",
                "-crf", "28",
                "-pix_fmt", "yuv420p",
                "-r", str(FPS),
                transition_path
            ]

        else:
            inputs = []

            for segment_path in segment_paths:
                inputs.extend(["-i", segment_path])

            filter_parts = []

            # Normalize timestamps, timebase and frame rate.
            for index in range(image_count):
                filter_parts.append(
                    f"[{index}:v]"
                    "settb=AVTB,"
                    "setpts=PTS-STARTPTS,"
                    f"fps={FPS},"
                    "format=yuv420p"
                    f"[v{index}]"
                )

            previous = "[v0]"

            # Build sequential smooth crossfade transitions.
            for index in range(1, image_count):

                output_label = f"[fade{index}]"

                offset = (
                    index
                    * (segment_frames - fade_frames)
                    / FPS
                )

                filter_parts.append(
                    f"{previous}[v{index}]"
                    f"xfade=transition=fade:"
                    f"duration={fade_duration:.3f}:"
                    f"offset={offset:.3f}"
                    f"{output_label}"
                )

                previous = output_label

            filter_parts.append(
                f"{previous}format=yuv420p[vout]"
            )

            video_filter = ";".join(filter_parts)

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
                "-crf", "28",
                "-r", str(FPS),
                "-pix_fmt", "yuv420p",
                "-t", str(duration),
                transition_path
            ]

        logger.info("Applying cinematic crossfade transitions")

        run_ffmpeg(transition_command)

        if not valid_file(transition_path):
            raise RuntimeError(
                "Cinematic transition rendering failed"
            )

        # Prepare final video with voice and optional music.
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

        # Optional SRT subtitle burn-in.
        if subtitle_path:
            subtitle_filter = (
                "subtitles='"
                f"{escape_subtitle_path(subtitle_path)}'"
            )

            final_command.extend([
                "-vf", subtitle_filter
            ])

        final_command.extend([
            "-t", str(duration),
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "28",
            "-c:a", "aac",
            "-b:a", "128k",
            "-pix_fmt", "yuv420p",
            "-r", str(FPS),
            "-movflags", "+faststart",
            output_path
        ])

        logger.info("Creating final cinematic AI Short")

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
                logger.exception(
                    "Could not remove failed output"
                )

        return None

    finally:
        if voice_path and os.path.isfile(voice_path):
            try:
                os.remove(voice_path)
            except OSError:
                logger.warning(
                    "Could not remove temporary voice"
                )

        shutil.rmtree(work_folder, ignore_errors=True)

