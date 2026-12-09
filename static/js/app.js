// static/js/app.js - Modern Controller for Uni-Transcript Control Center

document.addEventListener("DOMContentLoaded", () => {
    initApp();
});

let currentScheduleData = null;
let currentCoursesData = [];
let currentVoiceFiles = [];
let currentTranscripts = [];
let currentTranscriptsSearch = "";
let currentActiveTranscriptStem = "";
let wakeLock = null;
let activeScheduleFilter = "default";
let currentScheduleSearch = "";
let currentScheduleCourseFilter = "all";
let currentVoiceFilter = "all";
let currentVoiceSearch = "";

let userSettings = {
    transcripts_order: "date_desc",
    transcripts_group: "course",
    voice_order: "date_desc",
    voice_group: "date",
    schedule_order: "time_asc",
    schedule_group: "day",
    batch_order: "date_desc",
    batch_group: "status"
};

let _settingsSaveTimeout = null;

async function loadUserSettings() {
    try {
        const local = localStorage.getItem("uni_transcript_user_settings");
        if (local) {
            Object.assign(userSettings, JSON.parse(local));
        }
    } catch {}

    try {
        const res = await apiFetch("/api/user/settings");
        if (res.ok) {
            const data = await res.json();
            if (data.settings) {
                Object.assign(userSettings, data.settings);
                try {
                    localStorage.setItem("uni_transcript_user_settings", JSON.stringify(userSettings));
                } catch {}
            }
        }
    } catch {}

    applySettingsToUI();
}

function applySettingsToUI() {
    const setSelectVal = (id, val) => {
        const el = document.getElementById(id);
        if (el && val !== undefined) el.value = val;
    };
    setSelectVal("selectTranscriptsOrder", userSettings.transcripts_order);
    setSelectVal("selectTranscriptsGroup", userSettings.transcripts_group);
    setSelectVal("selectScheduleOrder", userSettings.schedule_order);
    setSelectVal("selectScheduleGroup", userSettings.schedule_group);
    setSelectVal("selectVoiceOrder", userSettings.voice_order);
    setSelectVal("selectVoiceGroup", userSettings.voice_group);
}

function saveUserSettings(delta) {
    if (!delta) return;
    Object.assign(userSettings, delta);
    try {
        localStorage.setItem("uni_transcript_user_settings", JSON.stringify(userSettings));
    } catch {}

    clearTimeout(_settingsSaveTimeout);
    _settingsSaveTimeout = setTimeout(async () => {
        try {
            await apiFetch("/api/user/settings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ settings: delta })
            });
        } catch {}
    }, 400);
}

const PERSIAN_DAYS = [
    { id: 0, name: "شنبه" },
    { id: 1, name: "یکشنبه" },
    { id: 2, name: "دوشنبه" },
    { id: 3, name: "سه‌شنبه" },
    { id: 4, name: "چهارشنبه" },
    { id: 5, name: "پنج‌شنبه" },
    { id: 6, name: "جمعه" }
];

function toPersianDigits(num) {
    if (num === null || num === undefined) return "";
    if (window.I18n && typeof window.I18n.formatDigits === "function") {
        return window.I18n.formatDigits(num);
    }
    const farsiDigits = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
    return String(num).replace(/[0-9]/g, (w) => farsiDigits[+w]);
}
window.toPersianDigits = toPersianDigits;

function _tr(key, fallback) {
    return window.I18n ? window.I18n.t(key, fallback) : (fallback || key);
}

// ==============================================================================
// 1. INITIALIZATION & AUTH GATE
// ==============================================================================

async function initApp() {
    setupAuthListeners();

    // Check if user has an active authenticated session
    const isAuth = await checkAuth();
    if (!isAuth) {
        showLoginScreen();
        return;
    }

    showAppScreen();
    await initAuthenticatedApp();
}

let _appInitialized = false;

async function initAuthenticatedApp() {
    await loadUserSettings();

    if (!_appInitialized) {
        _appInitialized = true;
        setupTabs();
        setupCoursesListeners();
        setupAssignVoiceListeners();
        setupAttachSessionListeners();
        setupScheduleControls();
        setupVoiceControls();
        setupDropzone();
        setupLexicon();
        setupTranscripts();
        setupBatchHubListeners();

        const btnOpenSettings = document.getElementById("btnOpenSettings");
        if (btnOpenSettings && window.SettingsStudio) {
            btnOpenSettings.addEventListener("click", () => window.SettingsStudio.open("settingsPaneGeneral"));
        }

        window.addEventListener("uni:config-updated", async () => {
            await checkSystemStatus();
            await loadCourses();
            await loadSchedule(activeScheduleFilter === "all_semester");
            if (typeof loadBatchModels === "function") await loadBatchModels();
        });

        window.addEventListener("uni:lang-changed", () => {
            if (currentScheduleData) renderSessionsGrid(activeScheduleFilter);
            if (currentCoursesData && currentCoursesData.length) loadCourses();
        });

        // Auto-sync status every 30 seconds (bound once)
        setInterval(checkSystemStatus, 30000);
    }

    // Load fresh initial data on every login
    if (window.SettingsStudio) {
        await window.SettingsStudio.syncFromAppConfig();
    }
    await checkSystemStatus();
    await loadCourses();
    await loadSchedule();
    await loadVoiceFiles();
    updateQueueBadges();
    await checkActiveBatchTask();
    window.requestAnimationFrame(() => {
        if (window.UIEffects) window.UIEffects.syncIndicators();
    });
}

function showLoginScreen() {
    const loginScreen = document.getElementById("loginScreen");
    const appScreen = document.getElementById("appScreen");
    loginScreen.classList.remove("hidden");
    appScreen.classList.add("hidden");
    const pinInput = document.getElementById("inputMainPin");
    if (pinInput) {
        pinInput.value = "";
        pinInput.focus();
    }
}
window.showLoginScreen = showLoginScreen;

function showAppScreen() {
    const loginScreen = document.getElementById("loginScreen");
    const appScreen = document.getElementById("appScreen");
    loginScreen.classList.add("hidden");
    appScreen.classList.remove("hidden");
    window.requestAnimationFrame(() => {
        if (window.UIEffects) window.UIEffects.syncIndicators();
    });
}

function handleUnauthorized() {
    showToast("نشست کاربری شما منقضی شده است. لطفاً مجدداً وارد شوید.", "warning");
    showLoginScreen();
}

async function apiFetch(url, options = {}) {
    const resolvedUrl = (window.apiUrl && typeof window.apiUrl === "function") ? window.apiUrl(url) : url;
    const res = await fetch(resolvedUrl, options);
    if (res.status === 401) {
        handleUnauthorized();
        throw new Error("Authentication required.");
    }
    return res;
}
window.apiFetch = apiFetch;

// ==============================================================================
// 2. AUTHENTICATION & LOGIN / LOGOUT
// ==============================================================================

function setupAuthListeners() {
    const formLogin = document.getElementById("formMainLogin");
    const inputPin = document.getElementById("inputMainPin");
    const errorBox = document.getElementById("loginMainError");
    const btnLogout = document.getElementById("btnLogout");

    formLogin.addEventListener("submit", async (e) => {
        e.preventDefault();
        errorBox.classList.add("hidden");
        const pin = inputPin.value.trim();

        if (!pin) {
            errorBox.textContent = "لطفاً رمز عبور را وارد کنید.";
            errorBox.classList.remove("hidden");
            return;
        }

        try {
            const res = await fetch("/api/auth/login", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ pin })
            });

            const data = await res.json();
            if (!res.ok) {
                throw new Error(data.detail || "رمز عبور اشتباه است.");
            }

            showToast("ورود با موفقیت انجام شد.", "success");
            showAppScreen();
            await initAuthenticatedApp();
        } catch (err) {
            errorBox.textContent = err.message;
            errorBox.classList.remove("hidden");
            if (window.UIEffects) window.UIEffects.triggerShake(inputPin);
        }
    });

    btnLogout.addEventListener("click", async () => {
        try {
            await fetch("/api/auth/logout", { method: "POST" });
        } catch {}
        showToast("با موفقیت از سیستم خارج شدید.", "info");
        showLoginScreen();
    });
}

async function checkAuth() {
    try {
        const res = await fetch("/api/auth/verify");
        const data = await res.json();
        return !!data.authenticated;
    } catch {
        return false;
    }
}

// ==============================================================================
// 3. TABS & NAVIGATION
// ==============================================================================

function setupTabs() {
    const tabs = document.querySelectorAll(".nav-tab");
    tabs.forEach(tab => {
        tab.addEventListener("click", () => {
            tabs.forEach(t => t.classList.remove("active"));
            document.querySelectorAll(".tab-pane").forEach(p => p.classList.remove("active"));

            tab.classList.add("active");
            const targetId = tab.dataset.tab;
            const targetPane = document.getElementById(targetId);
            if (targetPane) {
                targetPane.classList.add("active");
            }
            window.requestAnimationFrame(() => {
                if (window.UIEffects) window.UIEffects.syncIndicators();
            });

            // Lazy refresh
            if (targetId === "tabSchedule") loadSchedule();
            if (targetId === "tabCourses") loadCourses();
            if (targetId === "tabUpload") loadVoiceFiles();
            if (targetId === "tabBatch") loadBatchHub();
            if (targetId === "tabTranscripts") loadTranscriptsList();
            if (targetId === "tabLexicon") loadLexicon();
        });
    });
}

// ==============================================================================
// 4. GEO-GUARD & CLOUD BATCH STATUS
// ==============================================================================

async function checkSystemStatus() {
    const geoPill = document.getElementById("geoPill");
    const geoText = document.getElementById("geoText");
    const iranGeoAlert = document.getElementById("iranGeoAlert");
    const batchQueueText = document.getElementById("batchQueueText");

    try {
        const res = await apiFetch("/api/status");
        const data = await res.json();
        if (data.root_path && window.I18n && typeof window.I18n.setBasePath === "function") {
            window.I18n.setBasePath(data.root_path);
        }

        // Geo Status (preserve status-indicator class!)
        const geo = data.geo || {};
        geoPill.className = "status-indicator";

        if (geo.is_iran) {
            geoPill.classList.add("status-blocked");
            geoText.innerHTML = `${window.icon("shield-alert", "ui-icon-sm")}<span>${window.I18n ? window.I18n.t("geo_blocked") : "آی‌پی ایران (مسدود)"}</span>`;
            iranGeoAlert.classList.remove("hidden");
        } else if (geo.status === "disabled") {
            geoPill.classList.add("status-disabled");
            geoText.innerHTML = `${window.icon("globe", "ui-icon-sm")}<span>${window.I18n ? window.I18n.t("geo_disabled") : "اتصال مستقیم"}</span>`;
            iranGeoAlert.classList.add("hidden");
        } else if (geo.status === "ok") {
            geoPill.classList.add("status-ok");
            geoText.innerHTML = `${window.icon("shield-check", "ui-icon-sm")}<span>${window.I18n ? window.I18n.t("geo_ok") : "اتصال امن"} (${escapeHtml(geo.country || "")})</span>`;
            iranGeoAlert.classList.add("hidden");
        } else {
            geoPill.classList.add("status-checking");
            geoText.innerHTML = `${window.icon("alert-triangle", "ui-icon-sm")}<span>${window.I18n ? window.I18n.t("geo_checking") : "بررسی شبکه"}</span>`;
            iranGeoAlert.classList.add("hidden");
        }

        // Batch Queue Status
        const batchInfo = data.batch_jobs || {};
        if (batchInfo.pending > 0) {
            batchQueueText.textContent = `${toPersianDigits(batchInfo.pending)} پردازش در جریان`;
        } else {
            batchQueueText.textContent = "استعلام وضعیت ابری";
        }
    } catch {
        geoText.textContent = "خطا در بررسی سرور";
    }
}

