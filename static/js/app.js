// static/js/app.js - Modern Controller for Uni-Transcript Control Center

document.addEventListener("DOMContentLoaded", () => {
    initApp();
});

let currentScheduleData = null;
let currentCoursesData = [];
let currentVoiceFiles = [];
let wakeLock = null;
let activeScheduleFilter = "default";

const PERSIAN_DAYS = [
    { id: 0, name: "شنبه" },
    { id: 1, name: "یکشنبه" },
    { id: 2, name: "دوشنبه" },
    { id: 3, name: "سه‌شنبه" },
    { id: 4, name: "چهارشنبه" },
    { id: 5, name: "پنج‌شنبه" },
    { id: 6, name: "جمعه" }
];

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

async function initAuthenticatedApp() {
    setupTabs();
    setupCoursesListeners();
    setupAssignVoiceListeners();
    setupAttachSessionListeners();
    setupDropzone();
    setupLexicon();
    setupTranscripts();

    // Load initial data
    await checkSystemStatus();
    await loadCourses();
    await loadSchedule();
    await loadVoiceFiles();

    // Auto-sync status every 30 seconds
    setInterval(checkSystemStatus, 30000);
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

function showAppScreen() {
    const loginScreen = document.getElementById("loginScreen");
    const appScreen = document.getElementById("appScreen");
    loginScreen.classList.add("hidden");
    appScreen.classList.remove("hidden");
}

function handleUnauthorized() {
    showToast("نشست کاربری شما منقضی شده است. لطفاً مجدداً وارد شوید.", "warning");
    showLoginScreen();
}

async function apiFetch(url, options = {}) {
    const res = await fetch(url, options);
    if (res.status === 401) {
        handleUnauthorized();
        throw new Error("نیاز به احراز هویت است.");
    }
    return res;
}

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

            // Lazy refresh
            if (targetId === "tabSchedule") loadSchedule();
            if (targetId === "tabCourses") loadCourses();
            if (targetId === "tabUpload") loadVoiceFiles();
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

        // Geo Status
        const geo = data.geo;
        geoPill.className = "status-pill";

        if (geo.is_iran) {
            geoPill.classList.add("status-blocked");
            geoText.textContent = "🚫 آی‌پی ایران (مسدود)";
            iranGeoAlert.classList.remove("hidden");
        } else if (geo.status === "ok") {
            geoPill.classList.add("status-ok");
            geoText.textContent = `🛡️ اتصال امن (${geo.country})`;
            iranGeoAlert.classList.add("hidden");
        } else {
            geoPill.classList.add("status-checking");
            geoText.textContent = "⚠️ بررسی شبکه";
            iranGeoAlert.classList.add("hidden");
        }

        // Batch Queue Status
        const batchInfo = data.batch_jobs;
        if (batchInfo.pending > 0) {
            batchQueueText.textContent = `⏳ ${batchInfo.pending} پردازش ابری در صف`;
        } else {
            batchQueueText.textContent = "همگام‌سازی ابری";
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
        if (!res.ok) throw new Error(data.detail || "خطا در همگام‌سازی");
        showToast("همگام‌سازی با موفقیت انجام شد.", "success");
        await loadSchedule();
        await loadVoiceFiles();
        await checkSystemStatus();
    } catch (err) {
        showToast(err.message, "danger");
    }
});

document.getElementById("btnRetryGeo").addEventListener("click", checkSystemStatus);

// ==============================================================================
// 5. WEEKLY SCHEDULE & TIMETABLE (WITH ATTACH AUDIO BUTTONS)
// ==============================================================================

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
    } catch (err) {
        container.innerHTML = `<div class="error-msg">خطا در دریافت تقویم: ${err.message}</div>`;
    }
}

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

            if (activeScheduleFilter === "all_semester") {
                loadSchedule(true);
            } else {
                renderSessionsGrid(activeScheduleFilter);
            }
        });
    });
}

