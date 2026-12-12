# Concept IQ AI — Voice-First Agentic AI Bot

A voice-first Agentic AI study assistant built with Python (Flask) and Web Speech API (`SpeechRecognition` + `SpeechSynthesis`).

## Key Behavior
- **Zero-Button Mode Selection (`ask_mode`)**: On launch, the bot asks *"Which mode do you select now? You can say YouTube, Notes, PDF or Drive link, or another topic."* with **no buttons** shown in the interface.
- **Voice Assistance Mode Routing**: Speak `"YouTube"`, `"Notes"`, `"PDF / Drive link"`, or any custom topic/mode (`"Etc"`). The agentic planner classifies your intent and transitions into that mode's workspace.
- **Voice-Controlled Reset**: Say `"switch mode"` or `"change mode"` at any time to return to the buttonless voice mode prompt.
- **Optional LLM Integration**: Set `GEMINI_API_KEY` in your environment to power responses with Gemini; without an API key, the built-in local agentic synthesizer handles summaries, concepts, flashcards, and quizzes out of the box.

## Run Locally
```powershell
python app.py
```
Open `http://127.0.0.1:5000` in Chrome or Edge (recommended for Web Speech API voice recognition and speech synthesis).

## Run Tests
```powershell
python -m unittest discover -s tests -v
```

## Deploy on Render (Linux)
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 120`
- **Health Check Path:** `/api/health`
- **Environment Variables:** Set `GEMINI_API_KEY` (optional) in Render's Environment settings; `PORT` is injected automatically by Render.
- **Camera & Microphone:** Render serves your app over `https://*.onrender.com`, which satisfies browser secure-context requirements for Web Speech API voice recognition and `getUserMedia` OpenCV webcam tracking.