document.getElementById("btnSyncBatch").addEventListener("click", async () => {
    showToast("در حال استعلام وضعیت از هوش مصنوعی گوگل...", "info");
    try {
        const res = await apiFetch("/api/batch/sync", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در استعلام وضعیت");
        const jobsObj = data.jobs || (data.result && data.result.jobs) || {};
        const jobKeys = Object.keys(jobsObj);
        const statusVal = data.status || (data.result && data.result.status);
        if (statusVal === "empty" || jobKeys.length === 0) {
            showToast("هیچ پردازش ابری فعالی در سرور گوگل ثبت نشده است. برای پردازش، ابتدا فایل‌ها را به صف اضافه کرده و دکمه 'شروع پردازش' را بزنید.", "warning");
        } else {
            showToast(`استعلام وضعیت با موفقیت انجام شد (${toPersianDigits(jobKeys.length)} پردازش ثبت شده).`, "success");
        }
        await loadSchedule();
        await loadVoiceFiles();
        await checkSystemStatus();
    } catch (err) {
        showToast(err.message, "danger");
    }
});

document.getElementById("btnRetryGeo").addEventListener("click", checkSystemStatus);

// ==============================================================================
// 5. WEEKLY SCHEDULE & ACCORDION (SCALABLE BY ACADEMIC WEEKS)
// ==============================================================================

function setupScheduleControls() {
    const searchInput = document.getElementById("inputSearchSchedule");
    const courseSelect = document.getElementById("selectScheduleCourseFilter");
    const btnToggleAll = document.getElementById("btnToggleAllWeeks");

    if (searchInput) {
        searchInput.addEventListener("input", (e) => {
            currentScheduleSearch = e.target.value.trim().toLowerCase();
            renderSessionsGrid(activeScheduleFilter);
        });
    }

    if (courseSelect) {
        courseSelect.addEventListener("change", (e) => {
            currentScheduleCourseFilter = e.target.value;
            renderSessionsGrid(activeScheduleFilter);
        });
    }

    const orderSelect = document.getElementById("selectScheduleOrder");
    if (orderSelect) {
        orderSelect.value = userSettings.schedule_order || "time_asc";
        orderSelect.addEventListener("change", (e) => {
            userSettings.schedule_order = e.target.value;
            saveUserSettings({ schedule_order: e.target.value });
            renderSessionsGrid(activeScheduleFilter);
        });
    }

    const groupSelect = document.getElementById("selectScheduleGroup");
    if (groupSelect) {
        groupSelect.value = userSettings.schedule_group || "day";
        groupSelect.addEventListener("change", (e) => {
            userSettings.schedule_group = e.target.value;
            saveUserSettings({ schedule_group: e.target.value });
            renderSessionsGrid(activeScheduleFilter);
        });
    }

    if (btnToggleAll) {
        btnToggleAll.onclick = () => {
            const groups = document.querySelectorAll(".schedule-week-group");
            if (groups.length === 0) return;
            const anyOpen = Array.from(groups).some(g => !g.classList.contains("collapsed"));
            groups.forEach(g => {
                if (anyOpen) {
                    g.classList.add("collapsed");
                } else {
                    g.classList.remove("collapsed");
                }
            });
            btnToggleAll.innerHTML = anyOpen
                ? `<span>باز کردن همه</span>${window.icon("chevron-down", "ui-icon-sm")}`
                : `<span>جمع کردن همه</span>${window.icon("chevron-up", "ui-icon-sm")}`;
        };
    }
}

async function loadSchedule(includeFarFuture = false) {
    const container = document.getElementById("sessionsContainer");
    const semesterBadge = document.getElementById("semesterNameBadge");

    try {
        const url = `/api/schedule?include_far_future=${includeFarFuture}&max_future_days=7`;
        const res = await apiFetch(url);
        const data = await res.json();
        currentScheduleData = data;

        if (data.semester && data.semester.name) {
            semesterBadge.textContent = data.semester.name;
        }

        setupFilterChips();
        renderSessionsGrid(activeScheduleFilter);
        const uploadSelect = document.getElementById("selectUploadCourse");
        if (uploadSelect && uploadSelect.value) {
            updateUploadSessionDropdown(uploadSelect.value);
        }
    } catch (err) {
        container.innerHTML = `<div class="error-msg">خطا در دریافت تقویم: ${err.message}</div>`;
    }
}
window.fetchSchedule = loadSchedule;

function setupFilterChips() {
    const chips = document.querySelectorAll(".filter-chip");
    chips.forEach(chip => {
        chip.replaceWith(chip.cloneNode(true));
    });

    const refreshedChips = document.querySelectorAll(".filter-chip");
    refreshedChips.forEach(chip => {
        chip.addEventListener("click", () => {
            refreshedChips.forEach(c => c.classList.remove("active"));
            chip.classList.add("active");
            activeScheduleFilter = chip.dataset.filter;
            if (window.UIEffects) window.UIEffects.syncIndicators();

            if (activeScheduleFilter === "all_semester") {
                loadSchedule(true);
            } else {
                renderSessionsGrid(activeScheduleFilter);
            }
        });
    });
    window.requestAnimationFrame(() => {
        if (window.UIEffects) window.UIEffects.syncIndicators();
    });
}

function renderSessionCardHtml(s) {
    let statusBadgeClass = "status-missing";
    let statusText = s.state;

    if (s.is_today) {
        statusBadgeClass = "status-upcoming";
        statusText = _tr("status_today", "جلسه امروز");
    } else if (s.is_future_week && !s.is_past) {
        statusBadgeClass = "status-upcoming";
        statusText = _tr("status_upcoming", "جلسه آینده");
    } else if (s.state === "Recorded & Transcribed") {
        statusBadgeClass = "status-transcribed";
        statusText = _tr("status_transcribed", "پیاده‌سازی شده");
    } else if (s.state === "Pending Processing") {
        statusBadgeClass = "status-pending";
        statusText = _tr("status_pending", "در انتظار پردازش");
    } else if (s.state === "Missing Recording") {
        statusBadgeClass = "status-missing";
        statusText = _tr("status_missing", "بدون صوت");
    } else if (s.state === "Cancelled / Off") {
        statusBadgeClass = "status-cancelled";
        statusText = _tr("status_cancelled", "تعطیل یا لغو");
    }

    const isCancelled = s.state === "Cancelled / Off";
    const linkedAudioCount = s.audio_files ? s.audio_files.length : 0;
    const hasAudio = linkedAudioCount > 0;

    // Render detailed audio indicator badges (Model & Date)
    let audioBadgesHtml = "";
    if (s.audio_details && s.audio_details.length > 0) {
        audioBadgesHtml = s.audio_details.map(ad => {
            if (ad.is_transcribed) {
                const modelStr = ad.model_display || ad.model || "Gemini";
                const dateStr = ad.completed_at_jalali ? toPersianDigits(ad.completed_at_jalali) : "";
                return `
                    <div class="audio-indicator-badge transcribed" title="پیاده‌سازی شده با مدل ${escapeHtml(modelStr)}">
                        ${window.icon("check-circle", "ui-icon-sm")}
                        <span class="ltr-mono" style="font-weight:600;">${escapeHtml(ad.filename)}</span>
                        <span style="opacity:0.85;">(${escapeHtml(modelStr)}${dateStr ? " · " + dateStr : ""})</span>
                    </div>
                `;
            } else {
                return `
                    <div class="audio-indicator-badge pending" title="فایل صوتی بارگذاری شده، هنوز پیاده‌سازی نشده است">
                        ${window.icon("clock", "ui-icon-sm")}
                        <span class="ltr-mono" style="font-weight:600;">${escapeHtml(ad.filename)}</span>
                        <span style="opacity:0.85;">(در انتظار پیاده‌سازی)</span>
                    </div>
                `;
            }
        }).join("");
    } else if (s.audio_files && s.audio_files.length > 0) {
        audioBadgesHtml = s.audio_files.map(af => {
            const tr = s.transcripts_ready ? s.transcripts_ready.find(t => t.audio_name === af) : null;
            if (tr) {
                const modelStr = tr.model_display || tr.model || "Gemini";
                const dateStr = tr.completed_at_jalali ? toPersianDigits(tr.completed_at_jalali) : "";
                return `
                    <div class="audio-indicator-badge transcribed">
                        ${window.icon("check-circle", "ui-icon-sm")}
                        <span class="ltr-mono" style="font-weight:600;">${escapeHtml(af)}</span>
                        <span style="opacity:0.85;">(${escapeHtml(modelStr)}${dateStr ? " · " + dateStr : ""})</span>
                    </div>
                `;
            } else {
                return `
                    <div class="audio-indicator-badge pending">
                        ${window.icon("clock", "ui-icon-sm")}
                        <span class="ltr-mono" style="font-weight:600;">${escapeHtml(af)}</span>
                        <span style="opacity:0.85;">(در انتظار پیاده‌سازی)</span>
                    </div>
                `;
            }
        }).join("");
    }

    let viewTranscriptBtn = "";
    if (s.can_delete_audio && s.transcripts_ready && s.transcripts_ready.length > 0) {
        const readyStem = s.transcripts_ready[0].stem;
        viewTranscriptBtn = `
            <button class="btn-secondary btn-sm" onclick="openTranscriptView('${escapeHtml(readyStem)}')">
                ${window.icon("file-text", "ui-icon-sm")}
                <span>مشاهده متن</span>
            </button>
        `;
    }

    return `
        <div class="session-card ${s.is_today ? 'is-today-card' : ''}" style="border-inline-start-color: ${s.course_color}">
            <div>
                <div class="session-meta-top">
                    <span class="session-course-title">${escapeHtml(s.course_title)}</span>
                    <span class="session-status ${statusBadgeClass}">${statusText}</span>
                </div>
                <div class="session-datetime tabular-nums">
                    ${window.icon("calendar", "ui-icon-sm")}
                    <span>${escapeHtml(s.display_date || s.jalali_formatted)} (${escapeHtml(s.day_name)}) | ${s.start_time} ${_tr("to_word", "تا")} ${s.end_time}${s.custom_label ? " · " + escapeHtml(s.custom_label) : ""}</span>
                </div>
                ${s.instructor ? `<div class="session-datetime">${window.icon("graduation-cap", "ui-icon-sm")}<span>${_tr("instructor_label", "مدرس")}: ${escapeHtml(s.instructor)}</span></div>` : ""}
                ${hasAudio ? `
                    <div class="session-audio-indicators" style="margin-top:8px; display:flex; flex-direction:column; gap:5px;">
                        ${audioBadgesHtml}
                    </div>
                ` : ""}
            </div>

            <div class="session-actions">
                <button class="btn-secondary btn-sm" onclick="openAttachSessionAudioModal('${escapeHtml(s.course_id)}', '${escapeHtml(s.jalali_date)}', '${escapeHtml(s.course_title)}', '${escapeHtml(s.session_key || "")}')">
                    ${window.icon("link", "ui-icon-sm")}
                    <span>${_tr("btn_attach_audio", "اتصال صوت")} (${toPersianDigits(linkedAudioCount)})</span>
                </button>
                <button class="btn-secondary btn-sm" onclick="toggleCancellation('${escapeHtml(s.course_id)}', '${escapeHtml(s.jalali_date)}', ${!isCancelled}, '${escapeHtml(s.session_key || "")}')">
                    ${isCancelled ? _tr("btn_activate_class", "فعال‌سازی") : _tr("btn_cancel_class", "لغو کلاس")}
                </button>
                ${viewTranscriptBtn}
            </div>
        </div>
    `;
}

function renderSessionsGrid(filter = "default") {
    const container = document.getElementById("sessionsContainer");
    if (!currentScheduleData || !currentScheduleData.sessions) {
        container.innerHTML = `<div class="placeholder-text">هیچ جلسه‌ای در تقویم تعریف نشده است.</div>`;
        return;
    }

    let sessions = [...currentScheduleData.sessions];

    // Filter by timing / state
    if (filter === "default") {
        sessions = sessions.filter(s => !s.is_far_future);
    } else if (filter === "future_week") {
        sessions = sessions.filter(s => s.is_future_week && !s.is_past);
    } else if (filter === "past") {
        sessions = sessions.filter(s => s.is_past);
    } else if (filter === "all_semester") {
        // Show all
    } else {
        sessions = sessions.filter(s => s.state === filter);
    }

    // Filter by specific course
    if (currentScheduleCourseFilter && currentScheduleCourseFilter !== "all") {
        sessions = sessions.filter(s => s.course_id === currentScheduleCourseFilter);
    }

    // Filter by search query
    if (currentScheduleSearch) {
        const q = currentScheduleSearch;
        sessions = sessions.filter(s =>
            (s.course_title && s.course_title.toLowerCase().includes(q)) ||
            (s.instructor && s.instructor.toLowerCase().includes(q)) ||
            (s.jalali_date && s.jalali_date.includes(q)) ||
            (s.jalali_formatted && s.jalali_formatted.includes(q))
        );
    }

    if (sessions.length === 0) {
        container.innerHTML = `<div class="placeholder-text">جلسه‌ای با این شرط یافت نشد.</div>`;
        return;
    }

    // Sort according to userSettings.schedule_order
    const orderMode = userSettings.schedule_order || "time_asc";
    sessions.sort((a, b) => {
        const dateA = a.jalali_date || "";
        const dateB = b.jalali_date || "";
        const cmp = orderMode === "time_desc" ? dateB.localeCompare(dateA) : dateA.localeCompare(dateB);
        if (cmp !== 0) return cmp;
        const timeA = a.start_time || "";
        const timeB = b.start_time || "";
        return orderMode === "time_desc" ? timeB.localeCompare(timeA) : timeA.localeCompare(timeB);
    });

    const groupMode = userSettings.schedule_group || "day";

    if (groupMode === "none") {
        container.innerHTML = `
            <div class="sessions-grid" style="grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 14px; width: 100%;">
                ${sessions.map(s => renderSessionCardHtml(s)).join("")}
            </div>
        `;
        return;
    }

    if (groupMode === "course") {
        const courseGroups = {};
        sessions.forEach(s => {
            const cid = s.course_id || "general";
            if (!courseGroups[cid]) {
                courseGroups[cid] = {
                    courseId: cid,
                    courseTitle: s.course_title || cid,
                    instructor: s.instructor || "",
                    color: s.course_color || "#3b82f6",
                    sessions: []
                };
            }
            courseGroups[cid].sessions.push(s);
        });

        const sortedCids = Object.keys(courseGroups).sort((a, b) =>
            courseGroups[a].courseTitle.localeCompare(courseGroups[b].courseTitle)
        );

        container.innerHTML = sortedCids.map((cid, idx) => {
            const grp = courseGroups[cid];
            const isCollapsed = currentScheduleSearch ? false : (idx >= 3);
            return `
                <div class="accordion-group schedule-week-group stagger-item ${isCollapsed ? 'collapsed' : ''}" style="--i:${idx}; margin-bottom:12px;">
                    <div class="accordion-header" onclick="toggleAccordion(this)">
                        <div class="accordion-title-wrap">
                            <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                            <span class="accordion-title" style="color: ${grp.color};">${escapeHtml(grp.courseTitle)}</span>
                            ${grp.instructor ? `<span class="session-status status-upcoming">مدرس: ${escapeHtml(grp.instructor)}</span>` : ''}
                        </div>
                        <div class="accordion-meta tabular-nums">
                            <span>${toPersianDigits(grp.sessions.length)} جلسه</span>
                        </div>
                    </div>
                    <div class="accordion-body">
                        <div class="accordion-body-inner">
                            <div class="sessions-grid" style="grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));">
                                ${grp.sessions.map(s => renderSessionCardHtml(s)).join("")}
                            </div>
                        </div>
                    </div>
                </div>
            `;
        }).join("");
        syncAccordionToggleBtn("btnToggleAllWeeks", ".schedule-week-group");
        return;
    }

    // Default: Group sessions by Academic Week (s.week_key)
    const weekGroups = {};
    sessions.forEach(s => {
        const wKey = s.week_key || "unknown_week";
        if (!weekGroups[wKey]) {
            weekGroups[wKey] = {
                weekKey: wKey,
                weekNumber: s.week_number || 1,
                weekLabel: s.week_label || `هفته ${wKey}`,
                isCurrentWeek: !!s.is_current_week,
                isNextWeek: !!s.is_next_week,
                sessions: []
            };
        }
        weekGroups[wKey].sessions.push(s);
    });

    const sortedWeekKeys = Object.keys(weekGroups);
    if (orderMode === "time_desc") {
        sortedWeekKeys.sort((a, b) => b.localeCompare(a));
    } else {
        sortedWeekKeys.sort((a, b) => a.localeCompare(b));
    }

    container.innerHTML = sortedWeekKeys.map((wKey, index) => {
        const group = weekGroups[wKey];
        const weekSessions = group.sessions;

        const totalCount = weekSessions.length;
        const missingCount = weekSessions.filter(s => s.state === "Missing Recording").length;
        const transcribedCount = weekSessions.filter(s => s.state === "Recorded & Transcribed").length;
        const pendingCount = weekSessions.filter(s => s.state === "Pending Processing").length;

        let isCollapsed = true;
        if (currentScheduleSearch || currentScheduleCourseFilter !== "all") {
            isCollapsed = false;
        } else if (group.isCurrentWeek || group.isNextWeek || index < 1) {
            isCollapsed = false;
        }

        let weekTagHtml = "";
        if (group.isCurrentWeek) {
            weekTagHtml = `<span class="session-status status-upcoming">هفته جاری</span>`;
        } else if (group.isNextWeek) {
            weekTagHtml = `<span class="session-status status-upcoming">هفته آینده</span>`;
        }

        const cardsHtml = weekSessions.map(s => renderSessionCardHtml(s)).join("");

        return `
            <div class="accordion-group schedule-week-group stagger-item ${group.isCurrentWeek ? 'is-current' : ''} ${isCollapsed ? 'collapsed' : ''}" style="--i:${index};">
                <div class="accordion-header" onclick="toggleAccordion(this)">
                    <div class="accordion-title-wrap">
                        <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                        <span class="accordion-title">${escapeHtml(group.weekLabel)}</span>
                        ${weekTagHtml}
                    </div>
                    <div class="accordion-meta tabular-nums">
                        <span>${toPersianDigits(totalCount)} جلسه</span>
                        ${transcribedCount > 0 ? ` · <span>${toPersianDigits(transcribedCount)} پیاده‌شده</span>` : ''}
                        ${missingCount > 0 ? ` · <span>${toPersianDigits(missingCount)} بدون صوت</span>` : ''}
                        ${pendingCount > 0 ? ` · <span>${toPersianDigits(pendingCount)} در انتظار</span>` : ''}
                    </div>
                </div>
                <div class="accordion-body">
                    <div class="accordion-body-inner">
                        <div class="sessions-grid" style="grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));">
                            ${cardsHtml}
                        </div>
                    </div>
                </div>
            </div>
        `;
    }).join("");
    syncAccordionToggleBtn("btnToggleAllWeeks", ".schedule-week-group");
}

function syncAccordionToggleBtn(buttonId, groupClass) {
    const btn = document.getElementById(buttonId);
    if (!btn) return;
    const groups = document.querySelectorAll(groupClass);
    if (groups.length === 0) return;
    const anyOpen = Array.from(groups).some(g => !g.classList.contains("collapsed"));
    btn.innerHTML = anyOpen
        ? `<span>جمع کردن همه</span>${window.icon("chevron-up", "ui-icon-sm")}`
        : `<span>باز کردن همه</span>${window.icon("chevron-down", "ui-icon-sm")}`;
}

window.toggleAccordion = function(headerEl) {
    const group = headerEl.closest(".accordion-group");
    if (group) {
        group.classList.toggle("collapsed");
        if (group.classList.contains("schedule-week-group")) {
            syncAccordionToggleBtn("btnToggleAllWeeks", ".schedule-week-group");
        } else if (group.classList.contains("voice-accordion-group")) {
            syncAccordionToggleBtn("btnToggleAllVoiceDateGroups", ".voice-accordion-group");
        }
    }
};

window.toggleCancellation = async function(courseId, dateJalali, isCancelled, sessionKey = "") {
    try {
        const res = await apiFetch("/api/schedule/override", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                course_id: courseId,
                date_jalali: dateJalali,
                session_key: sessionKey || undefined,
                is_cancelled: isCancelled,
                reason: isCancelled ? "Cancelled by user" : ""
            })
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || "Failed to update session status");
        }
        showToast(isCancelled ? _tr("status_cancelled", "جلسه لغو شد.") : _tr("btn_activate_class", "جلسه مجدداً فعال شد."), "success");
        await loadSchedule(activeScheduleFilter === "all_semester");
    } catch (err) {
        showToast(err.message, "danger");
    }
};

document.getElementById("btnRefreshSchedule").addEventListener("click", () => {
    loadSchedule(activeScheduleFilter === "all_semester");
});

// ==============================================================================
// 6. COURSE MANAGEMENT
// ==============================================================================

function setupCoursesListeners() {
    const btnOpenAdd = document.getElementById("btnOpenAddCourse");
    const modalCourse = document.getElementById("modalCourse");
    const btnCloseCourse = document.getElementById("btnCloseCourseModal");
    const btnCancelCourse = document.getElementById("btnCancelCourseModal");
    const btnAddSlotRow = document.getElementById("btnAddSlotRow");
    const formCourse = document.getElementById("formCourse");

    btnOpenAdd.addEventListener("click", () => openAddCourseModal());
    btnCloseCourse.addEventListener("click", () => modalCourse.classList.add("hidden"));
    btnCancelCourse.addEventListener("click", () => modalCourse.classList.add("hidden"));

    btnAddSlotRow.addEventListener("click", () => {
        const container = document.getElementById("slotsContainer");
        container.appendChild(createSlotRowElement({ day: 0, start_time: "08:00", end_time: "09:30" }));
    });

    document.querySelectorAll(".color-preset-dot").forEach(dot => {
        dot.addEventListener("click", () => {
            const color = dot.dataset.color;
            document.getElementById("inputCourseColor").value = color;
        });
    });

    // Course modal sub-tabs (Basic & Timing vs AI Knowledge & Prompts)
    document.querySelectorAll("[data-course-tab]").forEach(btn => {
        btn.addEventListener("click", () => {
            const target = btn.dataset.courseTab;
            document.querySelectorAll("[data-course-tab]").forEach(b => b.classList.toggle("active", b === btn));
            document.querySelectorAll("#modalCourse .modal-subpane").forEach(p => p.classList.toggle("active", p.id === target));
        });
    });

    const schedModeSel = document.getElementById("inputCourseScheduleMode");
    if (schedModeSel) {
        schedModeSel.addEventListener("change", () => {
            const parityRow = document.getElementById("courseParityRow");
            if (parityRow) parityRow.classList.toggle("hidden", schedModeSel.value !== "biweekly");
        });
    }

    const btnAddCustomDateRow = document.getElementById("btnAddCustomDateRow");
    if (btnAddCustomDateRow) {
        btnAddCustomDateRow.addEventListener("click", () => {
            const c = document.getElementById("customDatesContainer");
            if (c) c.appendChild(createCustomDateRowElement());
        });
    }

    formCourse.addEventListener("submit", async (e) => {
        e.preventDefault();
        const errorBox = document.getElementById("courseModalError");
        errorBox.classList.add("hidden");

        const mode = document.getElementById("inputCourseMode").value;
        const title = document.getElementById("inputCourseTitle").value.trim();
        const id = document.getElementById("inputCourseId").value.trim();
        const instructor = document.getElementById("inputCourseInstructor").value.trim();
        const color = document.getElementById("inputCourseColor").value;

        const schedule_mode = document.getElementById("inputCourseScheduleMode")?.value || "weekly";
        const start_date = document.getElementById("inputCourseStartDate")?.value.trim() || "";
        const end_date = document.getElementById("inputCourseEndDate")?.value.trim() || "";
        const week_parity = parseInt(document.getElementById("inputCourseWeekParity")?.value || "0", 10) || 0;

        const slotRows = document.querySelectorAll(".slot-row");
        const slots = [];
        slotRows.forEach(row => {
            const day = parseInt(row.querySelector(".slot-day").value, 10);
            const startTime = row.querySelector(".slot-start-time").value;
            const endTime = row.querySelector(".slot-end-time").value;
            if (startTime && endTime) {
                slots.push({ day, start_time: startTime, end_time: endTime });
            }
        });

        const custom_dates = [];
        document.querySelectorAll(".custom-date-row").forEach(row => {
            const dVal = row.querySelector(".cd-date")?.value.trim();
            const st = row.querySelector(".cd-start")?.value || "09:00";
            const et = row.querySelector(".cd-end")?.value || "10:30";
            const lbl = row.querySelector(".cd-label")?.value.trim() || "";
            if (dVal) custom_dates.push({ date: dVal, start_time: st, end_time: et, label: lbl });
        });

        const payload = {
            title,
            id,
            instructor,
            color,
            schedule_mode,
            start_date,
            end_date,
            week_parity,
            slots,
            custom_dates,
            language: document.getElementById("inputCourseLanguage")?.value || "en",
            description: document.getElementById("inputCourseDescription")?.value.trim() || "",
            aliases: document.getElementById("inputCourseAliases")?.value.trim() || "",
            filename_keywords: document.getElementById("inputCourseKeywords")?.value.trim() || "",
            base_lexicon: document.getElementById("inputCourseBaseLexicon")?.value.trim() || "",
            glossary: document.getElementById("inputCourseGlossary")?.value.trim() || "",
            custom_stage1_prompt: document.getElementById("inputCourseStage1Prompt")?.value.trim() || "",
            custom_stage2_prompt: document.getElementById("inputCourseStage2Prompt")?.value.trim() || ""
        };

        try {
            let res;
            if (mode === "add") {
                res = await apiFetch("/api/courses", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload)
                });
            } else {
                res = await apiFetch(`/api/courses/${encodeURIComponent(id)}`, {
                    method: "PUT",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify(payload)
                });
            }

            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "خطا در ذخیره درس");

            showToast(mode === "add" ? "درس جدید با موفقیت اضافه شد." : "اطلاعات درس به‌روزرسانی شد.", "success");
            modalCourse.classList.add("hidden");

            await loadCourses();
            await loadSchedule(activeScheduleFilter === "all_semester");
        } catch (err) {
            errorBox.textContent = err.message;
            errorBox.classList.remove("hidden");
        }
    });

    const modalDelete = document.getElementById("modalDeleteCourse");
    const btnCancelDelete = document.getElementById("btnCancelDeleteCourse");
    btnCancelDelete.addEventListener("click", () => modalDelete.classList.add("hidden"));
}

async function loadCourses() {
    const grid = document.getElementById("coursesGrid");
    try {
        const res = await apiFetch("/api/courses");
        const data = await res.json();
        currentCoursesData = data.courses || [];

        updateCourseDropdowns(currentCoursesData);

        if (currentCoursesData.length === 0) {
            grid.innerHTML = `<div class="placeholder-text">هیچ درسی تعریف نشده است. جهت شروع، دکمه «افزودن درس جدید» را لمس کنید.</div>`;
            return;
        }

        grid.innerHTML = currentCoursesData.map((c, idx) => {
            const slotsHtml = (c.slots || []).map(s => {
                const dayLabel = window.I18n ? window.I18n.getDayName(s.day) : ((PERSIAN_DAYS.find(d => d.id === s.day) || {}).name || `Day ${s.day}`);
                return `
                    <div class="course-slot-item tabular-nums">
                        <span>${window.icon("calendar", "ui-icon-sm")} ${escapeHtml(dayLabel)}</span>
                        <span class="slot-sep">|</span>
                        <span>${window.icon("clock", "ui-icon-sm")} ${s.start_time} ${_tr("to_word", "تا")} ${s.end_time}</span>
                    </div>
                `;
            }).join("");

            const modeKey = `mode_${c.schedule_mode || "weekly"}`;
            const modeLabel = _tr(modeKey, c.schedule_mode || "weekly");
            const dateRangePill = (c.start_date || c.end_date)
                ? `<span class="course-meta-pill ltr-mono">${escapeHtml(c.start_date || "...")} -> ${escapeHtml(c.end_date || "...")}</span>`
                : "";
            const modePill = (c.schedule_mode && c.schedule_mode !== "weekly")
                ? `<span class="course-meta-pill">${escapeHtml(modeLabel)}</span>`
                : "";
            const customCountPill = (c.custom_dates && c.custom_dates.length > 0)
                ? `<span class="course-meta-pill">+${toPersianDigits(c.custom_dates.length)} ${_tr("lbl_custom_dates", "custom")}</span>`
                : "";
            const metaPillsRow = (modePill || dateRangePill || customCountPill)
                ? `<div class="course-meta-pills">${modePill}${dateRangePill}${customCountPill}</div>`
                : "";

            return `
                <div class="course-card stagger-item" style="--i:${idx}; border-inline-start-color: ${c.color || '#3b82f6'};">
                    <div>
                        <div class="course-header">
                            <div>
                                <h3 class="course-title-text">${escapeHtml(c.title)}</h3>
                                <div class="course-instructor-text">${_tr("instructor_label", "استاد")}: ${escapeHtml(c.instructor || _tr("instructor_unset", "تعیین نشده"))}</div>
                            </div>
                            <span class="course-id-text ltr-mono">${escapeHtml(c.id)}</span>
                        </div>

                        ${metaPillsRow}

                        <div class="course-slots-list">
                            ${slotsHtml || `<span class="text-muted">${_tr("no_slots_set", "زمان‌بندی مشخص نشده")}</span>`}
                        </div>
                    </div>

                    <div class="course-actions">
                        <button class="btn-secondary btn-sm" onclick="openEditCourseModal('${escapeHtml(c.id)}')">
                            ${window.icon("edit", "ui-icon-sm")}
                            <span>${_tr("btn_edit_course", "ویرایش و زمان‌بندی")}</span>
                        </button>
                        <button class="btn-danger btn-sm" onclick="promptDeleteCourse('${escapeHtml(c.id)}', '${escapeHtml(c.title)}')">
                            ${window.icon("trash", "ui-icon-sm")}
                            <span>${_tr("btn_delete_course", "حذف درس")}</span>
                        </button>
                    </div>
                </div>
            `;
        }).join("");
    } catch (err) {
        grid.innerHTML = `<div class="error-msg">خطا در بارگذاری دروس: ${err.message}</div>`;
    }
}