function renderSessionsGrid(filter = "default") {
    const container = document.getElementById("sessionsContainer");
    if (!currentScheduleData || !currentScheduleData.sessions) {
        container.innerHTML = `<div class="placeholder-text">هیچ جلسه‌ای در تقویم تعریف نشده است.</div>`;
        return;
    }

    let sessions = [...currentScheduleData.sessions];

    // Filter Logic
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

    if (sessions.length === 0) {
        container.innerHTML = `<div class="placeholder-text">جلسه‌ای با این شرط یافت نشد.</div>`;
        return;
    }

    sessions.sort((a, b) => b.jalali_date.localeCompare(a.jalali_date));

    container.innerHTML = sessions.map(s => {
        let statusBadgeClass = "status-badge-missing";
        let statusText = s.state;

        if (s.is_today) {
            statusBadgeClass = "status-badge-upcoming";
            statusText = "🔔 جلسه امروز";
        } else if (s.is_future_week && !s.is_past) {
            statusBadgeClass = "status-badge-upcoming";
            statusText = "📅 هفته آینده (پیش‌رو)";
        } else if (s.state === "Recorded & Transcribed") {
            statusBadgeClass = "status-badge-transcribed";
            statusText = "✅ پیاده‌سازی کامل";
        } else if (s.state === "Pending Processing") {
            statusBadgeClass = "status-badge-pending";
            statusText = "⏳ در انتظار پردازش";
        } else if (s.state === "Missing Recording") {
            statusBadgeClass = "status-badge-missing";
            statusText = "❌ جلسه بدون صوت";
        } else if (s.state === "Cancelled / Off") {
            statusBadgeClass = "status-badge-cancelled";
            statusText = "⚪ تعطیل / لغو شده";
        } else if (s.state === "Upcoming") {
            statusBadgeClass = "status-badge-upcoming";
            statusText = "📅 جلسه آینده";
        }

        const isCancelled = s.state === "Cancelled / Off";
        const linkedAudioCount = s.audio_files ? s.audio_files.length : 0;
        const hasAudio = linkedAudioCount > 0;

        return `
            <div class="session-card" style="border-right-color: ${s.course_color}">
                <div>
                    <div class="session-meta-top">
                        <span class="session-course-title">${escapeHtml(s.course_title)}</span>
                        <span class="session-status-badge ${statusBadgeClass}">${statusText}</span>
                    </div>
                    <div class="session-datetime">
                        🗓️ ${s.jalali_formatted} (${s.day_name}) | ⏰ ${s.start_time} - ${s.end_time}
                    </div>
                    ${s.instructor ? `<div class="session-datetime">👤 مدرس: ${escapeHtml(s.instructor)}</div>` : ""}
                    ${hasAudio ? `
                        <div class="session-datetime">
                            🎵 فایل‌های صوتی متصل: <strong>${escapeHtml(s.audio_files.join("، "))}</strong>
                        </div>
                    ` : ""}
                </div>

                <div class="session-actions">
                    <button class="btn-secondary btn-sm" onclick="openAttachSessionAudioModal('${s.course_id}', '${s.jalali_date}', '${escapeHtml(s.course_title)}')">
                        🔗 اتصال صوت (${linkedAudioCount})
                    </button>
                    <button class="btn-secondary btn-sm" onclick="toggleCancellation('${s.course_id}', '${s.jalali_date}', ${!isCancelled})">
                        ${isCancelled ? "فعال‌سازی جلسه" : "لغو کلاس"}
                    </button>
                    ${s.can_delete_audio ? `
                        <button class="btn-secondary btn-sm" onclick="openTranscriptView('${s.audio_files[0]}')">
                            مشاهده متن
                        </button>
                    ` : ""}
                </div>
            </div>
        `;
    }).join("");
}

