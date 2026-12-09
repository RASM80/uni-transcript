/**
 * mobile.js - Mobile Application Controller for Uni-Transcript
 * 
 * Provides responsive touch-first interactions, bottom navigation,
 * in-browser live lecture audio recorder with dynamic codec detection,
 * synchronized transcript reader with range audio playback,
 * bottom-sheet modals, and integration with UploadManager.
 */

(function () {
    "use strict";

    let currentScheduleData = null;
    let activeFilter = "default";
    let activeCourseFilter = "all";
    let mediaRecorder = null;
    let recordedChunks = [];
    let recordTimerInterval = null;
    let recordSeconds = 0;
    let currentRecordingBlob = null;
    let currentAudioElement = null;
    let currentAudioFilename = null;
    let audioSpeedIndex = 0;
    const speedList = [1.0, 1.25, 1.5, 2.0];
    let transcriptFontSize = 14;

    function toPersianDigits(num) {
        if (num === null || num === undefined) return "";
        if (window.I18n && typeof window.I18n.formatDigits === "function") {
            return window.I18n.formatDigits(num);
        }
        const farsi = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
        return String(num).replace(/[0-9]/g, w => farsi[+w]);
    }

    function escapeHtml(str) {
        if (!str) return "";
        return String(str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    const mobileToastRecentMap = new Map();

    function showToast(msg, type = "info") {
        if (!msg) return;
        const container = document.getElementById("mobileToastContainer");
        if (!container) return;

        const cleanMsg = String(msg).trim();
        if (!cleanMsg) return;

        const now = Date.now();
        const existing = mobileToastRecentMap.get(cleanMsg);
        if (existing && (now - existing.timestamp < 3500)) {
            if (existing.element && existing.element.parentNode) {
                clearTimeout(existing.timer);
                existing.timer = setTimeout(() => {
                    existing.element.style.opacity = "0";
                    existing.element.style.transform = "translateY(-10px)";
                    setTimeout(() => existing.element.remove(), 200);
                }, 3000);
                return;
            }
        }

        while (container.children.length >= 3) {
            container.firstElementChild.remove();
        }

        const toast = document.createElement("div");
        toast.className = `mobile-toast toast-${type}`;
        toast.textContent = cleanMsg;
        container.appendChild(toast);

        const timer = setTimeout(() => {
            toast.style.opacity = "0";
            toast.style.transform = "translateY(-10px)";
            setTimeout(() => toast.remove(), 200);
        }, 3500);

        mobileToastRecentMap.set(cleanMsg, { timestamp: now, element: toast, timer: timer });
    }
    window.showToast = showToast;

    async function apiFetch(url, options = {}) {
        options.headers = options.headers || {};
        const resolvedUrl = (window.apiUrl && typeof window.apiUrl === "function") ? window.apiUrl(url) : url;
        const res = await fetch(resolvedUrl, options);
        if (res.status === 401) {
            showLoginScreen();
            throw new Error("Authentication required");
        }
        return res;
    }
    window.apiFetch = apiFetch;

    // ==============================================================================
    // INITIALIZATION & AUTH
    // ==============================================================================
    document.addEventListener("DOMContentLoaded", () => {
        initAuth();
        setupNavigation();
        setupUploadAndRecorder();
        setupTranscripts();
        setupBatchActions();
        setupMoreMenu();
        initMobileUploadManager();
    });

    async function initAuth() {
        try {
            const res = await fetch("/api/auth/verify");
            const authData = res.ok ? await res.json() : {};
            if (res.ok && authData.authenticated) {
                showAppScreen();
                loadInitialData();
            } else {
                showLoginScreen();
            }
        } catch {
            showLoginScreen();
        }

        const loginForm = document.getElementById("formMobileLogin");
        if (loginForm) {
            loginForm.addEventListener("submit", async (e) => {
                e.preventDefault();
                const pinInput = document.getElementById("inputMobilePin");
                const pin = pinInput.value.trim();
                const errBox = document.getElementById("mobileLoginError");
                errBox.classList.add("hidden");

                try {
                    const res = await fetch("/api/auth/login", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ pin })
                    });
                    if (res.ok) {
                        showAppScreen();
                        loadInitialData();
                    } else {
                        const err = await res.json();
                        errBox.textContent = err.detail || "رمز عبور اشتباه است.";
                        errBox.classList.remove("hidden");
                        if (window.UIEffects) window.UIEffects.triggerShake(pinInput);
                    }
                } catch {
                    errBox.textContent = "خطا در اتصال به سرور.";
                    errBox.classList.remove("hidden");
                }
            });
        }
    }

    function showLoginScreen() {
        document.getElementById("mobileLoginScreen").classList.remove("hidden");
        document.getElementById("mobileAppScreen").classList.add("hidden");
    }
    window.showLoginScreen = showLoginScreen;

    function showAppScreen() {
        document.getElementById("mobileLoginScreen").classList.add("hidden");
        document.getElementById("mobileAppScreen").classList.remove("hidden");
        window.requestAnimationFrame(() => {
            if (window.UIEffects) window.UIEffects.syncIndicators();
        });
    }

    function loadInitialData() {
        fetchSchedule();
        checkGeoGuard();
        loadBatchStatus();
        loadTranscriptsList();
    }

    // ==============================================================================
    // NAVIGATION CONTROLLER
    // ==============================================================================
    function setupNavigation() {
        const navBtns = document.querySelectorAll(".b-nav-item");
        navBtns.forEach(btn => {
            btn.addEventListener("click", () => {
                const targetPane = btn.getAttribute("data-target");
                if (!targetPane) return;

                navBtns.forEach(b => b.classList.remove("active"));
                btn.classList.add("active");

                document.querySelectorAll(".mobile-pane").forEach(p => p.classList.remove("active"));
                const activePane = document.getElementById(targetPane);
                if (activePane) activePane.classList.add("active");

                if (window.UIEffects) {
                    window.requestAnimationFrame(() => window.UIEffects.syncIndicators());
                }

                if (targetPane === "paneBatch") {
                    loadBatchStatus();
                } else if (targetPane === "paneTranscripts") {
                    loadTranscriptsList();
                } else if (targetPane === "paneSchedule") {
                    fetchSchedule();
                }
            });
        });

        // Bottom Sheet Close Handlers
        document.getElementById("btnCloseSheet").addEventListener("click", closeBottomSheet);
        document.getElementById("mobileBottomSheet").addEventListener("click", (e) => {
            if (e.target === document.getElementById("mobileBottomSheet")) closeBottomSheet();
        });

        document.getElementById("btnCloseUploadSheet").addEventListener("click", closeUploadSheet);
        document.getElementById("mobileUploadSheet").addEventListener("click", (e) => {
            if (e.target === document.getElementById("mobileUploadSheet")) closeUploadSheet();
        });

        document.getElementById("mobileUploadPill").addEventListener("click", openUploadSheet);
        document.getElementById("btnMobileClearCompleted").addEventListener("click", () => {
            if (window.UploadManager) UploadManager.clearCompleted();
        });

        // Geo Retry
        const btnRetry = document.getElementById("btnRetryMobileGeo");
        if (btnRetry) btnRetry.addEventListener("click", checkGeoGuard);
    }

    function openBottomSheet(title, htmlContent) {
        document.getElementById("sheetTitle").textContent = title;
        document.getElementById("sheetBody").innerHTML = htmlContent;
        document.getElementById("mobileBottomSheet").classList.remove("hidden");
    }

    function closeBottomSheet() {
        document.getElementById("mobileBottomSheet").classList.add("hidden");
    }

    function openUploadSheet() {
        document.getElementById("mobileUploadSheet").classList.remove("hidden");
    }

    function closeUploadSheet() {
        document.getElementById("mobileUploadSheet").classList.add("hidden");
    }

    // ==============================================================================
    // GEO-GUARD CHECK
    // ==============================================================================
    async function checkGeoGuard() {
        const pill = document.getElementById("mobileGeoPill");
        const text = document.getElementById("mobileGeoText");
        const alertBanner = document.getElementById("mobileIranAlert");

        try {
            const res = await apiFetch("/api/status");
            const payload = await res.json();
            if (payload.root_path && window.I18n && typeof window.I18n.setBasePath === "function") {
                window.I18n.setBasePath(payload.root_path);
            }
            if (window.I18n && payload.ui_language && window.I18n.getLang() !== payload.ui_language) {
                window.I18n.setLang(payload.ui_language);
            }
            const data = payload.geo || {};
            if (data.is_iran) {
                pill.className = "mobile-status-pill iran";
                text.textContent = "IR";
                alertBanner.classList.remove("hidden");
            } else if (data.status === "disabled") {
                pill.className = "mobile-status-pill online";
                text.textContent = window.I18n ? window.I18n.t("geo_disabled", "Direct") : "Direct";
                alertBanner.classList.add("hidden");
            } else if (data.status === "ok") {
                pill.className = "mobile-status-pill online";
                text.textContent = data.country || "OK";
                alertBanner.classList.add("hidden");
            } else {
                pill.className = "mobile-status-pill checking";
                text.textContent = "...";
                alertBanner.classList.add("hidden");
            }
        } catch {
            pill.className = "mobile-status-pill checking";
            text.textContent = "نامشخص";
        }
    }

    // ==============================================================================
    // SCHEDULE & ATTENDANCE PANE
    // ==============================================================================
    async function fetchSchedule() {
        const list = document.getElementById("mobileSessionsList");
        try {
            const res = await apiFetch("/api/schedule?include_far_future=true");
            currentScheduleData = await res.json();
            renderScheduleFilters();
            renderScheduleCards();
            updateUploadDropdowns();
        } catch (e) {
            list.innerHTML = `<div class="mobile-loading-spinner">خطا در بارگذاری تقویم: ${e.message}</div>`;
        }
    }
    window.fetchSchedule = fetchSchedule;

    function renderScheduleFilters() {
        if (!currentScheduleData) return;
        const todayDateEl = document.getElementById("mobileTodayDate");
        if (todayDateEl) {
            const todaySess = (currentScheduleData.sessions || []).find(s => s.is_today);
            if (todaySess) {
                todayDateEl.textContent = `${todaySess.day_name} ${toPersianDigits(todaySess.jalali_formatted || todaySess.jalali_date)}`;
            } else if (currentScheduleData.semester && currentScheduleData.semester.name) {
                todayDateEl.textContent = currentScheduleData.semester.name;
            }
        }

        const courseSelect = document.getElementById("selectMobileScheduleCourse");
        if (courseSelect && currentScheduleData.courses) {
            const currentVal = courseSelect.value;
            courseSelect.innerHTML = `<option value="all">همه دروس (${toPersianDigits(currentScheduleData.courses.length)} درس)</option>` +
                currentScheduleData.courses.map(c => `<option value="${c.id}">${c.title}</option>`).join("");
            courseSelect.value = currentVal || "all";
            courseSelect.onchange = () => {
                activeCourseFilter = courseSelect.value;
                renderScheduleCards();
            };
        }

        const chips = document.querySelectorAll(".m-chip");
        chips.forEach(chip => {
            chip.onclick = () => {
                chips.forEach(c => c.classList.remove("active"));
                chip.classList.add("active");
                activeFilter = chip.getAttribute("data-filter");
                renderScheduleCards();
            };
        });

        const refreshBtn = document.getElementById("btnRefreshMobileSchedule");
        if (refreshBtn) refreshBtn.onclick = fetchSchedule;
    }

    function renderScheduleCards() {
        const container = document.getElementById("mobileSessionsList");
        if (!container || !currentScheduleData || !currentScheduleData.sessions) return;

        let filtered = currentScheduleData.sessions;

        if (activeCourseFilter !== "all") {
            filtered = filtered.filter(s => s.course_id === activeCourseFilter);
        }

        if (activeFilter === "today") {
            filtered = filtered.filter(s => s.is_today);
        } else if (activeFilter === "Missing Recording") {
            filtered = filtered.filter(s => s.state === "Missing Recording");
        } else if (activeFilter === "Recorded & Transcribed") {
            filtered = filtered.filter(s => s.state === "Recorded & Transcribed");
        } else if (activeFilter === "Cancelled / Off") {
            filtered = filtered.filter(s => s.state === "Cancelled / Off");
        } else if (activeFilter === "default") {
            filtered = filtered.filter(s => s.is_past || s.is_today || s.is_future_week);
        }

        if (filtered.length === 0) {
            container.innerHTML = `<div class="mobile-loading-spinner">جلسه‌ای با این مشخصات یافت نشد.</div>`;
            return;
        }

        container.innerHTML = filtered.map((s, idx) => {
            let badgeClass = "missing";
            let stateLabel = `${window.icon("x-circle", "ui-icon-sm")}<span>بدون صوت</span>`;
            if (s.state === "Recorded & Transcribed") {
                badgeClass = "transcribed";
                stateLabel = `${window.icon("check-circle", "ui-icon-sm")}<span>پیاده‌شده</span>`;
            } else if (s.state === "Cancelled / Off") {
                badgeClass = "cancelled";
                stateLabel = `${window.icon("ban", "ui-icon-sm")}<span>تعطیل</span>`;
            } else if (s.state === "Pending Processing") {
                badgeClass = "pending";
                stateLabel = `${window.icon("clock", "ui-icon-sm")}<span>در انتظار پردازش</span>`;
            }

            const todayClass = s.is_today ? "is-today" : "";
            const todayBadge = s.is_today
                ? `<span class="m-today-pill">${window.icon("bell", "ui-icon-sm")} امروز</span>`
                : "";

            const timeRange = (s.start_time && s.end_time) ? `${s.start_time} - ${s.end_time}` : (s.start_time || "نامشخص");
            const instructorLabel = s.instructor || "استاد نامشخص";

            const audioCount = s.audio_files && s.audio_files.length > 0 ?
                `<div class="session-card-audio">${window.icon("file-audio", "ui-icon-sm")}<span>${toPersianDigits(s.audio_files.length)} فایل صوتی</span></div>` : "";

            return `
                <div class="m-session-card stagger-item ${todayClass}" style="--i:${idx}; border-inline-start-color: ${s.course_color || 'var(--accent-indigo)'};" data-session-key="${escapeHtml(s.course_id)}:${escapeHtml(s.jalali_date)}">
                    <div class="session-card-header">
                        <span class="session-card-course">${todayBadge}${escapeHtml(s.course_title)}</span>
                        <span class="session-status-badge ${badgeClass}">${stateLabel}</span>
                    </div>
                    <div class="session-card-details tabular-nums">
                        <span>${window.icon("calendar", "ui-icon-sm")} ${escapeHtml(s.day_name || "")} ${toPersianDigits(s.jalali_formatted || s.jalali_date || "")}</span>
                        <span>${window.icon("clock", "ui-icon-sm")} ${toPersianDigits(timeRange)}</span>
                        <span>${window.icon("graduation-cap", "ui-icon-sm")} ${escapeHtml(instructorLabel)}</span>
                    </div>
                    ${audioCount}
                </div>
            `;
        }).join("");

        container.querySelectorAll(".m-session-card").forEach(card => {
            card.onclick = () => {
                const key = card.getAttribute("data-session-key");
                const [cId, jDate] = key.split(":");
                const sess = currentScheduleData.sessions.find(s => s.course_id === cId && s.jalali_date === jDate);
                if (sess) showSessionBottomSheet(sess);
            };
        });
    }

    function showSessionBottomSheet(s) {
        let audioListHtml = "<p style='color:var(--text-muted);font-size:12px;'>هنوز فایلی متصل نشده است.</p>";
        if (s.audio_details && s.audio_details.length > 0) {
            audioListHtml = s.audio_details.map(ad => {
                let badge = "";
                if (ad.is_transcribed) {
                    const m = ad.model_display || ad.model || "Gemini";
                    const dt = ad.completed_at_jalali ? toPersianDigits(ad.completed_at_jalali) : "";
                    badge = `<span class="m-audio-badge m-audio-badge-ok">${window.icon("check-circle", "ui-icon-sm")} پیاده‌شده (${escapeHtml(m)}${dt ? " - " + dt : ""})</span>`;
                } else {
                    badge = `<span class="m-audio-badge m-audio-badge-pending">${window.icon("clock", "ui-icon-sm")} در انتظار پیاده‌سازی</span>`;
                }
                return `
                    <div style="display:flex;align-items:center;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--border-subtle);">
                        <div style="display:flex; flex-direction:column;">
                            <span class="ltr-mono" style="font-weight:600;font-size:12px;">${escapeHtml(ad.filename)}</span>
                            ${badge}
                        </div>
                        <button type="button" class="btn-unlink-audio btn-mobile-secondary btn-sm" data-course="${escapeHtml(s.course_id)}" data-date="${escapeHtml(s.jalali_date)}" data-file="${escapeHtml(ad.filename)}">قطع اتصال</button>
                    </div>
                `;
            }).join("");
        } else if (s.audio_files && s.audio_files.length > 0) {
            audioListHtml = s.audio_files.map(f => `
                <div style="display:flex;align-items:center;justify-content:space-between;padding:6px 0;border-bottom:1px solid var(--border-subtle);">
                    <span class="ltr-mono" style="font-weight:600;font-size:12px;">${escapeHtml(f)}</span>
                    <button type="button" class="btn-unlink-audio btn-mobile-secondary btn-sm" data-course="${escapeHtml(s.course_id)}" data-date="${escapeHtml(s.jalali_date)}" data-file="${escapeHtml(f)}">قطع اتصال</button>
                </div>
            `).join("");
        }

        const transcriptBtn = s.state === "Recorded & Transcribed" ? `
            <button type="button" id="btnGoToTranscript" class="btn-mobile-primary btn-block" style="margin-top:12px;">
                ${window.icon("file-text")}
                <span>مشاهده متن و پخش صوت</span>
            </button>
        ` : "";

        const cancelToggleLabel = s.state === "Cancelled / Off" ? "فعال کردن مجدد جلسه (لغو تعطیلی)" : "ثبت به عنوان تعطیل یا لغو جلسه";
        const timeRange = (s.start_time && s.end_time) ? `${s.start_time} - ${s.end_time}` : (s.start_time || "نامشخص");

        const content = `
            <div style="display:flex;flex-direction:column;gap:12px;">
                <div>
                    <h3 style="font-size:16px;font-weight:700;">${escapeHtml(s.course_title)}</h3>
                    <p class="tabular-nums" style="color:var(--text-muted);font-size:12px;">${escapeHtml(s.day_name || "")} ${toPersianDigits(s.jalali_formatted || s.jalali_date || "")} • ساعت ${toPersianDigits(timeRange)}</p>
                </div>
                
                <div style="background:var(--bg-elevated);padding:12px;border-radius:var(--radius-md);border:1px solid var(--border-subtle);">
                    <strong style="display:block;margin-bottom:6px;font-size:12px;">فایل‌های صوتی متصل:</strong>
                    ${audioListHtml}
                </div>

                ${transcriptBtn}

                <button type="button" id="btnToggleCancelSession" class="btn-mobile-secondary btn-block">
                    ${cancelToggleLabel}
                </button>
            </div>
        `;

        openBottomSheet("جزئیات جلسه آموزشی", content);

        const btnCancel = document.getElementById("btnToggleCancelSession");
        if (btnCancel) {
            btnCancel.onclick = async () => {
                const isCancelled = s.state !== "Cancelled / Off";
                try {
                    const res = await apiFetch("/api/schedule/override", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            course_id: s.course_id,
                            date_jalali: s.jalali_date,
                            session_key: s.session_key || undefined,
                            is_cancelled: isCancelled,
                            reason: "Updated from mobile"
                        })
                    });
                    if (!res.ok) {
                        const errD = await res.json().catch(() => ({}));
                        throw new Error(errD.detail || "خطا در تغییر وضعیت جلسه");
                    }
                    showToast(isCancelled ? "جلسه به عنوان تعطیل علامت‌گذاری شد." : "جلسه مجدداً فعال شد.", "info");
                    closeBottomSheet();
                    fetchSchedule();
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                }
            };
        }

        document.querySelectorAll(".btn-unlink-audio").forEach(b => {
            b.onclick = async () => {
                const c = b.getAttribute("data-course");
                const d = b.getAttribute("data-date");
                const f = b.getAttribute("data-file");
                try {
                    await apiFetch("/api/sessions/unlink", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ course_id: c, date_jalali: d, audio_file: f })
                    });
                    showToast("اتصال فایل با موفقیت لغو شد.", "success");
                    closeBottomSheet();
                    fetchSchedule();
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                }
            };
        });

        const btnTrans = document.getElementById("btnGoToTranscript");
        if (btnTrans && s.audio_files && s.audio_files.length > 0) {
            btnTrans.onclick = () => {
                closeBottomSheet();
                const transNav = document.querySelector('.b-nav-item[data-target="paneTranscripts"]');
                if (transNav) transNav.click();
                const stem = s.audio_files[0].replace(/\.[^/.]+$/, "");
                const transSelect = document.getElementById("selectMobileTranscript");
                if (transSelect) {
                    transSelect.value = stem;
                    loadTranscriptContent(stem);
                }
            };
        }
    }

    function updateUploadDropdowns() {
        if (!currentScheduleData || !currentScheduleData.courses) return;
        const courseSelect = document.getElementById("selectMobileUploadCourse");
        const sessionSelect = document.getElementById("selectMobileUploadSession");
        const dateInput = document.getElementById("inputMobileUploadDate");

        if (courseSelect) {
            courseSelect.innerHTML = currentScheduleData.courses.map(c => `<option value="${c.id}">${c.title}</option>`).join("");
            courseSelect.onchange = () => updateSessionDropdown(courseSelect.value);
            if (currentScheduleData.courses.length > 0) {
                updateSessionDropdown(currentScheduleData.courses[0].id);
            }
        }

        if (sessionSelect) {
            sessionSelect.onchange = () => {
                if (sessionSelect.value && sessionSelect.value !== "custom") {
                    dateInput.value = sessionSelect.value;
                }
            };
        }
    }

    function updateSessionDropdown(courseId) {
        const sessionSelect = document.getElementById("selectMobileUploadSession");
        const dateInput = document.getElementById("inputMobileUploadDate");
        if (!sessionSelect || !currentScheduleData || !currentScheduleData.sessions) return;

        const sessions = currentScheduleData.sessions.filter(s => s.course_id === courseId);
        if (sessions.length === 0) {
            sessionSelect.innerHTML = `<option value="custom">ورود دستی تاریخ</option>`;
            return;
        }

        sessionSelect.innerHTML = sessions.map(s => {
            let note = "";
            if (s.state === "Missing Recording") note = " [بدون صوت]";
            else if (s.state === "Recorded & Transcribed") note = " [پیاده‌شده]";
            else if (s.is_today) note = " [امروز]";
            return `<option value="${s.jalali_date}">${s.jalali_formatted} (${s.day_name})${note}</option>`;
        }).join("") + `<option value="custom">ورود دستی تاریخ دیگر...</option>`;

        if (sessions.length > 0 && dateInput) {
            dateInput.value = sessions[0].jalali_date;
        }
    }

    // ==============================================================================
    // UPLOAD & IN-BROWSER AUDIO RECORDER
    // ==============================================================================
    function setupUploadAndRecorder() {
        const fileInput = document.getElementById("mobileFileInput");
        if (fileInput) {
            fileInput.addEventListener("change", () => {
                if (fileInput.files && fileInput.files.length > 0) {
                    handleMobileUploadFiles(Array.from(fileInput.files));
                }
            });
        }

        const btnToggleRec = document.getElementById("btnToggleRecord");
        if (btnToggleRec) {
            btnToggleRec.addEventListener("click", toggleLiveRecording);
        }

        const btnSaveRec = document.getElementById("btnSaveAndUploadRecording");
        if (btnSaveRec) {
            btnSaveRec.addEventListener("click", saveAndUploadRecording);
        }

        const btnDiscardRec = document.getElementById("btnDiscardRecording");
        if (btnDiscardRec) {
            btnDiscardRec.addEventListener("click", discardRecording);
        }
    }

    function handleMobileUploadFiles(files) {
        if (!files || files.length === 0) return;
        const courseSelect = document.getElementById("selectMobileUploadCourse");
        const sessionSelect = document.getElementById("selectMobileUploadSession");
        const inputDate = document.getElementById("inputMobileUploadDate");
        const fileInput = document.getElementById("mobileFileInput");

        const courseId = courseSelect ? courseSelect.value : "";
        const courseName = courseSelect && courseSelect.selectedIndex >= 0 ? courseSelect.options[courseSelect.selectedIndex].text : "";
        let dateJalali = inputDate ? inputDate.value.trim() : "";
        if (!dateJalali && sessionSelect && sessionSelect.value && sessionSelect.value !== "custom") {
            dateJalali = sessionSelect.value;
        }

        if (fileInput) fileInput.value = ""; // Free immediately!

        if (typeof UploadManager !== "undefined") {
            const count = UploadManager.enqueue(files, {
                courseId: courseId,
                courseName: courseName,
                sessionDate: dateJalali
            });
            if (count > 0) {
                showToast(`${toPersianDigits(count)} فایل به صف ارسال افزوده شد.`, "info");
                openUploadSheet();
            }
        }
    }

    async function toggleLiveRecording() {
        const btn = document.getElementById("btnToggleRecord");
        const label = document.getElementById("recordBtnLabel");
        const dot = document.getElementById("recPulseIndicator");
        const status = document.getElementById("recStatusText");

        if (mediaRecorder && mediaRecorder.state === "recording") {
            // STOP RECORDING
            mediaRecorder.stop();
            clearInterval(recordTimerInterval);
            dot.classList.remove("recording");
            btn.classList.remove("is-active");
            label.textContent = "ضبط مجدد";
            status.textContent = "ضبط به پایان رسید. آماده ارسال.";
            return;
        }

        // START RECORDING
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: {
                    channelCount: 1,
                    sampleRate: 24000,
                    echoCancellation: true,
                    noiseSuppression: true
                }
            });

            // Codec Ladder detection for iOS Safari vs Android Chrome
            const candidateTypes = [
                "audio/mp4;codecs=mp4a.40.2",
                "audio/mp4",
                "audio/webm;codecs=opus",
                "audio/webm",
                "audio/ogg;codecs=opus"
            ];
            let selectedMime = "";
            for (const t of candidateTypes) {
                if (window.MediaRecorder && MediaRecorder.isTypeSupported(t)) {
                    selectedMime = t;
                    break;
                }
            }

            const options = selectedMime ? { mimeType: selectedMime, audioBitsPerSecond: 32000 } : {};
            mediaRecorder = new MediaRecorder(stream, options);
            recordedChunks = [];

            mediaRecorder.ondataavailable = (e) => {
                if (e.data && e.data.size > 0) {
                    recordedChunks.push(e.data);
                }
            };

            mediaRecorder.onstop = () => {
                const mime = selectedMime || "audio/mp4";
                currentRecordingBlob = new Blob(recordedChunks, { type: mime });
                document.getElementById("recorderFinishArea").classList.remove("hidden");
                stream.getTracks().forEach(t => t.stop());
            };

            mediaRecorder.start(1000); // 1s timeslices
            recordSeconds = 0;
            updateRecordTimer();
            recordTimerInterval = setInterval(() => {
                recordSeconds++;
                updateRecordTimer();
            }, 1000);

            dot.classList.add("recording");
            btn.classList.add("is-active");
            label.textContent = "توقف ضبط کلاس";
            status.textContent = "در حال ضبط صدای استاد... (صفحه را باز نگه دارید)";
            document.getElementById("recorderFinishArea").classList.add("hidden");

        } catch (err) {
            showToast(`دسترسی به میکروفون داده نشد: ${err.message}`, "danger");
        }
    }

    function updateRecordTimer() {
        const timer = document.getElementById("recTimerDisplay");
        if (!timer) return;
        const h = Math.floor(recordSeconds / 3600);
        const m = Math.floor((recordSeconds % 3600) / 60);
        const s = recordSeconds % 60;
        const fmt = `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
        timer.textContent = toPersianDigits(fmt);
    }

    function saveAndUploadRecording() {
        if (!currentRecordingBlob) return;
        const courseSelect = document.getElementById("selectMobileUploadCourse");
        const sessionSelect = document.getElementById("selectMobileUploadSession");
        const inputDate = document.getElementById("inputMobileUploadDate");

        const courseId = courseSelect ? courseSelect.value : "power";
        const dateJalali = (inputDate ? inputDate.value.trim() : "") || "1405-08-16";

        let ext = ".m4a";
        if (currentRecordingBlob.type.includes("webm")) ext = ".webm";
        else if (currentRecordingBlob.type.includes("ogg")) ext = ".ogg";

        const now = new Date();
        const timeStr = `${now.getHours()}${now.getMinutes()}${now.getSeconds()}`;
        const filename = `Lecture_${courseId}_${dateJalali}_${timeStr}${ext}`;

        const file = new File([currentRecordingBlob], filename, { type: currentRecordingBlob.type });

        handleMobileUploadFiles([file]);
        discardRecording();
        showToast("فایل ضبط شده به صف بارگذاری منتقل شد.", "success");
    }

    function discardRecording() {
        currentRecordingBlob = null;
        recordedChunks = [];
        recordSeconds = 0;
        updateRecordTimer();
        document.getElementById("recorderFinishArea").classList.add("hidden");
        document.getElementById("recStatusText").textContent = "آماده ضبط";
        document.getElementById("recordBtnLabel").textContent = "شروع ضبط کلاس";
    }

    // ==============================================================================
    // BATCH CLOUD ACTIONS
    // ==============================================================================
    function setupBatchActions() {
        const btnStart = document.getElementById("btnMobileStartBatch");
        if (btnStart) {
            btnStart.addEventListener("click", async () => {
                btnStart.disabled = true;
                btnStart.textContent = "در حال ارسال دستور...";
                try {
                    let audioQueue = [];
                    const saved = localStorage.getItem("uni_batch_queue");
                    if (saved) audioQueue = JSON.parse(saved);

                    if (!audioQueue || audioQueue.length === 0) {
                        showToast("هیچ فایلی در صف پردازش قرار ندارد.", "warning");
                        return;
                    }

                    const res = await apiFetch("/api/batch/submit", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ audio_files: audioQueue })
                    });
                    const data = await res.json().catch(() => ({}));
                    if (!res.ok) {
                        throw new Error(data.detail || "خطا در ارسال صف پردازش ابری");
                    }
                    showToast(data.message || "پردازش ابری با موفقیت آغاز شد.", "success");
                    localStorage.setItem("uni_batch_queue", JSON.stringify([]));
                    loadBatchStatus();
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                } finally {
                    btnStart.disabled = false;
                    btnStart.innerHTML = `${window.icon("zap")}<span>شروع پردازش فایل‌های آماده</span>`;
                }
            });
        }

        const syncBtn = document.getElementById("mobileBtnSyncBatch");
        if (syncBtn) {
            syncBtn.addEventListener("click", async () => {
                syncBtn.classList.add("spinning");
                try {
                    const res = await apiFetch("/api/batch/sync", { method: "POST" });
                    const d = await res.json();
                    showToast(d.message || "استعلام وضعیت از سرورهای گوگل انجام شد.", "info");
                    loadBatchStatus();
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                } finally {
                    syncBtn.classList.remove("spinning");
                }
            });
        }
    }

    async function loadBatchStatus() {
        try {
            const [jobsRes, activeRes] = await Promise.all([
                apiFetch("/api/batch/jobs"),
                apiFetch("/api/batch/active-task")
            ]);
            const jobsData = jobsRes.ok ? await jobsRes.json() : { jobs: [] };
            const activeData = activeRes.ok ? await activeRes.json() : { active: false };
            const jobs = jobsData.jobs || [];

            const totalJobs = jobs.length;
            const activeJobs = (activeData.active ? 1 : 0) + jobs.filter(j => {
                const st = String(j.state || "");
                return st.includes("PENDING") || st.includes("RUNNING");
            }).length;
            const succeededChunks = jobs.reduce((acc, j) => acc + ((j.summary && j.summary.succeeded_items) || 0), 0);

            document.getElementById("kpiMobileTotal").textContent = toPersianDigits(totalJobs);
            document.getElementById("kpiMobileActive").textContent = toPersianDigits(activeJobs);
            document.getElementById("kpiMobileSuccess").textContent = toPersianDigits(succeededChunks);

            const list = document.getElementById("mobileBatchJobsList");
            if (!list) return;

            if (jobs.length === 0) {
                list.innerHTML = `<div class="mobile-loading-spinner">هیچ پردازش ابری در حال حاضر ثبت نشده است.</div>`;
                return;
            }

            list.innerHTML = jobs.slice(0, 15).map((t, idx) => {
                const st = String(t.state || "");
                let badge = `<span class="upload-task-badge badge-uploading">در حال پردازش</span>`;
                if (st.includes("SUCCEEDED")) badge = `<span class="upload-task-badge badge-completed">موفق</span>`;
                else if (st.includes("FAILED") || st.includes("CANCELLED")) badge = `<span class="upload-task-badge badge-error">خطا</span>`;

                const summary = t.summary || {};
                const title = (t.stems && t.stems.length > 0) ? t.stems.join(", ") : (t.job_id || "وظیفه");

                return `
                    <div class="m-batch-item stagger-item" style="--i:${idx};">
                        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
                            <strong class="ltr-mono" style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(title)}</strong>
                            ${badge}
                        </div>
                        <div class="tabular-nums" style="font-size:11px;color:var(--text-muted);display:flex;gap:8px;flex-wrap:wrap;margin-top:4px;">
                            <span>مدل: <span class="ltr-mono">${escapeHtml(t.model || "Gemini Flash")}</span></span>
                            <span>•</span>
                            <span>پیشرفت: ${toPersianDigits(summary.succeeded_items || 0)} / ${toPersianDigits(summary.total_items || 1)} قطعه</span>
                        </div>
                    </div>
                `;
            }).join("");
        } catch {}
    }

    // ==============================================================================
    // TRANSCRIPTS & RANGE AUDIO PLAYER
    // ==============================================================================
    let mobileTranscripts = [];
    let mobileSettingsSaveTimeout = null;

    async function loadMobileSettings() {
        try {
            const res = await apiFetch("/api/user/settings");
            if (res.ok) {
                const data = await res.json();
                if (data.settings) {
                    const orderEl = document.getElementById("selectMobileTransOrder");
                    const groupEl = document.getElementById("selectMobileTransGroup");
                    if (orderEl && data.settings.transcripts_order) orderEl.value = data.settings.transcripts_order;
                    if (groupEl && data.settings.transcripts_group) groupEl.value = data.settings.transcripts_group;
                }
            }
        } catch {}
    }

    function saveMobileSettings(delta) {
        clearTimeout(mobileSettingsSaveTimeout);
        mobileSettingsSaveTimeout = setTimeout(async () => {
            try {
                await apiFetch("/api/user/settings", {
                    method: "POST",
                    headers: { "Content-Type": "application/json" },
                    body: JSON.stringify({ settings: delta })
                });
            } catch {}
        }, 400);
    }

    function populateMobileTranscriptSelect() {
        const select = document.getElementById("selectMobileTranscript");
        if (!select) return;

        if (!mobileTranscripts || mobileTranscripts.length === 0) {
            select.innerHTML = `<option value="">هیچ متن پیاده‌سازی‌شده‌ای یافت نشد.</option>`;
            return;
        }

        const orderEl = document.getElementById("selectMobileTransOrder");
        const groupEl = document.getElementById("selectMobileTransGroup");
        const orderMode = orderEl ? orderEl.value : "date_desc";
        const groupMode = groupEl ? groupEl.value : "course";

        let items = [...mobileTranscripts];
        items.sort((a, b) => {
            if (orderMode === "date_desc") {
                return (b.completed_at || "").localeCompare(a.completed_at || "");
            } else if (orderMode === "date_asc") {
                return (a.completed_at || "").localeCompare(b.completed_at || "");
            } else if (orderMode === "title_asc") {
                return (a.title || a.stem).localeCompare(b.title || b.stem);
            } else if (orderMode === "words_desc") {
                return (b.word_count || 0) - (a.word_count || 0);
            }
            return 0;
        });

        if (groupMode === "none") {
            select.innerHTML = `<option value="">انتخاب جلسه برای مطالعه...</option>` +
                items.map(t => `<option value="${t.stem}">${escapeHtml(t.title || t.stem)} (${toPersianDigits(t.completed_at_jalali_date || '')})</option>`).join("");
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

            select.innerHTML = `<option value="">انتخاب جلسه برای مطالعه...</option>` +
                groupKeys.map(k => `
                    <optgroup label="${escapeHtml(k)} (${toPersianDigits(groups[k].length)})">
                        ${groups[k].map(t => `<option value="${t.stem}">${escapeHtml(t.title || t.stem)}</option>`).join("")}
                    </optgroup>
                `).join("");
        }
    }

    function setupTranscripts() {
        const select = document.getElementById("selectMobileTranscript");
        if (select) {
            select.addEventListener("change", () => {
                if (select.value) loadTranscriptContent(select.value);
            });
        }

        const orderEl = document.getElementById("selectMobileTransOrder");
        if (orderEl) {
            orderEl.addEventListener("change", () => {
                populateMobileTranscriptSelect();
                saveMobileSettings({ transcripts_order: orderEl.value });
            });
        }

        const groupEl = document.getElementById("selectMobileTransGroup");
        if (groupEl) {
            groupEl.addEventListener("change", () => {
                populateMobileTranscriptSelect();
                saveMobileSettings({ transcripts_group: groupEl.value });
            });
        }

        const fontInc = document.getElementById("btnFontInc");
        const fontDec = document.getElementById("btnFontDec");
        const body = document.getElementById("mobileTranscriptBody");

        if (fontInc) {
            fontInc.addEventListener("click", () => {
                if (transcriptFontSize < 22) {
                    transcriptFontSize += 2;
                    body.style.fontSize = transcriptFontSize + "px";
                }
            });
        }

        if (fontDec) {
            fontDec.addEventListener("click", () => {
                if (transcriptFontSize > 11) {
                    transcriptFontSize -= 2;
                    body.style.fontSize = transcriptFontSize + "px";
                }
            });
        }

        const search = document.getElementById("inputSearchTranscript");
        if (search) {
            search.addEventListener("input", () => {
                const term = search.value.trim().toLowerCase();
                const paragraphs = body.querySelectorAll("p");
                paragraphs.forEach(p => {
                    if (!term || p.textContent.toLowerCase().includes(term)) {
                        p.style.display = "";
                    } else {
                        p.style.display = "none";
                    }
                });
            });
        }

        setupAudioPlayerControls();
    }

    async function loadTranscriptsList() {
        const select = document.getElementById("selectMobileTranscript");
        if (!select) return;
        try {
            await loadMobileSettings();
            const res = await apiFetch("/api/transcripts");
            const data = await res.json();
            mobileTranscripts = data.transcripts || [];
            populateMobileTranscriptSelect();
        } catch {}
    }

    async function loadTranscriptContent(stem) {
        const body = document.getElementById("mobileTranscriptBody");
        const metaRow = document.getElementById("mobileTranscriptMetaRow");
        const mModel = document.getElementById("mMetaModel");
        const mDate = document.getElementById("mMetaDate");
        const mWords = document.getElementById("mMetaWords");

        body.innerHTML = `<div class="mobile-loading-spinner">در حال بارگذاری متن...</div>`;
        if (metaRow) metaRow.classList.add("hidden");

        try {
            const cleanStem = stem.replace(/\.[^/.]+$/, "");
            const res = await apiFetch(`/api/transcripts/${encodeURIComponent(cleanStem)}`);
            const data = await res.json();
            const rawText = data.raw_text || "";
            const polishedText = data.polished_notes || "";
            const modeBar = document.getElementById("mobileTranscriptModeBar");
            const btnMobRaw = document.getElementById("btnMobTransRaw");
            const btnMobPol = document.getElementById("btnMobTransPolished");

            if (!rawText && !polishedText) {
                body.innerHTML = `<div class="transcript-placeholder">No transcript available for this lecture yet.</div>`;
                if (modeBar) modeBar.classList.add("hidden");
                return;
            }

            if (modeBar && btnMobRaw && btnMobPol) {
                if (data.has_polished_notes && polishedText) {
                    modeBar.classList.remove("hidden");
                    btnMobRaw.classList.add("active");
                    btnMobPol.classList.remove("active");
                    btnMobRaw.onclick = () => {
                        btnMobRaw.classList.add("active");
                        btnMobPol.classList.remove("active");
                        currentTranscriptRawText = rawText;
                        renderTranscriptLines(rawText);
                    };
                    btnMobPol.onclick = () => {
                        btnMobPol.classList.add("active");
                        btnMobRaw.classList.remove("active");
                        currentTranscriptRawText = polishedText;
                        renderTranscriptLines(polishedText);
                    };
                } else {
                    modeBar.classList.add("hidden");
                }
            }

            // Populate metadata chips
            if (metaRow && data.metadata) {
                metaRow.classList.remove("hidden");
                if (mModel) mModel.innerHTML = `${window.icon("cpu", "ui-icon-sm")} <span>${escapeHtml(data.metadata.model_display || data.metadata.model || "Gemini")}</span>`;
                if (mDate) mDate.innerHTML = `${window.icon("calendar", "ui-icon-sm")} <span class="tabular-nums">${toPersianDigits(data.metadata.completed_at_jalali_date || "")}</span>`;
                if (mWords) mWords.innerHTML = `${window.icon("file-text", "ui-icon-sm")} <span class="tabular-nums">${toPersianDigits((data.metadata.word_count || 0).toLocaleString())} کلمه</span>`;
            }

            // Convert [HH:MM:SS] to interactive timestamp badges
            const formatted = rawText.replace(/\[(\d{2}:\d{2}:\d{2})\]/g, (match, time) => {
                const parts = time.split(":").map(Number);
                const seconds = parts[0] * 3600 + parts[1] * 60 + parts[2];
                return `<span class="transcript-timestamp ltr-mono" data-seconds="${seconds}">[${toPersianDigits(time)}]</span>`;
            });

            body.innerHTML = formatted.split("\n\n").map(para => `<p style="margin-bottom:14px;">${para.replace(/\n/g, "<br>")}</p>`).join("");

            // Wire timestamp scrubbing
            body.querySelectorAll(".transcript-timestamp").forEach(el => {
                el.addEventListener("click", () => {
                    const sec = parseFloat(el.getAttribute("data-seconds"));
                    if (!isNaN(sec) && currentAudioElement) {
                        currentAudioElement.currentTime = sec;
                        currentAudioElement.play();
                        const pBtn = document.getElementById("btnPlayerPlayPause");
                        if (pBtn) pBtn.innerHTML = window.icon("pause");
                    }
                });
            });

            // Initialize docked audio player ONLY if audio exists on server
            if (data.has_audio && data.audio_filename) {
                initMobileAudioPlayer(data.audio_filename);
            } else {
                hideMobileAudioPlayer();
            }

        } catch (e) {
            body.innerHTML = `<div class="transcript-placeholder">خطا در دریافت متن: ${escapeHtml(e.message)}</div>`;
        }
    }

    function hideMobileAudioPlayer() {
        if (currentAudioElement) {
            currentAudioElement.pause();
            currentAudioElement = null;
        }
        const playerBar = document.getElementById("mobileAudioPlayerBar");
        if (playerBar) playerBar.classList.add("hidden");
        const appWrap = document.getElementById("mobileAppScreen");
        if (appWrap) appWrap.classList.remove("has-audio-player");
    }

    function initMobileAudioPlayer(filename) {
        const playerBar = document.getElementById("mobileAudioPlayerBar");
        const titleEl = document.getElementById("playerAudioTitle");
        const appWrap = document.getElementById("mobileAppScreen");

        if (currentAudioElement) {
            currentAudioElement.pause();
            currentAudioElement = null;
        }

        currentAudioFilename = filename;
        titleEl.textContent = filename;
        playerBar.classList.remove("hidden");
        if (appWrap) appWrap.classList.add("has-audio-player");

        currentAudioElement = new Audio(`/api/audio/${encodeURIComponent(filename)}`);

        const seekBar = document.getElementById("playerSeekBar");
        const timeDisplay = document.getElementById("playerTimeDisplay");
        const playBtn = document.getElementById("btnPlayerPlayPause");
        if (playBtn) playBtn.innerHTML = window.icon("play");

        currentAudioElement.addEventListener("timeupdate", () => {
            if (currentAudioElement.duration) {
                const pct = (currentAudioElement.currentTime / currentAudioElement.duration) * 100;
                seekBar.value = pct;
                timeDisplay.textContent = `${formatTime(currentAudioElement.currentTime)} / ${formatTime(currentAudioElement.duration)}`;
            }
        });

        currentAudioElement.addEventListener("ended", () => {
            if (playBtn) playBtn.innerHTML = window.icon("play");
        });
    }

    function setupAudioPlayerControls() {
        const playBtn = document.getElementById("btnPlayerPlayPause");
        const seekBar = document.getElementById("playerSeekBar");
        const speedBtn = document.getElementById("btnPlayerSpeed");
        const skipBack = document.getElementById("btnPlayerSkipBack");
        const skipFwd = document.getElementById("btnPlayerSkipForward");
        const closeBtn = document.getElementById("btnCloseAudioPlayer");

        playBtn.addEventListener("click", () => {
            if (!currentAudioElement) return;
            if (currentAudioElement.paused) {
                currentAudioElement.play();
                playBtn.innerHTML = window.icon("pause");
            } else {
                currentAudioElement.pause();
                playBtn.innerHTML = window.icon("play");
            }
        });

        seekBar.addEventListener("input", () => {
            if (!currentAudioElement || !currentAudioElement.duration) return;
            currentAudioElement.currentTime = (seekBar.value / 100) * currentAudioElement.duration;
        });

        speedBtn.addEventListener("click", () => {
            if (!currentAudioElement) return;
            audioSpeedIndex = (audioSpeedIndex + 1) % speedList.length;
            const newSpeed = speedList[audioSpeedIndex];
            currentAudioElement.playbackRate = newSpeed;
            speedBtn.textContent = newSpeed + "x";
        });

        skipBack.addEventListener("click", () => {
            if (currentAudioElement) currentAudioElement.currentTime = Math.max(0, currentAudioElement.currentTime - 10);
        });

        skipFwd.addEventListener("click", () => {
            if (currentAudioElement) currentAudioElement.currentTime = Math.min(currentAudioElement.duration || 0, currentAudioElement.currentTime + 10);
        });

        closeBtn.addEventListener("click", () => {
            hideMobileAudioPlayer();
        });
    }

    function formatTime(sec) {
        if (!sec || isNaN(sec)) return "۰۰:۰۰";
        const m = Math.floor(sec / 60);
        const s = Math.floor(sec % 60);
        return `${toPersianDigits(String(m).padStart(2, "0"))}:${toPersianDigits(String(s).padStart(2, "0"))}`;
    }

    // ==============================================================================
    // MOBILE UPLOAD DRAWER & UploadManager INTEGRATION
    // ==============================================================================
    function initMobileUploadManager() {
        if (typeof UploadManager === "undefined") return;
        UploadManager.init({ isMobile: true });

        UploadManager.subscribe((snapshot) => {
            renderMobileUploadUI(snapshot);
        });
    }

    function renderMobileUploadUI(snapshot) {
        const pill = document.getElementById("mobileUploadPill");
        const pillText = document.getElementById("mobileUploadPillText");
        const summaryText = document.getElementById("mobileUploadSummaryText");
        const list = document.getElementById("mobileUploadList");

        if (snapshot.total === 0) {
            pill.classList.add("hidden");
            return;
        }

        pill.classList.remove("hidden");

        let summary = "";
        if (snapshot.uploading > 0) {
            summary = `${toPersianDigits(snapshot.uploading)} در حال ارسال • ${toPersianDigits(snapshot.queued)} در صف (${toPersianDigits(snapshot.overallPct)}٪)`;
        } else if (snapshot.queued > 0) {
            summary = `${toPersianDigits(snapshot.queued)} فایل در صف`;
        } else if (snapshot.error > 0) {
            summary = `${toPersianDigits(snapshot.error)} فایل با خطا مواجه شد`;
        } else {
            summary = `تمامی ${toPersianDigits(snapshot.completed)} فایل ارسال شدند`;
        }

        pillText.textContent = summary;
        summaryText.textContent = summary;

        list.innerHTML = snapshot.tasks.map(t => {
            let statusBadge = "";
            let actionBtn = "";

            if (t.status === "queued") {
                statusBadge = `<span class="upload-task-badge badge-queued">در صف</span>`;
                actionBtn = `<button type="button" class="btn-task-action btn-m-cancel" data-id="${t.id}">لغو</button>`;
            } else if (t.status === "uploading") {
                statusBadge = `<span class="upload-task-badge badge-uploading">${toPersianDigits(t.progressPct)}٪</span>`;
                actionBtn = `<button type="button" class="btn-task-action btn-m-cancel" data-id="${t.id}">لغو</button>`;
            } else if (t.status === "completed") {
                statusBadge = `<span class="upload-task-badge badge-completed">تکمیل</span>`;
            } else if (t.status === "error") {
                statusBadge = `<span class="upload-task-badge badge-error">خطا</span>`;
                actionBtn = `<button type="button" class="btn-task-action btn-m-retry" data-id="${t.id}">تلاش</button>`;
            } else if (t.status === "cancelled") {
                statusBadge = `<span class="upload-task-badge badge-cancelled">لغو</span>`;
            }

            let speedText = "";
            if (t.status === "uploading" && t.speedBytesSec > 0) {
                speedText = `${UploadManager.formatSpeed(t.speedBytesSec)}`;
            }

            return `
                <div class="upload-task-item">
                    <div class="upload-task-row-top">
                        <span class="upload-task-filename" style="max-width:180px;">${t.filename}</span>
                        ${statusBadge}
                    </div>
                    <div class="upload-task-progress-wrap">
                        <div class="upload-task-progress-bar" style="width: ${t.progressPct}%"></div>
                    </div>
                    <div class="upload-task-row-actions">
                        <span class="upload-task-speed">${toPersianDigits(t.sizeMb)} MB ${speedText ? "• " + speedText : ""}</span>
                        <div>${actionBtn}</div>
                    </div>
                </div>
            `;
        }).join("");

        list.querySelectorAll(".btn-m-cancel").forEach(b => {
            b.onclick = () => {
                const id = b.getAttribute("data-id");
                if (id) UploadManager.cancelTask(id);
            };
        });

        list.querySelectorAll(".btn-m-retry").forEach(b => {
            b.onclick = () => {
                const id = b.getAttribute("data-id");
                if (id) UploadManager.retryTask(id);
            };
        });
    }

    // ==============================================================================
    // MORE MENU & UTILITIES
    // ==============================================================================
    function setupMoreMenu() {
        const btnSettings = document.getElementById("btnOpenSettingsSheet");
        if (btnSettings) {
            btnSettings.addEventListener("click", async () => {
                try {
                    const res = await apiFetch("/api/config/app");
                    const d = await res.json();
                    const cfg = d.config || {};
                    const sem = d.semester || {};
                    const html = `
                        <div style="display:flex;flex-direction:column;gap:12px;">
                            <div>
                                <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px;">Language / زبان</label>
                                <select id="mobSetLang" class="mobile-select">
                                    <option value="en" ${cfg.ui_language === "en" ? "selected" : ""}>English (LTR)</option>
                                    <option value="fa" ${cfg.ui_language === "fa" ? "selected" : ""}>فارسی (RTL)</option>
                                </select>
                            </div>
                            <div>
                                <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px;">Calendar / تقویم</label>
                                <select id="mobSetCal" class="mobile-select">
                                    <option value="gregorian" ${(sem.calendar_system || cfg.calendar_system) === "gregorian" ? "selected" : ""}>Gregorian (ISO)</option>
                                    <option value="jalali" ${(sem.calendar_system || cfg.calendar_system) === "jalali" ? "selected" : ""}>Jalali (شمسی)</option>
                                </select>
                            </div>
                            <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
                                <div>
                                    <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px;">Start Date</label>
                                    <input id="mobSetStart" type="text" class="mobile-input ltr-mono" dir="ltr" value="${escapeHtml(sem.start_date || "")}">
                                </div>
                                <div>
                                    <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px;">End Date</label>
                                    <input id="mobSetEnd" type="text" class="mobile-input ltr-mono" dir="ltr" value="${escapeHtml(sem.end_date || "")}">
                                </div>
                            </div>
                            <div>
                                <label style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:4px;">Gemini API Key (${cfg.has_gemini_api_key ? escapeHtml(cfg.gemini_api_key_masked) : "Not Set"})</label>
                                <input id="mobSetApiKey" type="password" class="mobile-input ltr-mono" dir="ltr" placeholder="AIza... (leave blank to keep)">
                            </div>
                            <label style="display:flex;align-items:center;gap:8px;font-size:13px;">
                                <input id="mobSetGeo" type="checkbox" ${cfg.geo_guard_enabled ? "checked" : ""}>
                                <span>Enable Geo-Guard</span>
                            </label>
                            <label style="display:flex;align-items:center;gap:8px;font-size:13px;">
                                <input id="mobSetPolish" type="checkbox" ${cfg.default_polish ? "checked" : ""}>
                                <span>Enable Stage 2 Academic Polish</span>
                            </label>
                            <button type="button" id="btnMobSaveSettings" class="btn-mobile-primary btn-block">Save Settings</button>
                        </div>
                    `;
                    openBottomSheet(window.I18n ? window.I18n.t("settings_title", "Settings") : "Settings", html);
                    document.getElementById("btnMobSaveSettings")?.addEventListener("click", async () => {
                        const lang = document.getElementById("mobSetLang").value;
                        const cal = document.getElementById("mobSetCal").value;
                        const apiKey = document.getElementById("mobSetApiKey").value.trim();
                        const appUpd = {
                            ui_language: lang,
                            calendar_system: cal,
                            week_start_day: cal === "jalali" ? "sat" : "mon",
                            geo_guard_enabled: document.getElementById("mobSetGeo").checked,
                            default_polish: document.getElementById("mobSetPolish").checked
                        };
                        if (apiKey) appUpd.gemini_api_key = apiKey;
                        await apiFetch("/api/config/app", {
                            method: "PUT",
                            headers: { "Content-Type": "application/json" },
                            body: JSON.stringify(appUpd)
                        });
                        const sStart = document.getElementById("mobSetStart").value.trim();
                        const sEnd = document.getElementById("mobSetEnd").value.trim();
                        if (sStart || sEnd) {
                            await apiFetch("/api/schedule/semester", {
                                method: "PUT",
                                headers: { "Content-Type": "application/json" },
                                body: JSON.stringify({ calendar_system: cal, start_date: sStart, end_date: sEnd })
                            });
                        }
                        if (window.I18n) window.I18n.setLang(lang);
                        closeBottomSheet();
                        fetchSchedule();
                        checkGeoGuard();
                        showToast(window.I18n ? window.I18n.t("saved_ok", "Saved!") : "Saved!", "success");
                    });
                } catch (_err) {
                    showToast("Failed to load settings.", "danger");
                }
            });
        }

        const btnLexicon = document.getElementById("btnOpenLexiconSheet");
        if (btnLexicon) {
            btnLexicon.addEventListener("click", async () => {
                try {
                    let courses = (currentScheduleData && currentScheduleData.courses) ? [...currentScheduleData.courses] : [];
                    if (courses.length === 0) {
                        const cRes = await apiFetch("/api/courses");
                        if (cRes.ok) {
                            const cData = await cRes.json();
                            courses = cData.courses || [];
                        }
                    }
                    if (!courses.some(c => c.id === "general")) {
                        courses.push({ id: "general", title: "عمومی (General)" });
                    }

                    const optionsHtml = courses.map(c =>
                        `<option value="${escapeHtml(c.id)}">${escapeHtml(c.title || c.id)}</option>`
                    ).join("");

                    const shellHtml = `
                        <div style="display:flex;flex-direction:column;gap:12px;">
                            <div>
                                <label for="mobileLexiconCourseSelect" style="font-size:12px;color:var(--text-muted);display:block;margin-bottom:6px;">انتخاب درس:</label>
                                <select id="mobileLexiconCourseSelect" class="mobile-select">${optionsHtml}</select>
                            </div>
                            <div id="mobileLexiconTermsBox" style="max-height:48dvh;overflow-y:auto;">
                                <div class="mobile-loading-spinner">در حال بارگذاری واژه‌نامه...</div>
                            </div>
                        </div>
                    `;
                    openBottomSheet("واژه‌نامه تخصصی دروس", shellHtml);

                    const loadSelectedCourseLexicon = async (courseId) => {
                        const box = document.getElementById("mobileLexiconTermsBox");
                        if (!box) return;
                        box.innerHTML = `<div class="mobile-loading-spinner">در حال بارگذاری...</div>`;
                        try {
                            const res = await apiFetch(`/api/lexicon/${encodeURIComponent(courseId)}`);
                            const data = await res.json();
                            const words = data.base_lexicon || [];
                            const rules = data.learned_corrections || {};
                            const ruleKeys = Object.keys(rules);

                            const wordsHtml = words.length > 0
                                ? `<div style="display:flex;flex-wrap:wrap;gap:6px;">${words.map(w => `<span class="m-lexicon-tag">${escapeHtml(w)}</span>`).join("")}</div>`
                                : `<p style="font-size:12px;color:var(--text-muted);">واژه پایه‌ای برای این درس ثبت نشده است.</p>`;

                            const rulesHtml = ruleKeys.length > 0
                                ? `<div style="margin-top:14px;"><strong style="font-size:12px;display:block;margin-bottom:6px;">اصلاحات آوایی (${toPersianDigits(ruleKeys.length)}):</strong><div style="display:flex;flex-direction:column;gap:6px;">${ruleKeys.slice(0, 30).map(k => `<div style="display:flex;justify-content:space-between;font-size:12px;background:var(--bg-elevated);padding:6px 10px;border-radius:var(--radius-sm);"><span style="color:var(--danger);text-decoration:line-through;">${escapeHtml(k)}</span><span style="color:var(--success);font-weight:600;">${escapeHtml(rules[k].corrected || "")}</span></div>`).join("")}</div></div>`
                                : "";

                            box.innerHTML = wordsHtml + rulesHtml;
                        } catch (err) {
                            box.innerHTML = `<p style="font-size:12px;color:var(--danger);">خطا: ${escapeHtml(err.message)}</p>`;
                        }
                    };

                    const sel = document.getElementById("mobileLexiconCourseSelect");
                    if (sel) {
                        sel.addEventListener("change", () => loadSelectedCourseLexicon(sel.value));
                        loadSelectedCourseLexicon(sel.value);
                    }
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                }
            });
        }

        const btnGeo = document.getElementById("btnOpenGeoCheckSheet");
        if (btnGeo) {
            btnGeo.addEventListener("click", async () => {
                try {
                    const res = await apiFetch("/api/status");
                    const payload = await res.json();
                    const d = payload.geo || {};
                    const isIran = d.is_iran ? "بله (مسدود)" : "خیر (مجاز)";
                    const reachable = d.status === "ok" && !d.is_iran;
                    const reachBadge = reachable
                        ? `<span style="color:var(--success);font-weight:600;">${window.icon("check-circle", "ui-icon-sm")} برقرار</span>`
                        : `<span style="color:var(--danger);font-weight:600;">${window.icon("x-circle", "ui-icon-sm")} قطع</span>`;
                    const html = `
                        <div style="display:flex;flex-direction:column;gap:12px;">
                            <div style="background:var(--bg-elevated);padding:14px;border-radius:var(--radius-md);border:1px solid var(--border-subtle);display:flex;flex-direction:column;gap:8px;font-size:13px;">
                                <p><strong>آی‌پی:</strong> <span class="ltr-mono">${escapeHtml(d.ip || "نامشخص")}</span></p>
                                <p><strong>کشور:</strong> ${escapeHtml(d.country || "نامشخص")}</p>
                                <p><strong>شناسایی ایران:</strong> ${isIran}</p>
                                <p><strong>وضعیت ارتباط با گوگل:</strong> ${reachBadge}</p>
                            </div>
                            <p style="font-size:12px;color:var(--text-muted);">
                                اگر اتصال به گوگل قطع است، لطفاً نرم‌افزار ضدتحریم یا VPN خود را روی سیستم لپ‌تاپ یا گوشی بررسی نمایید.
                            </p>
                        </div>
                    `;
                    openBottomSheet("بررسی موقعیت مکانی و شبکه", html);
                } catch (e) {
                    showToast(`خطا: ${e.message}`, "danger");
                }
            });
        }

        const btnLogout = document.getElementById("btnMobileLogout");
        if (btnLogout) {
            btnLogout.addEventListener("click", async () => {
                try {
                    await apiFetch("/api/auth/logout", { method: "POST" });
                } catch {}
                showToast("با موفقیت خارج شدید.", "info");
                showLoginScreen();
            });
        }
    }

})();