function updateCourseDropdowns(courses) {
    const uploadSelect = document.getElementById("selectUploadCourse");
    const lexiconSelect = document.getElementById("selectLexiconCourse");
    const assignSelect = document.getElementById("selectAssignCourse");
    const schedCourseSelect = document.getElementById("selectScheduleCourseFilter");

    const optionsHtml = courses.map(c => `
        <option value="${c.id}">${escapeHtml(c.title)}</option>
    `).join("");

    if (uploadSelect) {
        const curVal = uploadSelect.value;
        uploadSelect.innerHTML = optionsHtml;
        if (curVal && courses.some(c => c.id === curVal)) {
            uploadSelect.value = curVal;
        }
    }

    if (lexiconSelect) {
        const curVal = lexiconSelect.value;
        lexiconSelect.innerHTML = optionsHtml;
        if (curVal && courses.some(c => c.id === curVal)) {
            lexiconSelect.value = curVal;
        }
    }

    if (assignSelect) {
        assignSelect.innerHTML = optionsHtml;
    }

    if (schedCourseSelect) {
        const curVal = schedCourseSelect.value;
        schedCourseSelect.innerHTML = `<option value="all">همه دروس</option>` + optionsHtml;
        if (curVal && (curVal === "all" || courses.some(c => c.id === curVal))) {
            schedCourseSelect.value = curVal;
        }
    }
    if (uploadSelect && uploadSelect.value) {
        updateUploadSessionDropdown(uploadSelect.value);
    }
}

function createSlotRowElement(slot = { day: 0, start_time: "08:00", end_time: "09:30" }) {
    const row = document.createElement("div");
    row.className = "slot-row";

    const dayOptions = [0, 1, 2, 3, 4, 5, 6].map(dId => {
        const dName = window.I18n ? window.I18n.getDayName(dId) : ((PERSIAN_DAYS.find(d => d.id === dId) || {}).name || `Day ${dId}`);
        return `<option value="${dId}" ${dId === slot.day ? "selected" : ""}>${escapeHtml(dName)}</option>`;
    }).join("");

    row.innerHTML = `
        <select class="slot-day form-control select-inline">
            ${dayOptions}
        </select>
        <span>${_tr("from_word", "از")}:</span>
        <input type="time" class="slot-start-time" value="${slot.start_time}" required>
        <span>${_tr("to_word", "تا")}:</span>
        <input type="time" class="slot-end-time" value="${slot.end_time}" required>
        <button type="button" class="btn-remove-slot" title="Remove" aria-label="Remove">${window.icon("x", "ui-icon-sm")}</button>
    `;

    row.querySelector(".btn-remove-slot").addEventListener("click", () => {
        row.remove();
    });

    return row;
}

function createCustomDateRowElement(cd = { date: "", start_time: "09:00", end_time: "10:30", label: "" }) {
    const row = document.createElement("div");
    row.className = "custom-date-row slot-row";
    row.innerHTML = `
        <input type="text" class="cd-date form-control form-control-sm ltr-mono" dir="ltr" value="${escapeHtml(cd.date || "")}" placeholder="2026-10-15 / 1405-07-23" style="width:140px;">
        <input type="time" class="cd-start" value="${escapeHtml(cd.start_time || "09:00")}">
        <input type="time" class="cd-end" value="${escapeHtml(cd.end_time || "10:30")}">
        <input type="text" class="cd-label form-control form-control-sm flex-1" value="${escapeHtml(cd.label || "")}" placeholder="Label (optional)">
        <button type="button" class="btn-remove-slot" title="Remove" aria-label="Remove">${window.icon("x", "ui-icon-sm")}</button>
    `;
    row.querySelector(".btn-remove-slot").addEventListener("click", () => row.remove());
    return row;
}

function resetCourseModalSubtabs() {
    document.querySelectorAll("[data-course-tab]").forEach((b) => {
        b.classList.toggle("active", b.dataset.courseTab === "coursePaneBasic");
    });
    document.querySelectorAll("#modalCourse .modal-subpane").forEach((p) => {
        p.classList.toggle("active", p.id === "coursePaneBasic");
    });
}

function openAddCourseModal() {
    const modal = document.getElementById("modalCourse");
    const title = document.getElementById("modalCourseTitle");
    const mode = document.getElementById("inputCourseMode");
    const errorBox = document.getElementById("courseModalError");
    const container = document.getElementById("slotsContainer");
    const cdContainer = document.getElementById("customDatesContainer");

    resetCourseModalSubtabs();
    errorBox.classList.add("hidden");
    title.textContent = window.I18n ? window.I18n.t("btn_add_course") : "افزودن درس جدید";
    mode.value = "add";

    document.getElementById("inputCourseTitle").value = "";
    document.getElementById("inputCourseId").value = "";
    document.getElementById("inputCourseId").removeAttribute("readonly");
    document.getElementById("inputCourseInstructor").value = "";
    document.getElementById("inputCourseColor").value = "#3b82f6";

    if (document.getElementById("inputCourseScheduleMode")) document.getElementById("inputCourseScheduleMode").value = "weekly";
    if (document.getElementById("inputCourseStartDate")) document.getElementById("inputCourseStartDate").value = "";
    if (document.getElementById("inputCourseEndDate")) document.getElementById("inputCourseEndDate").value = "";
    if (document.getElementById("inputCourseWeekParity")) document.getElementById("inputCourseWeekParity").value = "0";
    if (document.getElementById("courseParityRow")) document.getElementById("courseParityRow").classList.add("hidden");

    const defaultLang = (window.I18n && window.I18n.getLang()) || "en";
    if (document.getElementById("inputCourseLanguage")) document.getElementById("inputCourseLanguage").value = defaultLang;
    if (document.getElementById("inputCourseAliases")) document.getElementById("inputCourseAliases").value = "";
    if (document.getElementById("inputCourseDescription")) document.getElementById("inputCourseDescription").value = "";
    if (document.getElementById("inputCourseKeywords")) document.getElementById("inputCourseKeywords").value = "";
    if (document.getElementById("inputCourseBaseLexicon")) document.getElementById("inputCourseBaseLexicon").value = "";
    if (document.getElementById("inputCourseGlossary")) document.getElementById("inputCourseGlossary").value = "";
    if (document.getElementById("inputCourseStage1Prompt")) document.getElementById("inputCourseStage1Prompt").value = "";
    if (document.getElementById("inputCourseStage2Prompt")) document.getElementById("inputCourseStage2Prompt").value = "";

    container.innerHTML = "";
    container.appendChild(createSlotRowElement({ day: 0, start_time: "08:00", end_time: "09:30" }));
    if (cdContainer) cdContainer.innerHTML = "";

    modal.classList.remove("hidden");
    document.getElementById("inputCourseTitle").focus();
}

window.openEditCourseModal = function(courseId) {
    const course = currentCoursesData.find(c => c.id === courseId);
    if (!course) return;

    const modal = document.getElementById("modalCourse");
    const title = document.getElementById("modalCourseTitle");
    const mode = document.getElementById("inputCourseMode");
    const errorBox = document.getElementById("courseModalError");
    const container = document.getElementById("slotsContainer");
    const cdContainer = document.getElementById("customDatesContainer");

    resetCourseModalSubtabs();
    errorBox.classList.add("hidden");
    title.textContent = `${course.title}`;
    mode.value = "edit";

    document.getElementById("inputCourseTitle").value = course.title;
    document.getElementById("inputCourseId").value = course.id;
    document.getElementById("inputCourseId").setAttribute("readonly", "true");
    document.getElementById("inputCourseInstructor").value = course.instructor || "";
    document.getElementById("inputCourseColor").value = course.color || "#3b82f6";

    const sm = course.schedule_mode || "weekly";
    if (document.getElementById("inputCourseScheduleMode")) document.getElementById("inputCourseScheduleMode").value = sm;
    if (document.getElementById("inputCourseStartDate")) document.getElementById("inputCourseStartDate").value = course.start_date || "";
    if (document.getElementById("inputCourseEndDate")) document.getElementById("inputCourseEndDate").value = course.end_date || "";
    if (document.getElementById("inputCourseWeekParity")) document.getElementById("inputCourseWeekParity").value = String(course.week_parity || 0);
    if (document.getElementById("courseParityRow")) document.getElementById("courseParityRow").classList.toggle("hidden", sm !== "biweekly");

    if (document.getElementById("inputCourseLanguage")) document.getElementById("inputCourseLanguage").value = course.language || ((window.I18n && window.I18n.getLang()) || "en");
    if (document.getElementById("inputCourseAliases")) document.getElementById("inputCourseAliases").value = Array.isArray(course.aliases) ? course.aliases.join(", ") : "";
    if (document.getElementById("inputCourseDescription")) document.getElementById("inputCourseDescription").value = course.description || "";
    if (document.getElementById("inputCourseKeywords")) document.getElementById("inputCourseKeywords").value = Array.isArray(course.filename_keywords) ? course.filename_keywords.join(", ") : "";
    if (document.getElementById("inputCourseBaseLexicon")) document.getElementById("inputCourseBaseLexicon").value = Array.isArray(course.base_lexicon) ? course.base_lexicon.join(", ") : "";
    if (document.getElementById("inputCourseGlossary")) document.getElementById("inputCourseGlossary").value = course.glossary || "";
    if (document.getElementById("inputCourseStage1Prompt")) document.getElementById("inputCourseStage1Prompt").value = course.custom_stage1_prompt || "";
    if (document.getElementById("inputCourseStage2Prompt")) document.getElementById("inputCourseStage2Prompt").value = course.custom_stage2_prompt || "";

    container.innerHTML = "";
    if (course.slots && course.slots.length > 0) {
        course.slots.forEach(s => {
            container.appendChild(createSlotRowElement(s));
        });
    }
    if (cdContainer) {
        cdContainer.innerHTML = "";
        (course.custom_dates || []).forEach(cd => {
            cdContainer.appendChild(createCustomDateRowElement(cd));
        });
    }

    modal.classList.remove("hidden");
};

window.promptDeleteCourse = function(courseId, courseTitle) {
    const modal = document.getElementById("modalDeleteCourse");
    const confirmText = document.getElementById("deleteCourseConfirmText");
    const btnConfirm = document.getElementById("btnConfirmDeleteCourse");

    confirmText.textContent = `آیا از حذف درس «${courseTitle}» اطمینان دارید؟ تمام جلسات این درس از تقویم هفتگی حذف خواهند شد.`;

    btnConfirm.onclick = async () => {
        try {
            const res = await apiFetch(`/api/courses/${encodeURIComponent(courseId)}`, {
                method: "DELETE"
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "حذف درس با خطا مواجه شد.");

            modal.classList.add("hidden");
            showToast(`درس «${courseTitle}» با موفقیت حذف شد.`, "success");
            await loadCourses();
            await loadSchedule(activeScheduleFilter === "all_semester");
        } catch (err) {
            showToast(err.message, "danger");
        }
    };

    modal.classList.remove("hidden");
};

// ==============================================================================
// 7. ASSIGN VOICE MODAL (FROM VOICE/ LIST)
// ==============================================================================

function setupAssignVoiceListeners() {
    const modal = document.getElementById("modalAssignVoice");
    const btnClose = document.getElementById("btnCloseAssignVoiceModal");
    const btnCancel = document.getElementById("btnCancelAssignVoiceModal");
    const courseSelect = document.getElementById("selectAssignCourse");
    const sessionSelect = document.getElementById("selectAssignSession");
    const customDateInput = document.getElementById("inputAssignCustomDate");
    const form = document.getElementById("formAssignVoice");
    const btnUnlink = document.getElementById("btnUnlinkVoiceFile");

    btnClose.addEventListener("click", () => modal.classList.add("hidden"));
    btnCancel.addEventListener("click", () => modal.classList.add("hidden"));

    courseSelect.addEventListener("change", () => {
        populateAssignSessionDropdown(courseSelect.value);
    });

    sessionSelect.addEventListener("change", () => {
        if (sessionSelect.value && sessionSelect.value !== "custom") {
            customDateInput.value = sessionSelect.value;
        }
    });

    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const errorBox = document.getElementById("assignVoiceModalError");
        errorBox.classList.add("hidden");

        const filename = document.getElementById("inputAssignVoiceFilename").value;
        const courseId = courseSelect.value;
        let dateJalali = customDateInput.value.trim() || sessionSelect.value;

        if (!courseId || !dateJalali || dateJalali === "custom") {
            errorBox.textContent = "لطفاً درس و جلسه مربوطه را انتخاب نمایید.";
            errorBox.classList.remove("hidden");
            return;
        }

        try {
            const res = await apiFetch("/api/sessions/link", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    course_id: courseId,
                    date_jalali: dateJalali,
                    audio_files: [filename]
                })
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "خطا در اتصال فایل به جلسه");

            modal.classList.add("hidden");
            showToast(`فایل «${filename}» به جلسه ${dateJalali} متصل شد.`, "success");
            await loadVoiceFiles();
            await loadSchedule(activeScheduleFilter === "all_semester");
        } catch (err) {
            errorBox.textContent = err.message;
            errorBox.classList.remove("hidden");
        }
    });

    btnUnlink.addEventListener("click", async () => {
        const filename = document.getElementById("inputAssignVoiceFilename").value;
        const fileObj = currentVoiceFiles.find(f => f.name === filename);
        const assigned = fileObj && fileObj.assigned_to && fileObj.assigned_to.length > 0 ? fileObj.assigned_to[0] : null;

        if (!assigned) return;

        if (!confirm(`آیا از لغو اتصال فایل «${filename}» از جلسه ${assigned.course_title} (${assigned.date_jalali}) اطمینان دارید؟`)) {
            return;
        }

        try {
            const res = await apiFetch("/api/sessions/unlink", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    course_id: assigned.course_id,
                    date_jalali: assigned.date_jalali,
                    audio_file: filename
                })
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "خطا در لغو اتصال");

            modal.classList.add("hidden");
            showToast(`اتصال فایل «${filename}» با موفقیت لغو شد.`, "info");
            await loadVoiceFiles();
            await loadSchedule(activeScheduleFilter === "all_semester");
        } catch (err) {
            showToast(err.message, "danger");
        }
    });
}

window.openAssignVoiceModal = function(filename) {
    const modal = document.getElementById("modalAssignVoice");
    const displayFilename = document.getElementById("displayAssignVoiceFilename");
    const inputFilename = document.getElementById("inputAssignVoiceFilename");
    const currentAssignmentText = document.getElementById("currentVoiceAssignmentText");
    const courseSelect = document.getElementById("selectAssignCourse");
    const btnUnlink = document.getElementById("btnUnlinkVoiceFile");
    const errorBox = document.getElementById("assignVoiceModalError");

    errorBox.classList.add("hidden");
    inputFilename.value = filename;
    displayFilename.textContent = filename;

    courseSelect.innerHTML = currentCoursesData.map(c => `
        <option value="${c.id}">${escapeHtml(c.title)}</option>
    `).join("");

    const fileObj = currentVoiceFiles.find(f => f.name === filename);
    const assigned = fileObj && fileObj.assigned_to && fileObj.assigned_to.length > 0
        ? fileObj.assigned_to[0]
        : null;

    if (assigned) {
        currentAssignmentText.textContent = `متصل به: ${assigned.course_title} (تاریخ شمسی: ${assigned.date_jalali})`;
        currentAssignmentText.style.color = "var(--success)";
        btnUnlink.classList.remove("hidden");
        courseSelect.value = assigned.course_id;
        populateAssignSessionDropdown(assigned.course_id, assigned.date_jalali);
    } else {
        currentAssignmentText.textContent = "در حال حاضر به هیچ جلسه‌ای متصل نیست.";
        currentAssignmentText.style.color = "var(--text-secondary)";
        btnUnlink.classList.add("hidden");
        if (currentCoursesData.length > 0) {
            populateAssignSessionDropdown(currentCoursesData[0].id);
        }
    }

    modal.classList.remove("hidden");
};

function populateAssignSessionDropdown(courseId, selectedDate = null) {
    const sessionSelect = document.getElementById("selectAssignSession");
    const customDateInput = document.getElementById("inputAssignCustomDate");

    if (!currentScheduleData || !currentScheduleData.sessions) {
        sessionSelect.innerHTML = `<option value="custom">ورود دستی تاریخ</option>`;
        return;
    }

    const sessions = currentScheduleData.sessions.filter(s => s.course_id === courseId);
    if (sessions.length === 0) {
        sessionSelect.innerHTML = `<option value="custom">هیچ جلسه‌ای یافت نشد (ورود تاریخ دستی)</option>`;
        customDateInput.value = "";
        return;
    }

    sessionSelect.innerHTML = sessions.map(s => {
        let badge = "";
        if (s.state === "Missing Recording") badge = " [بدون صوت]";
        else if (s.state === "Recorded & Transcribed") badge = " [پیاده‌سازی شده]";
        else if (s.is_today) badge = " [امروز]";
        else if (s.is_future_week && !s.is_past) badge = " [هفته آینده]";

        return `<option value="${s.jalali_date}" ${s.jalali_date === selectedDate ? "selected" : ""}>
            ${s.jalali_formatted} (${s.day_name}) | ${s.start_time}-${s.end_time}${badge}
        </option>`;
    }).join("") + `<option value="custom" ${selectedDate && !sessions.some(s => s.jalali_date === selectedDate) ? "selected" : ""}>تاریخ دلخواه دیگر...</option>`;

    if (selectedDate) {
        customDateInput.value = selectedDate;
    } else if (sessions.length > 0) {
        customDateInput.value = sessions[0].jalali_date;
    }
}

// ==============================================================================
// 8. ATTACH AUDIO MODAL (FROM SCHEDULE SESSION CARD)
// ==============================================================================

function setupAttachSessionListeners() {
    const modal = document.getElementById("modalAttachSessionAudio");
    const btnClose = document.getElementById("btnCloseAttachSessionModal");
    const btnCancel = document.getElementById("btnCancelAttachSessionModal");
    const btnSave = document.getElementById("btnSaveSessionAttachments");
    const searchInput = document.getElementById("inputSearchAttachVoice");

    btnClose.addEventListener("click", () => modal.classList.add("hidden"));
    btnCancel.addEventListener("click", () => modal.classList.add("hidden"));

    if (searchInput) {
        searchInput.addEventListener("input", (e) => {
            const q = e.target.value.toLowerCase();
            document.querySelectorAll(".voice-check-item").forEach(item => {
                const name = item.querySelector(".voice-check-filename").textContent.toLowerCase();
                item.style.display = name.includes(q) ? "" : "none";
            });
        });
    }

    btnSave.addEventListener("click", async () => {
        const courseId = document.getElementById("inputAttachSessionCourseId").value;
        const dateJalali = document.getElementById("inputAttachSessionDate").value;
        const sessionKey = document.getElementById("inputAttachSessionDate").dataset.sessionKey || "";

        const checkboxes = document.querySelectorAll(".checkbox-session-voice:checked");
        const selectedFilenames = Array.from(checkboxes).map(cb => cb.value);

        try {
            const res = await apiFetch("/api/sessions/link", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    course_id: courseId,
                    date_jalali: dateJalali,
                    session_key: sessionKey || undefined,
                    audio_files: selectedFilenames,
                    replace: true
                })
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "Failed to save session audio links");

            modal.classList.add("hidden");
            showToast(_tr("saved_ok", "فایل‌های صوتی جلسه با موفقیت ذخیره شدند."), "success");
            await loadSchedule(activeScheduleFilter === "all_semester");
            await loadVoiceFiles();
        } catch (err) {
            showToast(err.message, "danger");
        }
    });
}

window.openAttachSessionAudioModal = function(courseId, dateJalali, courseTitle, sessionKey = "") {
    const modal = document.getElementById("modalAttachSessionAudio");
    const titleEl = document.getElementById("displayAttachSessionTitle");
    const datetimeEl = document.getElementById("displayAttachSessionDatetime");
    const attachedListEl = document.getElementById("currentSessionAttachedList");
    const checklistEl = document.getElementById("voiceFilesChecklist");
    const searchInput = document.getElementById("inputSearchAttachVoice");

    if (searchInput) searchInput.value = "";
    document.getElementById("inputAttachSessionCourseId").value = courseId;
    const dateInput = document.getElementById("inputAttachSessionDate");
    dateInput.value = dateJalali;
    dateInput.dataset.sessionKey = sessionKey || "";

    const session = currentScheduleData && currentScheduleData.sessions
        ? currentScheduleData.sessions.find(s => (sessionKey && s.session_key === sessionKey) || (s.course_id === courseId && s.jalali_date === dateJalali))
        : null;

    titleEl.textContent = courseTitle;
    datetimeEl.textContent = session
        ? `${session.display_date || session.jalali_formatted} (${session.day_name}) | ${session.start_time} - ${session.end_time}`
        : `${dateJalali}`;

    const linkedFiles = session && session.audio_files ? session.audio_files : [];

    if (linkedFiles.length === 0) {
        attachedListEl.innerHTML = `<span class="text-muted">${_tr("filter_missing", "No audio linked yet.")}</span>`;
    } else {
        attachedListEl.innerHTML = linkedFiles.map(f => `
            <span class="attached-file-chip">
                <span>${escapeHtml(f)}</span>
                <button type="button" class="btn-chip-remove" title="Unlink" onclick="unlinkAudioFromSessionDirect('${escapeHtml(courseId)}', '${escapeHtml(dateJalali)}', '${escapeHtml(f)}', '${escapeHtml(sessionKey || "")}')">&times;</button>
            </span>
        `).join("");
    }

    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        checklistEl.innerHTML = `<div class="placeholder-text">پوشه Voice خالی است. برای اتصال صوت، ابتدا فایل‌های صوتی را در پوشه Voice قرار دهید یا بارگذاری کنید.</div>`;
    } else {
        checklistEl.innerHTML = currentVoiceFiles.map(f => {
            const isChecked = linkedFiles.includes(f.name);
            const otherAssignment = (f.assigned_to || []).find(a => !(a.course_id === courseId && a.date_jalali === dateJalali));
            const note = otherAssignment ? `<span class="text-muted"> (متصل به ${escapeHtml(otherAssignment.course_title)})</span>` : "";

            return `
                <label class="voice-check-item">
                    <input type="checkbox" class="checkbox-session-voice" value="${escapeHtml(f.name)}" ${isChecked ? "checked" : ""}>
                    <div class="voice-check-item-info">
                        <span class="voice-check-filename">${window.icon("file-audio", "ui-icon-sm")} <span class="ltr-mono">${escapeHtml(f.name)}</span> ${note}</span>
                        <span class="voice-check-meta">${f.size_mb} MB | تاریخ ایجاد: ${f.modified.split("T")[0]}</span>
                    </div>
                </label>
            `;
        }).join("");
    }

    modal.classList.remove("hidden");
};

