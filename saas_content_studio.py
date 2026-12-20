
import os
import logging
from flask import Blueprint, request, jsonify, session
from groq import Groq

logger = logging.getLogger("ReelsBoost")

content_studio = Blueprint(
    "content_studio",
    __name__,
    url_prefix="/api/content"
)

ALLOWED_TASKS = {
    "caption": "Write an engaging social media caption.",
    "script": "Create a short vertical video script.",
    "hashtags": "Generate relevant hashtags.",
    "ideas": "Generate creative content ideas.",
    "description": "Write a YouTube description.",
    "shorts": "Create a complete YouTube Shorts production script."
}

SYSTEM_PROMPT = """
You are the professional AI scriptwriter for
Sarkar AI Quantum.

Create original, engaging AI and technology content.

Default language: Bengali mixed naturally with English.

For YouTube Shorts:
1. Start with a powerful 3-second hook.
2. Write a 30-60 second voiceover.
3. Divide the video into clear scenes.
4. Suggest suitable visual ideas for every scene.
5. Provide short subtitle text.
6. End with a natural subscribe call-to-action.
7. Provide an attractive YouTube title.
8. Provide a useful description and hashtags.

Use simple Bengali with natural English technical terms.
Keep facts accurate. Never invent statistics or news.
Do not copy existing creators' scripts.

Output in a clean, structured format.
"""

@content_studio.route("/generate", methods=["POST"])
def generate_content():

    user_id = session.get("user_id")

    if not user_id:
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    data = request.get_json(silent=True) or {}

    task = str(
        data.get("task", "caption")
    ).lower().strip()

    topic = str(
        data.get("topic", "")
    ).strip()

    language = str(
        data.get("language", "Bengali + English")
    ).strip()

    platform = str(
        data.get("platform", "YouTube Shorts")
    ).strip()

    if task not in ALLOWED_TASKS:
        return jsonify({
            "success": False,
            "error": "Unsupported content task"
        }), 400

    if not topic:
        return jsonify({
            "success": False,
            "error": "Please enter a topic"
        }), 400

    if len(topic) > 4000:
        return jsonify({
            "success": False,
            "error": "Topic is too long"
        }), 400

    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        return jsonify({
            "success": False,
            "error": "AI service is not configured"
        }), 503

    prompt = f"""
Task: {ALLOWED_TASKS[task]}

Channel: Sarkar AI Quantum
Platform: {platform}
Language: {language}
Topic: {topic}

If the task is shorts, create:
- Hook
- Voiceover script
- Scene-by-scene visual suggestions
- Subtitle lines
- YouTube title
- Description
- Hashtags
- Subscribe call-to-action

Make the output ready for video production.
"""

    try:
        client = Groq(api_key=api_key)

        response = client.chat.completions.create(
            model=os.getenv(
                "GROQ_MODEL",
                "llama-3.3-70b-versatile"
            ),
            messages=[
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT
                },
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.7,
            max_tokens=2500
        )

        result = response.choices[0].message.content

        if not result:
            raise ValueError("Empty AI response")

        return jsonify({
            "success": True,
            "task": task,
            "platform": platform,
            "language": language,
            "content": result
        })

    except Exception:
        logger.exception(
            "Content generation failed for user_id=%s",
            user_id
        )

        return jsonify({
            "success": False,
            "error": "Content generation is temporarily unavailable"
        }), 503
        
