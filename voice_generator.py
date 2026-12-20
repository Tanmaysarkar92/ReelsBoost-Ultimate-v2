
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
        if not text or not text.strip():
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

        _run_tts(text.strip(), voice, output_path)

        logger.info("Voice generated: %s", output_path)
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


def generate_mixed_voice(script):
    """
    Script format:
    [BN] এখানে বাংলা কথা থাকবে।
    [EN] English sentence goes here.
    [BN] আবার বাংলা কথা থাকবে।
    """

    try:
        if not script or not script.strip():
            raise ValueError("Mixed voice script is empty")

        os.makedirs(OUTPUT_FOLDER, exist_ok=True)

        pattern = r"\[(BN|EN)\]\s*(.*?)(?=\[(?:BN|EN)\]|$)"

        segments = re.findall(
            pattern,
            script,
            flags=re.IGNORECASE | re.DOTALL
        )

        if not segments:
            raise ValueError("No [BN] or [EN] segments found")

        audio_files = []

        for index, (language, text) in enumerate(segments):
            text = text.strip()

            if not text:
                continue

            language = language.upper()

            voice = (
                VOICE_OPTIONS["bengali"]
                if language == "BN"
                else VOICE_OPTIONS["english"]
            )

            segment_path = os.path.join(
                OUTPUT_FOLDER,
                f"segment_{uuid.uuid4().hex[:10]}.mp3"
            )

            _run_tts(text, voice, segment_path)
            audio_files.append(segment_path)

        if not audio_files:
            raise ValueError("No voice segments generated")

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
            command.extend(["-i", audio_file])

        inputs = "".join(
            f"[{i}:a]"
            for i in range(len(audio_files))
        )

        command.extend([
            "-filter_complex",
            f"{inputs}concat=n={len(audio_files)}:v=0:a=1[out]",
            "-map",
            "[out]",
            "-codec:a",
            "libmp3lame",
            output_path
        ])

        subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=180
        )

        if not os.path.isfile(output_path):
            raise RuntimeError("Mixed voice file was not created")

        if os.path.getsize(output_path) == 0:
            raise RuntimeError("Mixed voice file is empty")

        logger.info("Mixed voice generated: %s", output_path)

        return output_path

    except Exception:
        logger.exception("Mixed voice generation failed")
        return None

    finally:
        for audio_file in locals().get("audio_files", []):
            try:
                if os.path.exists(audio_file):
                    os.remove(audio_file)
            except OSError:
                logger.warning("Could not remove temporary voice file")
                
