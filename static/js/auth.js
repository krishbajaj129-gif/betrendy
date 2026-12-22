/**
 * BeTrendy — Auth UX Helpers (Phase 4)
 * - Show/hide password toggle on any `.pw-toggle-btn`
 * - Live password strength meter matching server-side policy
 * - Live 15-minute lockout countdown timer backed by server `data-locked-seconds`
 */
(() => {
  // 1. Show / Hide Password Toggle
  document.addEventListener("click", (event) => {
    const btn = event.target.closest(".pw-toggle-btn");
    if (!btn) return;
    const input = document.getElementById(btn.dataset.target);
    if (!input) return;
    const isHidden = input.type === "password";
    input.type = isHidden ? "text" : "password";
    btn.textContent = isHidden ? "Hide" : "Show";
    btn.setAttribute("aria-pressed", String(isHidden));
  });

  // 2. Password Strength Meter
  function evaluateStrength(pw) {
    let score = 0;
    const checks = {
      length: pw.length >= 8,
      caseMix: /[a-z]/.test(pw) && /[A-Z]/.test(pw),
      digit: /\d/.test(pw),
      symbolOrLong: /[^A-Za-z0-9]/.test(pw) || pw.length >= 12,
    };
    if (checks.length) score++;
    if (checks.caseMix) score++;
    if (checks.digit) score++;
    if (checks.symbolOrLong) score++;
    const labels = ["Very weak", "Weak", "Fair", "Good", "Strong"];
    return { score, label: pw ? labels[score] : "Enter a password", checks };
  }

  document.querySelectorAll("[data-strength-for]").forEach((meter) => {
    const input = document.getElementById(meter.dataset.strengthFor);
    if (!input) return;
    const fill = meter.querySelector(".pw-meter-fill");
    const text = meter.querySelector(".pw-meter-label");
    const update = () => {
      const { score, label, checks } = evaluateStrength(input.value);
      if (fill) {
        fill.style.width = `${(score / 4) * 100}%`;
        fill.dataset.score = String(score);
      }
      if (text) text.textContent = label;
      meter.querySelectorAll("[data-check]").forEach((el) => {
        const key = el.dataset.check;
        el.classList.toggle("passed", Boolean(checks[key]));
      });
    };
    input.addEventListener("input", update);
    update();
  });

  // 3. Server-enforced Lockout Countdown Timer
  const lockoutBox = document.getElementById("loginLockoutBanner");
  if (lockoutBox) {
    let remaining = parseInt(lockoutBox.dataset.lockedSeconds || "0", 10);
    const display = document.getElementById("lockoutCountdown");
    const submitBtn = document.getElementById("loginSubmitBtn");
    if (submitBtn && remaining > 0) submitBtn.disabled = true;

    const formatTime = (secs) => {
      const m = Math.floor(secs / 60);
      const s = secs % 60;
      return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
    };

    const tick = () => {
      if (remaining <= 0) {
        if (display) display.textContent = "00:00";
        if (submitBtn) submitBtn.disabled = false;
        lockoutBox.classList.add("lockout-expired");
        const statusEl = document.getElementById("lockoutStatusText");
        if (statusEl) statusEl.textContent = "Lock expired — you may try logging in again.";
        return;
      }
      if (display) display.textContent = formatTime(remaining);
      remaining -= 1;
      setTimeout(tick, 1000);
    };
    tick();
  }
})();
