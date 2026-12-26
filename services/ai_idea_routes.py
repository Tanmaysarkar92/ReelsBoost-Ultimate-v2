
import os
import json
import logging
import hmac

from flask import Blueprint, request, session, jsonify
from groq import Groq


logger = logging.getLogger("ReelsBoost")

ai_idea_routes = Blueprint(
    "ai_idea_routes",
    __name__,
    url_prefix="/api/ai-ideas"
)

MAX_INPUT_LENGTH = 500
ALLOWED_DURATIONS = (30, 45, 60)


def is_authorized_owner():
    user_id = str(session.get("user_id") or "")
    owner_id = str(os.getenv("REELSBOOST_OWNER_USER_ID") or "")

    if not user_id or not owner_id:
        return False

    return hmac.compare_digest(user_id, owner_id)


def get_groq_client():
    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not configured")

    return Groq(api_key=api_key)


def get_model():
    return os.getenv("GROQ_MODEL") or "llama-3.3-70b-versatile"


def ask_ai(prompt):
    client = get_groq_client()

    response = client.chat.completions.create(
        model=get_model(),
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a professional YouTube Shorts content "
                    "planner. Create original, accurate, engaging content. "
                    "Never invent facts, statistics, or breaking news. "
                    "Return valid JSON only, without Markdown fences."
                )
            },
            {
                "role": "user",
                "content": prompt
            }
        ],
        temperature=0.7,
        max_tokens=2500
    )

    content = response.choices[0].message.content

    if not content:
        raise RuntimeError("AI returned an empty response")

    content = content.strip()

    if content.startswith("```"):
        content = content.split("\n", 1)[-1]
        if content.endswith("```"):
            content = content[:-3].strip()

    return json.loads(content)


@ai_idea_routes.before_request
def protect_ai_idea_routes():
    if not session.get("user_id"):
        return jsonify({
            "success": False,
            "error": "Please login first"
        }), 401

    if not is_authorized_owner():
        return jsonify({
            "success": False,
            "error": "AI idea generation is currently restricted."
        }), 403


@ai_idea_routes.route("/topics", methods=["POST"])
def generate_topics():
    data = request.get_json(silent=True) or {}

    niche = str(data.get("niche") or "Artificial Intelligence").strip()
    language = str(data.get("language") or "Bengali + English").strip()

    if not niche or len(niche) > MAX_INPUT_LENGTH:
        return jsonify({
            "success": False,
            "error": "Enter a topic or niche under 500 characters."
        }), 400

    prompt = f"""
Create exactly 5 original YouTube Shorts topic ideas.

Niche: {niche}
Language preference: {language}
Audience: global beginners and curious viewers.

Return this JSON structure:
{{
  "topics": [
    {{
      "topic": "Short topic name",
      "hook": "A strong opening line",
      "angle": "What the short will explain"
    }}
  ]
}}

Keep topics practical, engaging, and suitable for 30-60 second videos.
Do not claim that these are live trending topics.
"""

    try:
        result = ask_ai(prompt)
        topics = result.get("topics")

        if not isinstance(topics, list) or not topics:
            raise ValueError("Invalid topic response")

        return jsonify({
            "success": True,
            "topics": topics[:5]
        }), 200

    except Exception:
        logger.exception("AI topic generation failed")

        return jsonify({
            "success": False,
            "error": "Could not generate topics. Please try again."
        }), 502


@ai_idea_routes.route("/script", methods=["POST"])
def generate_script():
    data = request.get_json(silent=True) or {}

    topic = str(data.get("topic") or "").strip()
    language = str(data.get("language") or "Bengali + English").strip()

    try:
        duration = int(data.get("duration", 30))
    except (TypeError, ValueError):
        return jsonify({
            "success": False,
            "error": "Invalid duration."
        }), 400

    if not topic or len(topic) > MAX_INPUT_LENGTH:
        return jsonify({
            "success": False,
            "error": "Enter a topic under 500 characters."
        }), 400

    if duration not in ALLOWED_DURATIONS:
        return jsonify({
            "success": False,
            "error": "Duration must be 30, 45 or 60 seconds."
        }), 400

    prompt = f"""
Create a ready-to-use YouTube Shorts script.

Topic: {topic}
Language: {language}
Target duration: {duration} seconds.
Channel: Sarkar AI Quantum.

Return valid JSON:
{{
  "title": "YouTube title",
  "script": "[BN] ... [EN] ...",
  "description": "YouTube description",
  "tags": ["tag1", "tag2", "tag3"]
}}

Requirements:
- Start with a powerful hook.
- Use natural spoken language.
- Alternate Bengali and English sections where suitable.
- Use [BN] before Bengali sections and [EN] before English sections.
- Keep the script suitable for the requested duration.
- Do not add unsupported facts or statistics.
- Make the ending engaging and include a natural subscribe call-to-action.
- Return only JSON.
"""

    try:
        result = ask_ai(prompt)

        required_fields = ("title", "script", "description", "tags")

        if not all(result.get(field) for field in required_fields):
            raise ValueError("Incomplete script response")

        if not isinstance(result["tags"], list):
            raise ValueError("Invalid tags response")

        result["tags"] = [
            str(tag).strip()
            for tag in result["tags"][:15]
            if str(tag).strip()
        ]

        return jsonify({
            "success": True,
            "content": result
        }), 200

    except Exception:
        logger.exception("AI script generation failed")

        return jsonify({
            "success": False,
            "error": "Could not generate the script. Please try again."
        }), 502
