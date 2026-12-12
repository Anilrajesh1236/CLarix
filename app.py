"""Flask server for ConceptIQ voice-first agentic AI bot."""

from __future__ import annotations

import os
from flask import Flask, jsonify, render_template, request
from werkzeug.middleware.proxy_fix import ProxyFix

from agent_engine import (
    ASK_MODE_PROMPT,
    process_agent_turn,
    process_uploaded_document,
)
from focus_cv import analyze_focus_frame, decode_data_url_image

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config["DEBUG"] = False
app.config["TESTING"] = False
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16 MB upload limit


@app.get("/")
def index():
    """Render the voice-first ConceptIQ bot interface in zero-button ask_mode."""
    return render_template("index.html", ask_mode_prompt=ASK_MODE_PROMPT)


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "service": "conceptiq-voice-agent"})


@app.post("/api/agent/message")
def agent_message():
    payload = request.get_json(silent=True) or {}
    transcript = str(payload.get("transcript", ""))
    stage = str(payload.get("stage", "ask_mode"))
    current_mode = payload.get("current_mode")
    custom_mode_label = payload.get("custom_mode_label")
    history = payload.get("history") or []
    classroom_state = payload.get("classroom_state")
    lesson_index = int(payload.get("lesson_index") or 0)
    classroom_data = payload.get("classroom_data")
    taught_segments = payload.get("taught_segments") or []

    result = process_agent_turn(
        transcript=transcript,
        stage=stage,
        current_mode=current_mode,
        custom_mode_label=custom_mode_label,
        history=history,
        classroom_state=classroom_state,
        lesson_index=lesson_index,
        classroom_data=classroom_data,
        taught_segments=taught_segments,
    )
    return jsonify(result.to_dict())


@app.post("/api/agent/upload")
def agent_upload():
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return jsonify({"error": "No file provided."}), 400
    raw_bytes = uploaded.read()
    result = process_uploaded_document(uploaded.filename, raw_bytes)
    return jsonify(result.to_dict())


@app.post("/api/agent/reset")
def agent_reset():
    return jsonify(
        {
            "reply": ASK_MODE_PROMPT,
            "speech_text": ASK_MODE_PROMPT,
            "stage": "ask_mode",
            "mode": None,
            "custom_mode_label": None,
            "agent_trace": [{"step": "tool:reset_mode", "detail": "Returned to voice mode selection."}],
            "artifacts": {},
        }
    )


@app.post("/api/cv/focus")
def cv_focus():
    """Analyze a webcam frame with OpenCV for face-focus tracking in the classroom."""
    frame_file = request.files.get("frame")
    if frame_file:
        raw_bytes = frame_file.read()
    else:
        payload = request.get_json(silent=True) or {}
        raw_bytes = decode_data_url_image(str(payload.get("image", "")))
    return jsonify(analyze_focus_frame(raw_bytes))


if __name__ == "__main__":
    host = os.environ.get(
        "HOST",
        "0.0.0.0" if (os.environ.get("PORT") or os.environ.get("RENDER")) else "127.0.0.1",
    )
    port = int(os.environ.get("PORT", "5000"))
    app.run(host=host, port=port, debug=False)
