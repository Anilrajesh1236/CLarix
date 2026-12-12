"""Automated unit and API tests for ConceptIQ voice-first agentic bot."""

from __future__ import annotations

import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_engine import (
    ASK_MODE_PROMPT,
    detect_mode_intent,
    extract_youtube_id,
    parse_drive_link,
    process_agent_turn,
)
from app import app


class AgentEngineTests(unittest.TestCase):
    def test_detect_mode_intent_variants(self):
        self.assertEqual(detect_mode_intent("I choose YouTube")[0], "youtube")
        self.assertEqual(detect_mode_intent("open notes mode please")[0], "notes")
        self.assertEqual(detect_mode_intent("pdf drive link")[0], "pdf_drive")
        self.assertEqual(detect_mode_intent("select Google Drive")[0], "pdf_drive")
        self.assertEqual(detect_mode_intent("other topic flashcards")[0], "etc")
        self.assertIsNone(detect_mode_intent("hello there")[0])

    def test_extract_youtube_and_drive_links(self):
        self.assertEqual(
            extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        self.assertEqual(
            extract_youtube_id("https://youtu.be/dQw4w9WgXcQ"),
            "dQw4w9WgXcQ",
        )
        drive = parse_drive_link("https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQr/view?usp=sharing")
        self.assertIsNotNone(drive)
        self.assertEqual(drive["file_id"], "1AbCdEfGhIjKlMnOpQr")
        self.assertIn("preview", drive["preview_url"])

    def test_voice_mode_transition_and_reset(self):
        # Unrecognized speech stays in ask_mode
        res_unknown = process_agent_turn("um hello", stage="ask_mode")
        self.assertEqual(res_unknown.stage, "ask_mode")
        self.assertIsNone(res_unknown.mode)

        # Spoken mode transitions to active_mode
        res_notes = process_agent_turn("let's use notes", stage="ask_mode")
        self.assertEqual(res_notes.stage, "active_mode")
        self.assertEqual(res_notes.mode, "notes")

        # Voice command "switch mode" returns to ask_mode
        res_reset = process_agent_turn("switch mode", stage="active_mode", current_mode="notes")
        self.assertEqual(res_reset.stage, "ask_mode")
        self.assertIsNone(res_reset.mode)
        self.assertEqual(res_reset.reply, ASK_MODE_PROMPT)


class FlaskAppTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_initial_ask_mode_html_has_zero_buttons(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Concept IQ AI", html)
        self.assertIn("CONCEPT IQ", html)
        self.assertIn("Which mode do you select now?", html)
        self.assertNotIn("<button", html.lower())

    def test_agent_message_endpoint_voice_flow(self):
        resp = self.client.post(
            "/api/agent/message",
            json={"transcript": "PDF Drive link", "stage": "ask_mode"},
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["stage"], "active_mode")
        self.assertEqual(data["mode"], "pdf_drive")
        self.assertTrue(len(data["agent_trace"]) >= 2)

        # Now send a Drive link inside active_mode
        resp2 = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "https://drive.google.com/file/d/1XyZ9876543210AbCd/view",
                "stage": "active_mode",
                "current_mode": "pdf_drive",
            },
        )
        self.assertEqual(resp2.status_code, 200)
        data2 = resp2.get_json()
        self.assertEqual(data2["artifacts"]["drive_info"]["file_id"], "1XyZ9876543210AbCd")

    def test_upload_text_file(self):
        resp = self.client.post(
            "/api/agent/upload",
            data={"file": (io.BytesIO(b"Neural networks learn layered representations. Backpropagation computes gradients."), "notes.txt")},
            content_type="multipart/form-data",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["mode"], "pdf_drive")
        self.assertIn("Neural", " ".join(data["artifacts"]["key_concepts"]))

    def test_youtube_virtual_classroom_flow(self):
        # 1. Submit YouTube link -> analyzes concepts & prepares classroom asking readiness
        resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "https://www.youtube.com/watch?v=aircAruvnKk",
                "stage": "active_mode",
                "current_mode": "youtube",
            },
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["classroom_state"], "awaiting_ready")
        self.assertIn("Are you ready to take class?", data["reply"])
        classroom = data["artifacts"]["classroom"]
        self.assertGreaterEqual(len(classroom["lesson_steps"]), 3)

        # 2. User says "Yes, I am ready" -> starts class at Step 0
        resp_ready = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "Yes, I am ready",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": data["classroom_state"],
                "lesson_index": data["lesson_index"],
                "classroom_data": classroom,
            },
        )
        self.assertEqual(resp_ready.status_code, 200)
        ready_data = resp_ready.get_json()
        self.assertEqual(ready_data["classroom_state"], "in_class")
        self.assertEqual(ready_data["lesson_index"], 0)
        self.assertIn("Step 1/", ready_data["reply"])

        # 3. User says "Next" -> advances to Step 1
        resp_next = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "Next",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": ready_data["classroom_state"],
                "lesson_index": ready_data["lesson_index"],
                "classroom_data": classroom,
            },
        )
        self.assertEqual(resp_next.status_code, 200)
        next_data = resp_next.get_json()
        self.assertEqual(next_data["classroom_state"], "in_class")
        self.assertEqual(next_data["lesson_index"], 1)
        self.assertIn("Step 2/", next_data["reply"])

    def test_10_students_teaching_doubts_and_missed_topics(self):
        # 1. Load YouTube video to get 10-student classroom with reference concepts
        yt_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "https://www.youtube.com/watch?v=aircAruvnKk",
                "stage": "active_mode",
                "current_mode": "youtube",
            },
        ).get_json()
        classroom = yt_resp["artifacts"]["classroom"]
        self.assertEqual(classroom["student_count"], 10)
        self.assertEqual(len(classroom["students"]), 10)

        # 2. User enters teaching mode ("I will teach the concept")
        teach_start = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "I will teach the concept",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": yt_resp["classroom_state"],
                "classroom_data": classroom,
            },
        ).get_json()
        self.assertEqual(teach_start["classroom_state"], "user_teaching")

        # 3. User explains part of the concept, then completes teaching
        seg_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "This video introduces the core overview and intuition.",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": teach_start["classroom_state"],
                "classroom_data": classroom,
                "taught_segments": teach_start["taught_segments"],
            },
        ).get_json()
        self.assertEqual(seg_resp["classroom_state"], "user_teaching")
        self.assertEqual(seg_resp["speech_text"], "")
        self.assertEqual(len(seg_resp["taught_segments"]), 1)

        done_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "I am done",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": seg_resp["classroom_state"],
                "classroom_data": classroom,
                "taught_segments": seg_resp["taught_segments"],
            },
        ).get_json()
        self.assertEqual(done_resp["classroom_state"], "student_qa_loop")
        c1 = done_resp["artifacts"]["classroom"]
        self.assertEqual(c1["active_question"]["student_name"], "Aarav")

        # 4. User answers Aarav -> Maya (student #2) asks next question
        ans1_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "In edge cases, the core definition still bounds the output safely.",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": done_resp["classroom_state"],
                "classroom_data": c1,
                "taught_segments": done_resp["taught_segments"],
            },
        ).get_json()
        self.assertEqual(ans1_resp["classroom_state"], "student_qa_loop")
        c2 = ans1_resp["artifacts"]["classroom"]
        self.assertEqual(c2["active_question"]["student_name"], "Maya")
        self.assertEqual(len(c2["qa_exchanges"]), 1)

        # 5. User says "I got clarity" -> stops Q&A and all 10 students give instant feedback
        clarity_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "I got clarity",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": ans1_resp["classroom_state"],
                "classroom_data": c2,
                "taught_segments": ans1_resp["taught_segments"],
            },
        ).get_json()
        self.assertEqual(clarity_resp["classroom_state"], "clarity_summary")
        c3 = clarity_resp["artifacts"]["classroom"]
        self.assertIsNone(c3["active_question"])
        reports = c3["all_student_reports"]
        self.assertEqual(len(reports), 10)
        for rep in reports:
            self.assertIn("what_student_learned", rep)
            self.assertIn("what_user_understood", rep)
            self.assertIn("what_user_missed", rep)

    def test_opencv_focus_endpoint(self):
        import base64
        import cv2
        import numpy as np

        blank = np.zeros((180, 240, 3), dtype=np.uint8)
        ok, encoded = cv2.imencode(".jpg", blank)
        self.assertTrue(ok)
        data_url = "data:image/jpeg;base64," + base64.b64encode(encoded.tobytes()).decode("ascii")

        resp = self.client.post("/api/cv/focus", json={"image": data_url})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertFalse(data["face_detected"])
        self.assertEqual(data["focus_state"], "No Face Detected")
        self.assertEqual(data["img_w"], 240)
        self.assertEqual(data["img_h"], 180)

    def test_complete_class_and_show_missed_feedback(self):
        yt_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "https://www.youtube.com/watch?v=aircAruvnKk",
                "stage": "active_mode",
                "current_mode": "youtube",
            },
        ).get_json()
        classroom = yt_resp["artifacts"]["classroom"]

        # Start class
        start_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "Yes, I am ready",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": yt_resp["classroom_state"],
                "classroom_data": classroom,
            },
        ).get_json()
        self.assertEqual(start_resp["classroom_state"], "in_class")

        # Complete class
        comp_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "__COMPLETE_CLASS__",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": start_resp["classroom_state"],
                "lesson_index": start_resp["lesson_index"],
                "classroom_data": classroom,
            },
        ).get_json()
        self.assertEqual(comp_resp["classroom_state"], "class_completed")
        self.assertIn("Show Feedback", comp_resp["reply"])

        # Click Show Feedback -> missed_feedback_view
        fb_resp = self.client.post(
            "/api/agent/message",
            json={
                "transcript": "__SHOW_MISSED_FEEDBACK__",
                "stage": "active_mode",
                "current_mode": "youtube",
                "classroom_state": comp_resp["classroom_state"],
                "classroom_data": classroom,
                "taught_segments": [],
            },
        ).get_json()
        self.assertEqual(fb_resp["classroom_state"], "missed_feedback_view")
        mf = fb_resp["artifacts"]["classroom"]["missed_feedback"]
        self.assertGreaterEqual(len(mf["missed_topics"]), 1)

    def test_production_deployment_readiness(self):
        self.assertFalse(app.debug)
        health_resp = self.client.get("/api/health")
        self.assertEqual(health_resp.status_code, 200)
        self.assertEqual(health_resp.get_json()["status"], "ok")

        root_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root_dir, "requirements.txt"), encoding="utf-8") as f:
            reqs = f.read().lower()
        for pkg in ("flask", "jinja2", "opencv-python-headless", "numpy", "gunicorn"):
            self.assertIn(pkg, reqs)

        with open(os.path.join(root_dir, "Procfile"), encoding="utf-8") as f:
            procfile = f.read()
        self.assertIn("gunicorn app:app", procfile)
        self.assertIn("$PORT", procfile)

        with open(os.path.join(root_dir, "render.yaml"), encoding="utf-8") as f:
            render_cfg = f.read()
        self.assertIn("gunicorn app:app", render_cfg)
        self.assertIn("/api/health", render_cfg)


if __name__ == "__main__":
    unittest.main()
