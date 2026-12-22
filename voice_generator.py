import os
import re
import asyncio
import logging
import uuid
import subprocess

import edge_tts
import imageio_ffmpeg

logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"

VOICE_OPTIONS = {
    "bengali": "bn-IN-TanishaaNeural",
    "english": "en-IN-NeerjaExpressiveNeural",
    "hindi": "hi-IN-SwaraNeural",
}


def _run_tts(text, voice, output_path):
    async def create():
        communicate = edge_tts.Communicate(
            text=text,
            voice=voice
        )
        await communicate.save(output_path)

    asyncio.run(create())

    if not os.path.isfile(output_path):
        raise RuntimeError("Voice file was not created")

    if os.path.getsize(output_path) == 0:
        raise RuntimeError("Generated voice file is empty")

    return output_path


def generate_voice(text, language="bengali"):
    try:
        if not text or not str(text).strip():
            raise ValueError("Voice text cannot be empty")

        language = str(language).lower().strip()

        voice = VOICE_OPTIONS.get(
            language,
            VOICE_OPTIONS["bengali"]
        )

        os.makedirs(OUTPUT_FOLDER, exist_ok=True)

        output_path = os.path.join(
            OUTPUT_FOLDER,
            f"voice_{uuid.uuid4().hex[:10]}.mp3"
        )

        _run_tts(
            str(text).strip(),
            voice,
            output_path
        )

        logger.info(
            "Voice generated successfully: %s",
            output_path
        )

        return output_path

    except Exception:
        logger.exception("Voice generation failed")
        return None


def generate_bengali_voice(text):
    return generate_voice(text, "bengali")


def generate_english_voice(text):
    return generate_voice(text, "english")


def generate_hindi_voice(text):
    return generate_voice(text, "hindi")


def _detect_language(text):
    """
    Detect Bengali or English from ordinary text.
    """

    bengali_count = len(
        re.findall(r"[\u0980-\u09FF]", text)
    )

    english_count = len(
        re.findall(r"[A-Za-z]", text)
    )

    if bengali_count > 0 and bengali_count >= english_count:
        return "BN"

    if english_count > 0:
        return "EN"

    return "BN"


def _parse_mixed_script(script):
    """
    Supported formats:

    [BN] বাংলা কথা
    [EN] English sentence

    Also supports ordinary Bengali or English text
    without language tags.
    """

    script = str(script).strip()

    if not script:
        raise ValueError("Mixed voice script is empty")

    pattern = (
        r"\[(BN|EN)\]\s*"
        r"(.*?)"
        r"(?=\[(?:BN|EN)\]|$)"
    )

    tagged_segments = re.findall(
        pattern,
        script,
        flags=re.IGNORECASE | re.DOTALL
    )

    if tagged_segments:
        segments = []

        for language, text in tagged_segments:
            text = text.strip()

            if text:
                segments.append(
                    (language.upper(), text)
                )

        if segments:
            return segments

    # No language tags: detect language automatically.
    detected_language = _detect_language(script)

    logger.info(
        "No language tags found. Auto-detected: %s",
        detected_language
    )

    return [(detected_language, script)]


def generate_mixed_voice(script):
    """
    Generate Bengali-English mixed voice.

    Supports:
    1. Tagged Bengali-English scripts.
    2. Plain Bengali scripts.
    3. Plain English scripts.

    Example:

    [BN] আমি তোমাকে ভালোবাসি।
    [EN] I love you.
    """

    audio_files = []

    try:
        if not script or not str(script).strip():
            raise ValueError("Mixed voice script is empty")

        os.makedirs(
            OUTPUT_FOLDER,
            exist_ok=True
        )

        segments = _parse_mixed_script(script)

        if not segments:
            raise ValueError("No valid voice segments found")

        logger.info(
            "Generating %s voice segments",
            len(segments)
        )

        for index, (language, text) in enumerate(segments):

            if not text.strip():
                continue

            if language == "BN":
                voice = VOICE_OPTIONS["bengali"]
            else:
                voice = VOICE_OPTIONS["english"]

            segment_path = os.path.join(
                OUTPUT_FOLDER,
                f"segment_{uuid.uuid4().hex[:10]}.mp3"
            )

            logger.info(
                "Generating voice segment %s (%s)",
                index + 1,
                language
            )

            _run_tts(
                text.strip(),
                voice,
                segment_path
            )

            audio_files.append(segment_path)

        if not audio_files:
            raise ValueError(
                "No voice segments generated"
            )

        output_path = os.path.join(
            OUTPUT_FOLDER,
            f"mixed_voice_{uuid.uuid4().hex[:10]}.mp3"
        )

        ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()

        command = [
            ffmpeg,
            "-y"
        ]

        for audio_file in audio_files:
            command.extend([
                "-i",
                audio_file
            ])

        inputs = "".join(
            f"[{i}:a]"
            for i in range(len(audio_files))
        )

        filter_complex = (
            f"{inputs}"
            f"concat=n={len(audio_files)}:v=0:a=1[out]"
        )

        command.extend([
            "-filter_complex",
            filter_complex,
            "-map",
            "[out]",
            "-codec:a",
            "libmp3lame",
            "-q:a",
            "3",
            output_path
        ])

        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=180
        )

        if not os.path.isfile(output_path):
            raise RuntimeError(
                "Mixed voice file was not created"
            )

        if os.path.getsize(output_path) == 0:
            raise RuntimeError(
                "Mixed voice file is empty"
            )

        logger.info(
            "Mixed voice generated successfully: %s",
            output_path
        )

        return output_path

    except Exception:
        logger.exception(
            "Mixed voice generation failed"
        )
        return None

    finally:
        for audio_file in audio_files:
            try:
                if os.path.exists(audio_file):
                    os.remove(audio_file)

            except OSError:
                logger.warning(
                    "Could not remove temporary voice file"
                )