window.unlinkAudioFromSessionDirect = async function(courseId, dateJalali, audioFile, sessionKey = "") {
    try {
        const res = await apiFetch("/api/sessions/unlink", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                course_id: courseId,
                date_jalali: dateJalali,
                session_key: sessionKey || undefined,
                audio_file: audioFile
            })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "Failed to unlink audio");

        showToast(`Unlinked "${audioFile}".`, "info");
        await loadSchedule(activeScheduleFilter === "all_semester");
        await loadVoiceFiles();

        const modal = document.getElementById("modalAttachSessionAudio");
        if (!modal.classList.contains("hidden")) {
            const courseTitle = document.getElementById("displayAttachSessionTitle").textContent;
            openAttachSessionAudioModal(courseId, dateJalali, courseTitle, sessionKey);
        }
    } catch (err) {
        showToast(err.message, "danger");
    }
};

// ==============================================================================
// 9. CHUNKED MOBILE AUDIO UPLOAD & DROPZONE
// ==============================================================================

function setupDropzone() {
    const dropzone = document.getElementById("dropzone");
    const fileInput = document.getElementById("fileInput");
    const courseSelect = document.getElementById("selectUploadCourse");
    const sessionSelect = document.getElementById("selectUploadSession");
    const inputDate = document.getElementById("inputUploadDate");

    initUploadDrawerUI();

    dropzone.addEventListener("click", () => fileInput.click());

    dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.classList.add("dragover");
    });

    dropzone.addEventListener("dragleave", () => {
        dropzone.classList.remove("dragover");
    });

    dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.classList.remove("dragover");
        if (e.dataTransfer.files && e.dataTransfer.files.length > 0) {
            handleFileUploads(Array.from(e.dataTransfer.files));
        }
    });

    fileInput.addEventListener("change", () => {
        if (fileInput.files && fileInput.files.length > 0) {
            handleFileUploads(Array.from(fileInput.files));
        }
    });

    courseSelect.addEventListener("change", () => {
        updateUploadSessionDropdown(courseSelect.value);
    });

    sessionSelect.addEventListener("change", () => {
        if (sessionSelect.value && sessionSelect.value !== "custom") {
            inputDate.value = sessionSelect.value;
        }
    });

    inputDate.value = "1405-08-16";
}

function updateUploadSessionDropdown(courseId) {
    const sessionSelect = document.getElementById("selectUploadSession");
    const inputDate = document.getElementById("inputUploadDate");
    if (!sessionSelect) return;

    if (!currentScheduleData || !currentScheduleData.sessions) {
        sessionSelect.innerHTML = `<option value="custom">تاریخ دستی</option>`;
        return;
    }

    const sessions = currentScheduleData.sessions.filter(s => s.course_id === courseId);
    if (sessions.length === 0) {
        sessionSelect.innerHTML = `<option value="custom">جلسه‌ای تعریف نشده (ورود دستی تاریخ)</option>`;
        return;
    }

    sessionSelect.innerHTML = sessions.map(s => {
        let badge = "";
        if (s.state === "Missing Recording") badge = " [بدون صوت]";
        else if (s.state === "Recorded & Transcribed") badge = " [پیاده‌سازی شده]";
        else if (s.is_today) badge = " [امروز]";
        return `<option value="${s.jalali_date}">${s.jalali_formatted} (${s.day_name}) | ${s.start_time}-${s.end_time}${badge}</option>`;
    }).join("") + `<option value="custom">تاریخ دلخواه دیگر...</option>`;

    if (inputDate && sessions.length > 0) {
        inputDate.value = sessions[0].jalali_date;
    }
}

function initUploadDrawerUI() {
    if (typeof UploadManager === "undefined") return;
    UploadManager.init({ isMobile: false });

    const drawer = document.getElementById("uploadDrawer");
    const pill = document.getElementById("uploadDrawerPill");
    const panel = document.getElementById("uploadDrawerPanel");
    const btnExpand = document.getElementById("btnExpandUploadDrawer");
    const btnMinimize = document.getElementById("btnMinimizeUploadDrawer");
    const btnClose = document.getElementById("btnCloseUploadDrawer");
    const btnClear = document.getElementById("btnClearCompletedUploads");
    const btnConcurrency = document.getElementById("btnToggleConcurrency");
    const listContainer = document.getElementById("uploadDrawerList");

    if (btnExpand) {
        btnExpand.addEventListener("click", () => {
            pill.classList.add("hidden");
            panel.classList.remove("hidden");
        });
    }

    if (pill) {
        pill.addEventListener("click", (e) => {
            if (e.target !== btnExpand) {
                pill.classList.add("hidden");
                panel.classList.remove("hidden");
            }
        });
    }

    if (btnMinimize) {
        btnMinimize.addEventListener("click", () => {
            panel.classList.add("hidden");
            pill.classList.remove("hidden");
        });
    }

    if (btnClose) {
        btnClose.addEventListener("click", () => {
            drawer.classList.add("hidden");
        });
    }

    if (btnClear) {
        btnClear.addEventListener("click", () => {
            UploadManager.clearCompleted();
        });
    }

    if (btnConcurrency) {
        btnConcurrency.addEventListener("click", () => {
            const nextLimit = UploadManager.concurrencyLimit === 2 ? 3 : 2;
            UploadManager.setConcurrency(nextLimit);
            btnConcurrency.textContent = `همزمانی: ${toPersianDigits(nextLimit)} فایل`;
            showToast(`سقف همزمانی بارگذاری به ${toPersianDigits(nextLimit)} فایل تغییر یافت.`, "info");
        });
    }

    if (listContainer) {
        listContainer.addEventListener("click", (e) => {
            const cancelBtn = e.target.closest(".btn-task-cancel");
            if (cancelBtn) {
                const taskId = cancelBtn.getAttribute("data-id");
                if (taskId) UploadManager.cancelTask(taskId);
                return;
            }
            const retryBtn = e.target.closest(".btn-task-retry");
            if (retryBtn) {
                const taskId = retryBtn.getAttribute("data-id");
                if (taskId) UploadManager.retryTask(taskId);
                return;
            }
        });
    }

    UploadManager.subscribe((snapshot) => {
        renderUploadDrawer(snapshot);
    });
}

function renderUploadDrawer(snapshot) {
    const drawer = document.getElementById("uploadDrawer");
    const pill = document.getElementById("uploadDrawerPill");
    const panel = document.getElementById("uploadDrawerPanel");
    const pillText = document.getElementById("uploadPillText");
    const summaryText = document.getElementById("uploadDrawerSummary");
    const closeBtn = document.getElementById("btnCloseUploadDrawer");
    const listContainer = document.getElementById("uploadDrawerList");
    const btnConcurrency = document.getElementById("btnToggleConcurrency");

    if (!drawer) return;

    if (snapshot.total === 0) {
        drawer.classList.add("hidden");
        return;
    }

    drawer.classList.remove("hidden");

    if (btnConcurrency) {
        btnConcurrency.textContent = `همزمانی: ${toPersianDigits(snapshot.concurrencyLimit)} فایل`;
    }

    // Summary Text
    let summary = "";
    if (snapshot.uploading > 0) {
        summary = `${toPersianDigits(snapshot.uploading)} در حال ارسال • ${toPersianDigits(snapshot.queued)} در صف (${toPersianDigits(snapshot.overallPct)}٪)`;
    } else if (snapshot.queued > 0) {
        summary = `${toPersianDigits(snapshot.queued)} در انتظار شروع`;
    } else if (snapshot.error > 0) {
        summary = `${toPersianDigits(snapshot.error)} فایل با خطا مواجه شد`;
    } else {
        summary = `تمامی ${toPersianDigits(snapshot.completed)} فایل بارگذاری شدند`;
    }

    if (summaryText) summaryText.textContent = summary;
    if (pillText) pillText.textContent = summary;

    if (closeBtn) {
        if (snapshot.hasActive) {
            closeBtn.classList.add("hidden");
        } else {
            closeBtn.classList.remove("hidden");
        }
    }

    if (!listContainer) return;

    listContainer.innerHTML = snapshot.tasks.map(t => {
        let statusBadge = "";
        let progressBarClass = "";
        let actionBtn = "";

        if (t.status === "queued") {
            statusBadge = `<span class="upload-task-badge badge-queued">در صف</span>`;
            actionBtn = `<button type="button" class="btn-task-action btn-task-cancel" data-id="${t.id}">لغو</button>`;
        } else if (t.status === "uploading") {
            statusBadge = `<span class="upload-task-badge badge-uploading">${toPersianDigits(t.progressPct)}٪</span>`;
            actionBtn = `<button type="button" class="btn-task-action btn-task-cancel" data-id="${t.id}">لغو</button>`;
        } else if (t.status === "completed") {
            statusBadge = `<span class="upload-task-badge badge-completed">تکمیل شد</span>`;
            progressBarClass = "bar-completed";
        } else if (t.status === "error") {
            statusBadge = `<span class="upload-task-badge badge-error">خطا</span>`;
            progressBarClass = "bar-error";
            actionBtn = `<button type="button" class="btn-task-action btn-task-retry" data-id="${t.id}">تلاش مجدد</button>`;
        } else if (t.status === "cancelled") {
            statusBadge = `<span class="upload-task-badge badge-cancelled">لغو شده</span>`;
            actionBtn = `<button type="button" class="btn-task-action btn-task-retry" data-id="${t.id}">شروع مجدد</button>`;
        }

        const courseTag = t.courseName || t.courseId ? `<span>${window.icon("book", "ui-icon-sm")} ${escapeHtml(t.courseName || t.courseId)}</span>` : "";
        const dateTag = t.sessionDate ? `<span class="tabular-nums">${window.icon("calendar", "ui-icon-sm")} ${toPersianDigits(t.sessionDate)}</span>` : "";

        let speedText = "";
        if (t.status === "uploading" && t.speedBytesSec > 0) {
            speedText = `${UploadManager.formatSpeed(t.speedBytesSec)} • ${UploadManager.formatEta(t.etaSeconds)}`;
        } else if (t.errorMsg) {
            speedText = `<span style="color:var(--danger);">${t.errorMsg}</span>`;
        }

        return `
            <div class="upload-task-item status-${t.status}">
                <div class="upload-task-row-top">
                    <span class="upload-task-filename" title="${t.filename}">${t.filename}</span>
                    ${statusBadge}
                </div>
                <div class="upload-task-meta">
                    <span>${toPersianDigits(t.sizeMb)} MB</span>
                    ${courseTag}
                    ${dateTag}
                </div>
                <div class="upload-task-progress-wrap">
                    <div class="upload-task-progress-bar ${progressBarClass}" style="width: ${t.progressPct}%"></div>
                </div>
                <div class="upload-task-row-actions">
                    <span class="upload-task-speed">${speedText}</span>
                    <div>${actionBtn}</div>
                </div>
            </div>
        `;
    }).join("");
}

function handleFileUploads(files) {
    if (!files || files.length === 0) return;
    const courseSelect = document.getElementById("selectUploadCourse");
    const sessionSelect = document.getElementById("selectUploadSession");
    const inputDate = document.getElementById("inputUploadDate");
    const fileInput = document.getElementById("fileInput");

    const courseId = courseSelect ? courseSelect.value : "";
    const courseName = courseSelect && courseSelect.selectedIndex >= 0 ? courseSelect.options[courseSelect.selectedIndex].text : "";
    let dateJalali = inputDate ? inputDate.value.trim() : "";
    if (!dateJalali && sessionSelect && sessionSelect.value && sessionSelect.value !== "custom") {
        dateJalali = sessionSelect.value;
    }

    if (fileInput) {
        fileInput.value = ""; // Immediately free the input for next selections!
    }

    if (typeof UploadManager !== "undefined") {
        const enqueued = UploadManager.enqueue(files, {
            courseId: courseId,
            courseName: courseName,
            sessionDate: dateJalali
        });

        if (enqueued > 0) {
            showToast(`${toPersianDigits(enqueued)} فایل به صف بارگذاری افزوده شد.`, "info");
            const panel = document.getElementById("uploadDrawerPanel");
            const pill = document.getElementById("uploadDrawerPill");
            if (panel && pill) {
                pill.classList.add("hidden");
                panel.classList.remove("hidden");
            }
        }
    }
}

// ==============================================================================
// 10. VOICE REPOSITORY & ACCORDION (SCALABLE BY DATE GROUPS FOR +200 FILES)
// ==============================================================================

function setupVoiceControls() {
    const searchInput = document.getElementById("inputSearchVoice");
    const chips = document.querySelectorAll("[data-voice-filter]");
    const btnToggleAll = document.getElementById("btnToggleAllVoiceDateGroups");

    if (searchInput) {
        searchInput.addEventListener("input", (e) => {
            currentVoiceSearch = e.target.value.trim().toLowerCase();
            renderVoiceFilesList();
        });
    }

    chips.forEach(chip => {
        chip.addEventListener("click", () => {
            chips.forEach(c => c.classList.remove("active"));
            chip.classList.add("active");
            currentVoiceFilter = chip.dataset.voiceFilter;
            if (window.UIEffects) window.UIEffects.syncIndicators();
            renderVoiceFilesList();
        });
    });

    const orderSelect = document.getElementById("selectVoiceOrder");
    if (orderSelect) {
        orderSelect.value = userSettings.voice_order || "date_desc";
        orderSelect.addEventListener("change", (e) => {
            userSettings.voice_order = e.target.value;
            saveUserSettings({ voice_order: e.target.value });
            renderVoiceFilesList();
        });
    }

    const groupSelect = document.getElementById("selectVoiceGroup");
    if (groupSelect) {
        groupSelect.value = userSettings.voice_group || "date";
        groupSelect.addEventListener("change", (e) => {
            userSettings.voice_group = e.target.value;
            saveUserSettings({ voice_group: e.target.value });
            renderVoiceFilesList();
        });
    }

    if (btnToggleAll) {
        btnToggleAll.onclick = () => {
            const groups = document.querySelectorAll(".voice-accordion-group");
            if (groups.length === 0) return;
            const anyOpen = Array.from(groups).some(g => !g.classList.contains("collapsed"));
            groups.forEach(g => {
                if (anyOpen) {
                    g.classList.add("collapsed");
                } else {
                    g.classList.remove("collapsed");
                }
            });
            btnToggleAll.innerHTML = anyOpen
                ? `<span>باز کردن همه</span>${window.icon("chevron-down", "ui-icon-sm")}`
                : `<span>جمع کردن همه</span>${window.icon("chevron-up", "ui-icon-sm")}`;
        };
    }
}

async function loadVoiceFiles() {
    const list = document.getElementById("voiceFilesList");
    try {
        const res = await apiFetch("/api/voice/files");
        const data = await res.json();
        currentVoiceFiles = data.files || [];
        renderVoiceFilesList();
    } catch (e) {
        list.innerHTML = `<div class="error-msg">خطا در بارگذاری فایل‌های صوتی: ${e.message}</div>`;
    }
}
window.fetchVoiceFiles = loadVoiceFiles;

function renderVoiceFileItemHtml(f) {
    const assigned = f.assigned_to || [];
    let assignmentHtml = "";
    if (assigned.length > 0) {
        const assignedText = assigned.map(a => `${escapeHtml(a.course_title)} (${a.date_jalali})`).join("، ");
        assignmentHtml = `<span class="voice-assignment-text">متصل به: ${assignedText}</span>`;
    } else {
        assignmentHtml = `<span class="voice-unassigned-text">بدون اتصال به جلسه</span>`;
    }

    let transBadgeHtml = "";
    if (f.is_transcribed) {
        const modelStr = f.model_display || f.model || "Gemini";
        const dtStr = f.completed_at_jalali ? toPersianDigits(f.completed_at_jalali) : "";
        transBadgeHtml = `
            <div class="audio-indicator-badge transcribed" title="پیاده‌سازی شده با مدل ${escapeHtml(modelStr)}">
                ${window.icon("check-circle", "ui-icon-sm")}
                <span>پیاده‌سازی شده · مدل: ${escapeHtml(modelStr)}${dtStr ? " · " + dtStr : ""}</span>
            </div>
        `;
    } else {
        transBadgeHtml = `
            <div class="audio-indicator-badge pending" title="آماده برای ارسال به صف پردازش">
                ${window.icon("clock", "ui-icon-sm")}
                <span>در انتظار پیاده‌سازی</span>
            </div>
        `;
    }

    const inQueue = batchQueue.includes(f.name);
    const queueBtnText = inQueue
        ? `${window.icon("check", "ui-icon-sm")}<span>در صف</span>`
        : `${window.icon("plus", "ui-icon-sm")}<span>افزودن به صف</span>`;
    const queueBtnClass = inQueue ? "btn-secondary btn-sm btn-toggle-queue btn-in-queue" : "btn-secondary btn-sm btn-toggle-queue";
    const encName = encodeURIComponent(f.name);

    const viewTransBtn = f.is_transcribed ? `
        <button class="btn-secondary btn-sm" onclick="openTranscriptView('${escapeHtml(f.stem)}')">
            مشاهده متن
        </button>
    ` : "";

    return `
        <div class="voice-file-item ${inQueue ? 'is-queued' : ''}">
            <div class="voice-file-info">
                <div class="voice-file-name">${escapeHtml(f.name)}</div>
                <div class="voice-file-meta">${f.size_mb} MB | ${f.modified.split("T")[0]}</div>
                ${assignmentHtml}
                <div class="voice-transcription-info">
                    ${transBadgeHtml}
                </div>
            </div>
            <div class="voice-file-actions">
                ${viewTransBtn}
                <button type="button" class="${queueBtnClass}" data-filename="${encName}" onclick="handleQueueBtnClick(this)">
                    ${queueBtnText}
                </button>
                <button class="btn-secondary btn-sm" data-filename="${encName}" onclick="openAssignVoiceModal(decodeURIComponent(this.dataset.filename))">
                    تخصیص به جلسه
                </button>
                <button class="btn-secondary btn-sm" title="حذف فایل صوتی" data-filename="${encName}" onclick="deleteAudioFile(decodeURIComponent(this.dataset.filename))">
                    حذف
                </button>
            </div>
        </div>
    `;
}