window.toggleCancellation = async function(courseId, dateJalali, isCancelled) {
    try {
        const res = await apiFetch("/api/schedule/override", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                course_id: courseId,
                date_jalali: dateJalali,
                is_cancelled: isCancelled,
                reason: isCancelled ? "لغو شده توسط دانشجو" : ""
            })
        });
        if (!res.ok) {
            const err = await res.json();
            throw new Error(err.detail || "خطا در تغییر وضعیت");
        }
        showToast(isCancelled ? "جلسه لغو شد." : "جلسه مجدداً فعال شد.", "success");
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

    formCourse.addEventListener("submit", async (e) => {
        e.preventDefault();
        const errorBox = document.getElementById("courseModalError");
        errorBox.classList.add("hidden");

        const mode = document.getElementById("inputCourseMode").value;
        const title = document.getElementById("inputCourseTitle").value.trim();
        const id = document.getElementById("inputCourseId").value.trim();
        const instructor = document.getElementById("inputCourseInstructor").value.trim();
        const color = document.getElementById("inputCourseColor").value;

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

        if (slots.length === 0) {
            errorBox.textContent = "حداقل باید یک روز و ساعت برگزاری برای کلاس تعیین کنید.";
            errorBox.classList.remove("hidden");
            return;
        }

        const payload = { title, id, instructor, color, slots };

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

        grid.innerHTML = currentCoursesData.map(c => {
            const slotsHtml = (c.slots || []).map(s => {
                const dayObj = PERSIAN_DAYS.find(d => d.id === s.day) || { name: `روز ${s.day}` };
                return `
                    <div class="course-slot-item">
                        <span>🗓️ ${dayObj.name}‌ها</span>
                        <span>|</span>
                        <span>⏰ ${s.start_time} الی ${s.end_time}</span>
                    </div>
                `;
            }).join("");

            return `
                <div class="course-card" style="border-right-color: ${c.color || '#3b82f6'};">
                    <div>
                        <div class="course-header">
                            <div>
                                <h3 class="course-title-text">${escapeHtml(c.title)}</h3>
                                <div class="course-instructor-text">👤 استاد: ${escapeHtml(c.instructor || 'تعیین نشده')}</div>
                            </div>
                            <span class="course-id-tag">${escapeHtml(c.id)}</span>
                        </div>

                        <div class="course-slots-list">
                            ${slotsHtml || '<span class="text-muted">زمان‌بندی مشخص نشده</span>'}
                        </div>
                    </div>

                    <div class="course-actions">
                        <button class="btn-secondary btn-sm" onclick="openEditCourseModal('${c.id}')">
                            ✏️ ویرایش و زمان‌بندی
                        </button>
                        <button class="btn-danger btn-sm" onclick="promptDeleteCourse('${c.id}', '${escapeHtml(c.title)}')">
                            🗑️ حذف درس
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
}

function createSlotRowElement(slot = { day: 0, start_time: "08:00", end_time: "09:30" }) {
    const row = document.createElement("div");
    row.className = "slot-row";

    const dayOptions = PERSIAN_DAYS.map(d => `
        <option value="${d.id}" ${d.id === slot.day ? "selected" : ""}>${d.name}</option>
    `).join("");

    row.innerHTML = `
        <select class="slot-day form-control select-inline">
            ${dayOptions}
        </select>
        <span>از:</span>
        <input type="time" class="slot-start-time" value="${slot.start_time}" required>
        <span>تا:</span>
        <input type="time" class="slot-end-time" value="${slot.end_time}" required>
        <button type="button" class="btn-remove-slot" title="حذف این زنگ">✕</button>
    `;

    row.querySelector(".btn-remove-slot").addEventListener("click", () => {
        row.remove();
    });

    return row;
}

function openAddCourseModal() {
    const modal = document.getElementById("modalCourse");
    const title = document.getElementById("modalCourseTitle");
    const mode = document.getElementById("inputCourseMode");
    const errorBox = document.getElementById("courseModalError");
    const container = document.getElementById("slotsContainer");

    errorBox.classList.add("hidden");
    title.textContent = "افزودن درس جدید";
    mode.value = "add";

    document.getElementById("inputCourseTitle").value = "";
    document.getElementById("inputCourseId").value = "";
    document.getElementById("inputCourseId").removeAttribute("readonly");
    document.getElementById("inputCourseInstructor").value = "";
    document.getElementById("inputCourseColor").value = "#3b82f6";

    container.innerHTML = "";
    container.appendChild(createSlotRowElement({ day: 0, start_time: "08:00", end_time: "09:30" }));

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

    errorBox.classList.add("hidden");
    title.textContent = `ویرایش درس: ${course.title}`;
    mode.value = "edit";

    document.getElementById("inputCourseTitle").value = course.title;
    document.getElementById("inputCourseId").value = course.id;
    document.getElementById("inputCourseId").setAttribute("readonly", "true");
    document.getElementById("inputCourseInstructor").value = course.instructor || "";
    document.getElementById("inputCourseColor").value = course.color || "#3b82f6";

    container.innerHTML = "";
    if (course.slots && course.slots.length > 0) {
        course.slots.forEach(s => {
            container.appendChild(createSlotRowElement(s));
        });
    } else {
        container.appendChild(createSlotRowElement({ day: 0, start_time: "08:00", end_time: "09:30" }));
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
        if (s.state === "Missing Recording") badge = " [❌ بدون صوت]";
        else if (s.state === "Recorded & Transcribed") badge = " [✅ پیاده‌سازی شده]";
        else if (s.is_today) badge = " [🔔 امروز]";
        else if (s.is_future_week && !s.is_past) badge = " [📅 هفته آینده]";

        return `<option value="${s.jalali_date}" ${s.jalali_date === selectedDate ? "selected" : ""}>
            ${s.jalali_formatted} (${s.day_name}) | ${s.start_time}-${s.end_time}${badge}
        </option>`;
    }).join("") + `<option value="custom" ${selectedDate && !sessions.some(s => s.jalali_date === selectedDate) ? "selected" : ""}>📅 تاریخ دلخواه دیگر...</option>`;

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

    btnClose.addEventListener("click", () => modal.classList.add("hidden"));
    btnCancel.addEventListener("click", () => modal.classList.add("hidden"));

    btnSave.addEventListener("click", async () => {
        const courseId = document.getElementById("inputAttachSessionCourseId").value;
        const dateJalali = document.getElementById("inputAttachSessionDate").value;

        const checkboxes = document.querySelectorAll(".checkbox-session-voice:checked");
        const selectedFilenames = Array.from(checkboxes).map(cb => cb.value);

        try {
            const res = await apiFetch("/api/sessions/link", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    course_id: courseId,
                    date_jalali: dateJalali,
                    audio_files: selectedFilenames,
                    replace: true
                })
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || "خطا در ذخیره فایل‌های جلسه");

            modal.classList.add("hidden");
            showToast("فایل‌های صوتی جلسه با موفقیت ذخیره شدند.", "success");
            await loadSchedule(activeScheduleFilter === "all_semester");
            await loadVoiceFiles();
        } catch (err) {
            showToast(err.message, "danger");
        }
    });
}

window.openAttachSessionAudioModal = function(courseId, dateJalali, courseTitle) {
    const modal = document.getElementById("modalAttachSessionAudio");
    const titleEl = document.getElementById("displayAttachSessionTitle");
    const datetimeEl = document.getElementById("displayAttachSessionDatetime");
    const attachedListEl = document.getElementById("currentSessionAttachedList");
    const checklistEl = document.getElementById("voiceFilesChecklist");

    document.getElementById("inputAttachSessionCourseId").value = courseId;
    document.getElementById("inputAttachSessionDate").value = dateJalali;

    const session = currentScheduleData && currentScheduleData.sessions
        ? currentScheduleData.sessions.find(s => s.course_id === courseId && s.jalali_date === dateJalali)
        : null;

    titleEl.textContent = `درس: ${courseTitle}`;
    datetimeEl.textContent = session
        ? `تاریخ: ${session.jalali_formatted} (${session.day_name}) | ساعت ${session.start_time} الی ${session.end_time}`
        : `تاریخ جلسه: ${dateJalali}`;

    const linkedFiles = session && session.audio_files ? session.audio_files : [];

    if (linkedFiles.length === 0) {
        attachedListEl.innerHTML = `<span class="text-muted">هنوز هیچ فایل صوتی به این جلسه متصل نشده است.</span>`;
    } else {
        attachedListEl.innerHTML = linkedFiles.map(f => `
            <span class="attached-file-chip">
                <span>🎙️ ${escapeHtml(f)}</span>
                <button type="button" class="btn-chip-remove" title="لغو اتصال این فایل" onclick="unlinkAudioFromSessionDirect('${courseId}', '${dateJalali}', '${escapeHtml(f)}')">&times;</button>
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
                        <span class="voice-check-filename">🎙️ ${escapeHtml(f.name)} ${note}</span>
                        <span class="voice-check-meta">${f.size_mb} MB | تاریخ ایجاد: ${f.modified.split("T")[0]}</span>
                    </div>
                </label>
            `;
        }).join("");
    }

    modal.classList.remove("hidden");
};

window.unlinkAudioFromSessionDirect = async function(courseId, dateJalali, audioFile) {
    try {
        const res = await apiFetch("/api/sessions/unlink", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                course_id: courseId,
                date_jalali: dateJalali,
                audio_file: audioFile
            })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در لغو اتصال");

        showToast(`اتصال فایل «${audioFile}» لغو شد.`, "info");
        await loadSchedule(activeScheduleFilter === "all_semester");
        await loadVoiceFiles();

        const modal = document.getElementById("modalAttachSessionAudio");
        if (!modal.classList.contains("hidden")) {
            const courseTitle = document.getElementById("displayAttachSessionTitle").textContent.replace("درس: ", "");
            openAttachSessionAudioModal(courseId, dateJalali, courseTitle);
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
        sessionSelect.innerHTML = `<option value="custom">ورود دستی تاریخ</option>`;
        return;
    }

    const sessions = currentScheduleData.sessions.filter(s => s.course_id === courseId);
    if (sessions.length === 0) {
        sessionSelect.innerHTML = `<option value="custom">هیچ جلسه‌ای یافت نشد (ورود تاریخ دستی)</option>`;
        return;
    }

    sessionSelect.innerHTML = sessions.map(s => {
        let note = "";
        if (s.state === "Missing Recording") note = " [❌ بدون صوت]";
        else if (s.state === "Recorded & Transcribed") note = " [✅ پیاده‌سازی شده]";
        else if (s.is_today) note = " [🔔 امروز]";
        else if (s.is_future_week && !s.is_past) note = " [📅 هفته آینده]";

        return `<option value="${s.jalali_date}">${s.jalali_formatted} (${s.day_name})${note}</option>`;
    }).join("") + `<option value="custom">📅 ورود تاریخ دستی دیگر...</option>`;

    if (sessions.length > 0) {
        inputDate.value = sessions[0].jalali_date;
    }
}

async function handleFileUploads(files) {
    const courseId = document.getElementById("selectUploadCourse").value;
    const sessionSelect = document.getElementById("selectUploadSession");
    let dateJalali = document.getElementById("inputUploadDate").value.trim();
    if (!dateJalali && sessionSelect && sessionSelect.value && sessionSelect.value !== "custom") {
        dateJalali = sessionSelect.value;
    }

    try {
        if ("wakeLock" in navigator) {
            wakeLock = await navigator.wakeLock.request("screen");
        }
    } catch {}

    const progressContainer = document.getElementById("uploadProgressContainer");
    const progressBar = document.getElementById("uploadProgressBar");
    const progressPercent = document.getElementById("uploadPercent");
    const fileNameDisplay = document.getElementById("uploadFileName");

    progressContainer.classList.remove("hidden");

    const uploadedNames = [];

    for (let f of files) {
        fileNameDisplay.textContent = `در حال بارگذاری: ${f.name} (${(f.size / (1024*1024)).toFixed(1)} MB)`;
        progressBar.style.width = "0%";
        progressPercent.textContent = "0%";

        const CHUNK_SIZE = 5 * 1024 * 1024;
        const totalChunks = Math.ceil(f.size / CHUNK_SIZE);
        const uploadId = "upl_" + Date.now() + "_" + Math.floor(Math.random() * 1000);

        for (let i = 0; i < totalChunks; i++) {
            const start = i * CHUNK_SIZE;
            const end = Math.min(f.size, start + CHUNK_SIZE);
            const chunkBlob = f.slice(start, end);

            const formData = new FormData();
            formData.append("upload_id", uploadId);
            formData.append("chunk_index", i);
            formData.append("total_chunks", totalChunks);
            formData.append("filename", f.name);
            formData.append("chunk_file", chunkBlob, f.name);

            try {
                const res = await apiFetch("/api/upload", {
                    method: "POST",
                    body: formData
                });
                if (!res.ok) {
                    const errData = await res.json();
                    throw new Error(errData.detail || "خطا در ارسال تکه فایل");
                }
            } catch (err) {
                showToast(`خطا در ارسال ${f.name}: ${err.message}`, "danger");
                break;
            }

            const pct = Math.round(((i + 1) / totalChunks) * 100);
            progressBar.style.width = pct + "%";
            progressPercent.textContent = pct + "%";
        }

        uploadedNames.push(f.name);
    }

    if (wakeLock) {
        try { await wakeLock.release(); } catch {}
        wakeLock = null;
    }

    progressContainer.classList.add("hidden");
    showToast(`بارگذاری ${uploadedNames.length} فایل با موفقیت پایان یافت.`, "success");

    if (courseId && dateJalali && uploadedNames.length > 0) {
        try {
            await apiFetch("/api/sessions/link", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    course_id: courseId,
                    date_jalali: dateJalali,
                    audio_files: uploadedNames
                })
            });
            showToast("فایل‌ها به جلسه مربوطه در تقویم متصل شدند.", "success");
        } catch {}
    }

    await loadVoiceFiles();
    await loadSchedule(activeScheduleFilter === "all_semester");
}

// ==============================================================================
// 10. VOICE REPOSITORY & BATCH SUBMIT
// ==============================================================================

async function loadVoiceFiles() {
    const list = document.getElementById("voiceFilesList");
    try {
        const res = await apiFetch("/api/voice/files");
        const data = await res.json();
        currentVoiceFiles = data.files || [];

        if (currentVoiceFiles.length === 0) {
            list.innerHTML = `<div class="placeholder-text">پوشه Voice خالی است. فایلی در این پوشه قرار دهید یا آپلود کنید.</div>`;
            return;
        }

        list.innerHTML = currentVoiceFiles.map(f => {
            const assigned = f.assigned_to || [];
            let assignmentHtml = "";
            if (assigned.length > 0) {
                const assignedText = assigned.map(a => `${escapeHtml(a.course_title)} (${a.date_jalali})`).join("، ");
                assignmentHtml = `<span class="badge-assigned">📌 متصل به: ${assignedText}</span>`;
            } else {
                assignmentHtml = `<span class="badge-unassigned">⚠️ هنوز به جلسه‌ای متصل نشده</span>`;
            }

            return `
                <div class="voice-file-item">
                    <div class="file-info">
                        <div class="file-name-text">🎙️ ${escapeHtml(f.name)}</div>
                        <div class="file-meta-text">${f.size_mb} MB | تاریخ ایجاد: ${f.modified.split("T")[0]}</div>
                        ${assignmentHtml}
                    </div>
                    <div class="file-actions">
                        <button class="btn-secondary btn-sm" onclick="openAssignVoiceModal('${escapeHtml(f.name)}')">
                            🔗 تخصیص به جلسه
                        </button>
                        <button class="btn-icon-danger" title="انتقال به سطل بازیافت" onclick="deleteAudioFile('${escapeHtml(f.name)}')">
                            🗑️
                        </button>
                    </div>
                </div>
            `;
        }).join("");
    } catch (e) {
        list.innerHTML = `<div class="error-msg">خطا در بارگذاری فایل‌های صوتی: ${e.message}</div>`;
    }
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

document.getElementById("btnBatchSubmit").addEventListener("click", async () => {
    if (!currentVoiceFiles || currentVoiceFiles.length === 0) {
        showToast("فایلی برای ارسال وجود ندارد.", "warning");
        return;
    }

    if (!confirm(`آیا مایل به ارسال ${currentVoiceFiles.length} فایل صوتی به پردازش دسته‌ای ابری هستید؟`)) {
        return;
    }

    showToast("در حال ایجاد پردازش ابری (Batch Job)...", "info");
    try {
        const res = await apiFetch("/api/batch/submit", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                audio_files: currentVoiceFiles.map(f => f.name),
                course: "auto",
                model: "gemini-3.1-flash-lite"
            })
        });

        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || "خطا در ارسال پردازش");

        showToast("درخواست دسته‌ای با موفقیت ارسال شد!", "success");
        await checkSystemStatus();
    } catch (err) {
        showToast(err.message, "danger");
    }
});

// ==============================================================================
// 11. TRANSCRIPTS & SUBTITLES VIEWER
// ==============================================================================

function setupTranscripts() {
    const searchInput = document.getElementById("inputSearchTranscript");
    searchInput.addEventListener("input", (e) => {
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

    document.getElementById("btnCopyTranscript").addEventListener("click", () => {
        const content = document.getElementById("transcriptContent").innerText;
        navigator.clipboard.writeText(content);
        showToast("متن جلسه کپی شد.", "success");
    });
}

async function loadTranscriptsList() {
    const list = document.getElementById("transcriptsList");
    try {
        const res = await apiFetch("/api/voice/files");
        const data = await res.json();
        const files = data.files || [];

        if (files.length === 0) {
            list.innerHTML = `<div class="placeholder-text">هیچ پیاده‌سازی ثبت نشده است.</div>`;
            return;
        }

        list.innerHTML = files.map(f => `
            <button class="transcript-item-btn" onclick="openTranscriptView('${escapeHtml(f.stem)}')">
                📄 ${escapeHtml(f.name)}
            </button>
        `).join("");
    } catch {}
}

window.openTranscriptView = async function(stem) {
    const transcriptsTab = document.querySelector('[data-tab="tabTranscripts"]');
    if (transcriptsTab) transcriptsTab.click();

    const titleEl = document.getElementById("currentTranscriptTitle");
    const contentDiv = document.getElementById("transcriptContent");

    titleEl.textContent = stem;
    contentDiv.innerHTML = `<div class="loading-spinner">در حال بارگذاری متن...</div>`;

    try {
        const res = await apiFetch(`/api/transcripts/${encodeURIComponent(stem)}`);
        const data = await res.json();

        if (!data.has_transcript) {
            contentDiv.innerHTML = `<div class="placeholder-text">پیاده‌سازی برای این جلسه هنوز تکمیل نشده است.</div>`;
            return;
        }

        const rawLines = data.raw_text.split("\n");
        const formattedLines = rawLines.map(line => {
            return line.replace(/\[(\d{1,2}:\d{2}:\d{2})\]/g, '<span class="timestamp-chip">[$1]</span>');
        });

        contentDiv.innerHTML = formattedLines.map(l => `<div class="transcript-line">${l}</div>`).join("");

        const btnSrt = document.getElementById("btnDownloadSrt");
        btnSrt.onclick = () => {
            const blob = new Blob([data.srt_text], { type: "text/plain;charset=utf-8" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = `${stem}.srt`;
            a.click();
        };

    } catch (e) {
        contentDiv.innerHTML = `<div class="error-msg">خطا: ${e.message}</div>`;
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
            <span class="tag-badge">${escapeHtml(t)}</span>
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
        <div style="display: flex; align-items: center; justify-content: space-between; padding: 8px 12px; background: var(--bg-card); border-radius: 6px; margin-bottom: 6px;">
            <span>💡 واژه یافت‌شده: <strong>${escapeHtml(c.term)}</strong></span>
            <button class="btn-secondary btn-sm" onclick="addCandidateToLexicon('${escapeHtml(c.term)}')">
                + افزودن به درس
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

function showToast(message, type = "info") {
    const container = document.getElementById("toastContainer");
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 4000);
}

function escapeHtml(text) {
    if (!text) return "";
    const div = document.createElement("div");
    div.textContent = text;
    return div.innerHTML;
}
