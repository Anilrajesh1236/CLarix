(() => {
  const SpeechRecognition =
    window.SpeechRecognition || window.webkitSpeechRecognition || null;

  const state = {
    stage: "ask_mode", // "ask_mode" | "active_mode"
    mode: null,
    customModeLabel: null,
    history: [],
    agentTrace: [],
    artifacts: {},
    classroomState: null, // "awaiting_ready" | "in_class" | "user_teaching" | "student_feedback" | null
    lessonIndex: 0,
    taughtSegments: [],
    classroomAnimId: null,
    cvActive: false,
    cvStream: null,
    cvTimer: null,
    cvRenderId: null,
    cvInFlight: false,
    cvResult: {
      face_detected: false,
      eyes_detected: 0,
      focus_score: 0,
      focus_state: "Ready",
      guidance: "Click Enable Focus Cam to lock OpenCV onto your face.",
      bbox: null,
      eyes: [],
      img_w: 320,
      img_h: 240,
    },
    isSpeaking: false,
    isProcessing: false,
    botMuted: false,
    activeUtterance: null,
    micBlocked: false,
    recognition: null,
    voiceEnabled: Boolean(SpeechRecognition),
  };

  const askModeStage = document.getElementById("askModeStage");
  const activeWorkspace = document.getElementById("activeWorkspace");
  const voiceOrb = document.getElementById("voiceOrb");
  const voiceStateLabel = document.getElementById("voiceStateLabel");
  const liveTranscript = document.getElementById("liveTranscript");
  const gestureNotice = document.getElementById("gestureNotice");

  function setOrbState(modeClass, labelText) {
    if (!voiceOrb || !voiceStateLabel) return;
    voiceOrb.classList.remove("is-listening", "is-speaking", "is-thinking");
    if (modeClass) voiceOrb.classList.add(modeClass);
    voiceStateLabel.textContent = labelText;

    const topVoiceStatus = document.getElementById("topbarVoiceStatus");
    if (topVoiceStatus) {
      topVoiceStatus.textContent = labelText;
    }
  }

  function stopRecognition() {
    if (state.recognition) {
      try {
        state.recognition.onend = null;
        state.recognition.abort();
      } catch (_) {
        // Ignore abort errors on inactive recognition
      }
    }
  }

  function startRecognition() {
    if (window.isSecureContext === false) {
      setOrbState(
        "is-thinking",
        "Microphone requires HTTPS (enabled automatically on Render) or localhost"
      );
      return;
    }
    if (!SpeechRecognition) {
      setOrbState(
        "is-thinking",
        "Voice recognition requires Chrome or Edge with microphone access"
      );
      return;
    }
    if (state.isSpeaking || state.isProcessing) return;

    stopRecognition();

    const recognition = new SpeechRecognition();
    recognition.lang = "en-US";
    recognition.interimResults = true;
    recognition.continuous = false;
    recognition.maxAlternatives = 1;

    recognition.onstart = () => {
      state.micBlocked = false;
      gestureNotice.classList.add("is-hidden");
      setOrbState("is-listening", "Listening via voice assistance...");
    };

    recognition.onresult = (event) => {
      let interim = "";
      let finalText = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const transcript = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalText += transcript;
        } else {
          interim += transcript;
        }
      }

      const display = (finalText || interim).trim();
      if (display && liveTranscript) {
        liveTranscript.textContent = display;
      }

      if (finalText.trim()) {
        handleUserUtterance(finalText.trim());
      }
    };

    recognition.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        state.micBlocked = true;
        gestureNotice.classList.remove("is-hidden");
        setOrbState("is-thinking", "Microphone permission needed");
      }
    };

    recognition.onend = () => {
      if (!state.isSpeaking && !state.isProcessing && !state.micBlocked) {
        setTimeout(() => {
          if (!state.isSpeaking && !state.isProcessing && !state.micBlocked) {
            startRecognition();
          }
        }, 350);
      }
    };

    state.recognition = recognition;
    try {
      recognition.start();
    } catch (_) {
      gestureNotice.classList.remove("is-hidden");
    }
  }

  function speakText(text, onDone) {
    if (!("speechSynthesis" in window) || !text || state.botMuted) {
      state.isSpeaking = false;
      if (onDone) onDone();
      startRecognition();
      return;
    }

    stopRecognition();
    const wasBusy = window.speechSynthesis.speaking || window.speechSynthesis.pending;
    if (wasBusy) {
      window.speechSynthesis.cancel();
    }
    state.isSpeaking = true;
    setOrbState("is-speaking", "Speaking...");

    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.02;
    utterance.pitch = 1.0;
    state.activeUtterance = utterance;

    let finished = false;
    const finish = () => {
      if (finished) return;
      finished = true;
      state.isSpeaking = false;
      state.activeUtterance = null;
      if (onDone) onDone();
      startRecognition();
    };

    utterance.onend = finish;
    utterance.onerror = finish;

    // Fallback timer in case browser blocks autoplay speech until user gesture
    const fallbackTimer = setTimeout(() => {
      if (!window.speechSynthesis.speaking && state.isSpeaking) {
        gestureNotice.classList.remove("is-hidden");
        finish();
      }
    }, 2600);

    utterance.onstart = () => {
      clearTimeout(fallbackTimer);
    };

    const startSpeech = () => {
      try {
        if (window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }
        window.speechSynthesis.speak(utterance);
      } catch (_) {
        clearTimeout(fallbackTimer);
        finish();
      }
    };

    if (wasBusy) {
      setTimeout(startSpeech, 60);
    } else {
      startSpeech();
    }
  }

  async function handleUserUtterance(text) {
    if (!text || state.isProcessing) return;
    state.isProcessing = true;
    stopRecognition();
    setOrbState("is-thinking", "Agent reasoning...");

    state.history.push({ role: "user", content: text });

    try {
      const response = await fetch("/api/agent/message", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          transcript: text,
          stage: state.stage,
          current_mode: state.mode,
          custom_mode_label: state.customModeLabel,
          history: state.history,
          classroom_state: state.classroomState,
          lesson_index: state.lessonIndex,
          classroom_data: (state.artifacts && state.artifacts.classroom) || null,
          taught_segments: state.taughtSegments,
        }),
      });
      const data = await response.json();
      applyAgentResponse(data);
    } catch (err) {
      state.isProcessing = false;
      setOrbState("is-listening", "Connection error — listening again");
      startRecognition();
    }
  }

  function applyAgentResponse(data) {
    state.isProcessing = false;
    state.stage = data.stage || "ask_mode";
    state.mode = data.mode || null;
    state.customModeLabel = data.custom_mode_label || null;
    state.agentTrace = data.agent_trace || [];
    state.classroomState = data.classroom_state || null;
    state.lessonIndex = Number.isInteger(data.lesson_index) ? data.lesson_index : 0;
    if (Array.isArray(data.taught_segments)) {
      state.taughtSegments = data.taught_segments;
    }

    if (data.artifacts && Object.keys(data.artifacts).length > 0) {
      const prevArtifacts = state.artifacts || {};
      state.artifacts = { ...prevArtifacts, ...data.artifacts };
    } else if (state.stage === "ask_mode") {
      state.artifacts = {};
      state.classroomState = null;
      state.lessonIndex = 0;
      state.taughtSegments = [];
    }

    state.history.push({ role: "agent", content: data.reply || "" });
    document.body.dataset.stage = state.stage;

    if (state.stage === "ask_mode") {
      renderAskModeScreen(data.reply);
    } else {
      renderActiveWorkspace();
    }

    const toSpeak =
      data.speech_text !== undefined && data.speech_text !== null
        ? data.speech_text
        : data.reply || "";
    if (toSpeak && !state.botMuted) {
      speakText(toSpeak);
    } else {
      state.isSpeaking = false;
      startRecognition();
    }
  }

  function stopClassroomAnimation() {
    if (state.classroomAnimId) {
      cancelAnimationFrame(state.classroomAnimId);
      state.classroomAnimId = null;
    }
  }

  function renderAskModeScreen(promptText) {
    stopClassroomAnimation();
    stopCvFocusLoop();
    // Ensure zero buttons exist in the DOM while asking for the mode type
    activeWorkspace.innerHTML = "";
    activeWorkspace.classList.add("is-hidden");
    askModeStage.classList.remove("is-hidden");

    const promptSub = document.getElementById("botPromptSub");
    if (promptSub && promptText) {
      promptSub.textContent = promptText;
    }
    if (liveTranscript) {
      liveTranscript.textContent =
        "Listening for YouTube, Notes, PDF / Drive link, or another topic...";
    }
  }

  function modeDisplayName() {
    if (state.customModeLabel) return state.customModeLabel;
    const map = {
      youtube: "YouTube Mode",
      notes: "Notes Mode",
      pdf_drive: "PDF / Drive Link Mode",
      etc: "Custom / Research Mode",
    };
    return map[state.mode] || "Active Mode";
  }

  function renderActiveWorkspace() {
    askModeStage.classList.add("is-hidden");
    activeWorkspace.classList.remove("is-hidden");

    const modeTitle = modeDisplayName();
    const traceHtml = state.agentTrace
      .map(
        (item) => `
          <div class="trace-item">
            <span class="trace-step">${escapeHtml(item.step || "step")}</span>
            <span>${escapeHtml(item.detail || "")}</span>
          </div>`
      )
      .join("");

    const chatHtml = state.history
      .map(
        (msg) => `
          <div class="msg ${msg.role === "user" ? "msg-user" : "msg-agent"}">
            ${escapeHtml(msg.content)}
          </div>`
      )
      .join("");

    activeWorkspace.innerHTML = `
      <header class="workspace-topbar">
        <div class="topbar-left">
          <span class="bot-mini-badge" aria-hidden="true">
            <svg viewBox="0 0 100 100" xmlns="http://www.w3.org/2000/svg">
              <rect x="20" y="14" width="60" height="48" rx="23" fill="#f8fafc" />
              <rect x="27" y="21" width="46" height="34" rx="16" fill="#1b0e36" />
              <circle cx="42" cy="37" r="4.5" fill="#f5d0fe" />
              <circle cx="58" cy="37" r="4.5" fill="#f5d0fe" />
              <path d="M45 45 Q50 51 55 45 Z" fill="#f5d0fe" />
              <path d="M35 66 Q50 64 65 66 Q63 86 50 90 Q37 86 35 66 Z" fill="#e2e8f0" />
              <text x="50" y="79" text-anchor="middle" fill="#4c1d95" font-size="6.5" font-weight="700">IQ AI</text>
            </svg>
          </span>
          <span class="brand-name">Concept IQ AI</span>
          <span class="mode-badge">${escapeHtml(modeTitle)}</span>
          <span id="topbarVoiceStatus" class="topbar-voice-status">Voice active</span>
        </div>
        <div class="topbar-actions">
          <button type="button" id="teachStudentsTopBtn" class="btn">Teach to 10 Students</button>
          <button type="button" id="muteBotBtn" class="btn">${state.botMuted ? "Unmute Bot" : "Mute Bot"}</button>
          <button type="button" id="voiceListenBtn" class="btn">Listen Now</button>
          <button type="button" id="switchModeBtn" class="btn">Switch Mode</button>
        </div>
      </header>

      <div class="workspace-grid">
        ${renderVirtualClassroomPanel()}

        <section class="panel">
          <h2 class="panel-title">Agentic Conversation &amp; Input</h2>
          <div id="chatLog" class="chat-log">${chatHtml}</div>
          ${renderModeInputForm()}
        </section>

        <aside class="panel">
          <h2 class="panel-title">Agentic Reasoning &amp; Study Output</h2>
          <div class="trace-list">${traceHtml || '<div class="trace-item">Ready for source input.</div>'}</div>
          ${renderArtifactsPanel()}
        </aside>
      </div>
    `;

    const chatLog = document.getElementById("chatLog");
    if (chatLog) chatLog.scrollTop = chatLog.scrollHeight;

    bindWorkspaceEvents();
    if (state.artifacts && state.artifacts.classroom) {
      startClassroomAnimation();
      if (state.cvActive && state.cvStream) {
        const video = document.getElementById("cvVideo");
        if (video) {
          video.srcObject = state.cvStream;
          video.play().catch(() => {});
        }
      }
      drawCvOverlay();
    } else {
      stopClassroomAnimation();
      stopCvFocusLoop();
    }
  }

  function renderVirtualClassroomPanel() {
    const classroom = state.artifacts && state.artifacts.classroom;
    if (!classroom) return "";

    const steps = classroom.lesson_steps || [];
    const currentStep = steps[Math.min(state.lessonIndex, Math.max(0, steps.length - 1))] || {};
    const feedback = classroom.feedback || null;
    const activeQ = classroom.active_question || null;
    const allReports = classroom.all_student_reports || null;

    let pillText = "Classroom Ready • 10 Students Seated";
    let pillClass = "is-waiting";
    let teacherPrompt = classroom.ready_prompt || "Are you ready to take class?";
    let controlsHtml = `
      <button type="button" id="startClassBtn" class="btn btn-primary">Yes, Start Class</button>
      <button type="button" id="teachClassBtn" class="btn">Teach Concept Myself</button>
      <button type="button" id="waitClassBtn" class="btn">Wait</button>
    `;

    if (state.classroomState === "in_class") {
      pillText = `Live Class • Concept ${state.lessonIndex + 1} of ${steps.length}`;
      pillClass = "";
      teacherPrompt = `${currentStep.heading || "Lesson"} — ${currentStep.teacher_script || ""}`;
      const isLastStep = state.lessonIndex >= Math.max(0, steps.length - 1);
      controlsHtml = `
        <button type="button" id="prevLessonBtn" class="btn">Prev</button>
        <button type="button" id="nextLessonBtn" class="btn ${isLastStep ? "" : "btn-primary"}">${isLastStep ? "Finish Last Step" : "Next Concept"}</button>
        <button type="button" id="completeClassBtn" class="btn ${isLastStep ? "btn-primary" : ""}">Complete Class</button>
        <button type="button" id="teachClassBtn" class="btn">Teach Concept Myself</button>
      `;
    } else if (state.classroomState === "class_completed") {
      pillText = "Class Completed • Feedback Ready";
      pillClass = "is-waiting";
      teacherPrompt =
        "You completed the class! Click 'Show Feedback' to see feedback on what you missed.";
      controlsHtml = `
        <button type="button" id="showMissedFeedbackBtn" class="btn btn-primary">Show Feedback (What I Missed)</button>
        <button type="button" id="teachClassBtn" class="btn">Teach Concept Myself</button>
      `;
    } else if (state.classroomState === "user_teaching") {
      pillText = `Bot Silent • 10 Students Taking Notes (${state.taughtSegments.length} segments)`;
      pillClass = "";
      teacherPrompt =
        "The bot is silent while you take the class. Explain your concept by voice or text, then say 'I am done' or click Finish Teaching.";
      controlsHtml = `
        <button type="button" id="completeTeachingBtn" class="btn btn-primary">Finish Teaching &amp; Start Student Questions</button>
      `;
    } else if (state.classroomState === "student_qa_loop" && activeQ) {
      const qCount = (classroom.qa_exchanges || []).length + 1;
      pillText = `10-Agent Q&A Loop • Question ${qCount} (${activeQ.student_name})`;
      pillClass = "is-waiting";
      teacherPrompt = `${activeQ.student_name} (${activeQ.student_role}) asks: "${activeQ.question}" — Answer by voice/text, or say "I got clarity" to stop.`;
      controlsHtml = `
        <button type="button" id="gotClarityBtn" class="btn btn-primary">I Got Clarity (Stop &amp; Show All 10 Feedbacks)</button>
      `;
    } else if (state.classroomState === "clarity_summary" && allReports) {
      pillText = "Class Completed • Clarity & 10-Student Feedback";
      pillClass = "";
      teacherPrompt =
        "All 10 student agents stopped asking questions. Click 'Show Feedback' to focus on what you missed or review every student's report below.";
      controlsHtml = `
        <button type="button" id="showMissedFeedbackBtn" class="btn btn-primary">Show Feedback (What I Missed)</button>
        <button type="button" id="teachClassBtn" class="btn">Teach Another Concept</button>
        <button type="button" id="startClassBtn" class="btn">Watch AI Lesson</button>
      `;
    } else if (state.classroomState === "missed_feedback_view") {
      pillText = "Missed Topics Feedback • Class Review";
      pillClass = "is-waiting";
      teacherPrompt =
        "Here is your feedback on what you missed. Speak or type a recap below to cover any missed topics!";
      controlsHtml = `
        <button type="button" id="teachClassBtn" class="btn">Re-Teach to 10 Students</button>
        <button type="button" id="startClassBtn" class="btn btn-primary">Restart AI Class</button>
      `;
    } else if (state.classroomState === "student_feedback" && feedback) {
      pillText = "10 Students Feedback • Doubts & Missed Topics";
      pillClass = "is-waiting";
      teacherPrompt =
        "Students raised their hands with doubts and pointed out topics you missed. Reply by voice or text to answer their doubts!";
      controlsHtml = `
        <button type="button" id="teachClassBtn" class="btn">Re-Teach Concept</button>
        <button type="button" id="startClassBtn" class="btn btn-primary">Watch AI Lesson</button>
      `;
    }

    let extraPanelHtml = "";
    if (state.classroomState === "missed_feedback_view" && classroom.missed_feedback) {
      extraPanelHtml = renderMissedFeedbackPanel(classroom.missed_feedback);
    } else if (state.classroomState === "clarity_summary" && allReports) {
      extraPanelHtml = renderAll10StudentReports(classroom.clarity_summary || { all_student_reports: allReports });
    } else if (state.classroomState === "student_feedback" && feedback) {
      extraPanelHtml = renderStudentFeedbackCards(feedback);
    }

    return `
      <section class="classroom-stage-panel" aria-label="Virtual animated classroom">
        <div class="classroom-header">
          <div class="classroom-title-group">
            <span class="panel-title">Virtual Classroom: ${escapeHtml(classroom.video_title || "Concept Lesson")}</span>
            <span class="classroom-live-pill ${pillClass}">${escapeHtml(pillText)}</span>
          </div>
          <span style="font-size:0.84rem;color:#94a3b8;">10 Student Agents Seated • Instructor: ${escapeHtml(classroom.instructor || "AI Professor")}</span>
        </div>

        <div class="classroom-main-row">
          <div class="classroom-canvas-wrap">
            <canvas id="classroomCanvas" width="1280" height="720"></canvas>
          </div>

          <aside class="cv-focus-board" aria-label="OpenCV face focus monitor">
            <div class="cv-board-head">
              <span class="cv-board-title">OpenCV Focus Board</span>
              <span id="cvStatusTag" class="cv-status-tag">${escapeHtml(state.cvResult.focus_state || "Ready")}</span>
            </div>

            <div class="cv-video-frame">
              <video id="cvVideo" autoplay playsinline muted style="display:none;"></video>
              <canvas id="cvOverlayCanvas" width="320" height="240"></canvas>
            </div>

            <div class="cv-metrics">
              <div class="cv-meter-row">
                <span>Face Focus Score</span>
                <strong id="cvScoreText">${state.cvResult.focus_score || 0}%</strong>
              </div>
              <div class="cv-meter-track">
                <div id="cvMeterFill" class="cv-meter-fill" style="width:${state.cvResult.focus_score || 0}%"></div>
              </div>
              <div class="cv-meter-row">
                <span id="cvEyesText">Eyes Locked: ${state.cvResult.eyes_detected || 0}/2</span>
                <span>OpenCV Haar</span>
              </div>
              <p id="cvGuidanceText" class="cv-guidance">${escapeHtml(state.cvResult.guidance || "")}</p>
            </div>

            <button type="button" id="toggleCvCamBtn" class="btn btn-primary" style="width:100%;">
              ${state.cvActive ? "Pause Focus Cam" : "Enable Focus Cam"}
            </button>
          </aside>
        </div>

        <div class="classroom-overlay-bar">
          <div class="classroom-teacher-prompt">
            <strong>Classroom Status:</strong> ${escapeHtml(teacherPrompt)}
          </div>
          <div class="classroom-controls">${controlsHtml}</div>
        </div>
        ${extraPanelHtml}
      </section>
    `;
  }

  function renderAll10StudentReports(summary) {
    const reports = summary.all_student_reports || [];
    const covered = summary.covered_topics || [];
    const missed = summary.missed_topics || [];

    const coveredHtml = covered.length
      ? covered.map((c) => `<span class="covered-chip">${escapeHtml(c)}</span>`).join("")
      : `<span class="missed-chip">Brief explanation</span>`;

    const missedHtml = missed.length
      ? missed.map((m) => `<span class="missed-chip">${escapeHtml(m)}</span>`).join("")
      : `<span class="covered-chip">None — all key topics covered!</span>`;

    const cardsHtml = reports
      .map(
        (r) => `
          <div class="student-report-card">
            <div class="student-report-head">
              <strong>${escapeHtml(r.student_name)}</strong>
              <span class="student-role-tag">${escapeHtml(r.student_role)}</span>
            </div>
            <p><strong>Learned:</strong> ${escapeHtml(r.what_student_learned)}</p>
            <p><strong>You understood:</strong> ${escapeHtml(r.what_user_understood)}</p>
            <p class="missed-line"><strong>You missed:</strong> ${escapeHtml(r.what_user_missed)}</p>
          </div>`
      )
      .join("");

    return `
      <div class="clarity-summary-wrap">
        <div class="feedback-card">
          <h4>Overall Class Coverage (${reports.length} Students Responded)</h4>
          <div class="concepts-row" style="margin-bottom:8px;">
            <strong style="font-size:0.84rem;color:#6ee7b7;margin-right:6px;">Understood:</strong> ${coveredHtml}
          </div>
          <div class="concepts-row">
            <strong style="font-size:0.84rem;color:#fda4af;margin-right:6px;">Missed:</strong> ${missedHtml}
          </div>
        </div>
        <div class="ten-reports-grid">${cardsHtml}</div>
      </div>
    `;
  }

  function renderMissedFeedbackPanel(summary) {
    const missed = summary.missed_topics || [];
    const covered = summary.covered_topics || [];
    const reports = summary.all_student_reports || [];

    const missedHtml = missed.length
      ? missed.map((m) => `<span class="missed-chip">${escapeHtml(m)}</span>`).join("")
      : `<span class="covered-chip">None — you covered every topic!</span>`;

    const coveredHtml = covered.length
      ? covered.map((c) => `<span class="covered-chip">${escapeHtml(c)}</span>`).join("")
      : `<span class="missed-chip">No explanation recorded yet — recap below to test your mastery</span>`;

    const notesHtml = reports
      .slice(0, 4)
      .map(
        (r) => `
          <div class="feedback-doubt-item">
            <strong>${escapeHtml(r.student_name)} (${escapeHtml(r.student_role)}):</strong>
            ${escapeHtml(r.what_user_missed)}
          </div>`
      )
      .join("");

    return `
      <div class="clarity-summary-wrap">
        <div class="student-feedback-grid">
          <div class="feedback-card">
            <h4>What You Missed in This Class</h4>
            <div class="concepts-row" style="margin-bottom:10px;">${missedHtml}</div>
            <h4>What You Covered Well</h4>
            <div class="concepts-row" style="margin-bottom:12px;">${coveredHtml}</div>
            <form id="missedRecapForm" class="mode-input-form">
              <div class="mode-input-row">
                <input id="missedRecapInput" class="input-field" type="text"
                  placeholder="Give your recap or explain the missed topics to update feedback..." required />
                <button type="submit" class="btn btn-primary">Update Feedback</button>
              </div>
            </form>
          </div>
          <div class="feedback-card">
            <h4>Student Agents' Missed-Topic Notes</h4>
            <div class="feedback-doubts-list">${notesHtml}</div>
          </div>
        </div>
      </div>
    `;
  }

  function renderStudentFeedbackCards(feedback) {
    const doubtsHtml = (feedback.student_doubts || [])
      .map(
        (d) => `
          <div class="feedback-doubt-item">
            <strong>${escapeHtml(d.student_name)} raises hand:</strong> ${escapeHtml(d.doubt)}
          </div>`
      )
      .join("");

    const missed = feedback.missed_topics || [];
    const covered = feedback.covered_topics || [];

    const missedHtml = missed.length
      ? missed.map((m) => `<span class="missed-chip">${escapeHtml(m)}</span>`).join("")
      : `<span class="covered-chip">None — all key topics covered!</span>`;

    const coveredHtml = covered.length
      ? covered.map((c) => `<span class="covered-chip">${escapeHtml(c)}</span>`).join("")
      : `<span class="missed-chip">Explain more details to verify coverage</span>`;

    return `
      <div class="student-feedback-grid">
        <div class="feedback-card">
          <h4>10 Students' Doubts After Your Explanation</h4>
          <div class="feedback-doubts-list">${doubtsHtml}</div>
        </div>
        <div class="feedback-card">
          <h4>Topics You Missed to Tell (${escapeHtml(feedback.missed_reporter || "Priya")} &amp; ${escapeHtml(feedback.second_reporter || "Ananya")})</h4>
          <div class="concepts-row">${missedHtml}</div>
          <h4 style="margin-top:12px;">Topics You Covered Well</h4>
          <div class="concepts-row">${coveredHtml}</div>
        </div>
      </div>
    `;
  }

  function startClassroomAnimation() {
    stopClassroomAnimation();
    const canvas = document.getElementById("classroomCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const W = 960;
    const H = 540;
    const scaleX = canvas.width / W;
    const scaleY = canvas.height / H;

    // Exactly 10 named students seated across 3 perspective rows of wooden benches
    const students = [
      // Back row (4 students)
      { id: 0, name: "Aarav", row: 0, x: 190, y: 316, scale: 0.68, hair: "#1e293b", shirt: "#3b82f6", skin: "#f1c27d", phase: 0.2 },
      { id: 1, name: "Maya", row: 0, x: 382, y: 316, scale: 0.68, hair: "#7c2d12", shirt: "#10b981", skin: "#e0ac69", phase: 1.4 },
      { id: 2, name: "Liam", row: 0, x: 578, y: 316, scale: 0.68, hair: "#0f172a", shirt: "#ec4899", skin: "#c68642", phase: 2.3 },
      { id: 3, name: "Priya", row: 0, x: 770, y: 316, scale: 0.68, hair: "#3b0764", shirt: "#f97316", skin: "#e0ac69", phase: 0.8 },
      // Middle row (3 students)
      { id: 4, name: "Noah", row: 1, x: 245, y: 390, scale: 0.84, hair: "#92400e", shirt: "#8b5cf6", skin: "#ffdbac", phase: 0.9 },
      { id: 5, name: "Zara", row: 1, x: 480, y: 390, scale: 0.84, hair: "#1e1b4b", shirt: "#0ea5e9", skin: "#f1c27d", phase: 2.0 },
      { id: 6, name: "Ethan", row: 1, x: 715, y: 390, scale: 0.84, hair: "#451a03", shirt: "#f59e0b", skin: "#8d5524", phase: 3.1 },
      // Front row (3 students)
      { id: 7, name: "Diya", row: 2, x: 215, y: 476, scale: 1.0, hair: "#090d16", shirt: "#06b6d4", skin: "#e0ac69", phase: 1.7 },
      { id: 8, name: "Lucas", row: 2, x: 480, y: 476, scale: 1.0, hair: "#312e81", shirt: "#6366f1", skin: "#ffdbac", phase: 0.5 },
      { id: 9, name: "Ananya", row: 2, x: 745, y: 476, scale: 1.0, hair: "#713f12", shirt: "#14b8a6", skin: "#c68642", phase: 2.7 },
    ];

    const dustMotes = Array.from({ length: 34 }, (_, idx) => ({
      x: (idx * 97) % W,
      y: (idx * 53) % (H - 80),
      r: 1.1 + (idx % 3) * 0.65,
      speed: 0.14 + (idx % 4) * 0.08,
    }));

    function drawFrame(nowMs) {
      const t = nowMs * 0.001;
      const classroom = (state.artifacts && state.artifacts.classroom) || {};
      const steps = classroom.lesson_steps || [];
      const activeStep = steps[Math.min(state.lessonIndex, Math.max(0, steps.length - 1))] || {};

      ctx.setTransform(scaleX, 0, 0, scaleY, 0, 0);

      // 1. Rich Classroom Architecture: Ceiling, Back Wall, Side Walls & Hardwood Floor
      const wallGrad = ctx.createLinearGradient(0, 0, 0, 295);
      wallGrad.addColorStop(0, "#151d2e");
      wallGrad.addColorStop(0.65, "#232f46");
      wallGrad.addColorStop(1, "#2f3c55");
      ctx.fillStyle = wallGrad;
      ctx.fillRect(0, 0, W, 295);

      // Warm oak ceiling beams
      ctx.fillStyle = "#3f2618";
      ctx.fillRect(0, 0, W, 16);
      for (const bx of [150, 480, 810]) {
        ctx.fillStyle = "#4d2f1e";
        ctx.fillRect(bx - 16, 0, 32, 20);
      }

      // Left sunlit side wall perspective
      const leftWallGrad = ctx.createLinearGradient(0, 0, 130, 0);
      leftWallGrad.addColorStop(0, "#2f3d56");
      leftWallGrad.addColorStop(1, "#202b3e");
      ctx.fillStyle = leftWallGrad;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(130, 48);
      ctx.lineTo(130, 295);
      ctx.lineTo(0, 368);
      ctx.closePath();
      ctx.fill();

      // Right side wall perspective
      const rightWallGrad = ctx.createLinearGradient(W - 130, 0, W, 0);
      rightWallGrad.addColorStop(0, "#1c2638");
      rightWallGrad.addColorStop(1, "#28354b");
      ctx.fillStyle = rightWallGrad;
      ctx.beginPath();
      ctx.moveTo(W, 0);
      ctx.lineTo(W - 130, 48);
      ctx.lineTo(W - 130, 295);
      ctx.lineTo(W, 368);
      ctx.closePath();
      ctx.fill();

      // Baseboard trim
      ctx.fillStyle = "#4b2e1e";
      ctx.fillRect(130, 287, W - 260, 8);

      // Polished hardwood classroom floor with perspective planks + window sheen
      const floorGrad = ctx.createLinearGradient(0, 295, 0, H);
      floorGrad.addColorStop(0, "#68432b");
      floorGrad.addColorStop(0.5, "#503220");
      floorGrad.addColorStop(1, "#321d11");
      ctx.fillStyle = floorGrad;
      ctx.fillRect(0, 295, W, H - 295);

      ctx.strokeStyle = "rgba(18, 9, 4, 0.38)";
      ctx.lineWidth = 1.6;
      for (let i = -5; i <= 5; i += 1) {
        ctx.beginPath();
        ctx.moveTo(W / 2 + i * 70, 295);
        ctx.lineTo(W / 2 + i * 168, H);
        ctx.stroke();
      }
      // Subtle horizontal plank joints
      ctx.strokeStyle = "rgba(255, 224, 189, 0.06)";
      for (const py of [332, 378, 434, 496]) {
        ctx.beginPath();
        ctx.moveTo(0, py);
        ctx.lineTo(W, py);
        ctx.stroke();
      }

      // 2. Arched Classroom Windows with Sky, Clouds, Foliage & Sunbeams
      for (let wIdx = 0; wIdx < 2; wIdx += 1) {
        const wy = 62 + wIdx * 12;
        const wx = 16 + wIdx * 54;
        const skyGrad = ctx.createLinearGradient(wx, wy, wx, wy + 145);
        skyGrad.addColorStop(0, "#7dd3fc");
        skyGrad.addColorStop(0.7, "#bae6fd");
        skyGrad.addColorStop(1, "#fef08a");

        // Window frame
        ctx.fillStyle = "#475569";
        ctx.beginPath();
        ctx.moveTo(wx - 4, wy - 4);
        ctx.lineTo(wx + 42, wy + 14);
        ctx.lineTo(wx + 42, wy + 138);
        ctx.lineTo(wx - 4, wy + 151);
        ctx.closePath();
        ctx.fill();

        // Sky pane
        ctx.fillStyle = skyGrad;
        ctx.beginPath();
        ctx.moveTo(wx, wy);
        ctx.lineTo(wx + 37, wy + 16);
        ctx.lineTo(wx + 37, wy + 132);
        ctx.lineTo(wx, wy + 145);
        ctx.closePath();
        ctx.fill();

        // Window mullion crossbars
        ctx.strokeStyle = "#334155";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(wx, wy + 72);
        ctx.lineTo(wx + 37, wy + 76);
        ctx.stroke();

        // Volumetric golden-hour sunbeam across the benches & floor
        const beamGrad = ctx.createLinearGradient(wx, wy, wx + 470, wy + 360);
        beamGrad.addColorStop(0, "rgba(254, 240, 138, 0.22)");
        beamGrad.addColorStop(0.5, "rgba(186, 230, 253, 0.08)");
        beamGrad.addColorStop(1, "rgba(56, 189, 248, 0)");
        ctx.fillStyle = beamGrad;
        ctx.beginPath();
        ctx.moveTo(wx + 37, wy + 16);
        ctx.lineTo(wx + 510, H);
        ctx.lineTo(wx + 245, H);
        ctx.lineTo(wx, wy + 145);
        ctx.closePath();
        ctx.fill();
      }

      // Right wall: Glowing Digital Wall Clock + Wooden Bookshelf + Potted Plant
      ctx.fillStyle = "#0f172a";
      ctx.beginPath();
      ctx.roundRect(W - 96, 86, 62, 26, 8);
      ctx.fill();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.fillStyle = "#5eead4";
      ctx.font = "bold 11px 'Space Grotesk', monospace";
      const nowTime = new Date();
      const clockText = `${String(nowTime.getHours()).padStart(2, "0")}:${String(nowTime.getMinutes()).padStart(2, "0")}`;
      ctx.fillText(clockText, W - 82, 103);

      // Bookshelf on right wall
      ctx.fillStyle = "#5b371f";
      ctx.fillRect(W - 110, 165, 84, 124);
      ctx.fillStyle = "#3b2313";
      ctx.fillRect(W - 104, 173, 72, 34);
      ctx.fillRect(W - 104, 215, 72, 34);
      ctx.fillRect(W - 104, 257, 72, 26);
      const bookColors = ["#38bdf8", "#a855f7", "#10b981", "#f59e0b", "#ec4899"];
      bookColors.forEach((col, bi) => {
        ctx.fillStyle = col;
        ctx.fillRect(W - 100 + bi * 13, 180, 10, 27);
        ctx.fillRect(W - 98 + bi * 12, 223, 9, 26);
      });
      // Potted plant on top of bookshelf
      ctx.fillStyle = "#b45309";
      ctx.fillRect(W - 74, 146, 22, 19);
      ctx.fillStyle = "#10b981";
      ctx.beginPath();
      ctx.arc(W - 63, 138, 12, 0, Math.PI * 2);
      ctx.fill();

      // Ceiling pendant lights with radial ambient glow
      for (const lx of [320, 640]) {
        const lampGlow = ctx.createRadialGradient(lx, 36, 4, lx, 65, 95);
        lampGlow.addColorStop(0, "rgba(253, 230, 138, 0.36)");
        lampGlow.addColorStop(1, "rgba(253, 230, 138, 0)");
        ctx.fillStyle = lampGlow;
        ctx.beginPath();
        ctx.arc(lx, 65, 95, 0, Math.PI * 2);
        ctx.fill();

        ctx.strokeStyle = "#64748b";
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(lx, 0);
        ctx.lineTo(lx, 26);
        ctx.stroke();
        ctx.fillStyle = "#fde68a";
        ctx.beginPath();
        ctx.arc(lx, 30, 12, Math.PI, 0);
        ctx.fill();
      }

      // 3. Oak-Framed Smart Slate Chalkboard + Chalk Tray
      ctx.fillStyle = "rgba(0, 0, 0, 0.35)";
      ctx.fillRect(234, 48, 520, 210);
      ctx.fillStyle = "#7c4d2b";
      ctx.beginPath();
      ctx.roundRect(228, 42, 524, 210, 8);
      ctx.fill();
      const boardGrad = ctx.createLinearGradient(242, 54, 738, 238);
      boardGrad.addColorStop(0, "#133527");
      boardGrad.addColorStop(1, "#1b4534");
      ctx.fillStyle = boardGrad;
      ctx.fillRect(242, 54, 496, 184);
      ctx.strokeStyle = "rgba(94, 234, 212, 0.25)";
      ctx.lineWidth = 1.5;
      ctx.strokeRect(242, 54, 496, 184);

      // Chalk ledge with colored chalks & eraser
      ctx.fillStyle = "#5b371f";
      ctx.fillRect(242, 244, 496, 8);
      ctx.fillStyle = "#f8fafc";
      ctx.fillRect(280, 240, 20, 4);
      ctx.fillStyle = "#fde047";
      ctx.fillRect(306, 240, 16, 4);
      ctx.fillStyle = "#334155";
      ctx.fillRect(676, 238, 28, 7);

      // Chalkboard content
      ctx.fillStyle = "#e2e8f0";
      ctx.font = "bold 15px 'Space Grotesk', sans-serif";
      const boardTitle = (classroom.video_title || "YouTube Concept Lesson").slice(0, 46);
      ctx.fillText(boardTitle, 260, 82);

      ctx.strokeStyle = "rgba(226, 232, 240, 0.35)";
      ctx.beginPath();
      ctx.moveTo(260, 92);
      ctx.lineTo(715, 92);
      ctx.stroke();

      const feedback = classroom.feedback || null;
      const activeQ = classroom.active_question || null;
      const raisedIds =
        state.classroomState === "student_qa_loop" && activeQ
          ? [activeQ.student_id]
          : state.classroomState === "student_feedback" && feedback
            ? feedback.raised_hand_ids || []
            : [];

      if (state.classroomState === "user_teaching") {
        ctx.fillStyle = "#5eead4";
        ctx.font = "bold 16px 'Space Grotesk', sans-serif";
        ctx.fillText("Your Turn to Teach! (10 Students Listening)", 260, 122);
        ctx.fillStyle = "#f1f5f9";
        ctx.font = "13.5px Inter, sans-serif";
        const latestSeg = state.taughtSegments[state.taughtSegments.length - 1] || "Speak or type your explanation...";
        ctx.fillText(`• Explaining: ${latestSeg.slice(0, 52)}`, 264, 154);
        ctx.fillStyle = "#fde68a";
        ctx.fillText("Say 'I am done' when finished to start 10-student Q&A!", 264, 194);
      } else if (state.classroomState === "student_qa_loop" && activeQ) {
        ctx.fillStyle = "#fbbf24";
        ctx.font = "bold 16px 'Space Grotesk', sans-serif";
        ctx.fillText(
          `Student Agent ${activeQ.student_name} (${activeQ.student_role}) asks:`,
          260,
          122
        );
        ctx.fillStyle = "#f8fafc";
        ctx.font = "13.5px Inter, sans-serif";
        ctx.fillText(String(activeQ.question || "").slice(0, 58), 264, 154);
        ctx.fillText(String(activeQ.question || "").slice(58, 116), 264, 178);
        ctx.fillStyle = "#5eead4";
        ctx.fillText("Answer by voice/text, or say 'I got clarity' to stop!", 264, 212);
      } else if (state.classroomState === "class_completed") {
        ctx.fillStyle = "#34d399";
        ctx.font = "bold 17px 'Space Grotesk', sans-serif";
        ctx.fillText("Class Completed!", 260, 124);
        ctx.fillStyle = "#fde68a";
        ctx.font = "14px Inter, sans-serif";
        ctx.fillText("Click 'Show Feedback' to see what you missed!", 264, 158);
        ctx.fillStyle = "#cbd5e1";
        ctx.fillText("Or say 'show feedback' by voice.", 264, 188);
      } else if (state.classroomState === "missed_feedback_view") {
        const mf = classroom.missed_feedback || {};
        ctx.fillStyle = "#fda4af";
        ctx.font = "bold 16px 'Space Grotesk', sans-serif";
        ctx.fillText("Feedback: Topics You Missed", 260, 122);
        ctx.fillStyle = "#f8fafc";
        ctx.font = "13.5px Inter, sans-serif";
        const missedItems = (mf.missed_topics || []).slice(0, 3);
        if (missedItems.length) {
          missedItems.forEach((m, idx) => {
            ctx.fillText(`• Missed: ${String(m).slice(0, 50)}`, 264, 152 + idx * 24);
          });
        } else {
          ctx.fillStyle = "#34d399";
          ctx.fillText("• Amazing! Zero missed topics!", 264, 154);
        }
      } else if (state.classroomState === "clarity_summary") {
        const sum = classroom.clarity_summary || {};
        ctx.fillStyle = "#34d399";
        ctx.font = "bold 16px 'Space Grotesk', sans-serif";
        ctx.fillText("Clarity Confirmed! All 10 Students Posted Feedback", 260, 122);
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "13.5px Inter, sans-serif";
        ctx.fillText(
          `Understood: ${(sum.covered_topics || []).slice(0, 3).join(", ") || "Core concepts"}`,
          264,
          154
        );
        ctx.fillStyle = "#fda4af";
        ctx.fillText(
          `Missed: ${(sum.missed_topics || []).slice(0, 3).join(", ") || "None — complete clarity!"}`,
          264,
          184
        );
      } else if (state.classroomState === "student_feedback" && feedback) {
        ctx.fillStyle = "#fbbf24";
        ctx.font = "bold 16px 'Space Grotesk', sans-serif";
        ctx.fillText("10 Students Feedback: Doubts & Missed Topics", 260, 120);
        ctx.fillStyle = "#fda4af";
        ctx.font = "13.5px Inter, sans-serif";
        const missedList = (feedback.missed_topics || []).slice(0, 3).join(", ") || "None! All covered!";
        ctx.fillText(`Missed to tell: ${missedList.slice(0, 52)}`, 264, 152);
        ctx.fillStyle = "#93c5fd";
        const firstDoubt = feedback.student_doubts && feedback.student_doubts[0];
        if (firstDoubt) {
          ctx.fillText(
            `${firstDoubt.student_name}: ${firstDoubt.doubt.slice(0, 52)}`,
            264,
            184
          );
        }
      } else if (state.classroomState !== "in_class") {
        ctx.fillStyle = "#fde68a";
        ctx.font = "bold 17px 'Space Grotesk', sans-serif";
        ctx.fillText("Virtual Classroom Ready! (10 Students Seated)", 260, 126);
        ctx.fillStyle = "#cbd5e1";
        ctx.font = "14px Inter, sans-serif";
        const concepts = (classroom.concepts || []).slice(0, 4).join("  •  ");
        ctx.fillText(`Concepts: ${concepts.slice(0, 56)}`, 260, 156);
        ctx.fillStyle = "#5eead4";
        ctx.font = "bold 16px Inter, sans-serif";
        ctx.fillText("AI Teacher: \"Are you ready to take class?\"", 260, 198);
      } else {
        ctx.fillStyle = "#fde68a";
        ctx.font = "bold 15px 'Space Grotesk', sans-serif";
        ctx.fillText(
          `Lesson ${state.lessonIndex + 1}/${steps.length}: ${(activeStep.heading || "").slice(0, 44)}`,
          260,
          118
        );
        ctx.fillStyle = "#f1f5f9";
        ctx.font = "13.5px Inter, sans-serif";
        (activeStep.board_notes || []).slice(0, 3).forEach((line, idx) => {
          ctx.fillText(`• ${String(line).slice(0, 58)}`, 264, 150 + idx * 26);
        });
      }

      // 4. Floating Glossy AI Robot Professor Mascot & Lectern
      const bob = Math.sin(t * 2.6) * 4.5;
      const teacherX = 182;
      const teacherY = 172 + bob;

      // Violet voice aura when AI bot speaks
      if (state.isSpeaking) {
        const pulse = 36 + Math.sin(t * 8) * 6;
        ctx.strokeStyle = "rgba(192, 132, 252, 0.72)";
        ctx.lineWidth = 2.6;
        ctx.beginPath();
        ctx.arc(teacherX, teacherY - 12, pulse, 0, Math.PI * 2);
        ctx.stroke();
      }

      // Waving white robot arm (left)
      const waveAngle = Math.sin(t * 3.5) * 6;
      ctx.strokeStyle = "#f1f5f9";
      ctx.lineWidth = 8;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(teacherX - 20, teacherY + 20);
      ctx.lineTo(teacherX - 38, teacherY - 2 + waveAngle);
      ctx.stroke();

      // Resting white robot arm (right)
      ctx.beginPath();
      ctx.moveTo(teacherX + 20, teacherY + 20);
      ctx.lineTo(teacherX + 28, teacherY + 42);
      ctx.stroke();

      // Grey neck joint
      ctx.fillStyle = "#64748b";
      ctx.fillRect(teacherX - 7, teacherY + 6, 14, 10);

      // Glossy white teardrop body
      const bodyGrad = ctx.createRadialGradient(teacherX - 6, teacherY + 18, 4, teacherX, teacherY + 34, 30);
      bodyGrad.addColorStop(0, "#ffffff");
      bodyGrad.addColorStop(1, "#cbd5e1");
      ctx.fillStyle = bodyGrad;
      ctx.beginPath();
      ctx.moveTo(teacherX - 20, teacherY + 18);
      ctx.quadraticCurveTo(teacherX, teacherY + 12, teacherX + 20, teacherY + 18);
      ctx.quadraticCurveTo(teacherX + 16, teacherY + 56, teacherX, teacherY + 58);
      ctx.quadraticCurveTo(teacherX - 16, teacherY + 56, teacherX - 20, teacherY + 18);
      ctx.fill();

      // Concept IQ AI emblem on classroom bot body
      ctx.fillStyle = "#190c33";
      ctx.beginPath();
      ctx.roundRect(teacherX - 16, teacherY + 23, 32, 16, 5);
      ctx.fill();
      ctx.fillStyle = "#f5d0fe";
      ctx.font = "bold 5.5px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("CONCEPT", teacherX, teacherY + 30);
      ctx.fillStyle = "#38bdf8";
      ctx.fillText("IQ AI", teacherX, teacherY + 37);
      ctx.textAlign = "left";

      // Rounded white helmet head
      const headGrad = ctx.createRadialGradient(teacherX - 8, teacherY - 22, 5, teacherX, teacherY - 12, 34);
      headGrad.addColorStop(0, "#ffffff");
      headGrad.addColorStop(1, "#cbd5e1");
      ctx.fillStyle = headGrad;
      ctx.beginPath();
      ctx.roundRect(teacherX - 31, teacherY - 36, 62, 48, 22);
      ctx.fill();

      // Dark violet visor
      ctx.fillStyle = "#190c33";
      ctx.beginPath();
      ctx.roundRect(teacherX - 24, teacherY - 29, 48, 34, 16);
      ctx.fill();

      // Glowing violet eyes & animated smile
      ctx.fillStyle = "#f5d0fe";
      const teacherBlink = Math.sin(t * 1.2) > 0.96;
      if (teacherBlink) {
        ctx.fillRect(teacherX - 14, teacherY - 15, 7, 2);
        ctx.fillRect(teacherX + 7, teacherY - 15, 7, 2);
      } else {
        ctx.beginPath();
        ctx.arc(teacherX - 10, teacherY - 14, 4.2, 0, Math.PI * 2);
        ctx.arc(teacherX + 10, teacherY - 14, 4.2, 0, Math.PI * 2);
        ctx.fill();
      }
      const mouthOpen = state.isSpeaking ? 2.5 + Math.abs(Math.sin(t * 14)) * 3.8 : 2.8;
      ctx.beginPath();
      ctx.ellipse(teacherX, teacherY - 4, 5, mouthOpen, 0, 0, Math.PI);
      ctx.fill();

      // Wooden lectern
      ctx.fillStyle = "#6d4428";
      ctx.fillRect(teacherX - 28, 240, 56, 58);
      ctx.fillStyle = "#8a5a36";
      ctx.fillRect(teacherX - 34, 234, 68, 10);

      // 5. Three Rows of Wooden Benches with 10 Animated Students
      for (let row = 0; row < 3; row += 1) {
        const rowStudents = students.filter((s) => s.row === row);
        for (const st of rowStudents) {
          drawBenchedStudent(ctx, st, t, raisedIds.includes(st.id));
        }
      }

      // 6. Floating sunlit dust motes
      ctx.fillStyle = "rgba(255, 251, 235, 0.38)";
      for (const m of dustMotes) {
        const my = (m.y + t * 12 * m.speed) % (H - 80);
        const mx = m.x + Math.sin(t + m.y) * 8;
        ctx.beginPath();
        ctx.arc(mx, my, m.r, 0, Math.PI * 2);
        ctx.fill();
      }

      state.classroomAnimId = requestAnimationFrame(drawFrame);
    }

    function drawBenchedStudent(ctx, st, t, isRaisingHand) {
      const s = st.scale;
      const nod = Math.sin(t * 1.8 + st.phase) * 2.2 * s;
      const blink = Math.sin(t * 1.1 + st.phase * 2.1) > 0.97;
      const showHand = isRaisingHand || (state.classroomState === "in_class" && (st.id === 1 || st.id === 6));

      ctx.save();
      ctx.translate(st.x, st.y);

      // Floor drop shadow beneath bench
      ctx.fillStyle = "rgba(10, 6, 4, 0.36)";
      ctx.beginPath();
      ctx.ellipse(0, 38 * s, 60 * s, 9 * s, 0, 0, Math.PI * 2);
      ctx.fill();

      // Metal desk legs
      ctx.fillStyle = "#334155";
      ctx.fillRect(-50 * s, 10 * s, 5 * s, 28 * s);
      ctx.fillRect(45 * s, 10 * s, 5 * s, 28 * s);

      // Wooden bench backrest behind student
      ctx.fillStyle = "#4e2e19";
      ctx.beginPath();
      ctx.roundRect(-56 * s, -22 * s, 112 * s, 26 * s, 5 * s);
      ctx.fill();

      // Student torso with hoodie collar detail
      ctx.fillStyle = st.shirt;
      ctx.beginPath();
      ctx.roundRect(-22 * s, -28 * s + nod * 0.4, 44 * s, 40 * s, 10 * s);
      ctx.fill();
      ctx.fillStyle = "rgba(255, 255, 255, 0.18)";
      ctx.beginPath();
      ctx.ellipse(0, -24 * s + nod * 0.4, 12 * s, 4 * s, 0, 0, Math.PI * 2);
      ctx.fill();

      // Raised hand + glowing doubt indicator
      if (showHand) {
        const handLift = Math.sin(t * 4 + st.phase) * 3.5 * s;
        ctx.strokeStyle = st.shirt;
        ctx.lineWidth = 7 * s;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(18 * s, -16 * s);
        ctx.lineTo(26 * s, -56 * s + handLift);
        ctx.stroke();
        ctx.fillStyle = st.skin;
        ctx.beginPath();
        ctx.arc(26 * s, -59 * s + handLift, 4.5 * s, 0, Math.PI * 2);
        ctx.fill();

        if (isRaisingHand) {
          ctx.fillStyle = "#fbbf24";
          ctx.beginPath();
          ctx.arc(30 * s, -75 * s + handLift, 10 * s, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "#070a12";
          ctx.font = `bold ${Math.round(12 * s)}px Inter, sans-serif`;
          ctx.textAlign = "center";
          ctx.fillText("?", 30 * s, -71 * s + handLift);
          ctx.textAlign = "left";
        }
      }

      // Student head & varied hair
      ctx.fillStyle = st.skin;
      ctx.beginPath();
      ctx.arc(0, -44 * s + nod, 15 * s, 0, Math.PI * 2);
      ctx.fill();

      ctx.fillStyle = st.hair;
      ctx.beginPath();
      ctx.arc(0, -48 * s + nod, 15.8 * s, Math.PI, 0);
      ctx.fill();
      if (st.id % 3 === 1) {
        ctx.beginPath();
        ctx.arc(-13 * s, -48 * s + nod, 5 * s, 0, Math.PI * 2);
        ctx.fill();
      }

      // Eyes (facing teacher / chalkboard with natural blinks)
      ctx.fillStyle = "#0f172a";
      if (blink) {
        ctx.fillRect(-7 * s, -45 * s + nod, 4 * s, 1.4 * s);
        ctx.fillRect(3 * s, -45 * s + nod, 4 * s, 1.4 * s);
      } else {
        ctx.beginPath();
        ctx.arc(-5 * s, -45 * s + nod, 1.8 * s, 0, Math.PI * 2);
        ctx.arc(5 * s, -45 * s + nod, 1.8 * s, 0, Math.PI * 2);
        ctx.fill();
      }

      // 3D-shaded oak desk / bench table in front of student
      const deskGrad = ctx.createLinearGradient(0, -6 * s, 0, 12 * s);
      deskGrad.addColorStop(0, "#9a633a");
      deskGrad.addColorStop(1, "#6f4425");
      ctx.fillStyle = deskGrad;
      ctx.beginPath();
      ctx.roundRect(-60 * s, -4 * s, 120 * s, 14 * s, 4 * s);
      ctx.fill();
      ctx.fillStyle = "#4d2d18";
      ctx.fillRect(-52 * s, 10 * s, 104 * s, 26 * s);

      // Open notebook + pen on the wooden bench
      ctx.fillStyle = "#f8fafc";
      ctx.fillRect(-20 * s, -3 * s, 34 * s, 8 * s);
      ctx.strokeStyle = "#94a3b8";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(-3 * s, -3 * s);
      ctx.lineTo(-3 * s, 5 * s);
      ctx.stroke();
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = 1.6 * s;
      ctx.beginPath();
      ctx.moveTo(18 * s, -2 * s);
      ctx.lineTo(26 * s, 3 * s);
      ctx.stroke();

      // Student name badge on their bench
      ctx.fillStyle = isRaisingHand ? "#fbbf24" : "rgba(15, 23, 42, 0.84)";
      ctx.beginPath();
      ctx.roundRect(-31 * s, 14 * s, 62 * s, 16 * s, 5 * s);
      ctx.fill();
      ctx.fillStyle = isRaisingHand ? "#070a12" : "#e2e8f0";
      ctx.font = `bold ${Math.round(10 * s)}px Inter, sans-serif`;
      ctx.textAlign = "center";
      ctx.fillText(st.name, 0, 25 * s);
      ctx.textAlign = "left";

      ctx.restore();
    }

    state.classroomAnimId = requestAnimationFrame(drawFrame);
  }

  async function startCvFocusLoop() {
    if (state.cvActive) return;
    if (window.isSecureContext === false) {
      state.cvResult = {
        ...state.cvResult,
        focus_state: "HTTPS Required",
        guidance: "Camera access for remote users requires HTTPS (automatic on Render) or localhost.",
      };
      updateCvUiMetrics();
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      state.cvResult = {
        ...state.cvResult,
        focus_state: "No Camera API",
        guidance: "Camera access requires a modern browser over localhost/HTTPS.",
      };
      updateCvUiMetrics();
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: 320, height: 240, facingMode: "user" },
        audio: false,
      });
      state.cvStream = stream;
      state.cvActive = true;

      const video = document.getElementById("cvVideo");
      if (video) {
        video.srcObject = stream;
        await video.play();
      }
      const btn = document.getElementById("toggleCvCamBtn");
      if (btn) btn.textContent = "Pause Focus Cam";

      const renderLoop = () => {
        if (!state.cvActive) return;
        drawCvOverlay();
        state.cvRenderId = requestAnimationFrame(renderLoop);
      };
      state.cvRenderId = requestAnimationFrame(renderLoop);

      // Send frame to OpenCV backend every 750ms
      const captureCanvas = document.createElement("canvas");
      captureCanvas.width = 320;
      captureCanvas.height = 240;
      const capCtx = captureCanvas.getContext("2d");

      state.cvTimer = setInterval(async () => {
        const vid = document.getElementById("cvVideo");
        if (!state.cvActive || !vid || vid.readyState < 2 || state.cvInFlight) return;
        state.cvInFlight = true;
        try {
          capCtx.drawImage(vid, 0, 0, 320, 240);
          const dataUrl = captureCanvas.toDataURL("image/jpeg", 0.72);
          const resp = await fetch("/api/cv/focus", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ image: dataUrl }),
          });
          if (resp.ok) {
            state.cvResult = await resp.json();
            updateCvUiMetrics();
          }
        } catch (_) {
          // Ignore transient CV frame errors
        } finally {
          state.cvInFlight = false;
        }
      }, 750);
    } catch (_) {
      state.cvResult = {
        ...state.cvResult,
        focus_state: "Permission Denied",
        guidance: "Allow camera permission to enable live OpenCV face-focus tracking.",
      };
      updateCvUiMetrics();
    }
  }

  function stopCvFocusLoop() {
    state.cvActive = false;
    if (state.cvTimer) {
      clearInterval(state.cvTimer);
      state.cvTimer = null;
    }
    if (state.cvRenderId) {
      cancelAnimationFrame(state.cvRenderId);
      state.cvRenderId = null;
    }
    if (state.cvStream) {
      state.cvStream.getTracks().forEach((tr) => tr.stop());
      state.cvStream = null;
    }
    const btn = document.getElementById("toggleCvCamBtn");
    if (btn) btn.textContent = "Enable Focus Cam";
  }

  function updateCvUiMetrics() {
    const tag = document.getElementById("cvStatusTag");
    const score = document.getElementById("cvScoreText");
    const fill = document.getElementById("cvMeterFill");
    const eyes = document.getElementById("cvEyesText");
    const guidance = document.getElementById("cvGuidanceText");
    const r = state.cvResult || {};

    if (tag) {
      tag.textContent = r.focus_state || "Ready";
      tag.classList.remove("is-focused", "is-warn");
      if (r.focus_score >= 60) tag.classList.add("is-focused");
      else if (state.cvActive) tag.classList.add("is-warn");
    }
    if (score) score.textContent = `${r.focus_score || 0}%`;
    if (fill) fill.style.width = `${r.focus_score || 0}%`;
    if (eyes) eyes.textContent = `Eyes Locked: ${r.eyes_detected || 0}/2`;
    if (guidance) guidance.textContent = r.guidance || "";
  }

  function drawCvOverlay() {
    const canvas = document.getElementById("cvOverlayCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const W = canvas.width;
    const H = canvas.height;
    const video = document.getElementById("cvVideo");

    ctx.clearRect(0, 0, W, H);

    if (state.cvActive && video && video.readyState >= 2) {
      // Draw mirrored webcam feed
      ctx.save();
      ctx.translate(W, 0);
      ctx.scale(-1, 1);
      ctx.drawImage(video, 0, 0, W, H);
      ctx.restore();
    } else {
      // Standby OpenCV HUD backdrop
      const bg = ctx.createLinearGradient(0, 0, W, H);
      bg.addColorStop(0, "#090e1c");
      bg.addColorStop(1, "#180d33");
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, W, H);

      ctx.strokeStyle = "rgba(56, 189, 248, 0.28)";
      ctx.strokeRect(48, 36, W - 96, H - 72);
      ctx.fillStyle = "#94a3b8";
      ctx.font = "12px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("OpenCV Face Focus Standby", W / 2, H / 2 - 4);
      ctx.fillStyle = "#38bdf8";
      ctx.fillText("Click Enable Focus Cam below", W / 2, H / 2 + 16);
      ctx.textAlign = "left";
      return;
    }

    const r = state.cvResult || {};
    if (r.face_detected && r.bbox) {
      const sx = W / (r.img_w || W);
      const sy = H / (r.img_h || H);
      // Mirror X coordinates to match mirrored video
      const bw = r.bbox.w * sx;
      const bh = r.bbox.h * sy;
      const bx = W - (r.bbox.x * sx + bw);
      const by = r.bbox.y * sy;

      // Focus spotlight: gently dim periphery outside the detected face
      ctx.save();
      ctx.fillStyle = "rgba(5, 8, 18, 0.34)";
      ctx.beginPath();
      ctx.rect(0, 0, W, H);
      ctx.rect(bx, by, bw, bh);
      ctx.fill("evenodd");
      ctx.restore();

      // Crisp OpenCV corner-bracket bounding box
      const color = r.focus_score >= 60 ? "#34d399" : "#fbbf24";
      ctx.strokeStyle = color;
      ctx.lineWidth = 2.4;
      const c = 14;
      ctx.beginPath();
      ctx.moveTo(bx, by + c); ctx.lineTo(bx, by); ctx.lineTo(bx + c, by);
      ctx.moveTo(bx + bw - c, by); ctx.lineTo(bx + bw, by); ctx.lineTo(bx + bw, by + c);
      ctx.moveTo(bx, by + bh - c); ctx.lineTo(bx, by + bh); ctx.lineTo(bx + c, by + bh);
      ctx.moveTo(bx + bw - c, by + bh); ctx.lineTo(bx + bw, by + bh); ctx.lineTo(bx + bw, by + bh - c);
      ctx.stroke();

      ctx.fillStyle = color;
      ctx.font = "bold 11px 'Space Grotesk', sans-serif";
      ctx.fillText(`FOCUS LOCK ${r.focus_score}%`, bx, Math.max(14, by - 6));

      // Draw OpenCV eye-tracking reticles
      (r.eyes || []).forEach((eye) => {
        const ew = eye.w * sx;
        const eh = eye.h * sy;
        const ex = W - (eye.x * sx + ew);
        const ey = eye.y * sy;
        ctx.strokeStyle = "#38bdf8";
        ctx.lineWidth = 1.5;
        ctx.strokeRect(ex, ey, ew, eh);
      });
    }
  }

  function renderModeInputForm() {
    if (state.mode === "youtube") {
      return `
        <form id="modeForm" class="mode-input-form">
          <div class="mode-input-row">
            <input id="modeInput" class="input-field" type="text"
              placeholder="Paste YouTube URL or ask a question about the video..." required />
            <button type="submit" class="btn btn-primary">Analyze</button>
          </div>
        </form>`;
    }

    if (state.mode === "notes") {
      return `
        <form id="modeForm" class="mode-input-form">
          <textarea id="modeInput" class="textarea-field"
            placeholder="Dictate by voice or paste your study notes here..." required></textarea>
          <div class="mode-input-row">
            <button type="submit" class="btn btn-primary">Structure Notes</button>
          </div>
        </form>`;
    }

    if (state.mode === "pdf_drive") {
      return `
        <form id="modeForm" class="mode-input-form">
          <div class="mode-input-row">
            <input id="modeInput" class="input-field" type="text"
              placeholder="Paste a Google Drive link or ask a question..." />
            <button type="submit" class="btn btn-primary">Process Link</button>
          </div>
          <div class="upload-zone">
            <span>Or upload a PDF / TXT / MD document:</span>
            <input id="fileUploadInput" type="file" accept=".pdf,.txt,.md" />
          </div>
        </form>`;
    }

    return `
      <form id="modeForm" class="mode-input-form">
        <div class="mode-input-row">
          <input id="modeInput" class="input-field" type="text"
            placeholder="Speak or type your topic, article link, or question..." required />
          <button type="submit" class="btn btn-primary">Send</button>
        </div>
      </form>`;
  }

  function renderArtifactsPanel() {
    const a = state.artifacts || {};
    if (!a.title) {
      return `<div class="artifact-card">Provide a link, note, or voice question to generate concepts, summaries, and flashcards.</div>`;
    }

    const conceptsHtml = (a.key_concepts || [])
      .map((c) => `<span class="concept-chip">${escapeHtml(c)}</span>`)
      .join("");

    const summaryHtml = (a.summary_points || [])
      .map((s) => `<li>${escapeHtml(s)}</li>`)
      .join("");

    const ytHtml = a.source_meta && a.source_meta.thumbnail_url
      ? `<div class="artifact-card yt-preview">
           <img src="${escapeHtml(a.source_meta.thumbnail_url)}" alt="YouTube thumbnail" />
           <div>
             <strong>${escapeHtml(a.source_meta.title)}</strong><br />
             <span>${escapeHtml(a.source_meta.author || "")}</span>
           </div>
         </div>`
      : "";

    const driveHtml = a.drive_info
      ? `<div class="artifact-card">
           <strong>${escapeHtml(a.drive_info.kind)}</strong><br />
           <a href="${escapeHtml(a.drive_info.preview_url)}" target="_blank" rel="noopener noreferrer" style="color:#38bdf8;">Open Drive Preview</a>
         </div>`
      : "";

    const flashcardHtml = (a.flashcards || [])
      .slice(0, 2)
      .map(
        (fc) => `
          <div class="artifact-card">
            <strong>Q:</strong> ${escapeHtml(fc.front)}<br />
            <strong>A:</strong> ${escapeHtml(fc.back)}
          </div>`
      )
      .join("");

    return `
      ${ytHtml}
      ${driveHtml}
      <div class="concepts-row">${conceptsHtml}</div>
      <div class="artifact-card">
        <strong>Summary</strong>
        <ul>${summaryHtml}</ul>
      </div>
      ${flashcardHtml}
    `;
  }

  function bindWorkspaceEvents() {
    const switchBtn = document.getElementById("switchModeBtn");
    if (switchBtn) {
      switchBtn.addEventListener("click", resetToAskMode);
    }

    const listenBtn = document.getElementById("voiceListenBtn");
    if (listenBtn) {
      listenBtn.addEventListener("click", () => {
        state.micBlocked = false;
        startRecognition();
      });
    }

    const muteBotBtn = document.getElementById("muteBotBtn");
    if (muteBotBtn) {
      muteBotBtn.addEventListener("click", () => {
        state.botMuted = !state.botMuted;
        if (state.botMuted && "speechSynthesis" in window) {
          window.speechSynthesis.cancel();
          state.isSpeaking = false;
          startRecognition();
        }
        muteBotBtn.textContent = state.botMuted ? "Unmute Bot" : "Mute Bot";
      });
    }

    const startClassBtn = document.getElementById("startClassBtn");
    if (startClassBtn) {
      startClassBtn.addEventListener("click", () => handleUserUtterance("Yes, I am ready"));
    }

    const waitClassBtn = document.getElementById("waitClassBtn");
    if (waitClassBtn) {
      waitClassBtn.addEventListener("click", () => handleUserUtterance("Wait a moment"));
    }

    const prevLessonBtn = document.getElementById("prevLessonBtn");
    if (prevLessonBtn) {
      prevLessonBtn.addEventListener("click", () => handleUserUtterance("Previous"));
    }

    const nextLessonBtn = document.getElementById("nextLessonBtn");
    if (nextLessonBtn) {
      nextLessonBtn.addEventListener("click", () => handleUserUtterance("Next"));
    }

    const teachTopBtn = document.getElementById("teachStudentsTopBtn");
    if (teachTopBtn) {
      teachTopBtn.addEventListener("click", () => handleUserUtterance("I will teach the concept"));
    }

    const teachClassBtn = document.getElementById("teachClassBtn");
    if (teachClassBtn) {
      teachClassBtn.addEventListener("click", () => handleUserUtterance("I will teach the concept"));
    }

    const completeTeachingBtn = document.getElementById("completeTeachingBtn");
    if (completeTeachingBtn) {
      completeTeachingBtn.addEventListener("click", () => {
        const input = document.getElementById("modeInput");
        const pending = input ? input.value.trim() : "";
        if (input) input.value = "";
        handleUserUtterance(pending ? `${pending} I am done` : "__COMPLETE_TEACHING__");
      });
    }

    const gotClarityBtn = document.getElementById("gotClarityBtn");
    if (gotClarityBtn) {
      gotClarityBtn.addEventListener("click", () => handleUserUtterance("__GOT_CLARITY__"));
    }

    const completeClassBtn = document.getElementById("completeClassBtn");
    if (completeClassBtn) {
      completeClassBtn.addEventListener("click", () => handleUserUtterance("__COMPLETE_CLASS__"));
    }

    const showMissedFeedbackBtn = document.getElementById("showMissedFeedbackBtn");
    if (showMissedFeedbackBtn) {
      showMissedFeedbackBtn.addEventListener("click", () => handleUserUtterance("__SHOW_MISSED_FEEDBACK__"));
    }

    const missedRecapForm = document.getElementById("missedRecapForm");
    if (missedRecapForm) {
      missedRecapForm.addEventListener("submit", (e) => {
        e.preventDefault();
        const input = document.getElementById("missedRecapInput");
        const value = input ? input.value.trim() : "";
        if (value) {
          input.value = "";
          handleUserUtterance(value);
        }
      });
    }

    const toggleCvCamBtn = document.getElementById("toggleCvCamBtn");
    if (toggleCvCamBtn) {
      toggleCvCamBtn.addEventListener("click", () => {
        if (state.cvActive) {
          stopCvFocusLoop();
          drawCvOverlay();
        } else {
          startCvFocusLoop();
        }
      });
    }

    const form = document.getElementById("modeForm");
    if (form) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const input = document.getElementById("modeInput");
        const value = input ? input.value.trim() : "";
        if (value) {
          input.value = "";
          handleUserUtterance(value);
        }
      });
    }

    const fileInput = document.getElementById("fileUploadInput");
    if (fileInput) {
      fileInput.addEventListener("change", async () => {
        const file = fileInput.files && fileInput.files[0];
        if (!file) return;
        state.isProcessing = true;
        setOrbState("is-thinking", `Reading ${file.name}...`);
        state.history.push({ role: "user", content: `Uploaded file: ${file.name}` });
        const formData = new FormData();
        formData.append("file", file);
        try {
          const resp = await fetch("/api/agent/upload", { method: "POST", body: formData });
          const data = await resp.json();
          applyAgentResponse(data);
        } catch (_) {
          state.isProcessing = false;
        }
      });
    }
  }

  async function resetToAskMode() {
    stopRecognition();
    state.history = [];
    const resp = await fetch("/api/agent/reset", { method: "POST" });
    const data = await resp.json();
    applyAgentResponse(data);
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function unlockVoiceOnFirstGesture() {
    const activate = () => {
      if (state.stage === "ask_mode" && !state.isSpeaking) {
        state.micBlocked = false;
        gestureNotice.classList.add("is-hidden");
        speakText(window.CONCEPTIQ_CONFIG.askModePrompt);
      }
      document.removeEventListener("pointerdown", activate);
      document.removeEventListener("keydown", onSpace);
    };
    const onSpace = (e) => {
      if (e.code === "Space" && state.stage === "ask_mode") {
        e.preventDefault();
        activate();
      }
    };
    document.addEventListener("pointerdown", activate, { once: true });
    document.addEventListener("keydown", onSpace);
  }

  // Boot directly into buttonless voice mode selection
  window.addEventListener("DOMContentLoaded", () => {
    renderAskModeScreen(window.CONCEPTIQ_CONFIG.askModePrompt);
    unlockVoiceOnFirstGesture();
    speakText(window.CONCEPTIQ_CONFIG.askModePrompt);
  });
})();
