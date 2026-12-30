// Smriti account login and self sign-up page.

(() => {
  const MIN_PASSWORD_LENGTH = 8;

  const tabLogin = document.getElementById("tab-login");
  const tabSignup = document.getElementById("tab-signup");
  const heading = document.getElementById("auth-heading");
  const helper = document.getElementById("auth-helper");
  const form = document.getElementById("auth-form");
  const emailInput = document.getElementById("auth-email");
  const passwordInput = document.getElementById("auth-password");
  const passwordHint = document.getElementById("password-hint");
  const confirmGroup = document.getElementById("confirm-password-group");
  const confirmInput = document.getElementById("auth-confirm-password");
  const feedback = document.getElementById("auth-feedback");
  const submitBtn = document.getElementById("auth-submit-btn");
  const switchPrompt = document.getElementById("switch-prompt");
  const switchBtn = document.getElementById("switch-mode-btn");

  if (!form || !emailInput || !passwordInput || !submitBtn) {
    return;
  }

  let mode = "login";

  function getSafeNextUrl() {
    const raw = new URLSearchParams(window.location.search).get("next");
    if (!raw || typeof raw !== "string") return "/family";
    // Reject control characters and backslashes: browsers can normalize these
    // into protocol-relative or cross-origin redirects.
    if (/[\u0000-\u001f\u007f\\]/.test(raw)) {
      return "/family";
    }
    if (!raw.startsWith("/") || raw.startsWith("//")) {
      return "/family";
    }
    let parsed;
    try {
      parsed = new URL(raw, window.location.origin);
    } catch (_) {
      return "/family";
    }
    if (parsed.origin !== window.location.origin) {
      return "/family";
    }
    if (parsed.pathname === "/login" || parsed.pathname.startsWith("/login/")) {
      return "/family";
    }
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  }

  async function fetchWithTimeout(url, options = {}, timeoutMs = 15000) {
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, { ...options, signal: controller.signal });
    } finally {
      clearTimeout(timeoutId);
    }
  }

  function setFeedback(message) {
    if (!message) {
      feedback.textContent = "";
      feedback.hidden = true;
      feedback.className = "inline-feedback is-error";
      return;
    }
    feedback.textContent = message;
    feedback.className = "inline-feedback is-error";
    feedback.hidden = false;
  }

  function setMode(nextMode) {
    mode = nextMode === "signup" ? "signup" : "login";
    const isSignup = mode === "signup";
    setFeedback("");

    tabLogin.classList.toggle("is-active", !isSignup);
    tabSignup.classList.toggle("is-active", isSignup);
    tabLogin.setAttribute("aria-selected", String(!isSignup));
    tabSignup.setAttribute("aria-selected", String(isSignup));

    heading.textContent = isSignup ? "Create account" : "Sign in";
    helper.textContent = isSignup
      ? "Create an account with your email and a password of at least 8 characters."
      : "Sign in with your email and password to manage medicines and check today's doses.";
    submitBtn.textContent = isSignup ? "Create account" : "Sign in";

    passwordInput.setAttribute(
      "autocomplete",
      isSignup ? "new-password" : "current-password"
    );
    passwordInput.setAttribute("minlength", isSignup ? String(MIN_PASSWORD_LENGTH) : "1");
    passwordHint.hidden = !isSignup;
    confirmGroup.hidden = !isSignup;
    confirmInput.required = isSignup;
    if (!isSignup) {
      confirmInput.value = "";
    }

    switchPrompt.textContent = isSignup ? "Already have an account?" : "New to Smriti?";
    switchBtn.textContent = isSignup ? "Sign in" : "Create an account";
  }

  function showMode(nextMode) {
    setMode(nextMode);
    emailInput.focus();
  }

  tabLogin.addEventListener("click", () => showMode("login"));
  tabSignup.addEventListener("click", () => showMode("signup"));
  switchBtn.addEventListener("click", () => showMode(mode === "login" ? "signup" : "login"));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setFeedback("");

    const email = emailInput.value.trim();
    const password = passwordInput.value;

    if (!email) {
      setFeedback("Please enter your email address.");
      emailInput.focus();
      return;
    }
    if (!password) {
      setFeedback("Please enter your password.");
      passwordInput.focus();
      return;
    }
    if (mode === "signup") {
      if (password.length < MIN_PASSWORD_LENGTH) {
        setFeedback(`Password must be at least ${MIN_PASSWORD_LENGTH} characters.`);
        passwordInput.focus();
        return;
      }
      if (password !== confirmInput.value) {
        setFeedback("Passwords do not match.");
        confirmInput.focus();
        return;
      }
    }

    const originalText = submitBtn.textContent;
    submitBtn.disabled = true;
    submitBtn.textContent = mode === "signup" ? "Creating account…" : "Signing in…";

    try {
      const endpoint = mode === "signup" ? "/api/signup" : "/api/login";
      const resp = await fetchWithTimeout(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email, password }),
      });

      if (!resp.ok) {
        let detail = "";
        try {
          const data = await resp.json();
          if (data && typeof data.detail === "string" && data.detail.trim()) {
            detail = data.detail.trim();
          }
        } catch (_) {
          // Ignore non-JSON error bodies.
        }
        if (!detail) {
          detail =
            resp.status === 401
              ? "Invalid email or password."
              : `Request failed (HTTP ${resp.status}).`;
        }
        setFeedback(detail);
        if (resp.status === 401) {
          passwordInput.select();
        }
        return;
      }

      passwordInput.value = "";
      confirmInput.value = "";
      window.location.assign(getSafeNextUrl());
    } catch (_) {
      setFeedback("Could not reach the server. Please try again.");
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = originalText;
    }
  });

  const requestedMode = new URLSearchParams(window.location.search).get("mode");
  setMode(requestedMode === "signup" ? "signup" : "login");
})();