function renderVoiceFilesList() {
    const list = document.getElementById("voiceFilesList");
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        list.innerHTML = `<div class="placeholder-text">پوشه Voice خالی است. فایلی در این پوشه قرار دهید یا آپلود کنید.</div>`;
        return;
    }

    let files = [...currentVoiceFiles];

    // Filter by search query
    if (currentVoiceSearch) {
        const q = currentVoiceSearch;
        files = files.filter(f => f.name.toLowerCase().includes(q));
    }

    // Filter by assignment
    if (currentVoiceFilter === "unassigned") {
        files = files.filter(f => !f.assigned_to || f.assigned_to.length === 0);
    } else if (currentVoiceFilter === "assigned") {
        files = files.filter(f => f.assigned_to && f.assigned_to.length > 0);
    }

    if (files.length === 0) {
        list.innerHTML = `<div class="placeholder-text">هیچ فایلی با این فیلتر یا جستجو یافت نشد.</div>`;
        return;
    }

    // Sort according to userSettings.voice_order
    const orderMode = userSettings.voice_order || "date_desc";
    files.sort((a, b) => {
        if (orderMode === "date_desc") {
            return (b.modified || "").localeCompare(a.modified || "");
        } else if (orderMode === "date_asc") {
            return (a.modified || "").localeCompare(b.modified || "");
        } else if (orderMode === "title_asc") {
            return (a.name || "").localeCompare(b.name || "");
        } else if (orderMode === "size_desc") {
            return (b.size_bytes || (b.size_mb * 1024 * 1024) || 0) - (a.size_bytes || (a.size_mb * 1024 * 1024) || 0);
        }
        return 0;
    });

    const groupMode = userSettings.voice_group || "date";

    if (groupMode === "none") {
        list.innerHTML = `
            <div class="voice-flat-list" style="display:flex; flex-direction:column; gap:6px;">
                ${files.map(f => renderVoiceFileItemHtml(f)).join("")}
            </div>
        `;
        return;
    }

    if (groupMode === "status") {
        const transFiles = files.filter(f => f.is_transcribed);
        const pendingFiles = files.filter(f => !f.is_transcribed);

        let html = "";
        if (pendingFiles.length > 0) {
            html += `
                <div class="accordion-group voice-accordion-group">
                    <div class="accordion-header" onclick="toggleAccordion(this)">
                        <div class="accordion-title-wrap">
                            <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                            <span class="accordion-title" style="color:var(--warning);">${window.icon("clock", "ui-icon-sm")} فایل‌های در انتظار پیاده‌سازی</span>
                        </div>
                        <div class="accordion-meta tabular-nums">
                            <span>${toPersianDigits(pendingFiles.length)} فایل</span>
                        </div>
                    </div>
                    <div class="accordion-body">
                        <div class="accordion-body-inner">
                            ${pendingFiles.map(f => renderVoiceFileItemHtml(f)).join("")}
                        </div>
                    </div>
                </div>
            `;
        }
        if (transFiles.length > 0) {
            html += `
                <div class="accordion-group voice-accordion-group">
                    <div class="accordion-header" onclick="toggleAccordion(this)">
                        <div class="accordion-title-wrap">
                            <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                            <span class="accordion-title" style="color:var(--success);">${window.icon("check-circle", "ui-icon-sm")} فایل‌های پیاده‌سازی شده</span>
                        </div>
                        <div class="accordion-meta tabular-nums">
                            <span>${toPersianDigits(transFiles.length)} فایل</span>
                        </div>
                    </div>
                    <div class="accordion-body">
                        <div class="accordion-body-inner">
                            ${transFiles.map(f => renderVoiceFileItemHtml(f)).join("")}
                        </div>
                    </div>
                </div>
            `;
        }
        list.innerHTML = html;
        syncAccordionToggleBtn("btnToggleAllVoiceDateGroups", ".voice-accordion-group");
        return;
    }

    if (groupMode === "course") {
        const courseGroups = {};
        files.forEach(f => {
            const courseName = (f.assigned_to && f.assigned_to.length > 0) ? f.assigned_to[0].course_title : "بدون اتصال به درس";
            if (!courseGroups[courseName]) courseGroups[courseName] = [];
            courseGroups[courseName].push(f);
        });

        const sortedNames = Object.keys(courseGroups).sort((a, b) => a.localeCompare(b));
        list.innerHTML = sortedNames.map((cName, idx) => {
            const grpFiles = courseGroups[cName];
            return `
                <div class="accordion-group voice-accordion-group ${idx >= 4 ? 'collapsed' : ''}">
                    <div class="accordion-header" onclick="toggleAccordion(this)">
                        <div class="accordion-title-wrap">
                            <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                            <span class="accordion-title">${window.icon("book", "ui-icon-sm")} ${escapeHtml(cName)}</span>
                        </div>
                        <div class="accordion-meta tabular-nums">
                            <span>${toPersianDigits(grpFiles.length)} فایل</span>
                        </div>
                    </div>
                    <div class="accordion-body">
                        <div class="accordion-body-inner">
                            ${grpFiles.map(f => renderVoiceFileItemHtml(f)).join("")}
                        </div>
                    </div>
                </div>
            `;
        }).join("");
        syncAccordionToggleBtn("btnToggleAllVoiceDateGroups", ".voice-accordion-group");
        return;
    }

    // Default: Group files by date (modified_jalali or modified_date)
    const groups = {};
    files.forEach(f => {
        const dateKey = f.modified_jalali || f.modified.split("T")[0];
        if (!groups[dateKey]) {
            groups[dateKey] = {
                dateKey: dateKey,
                formatted: f.modified_jalali_formatted || dateKey,
                dayName: f.modified_day_name || "",
                files: []
            };
        }
        groups[dateKey].files.push(f);
    });

    const sortedDateKeys = Object.keys(groups);
    if (orderMode === "date_asc") {
        sortedDateKeys.sort((a, b) => a.localeCompare(b));
    } else {
        sortedDateKeys.sort((a, b) => b.localeCompare(a));
    }

    list.innerHTML = sortedDateKeys.map((dateKey, index) => {
        const group = groups[dateKey];
        const count = group.files.length;
        const totalSize = group.files.reduce((acc, cur) => acc + (cur.size_mb || 0), 0).toFixed(1);
        const unassignedCount = group.files.filter(f => !f.assigned_to || f.assigned_to.length === 0).length;

        const isCollapsed = currentVoiceSearch ? false : (index >= 2);

        let unassignedBadge = "";
        if (unassignedCount > 0) {
            unassignedBadge = ` · <span style="color: var(--warning);">${unassignedCount} بدون اتصال</span>`;
        }

        const filesHtml = group.files.map(f => renderVoiceFileItemHtml(f)).join("");

        return `
            <div class="accordion-group voice-accordion-group ${isCollapsed ? 'collapsed' : ''}" data-date-group="${dateKey}">
                <div class="accordion-header" onclick="toggleAccordion(this)">
                    <div class="accordion-title-wrap">
                        <span class="accordion-chevron">${window.icon("chevron-down", "ui-icon-sm")}</span>
                        <span class="accordion-title">${group.formatted} (${group.dayName})</span>
                    </div>
                    <div class="accordion-meta tabular-nums">
                        <span>${toPersianDigits(count)} فایل</span> · <span>${totalSize} مگابایت</span>
                        ${unassignedBadge}
                    </div>
                </div>
                <div class="accordion-body">
                    <div class="accordion-body-inner">
                        ${filesHtml}
                    </div>
                </div>
            </div>
        `;
    }).join("");
    syncAccordionToggleBtn("btnToggleAllVoiceDateGroups", ".voice-accordion-group");
}

window.deleteAudioFile = async function(filename) {
    if (!confirm(`آیا از انتقال فایل صوتی "${filename}" به سطل بازیافت اطمینان دارید؟`)) {
        return;
    }
    try {
        const res = await apiFetch(`/api/audio/${encodeURIComponent(filename)}`, {
            method: "DELETE"
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "حذف فایل ناموفق بود.");
        showToast(`فایل "${filename}" به سطل زباله منتقل شد.`, "success");
        await loadVoiceFiles();
        await loadSchedule(activeScheduleFilter === "all_semester");
    } catch (err) {
        showToast(err.message, "danger");
    }
};

const btnBatchSubmitEl = document.getElementById("btnBatchSubmit");
if (btnBatchSubmitEl) {
    btnBatchSubmitEl.addEventListener("click", () => {
        if (batchQueue.length === 0 && currentVoiceFiles && currentVoiceFiles.length > 0) {
            currentVoiceFiles.forEach(f => {
                if (!batchQueue.includes(f.name)) batchQueue.push(f.name);
            });
            saveBatchQueue();
            renderBatchQueue();
        }
        const tabBatch = document.querySelector('[data-tab="tabBatch"]');
        if (tabBatch) tabBatch.click();
    });
}

// ==============================================================================
// 11. TRANSCRIPTS & SUBTITLES VIEWER
// ==============================================================================

function setupTranscripts() {
    const searchInContent = document.getElementById("inputSearchTranscript");
    if (searchInContent) {
        searchInContent.addEventListener("input", (e) => {
            const query = e.target.value.toLowerCase();
            const contentDiv = document.getElementById("transcriptContent");
            const lines = contentDiv.querySelectorAll(".transcript-line");
            lines.forEach(line => {
                if (line.textContent.toLowerCase().includes(query)) {
                    line.style.display = "";
                } else {
                    line.style.display = "none";
                }
            });
        });
    }

    const searchInList = document.getElementById("inputSearchTranscriptsList");
    if (searchInList) {
        searchInList.addEventListener("input", (e) => {
            currentTranscriptsSearch = e.target.value.trim().toLowerCase();
            renderTranscriptsList();
        });
    }

    const orderSelect = document.getElementById("selectTranscriptsOrder");
    if (orderSelect) {
        orderSelect.value = userSettings.transcripts_order || "date_desc";
        orderSelect.addEventListener("change", (e) => {
            userSettings.transcripts_order = e.target.value;
            saveUserSettings({ transcripts_order: e.target.value });
            renderTranscriptsList();
        });
    }

    const groupSelect = document.getElementById("selectTranscriptsGroup");
    if (groupSelect) {
        groupSelect.value = userSettings.transcripts_group || "course";
        groupSelect.addEventListener("change", (e) => {
            userSettings.transcripts_group = e.target.value;
            saveUserSettings({ transcripts_group: e.target.value });
            renderTranscriptsList();
        });
    }

    const btnRefresh = document.getElementById("btnRefreshTranscripts");
    if (btnRefresh) {
        btnRefresh.addEventListener("click", () => {
            showToast("در حال به‌روزرسانی لیست متن‌ها...", "info");
            loadTranscriptsList();
        });
    }

    const btnCopy = document.getElementById("btnCopyTranscript");
    if (btnCopy) {
        btnCopy.addEventListener("click", () => {
            const content = document.getElementById("transcriptContent").innerText;
            navigator.clipboard.writeText(content);
            showToast("متن جلسه کپی شد.", "success");
        });
    }
}

async function loadTranscriptsList() {
    const list = document.getElementById("transcriptsList");
    if (!list) return;
    try {
        const res = await apiFetch("/api/transcripts");
        const data = await res.json();
        currentTranscripts = data.transcripts || [];
        renderTranscriptsList();
    } catch (e) {
        list.innerHTML = `<div class="error-msg">خطا در بارگذاری متن‌ها: ${e.message}</div>`;
    }
}

function renderTranscriptsList() {
    const list = document.getElementById("transcriptsList");
    if (!list) return;

    if (!currentTranscripts || currentTranscripts.length === 0) {
        list.innerHTML = `<div class="placeholder-text">هیچ متن پیاده‌سازی‌شده‌ای یافت نشد.</div>`;
        return;
    }

    let items = [...currentTranscripts];

    if (currentTranscriptsSearch) {
        const q = currentTranscriptsSearch;
        items = items.filter(t =>
            (t.title && t.title.toLowerCase().includes(q)) ||
            (t.stem && t.stem.toLowerCase().includes(q)) ||
            (t.course_name && t.course_name.toLowerCase().includes(q)) ||
            (t.model && t.model.toLowerCase().includes(q))
        );
    }

    if (items.length === 0) {
        list.innerHTML = `<div class="placeholder-text">جلسه‌ای با این مشخصات یافت نشد.</div>`;
        return;
    }

    const orderMode = userSettings.transcripts_order || "date_desc";
    items.sort((a, b) => {
        if (orderMode === "date_desc") {
            return (b.completed_at || "").localeCompare(a.completed_at || "");
        } else if (orderMode === "date_asc") {
            return (a.completed_at || "").localeCompare(b.completed_at || "");
        } else if (orderMode === "title_asc") {
            return (a.title || a.stem).localeCompare(b.title || b.stem);
        } else if (orderMode === "title_desc") {
            return (b.title || b.stem).localeCompare(a.title || a.stem);
        } else if (orderMode === "words_desc") {
            return (b.word_count || 0) - (a.word_count || 0);
        }
        return 0;
    });

    const groupMode = userSettings.transcripts_group || "course";

    const renderCardHtml = (t) => {
        const isActive = t.stem === currentActiveTranscriptStem;
        const color = t.course_color || "#3B82F6";
        const modelDisplay = t.model_display || t.model || "Gemini";
        const dateDisplay = t.completed_at_jalali_date ? toPersianDigits(t.completed_at_jalali_date) : "";
        const wordsDisplay = toPersianDigits((t.word_count || 0).toLocaleString());
        const audioBadge = t.has_audio ?
            `<span class="transcript-card-chip chip-audio-present" title="فایل صوتی کلاس در پوشه Voice موجود است">${window.icon("volume-2", "ui-icon-sm")} صوت موجود</span>` :
            `<span class="transcript-card-chip chip-audio-archived" title="فایل صوتی به سطل بازیافت منتقل شده است">${window.icon("trash", "ui-icon-sm")} صوت بایگانی</span>`;

        return `
            <button class="transcript-card-btn ${isActive ? 'active' : ''}" style="border-inline-start-color: ${color};" onclick="openTranscriptView('${escapeHtml(t.stem)}')">
                <div class="transcript-card-top">
                    <span class="transcript-card-title" title="${escapeHtml(t.title || t.stem)}">${escapeHtml(t.title || t.stem)}</span>
                    <span class="transcript-card-course">${escapeHtml(t.course_name || '')}</span>
                </div>
                <div class="transcript-card-chips tabular-nums">
                    <span class="transcript-card-chip" title="مدل هوش مصنوعی">${window.icon("cpu", "ui-icon-sm")} ${escapeHtml(modelDisplay)}</span>
                    ${dateDisplay ? `<span class="transcript-card-chip" title="تاریخ پیاده‌سازی">${window.icon("calendar", "ui-icon-sm")} ${dateDisplay}</span>` : ''}
                    <span class="transcript-card-chip" title="تعداد کلمات">${window.icon("file-text", "ui-icon-sm")} ${wordsDisplay} کلمه</span>
                    ${audioBadge}
                </div>
            </button>
        `;
    };

    if (groupMode === "none") {
        list.innerHTML = items.map(t => renderCardHtml(t)).join("");
    } else {
        const groups = {};
        items.forEach(t => {
            let key = "عمومی / آزاد";
            if (groupMode === "course") {
                key = t.course_name || "عمومی / آزاد";
            } else if (groupMode === "date") {
                key = t.completed_at_jalali_date || "بدون تاریخ";
            } else if (groupMode === "model") {
                key = t.model_display || t.model || "هوش مصنوعی";
            }
            if (!groups[key]) groups[key] = [];
            groups[key].push(t);
        });

        const groupKeys = Object.keys(groups);
        if (groupMode === "date") {
            groupKeys.sort((a, b) => b.localeCompare(a));
        } else {
            groupKeys.sort((a, b) => a.localeCompare(b));
        }

        list.innerHTML = groupKeys.map(k => `
            <div class="transcript-group-wrapper" style="margin-bottom:8px;">
                <div class="transcript-group-header">
                    <span>${escapeHtml(k)}</span>
                    <span style="font-weight:normal; font-size:10.5px; opacity:0.8;">${toPersianDigits(groups[k].length)} جلسه</span>
                </div>
                <div class="transcript-group-items" style="display:flex; flex-direction:column; gap:4px; margin-top:4px;">
                    ${groups[k].map(t => renderCardHtml(t)).join("")}
                </div>
            </div>
        `).join("");
    }
}

window.openTranscriptView = async function(stem) {
    if (!stem) return;
    const cleanStem = stem.replace(/\.[^/.]+$/, "");
    currentActiveTranscriptStem = cleanStem;

    const transcriptsTab = document.querySelector('[data-tab="tabTranscripts"]');
    if (transcriptsTab) transcriptsTab.click();

    renderTranscriptsList();

    const titleEl = document.getElementById("currentTranscriptTitle");
    const courseEl = document.getElementById("currentTranscriptCourse");
    const contentDiv = document.getElementById("transcriptContent");
    const metaDetailsRow = document.getElementById("transcriptMetaDetails");
    const modelBadge = document.getElementById("currentTranscriptModelBadge");
    const dateBadge = document.getElementById("currentTranscriptDateBadge");
    const wordsBadge = document.getElementById("currentTranscriptWordsBadge");
    const audioBadge = document.getElementById("currentTranscriptAudioBadge");
    const audioContainer = document.getElementById("transcriptAudioPlayerContainer");
    const audioElement = document.getElementById("transcriptAudioElement");
    const playerFilename = document.getElementById("playerAudioFilename");

    titleEl.textContent = cleanStem;
    if (courseEl) courseEl.textContent = "";
    contentDiv.innerHTML = `<div class="loading-spinner">در حال بارگذاری متن و متادیتا...</div>`;
    if (metaDetailsRow) metaDetailsRow.classList.add("hidden");
    if (audioContainer) audioContainer.classList.add("hidden");
    if (audioElement) {
        audioElement.pause();
        audioElement.removeAttribute("src");
    }

    try {
        const res = await apiFetch(`/api/transcripts/${encodeURIComponent(cleanStem)}`);
        const data = await res.json();

        if (!data.has_transcript) {
            contentDiv.innerHTML = `<div class="placeholder-text">پیاده‌سازی برای این جلسه هنوز تکمیل نشده است.</div>`;
            return;
        }

        const found = currentTranscripts.find(t => t.stem === cleanStem);
        titleEl.textContent = (found && found.title) ? found.title : cleanStem;
        if (courseEl) {
            courseEl.textContent = data.course_name || (found ? found.course_name : "");
            if (data.course_color) courseEl.style.color = data.course_color;
        }

        const meta = data.metadata || {};
        if (metaDetailsRow) {
            metaDetailsRow.classList.remove("hidden");
            if (modelBadge) {
                const modelDisplay = meta.model_display || meta.model || "Gemini";
                modelBadge.innerHTML = `${window.icon("cpu", "ui-icon-sm")}<span>مدل: ${escapeHtml(modelDisplay)}</span>`;
            }
            if (dateBadge) {
                const dtStr = meta.completed_at_jalali ? toPersianDigits(meta.completed_at_jalali) : "";
                dateBadge.innerHTML = `${window.icon("calendar", "ui-icon-sm")}<span class="tabular-nums">تاریخ: ${dtStr}</span>`;
            }
            if (wordsBadge) {
                const wCount = meta.word_count || 0;
                wordsBadge.innerHTML = `${window.icon("file-text", "ui-icon-sm")}<span class="tabular-nums">${toPersianDigits(wCount.toLocaleString())} کلمه</span>`;
            }
            if (audioBadge) {
                if (data.has_audio) {
                    audioBadge.className = "transcript-badge badge-audio";
                    audioBadge.innerHTML = `${window.icon("volume-2", "ui-icon-sm")}<span>صوت موجود</span>`;
                } else {
                    audioBadge.className = "transcript-badge badge-audio audio-missing";
                    audioBadge.innerHTML = `${window.icon("trash", "ui-icon-sm")}<span>صوت بایگانی/حذف‌شده</span>`;
                }
            }
        }

        if (data.has_audio && data.audio_filename && audioContainer && audioElement) {
            audioContainer.classList.remove("hidden");
            if (playerFilename) playerFilename.textContent = data.audio_filename;
            audioElement.src = `/api/audio/${encodeURIComponent(data.audio_filename)}`;
        }

        const renderTranscriptBody = (textStr) => {
            const lines = String(textStr || "").split("\n");
            const formatted = lines.map(line =>
                escapeHtml(line).replace(/\[(\d{1,2}:\d{2}:\d{2})\]/g, '<span class="timestamp-time">[$1]</span>')
            );
            contentDiv.innerHTML = formatted.map(l => `<div class="transcript-line">${l}</div>`).join("");
        };

        renderTranscriptBody(data.raw_text);

        const switcher = document.getElementById("transcriptViewSwitcher");
        const btnRawMode = document.getElementById("btnTranscriptModeRaw");
        const btnPolishedMode = document.getElementById("btnTranscriptModePolished");
        const btnDlNotes = document.getElementById("btnDownloadNotes");

        if (switcher && btnRawMode && btnPolishedMode) {
            if (data.has_polished_notes && data.polished_notes) {
                switcher.classList.remove("hidden");
                btnRawMode.classList.add("active");
                btnPolishedMode.classList.remove("active");
                btnRawMode.onclick = () => {
                    btnRawMode.classList.add("active");
                    btnPolishedMode.classList.remove("active");
                    renderTranscriptBody(data.raw_text);
                };
                btnPolishedMode.onclick = () => {
                    btnPolishedMode.classList.add("active");
                    btnRawMode.classList.remove("active");
                    renderTranscriptBody(data.polished_notes);
                };
            } else {
                switcher.classList.add("hidden");
            }
        }

        if (btnDlNotes) {
            if (data.has_polished_notes && data.polished_notes) {
                btnDlNotes.classList.remove("hidden");
                btnDlNotes.onclick = () => {
                    const blob = new Blob([data.polished_notes], { type: "text/markdown;charset=utf-8" });
                    const url = URL.createObjectURL(blob);
                    const a = document.createElement("a");
                    a.href = url;
                    a.download = `${cleanStem}_notes.md`;
                    a.click();
                };
            } else {
                btnDlNotes.classList.add("hidden");
            }
        }

        const btnTxt = document.getElementById("btnDownloadTxt");
        if (btnTxt) {
            btnTxt.onclick = () => {
                const blob = new Blob([data.raw_text], { type: "text/plain;charset=utf-8" });
                const url = URL.createObjectURL(blob);
                const a = document.createElement("a");
                a.href = url;
                a.download = `${cleanStem}_raw.txt`;
                a.click();
            };
        }

        const btnSrt = document.getElementById("btnDownloadSrt");
        if (btnSrt) {
            btnSrt.onclick = () => {
                const blob = new Blob([data.srt_text || ""], { type: "text/plain;charset=utf-8" });
                const url = URL.createObjectURL(blob);
                const a = document.createElement("a");
                a.href = url;
                a.download = `${cleanStem}.srt`;
                a.click();
            };
        }

    } catch (e) {
        contentDiv.innerHTML = `<div class="error-msg">خطا در بارگذاری متن: ${e.message}</div>`;
    }
};

// ==============================================================================
// 12. LEXICON & STUDENT NOTE FEEDBACK
// ==============================================================================

function setupLexicon() {
    const courseSelect = document.getElementById("selectLexiconCourse");
    courseSelect.addEventListener("change", loadLexicon);

    document.getElementById("btnAddTerm").addEventListener("click", async () => {
        const course = courseSelect.value;
        const input = document.getElementById("inputNewTerm");
        const term = input.value.trim();
        if (!term) return;

        try {
            await apiFetch(`/api/lexicon/${encodeURIComponent(course)}`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ new_term: term })
            });
            input.value = "";
            showToast(`واژه '${term}' به واژگان تخصصی اضافه شد.`, "success");
            loadLexicon();
        } catch (e) {
            showToast("خطا در افزودن واژه.", "danger");
        }
    });

    document.getElementById("btnExtractFeedback").addEventListener("click", async () => {
        const stem = document.getElementById("selectFeedbackStem").value;
        const notes = document.getElementById("textareaStudentNotes").value.trim();
        const course = courseSelect.value;

        if (!notes) {
            showToast("لطفاً متن جزوه خود را وارد کنید.", "warning");
            return;
        }

        showToast("در حال مقایسه و استخراج اصطلاحات...", "info");
        try {
            const res = await apiFetch("/api/feedback/extract", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ stem, course_id: course, student_notes: notes })
            });
            const data = await res.json();
            renderFeedbackCandidates(data.candidates || []);
        } catch (e) {
            showToast(e.message, "danger");
        }
    });
}

