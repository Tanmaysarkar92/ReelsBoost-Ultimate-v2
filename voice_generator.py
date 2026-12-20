
import os
import asyncio
import logging
import uuid

import edge_tts

logger = logging.getLogger("ReelsBoost")

OUTPUT_FOLDER = "outputs"

VOICE_OPTIONS = {
    "bengali": "bn-IN-TanishaaNeural",
    "english": "en-IN-NeerjaExpressiveNeural",
    "hindi": "hi-IN-SwaraNeural",
}


def generate_voice(
    text,
    language="bengali"
):
    try:
        if not text or not text.strip():
            raise ValueError("Voice text cannot be empty")

        language = str(language).lower().strip()

        voice = VOICE_OPTIONS.get(
            language,
            VOICE_OPTIONS["bengali"]
        )

        os.makedirs(
            OUTPUT_FOLDER,
            exist_ok=True
        )

        output_path = os.path.join(
            OUTPUT_FOLDER,
            f"voice_{uuid.uuid4().hex[:10]}.mp3"
        )

        async def create_voice():
            communicate = edge_tts.Communicate(
                text=text,
                voice=voice
            )

            await communicate.save(output_path)

        asyncio.run(create_voice())

        if not os.path.isfile(output_path):
            raise RuntimeError("Voice file was not created")

        if os.path.getsize(output_path) == 0:
            raise RuntimeError("Generated voice file is empty")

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
    
