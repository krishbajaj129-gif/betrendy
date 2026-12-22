/**
 * BeTrendy — UI Micro-Interactions & Motion Controller (Phase 5)
 * Respects `prefers-reduced-motion: reduce` everywhere.
 */
(() => {
  const prefersReducedMotion =
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Mobile navigation drawer toggle
  const navToggle = document.getElementById("navMenuToggle");
  const navCollapse = document.getElementById("navCollapse");
  if (navToggle && navCollapse) {
    navToggle.addEventListener("click", () => {
      const isOpen = navCollapse.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
      navToggle.textContent = isOpen ? "✕" : "☰";
    });
  }

  // Scroll reveal via IntersectionObserver
  let observer = null;
  function observeReveals(root = document) {
    const targets = root.querySelectorAll(".reveal:not(.is-visible)");
    if (!targets.length) return;
    if (prefersReducedMotion || !("IntersectionObserver" in window)) {
      targets.forEach((el) => el.classList.add("is-visible"));
      return;
    }
    if (!observer) {
      observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              entry.target.classList.add("is-visible");
              observer.unobserve(entry.target);
            }
          });
        },
        { threshold: 0.08, rootMargin: "0px 0px -24px 0px" }
      );
    }
    targets.forEach((el) => observer.observe(el));
  }

  // Animated number counter
  function animateCounter(el, target, { prefix = "", suffix = "", decimals = 0, duration = 650 } = {}) {
    if (!el || target === null || target === undefined || Number.isNaN(Number(target))) return;
    const end = Number(target);
    if (prefersReducedMotion) {
      el.textContent = `${prefix}${end.toFixed(decimals)}${suffix}`;
      return;
    }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - t, 3);
      const val = end * eased;
      el.textContent = `${prefix}${val.toFixed(decimals)}${suffix}`;
      if (t < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }

  // Springy heart pop animation on save
  function triggerHeartPop(el) {
    if (!el || prefersReducedMotion) return;
    el.classList.remove("heart-pop");
    void el.offsetWidth; // restart animation cleanly
    el.classList.add("heart-pop");
  }

  window.BeTrendyUI = {
    prefersReducedMotion,
    observeReveals,
    animateCounter,
    triggerHeartPop,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => observeReveals());
  } else {
    observeReveals();
  }
})();
