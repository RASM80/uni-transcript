/* ============================================================================
   Uni-Transcript — Cinematic Motion, Dual-Theme Controller & Studio Effects
   GPU-composited transitions, rAF spotlight, RTL-safe gliding indicators
   ============================================================================ */

(function () {
    "use strict";

    const SPOTLIGHT_SELECTOR = ".card, .kpi-card, .session-card, .course-card, .batch-job-card, .model-card";
    const INDICATOR_CONTAINERS = [
        { container: ".nav-tabs", active: ".nav-tab.active" },
        { container: ".filter-bar", active: ".filter-chip.active" },
        { container: ".voice-filter-chips", active: ".voice-chip.active" },
        { container: ".mobile-bottom-nav", active: ".b-nav-item.active" }
    ];

    let _spotlightBound = false;
    let _resizeObserver = null;
    let _resizeTimer = null;

    function getCurrentTheme() {
        return document.documentElement.getAttribute("data-theme") || "dark";
    }

    function updateMetaThemeColor(theme) {
        const meta = document.querySelector('meta[name="theme-color"]');
        if (meta) {
            meta.setAttribute("content", theme === "light" ? "#f4f6fb" : "#090b10");
        }
    }

    function renderThemeToggleButton(btn, theme) {
        if (!btn) return;
        const nextIsLight = theme === "dark";
        const iconName = nextIsLight ? "sun" : "moon";
        const label = nextIsLight ? "تم روشن" : "تم تیره";
        btn.setAttribute("aria-label", label);
        btn.setAttribute("title", label);
        const showText = btn.dataset.showLabel === "true";
        const svgHtml = typeof window.icon === "function" ? window.icon(iconName) : "";
        btn.innerHTML = showText ? `${svgHtml}<span>${label}</span>` : svgHtml;
    }

    function setTheme(theme) {
        const normalized = theme === "light" ? "light" : "dark";
        document.documentElement.setAttribute("data-theme", normalized);
        try {
            localStorage.setItem("uni_theme", normalized);
        } catch (_) {}
        updateMetaThemeColor(normalized);

        document.querySelectorAll(".theme-toggle-btn").forEach((btn) => {
            btn.classList.remove("is-switching");
            void btn.offsetWidth;
            btn.classList.add("is-switching");
            renderThemeToggleButton(btn, normalized);
        });
    }

    function initThemeToggle(buttonId) {
        const btn = document.getElementById(buttonId);
        if (!btn) return;
        btn.classList.add("theme-toggle-btn");
        renderThemeToggleButton(btn, getCurrentTheme());
        updateMetaThemeColor(getCurrentTheme());

        if (btn.dataset.themeBound === "true") return;
        btn.dataset.themeBound = "true";
        btn.addEventListener("click", () => {
            const next = getCurrentTheme() === "dark" ? "light" : "dark";
            setTheme(next);
        });
    }

    function injectAmbientAura() {
        if (document.querySelector(".ambient-aura")) return;
        const aura = document.createElement("div");
        aura.className = "ambient-aura";
        aura.setAttribute("aria-hidden", "true");
        aura.innerHTML = '<div class="aura-orb aura-orb-1"></div><div class="aura-orb aura-orb-2"></div>';
        document.body.prepend(aura);
    }

    function initSpotlight() {
        if (_spotlightBound) return;
        const finePointer = window.matchMedia && window.matchMedia("(hover: hover) and (pointer: fine)").matches;
        const reducedMotion = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        if (!finePointer || reducedMotion) return;

        _spotlightBound = true;
        let rafPending = false;
        let lastEvent = null;

        document.addEventListener("pointermove", (e) => {
            lastEvent = e;
            if (rafPending) return;
            rafPending = true;
            window.requestAnimationFrame(() => {
                rafPending = false;
                if (!lastEvent || !lastEvent.target || typeof lastEvent.target.closest !== "function") return;
                const card = lastEvent.target.closest(SPOTLIGHT_SELECTOR);
                if (!card) return;
                if (!card.classList.contains("spotlight-surface")) {
                    card.classList.add("spotlight-surface");
                }
                const rect = card.getBoundingClientRect();
                if (rect.width === 0 || rect.height === 0) return;
                card.style.setProperty("--mouse-x", `${lastEvent.clientX - rect.left}px`);
                card.style.setProperty("--mouse-y", `${lastEvent.clientY - rect.top}px`);
            });
        }, { passive: true });
    }

    function updateSingleIndicator(containerEl, activeEl) {
        if (!containerEl) return;
        containerEl.classList.add("has-gliding-indicator");

        let indicator = containerEl.querySelector(":scope > .gliding-indicator");
        if (!indicator) {
            indicator = document.createElement("span");
            indicator.className = "gliding-indicator";
            indicator.setAttribute("aria-hidden", "true");
            containerEl.prepend(indicator);
        }

        if (!activeEl) {
            indicator.style.opacity = "0";
            return;
        }

        const cRect = containerEl.getBoundingClientRect();
        const aRect = activeEl.getBoundingClientRect();

        // Guard hidden DOM containers (display: none -> 0x0 rect)
        if (cRect.width === 0 || aRect.width === 0 || aRect.height === 0) {
            indicator.style.opacity = "0";
            return;
        }

        const offsetLeft = (aRect.left - cRect.left) + containerEl.scrollLeft;
        const offsetTop = (aRect.top - cRect.top) + containerEl.scrollTop;

        indicator.style.width = `${aRect.width}px`;
        indicator.style.height = `${aRect.height}px`;
        indicator.style.top = `${offsetTop}px`;
        indicator.style.transform = `translate3d(${offsetLeft}px, 0, 0)`;
        indicator.style.opacity = "1";
    }

    function syncIndicators(root) {
        const scope = root || document;
        INDICATOR_CONTAINERS.forEach(({ container, active }) => {
            scope.querySelectorAll(container).forEach((el) => {
                const activeEl = el.querySelector(active);
                updateSingleIndicator(el, activeEl);
                if (_resizeObserver) {
                    _resizeObserver.observe(el);
                }
            });
        });
    }

    function initIndicatorObservers() {
        if (typeof ResizeObserver !== "undefined" && !_resizeObserver) {
            _resizeObserver = new ResizeObserver(() => {
                clearTimeout(_resizeTimer);
                _resizeTimer = setTimeout(() => syncIndicators(), 40);
            });
        }
        window.addEventListener("resize", () => {
            clearTimeout(_resizeTimer);
            _resizeTimer = setTimeout(() => syncIndicators(), 60);
        }, { passive: true });
    }

    function triggerShake(el) {
        if (!el) return;
        el.classList.remove("shake-error");
        void el.offsetWidth;
        el.classList.add("shake-error");
    }

    function pulseBadge(el) {
        if (!el) return;
        el.classList.remove("pop-pulse");
        void el.offsetWidth;
        el.classList.add("pop-pulse");
    }

    document.addEventListener("DOMContentLoaded", () => {
        injectAmbientAura();
        initSpotlight();
        initIndicatorObservers();
        initThemeToggle("btnThemeToggle");
        initThemeToggle("btnMobileThemeToggle");
        window.requestAnimationFrame(() => syncIndicators());
    });

    window.UIEffects = {
        getCurrentTheme,
        setTheme,
        initThemeToggle,
        injectAmbientAura,
        initSpotlight,
        syncIndicators,
        triggerShake,
        pulseBadge
    };
})();
