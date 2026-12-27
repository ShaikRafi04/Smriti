// Smriti Elder Page voice reminder loop (B7).
// Keeps audio strictly in memory and discards recorded blobs immediately after upload.

(() => {
  const POLL_INTERVAL_MS = 5000;
  const MAX_RECORD_SECONDS = 10;
  const POST_CONFIRM_DELAY_MS = 2500;
  const ANSWER_TIMEOUT_MS = 60000;
  const MAX_UNCLEAR_RETRIES = 2;
  const MIME_CANDIDATES = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
    "audio/ogg",
  ];
  const VALID_REPLY_STATUSES = new Set(["taken", "later", "not_taken", "unclear"]);
  // Minimal silent 1-sample WAV to unlock HTMLAudio playback inside a user gesture.
  const SILENT_WAV_DATA_URI =
    "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

  // Views
  const loadingView = document.getElementById("elder-loading");
  const loginView = document.getElementById("elder-login-view");
  const startView = document.getElementById("elder-start-view");
  const mainView = document.getElementById("elder-main-view");

  // Login elements
  const loginForm = document.getElementById("elder-login-form");
  const pinInput = document.getElementById("elder-pin-input");
  const loginBtn = document.getElementById("elder-login-btn");
  const loginError = document.getElementById("elder-login-error");

  // Elder controls
  const startBtn = document.getElementById("elder-start-btn");
  const stateBanner = document.getElementById("elder-state-banner");
  const stateText = document.getElementById("elder-state-text");
  const doseCard = document.getElementById("elder-dose-card");
  const medNameEl = document.getElementById("elder-med-name");
  const medNoteEl = document.getElementById("elder-med-note");
  const timerEl = document.getElementById("elder-timer");
  const speakBtn = document.getElementById("elder-speak-btn");
  const stopBtn = document.getElementById("elder-stop-btn");
  const retryBtn = document.getElementById("elder-retry-btn");

  if (!startBtn || !mainView || !loginForm) {
    return;
  }

  let uiLabels = {};
  let currentLanguage = "";
  let started = false;
  let pollTimer = null;
  let resumeTimer = null;
  let answerTimer = null;
  let unclearRetries = 0;
  let wakeLock = null;
  let pollInFlight = false;
  let loopBusy = false;

  let activeDose = null;
  let lastReplyStatus = "";
  let reminderBlob = null;
  let confirmationBlob = null;
  let retryAction = null;

  let currentAudio = null;
  let currentAudioUrl = null;
  let audioContext = null;

  let mediaRecorder = null;
  let mediaStream = null;
  let chunks = [];
  let isRecording = false;
  let autoStopTimer = null;
  let countdownInterval = null;
  let elapsedSeconds = 0;

  function label(key) {
    return uiLabels && typeof uiLabels[key] === "string" ? uiLabels[key] : "";
  }

  function applyLabels(data) {
    if (!data || typeof data !== "object") return;
    if (typeof data.language === "string" && data.language.trim()) {
      currentLanguage = data.language.trim();
      document.documentElement.lang = currentLanguage;
    }
    if (data.ui_labels && typeof data.ui_labels === "object") {
      uiLabels = data.ui_labels;
      startBtn.textContent = label("start") || "Start";
      speakBtn.textContent = label("speak") || "Speak";
      stopBtn.textContent = label("stop") || "Stop";
      retryBtn.textContent = label("retry") || "Retry";
    }
  }

  function hideAllButtons() {
    speakBtn.hidden = true;
    stopBtn.hidden = true;
    retryBtn.hidden = true;
  }

  function setState(stateKey) {
    stateBanner.className = `elder-state-card state-${stateKey}`;
    stateText.textContent = label(stateKey) || (stateKey === "error" ? "Error" : "");
  }

  function showDoseInfo(dose) {
    if (!dose) {
      doseCard.hidden = true;
      medNameEl.textContent = "";
      medNoteEl.textContent = "";
      medNoteEl.hidden = true;
      return;
    }
    medNameEl.textContent = dose.medicine_name || "";
    const note = typeof dose.medicine_note === "string" ? dose.medicine_note.trim() : "";
    if (note) {
      medNoteEl.textContent = note;
      medNoteEl.hidden = false;
    } else {
      medNoteEl.textContent = "";
      medNoteEl.hidden = true;
    }
    doseCard.hidden = false;
  }

  function clearAudio() {
    if (currentAudio) {
      currentAudio.pause();
      currentAudio = null;
    }
    if (currentAudioUrl) {
      URL.revokeObjectURL(currentAudioUrl);
      currentAudioUrl = null;
    }
  }

  function clearRecordingTimers() {
    if (autoStopTimer !== null) {
      clearTimeout(autoStopTimer);
      autoStopTimer = null;
    }
    if (countdownInterval !== null) {
      clearInterval(countdownInterval);
      countdownInterval = null;
    }
    timerEl.hidden = true;
  }

  function releaseStream() {
    if (mediaStream) {
      for (const track of mediaStream.getTracks()) {
        track.stop();
      }
      mediaStream = null;
    }
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function clearAnswerTimer() {
    if (answerTimer !== null) {
      clearTimeout(answerTimer);
      answerTimer = null;
    }
  }

  async function keepScreenOn() {
    if (!("wakeLock" in navigator)) return;
    try {
      wakeLock = await navigator.wakeLock.request("screen");
    } catch (_) {
      wakeLock = null;
    }
  }

  function clearResumeTimer() {
    if (resumeTimer !== null) {
      clearTimeout(resumeTimer);
      resumeTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    if (!started) return;
    pollTimer = setInterval(() => {
      if (started && !loopBusy) {
        pollNext();
      }
    }, POLL_INTERVAL_MS);
  }

  function resetCycle() {
    clearResumeTimer();
    clearAnswerTimer();
    unclearRetries = 0;
    clearAudio();
    clearRecordingTimers();
    releaseStream();
    isRecording = false;
    chunks = [];
    mediaRecorder = null;
    activeDose = null;
    lastReplyStatus = "";
    reminderBlob = null;
    confirmationBlob = null;
    retryAction = null;
    loopBusy = false;
  }

  function showLogin(errorMessage = "") {
    started = false;
    stopPolling();
    resetCycle();
    loadingView.hidden = true;
    startView.hidden = true;
    mainView.hidden = true;
    loginView.hidden = false;
    if (errorMessage) {
      loginError.textContent = errorMessage;
      loginError.hidden = false;
    } else {
      loginError.textContent = "";
      loginError.hidden = true;
    }
    pinInput.focus();
  }

  function showStartView() {
    started = false;
    stopPolling();
    resetCycle();
    loadingView.hidden = true;
    loginView.hidden = true;
    mainView.hidden = true;
    startView.hidden = false;
    startBtn.textContent = label("start") || "Start";
  }

  function enterWaiting({ resumePoll = true } = {}) {
    resetCycle();
    loadingView.hidden = true;
    loginView.hidden = true;
    startView.hidden = true;
    mainView.hidden = false;
    showDoseInfo(null);
    hideAllButtons();
    setState("waiting");
    if (resumePoll && started) {
      startPolling();
    }
  }

  function showErrorState(actionFn) {
    stopPolling();
    clearResumeTimer();
    clearRecordingTimers();
    releaseStream();
    clearAudio();
    isRecording = false;
    chunks = [];
    mediaRecorder = null;
    loopBusy = true;
    retryAction = actionFn;

    loadingView.hidden = true;
    loginView.hidden = true;
    startView.hidden = true;
    mainView.hidden = false;
    hideAllButtons();
    setState("error");
    retryBtn.textContent = label("retry") || "Retry";
    retryBtn.hidden = false;
  }

  function unlockAudio() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx) {
        if (!audioContext) {
          audioContext = new AudioCtx();
        }
        if (audioContext.state === "suspended") {
          audioContext.resume().catch(() => {});
        }
      }
    } catch (_) {
      // Ignore AudioContext errors; silent WAV unlock still runs below.
    }

    try {
      const primer = new Audio(SILENT_WAV_DATA_URI);
      const p = primer.play();
      if (p && typeof p.then === "function") {
        p.then(() => {
          primer.pause();
        }).catch(() => {});
      }
    } catch (_) {
      // Ignore primer errors.
    }
  }

  function pickSupportedMimeType() {
    if (
      typeof MediaRecorder === "undefined" ||
      typeof MediaRecorder.isTypeSupported !== "function"
    ) {
      return "";
    }
    for (const candidate of MIME_CANDIDATES) {
      if (MediaRecorder.isTypeSupported(candidate)) {
        return candidate;
      }
    }
    return "";
  }

  function baseMimeType(mimeType) {
    return (mimeType || "audio/webm").split(";")[0].trim() || "audio/webm";
  }

  function extensionForMime(mimeType) {
    const base = baseMimeType(mimeType);
    if (base.includes("mp4")) return "mp4";
    if (base.includes("ogg")) return "ogg";
    if (base.includes("wav")) return "wav";
    return "webm";
  }

  function playBlob(blob) {
    clearAudio();
    return new Promise((resolve, reject) => {
      currentAudioUrl = URL.createObjectURL(blob);
      currentAudio = new Audio(currentAudioUrl);

      const handleEnded = () => {
        clearAudio();
        resolve();
      };
      const handleError = () => {
        clearAudio();
        reject(new Error("Playback failed."));
      };

      currentAudio.addEventListener("ended", handleEnded, { once: true });
      currentAudio.addEventListener("error", handleError, { once: true });

      const playResult = currentAudio.play();
      if (playResult && typeof playResult.catch === "function") {
        playResult.catch(() => {
          clearAudio();
          reject(new Error("Playback blocked or failed."));
        });
      }
    });
  }

  function handleUnauthorized() {
    showLogin("Your session expired. Please enter the PIN again.");
  }

  async function fetchNext() {
    const resp = await fetch("/api/next?include_labels=1");
    if (resp.status === 401) {
      return { unauthorized: true };
    }
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`);
    }
    const data = await resp.json();
    applyLabels(data);
    return { unauthorized: false, dose: data.dose || null };
  }

  async function playReminderForDose(dose) {
    stopPolling();
    clearResumeTimer();
    loopBusy = true;
    activeDose = dose;
    confirmationBlob = null;
    lastReplyStatus = "";

    loadingView.hidden = true;
    loginView.hidden = true;
    startView.hidden = true;
    mainView.hidden = false;
    showDoseInfo(dose);
    hideAllButtons();
    setState("speaking");

    try {
      if (!reminderBlob) {
        const resp = await fetch(`/api/doses/${encodeURIComponent(dose.id)}/audio`);
        if (resp.status === 401) {
          handleUnauthorized();
          return;
        }
        if (resp.status === 409) {
          enterWaiting({ resumePoll: true });
          return;
        }
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status}`);
        }
        reminderBlob = await resp.blob();
      }

      await playBlob(reminderBlob);
      // Reminder finished playing; free blob and show giant Speak button.
      reminderBlob = null;
      showSpeakPrompt();
    } catch (_) {
      showErrorState(() => {
        if (activeDose) {
          playReminderForDose(activeDose);
        } else {
          enterWaiting({ resumePoll: true });
          pollNext();
        }
      });
    }
  }

  function showSpeakPrompt() {
    retryAction = null;
    loopBusy = true;
    hideAllButtons();
    setState("waiting");
    speakBtn.textContent = label("speak") || "Speak";
    speakBtn.hidden = false;
    clearAnswerTimer();
    // No answer: go back to waiting so the server can remind again.
    answerTimer = setTimeout(() => {
      enterWaiting({ resumePoll: true });
    }, ANSWER_TIMEOUT_MS);
  }

  function stopRecording() {
    clearRecordingTimers();
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
    }
    isRecording = false;
  }

  async function startRecording() {
    if (!activeDose || isRecording) return;
    clearAnswerTimer();
    clearAudio();
    retryAction = null;
    hideAllButtons();

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showErrorState(() => startRecording());
      return;
    }
    if (typeof MediaRecorder === "undefined") {
      showErrorState(() => startRecording());
      return;
    }

    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (_) {
      showErrorState(() => startRecording());
      return;
    }

    const chosenMime = pickSupportedMimeType();
    const options = chosenMime ? { mimeType: chosenMime } : undefined;
    chunks = [];

    try {
      mediaRecorder = options
        ? new MediaRecorder(mediaStream, options)
        : new MediaRecorder(mediaStream);
    } catch (_) {
      releaseStream();
      showErrorState(() => startRecording());
      return;
    }

    const activeMime = mediaRecorder.mimeType || chosenMime || "audio/webm";
    const doseForUpload = activeDose;

    mediaRecorder.addEventListener("dataavailable", (event) => {
      if (event.data && event.data.size > 0) {
        chunks.push(event.data);
      }
    });

    mediaRecorder.addEventListener("stop", () => {
      clearRecordingTimers();
      releaseStream();
      isRecording = false;

      const recordedChunks = chunks;
      chunks = [];
      mediaRecorder = null;

      if (!recordedChunks.length) {
        showErrorState(() => startRecording());
        return;
      }

      const blob = new Blob(recordedChunks, { type: baseMimeType(activeMime) });
      uploadReply(doseForUpload, blob, activeMime);
    });

    mediaRecorder.addEventListener("error", () => {
      clearRecordingTimers();
      releaseStream();
      isRecording = false;
      chunks = [];
      mediaRecorder = null;
      showErrorState(() => startRecording());
    });

    isRecording = true;
    setState("listening");
    stopBtn.textContent = label("stop") || "Stop";
    stopBtn.hidden = false;

    elapsedSeconds = 0;
    timerEl.textContent = `0 / ${MAX_RECORD_SECONDS} s`;
    timerEl.hidden = false;

    mediaRecorder.start();

    countdownInterval = setInterval(() => {
      elapsedSeconds += 1;
      if (elapsedSeconds <= MAX_RECORD_SECONDS) {
        timerEl.textContent = `${elapsedSeconds} / ${MAX_RECORD_SECONDS} s`;
      }
    }, 1000);

    autoStopTimer = setTimeout(() => {
      if (isRecording) {
        stopRecording();
      }
    }, MAX_RECORD_SECONDS * 1000);
  }

  async function uploadReply(dose, blob, mimeType) {
    hideAllButtons();
    setState("thinking");

    const ext = extensionForMime(mimeType);
    const formData = new FormData();
    formData.append("file", blob, `reply.${ext}`);

    try {
      const resp = await fetch(`/api/doses/${encodeURIComponent(dose.id)}/reply`, {
        method: "POST",
        body: formData,
      });

      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (resp.status === 409) {
        enterWaiting({ resumePoll: true });
        return;
      }
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }

      const data = await resp.json();
      const status =
        data && VALID_REPLY_STATUSES.has(data.status) ? data.status : "unclear";
      lastReplyStatus = status;
      confirmationBlob = null;
      await playConfirmation(dose, status);
    } catch (_) {
      // Do not keep recordings around on failure; ask to record again on retry.
      showErrorState(() => startRecording());
    }
  }

  async function playConfirmation(dose, status) {
    hideAllButtons();
    setState("speaking");

    try {
      if (!confirmationBlob) {
        const resp = await fetch(
          `/api/doses/${encodeURIComponent(dose.id)}/confirmation-audio?status=${encodeURIComponent(status)}`
        );
        if (resp.status === 401) {
          handleUnauthorized();
          return;
        }
        if (!resp.ok) {
          throw new Error(`HTTP ${resp.status}`);
        }
        confirmationBlob = await resp.blob();
      }

      await playBlob(confirmationBlob);
      confirmationBlob = null;

      if (status === "unclear" && unclearRetries < MAX_UNCLEAR_RETRIES) {
        unclearRetries += 1;
        showSpeakPrompt();
        return;
      }

      // Show done (or retry if unclear), then return to waiting and resume polling.
      setState(status === "unclear" ? "retry" : "done");
      clearResumeTimer();
      resumeTimer = setTimeout(() => {
        enterWaiting({ resumePoll: true });
      }, POST_CONFIRM_DELAY_MS);
    } catch (_) {
      showErrorState(() => {
        if (activeDose && lastReplyStatus) {
          playConfirmation(activeDose, lastReplyStatus);
        } else {
          enterWaiting({ resumePoll: true });
          pollNext();
        }
      });
    }
  }

  async function pollNext() {
    if (!started || loopBusy || pollInFlight) return;
    pollInFlight = true;
    try {
      const result = await fetchNext();
      if (result.unauthorized) {
        handleUnauthorized();
        return;
      }
      if (result.dose) {
        reminderBlob = null;
        await playReminderForDose(result.dose);
      } else {
        setState("waiting");
      }
    } catch (_) {
      showErrorState(() => {
        enterWaiting({ resumePoll: true });
        pollNext();
      });
    } finally {
      pollInFlight = false;
    }
  }

  async function bootstrap() {
    try {
      const result = await fetchNext();
      if (result.unauthorized) {
        showLogin();
        return;
      }
      showStartView();
      if (new URLSearchParams(window.location.search).get("auto") === "1") {
        startListening();
      }
    } catch (_) {
      showErrorState(() => bootstrap());
    }
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    loginError.hidden = true;
    const pin = pinInput.value.trim();
    if (!pin) {
      loginError.textContent = "Please enter your PIN.";
      loginError.hidden = false;
      return;
    }

    loginBtn.disabled = true;
    try {
      const resp = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (resp.status === 401) {
        loginError.textContent = "Wrong PIN. Please try again.";
        loginError.hidden = false;
        pinInput.select();
        return;
      }
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      pinInput.value = "";
      await bootstrap();
    } catch (_) {
      loginError.textContent = "Could not sign in. Please try again.";
      loginError.hidden = false;
    } finally {
      loginBtn.disabled = false;
    }
  });

  function startListening() {
    unlockAudio();
    keepScreenOn();
    started = true;
    enterWaiting({ resumePoll: true });
    pollNext();
  }

  startBtn.addEventListener("click", startListening);

  document.addEventListener("visibilitychange", () => {
    if (started && document.visibilityState === "visible") keepScreenOn();
  });

  speakBtn.addEventListener("click", () => {
    startRecording();
  });

  stopBtn.addEventListener("click", () => {
    stopRecording();
  });

  retryBtn.addEventListener("click", () => {
    const action = retryAction;
    retryAction = null;
    if (typeof action === "function") {
      action();
    } else if (started) {
      enterWaiting({ resumePoll: true });
      pollNext();
    } else {
      bootstrap();
    }
  });

  bootstrap();
})();
