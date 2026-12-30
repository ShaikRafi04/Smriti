// Smriti Family Dashboard client (B6).
// Keeps all dynamic rendering XSS-safe using textContent and DOM builders.

(() => {
  const REFRESH_INTERVAL_MS = 10000;
  const REQUEST_TIMEOUT_MS = 15000;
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
  const dashboardView = document.getElementById("dashboard-view");
  const refreshIndicator = document.getElementById("refresh-indicator");
  const accountEmail = document.getElementById("account-email");
  const logoutBtn = document.getElementById("logout-btn");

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

  // Account controls
  const passwordForm = document.getElementById("password-form");
  const currentPassword = document.getElementById("current-password");
  const newPassword = document.getElementById("new-password");
  const confirmNewPassword = document.getElementById("confirm-new-password");
  const passwordSaveBtn = document.getElementById("password-save-btn");
  const passwordFeedback = document.getElementById("password-feedback");
  const deleteAccountForm = document.getElementById("delete-account-form");
  const deletePassword = document.getElementById("delete-password");
  const deleteConfirm = document.getElementById("delete-confirm");
  const deleteAccountBtn = document.getElementById("delete-account-btn");
  const deleteFeedback = document.getElementById("delete-feedback");

  if (!dashboardView) {
    return;
  }

  let isLoggedIn = false;
  let redirecting = false;
  let refreshTimer = null;
  let todayRequestInFlight = false;
  let currentElderPhone = "";
  let lastDoses = [];
  let sessionGeneration = 0;
  const activeRequests = new Set();

  function abortActiveRequests() {
    for (const controller of activeRequests) {
      try {
        controller.abort();
      } catch (_) {
        // Ignore abort errors.
      }
    }
    activeRequests.clear();
  }

  async function apiFetch(url, options = {}, timeoutMs = REQUEST_TIMEOUT_MS) {
    const controller = new AbortController();
    activeRequests.add(controller);
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      clearTimeout(timeoutId);
      activeRequests.delete(controller);
    }
  }

  function errorMessage(err, fallback) {
    if (err && err.name === "AbortError") {
      return "Request timed out. Please try again.";
    }
    if (err && typeof err.message === "string" && err.message) {
      return err.message;
    }
    return fallback;
  }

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
      if (isLoggedIn && !redirecting) {
        loadToday({ background: true });
      }
    }, REFRESH_INTERVAL_MS);
  }

  function redirectToLogin() {
    if (redirecting) return;
    redirecting = true;
    isLoggedIn = false;
    stopAutoRefresh();
    sessionGeneration += 1;
    abortActiveRequests();
    const next = encodeURIComponent("/family");
    window.location.replace(`/login?next=${next}`);
  }

  function showDashboard() {
    isLoggedIn = true;
    authLoading.hidden = true;
    dashboardView.hidden = false;
    refreshIndicator.hidden = false;
    if (logoutBtn) logoutBtn.hidden = false;
    startAutoRefresh();
  }

  function handleUnauthorized() {
    redirectToLogin();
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
    const generation = sessionGeneration;
    const resp = await apiFetch("/api/settings");
    if (generation !== sessionGeneration) return { stale: true };
    if (resp.status === 401) {
      return { unauthorized: true };
    }
    if (!resp.ok) {
      throw new Error(await readErrorDetail(resp));
    }
    const data = await resp.json();
    if (generation !== sessionGeneration) return { stale: true };
    applySettingsToUi(data);
    return { unauthorized: false };
  }

  async function loadMedicines() {
    const generation = sessionGeneration;
    setFeedback(medsError, "");
    try {
      const resp = await apiFetch("/api/medicines");
      if (generation !== sessionGeneration) return;
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const data = await resp.json();
      if (generation !== sessionGeneration) return;
      renderMedicines(data.medicines);
    } catch (err) {
      if (generation !== sessionGeneration) return;
      medsLoading.hidden = true;
      setFeedback(medsError, errorMessage(err, "Could not load medicines."), "error");
    }
  }

  async function loadToday({ background = false } = {}) {
    if (todayRequestInFlight) return;
    const generation = sessionGeneration;
    todayRequestInFlight = true;
    if (!background) {
      setFeedback(todayError, "");
      if (lastDoses.length === 0) {
        todayLoading.hidden = false;
        todayEmpty.hidden = true;
      }
    }

    try {
      const resp = await apiFetch("/api/today");
      if (generation !== sessionGeneration) return;
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const data = await resp.json();
      if (generation !== sessionGeneration) return;
      setFeedback(todayError, "");
      renderDoses(data.doses);
      todayUpdated.textContent = `Last updated ${formatNowLabel()}`;
    } catch (err) {
      if (generation !== sessionGeneration) return;
      todayLoading.hidden = true;
      setFeedback(
        todayError,
        errorMessage(err, "Could not load today's doses."),
        "error"
      );
    } finally {
      todayRequestInFlight = false;
    }
  }

  async function handleRemindNow(med, btn) {
    const generation = sessionGeneration;
    setFeedback(medsError, "");
    setFeedback(medFeedback, "");
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Queuing…";

    try {
      const resp = await apiFetch(`/api/demo/${encodeURIComponent(med.id)}`, {
        method: "POST",
      });
      if (generation !== sessionGeneration) return;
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
      if (generation !== sessionGeneration) return;
      setFeedback(
        medsError,
        errorMessage(err, "Could not trigger reminder."),
        "error"
      );
    } finally {
      btn.disabled = false;
      btn.textContent = originalText;
    }
  }

  async function handleRemoveMedicine(med, btn) {
    const generation = sessionGeneration;
    setFeedback(medsError, "");
    setFeedback(medFeedback, "");
    const originalText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Removing…";

    try {
      const resp = await apiFetch(`/api/medicines/${encodeURIComponent(med.id)}`, {
        method: "DELETE",
      });
      if (generation !== sessionGeneration) return;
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
      if (generation !== sessionGeneration) return;
      setFeedback(
        medsError,
        errorMessage(err, "Could not remove medicine."),
        "error"
      );
      btn.disabled = false;
      btn.textContent = originalText;
    }
  }

  async function loadAccount() {
    const generation = sessionGeneration;
    try {
      const resp = await apiFetch("/api/me");
      if (generation !== sessionGeneration) return;
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const data = await resp.json();
      if (generation !== sessionGeneration) return;
      if (accountEmail && typeof data.email === "string") {
        accountEmail.textContent = data.email;
        accountEmail.hidden = false;
      }
    } catch (_) {
      // The dashboard still works without the email label.
    }
  }

  if (logoutBtn) {
    logoutBtn.addEventListener("click", async () => {
      logoutBtn.disabled = true;
      isLoggedIn = false;
      stopAutoRefresh();
      sessionGeneration += 1;
      abortActiveRequests();
      try {
        await apiFetch("/api/logout", { method: "POST" }, 5000);
      } catch (_) {
        // Redirect to the login page even if the network call fails.
      }
      redirectToLogin();
    });
  }

  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const generation = sessionGeneration;
    setFeedback(settingsFeedback, "");
    settingsSaveBtn.disabled = true;
    settingsSaveBtn.textContent = "Saving…";

    try {
      const resp = await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          language: settingsLanguage.value,
          elder_phone: settingsPhone.value.trim(),
        }),
      });
      if (generation !== sessionGeneration) return;
      if (resp.status === 401) {
        handleUnauthorized();
        return;
      }
      if (!resp.ok) {
        throw new Error(await readErrorDetail(resp));
      }
      const updated = await resp.json();
      if (generation !== sessionGeneration) return;
      applySettingsToUi(updated);
      setFeedback(settingsFeedback, "Settings saved.", "success");
    } catch (err) {
      if (generation !== sessionGeneration) return;
      setFeedback(
        settingsFeedback,
        errorMessage(err, "Could not save settings."),
        "error"
      );
    } finally {
      settingsSaveBtn.disabled = false;
      settingsSaveBtn.textContent = "Save settings";
    }
  });

  medForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const generation = sessionGeneration;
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
      const resp = await apiFetch("/api/medicines", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          time_hhmm: timeHhmm,
          note,
        }),
      });
      if (generation !== sessionGeneration) return;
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
      if (generation !== sessionGeneration) return;
      setFeedback(
        medFeedback,
        errorMessage(err, "Could not add medicine."),
        "error"
      );
    } finally {
      medAddBtn.disabled = false;
      medAddBtn.textContent = "Add medicine";
    }
  });

  if (passwordForm) {
    passwordForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const generation = sessionGeneration;
      setFeedback(passwordFeedback, "");

      const current = currentPassword.value;
      const next = newPassword.value;
      const confirmation = confirmNewPassword.value;
      if (next.length < 8) {
        setFeedback(passwordFeedback, "New password must be at least 8 characters.", "error");
        return;
      }
      if (next !== confirmation) {
        setFeedback(passwordFeedback, "New passwords do not match.", "error");
        return;
      }

      const originalText = passwordSaveBtn.textContent;
      passwordSaveBtn.disabled = true;
      passwordSaveBtn.textContent = "Changing…";
      try {
        const resp = await apiFetch("/api/account/password", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            current_password: current,
            new_password: next,
          }),
        });
        if (generation !== sessionGeneration) return;
        if (resp.status === 401) {
          handleUnauthorized();
          return;
        }
        if (!resp.ok) {
          throw new Error(await readErrorDetail(resp));
        }
        passwordForm.reset();
        setFeedback(
          passwordFeedback,
          "Password changed. Other devices were signed out.",
          "success"
        );
      } catch (err) {
        if (generation !== sessionGeneration) return;
        setFeedback(passwordFeedback, errorMessage(err, "Could not change password."), "error");
      } finally {
        passwordSaveBtn.disabled = false;
        passwordSaveBtn.textContent = originalText;
      }
    });
  }

  if (deleteAccountForm) {
    deleteAccountForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const generation = sessionGeneration;
      setFeedback(deleteFeedback, "");

      if (!deleteConfirm.checked) {
        setFeedback(deleteFeedback, "Please confirm that you want to delete your account.", "error");
        return;
      }
      if (!deletePassword.value) {
        setFeedback(deleteFeedback, "Please enter your password.", "error");
        return;
      }

      const originalText = deleteAccountBtn.textContent;
      deleteAccountBtn.disabled = true;
      deleteAccountBtn.textContent = "Deleting…";
      try {
        const resp = await apiFetch("/api/account", {
          method: "DELETE",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ password: deletePassword.value }),
        });
        if (generation !== sessionGeneration) return;
        if (resp.status === 401) {
          handleUnauthorized();
          return;
        }
        if (!resp.ok) {
          throw new Error(await readErrorDetail(resp));
        }
        isLoggedIn = false;
        stopAutoRefresh();
        sessionGeneration += 1;
        abortActiveRequests();
        window.location.replace("/login");
        return;
      } catch (err) {
        if (generation !== sessionGeneration) return;
        setFeedback(deleteFeedback, errorMessage(err, "Could not delete account."), "error");
      } finally {
        deleteAccountBtn.disabled = false;
        deleteAccountBtn.textContent = originalText;
      }
    });
  }

  refreshBtn.addEventListener("click", () => {
    if (isLoggedIn) {
      loadToday();
    }
  });

  async function bootstrapDashboard() {
    const generation = sessionGeneration;
    try {
      const result = await loadSettings();
      if (generation !== sessionGeneration || result.stale) return;
      if (result.unauthorized) {
        redirectToLogin();
        return;
      }
      showDashboard();
      await Promise.all([loadAccount(), loadMedicines(), loadToday()]);
    } catch (err) {
      if (generation !== sessionGeneration) return;
      authLoading.hidden = false;
      authLoading.textContent = err && err.message
        ? `Unable to reach the server: ${errorMessage(err, err.message)}`
        : "Unable to reach the server. Please try again.";
    }
  }

  bootstrapDashboard();
})();
