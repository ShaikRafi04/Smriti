// Smriti Family Dashboard client (B6).
// Keeps all dynamic rendering XSS-safe using textContent and DOM builders.

(() => {
  const REFRESH_INTERVAL_MS = 10000;
  const ALERT_STATUSES = new Set(["not_taken", "missed", "unclear"]);
  const ALL_STATUSES = new Set([
    "pending",
    "reminding",
    "taken",
    "later",
    "not_taken",
    "unclear",
    "missed",
  ]);
  const STATUS_TEXT_LABELS = {
    pending: "Pending",
    reminding: "Reminding now",
    taken: "Taken",
    later: "Later",
    not_taken: "Not taken",
    unclear: "Needs check (unclear)",
    missed: "Missed",
  };

  // Views
  const authLoading = document.getElementById("auth-loading");
  const loginView = document.getElementById("login-view");
  const dashboardView = document.getElementById("dashboard-view");
  const refreshIndicator = document.getElementById("refresh-indicator");

  // Login
  const loginForm = document.getElementById("login-form");
  const pinInput = document.getElementById("pin-input");
  const loginBtn = document.getElementById("login-btn");
  const loginError = document.getElementById("login-error");

  // Settings
  const settingsForm = document.getElementById("settings-form");
  const settingsLanguage = document.getElementById("settings-language");
  const settingsPhone = document.getElementById("settings-phone");
  const settingsSaveBtn = document.getElementById("settings-save-btn");
  const settingsFeedback = document.getElementById("settings-feedback");

  // Medicines
  const medForm = document.getElementById("medicine-form");
  const medName = document.getElementById("med-name");
  const medTime = document.getElementById("med-time");
  const medNote = document.getElementById("med-note");
  const medAddBtn = document.getElementById("med-add-btn");
  const medFeedback = document.getElementById("med-feedback");
  const medsError = document.getElementById("meds-error");
  const medsLoading = document.getElementById("meds-loading");
  const medsEmpty = document.getElementById("meds-empty");
  const medsList = document.getElementById("meds-list");

  // Today's doses
  const refreshBtn = document.getElementById("refresh-btn");
  const todayUpdated = document.getElementById("today-updated");
  const todayError = document.getElementById("today-error");
  const todayLoading = document.getElementById("today-loading");
  const todayEmpty = document.getElementById("today-empty");
  const todayList = document.getElementById("today-list");

  if (!loginView || !dashboardView) {
    return;
  }

  let isLoggedIn = false;
  let refreshTimer = null;
  let todayRequestInFlight = false;
  let currentElderPhone = "";
  let lastDoses = [];

  function setFeedback(el, message, kind = "info") {
    if (!message) {
      el.textContent = "";
      el.hidden = true;
      el.className = "inline-feedback";
      return;
    }
    el.textContent = message;
    el.className = `inline-feedback is-${kind}`;
    el.hidden = false;
  }

  function sanitizeTelHref(rawPhone) {
    const cleaned = (rawPhone || "").trim().replace(/[^0-9+*#]/g, "");
    if (!/[0-9]/.test(cleaned)) {
      return "";
    }
    // Keep '+' only if it is the leading character.
    const normalized = cleaned.startsWith("+")
      ? "+" + cleaned.slice(1).replace(/\+/g, "")
      : cleaned.replace(/\+/g, "");
    return normalized ? `tel:${normalized}` : "";
  }

  function formatDueTime(isoString) {
    if (!isoString) return "--:--";
    const parsed = new Date(isoString);
    if (Number.isNaN(parsed.getTime())) {
      return String(isoString);
    }
    try {
      return new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        hour: "2-digit",
        minute: "2-digit",
        hour12: true,
      }).format(parsed);
    } catch (_) {
      return parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
  }

  function formatNowLabel() {
    try {
      return new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: true,
      }).format(new Date());
    } catch (_) {
      return new Date().toLocaleTimeString();
    }
  }

  async function readErrorDetail(resp) {
    try {
      const data = await resp.json();
      if (data && typeof data.detail === "string" && data.detail.trim()) {
        return data.detail;
      }
    } catch (_) {
      // Ignore non-JSON body.
    }
    return `Request failed (HTTP ${resp.status}).`;
  }

  function stopAutoRefresh() {
    if (refreshTimer !== null) {
      clearInterval(refreshTimer);
      refreshTimer = null;
    }
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    refreshTimer = setInterval(() => {
      if (isLoggedIn) {
        loadToday({ background: true });
      }
    }, REFRESH_INTERVAL_MS);
  }

  function showLogin(errorMessage = "") {
    isLoggedIn = false;
    stopAutoRefresh();
    authLoading.hidden = true;
    dashboardView.hidden = true;
    refreshIndicator.hidden = true;
    loginView.hidden = false;
    setFeedback(loginError, errorMessage, "error");
    pinInput.focus();
  }

  function showDashboard() {
    isLoggedIn = true;
    authLoading.hidden = true;
    loginView.hidden = true;
    dashboardView.hidden = false;
    refreshIndicator.hidden = false;
    setFeedback(loginError, "");
    startAutoRefresh();
  }

  function handleUnauthorized() {
    showLogin("Your session has expired. Please enter the PIN again.");
  }

  function applySettingsToUi(settings) {
    if (settings && typeof settings.language === "string") {
      settingsLanguage.value = settings.language;
    }
    const phone = settings && typeof settings.elder_phone === "string" ? settings.elder_phone : "";
    settingsPhone.value = phone;
    currentElderPhone = phone;
    if (isLoggedIn && lastDoses.length > 0) {
      renderDoses(lastDoses);
    }
  }

  function renderDoses(doses) {
    lastDoses = Array.isArray(doses) ? doses : [];
    todayLoading.hidden = true;

    if (lastDoses.length === 0) {
      todayList.textContent = "";
      todayList.hidden = true;
      todayEmpty.hidden = false;
      return;
    }

    todayEmpty.hidden = true;
    todayList.textContent = "";
    const telHref = sanitizeTelHref(currentElderPhone);

    for (const dose of lastDoses) {
      const rawStatus = typeof dose.status === "string" ? dose.status : "unclear";
      const status = ALL_STATUSES.has(rawStatus) ? rawStatus : "unclear";
      const needsAttention = ALERT_STATUSES.has(status);

      const li = document.createElement("li");
      li.className = needsAttention ? "dose-item is-alert" : "dose-item";

      const topRow = document.createElement("div");
      topRow.className = "dose-top";

      const info = document.createElement("div");
      info.className = "dose-info";

      const nameEl = document.createElement("strong");
      nameEl.className = "item-name";
      nameEl.textContent = dose.medicine_name || "Medicine";
      info.appendChild(nameEl);

      const metaEl = document.createElement("div");
      metaEl.className = "item-meta";
      const dueText = `Due ${formatDueTime(dose.due_at)}`;
      metaEl.textContent = dose.medicine_note
        ? `${dueText} · ${dose.medicine_note}`
        : dueText;
      info.appendChild(metaEl);

      topRow.appendChild(info);

      const statusWrap = document.createElement("div");
      statusWrap.className = "status-wrap";

      const badge = document.createElement("span");
      badge.className = `status-badge status-${status}`;
      badge.textContent = status;
      statusWrap.appendChild(badge);

      const textLabel = document.createElement("span");
      textLabel.className = "status-text-label";
      textLabel.textContent = STATUS_TEXT_LABELS[status] || status;
      statusWrap.appendChild(textLabel);

      topRow.appendChild(statusWrap);
      li.appendChild(topRow);

      if (typeof dose.heard_text === "string" && dose.heard_text.trim()) {
        const heard = document.createElement("p");
        heard.className = "heard-text";
        const labelSpan = document.createElement("span");
        labelSpan.className = "heard-label";
        labelSpan.textContent = "Heard: ";
        heard.appendChild(labelSpan);
        heard.appendChild(document.createTextNode(dose.heard_text.trim()));
        li.appendChild(heard);
      }

      if (needsAttention && telHref) {
        const actionRow = document.createElement("div");
        actionRow.className = "dose-actions";

        const callLink = document.createElement("a");
        callLink.href = telHref;
        callLink.className = "btn btn-call";
        callLink.textContent = "Call now";
        actionRow.appendChild(callLink);

        li.appendChild(actionRow);
      }

      todayList.appendChild(li);
    }

    todayList.hidden = false;
  }

  function renderMedicines(medicines) {
    medsLoading.hidden = true;
    const list = Array.isArray(medicines) ? medicines : [];

    if (list.length === 0) {
      medsList.textContent = "";
      medsList.hidden = true;
      medsEmpty.hidden = false;
      return;
    }

    medsEmpty.hidden = true;
    medsList.textContent = "";

    for (const med of list) {
      const li = document.createElement("li");
      li.className = "med-item";

      const info = document.createElement("div");
      info.className = "med-info";

      const nameEl = document.createElement("strong");
      nameEl.className = "item-name";
      nameEl.textContent = med.name;
      info.appendChild(nameEl);

      const metaEl = document.createElement("div");
      metaEl.className = "item-meta";
      metaEl.textContent = med.note ? `${med.time_hhmm} · ${med.note}` : med.time_hhmm;
      info.appendChild(metaEl);

      const actions = document.createElement("div");
      actions.className = "med-actions";

      const remindBtn = document.createElement("button");
      remindBtn.type = "button";
      remindBtn.className = "btn btn-remind btn-sm";
      remindBtn.textContent = "Remind now";
      remindBtn.addEventListener("click", () => handleRemindNow(med, remindBtn));
      actions.appendChild(remindBtn);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className = "btn btn-danger btn-sm";
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", () => handleRemoveMedicine(med, removeBtn));
      actions.appendChild(removeBtn);

      li.appendChild(info);
      li.appendChild(actions);
      medsList.appendChild(li);
    }

    medsList.hidden = false;
  }

  async function loadSettings() {
    const resp = await fetch("/api/settings");
    if (resp.status === 401) {
      return { unauthorized: true };
    }
    if (!resp.ok) {
      throw new Error(await readErrorDetail(resp));
    }
    const data = await resp.json();
    applySettingsToUi(data);
    return { unauthorized: false };
  }

  async function loadMedicines() {
    setFeedback(medsError, "");
    try {
      const resp = await fetch("/api/medicines");
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const data = await resp.json();
      renderMedicines(data.medicines);
    } catch (err) {
      medsLoading.hidden = true;
      setFeedback(
        medsError,
        err && err.message ? err.message : "Could not load medicines.",
        "error"
      );
    }
  }

  async function loadToday({ background = false } = {}) {
    if (todayRequestInFlight) return;
    todayRequestInFlight = true;
    if (!background) {
      setFeedback(todayError, "");
      if (lastDoses.length === 0) {
        todayLoading.hidden = false;
        todayEmpty.hidden = true;
      }
    }

    try {
      const resp = await fetch("/api/today");
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const data = await resp.json();
      setFeedback(todayError, "");
      renderDoses(data.doses);
      todayUpdated.textContent = `Last updated ${formatNowLabel()}`;
    } catch (err) {
      todayLoading.hidden = true;
      setFeedback(
        todayError,
        err && err.message ? err.message : "Could not load today's doses.",
        "error"
      );
    } finally {
      todayRequestInFlight = false;
    }
  }

  async function handleRemindNow(med, btn) {
    setFeedback(medsError, "");
    setFeedback(medFeedback, "");
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Queuing…";

    try {
      const resp = await fetch(`/api/demo/${encodeURIComponent(med.id)}`, {
        method: "POST",
      });
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      setFeedback(medFeedback, `Reminder queued for "${med.name}".`, "success");
      await loadToday();
    } catch (err) {
      setFeedback(
        medsError,
        err && err.message ? err.message : "Could not trigger reminder.",
        "error"
      );
    } finally {
      btn.disabled = false;
      btn.textContent = originalText;
    }
  }

  async function handleRemoveMedicine(med, btn) {
    setFeedback(medsError, "");
    setFeedback(medFeedback, "");
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Removing…";

    try {
      const resp = await fetch(`/api/medicines/${encodeURIComponent(med.id)}`, {
        method: "DELETE",
      });
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      setFeedback(medFeedback, `Removed "${med.name}".`, "success");
      await loadMedicines();
    } catch (err) {
      setFeedback(
        medsError,
        err && err.message ? err.message : "Could not remove medicine.",
        "error"
      );
      btn.disabled = false;
      btn.textContent = originalText;
    }
  }

  loginForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setFeedback(loginError, "");
    const pin = pinInput.value.trim();
    if (!pin) {
      setFeedback(loginError, "Please enter your PIN.", "error");
      return;
    }

    loginBtn.disabled = true;
    loginBtn.textContent = "Signing in…";

    try {
      const resp = await fetch("/api/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin }),
      });
      if (resp.status === 401) {
        setFeedback(loginError, "Wrong PIN. Please try again.", "error");
        pinInput.select();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      pinInput.value = "";
      await bootstrapDashboard();
    } catch (err) {
      setFeedback(
        loginError,
        err && err.message ? err.message : "Could not sign in. Please try again.",
        "error"
      );
    } finally {
      loginBtn.disabled = false;
      loginBtn.textContent = "Sign in";
    }
  });

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setFeedback(settingsFeedback, "");
    settingsSaveBtn.disabled = true;
    settingsSaveBtn.textContent = "Saving…";

    try {
      const resp = await fetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          language: settingsLanguage.value,
          elder_phone: settingsPhone.value.trim(),
        }),
      });
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const updated = await resp.json();
      applySettingsToUi(updated);
      setFeedback(settingsFeedback, "Settings saved.", "success");
    } catch (err) {
      setFeedback(
        settingsFeedback,
        err && err.message ? err.message : "Could not save settings.",
        "error"
      );
    } finally {
      settingsSaveBtn.disabled = false;
      settingsSaveBtn.textContent = "Save settings";
    }
  });

  medForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    setFeedback(medFeedback, "");
    const name = medName.value.trim();
    const timeHhmm = medTime.value.trim();
    const note = medNote.value.trim();

    if (!name || !timeHhmm) {
      setFeedback(medFeedback, "Medicine name and time are required.", "error");
      return;
    }

    medAddBtn.disabled = true;
    medAddBtn.textContent = "Adding…";

    try {
      const resp = await fetch("/api/medicines", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          time_hhmm: timeHhmm,
          note,
        }),
      });
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      medForm.reset();
      setFeedback(medFeedback, `Added "${name}".`, "success");
      await Promise.all([loadMedicines(), loadToday()]);
    } catch (err) {
      setFeedback(
        medFeedback,
        err && err.message ? err.message : "Could not add medicine.",
        "error"
      );
    } finally {
      medAddBtn.disabled = false;
      medAddBtn.textContent = "Add medicine";
    }
  });

  refreshBtn.addEventListener("click", () => {
    if (isLoggedIn) {
      loadToday();
    }
  });

  async function bootstrapDashboard() {
    try {
      const result = await loadSettings();
      if (result.unauthorized) {
        showLogin();
        return;
      }
      showDashboard();
      await Promise.all([loadMedicines(), loadToday()]);
    } catch (err) {
      showLogin(
        err && err.message
          ? `Unable to reach the server: ${err.message}`
          : "Unable to reach the server. Please try again."
      );
    }
  }

  bootstrapDashboard();
})();
