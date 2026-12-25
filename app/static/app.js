// Smriti voice-loop test client (B3).
// Never stores audio locally; discards recorded blobs right after upload.

(() => {
  const MAX_RECORD_SECONDS = 10;
  const MIME_CANDIDATES = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
    "audio/ogg",
  ];

  const langSelect = document.getElementById("lang-select");
  const playBtn = document.getElementById("play-btn");
  const recordBtn = document.getElementById("record-btn");
  const statusEl = document.getElementById("status");
  const timerEl = document.getElementById("timer");
  const errorBox = document.getElementById("error-box");
  const resultCard = document.getElementById("result-card");
  const transcriptEl = document.getElementById("transcript-text");
  const labelBadge = document.getElementById("label-badge");

  if (!langSelect || !playBtn || !recordBtn) {
    return;
  }

  let currentAudio = null;
  let currentAudioUrl = null;
  let mediaRecorder = null;
  let mediaStream = null;
  let chunks = [];
  let isRecording = false;
  let autoStopTimer = null;
  let countdownInterval = null;
  let elapsedSeconds = 0;

  function setStatus(text) {
    statusEl.textContent = text;
  }

  function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
  }

  function clearError() {
    errorBox.textContent = "";
    errorBox.hidden = true;
  }

  function showResult(transcript, label) {
    const safeLabel = ["taken", "later", "not_taken", "unclear"].includes(label)
      ? label
      : "unclear";
    transcriptEl.textContent = transcript && transcript.trim() ? transcript : "(silence)";
    labelBadge.textContent = safeLabel;
    labelBadge.className = `label-badge label-${safeLabel}`;
    resultCard.hidden = false;
  }

  function pickSupportedMimeType() {
    if (typeof MediaRecorder === "undefined" || typeof MediaRecorder.isTypeSupported !== "function") {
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

  function cleanupAudio() {
    if (currentAudio) {
      currentAudio.pause();
      currentAudio = null;
    }
    if (currentAudioUrl) {
      URL.revokeObjectURL(currentAudioUrl);
      currentAudioUrl = null;
    }
  }

  function clearTimers() {
    if (autoStopTimer) {
      clearTimeout(autoStopTimer);
      autoStopTimer = null;
    }
    if (countdownInterval) {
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

  function setBusy(busy) {
    playBtn.disabled = busy;
    langSelect.disabled = busy;
    if (!isRecording) {
      recordBtn.disabled = busy;
    }
  }

  async function playReminder() {
    clearError();
    cleanupAudio();
    const lang = langSelect.value;
    setBusy(true);
    setStatus("Loading reminder audio...");

    try {
      const resp = await fetch(`/api/test/speak?lang=${encodeURIComponent(lang)}`);
      if (!resp.ok) {
        let detail = `Server returned HTTP ${resp.status}.`;
        try {
          const errBody = await resp.json();
          if (errBody && errBody.detail) detail = errBody.detail;
        } catch (_) {
          // Ignore non-JSON error body.
        }
        throw new Error(detail);
      }

      const audioBlob = await resp.blob();
      currentAudioUrl = URL.createObjectURL(audioBlob);
      currentAudio = new Audio(currentAudioUrl);

      setStatus("Speaking reminder...");
      currentAudio.addEventListener("ended", () => {
        setStatus("Reminder finished. Tap Record to answer.");
        setBusy(false);
      });
      currentAudio.addEventListener("error", () => {
        showError("Could not play the reminder audio in this browser.");
        setStatus("Playback error.");
        setBusy(false);
      });

      await currentAudio.play();
    } catch (err) {
      cleanupAudio();
      showError(err && err.message ? err.message : "Could not load reminder audio.");
      setStatus("Error playing reminder.");
      setBusy(false);
    }
  }

  async function uploadRecording(blob, mimeType, lang) {
    const ext = extensionForMime(mimeType);
    const filename = `reply.${ext}`;
    const formData = new FormData();
    formData.append("file", blob, filename);
    formData.append("lang", lang);

    setStatus("Understanding your answer...");
    recordBtn.disabled = true;

    try {
      const resp = await fetch("/api/test/listen", {
        method: "POST",
        body: formData,
      });

      if (!resp.ok) {
        let detail = `Upload failed (HTTP ${resp.status}).`;
        try {
          const errBody = await resp.json();
          if (errBody && errBody.detail) detail = errBody.detail;
        } catch (_) {
          // Ignore non-JSON error body.
        }
        throw new Error(detail);
      }

      const data = await resp.json();
      showResult(data.transcript, data.label);
      setStatus("Done. You can play again or record another answer.");
    } catch (err) {
      showError(err && err.message ? err.message : "Upload failed. Please try again.");
      setStatus("Upload error. Tap Record to retry.");
    } finally {
      playBtn.disabled = false;
      langSelect.disabled = false;
      recordBtn.disabled = false;
      recordBtn.textContent = "Record";
      recordBtn.classList.remove("is-recording");
    }
  }

  function stopRecording() {
    clearTimers();
    if (mediaRecorder && mediaRecorder.state === "recording") {
      setStatus("Finishing recording...");
      mediaRecorder.stop();
    }
    isRecording = false;
  }

  async function startRecording() {
    clearError();
    cleanupAudio();
    resultCard.hidden = true;

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showError("This browser does not support microphone recording.");
      setStatus("Microphone unavailable.");
      return;
    }
    if (typeof MediaRecorder === "undefined") {
      showError("MediaRecorder is not supported in this browser.");
      setStatus("Recording unavailable.");
      return;
    }

    const lang = langSelect.value;

    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (err && (err.name === "NotAllowedError" || err.name === "PermissionDeniedError")) {
        showError("Microphone permission was denied. Please allow microphone access and try again.");
      } else if (err && err.name === "NotFoundError") {
        showError("No microphone was found on this device.");
      } else {
        showError("Could not start the microphone. Please check your device settings.");
      }
      setStatus("Microphone error.");
      return;
    }

    const chosenMime = pickSupportedMimeType();
    const options = chosenMime ? { mimeType: chosenMime } : undefined;
    chunks = [];

    try {
      mediaRecorder = options ? new MediaRecorder(mediaStream, options) : new MediaRecorder(mediaStream);
    } catch (err) {
      releaseStream();
      showError("Could not initialize the audio recorder in this browser.");
      setStatus("Recorder error.");
      return;
    }

    const activeMime = mediaRecorder.mimeType || chosenMime || "audio/webm";

    mediaRecorder.addEventListener("dataavailable", (event) => {
      if (event.data && event.data.size > 0) {
        chunks.push(event.data);
      }
    });

    mediaRecorder.addEventListener("stop", () => {
      clearTimers();
      releaseStream();
      isRecording = false;

      const recordedChunks = chunks;
      chunks = [];
      mediaRecorder = null;

      if (!recordedChunks.length) {
        showError("No audio was recorded. Please speak and try again.");
        setStatus("Nothing recorded.");
        playBtn.disabled = false;
        langSelect.disabled = false;
        recordBtn.disabled = false;
        recordBtn.textContent = "Record";
        recordBtn.classList.remove("is-recording");
        return;
      }

      const blob = new Blob(recordedChunks, { type: baseMimeType(activeMime) });
      uploadRecording(blob, activeMime, lang);
    });

    mediaRecorder.addEventListener("error", () => {
      clearTimers();
      releaseStream();
      isRecording = false;
      chunks = [];
      mediaRecorder = null;
      showError("A recording error occurred. Please try again.");
      setStatus("Recording error.");
      playBtn.disabled = false;
      langSelect.disabled = false;
      recordBtn.disabled = false;
      recordBtn.textContent = "Record";
      recordBtn.classList.remove("is-recording");
    });

    isRecording = true;
    playBtn.disabled = true;
    langSelect.disabled = true;
    recordBtn.disabled = false;
    recordBtn.textContent = "Stop";
    recordBtn.classList.add("is-recording");

    elapsedSeconds = 0;
    timerEl.textContent = `0 / ${MAX_RECORD_SECONDS} s`;
    timerEl.hidden = false;
    setStatus("Listening... speak now (auto-stops at 10 s).");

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

  playBtn.addEventListener("click", () => {
    if (!isRecording) {
      playReminder();
    }
  });

  recordBtn.addEventListener("click", () => {
    if (isRecording) {
      stopRecording();
    } else {
      startRecording();
    }
  });
})();
