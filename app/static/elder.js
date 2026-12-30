// Smriti Elder Page voice reminder loop (B7).
// Keeps audio strictly in memory and discards recorded blobs immediately after upload.

(() => {
  const POLL_INTERVAL_MS = 5000;
  const MAX_RECORD_SECONDS = 10;
  const POST_CONFIRM_DELAY_MS = 2500;
  const ANSWER_TIMEOUT_MS = 60000;
  const MAX_UNCLEAR_RETRIES = 2;
  const REQUEST_TIMEOUT_MS = 15000;
  const AUDIO_REQUEST_TIMEOUT_MS = 30000;
  const REPLY_REQUEST_TIMEOUT_MS = 90000;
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
  const startView = document.getElementById("elder-start-view");
  const mainView = document.getElementById("elder-main-view");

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

  if (!startBtn || !mainView) {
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
  let loopBusy = false;
  let redirecting = false;

  let activeDose = null;
  let lastReplyStatus = "";
  let reminderBlob = null;
  let confirmationBlob = null;
  let retryAction = null;

  let currentAudio = null;
  let currentAudioUrl = null;
  let audioContext = null;
  let activePlaybackCancel = null;

  let mediaRecorder = null;
  let mediaStream = null;
  let chunks = [];
  let isRecording = false;
  let startingRecording = false;
  let autoStopTimer = null;
  let countdownInterval = null;
  let elapsedSeconds = 0;

  // Every reset invalidates older async work (fetches, playback, recording).
  let operationToken = 0;
  let activePollToken = null;
  const activeControllers = new Set();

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

  function invalidateOperations() {
    operationToken += 1;
    for (const controller of activeControllers) {
      try {
        controller.abort();
      } catch (_) {
        // Ignore abort errors.
      }
    }
    activeControllers.clear();
    if (activePlaybackCancel) {
      const cancel = activePlaybackCancel;
      activePlaybackCancel = null;
      try {
        cancel();
      } catch (_) {
        // Ignore cancellation errors.
      }
    }
    return operationToken;
  }

  function isStale(token) {
    return token !== operationToken;
  }

  function staleError() {
    return new DOMException("Stale operation", "AbortError");
  }

  async function request(url, options = {}, token = operationToken, timeoutMs = REQUEST_TIMEOUT_MS) {
    if (isStale(token)) throw staleError();
    const controller = new AbortController();
    activeControllers.add(controller);
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const response = await fetch(url, { ...options, signal: controller.signal });
      if (isStale(token)) throw staleError();
      return response;
    } finally {
      clearTimeout(timeoutId);
      activeControllers.delete(controller);
    }
  }

  function clearAudio() {
    if (activePlaybackCancel) {
      const cancel = activePlaybackCancel;
      activePlaybackCancel = null;
      try {
        cancel();
      } catch (_) {
        // Ignore cancellation errors.
      }
    }
    if (currentAudio) {
      try {
        currentAudio.pause();
      } catch (_) {
        // Ignore pause errors.
      }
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

  function releaseStream(stream = mediaStream) {
    if (stream) {
      for (const track of stream.getTracks()) {
        try {
          track.stop();
        } catch (_) {
          // Ignore track errors.
        }
      }
    }
    if (stream === mediaStream) {
      mediaStream = null;
    }
  }

  function detachRecorder(recorder) {
    if (!recorder) return;
    recorder.ondataavailable = null;
    recorder.onstop = null;
    recorder.onerror = null;
  }

  function stopRecorderSafely() {
    if (!mediaRecorder) return;
    const recorder = mediaRecorder;
    mediaRecorder = null;
    detachRecorder(recorder);
    try {
      if (recorder.state !== "inactive") {
        recorder.stop();
      }
    } catch (_) {
      // Ignore stop errors.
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
    invalidateOperations();
    clearResumeTimer();
    clearAnswerTimer();
    unclearRetries = 0;
    clearAudio();
    clearRecordingTimers();
    stopRecorderSafely();
    releaseStream();
    isRecording = false;
    startingRecording = false;
    chunks = [];
    mediaRecorder = null;
    activeDose = null;
    lastReplyStatus = "";
    reminderBlob = null;
    confirmationBlob = null;
    retryAction = null;
    loopBusy = false;
  }

  function redirectToLogin() {
    if (redirecting) return;
    redirecting = true;
    started = false;
    stopPolling();
    resetCycle();
    const next = encodeURIComponent(window.location.pathname + window.location.search);
    window.location.replace(`/login?next=${next}`);
  }

  function showStartView() {
    started = false;
    stopPolling();
    resetCycle();
    loadingView.hidden = true;
    mainView.hidden = true;
    startView.hidden = false;
    startBtn.textContent = label("start") || "Start";
  }

  function enterWaiting({ resumePoll = true } = {}) {
    resetCycle();
    loadingView.hidden = true;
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
    invalidateOperations();
    stopPolling();
    clearResumeTimer();
    clearAnswerTimer();
    clearRecordingTimers();
    stopRecorderSafely();
    releaseStream();
    clearAudio();
    isRecording = false;
    startingRecording = false;
    chunks = [];
    mediaRecorder = null;
    loopBusy = true;
    retryAction = actionFn;

    loadingView.hidden = true;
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

  function playBlob(blob, token = operationToken) {
    clearAudio();
    return new Promise((resolve, reject) => {
      if (isStale(token)) {
        reject(staleError());
        return;
      }

      let url = null;
      let audio = null;
      let settled = false;

      function cleanup() {
        if (audio) {
          try {
            audio.pause();
          } catch (_) {
            // Ignore pause errors.
          }
          if (currentAudio === audio) currentAudio = null;
        }
        if (url) {
          URL.revokeObjectURL(url);
          if (currentAudioUrl === url) currentAudioUrl = null;
        }
        if (activePlaybackCancel === cancelPlayback) {
          activePlaybackCancel = null;
        }
      }

      function settle(error) {
        if (settled) return;
        settled = true;
        cleanup();
        if (error) reject(error);
        else resolve();
      }

      function cancelPlayback() {
        if (settled) return;
        settled = true;
        cleanup();
        reject(new DOMException("Playback cancelled", "AbortError"));
      }

      try {
        url = URL.createObjectURL(blob);
        audio = new Audio(url);
        currentAudioUrl = url;
        currentAudio = audio;
        activePlaybackCancel = cancelPlayback;
        audio.addEventListener("ended", () => settle(null), { once: true });
        audio.addEventListener("error", () => settle(new Error("Playback failed.")), {
          once: true,
        });
        const playResult = audio.play();
        if (playResult && typeof playResult.catch === "function") {
          playResult.catch(() => settle(new Error("Playback blocked or failed.")));
        }
      } catch (err) {
        settle(err);
      }
    });
  }

  function handleUnauthorized() {
    redirectToLogin();
  }

  async function fetchNext(token) {
    const resp = await request("/api/next?include_labels=1", {}, token, REQUEST_TIMEOUT_MS);
    if (resp.status === 401) {
      return { unauthorized: true };
    }
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`);
    }
    const data = await resp.json();
    if (isStale(token)) throw staleError();
    applyLabels(data);
    return { unauthorized: false, dose: data.dose || null };
  }

  async function playReminderForDose(dose, token = operationToken) {
    if (!dose || isStale(token)) return;
    stopPolling();
    clearResumeTimer();
    loopBusy = true;
    activeDose = dose;
    confirmationBlob = null;
    lastReplyStatus = "";

    loadingView.hidden = true;
    startView.hidden = true;
    mainView.hidden = false;
    showDoseInfo(dose);
    hideAllButtons();
    setState("speaking");

    try {
      if (!reminderBlob) {
        const resp = await request(
          `/api/doses/${encodeURIComponent(dose.id)}/audio`,
          {},
          token,
          AUDIO_REQUEST_TIMEOUT_MS
        );
        if (isStale(token)) return;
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
        if (isStale(token)) return;
      }

      await playBlob(reminderBlob, token);
      if (isStale(token)) return;
      // Reminder finished playing; free blob and show giant Speak button.
      reminderBlob = null;
      showSpeakPrompt(token);
    } catch (_) {
      if (isStale(token)) return;
      reminderBlob = null;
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

  function showSpeakPrompt(token = operationToken) {
    if (isStale(token)) return;
    retryAction = null;
    loopBusy = true;
    hideAllButtons();
    setState("answer");
    speakBtn.textContent = label("speak") || "Speak";
    speakBtn.hidden = false;
    clearAnswerTimer();
    // No answer: go back to waiting so the server can remind again.
    answerTimer = setTimeout(() => {
      if (isStale(token)) return;
      enterWaiting({ resumePoll: true });
    }, ANSWER_TIMEOUT_MS);
  }

  function stopRecording() {
    clearRecordingTimers();
    const recorder = mediaRecorder;
    if (recorder && recorder.state === "recording") {
      try {
        recorder.stop();
      } catch (_) {
        // The stop handler clears state if it fires.
      }
    }
    isRecording = false;
  }

  async function startRecording() {
    if (!activeDose || isRecording || startingRecording) return;
    const token = operationToken;
    const doseForUpload = activeDose;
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

    startingRecording = true;
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (_) {
      if (isStale(token)) return;
      startingRecording = false;
      showErrorState(() => startRecording());
      return;
    }

    if (isStale(token) || !activeDose || activeDose !== doseForUpload) {
      releaseStream(stream);
      return;
    }

    mediaStream = stream;
    startingRecording = false;

    const chosenMime = pickSupportedMimeType();
    const options = chosenMime ? { mimeType: chosenMime } : undefined;
    chunks = [];

    let recorder;
    try {
      recorder = options
        ? new MediaRecorder(mediaStream, options)
        : new MediaRecorder(mediaStream);
    } catch (_) {
      releaseStream();
      showErrorState(() => startRecording());
      return;
    }

    mediaRecorder = recorder;
    const activeMime = recorder.mimeType || chosenMime || "audio/webm";
    const recorderToken = token;

    recorder.ondataavailable = (event) => {
      if (recorder !== mediaRecorder || isStale(recorderToken)) return;
      if (event.data && event.data.size > 0) {
        chunks.push(event.data);
      }
    };

    recorder.onstop = () => {
      if (recorder !== mediaRecorder || isStale(recorderToken)) return;
      clearRecordingTimers();
      releaseStream();
      isRecording = false;

      const recordedChunks = chunks;
      chunks = [];
      detachRecorder(recorder);
      mediaRecorder = null;

      if (!recordedChunks.length) {
        showErrorState(() => startRecording());
        return;
      }

      const blob = new Blob(recordedChunks, { type: baseMimeType(activeMime) });
      uploadReply(doseForUpload, blob, activeMime, recorderToken);
    };

    recorder.onerror = () => {
      if (recorder !== mediaRecorder || isStale(recorderToken)) return;
      clearRecordingTimers();
      releaseStream();
      isRecording = false;
      chunks = [];
      detachRecorder(recorder);
      mediaRecorder = null;
      showErrorState(() => startRecording());
    };

    isRecording = true;
    setState("listening");
    stopBtn.textContent = label("stop") || "Stop";
    stopBtn.hidden = false;

    elapsedSeconds = 0;
    timerEl.textContent = `0 / ${MAX_RECORD_SECONDS} s`;
    timerEl.hidden = false;

    recorder.start();

    countdownInterval = setInterval(() => {
      if (isStale(recorderToken)) return;
      elapsedSeconds += 1;
      if (elapsedSeconds <= MAX_RECORD_SECONDS) {
        timerEl.textContent = `${elapsedSeconds} / ${MAX_RECORD_SECONDS} s`;
      }
    }, 1000);

    autoStopTimer = setTimeout(() => {
      if (isStale(recorderToken)) return;
      if (isRecording) {
        stopRecording();
      }
    }, MAX_RECORD_SECONDS * 1000);
  }

  async function uploadReply(dose, blob, mimeType, token = operationToken) {
    if (isStale(token)) return;
    hideAllButtons();
    setState("thinking");

    const ext = extensionForMime(mimeType);
    const formData = new FormData();
    formData.append("file", blob, `reply.${ext}`);

    try {
      const resp = await request(
        `/api/doses/${encodeURIComponent(dose.id)}/reply`,
        {
          method: "POST",
          body: formData,
        },
        token,
        REPLY_REQUEST_TIMEOUT_MS
      );

      if (isStale(token)) return;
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
      if (isStale(token)) return;
      const status =
        data && VALID_REPLY_STATUSES.has(data.status) ? data.status : "unclear";
      lastReplyStatus = status;
      confirmationBlob = null;
      await playConfirmation(dose, status, token);
    } catch (_) {
      if (isStale(token)) return;
      // Do not keep recordings around on failure; ask to record again on retry.
      showErrorState(() => startRecording());
    }
  }

  async function playConfirmation(dose, status, token = operationToken) {
    if (isStale(token)) return;
    hideAllButtons();
    setState("speaking");

    try {
      if (!confirmationBlob) {
        const resp = await request(
          `/api/doses/${encodeURIComponent(dose.id)}/confirmation-audio?status=${encodeURIComponent(status)}`,
          {},
          token,
          AUDIO_REQUEST_TIMEOUT_MS
        );
        if (isStale(token)) return;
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
        confirmationBlob = await resp.blob();
        if (isStale(token)) return;
      }

      await playBlob(confirmationBlob, token);
      if (isStale(token)) return;
      confirmationBlob = null;

      if (status === "unclear" && unclearRetries < MAX_UNCLEAR_RETRIES) {
        unclearRetries += 1;
        showSpeakPrompt(token);
        return;
      }

      // Show done (or retry if unclear), then return to waiting and resume polling.
      setState(status === "unclear" ? "retry" : "done");
      clearResumeTimer();
      resumeTimer = setTimeout(() => {
        if (isStale(token)) return;
        enterWaiting({ resumePoll: true });
      }, POST_CONFIRM_DELAY_MS);
    } catch (_) {
      if (isStale(token)) return;
      confirmationBlob = null;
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
    if (!started || loopBusy) return;
    const token = operationToken;
    if (activePollToken === token) return;
    activePollToken = token;
    try {
      const result = await fetchNext(token);
      if (isStale(token)) return;
      if (result.unauthorized) {
        handleUnauthorized();
        return;
      }
      if (result.dose) {
        reminderBlob = null;
        await playReminderForDose(result.dose, token);
      } else {
        setState("waiting");
      }
    } catch (_) {
      if (isStale(token)) return;
      showErrorState(() => {
        enterWaiting({ resumePoll: true });
        pollNext();
      });
    } finally {
      if (activePollToken === token) activePollToken = null;
    }
  }

  async function bootstrap() {
    const token = operationToken;
    try {
      const result = await fetchNext(token);
      if (isStale(token)) return;
      if (result.unauthorized) {
        redirectToLogin();
        return;
      }
      showStartView();
      if (new URLSearchParams(window.location.search).get("auto") === "1") {
        startListening();
      }
    } catch (_) {
      if (isStale(token)) return;
      showErrorState(() => bootstrap());
    }
  }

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
