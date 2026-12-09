/* ==========================================================================
   Uni-Transcript Studio — Complete i18n (EN / FA), LTR/RTL & Subpath Helper
   Zero external dependencies. Persists UI language in localStorage (`uni_lang`)
   and syncs with server app_config.json.
   ========================================================================== */

(function () {
    "use strict";

    const EN_DAYS = ["Saturday", "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday"];
    const FA_DAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه"];

    // Auto-detect reverse-proxy subpath (ROOT_PATH) if served under a prefix
    let _basePath = "";
    try {
        const p = window.location.pathname || "/";
        if (p.endsWith("/mobile")) {
            _basePath = p.slice(0, -"/mobile".length).replace(/\/+$/, "");
        } else if (p !== "/" && p.endsWith("/")) {
            _basePath = p.replace(/\/+$/, "");
        }
    } catch (_e) {
        _basePath = "";
    }

    function setBasePath(rp) {
        _basePath = String(rp || "").trim().replace(/\/+$/, "");
        window.UNI_BASE_PATH = _basePath;
    }

    function apiUrl(path) {
        const clean = String(path || "");
        if (!clean.startsWith("/") || !_basePath) return clean;
        if (clean.startsWith(_basePath + "/")) return clean;
        return _basePath + clean;
    }

    window.UNI_BASE_PATH = _basePath;
    window.apiUrl = apiUrl;

    const DICT = {
        en: {
            app_subtitle: "Academic Lecture Transcription Studio",
            mobile_subtitle: "Mobile Companion Studio",
            header_date_default: "Academic Calendar",
            login_heading: "Sign In",
            login_pin_label: "Access PIN",
            login_submit: "Sign In",
            login_mobile_submit: "Enter Dashboard",
            login_lan_note: "Secure Local / LAN Access",
            nav_schedule: "Schedule",
            nav_courses: "Courses",
            nav_upload: "Upload & Files",
            nav_batch: "Transcribe",
            nav_transcripts: "Transcripts",
            nav_lexicon: "Lexicon",
            nav_more: "More",
            btn_settings: "Settings",
            btn_mobile_view: "Mobile View",
            btn_desktop_view: "Desktop View",
            btn_logout: "Logout",
            btn_refresh: "Refresh",
            btn_refresh_schedule: "Refresh Schedule",
            btn_sync_cloud: "Cloud Status",
            btn_add_course: "Add Course",
            btn_edit_course: "Edit & Timing",
            btn_delete_course: "Delete",
            btn_attach_audio: "Attach Audio",
            btn_cancel_class: "Cancel Class",
            btn_activate_class: "Activate",
            btn_collapse_all: "Collapse All",
            btn_expand_all: "Expand All",
            btn_save: "Save Changes",
            btn_cancel: "Cancel",
            btn_close: "Close",
            btn_reset: "Reset Default",
            btn_test_key: "Test Connection",
            btn_copy: "Copy",
            btn_download_txt: "Download TXT",
            btn_download_srt: "Download SRT",
            btn_download_md: "Download MD",
            view_raw_transcript: "Raw Transcript",
            view_polished_notes: "Polished Notes",
            schedule_title: "Academic Schedule & Session Status",
            courses_title: "Courses, Timing & AI Knowledge",
            upload_title: "Audio Upload & File Library",
            transcripts_title: "Completed Transcripts",
            transcripts_none: "No lecture selected",
            transcripts_empty_hint: "Select a completed lecture from the sidebar to read its transcript.",
            batch_title: "AI Transcription Hub",
            batch_model_title: "Model Selection & Priority",
            batch_launch_btn: "Start Smart Transcription",
            batch_history_title: "Transcription History",
            lexicon_title: "Course Lexicon & Learned Corrections",
            more_title: "More & Settings",
            filter_default: "Default",
            filter_today: "Today",
            filter_next_week: "Next Week",
            filter_past: "Past",
            filter_missing: "Missing Audio",
            filter_pending: "Pending",
            filter_transcribed: "Transcribed",
            filter_cancelled: "Cancelled",
            filter_all: "All Sessions",
            status_today: "Today",
            status_upcoming: "Upcoming",
            status_transcribed: "Transcribed",
            status_pending: "Pending",
            status_missing: "Missing Audio",
            status_cancelled: "Cancelled",
            all_courses: "All Courses",
            instructor_label: "Instructor",
            instructor_unset: "Not set",
            no_slots_set: "No recurring weekly slots",
            mode_weekly: "Weekly",
            mode_biweekly: "Bi-weekly",
            mode_ad_hoc: "Custom Dates",
            mode_undated: "Undated / Self-Paced",
            sessions_count: "sessions",
            words_label: "words",
            model_label: "Model",
            date_label: "Date",
            audio_available: "Audio Available",
            audio_archived: "Audio Archived",
            search_sessions_ph: "Search sessions...",
            search_transcripts_ph: "Search transcripts...",
            search_in_transcript_ph: "Search inside transcript...",
            geo_disabled: "Direct Mode",
            geo_checking: "Checking...",
            geo_ok: "Secure",
            geo_blocked: "Region Blocked",
            settings_title: "Studio Settings",
            settings_tab_general: "General & Calendar",
            settings_tab_engine: "API & Engine",
            settings_tab_prompts: "Prompt Studio",
            settings_tab_security: "Security",
            lbl_ui_language: "Interface Language",
            lbl_calendar_system: "Calendar System",
            lbl_week_start: "Week Starts On",
            lbl_timezone: "Timezone (IANA)",
            lbl_semester_name: "Semester / Term Name",
            lbl_semester_start: "Semester Start Date",
            lbl_semester_end: "Semester End Date",
            lbl_gemini_key: "Google Gemini API Key",
            lbl_default_engine: "Default Transcription Engine",
            lbl_chunk_minutes: "Audio Chunk Length (minutes)",
            lbl_default_polish: "Enable Stage 2 Academic Polishing by default",
            lbl_geo_guard: "Enable Outbound Geo-Guard (VPN pre-flight check)",
            lbl_geo_countries: "Blocked Country Codes (comma-separated)",
            lbl_model_catalog: "Editable Gemini Model Catalog",
            lbl_prompt_preset: "Quick Prompt Preset",
            lbl_stage1_prompt: "Stage 1 System Prompt (Verbatim Acoustic Capture)",
            lbl_stage2_prompt: "Stage 2 System Prompt (Academic Polish & Error Audit)",
            lbl_polish_template: "Standalone Study-Note Polish Template",
            lbl_current_pin: "Current PIN",
            lbl_new_pin: "New PIN (4–16 digits)",
            lbl_confirm_pin: "Confirm New PIN",
            btn_update_pin: "Update PIN",
            course_tab_basic: "Basic & Timing",
            course_tab_ai: "AI Knowledge & Prompts",
            lbl_schedule_mode: "Schedule Mode",
            lbl_course_start: "Course Start Date (optional)",
            lbl_course_end: "Course End Date (optional)",
            lbl_week_parity: "Bi-weekly Parity",
            lbl_custom_dates: "Ad-Hoc / Makeup Session Dates",
            lbl_course_lang: "Lecture Language",
            lbl_course_desc: "Course Description",
            lbl_course_keywords: "Filename Auto-Detect Keywords (comma-separated)",
            lbl_course_aliases: "CLI / Short Aliases (comma-separated)",
            lbl_course_glossary: "Course Glossary & Standard Symbols",
            lbl_course_lexicon: "Base Vocabulary / Lexicon (comma or newline separated)",
            lbl_course_prompt1: "Custom Stage 1 Prompt Override (optional — leave blank to use global)",
            lbl_course_prompt2: "Custom Stage 2 Prompt Override (optional — leave blank to use global)",
            wizard_title: "Welcome to Uni-Transcript Studio",
            wizard_subtitle: "Configure your language, calendar, API key, and PIN in 30 seconds.",
            wizard_finish: "Save & Start Using Studio",
            wizard_skip: "Skip for Now",
            saved_ok: "Settings saved successfully.",
            pin_updated: "PIN updated successfully.",
            pin_mismatch: "New PIN and confirmation do not match.",
            prompts_saved: "Prompts saved successfully.",
            models_saved: "Model catalog saved successfully.",
            semester_saved: "Semester & calendar settings saved.",
            batch_engine_label: "Engine",
            batch_polish_label: "Stage 2 Academic Polish (--polish)",
            batch_chunk_label: "Chunk (min)",
            batch_fallback_label: "Auto-fallback to next model on error or quota exhaustion",
            queued_notice: "Job queued in FIFO queue (position #{pos}).",
            from_word: "from",
            to_word: "to",
        },
        fa: {
            app_subtitle: "استودیو هوشمند پیاده‌سازی و مدیریت دروس دانشگاهی",
            mobile_subtitle: "استودیو همراه پیاده‌سازی دروس دانشگاهی",
            header_date_default: "تقویم آموزشی دانشگاه",
            login_heading: "ورود به پنل کاربری",
            login_pin_label: "رمز عبور (PIN)",
            login_submit: "ورود به سامانه",
            login_mobile_submit: "ورود به پنل",
            login_lan_note: "دسترسی امن از طریق شبکه محلی (LAN)",
            nav_schedule: "برنامه هفتگی",
            nav_courses: "مدیریت دروس",
            nav_upload: "بارگذاری و فایل‌ها",
            nav_batch: "پردازش ابری",
            nav_transcripts: "متن و زیرنویس",
            nav_lexicon: "واژه‌نامه تخصصی",
            nav_more: "بیشتر",
            btn_settings: "تنظیمات",
            btn_mobile_view: "نسخه موبایل",
            btn_desktop_view: "نسخه دسکتاپ",
            btn_logout: "خروج",
            btn_refresh: "تازه‌سازی",
            btn_refresh_schedule: "تازه‌سازی تقویم",
            btn_sync_cloud: "استعلام وضعیت ابری",
            btn_add_course: "افزودن درس جدید",
            btn_edit_course: "ویرایش و زمان‌بندی",
            btn_delete_course: "حذف درس",
            btn_attach_audio: "اتصال صوت",
            btn_cancel_class: "لغو کلاس",
            btn_activate_class: "فعال‌سازی",
            btn_collapse_all: "جمع کردن همه",
            btn_expand_all: "باز کردن همه",
            btn_save: "ذخیره تغییرات",
            btn_cancel: "انصراف",
            btn_close: "بستن",
            btn_reset: "بازگردانی پیش‌فرض",
            btn_test_key: "تست اتصال کلید",
            btn_copy: "کپی متن",
            btn_download_txt: "دانلود TXT",
            btn_download_srt: "دانلود SRT",
            btn_download_md: "دانلود جزوه MD",
            view_raw_transcript: "متن خام",
            view_polished_notes: "جزوه علمی",
            schedule_title: "تقویم آموزشی و وضعیت جلسات",
            courses_title: "مدیریت دروس و زمان‌بندی هفتگی",
            upload_title: "بارگذاری و مدیریت فایل‌های صوتی",
            transcripts_title: "جلسات پیاده‌سازی شده",
            transcripts_none: "جلسه‌ای انتخاب نشده است",
            transcripts_empty_hint: "لطفاً از ستون کناری یک جلسه را برای نمایش انتخاب کنید.",
            batch_title: "مرکز پردازش و پیاده‌سازی هوشمند",
            batch_model_title: "انتخاب و اولویت‌بندی مدل",
            batch_launch_btn: "تایید نهایی و شروع پیاده‌سازی هوشمند",
            batch_history_title: "تاریخچه پردازش‌های ابری",
            lexicon_title: "واژه‌نامه تخصصی و اصلاحات یادگرفته‌شده",
            more_title: "بیشتر و تنظیمات",
            filter_default: "پیش‌فرض",
            filter_today: "امروز",
            filter_next_week: "هفته آینده",
            filter_past: "جلسات گذشته",
            filter_missing: "بدون صوت",
            filter_pending: "در انتظار پردازش",
            filter_transcribed: "پیاده‌سازی شده",
            filter_cancelled: "تعطیل یا لغو",
            filter_all: "تمام جلسات",
            status_today: "جلسه امروز",
            status_upcoming: "جلسه آینده",
            status_transcribed: "پیاده‌سازی شده",
            status_pending: "در انتظار پردازش",
            status_missing: "بدون صوت",
            status_cancelled: "تعطیل یا لغو",
            all_courses: "همه دروس",
            instructor_label: "مدرس",
            instructor_unset: "تعیین نشده",
            no_slots_set: "زمان‌بندی مشخص نشده",
            mode_weekly: "هفتگی",
            mode_biweekly: "یک هفته در میان",
            mode_ad_hoc: "تاریخ‌های انتخابی",
            mode_undated: "بدون تقویم ثابت",
            sessions_count: "جلسه",
            words_label: "کلمه",
            model_label: "مدل",
            date_label: "تاریخ",
            audio_available: "صوت موجود",
            audio_archived: "صوت بایگانی/حذف‌شده",
            search_sessions_ph: "جستجو در جلسات...",
            search_transcripts_ph: "جستجو در جلسات پیاده‌شده...",
            search_in_transcript_ph: "جستجو در متن این جلسه...",
            geo_disabled: "اتصال مستقیم",
            geo_checking: "بررسی...",
            geo_ok: "اتصال امن",
            geo_blocked: "آی‌پی مسدود",
            settings_title: "تنظیمات استودیو",
            settings_tab_general: "عمومی و تقویم",
            settings_tab_engine: "کلید API و موتور",
            settings_tab_prompts: "استودیو پرامپت",
            settings_tab_security: "امنیت و رمز عبور",
            lbl_ui_language: "زبان رابط کاربری",
            lbl_calendar_system: "سیستم تقویم",
            lbl_week_start: "روز شروع هفته",
            lbl_timezone: "منطقه زمانی (IANA)",
            lbl_semester_name: "عنوان نیم‌سال / دوره",
            lbl_semester_start: "تاریخ شروع ترم",
            lbl_semester_end: "تاریخ پایان ترم",
            lbl_gemini_key: "کلید API گوگل جمینی (GEMINI_API_KEY)",
            lbl_default_engine: "موتور پیاده‌سازی پیش‌فرض",
            lbl_chunk_minutes: "طول هر قطعه صوتی (دقیقه)",
            lbl_default_polish: "فعال‌سازی پیش‌فرض مرحله ۲ (پالایش و جزوه‌سازی علمی)",
            lbl_geo_guard: "فعال‌سازی Geo-Guard (بررسی فیلترشکن پیش از ارسال)",
            lbl_geo_countries: "کد کشورهای مسدود (با ویرگول جدا کنید)",
            lbl_model_catalog: "کاتالوگ قابل ویرایش مدل‌های جمینی",
            lbl_prompt_preset: "الگوی آماده پرامپت",
            lbl_stage1_prompt: "پرامپت سیستم مرحله ۱ (پیاده‌سازی کلمه‌به‌کلمه صوت)",
            lbl_stage2_prompt: "پرامپت سیستم مرحله ۲ (پالایش علمی و ممیزی خطاها)",
            lbl_polish_template: "قالب پرامپت مستقل جزوه‌سازی (polish_notes)",
            lbl_current_pin: "رمز عبور فعلی (PIN)",
            lbl_new_pin: "رمز عبور جدید (۴ تا ۱۶ رقم)",
            lbl_confirm_pin: "تکرار رمز عبور جدید",
            btn_update_pin: "تغییر رمز عبور",
            course_tab_basic: "مشخصات و زمان‌بندی",
            course_tab_ai: "دانش و پرامپت هوش مصنوعی",
            lbl_schedule_mode: "نوع زمان‌بندی درس",
            lbl_course_start: "تاریخ شروع اختصاصی درس (اختیاری)",
            lbl_course_end: "تاریخ پایان اختصاصی درس (اختیاری)",
            lbl_week_parity: "الگوی یک‌درمیان (زوج/فرد)",
            lbl_custom_dates: "جلسات تک‌تاریخ / جبرانی",
            lbl_course_lang: "زبان ارائه درس",
            lbl_course_desc: "توضیحات درس",
            lbl_course_keywords: "کلمات کلیدی تشخیص خودکار نام فایل (با ویرگول)",
            lbl_course_aliases: "نام‌های کوتاه / CLI (با ویرگول)",
            lbl_course_glossary: "فرهنگ اصطلاحات و نمادهای درس (Glossary)",
            lbl_course_lexicon: "بانک واژگان پایه (با ویرگول یا خط جدید)",
            lbl_course_prompt1: "پرامپت اختصاصی مرحله ۱ (اختیاری)",
            lbl_course_prompt2: "پرامپت اختصاصی مرحله ۲ (اختیاری)",
            wizard_title: "خوش آمدید به Uni-Transcript Studio",
            wizard_subtitle: "زبان، تقویم، کلید API و رمز عبور خود را در ۳۰ ثانیه پیکربندی کنید.",
            wizard_finish: "ذخیره و شروع کار",
            wizard_skip: "فعلاً رد شود",
            saved_ok: "تنظیمات با موفقیت ذخیره شد.",
            pin_updated: "رمز عبور (PIN) با موفقیت به‌روزرسانی شد.",
            pin_mismatch: "رمز عبور جدید و تکرار آن یکسان نیستند.",
            prompts_saved: "پرامپت‌ها با موفقیت ذخیره شدند.",
            models_saved: "کاتالوگ مدل‌ها با موفقیت ذخیره شد.",
            semester_saved: "تنظیمات ترم و تقویم ذخیره شد.",
            batch_engine_label: "موتور",
            batch_polish_label: "پالایش علمی مرحله ۲ (--polish)",
            batch_chunk_label: "طول قطعه (دقیقه)",
            batch_fallback_label: "جایگزینی خودکار مدل در صورت بروز خطا یا اتمام سهمیه",
            queued_notice: "درخواست در صف پردازش قرار گرفت (جایگاه {pos}).",
            from_word: "از",
            to_word: "تا",
        }
    };

    let currentLang = "en";
    try {
        const stored = localStorage.getItem("uni_lang");
        if (stored === "en" || stored === "fa") {
            currentLang = stored;
        } else {
            const docLang = (document.documentElement.getAttribute("lang") || "").toLowerCase();
            currentLang = docLang === "fa" ? "fa" : "en";
        }
    } catch (_e) {
        currentLang = "en";
    }

    function t(key, fallback) {
        const table = DICT[currentLang] || DICT.en;
        if (Object.prototype.hasOwnProperty.call(table, key)) return table[key];
        if (Object.prototype.hasOwnProperty.call(DICT.en, key)) return DICT.en[key];
        return fallback !== undefined ? fallback : key;
    }

    function getDayName(dayIdx) {
        const idx = ((Number(dayIdx) || 0) % 7 + 7) % 7;
        return currentLang === "fa" ? FA_DAYS[idx] : EN_DAYS[idx];
    }

    function applyToDom(root) {
        const scope = root || document;
        scope.querySelectorAll("[data-i18n]").forEach((el) => {
            const key = el.getAttribute("data-i18n");
            if (key) el.textContent = t(key, el.textContent);
        });
        scope.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
            const key = el.getAttribute("data-i18n-placeholder");
            if (key) el.setAttribute("placeholder", t(key, el.getAttribute("placeholder") || ""));
        });
        scope.querySelectorAll("[data-i18n-title]").forEach((el) => {
            const key = el.getAttribute("data-i18n-title");
            if (key) el.setAttribute("title", t(key, el.getAttribute("title") || ""));
        });
    }

    function setLang(lang, options) {
        const normalized = String(lang || "en").toLowerCase() === "fa" ? "fa" : "en";
        currentLang = normalized;
        const dir = normalized === "fa" ? "rtl" : "ltr";
        document.documentElement.setAttribute("lang", normalized);
        document.documentElement.setAttribute("dir", dir);
        if (document.body) document.body.dataset.lang = normalized;
        try {
            localStorage.setItem("uni_lang", normalized);
        } catch (_e) {}

        applyToDom(document);

        if (window.UIEffects && typeof window.UIEffects.syncIndicators === "function") {
            window.requestAnimationFrame(() => window.UIEffects.syncIndicators());
        }

        if (!options || !options.silent) {
            window.dispatchEvent(new CustomEvent("uni:lang-changed", { detail: { lang: normalized, dir } }));
        }
        return normalized;
    }

    function formatDigits(input) {
        const str = String(input ?? "");
        if (currentLang !== "fa") return str;
        const fa = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
        return str.replace(/\d/g, (d) => fa[Number(d)]);
    }

    window.I18n = {
        getLang: () => currentLang,
        getDir: () => (currentLang === "fa" ? "rtl" : "ltr"),
        t,
        getDayName,
        setLang,
        applyToDom,
        formatDigits,
        setBasePath,
        apiUrl,
    };

    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", () => setLang(currentLang, { silent: true }));
    } else {
        setLang(currentLang, { silent: true });
    }
})();