async function loadLexicon() {
    const course = document.getElementById("selectLexiconCourse").value;
    if (!course) return;

    const tagCloud = document.getElementById("baseLexiconTags");
    const rulesTable = document.getElementById("phoneticRulesTable");

    try {
        const res = await apiFetch(`/api/lexicon/${encodeURIComponent(course)}`);
        const data = await res.json();

        tagCloud.innerHTML = (data.base_lexicon || []).map(t => `
            <span class="tag-item">${escapeHtml(t)}</span>
        `).join("");

        const rules = data.learned_corrections || {};
        const ruleKeys = Object.keys(rules);

        if (ruleKeys.length === 0) {
            rulesTable.innerHTML = `<div class="placeholder-text">خطای آوایی ثبت نشده است.</div>`;
        } else {
            rulesTable.innerHTML = `
                <table style="width: 100%; font-size: 13px; text-align: right; border-collapse: collapse;">
                    <thead>
                        <tr style="border-bottom: 1px solid var(--border-color); color: var(--text-secondary);">
                            <th style="padding: 6px;">آوای اشتباه</th>
                            <th style="padding: 6px;">فرم صحیح</th>
                            <th style="padding: 6px;">تکرار</th>
                        </tr>
                    </thead>
                    <tbody>
                        ${ruleKeys.map(k => `
                            <tr style="border-bottom: 1px solid var(--border-color);">
                                <td style="padding: 6px; color: var(--danger);">${escapeHtml(k)}</td>
                                <td style="padding: 6px; color: var(--success);">${escapeHtml(rules[k].corrected)}</td>
                                <td style="padding: 6px;">${rules[k].count} بار</td>
                            </tr>
                        `).join("")}
                    </tbody>
                </table>
            `;
        }

        const selectStem = document.getElementById("selectFeedbackStem");
        if (currentVoiceFiles.length > 0) {
            selectStem.innerHTML = currentVoiceFiles.map(f => `
                <option value="${escapeHtml(f.stem)}">${escapeHtml(f.name)}</option>
            `).join("");
        }
    } catch {}
}

function renderFeedbackCandidates(candidates) {
    const container = document.getElementById("feedbackCandidatesContainer");
    const list = document.getElementById("candidatesList");

    if (candidates.length === 0) {
        list.innerHTML = `<div class="placeholder-text">اصطلاح جدیدی برای استخراج یافت نشد.</div>`;
        container.classList.remove("hidden");
        return;
    }

    list.innerHTML = candidates.map(c => `
        <div style="display: flex; align-items: center; justify-content: space-between; padding: 8px 12px; background: var(--bg-elevated); border: 1px solid var(--border-subtle); border-radius: var(--radius-sm); margin-bottom: 6px;">
            <span style="display:inline-flex;align-items:center;gap:6px;">${window.icon("lightbulb", "ui-icon-sm")} واژه یافت‌شده: <strong class="ltr-mono">${escapeHtml(c.term)}</strong></span>
            <button class="btn-secondary btn-sm" onclick="addCandidateToLexicon('${escapeHtml(c.term)}')">
                ${window.icon("plus", "ui-icon-sm")} افزودن به درس
            </button>
        </div>
    `).join("");

    container.classList.remove("hidden");
}

window.addCandidateToLexicon = async function(term) {
    const course = document.getElementById("selectLexiconCourse").value;
    try {
        await apiFetch(`/api/lexicon/${encodeURIComponent(course)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ new_term: term })
        });
        showToast(`'${term}' به واژگان اضافه شد.`, "success");
        loadLexicon();
    } catch {}
};

// ==============================================================================
// 13. TOAST NOTIFICATIONS & UTILITIES
// ==============================================================================

const toastRecentMap = new Map();

function showToast(message, type = "info") {
    if (!message) return;
    const container = document.getElementById("toastContainer");
    if (!container) return;

    const cleanMsg = String(message).trim();
    if (!cleanMsg) return;

    const now = Date.now();
    const existing = toastRecentMap.get(cleanMsg);

    // Deduplication & Throttling: If the exact same message was shown in the last 4 seconds
    if (existing && (now - existing.timestamp < 4000)) {
        if (existing.element && existing.element.parentNode) {
            existing.count = (existing.count || 1) + 1;
            let badge = existing.element.querySelector(".toast-badge");
            if (!badge) {
                badge = document.createElement("span");
                badge.className = "toast-badge";
                const contentEl = existing.element.querySelector(".toast-content");
                if (contentEl) contentEl.appendChild(badge);
            }
            if (badge) {
                badge.textContent = `(${toPersianDigits(existing.count)}×)`;
            }

            clearTimeout(existing.timer);
            existing.timer = setTimeout(() => dismissToast(existing.element), 4000);
            return;
        }
    }

    // Limit maximum concurrent toasts to 3 so screen doesn't clutter
    while (container.children.length >= 3) {
        dismissToast(container.firstElementChild, true);
    }

    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.setAttribute("role", "alert");

    let iconName = "info";
    if (type === "success") iconName = "check-circle";
    else if (type === "warning") iconName = "alert-triangle";
    else if (type === "danger") iconName = "x-circle";

    toast.innerHTML = `
        <div class="toast-icon">${window.icon(iconName)}</div>
        <div class="toast-content"><span class="toast-text">${escapeHtml(cleanMsg)}</span></div>
        <button type="button" class="toast-close" title="بستن" aria-label="بستن">${window.icon("x", "ui-icon-sm")}</button>
    `;

    const closeBtn = toast.querySelector(".toast-close");
    if (closeBtn) {
        closeBtn.addEventListener("click", () => dismissToast(toast));
    }

    container.appendChild(toast);

    const timer = setTimeout(() => dismissToast(toast), 4500);
    toastRecentMap.set(cleanMsg, {
        timestamp: now,
        element: toast,
        timer: timer,
        count: 1
    });
}
window.showToast = showToast;

function dismissToast(toastEl, immediate = false) {
    if (!toastEl || !toastEl.parentNode) return;
    if (immediate) {
        toastEl.remove();
        return;
    }
    toastEl.classList.add("toast-hiding");
    setTimeout(() => {
        if (toastEl.parentNode) toastEl.remove();
    }, 240);
}

function escapeHtml(text) {
    if (!text) return "";
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}

// ==============================================================================
// 14. BATCH HUB, STAGING QUEUE & MODEL TUNER
// ==============================================================================

let batchQueue = [];
try {
    batchQueue = JSON.parse(localStorage.getItem("uni_batch_queue") || "[]");
    if (!Array.isArray(batchQueue)) batchQueue = [];
} catch {
    batchQueue = [];
}
window.batchQueue = batchQueue;

let batchModelsCatalog = [];
let selectedPrimaryModel = "gemini-3.8-flash";
let activeBatchJobsList = [];
let activeEventSource = null;
let currentBatchJobFilter = "all";

function saveBatchQueue() {
    window.batchQueue = batchQueue;
    localStorage.setItem("uni_batch_queue", JSON.stringify(batchQueue));
    updateQueueBadges();
}

window.handleQueueBtnClick = function(btn) {
    const rawName = decodeURIComponent(btn.dataset.filename || "");
    if (rawName) {
        toggleFileQueue(rawName);
    }
};

window.handleRemoveQueueBtnClick = function(btn) {
    const rawName = decodeURIComponent(btn.dataset.filename || "");
    if (rawName) {
        removeFromBatchQueue(rawName);
    }
};

function updateQueueBadges() {
    const badge = document.getElementById("queueNavBadge");
    const uploadCount = document.getElementById("uploadQueueCountText");
    const countVal = document.getElementById("queueCountVal");
    const btnLaunch = document.getElementById("btnLaunchBatchJob");

    const count = batchQueue.length;
    if (badge) {
        badge.textContent = `${toPersianDigits(count)}`;
        if (count > 0) {
            badge.classList.remove("hidden");
            badge.classList.add("has-items", "pulse");
            setTimeout(() => badge.classList.remove("pulse"), 300);
        } else {
            badge.classList.add("hidden");
            badge.classList.remove("has-items", "pulse");
        }
    }
    if (uploadCount) uploadCount.textContent = count;
    if (countVal) countVal.textContent = toPersianDigits(count);

    if (btnLaunch && !btnLaunch.dataset.launching) {
        if (count > 0) {
            btnLaunch.disabled = false;
            btnLaunch.textContent = `تایید نهایی و شروع پیاده‌سازی هوشمند (${toPersianDigits(count)} فایل)`;
            btnLaunch.style.opacity = "1";
            btnLaunch.style.cursor = "pointer";
        } else {
            btnLaunch.disabled = false;
            btnLaunch.textContent = "افزودن خودکار فایل‌ها و شروع پیاده‌سازی هوشمند";
            btnLaunch.style.opacity = "1";
            btnLaunch.style.cursor = "pointer";
        }
    }

    const btnTopStart = document.getElementById("btnBatchTopStart");
    if (btnTopStart) {
        if (count > 0) {
            btnTopStart.innerHTML = `${window.icon("zap")}<span>شروع پیاده‌سازی (${toPersianDigits(count)} فایل)</span>`;
        } else {
            btnTopStart.innerHTML = `${window.icon("zap")}<span>شروع پیاده‌سازی فایل‌ها</span>`;
        }
    }

    // Update buttons and item containers in tabUpload voice list
    const voiceItems = document.querySelectorAll(".voice-file-item");
    voiceItems.forEach(item => {
        const btn = item.querySelector(".btn-toggle-queue");
        if (!btn) return;
        const fname = decodeURIComponent(btn.dataset.filename || "");
        if (batchQueue.includes(fname)) {
            btn.innerHTML = `${window.icon("check", "ui-icon-sm")}<span>در صف</span>`;
            btn.classList.add("btn-in-queue");
            item.classList.add("is-queued");
        } else {
            btn.innerHTML = `${window.icon("plus", "ui-icon-sm")}<span>افزودن به صف</span>`;
            btn.classList.remove("btn-in-queue");
            item.classList.remove("is-queued");
        }
    });

    // Update buttons in tabBatch available drawer
    const availRows = document.querySelectorAll(".batch-avail-file-row");
    availRows.forEach(row => {
        const btn = row.querySelector(".btn-avail-toggle");
        if (!btn) return;
        const fname = decodeURIComponent(btn.dataset.filename || "");
        if (batchQueue.includes(fname)) {
            btn.innerHTML = `${window.icon("check", "ui-icon-sm")}<span>در صف</span>`;
            btn.classList.add("btn-in-queue");
            row.classList.add("is-queued");
        } else {
            btn.innerHTML = `${window.icon("plus", "ui-icon-sm")}<span>افزودن</span>`;
            btn.classList.remove("btn-in-queue");
            row.classList.remove("is-queued");
        }
    });

    updateQueueSummary();
}
window.updateBatchQueueDisplay = updateQueueBadges;

window.toggleFileQueue = function(filename) {
    const idx = batchQueue.indexOf(filename);
    if (idx >= 0) {
        batchQueue.splice(idx, 1);
        showToast(`فایل "${filename}" از صف پردازش خارج شد.`, "info");
    } else {
        batchQueue.push(filename);
        showToast(`فایل "${filename}" به صف پردازش افزوده شد.`, "success");
    }
    saveBatchQueue();
    renderBatchQueue();
    renderBatchAvailableFilesList();
};

window.removeFromBatchQueue = function(filename) {
    const idx = batchQueue.indexOf(filename);
    if (idx >= 0) {
        batchQueue.splice(idx, 1);
        saveBatchQueue();
        renderBatchQueue();
        renderBatchAvailableFilesList();
        showToast(`فایل "${filename}" از صف حذف شد.`, "info");
    }
};

function clearBatchQueue() {
    if (batchQueue.length === 0) return;
    if (!confirm("آیا از خالی کردن صف پردازش دسته‌ای اطمینان دارید؟")) return;
    batchQueue.length = 0;
    saveBatchQueue();
    renderBatchQueue();
    renderBatchAvailableFilesList();
    showToast("صف پردازش خالی شد.", "info");
}

async function addAllFilesToQueue() {
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        try {
            const res = await apiFetch("/api/voice/files");
            const data = await res.json();
            currentVoiceFiles = data.files || [];
        } catch {}
    }
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        showToast("فایل صوتی در سیستم یافت نشد.", "warning");
        return;
    }
    let added = 0;
    currentVoiceFiles.forEach(f => {
        if (!batchQueue.includes(f.name)) {
            batchQueue.push(f.name);
            added++;
        }
    });
    saveBatchQueue();
    renderBatchQueue();
    renderBatchAvailableFilesList();
    showToast(`${toPersianDigits(added)} فایل به صف پردازش افزوده شد.`, "success");
}

async function addAllUnprocessedToQueue() {
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        try {
            const res = await apiFetch("/api/voice/files");
            const data = await res.json();
            currentVoiceFiles = data.files || [];
        } catch {}
    }
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        showToast("فایل صوتی در سیستم یافت نشد.", "warning");
        return;
    }

    let added = 0;
    currentVoiceFiles.forEach(f => {
        if (!f.is_transcribed && !batchQueue.includes(f.name)) {
            batchQueue.push(f.name);
            added++;
        }
    });

    saveBatchQueue();
    renderBatchQueue();
    renderBatchAvailableFilesList();
    if (added === 0) {
        showToast("تمام فایل‌ها قبلاً پیاده‌سازی شده‌اند یا در صف قرار دارند.", "info");
    } else {
        showToast(`${toPersianDigits(added)} فایل پیاده‌سازی‌نشده به صف پردازش افزوده شد.`, "success");
    }
}

function renderBatchAvailableFilesList() {
    const listEl = document.getElementById("batchAvailableFilesList");
    if (!listEl) return;

    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        listEl.innerHTML = `<div class="placeholder-text" style="font-size:12px; padding:8px 0;">در حال دریافت یا عدم وجود فایل صوتی در پوشه Voice...</div>`;
        return;
    }

    listEl.innerHTML = currentVoiceFiles.map(f => {
        const inQueue = batchQueue.includes(f.name);
        const btnText = inQueue
            ? `${window.icon("check", "ui-icon-sm")}<span>در صف</span>`
            : `${window.icon("plus", "ui-icon-sm")}<span>افزودن</span>`;
        const btnClass = inQueue ? "btn-secondary btn-sm btn-avail-toggle btn-in-queue" : "btn-secondary btn-sm btn-avail-toggle";
        const rowClass = inQueue ? "batch-avail-file-row is-queued" : "batch-avail-file-row";
        const assignments = (f.assigned_to && f.assigned_to.length > 0) ? f.assigned_to.map(a => a.course_title).join("، ") : "بدون اتصال به درس";
        const encName = encodeURIComponent(f.name);

        let transIndicator = "";
        if (f.is_transcribed) {
            const m = f.model_display || f.model || "Gemini";
            const d = f.completed_at_jalali_date ? toPersianDigits(f.completed_at_jalali_date) : "";
            transIndicator = `<span class="avail-trans-pill">${window.icon("check-circle", "ui-icon-sm")} پیاده‌شده (${escapeHtml(m)}${d ? " - " + d : ""})</span>`;
        }

        return `
            <div class="${rowClass}">
                <div style="overflow:hidden; display:flex; flex-direction:column; gap:2px; flex:1;">
                    <span style="font-weight:500; color:var(--text-main); white-space:nowrap; overflow:hidden; text-overflow:ellipsis;">${escapeHtml(f.name)}</span>
                    <span style="font-size:10.5px; color:var(--text-dim);">${f.size_mb} MB · ${escapeHtml(assignments)}</span>
                    ${transIndicator}
                </div>
                <button type="button" class="${btnClass}" data-filename="${encName}" onclick="handleQueueBtnClick(this)">
                    ${btnText}
                </button>
            </div>
        `;
    }).join("");
}

function updateQueueSummary() {
    const sizeVal = document.getElementById("queueSizeVal");
    const chunksVal = document.getElementById("queueChunksVal");

    let totalMb = 0;
    let totalEstimatedChunks = 0;

    if (currentVoiceFiles && currentVoiceFiles.length > 0) {
        batchQueue.forEach(qName => {
            const f = currentVoiceFiles.find(item => item.name === qName);
            if (f) {
                const mb = parseFloat(f.size_mb) || 0;
                totalMb += mb;
                const est = Math.max(1, Math.ceil(mb / 12));
                totalEstimatedChunks += est;
            } else {
                totalEstimatedChunks += 1;
            }
        });
    } else {
        totalEstimatedChunks = batchQueue.length;
    }

    if (sizeVal) sizeVal.textContent = `${totalMb.toFixed(1)} مگابایت`;
    if (chunksVal) chunksVal.textContent = `${toPersianDigits(totalEstimatedChunks)} قطعه`;
}

function renderBatchQueue() {
    const container = document.getElementById("queueItemsList");
    if (!container) return;

    if (batchQueue.length === 0) {
        container.innerHTML = `
            <div class="queue-empty-box" style="padding:16px; text-align:center; color:var(--text-dim); font-size:12.5px;">
                <p>صف پردازش خالی است. از فهرست بالا فایل‌های صوتی دلخواه را انتخاب کنید.</p>
            </div>
        `;
        updateQueueBadges();
        return;
    }

    container.innerHTML = batchQueue.map(fname => {
        const f = (currentVoiceFiles || []).find(item => item.name === fname);
        const sizeStr = f ? `${f.size_mb} MB` : "نامشخص";
        const assignments = f && f.assigned_to && f.assigned_to.length > 0 ? f.assigned_to.map(a => a.course_title).join("، ") : "بدون اتصال";
        const estChunks = f ? Math.max(1, Math.ceil((parseFloat(f.size_mb) || 10) / 12)) : 1;
        const encName = encodeURIComponent(fname);

        return `
            <div class="queue-item">
                <div class="queue-item-meta">
                    <span class="queue-item-title">${escapeHtml(fname)}</span>
                    <div class="queue-item-sub">
                        <span>${sizeStr}</span> · 
                        <span>~${toPersianDigits(estChunks)} قطعه</span> · 
                        <span>${escapeHtml(assignments)}</span>
                    </div>
                </div>
                <div class="queue-item-actions">
                    <button type="button" class="btn-secondary btn-sm" data-filename="${encName}" onclick="handleRemoveQueueBtnClick(this)" title="حذف از صف">
                        حذف
                    </button>
                </div>
            </div>
        `;
    }).join("");

    updateQueueBadges();
}

// -----------------------------------------------------------------------------
// MODEL PRIORITY TUNER
// -----------------------------------------------------------------------------

async function loadBatchModels() {
    try {
        const res = await apiFetch("/api/batch/models");
        const data = await res.json();
        batchModelsCatalog = data.models || [];

        const engSel = document.getElementById("selectBatchEngine");
        if (engSel && data.default_engine) engSel.value = data.default_engine;
        const polChk = document.getElementById("checkBatchPolish");
        if (polChk && typeof data.default_polish === "boolean") polChk.checked = data.default_polish;
        const chunkInp = document.getElementById("inputBatchChunkMin");
        if (chunkInp && data.chunk_minutes) chunkInp.value = data.chunk_minutes;

        // Check user custom order from localStorage
        const savedOrder = JSON.parse(localStorage.getItem("uni_models_order") || "null");
        if (Array.isArray(savedOrder) && savedOrder.length > 0) {
            const idMap = new Map(batchModelsCatalog.map(m => [m.id, m]));
            const reordered = [];
            savedOrder.forEach(id => {
                if (idMap.has(id)) {
                    reordered.push(idMap.get(id));
                    idMap.delete(id);
                }
            });
            idMap.forEach(m => reordered.push(m));
            batchModelsCatalog = reordered;
        }

        const savedPrimary = localStorage.getItem("uni_selected_model");
        if (savedPrimary && batchModelsCatalog.some(m => m.id === savedPrimary)) {
            selectedPrimaryModel = savedPrimary;
        } else if (batchModelsCatalog.length > 0) {
            selectedPrimaryModel = batchModelsCatalog[0].id;
        }

        renderModelPriorityList();
    } catch (err) {
        console.error("Failed to load models catalog:", err);
    }
}

function renderModelPriorityList() {
    const container = document.getElementById("modelPriorityList");
    if (!container) return;

    container.innerHTML = batchModelsCatalog.map((m, idx) => {
        const isSelected = m.id === selectedPrimaryModel;
        const isFirst = idx === 0;
        const isLast = idx === batchModelsCatalog.length - 1;

        return `
            <div class="model-card ${isSelected ? 'active-model' : ''}" onclick="selectBatchPrimaryModel('${m.id}')">
                <div class="model-info-left">
                    <span class="model-rank">${toPersianDigits(idx + 1)}</span>
                    <input type="radio" name="radioBatchModel" value="${m.id}" ${isSelected ? 'checked' : ''} onchange="selectBatchPrimaryModel('${m.id}')" onclick="event.stopPropagation()">
                    <div class="model-item-text">
                        <h4>
                            <span class="model-name">${escapeHtml(m.name)}</span>
                            <span class="model-tier-text">${escapeHtml(m.badge || m.tier)}</span>
                        </h4>
                        <p class="model-desc-text">${escapeHtml(m.desc)}</p>
                    </div>
                </div>
                <div class="model-actions" onclick="event.stopPropagation()">
                    <button type="button" class="btn-arrow" ${isFirst ? 'disabled style="opacity:0.25;"' : ''} onclick="moveModelOrder(${idx}, -1)" title="افزایش اولویت" aria-label="افزایش اولویت">${window.icon("chevron-up", "ui-icon-sm")}</button>
                    <button type="button" class="btn-arrow" ${isLast ? 'disabled style="opacity:0.25;"' : ''} onclick="moveModelOrder(${idx}, 1)" title="کاهش اولویت" aria-label="کاهش اولویت">${window.icon("chevron-down", "ui-icon-sm")}</button>
                </div>
            </div>
        `;
    }).join("");
}

window.selectBatchPrimaryModel = function(modelId) {
    selectedPrimaryModel = modelId;
    localStorage.setItem("uni_selected_model", modelId);
    renderModelPriorityList();
};

window.moveModelOrder = function(idx, direction) {
    const newIdx = idx + direction;
    if (newIdx < 0 || newIdx >= batchModelsCatalog.length) return;

    const temp = batchModelsCatalog[idx];
    batchModelsCatalog[idx] = batchModelsCatalog[newIdx];
    batchModelsCatalog[newIdx] = temp;

    const orderIds = batchModelsCatalog.map(m => m.id);
    localStorage.setItem("uni_models_order", JSON.stringify(orderIds));

    renderModelPriorityList();
};

// -----------------------------------------------------------------------------
// BATCH LAUNCH & LIVE STREAMING
// -----------------------------------------------------------------------------

let activeBatchWatchdog = null;

function stopBatchMonitoring() {
    if (activeEventSource) {
        activeEventSource.close();
        activeEventSource = null;
    }
    if (activeBatchWatchdog) {
        clearInterval(activeBatchWatchdog);
        activeBatchWatchdog = null;
    }
    const btnLaunch = document.getElementById("btnLaunchBatchJob");
    if (btnLaunch) {
        delete btnLaunch.dataset.launching;
        updateQueueBadges();
    }
}

async function launchBatchProcessing() {
    if (batchQueue.length === 0) {
        // Automatically discover voice files and offer to queue them
        if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
            try {
                const res = await apiFetch("/api/voice/files");
                const data = await res.json();
                currentVoiceFiles = data.files || [];
            } catch {}
        }

        if (currentVoiceFiles && currentVoiceFiles.length > 0) {
            let added = 0;
            currentVoiceFiles.forEach(f => {
                if (!batchQueue.includes(f.name)) {
                    batchQueue.push(f.name);
                    added++;
                }
            });
            saveBatchQueue();
            renderBatchQueue();
            renderBatchAvailableFilesList();
            showToast(`${toPersianDigits(added)} فایل صوتی به صف افزوده شد. جهت شروع ارسال، مجدداً دکمه شروع را کلیک کنید.`, "info");
            return;
        } else {
            showToast("هیچ فایل صوتی در پوشه Voice یافت نشد. لطفاً ابتدا در تب 'بارگذاری فایل صوتی' فایل مورد نظر را آپلود نمایید.", "warning");
            renderDiagnosticAlert("صف پردازش خالی است", "هیچ فایل صوتی در پوشه Voice یافت نشد. ابتدا فایل‌های صوتی مورد نظر خود را بارگذاری کنید.");
            return;
        }
    }

    const modelObj = batchModelsCatalog.find(m => m.id === selectedPrimaryModel) || { name: selectedPrimaryModel };
    const confirmed = confirm(`آیا از شروع پردازش دسته‌ای برای ${toPersianDigits(batchQueue.length)} فایل صوتی با مدل "${modelObj.name}" اطمینان دارید؟`);
    if (!confirmed) {
        showToast("شروع پردازش توسط کاربر لغو شد.", "info");
        return;
    }

    const btnLaunch = document.getElementById("btnLaunchBatchJob");
    if (btnLaunch) {
        btnLaunch.disabled = true;
        btnLaunch.dataset.launching = "true";
        btnLaunch.textContent = "در حال ایجاد درخواست و اتصال به سرور...";
    }

    const diagAlert = document.getElementById("batchDiagAlert");
    if (diagAlert) diagAlert.classList.add("hidden");

    const fallbackNotice = document.getElementById("batchFallbackNotice");
    if (fallbackNotice) fallbackNotice.classList.add("hidden");
    lastFallbackTransition = null;
    vpnToastActive = false;

    const monitor = document.getElementById("batchLiveMonitorCard");
    if (monitor) monitor.classList.remove("hidden");
    document.getElementById("liveMonitorStageTitle").textContent = "در حال ایجاد درخواست و شروع برش صوتی...";
    document.getElementById("liveMonitorProgressBar").style.width = "5%";
    document.getElementById("liveMonitorPercentBadge").textContent = "۵٪";
    setPhaseStep(1);

    const consoleBody = document.getElementById("batchConsoleOutput");
    if (consoleBody) consoleBody.innerHTML = "";
    appendTerminalLog("آغاز درخواست پردازش دسته‌ای...", "info");

    showToast("در حال راه‌اندازی پردازش دسته‌ای...", "info");

    try {
        const autoFallbackChecked = document.getElementById("checkBatchAutoFallback") ? document.getElementById("checkBatchAutoFallback").checked : true;
        const batchEngine = document.getElementById("selectBatchEngine")?.value || "gemini";
        const batchPolish = !!document.getElementById("checkBatchPolish")?.checked;
        const batchChunkMin = Number(document.getElementById("inputBatchChunkMin")?.value || 15);
        const modelsOrder = (batchModelsCatalog && batchModelsCatalog.length > 0)
            ? batchModelsCatalog.map(m => m.id)
            : [];

        const res = await apiFetch("/api/batch/submit", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                audio_files: batchQueue,
                engine: batchEngine,
                model: selectedPrimaryModel,
                course: "auto",
                auto_fallback: autoFallbackChecked,
                models_order: modelsOrder,
                polish: batchPolish,
                chunk_minutes: batchChunkMin
            })
        });

        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در آغاز پردازش");

        const taskId = data.task_id;
        showToast("عملیات در پس‌زمینه آغاز شد. مانیتورینگ زنده فعال گردید.", "success");

        batchQueue = [];
        saveBatchQueue();
        renderBatchQueue();
        renderBatchAvailableFilesList();

        attachBatchEventStream(taskId);
    } catch (err) {
        if (btnLaunch) {
            delete btnLaunch.dataset.launching;
            updateQueueBadges();
        }
        showToast(err.message, "danger");
        renderDiagnosticAlert("خطا در ارسال پردازش", err.message);
    }
}

function setPhaseStep(stepNum) {
    for (let i = 1; i <= 3; i++) {
        const el = document.getElementById(`phaseStep${i}`);
        if (!el) continue;
        el.classList.remove("active", "completed");
        if (i < stepNum) el.classList.add("completed");
        if (i === stepNum) el.classList.add("active");
    }
}

let lastFallbackTransition = null;
let vpnToastActive = false;

function attachBatchEventStream(taskId) {
    stopBatchMonitoring();

    const monitor = document.getElementById("batchLiveMonitorCard");
    if (monitor) monitor.classList.remove("hidden");

    // Dual-channel tracking: Channel 1 - SSE Stream
    try {
        activeEventSource = new EventSource(`/api/batch/events/${encodeURIComponent(taskId)}`);

        activeEventSource.onmessage = function(event) {
            if (!event.data) return;
            try {
                const data = JSON.parse(event.data);
                handleBatchLiveEvent(data);
            } catch (e) {
                console.error("SSE parse error:", e);
            }
        };

        activeEventSource.onerror = function() {
            // Watchdog will continue polling seamlessly
        };
    } catch (e) {
        console.warn("EventSource creation error, relying on watchdog:", e);
    }

    // Dual-channel tracking: Channel 2 - Active Watchdog Polling (every 1200ms)
    activeBatchWatchdog = setInterval(async () => {
        try {
            const res = await apiFetch(`/api/batch/tasks/${encodeURIComponent(taskId)}`);
            if (res.ok) {
                const task = await res.json();
                handleBatchLiveEvent({ stage: task.stage, task: task, isPolling: true });
                if (task.status === "completed" || task.status === "failed") {
                    stopBatchMonitoring();
                }
            }
        } catch {}
    }, 1200);
}

function handleBatchLiveEvent(event) {
    const task = event.task || {};
    const status = task.status || event.status || "";
    const stage = event.stage || task.stage || "";
    const isPolling = !!event.isPolling;

    const titleEl = document.getElementById("liveMonitorStageTitle");
    const barEl = document.getElementById("liveMonitorProgressBar");
    const badgeEl = document.getElementById("liveMonitorPercentBadge");

    if (event.message && !isPolling) {
        appendTerminalLog(event.message, stage || "info");
    }

    const isFailed = stage === "failed" || status === "failed";
    const isCompleted = stage === "completed" || stage === "batch_created" || stage === "finished" || status === "completed";

    if (isFailed) {
        if (titleEl) titleEl.textContent = "خطا در اجرای عملیات";
        renderDiagnosticAlert("خطا در اجرای فرآیند ابری", event.error || task.error || event.message || "خطای ناشناخته در ارتباط با سرویس ابری");
        stopBatchMonitoring();
        return;
    }

    if (isCompleted) {
        setPhaseStep(3);
        const p3 = document.getElementById("phaseStep3");
        if (p3) p3.classList.add("completed");
        if (titleEl) titleEl.textContent = "پیاده‌سازی هوشمند با موفقیت تکمیل شد";
        if (barEl) barEl.style.width = "100%";
        if (badgeEl) badgeEl.textContent = "۱۰۰٪";
        const fbNotice = document.getElementById("batchFallbackNotice");
        if (fbNotice) fbNotice.classList.add("hidden");
        showToast("پیاده‌سازی تمامی فایل‌ها با موفقیت به پایان رسید.", "success");
        loadBatchJobs();
        loadVoiceFiles();
        checkSystemStatus();
        stopBatchMonitoring();
        return;
    }

    if (stage === "conditioning" || stage === "conditioned") {
        setPhaseStep(1);
        if (titleEl) titleEl.textContent = event.message || "در حال برش و قطعه‌بندی فایل‌های صوتی...";
    } else if (stage === "upload_checking" || stage === "uploading" || stage === "upload_cached" || stage === "upload_active") {
        setPhaseStep(2);
        if (titleEl) titleEl.textContent = event.message || "در حال بررسی کَش و آماده‌سازی فایل‌ها...";
    } else if (stage === "chunk_transcribing" || stage === "chunk_transcribed" || stage === "transcribing" || stage === "submitting_batch") {
        setPhaseStep(3);
        if (titleEl) titleEl.textContent = event.message || "در حال پیاده‌سازی هوشمند صوت‌ها (سریال)...";
    } else if (stage === "waiting_for_vpn") {
        setPhaseStep(3);
        if (titleEl) titleEl.textContent = event.message || "اتصال اینترنت/تحریم‌شکن قطع شده است. در انتظار برقراری اتصال...";
        if (!isPolling && !vpnToastActive) {
            vpnToastActive = true;
            showToast("اتصال اینترنت نامعتبر است یا تحریم‌شکن قطع شده. سیستم منتظر برقراری اتصال است...", "warning");
        }
    } else if (stage === "model_fallback") {
        setPhaseStep(3);
        const failedModel = event.failed_model || task.failed_model || "فعلی";
        let nextModel = event.next_model || task.next_model || task.model;
        if (!nextModel || nextModel === "undefined") {
            nextModel = "پشتیبان";
        }
        const fallbackMsg = event.message || task.message || `سهمیه مدل ${failedModel} تمام شد. انتقال خودکار به مدل ${nextModel}...`;

        if (titleEl) titleEl.textContent = `انتقال خودکار به مدل ${nextModel}...`;

        // Render prominent persistent feedback in the dedicated monitor box
        renderFallbackNotice(failedModel, nextModel, fallbackMsg);

        // Terminal log entry for clarity
        if (!isPolling) {
            appendTerminalLog(`[هشدار] سهمیه مدل ${failedModel} به پایان رسید. انتقال خودکار به مدل ${nextModel}...`, "warning");
        }

        // Only fire a toast notification ONCE per transition, never from periodic polling
        const transitionKey = `${failedModel}->${nextModel}`;
        if (!isPolling && lastFallbackTransition !== transitionKey) {
            lastFallbackTransition = transitionKey;
            showToast(fallbackMsg, "warning");
        }
    }

    if (stage !== "waiting_for_vpn") {
        vpnToastActive = false;
    }

    const pct = task.percent !== undefined ? task.percent : (event.percent !== undefined ? event.percent : 30);
    if (barEl) barEl.style.width = `${pct}%`;
    if (badgeEl) badgeEl.textContent = `${toPersianDigits(pct)}٪`;

    const chunks = task.chunks || event.chunks;
    if (chunks && Array.isArray(chunks)) {
        renderLiveChunksGrid(chunks);
    }
}

function renderLiveChunksGrid(chunks) {
    const grid = document.getElementById("liveChunksGrid");
    if (!grid) return;

    grid.innerHTML = chunks.map(c => {
        let statusClass = "chunk-status-pending";
        let statusText = "در صف";

        if (c.status === "checking") {
            statusClass = "chunk-status-uploading";
            statusText = "بررسی کَش";
        } else if (c.status === "cached") {
            statusClass = "chunk-status-succeeded";
            const rem = c.ttl_remaining_hours ? ` (${c.ttl_remaining_hours}h)` : "";
            statusText = `کَش‌شده${rem}`;
        } else if (c.status === "uploading") {
            statusClass = "chunk-status-uploading";
            statusText = `در حال آپلود (${c.attempt || 1})`;
        } else if (c.status === "active") {
            statusClass = "chunk-status-succeeded";
            statusText = "فعال در گوگل";
        } else if (c.status === "transcribing" || c.status === "processing") {
            statusClass = "chunk-status-uploading";
            statusText = "در حال پیاده‌سازی...";
        } else if (c.status === "transcribed" || c.status === "completed" || c.status === "done" || c.status === "succeeded") {
            statusClass = "chunk-status-succeeded";
            statusText = c.words_count ? `پیاده‌سازی شد (${toPersianDigits(c.words_count)} کلمه)` : "پیاده‌سازی شد";
        } else if (c.status === "failed") {
            statusClass = "chunk-status-failed";
            statusText = "خطا";
        }

        const durationStr = c.duration ? `${Math.round(c.duration / 60)} دقیقه` : "۱۵ دقیقه";

        return `
            <div class="chunk-item">
                <div class="chunk-item-title" title="${escapeHtml(c.custom_id)}">${escapeHtml(c.custom_id || c.stem)}</div>
                <div style="font-size: 10px; color: var(--text-dim);">${durationStr}</div>
                <div class="chunk-status-text ${statusClass}">${statusText}</div>
            </div>
        `;
    }).join("");
}

function appendTerminalLog(message, level = "info") {
    const consoleBody = document.getElementById("batchConsoleOutput");
    if (!consoleBody) return;

    const nowStr = new Date().toLocaleTimeString("fa-IR");
    const entry = document.createElement("div");
    entry.className = `log-entry log-entry-${level}`;
    entry.innerHTML = `<span class="log-entry-time">[${nowStr}]</span> ${escapeHtml(message)}`;
    consoleBody.appendChild(entry);
    consoleBody.scrollTop = consoleBody.scrollHeight;
}

function renderDiagnosticAlert(title, message) {
    const alertEl = document.getElementById("batchDiagAlert");
    const titleEl = document.getElementById("batchDiagAlertTitle");
    const msgEl = document.getElementById("batchDiagAlertMessage");
    const actionBox = document.getElementById("batchDiagActionBox");

    if (!alertEl) return;

    titleEl.textContent = title;
    msgEl.innerHTML = escapeHtml(message).replace(/\n/g, "<br>");

    let actionHtml = "";
    if (message.includes("FAILED_PRECONDITION") || message.includes("Billing")) {
        actionHtml = `
            <div style="margin-top: 10px; padding: 10px; background: rgba(0,0,0,0.25); border-radius: 8px; font-size: 12.5px;">
                <strong style="display:inline-flex;align-items:center;gap:6px;">${window.icon("lightbulb", "ui-icon-sm")} راهنمای حل سریع:</strong>
                <ul style="margin: 6px 20px 0 0; line-height: 1.8;">
                    <li>سرویس پردازش دسته‌ای Gemini Batch API نیازمند اتصال کارت اعتباری یا پلن پرداخت (Pay-as-you-go) در Google AI Studio است.</li>
                    <li>تمام قطعات صوت شما با موفقیت قطعه‌بندی شده و در پوشه خروجی و حافظه موقت گوگل موجودند.</li>
                    <li>می‌توانید مدل دیگری را از لیست بالا انتخاب و مجدداً امتحان نمایید.</li>
                </ul>
            </div>
        `;
    }
    actionBox.innerHTML = actionHtml;
    alertEl.classList.remove("hidden");
}

function renderFallbackNotice(failedModel, nextModel, message) {
    const noticeEl = document.getElementById("batchFallbackNotice");
    if (!noticeEl) return;

    const msgEl = document.getElementById("batchFallbackNoticeMessage");
    const failDisplay = failedModel || "فعلی";
    const nextDisplay = (!nextModel || nextModel === "undefined") ? "پشتیبان" : nextModel;

    if (msgEl) {
        msgEl.innerHTML = message
            ? escapeHtml(message)
            : `سهمیه مجاز مدل <strong>${escapeHtml(failDisplay)}</strong> به پایان رسید. سامانه به طور خودکار به مدل <strong>${escapeHtml(nextDisplay)}</strong> منتقل شد و پردازش بدون توقف ادامه دارد.`;
    }
    noticeEl.classList.remove("hidden");
}

// -----------------------------------------------------------------------------
// BATCH JOBS HISTORY & KPIS
// -----------------------------------------------------------------------------

async function loadBatchJobs() {
    const container = document.getElementById("batchJobsList");
    if (!container) return;

    try {
        const res = await apiFetch("/api/batch/jobs");
        const data = await res.json();
        activeBatchJobsList = data.jobs || [];

        updateBatchKpiStats(activeBatchJobsList);

        if (activeBatchJobsList.length === 0) {
            container.innerHTML = `<div class="placeholder-text">هیچ پردازش دسته‌ای ثبت نشده است.</div>`;
            return;
        }

        renderFilteredBatchJobs();
    } catch (err) {
        container.innerHTML = `<div class="placeholder-text">خطا در دریافت لیست وظایف: ${escapeHtml(err.message)}</div>`;
    }
}

function updateBatchKpiStats(jobs) {
    const totalEl = document.getElementById("kpiTotalBatchJobs");
    const activeEl = document.getElementById("kpiActiveBatchJobs");
    const succEl = document.getElementById("kpiSucceededChunks");
    const failEl = document.getElementById("kpiFailedChunks");

    if (!totalEl) return;

    let totalJobs = jobs.length;
    let activeJobs = 0;
    let succChunks = 0;
    let failChunks = 0;

    jobs.forEach(j => {
        const state = j.state || "";
        if (!state.includes("SUCCEEDED") && !state.includes("FAILED") && !state.includes("CANCELLED")) {
            activeJobs++;
        }
        const summary = j.summary || {};
        succChunks += summary.succeeded_items || 0;
        failChunks += summary.failed_items || 0;
    });

    totalEl.textContent = toPersianDigits(totalJobs);
    if (activeEl) activeEl.textContent = toPersianDigits(activeJobs);
    if (succEl) succEl.textContent = toPersianDigits(succChunks);
    if (failEl) failEl.textContent = toPersianDigits(failChunks);

    apiFetch("/api/batch/manifest").then(r => r.json()).then(m => {
        const cachedEl = document.getElementById("kpiCachedManifestFiles");
        if (cachedEl) cachedEl.textContent = toPersianDigits(m.count || 0);
    }).catch(() => {});
}

function renderFilteredBatchJobs() {
    const container = document.getElementById("batchJobsList");
    if (!container) return;

    let filtered = activeBatchJobsList;
    if (currentBatchJobFilter === "running") {
        filtered = activeBatchJobsList.filter(j => !j.state.includes("SUCCEEDED") && !j.state.includes("FAILED") && !j.state.includes("CANCELLED"));
    } else if (currentBatchJobFilter === "succeeded") {
        filtered = activeBatchJobsList.filter(j => j.state.includes("SUCCEEDED"));
    } else if (currentBatchJobFilter === "failed") {
        filtered = activeBatchJobsList.filter(j => j.state.includes("FAILED") || (j.summary && j.summary.failed_items > 0));
    }

    if (filtered.length === 0) {
        container.innerHTML = `<div class="placeholder-text">هیچ موردی با فیلتر انتخابی یافت نشد.</div>`;
        return;
    }

    container.innerHTML = filtered.map(job => {
        const isRunning = !job.state.includes("SUCCEEDED") && !job.state.includes("FAILED") && !job.state.includes("CANCELLED");
        let stateBadgeClass = "status-badge-pending";
        let stateText = "در صف انتظار گوگل";

        if (job.state.includes("RUNNING")) {
            stateBadgeClass = "status-badge-upcoming";
            stateText = "در حال پردازش ابری";
        } else if (job.state.includes("SUCCEEDED")) {
            stateBadgeClass = "status-badge-transcribed";
            stateText = "تکمیل شده";
        } else if (job.state.includes("FAILED")) {
            stateBadgeClass = "status-badge-missing";
            stateText = "ناموفق";
        } else if (job.state.includes("CANCELLED")) {
            stateBadgeClass = "status-badge-cancelled";
            stateText = "لغو شده";
        }

        const summary = job.summary || { total_items: (job.items || []).length, succeeded_items: 0, failed_items: 0 };
        const total = summary.total_items || 1;
        const succPct = Math.round(((summary.succeeded_items || 0) / total) * 100);
        const failPct = Math.round(((summary.failed_items || 0) / total) * 100);

        const stemsStr = (job.stems || []).join("، ") || "جلسات مختلف";

        return `
            <div class="batch-job-card">
                <div class="job-card-header">
                    <div class="job-id-wrap">
                        <span class="job-id-text">${escapeHtml(job.job_id)}</span>
                        <button type="button" class="btn-secondary btn-sm" onclick="copyTextToClipboard('${escapeHtml(job.job_id)}')" title="کپی شناسه">کپی</button>
                        <span class="job-model-text">${escapeHtml(job.model)}</span>
                    </div>
                    <div class="job-status-badge">
                        <span class="session-status ${stateBadgeClass}">
                            ${stateText}
                        </span>
                    </div>
                </div>

                <div class="job-meta-row">
                    <span>تاریخ: ${job.created_jalali || ""} (${job.created_time || ""})</span>
                    <span>جلسات: ${escapeHtml(stemsStr)}</span>
                    <span>قطعات: ${toPersianDigits(total)}</span>
                    ${summary.failed_items > 0 ? `<span style="color:var(--danger);">${toPersianDigits(summary.failed_items)} قطعه ناموفق</span>` : ''}
                </div>

                <div class="job-progress-row">
                    <div style="display:flex; justify-content:space-between; font-size:11px; color:var(--text-muted); margin-bottom:4px;">
                        <span>موفق: ${toPersianDigits(summary.succeeded_items || 0)}</span>
                        <span>${toPersianDigits(succPct)}٪</span>
                    </div>
                    <div class="progress-bar">
                        <div class="progress-fill" style="width: ${succPct}%"></div>
                    </div>
                </div>

                <div class="job-actions-row">
                    <button type="button" class="btn-secondary btn-sm" onclick="syncSingleBatchJob('${escapeHtml(job.job_id)}')">
                        بررسی و دانلود
                    </button>
                    <button type="button" class="btn-secondary btn-sm" onclick="openInspectJobModal('${escapeHtml(job.job_id)}')">
                        جزئیات
                    </button>
                    ${summary.failed_items > 0 ? `
                        <button type="button" class="btn-secondary btn-sm" style="color:var(--warning);" onclick="retryFailedJob('${escapeHtml(job.job_id)}')">
                            ارسال مجدد خطادارها
                        </button>
                    ` : ''}
                    ${isRunning ? `
                        <button type="button" class="btn-secondary btn-sm" style="color:var(--danger);" onclick="cancelBatchJob('${escapeHtml(job.job_id)}')">
                            لغو وظیفه
                        </button>
                    ` : `
                        <button type="button" class="btn-secondary btn-sm" onclick="deleteBatchJob('${escapeHtml(job.job_id)}')">
                            حذف
                        </button>
                    `}
                </div>
            </div>
        `;
    }).join("");
}

window.syncSingleBatchJob = async function(jobId) {
    showToast(`در حال استعلام وضعیت وظیفه "${jobId}"...`, "info");
    try {
        const res = await apiFetch("/api/batch/sync", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ job_id: jobId })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در استعلام");
        showToast("همگام‌سازی با موفقیت انجام شد.", "success");
        await loadBatchJobs();
        await loadSchedule(activeScheduleFilter === "all_semester");
        await loadVoiceFiles();
    } catch (err) {
        showToast(err.message, "danger");
    }
};

window.cancelBatchJob = async function(jobId) {
    if (!confirm(`آیا از لغو این پردازش ابری در گوگل اطمینان دارید؟`)) return;
    try {
        const res = await apiFetch(`/api/batch/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST" });
        if (!res.ok) throw new Error("لغو وظیفه ناموفق بود.");
        showToast("دستور لغو به گوگل ارسال شد.", "info");
        loadBatchJobs();
    } catch (err) {
        showToast(err.message, "danger");
    }
};

window.deleteBatchJob = async function(jobId) {
    if (!confirm("آیا از حذف این رکورد از تاریخچه اطمینان دارید؟")) return;
    try {
        await apiFetch(`/api/batch/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
        showToast("رکورد از تاریخچه حذف شد.", "success");
        loadBatchJobs();
    } catch (err) {
        showToast(err.message, "danger");
    }
};

window.retryFailedJob = async function(jobId) {
    if (!confirm("آیا مایل به ارسال مجدد قطعات ناموفق این وظیفه هستید؟")) return;
    try {
        showToast("در حال آماده‌سازی و ارسال مجدد قطعات دارای خطا...", "info");
        const res = await apiFetch(`/api/batch/jobs/${encodeURIComponent(jobId)}/retry`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model: selectedPrimaryModel })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در ارسال مجدد");
        showToast("وظیفه جایگزین با موفقیت ایجاد شد.", "success");
        loadBatchJobs();
    } catch (err) {
        showToast(err.message, "danger");
    }
};

window.openInspectJobModal = function(jobId) {
    const job = activeBatchJobsList.find(j => j.job_id === jobId);
    if (!job) return;

    document.getElementById("modalInspectJobTitle").textContent = "جزئیات قطعات و خطایابی";
    document.getElementById("modalInspectJobIdBadge").textContent = job.job_id;

    const banner = document.getElementById("inspectJobSummaryBanner");
    const summary = job.summary || { total_items: (job.items || []).length, succeeded_items: 0, failed_items: 0 };
    banner.innerHTML = `
        <div>
            <strong>مدل:</strong> ${escapeHtml(job.model)} | 
            <strong>وضعیت کلی:</strong> ${escapeHtml(job.state)} | 
            <strong>تاریخ ثبت:</strong> ${job.created_jalali || ""}
        </div>
        <div class="tabular-nums" style="display:inline-flex;align-items:center;gap:10px;">
            <span style="color:var(--success);display:inline-flex;align-items:center;gap:4px;">${window.icon("check-circle", "ui-icon-sm")} ${toPersianDigits(summary.succeeded_items || 0)} موفق</span>
            <span>/</span>
            <span style="color:var(--danger);display:inline-flex;align-items:center;gap:4px;">${window.icon("x-circle", "ui-icon-sm")} ${toPersianDigits(summary.failed_items || 0)} خطا</span>
        </div>
    `;

    const tbody = document.getElementById("inspectChunksTableBody");
    const items = job.items || [];
    if (items.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" style="text-align:center;">هیچ قطعه‌ای ثبت نشده است.</td></tr>`;
    } else {
        tbody.innerHTML = items.map(it => {
            const isSucc = it.status === "SUCCEEDED";
            const isFail = it.status === "FAILED";

            let statusBadge = `<span class="session-status status-pending">نامشخص</span>`;
            if (isSucc) statusBadge = `<span class="session-status status-transcribed">موفق</span>`;
            if (isFail) statusBadge = `<span class="session-status status-missing">خطا</span>`;

            const offsetSec = parseFloat(it.offset) || 0;
            const durSec = parseFloat(it.duration) || 0;
            const timeRange = `${formatSecondsToHms(offsetSec)} - ${formatSecondsToHms(offsetSec + durSec)}`;

            let detailHtml = "";
            if (isSucc) {
                detailHtml = `<div class="text-snippet-preview" title="${escapeHtml(it.text_snippet || '')}">${escapeHtml(it.text_snippet || 'متن پیاده‌سازی شده')}</div>`;
            } else if (isFail) {
                detailHtml = `<div class="error-snippet-badge" title="${escapeHtml(it.error || '')}">${escapeHtml(it.error || 'خطا در دریافت متن')}</div>`;
            } else {
                detailHtml = `<span style="color:var(--text-dim);">-</span>`;
            }

            return `
                <tr>
                    <td>${escapeHtml(it.custom_id)}</td>
                    <td><strong>${escapeHtml(it.stem)}</strong></td>
                    <td>${toPersianDigits(it.chunk_index + 1)}</td>
                    <td>${timeRange}</td>
                    <td>${statusBadge}</td>
                    <td>${detailHtml}</td>
                </tr>
            `;
        }).join("");
    }

    const actionsBox = document.getElementById("inspectJobActions");
    if (summary.failed_items > 0) {
        actionsBox.innerHTML = `
            <button type="button" class="btn-primary btn-sm" onclick="retryFailedJob('${escapeHtml(job.job_id)}'); closeInspectModal();">
                ارسال مجدد ${toPersianDigits(summary.failed_items)} قطعه ناموفق
            </button>
        `;
    } else {
        actionsBox.innerHTML = "";
    }

    document.getElementById("modalBatchJobInspect").classList.remove("hidden");
};

function closeInspectModal() {
    document.getElementById("modalBatchJobInspect").classList.add("hidden");
}

async function openManifestModal() {
    const modal = document.getElementById("modalBatchManifest");
    const tbody = document.getElementById("manifestTableBody");
    const sumText = document.getElementById("manifestSummaryText");

    modal.classList.remove("hidden");
    tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;">در حال بارگذاری کَش گوگل...</td></tr>`;

    try {
        const res = await apiFetch("/api/batch/manifest");
        const data = await res.json();
        const entries = data.manifest || [];

        sumText.textContent = `${toPersianDigits(entries.length)} فایل در حافظه کَش گوگل ثبت شده است.`;

        if (entries.length === 0) {
            tbody.innerHTML = `<tr><td colspan="5" style="text-align:center;">هیچ فایلی در حافظه موقت گوگل وجود ندارد.</td></tr>`;
            return;
        }

        tbody.innerHTML = entries.map(e => `
            <tr>
                <td>
                    <strong>${escapeHtml(e.stem || "جلسه")}</strong>
                    <div style="font-size:0.78rem; color:var(--text-muted); margin-top:2px;">
                        قطعه ${toPersianDigits((e.chunk_index !== undefined ? e.chunk_index : 0) + 1)} (${escapeHtml(e.chunk_name || e.local_path)})
                    </div>
                </td>
                <td><code>${escapeHtml(e.google_file_name)}</code></td>
                <td>${toPersianDigits(e.remaining_hours)} ساعت</td>
                <td>${e.is_expired ? '<span class="session-status status-missing">منقضی</span>' : '<span class="session-status status-transcribed">معتبر</span>'}</td>
                <td style="text-align:center;">
                    <button type="button" class="btn-icon-danger" onclick="deleteSingleCachedFile('${escapeHtml(e.google_file_name)}', '${escapeHtml(e.stem || '')}')" title="حذف دائمی این قطعه از گوگل" aria-label="حذف قطعه">
                        ${window.icon("trash", "ui-icon-sm")}
                    </button>
                </td>
            </tr>
        `).join("");
    } catch (err) {
        tbody.innerHTML = `<tr><td colspan="5" style="text-align:center; color:var(--danger);">خطا در دریافت کَش: ${escapeHtml(err.message)}</td></tr>`;
    }
}
window.openManifestModal = openManifestModal;

function closeManifestModal() {
    document.getElementById("modalBatchManifest").classList.add("hidden");
}

async function deleteSingleCachedFile(googleFileName, stem) {
    const nameLabel = stem ? `جلسه "${stem}"` : googleFileName;
    const confirmed = confirm(`آیا از حذف دائم ${nameLabel} (${googleFileName}) از سرورهای گوگل اطمینان دارید؟`);
    if (!confirmed) return;
    try {
        showToast("در حال حذف فایل از سرور گوگل...", "info");
        const res = await apiFetch("/api/batch/manifest/delete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ google_file_name: googleFileName })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در حذف فایل");
        showToast("فایل با موفقیت از سرور گوگل حذف گردید.", "success");
        await openManifestModal();
        updateBatchKpiStats(activeBatchJobsList);
    } catch (err) {
        showToast(err.message, "danger");
    }
}
window.deleteSingleCachedFile = deleteSingleCachedFile;

async function clearEntireManifestCache() {
    const confirmed = confirm("آیا از پاکسازی کامل تمامی فایل‌های کَش‌شده در سرورهای ابری گوگل اطمینان دارید؟\nاین عملیات تمامی قطعات صوتی را به طور دائمی از گوگل حذف خواهد کرد.");
    if (!confirmed) return;
    try {
        showToast("در حال پاکسازی کامل فایل‌ها از سرور گوگل...", "info");
        const res = await apiFetch("/api/batch/manifest/clear", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در پاکسازی");
        showToast(data.message || "کش ابری گوگل با موفقیت پاکسازی شد.", "success");
        await openManifestModal();
        updateBatchKpiStats(activeBatchJobsList);
    } catch (err) {
        showToast(err.message, "danger");
    }
}

async function syncManifestWithCloud() {
    try {
        showToast("در حال استعلام و شناسایی فایل‌ها از سرور گوگل...", "info");
        const res = await apiFetch("/api/batch/manifest/sync", { method: "POST" });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در استعلام");
        if (data.status === "synced") {
            showToast(`همگام‌سازی ابری انجام شد (${toPersianDigits(data.cloud_files_count || 0)} فایل روی سرور گوگل تایید شد).`, "success");
        } else {
            showToast(data.error || "خطا در همگام‌سازی", "warning");
        }
        await openManifestModal();
        updateBatchKpiStats(activeBatchJobsList);
    } catch (err) {
        showToast(err.message, "danger");
    }
}

async function pruneManifestExpired() {
    try {
        const res = await apiFetch("/api/batch/manifest/prune", { method: "POST" });
        const data = await res.json();
        showToast(`${toPersianDigits(data.pruned_count || 0)} فایل منقضی‌شده از سرور گوگل پاکسازی شد.`, "success");
        await openManifestModal();
        updateBatchKpiStats(activeBatchJobsList);
    } catch (err) {
        showToast(err.message, "danger");
    }
}

function formatSecondsToHms(totalSeconds) {
    const sec = Math.max(0, Math.round(totalSeconds));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
}

window.copyTextToClipboard = function(text) {
    navigator.clipboard.writeText(text);
    showToast("شناسه کپی شد.", "success");
};

// -----------------------------------------------------------------------------
// EVENT LISTENERS & SETUP
// -----------------------------------------------------------------------------

function setupBatchHubListeners() {
    const btnTopStart = document.getElementById("btnBatchTopStart");
    if (btnTopStart) {
        btnTopStart.addEventListener("click", () => {
            launchBatchProcessing();
        });
    }

    const btnSyncAll = document.getElementById("btnBatchSyncAll");
    if (btnSyncAll) {
        btnSyncAll.addEventListener("click", async () => {
            showToast("در حال استعلام وضعیت تمام وظایف از گوگل...", "info");
            try {
                const res = await apiFetch("/api/batch/sync", { method: "POST" });
                if (!res.ok) throw new Error("استعلام وضعیت با خطا مواجه شد.");
                const data = await res.json();
                const jobsObj = data.jobs || (data.result && data.result.jobs) || {};
                const jobKeys = Object.keys(jobsObj);
                const statusVal = data.status || (data.result && data.result.status);
                if (statusVal === "empty" || jobKeys.length === 0) {
                    showToast("هیچ پردازش ابری فعالی در سرور گوگل ثبت نشده است. برای پردازش، ابتدا فایل‌ها را به صف اضافه کرده و دکمه 'شروع پردازش' را بزنید.", "warning");
                } else {
                    showToast(`استعلام وضعیت انجام شد (${toPersianDigits(jobKeys.length)} پردازش ثبت شده).`, "success");
                }
                await loadBatchJobs();
                await loadSchedule(activeScheduleFilter === "all_semester");
                await loadVoiceFiles();
            } catch (err) {
                showToast(err.message, "danger");
            }
        });
    }

    const btnOpenManifest = document.getElementById("btnOpenBatchManifestModal");
    if (btnOpenManifest) btnOpenManifest.addEventListener("click", openManifestModal);

    const btnCloseManifest = document.getElementById("btnCloseManifestModal");
    if (btnCloseManifest) btnCloseManifest.addEventListener("click", closeManifestModal);

    const btnCancelManifest = document.getElementById("btnCancelManifestModal");
    if (btnCancelManifest) btnCancelManifest.addEventListener("click", closeManifestModal);

    const btnPruneManifest = document.getElementById("btnPruneManifestExpired");
    if (btnPruneManifest) btnPruneManifest.addEventListener("click", pruneManifestExpired);

    const btnClearManifest = document.getElementById("btnClearManifestAll");
    if (btnClearManifest) btnClearManifest.addEventListener("click", clearEntireManifestCache);

    const btnSyncManifest = document.getElementById("btnSyncManifestCloud");
    if (btnSyncManifest) btnSyncManifest.addEventListener("click", syncManifestWithCloud);

    const btnCloseInspect = document.getElementById("btnCloseInspectModal");
    if (btnCloseInspect) btnCloseInspect.addEventListener("click", closeInspectModal);

    const btnCancelInspect = document.getElementById("btnCancelInspectModal");
    if (btnCancelInspect) btnCancelInspect.addEventListener("click", closeInspectModal);

    const btnQueueAdd = document.getElementById("btnQueueAddUnprocessed");
    if (btnQueueAdd) btnQueueAdd.addEventListener("click", addAllUnprocessedToQueue);

    const btnQueueAddAll = document.getElementById("btnQueueAddAll");
    if (btnQueueAddAll) btnQueueAddAll.addEventListener("click", addAllFilesToQueue);

    const btnRefreshBatchVoice = document.getElementById("btnRefreshBatchVoice");
    if (btnRefreshBatchVoice) {
        btnRefreshBatchVoice.addEventListener("click", async () => {
            showToast("در حال به‌روزرسانی لیست فایل‌ها...", "info");
            await loadVoiceFiles();
            renderBatchAvailableFilesList();
        });
    }

    const btnQueueClear = document.getElementById("btnQueueClearAll");
    if (btnQueueClear) btnQueueClear.addEventListener("click", clearBatchQueue);

    const btnLaunch = document.getElementById("btnLaunchBatchJob");
    if (btnLaunch) btnLaunch.addEventListener("click", launchBatchProcessing);

    const btnCopyLogs = document.getElementById("btnCopyBatchLogs");
    if (btnCopyLogs) {
        btnCopyLogs.addEventListener("click", () => {
            const body = document.getElementById("batchConsoleOutput");
            if (body) {
                navigator.clipboard.writeText(body.innerText);
                showToast("گزارش عملیات در کلیپ‌بورد کپی شد.", "success");
            }
        });
    }

    // Filter Chips for Batch Jobs
    const jobChips = document.querySelectorAll("[data-job-filter]");
    jobChips.forEach(chip => {
        chip.addEventListener("click", () => {
            jobChips.forEach(c => c.classList.remove("active"));
            chip.classList.add("active");
            currentBatchJobFilter = chip.dataset.jobFilter;
            if (window.UIEffects) window.UIEffects.syncIndicators();
            renderFilteredBatchJobs();
        });
    });

    // Upload Tab Integration Buttons
    const btnGoToQueue = document.getElementById("btnGoToBatchQueue");
    if (btnGoToQueue) {
        btnGoToQueue.addEventListener("click", () => {
            if (batchQueue.length === 0 && currentVoiceFiles && currentVoiceFiles.length > 0) {
                addAllUnprocessedToQueue();
            }
            const tabBatch = document.querySelector('[data-tab="tabBatch"]');
            if (tabBatch) tabBatch.click();
        });
    }

    const btnAddAllToQueue = document.getElementById("btnUploadAddAllToQueue");
    if (btnAddAllToQueue) {
        btnAddAllToQueue.addEventListener("click", () => {
            addAllUnprocessedToQueue();
            const tabBatch = document.querySelector('[data-tab="tabBatch"]');
            if (tabBatch) tabBatch.click();
        });
    }
}

async function loadBatchHub() {
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        try {
            const res = await apiFetch("/api/voice/files");
            const data = await res.json();
            currentVoiceFiles = data.files || [];
        } catch {}
    }
    await loadBatchModels();
    renderBatchAvailableFilesList();
    renderBatchQueue();
    await loadBatchJobs();
    await checkActiveBatchTask();
}

async function checkActiveBatchTask() {
    try {
        const res = await apiFetch("/api/batch/active-task");
        if (res.ok) {
            const data = await res.json();
            if (data.active_task) {
                if (data.active_task.status === "running") {
                    attachBatchEventStream(data.active_task.task_id);
                } else if (data.active_task.status === "completed" || data.active_task.status === "failed") {
                    handleBatchLiveEvent({ stage: data.active_task.status, task: data.active_task });
                }
            }
        }
    } catch {}
}
