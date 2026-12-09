/* ==========================================================================
   Uni-Transcript Studio — Unified Settings, Prompt Studio, Model Catalog
   & First-Run Onboarding Wizard (shared by Desktop & Mobile)
   ========================================================================== */

(function () {
    "use strict";

    let _appConfig = null;
    let _semester = null;
    let _prompts = null;
    let _modelsConfig = null;
    let _whisperAvailable = false;
    let _isDefaultPin = false;
    let _initialized = false;

    function _t(key, fallback) {
        return window.I18n ? window.I18n.t(key, fallback) : (fallback || key);
    }

    function _toast(msg, type) {
        if (typeof window.showToast === "function") {
            window.showToast(msg, type || "info");
        } else {
            console.log(`[Settings ${type || "info"}] ${msg}`);
        }
    }

    async function _api(url, opts) {
        if (typeof window.apiFetch === "function") {
            return window.apiFetch(url, opts);
        }
        const headers = Object.assign({ "Content-Type": "application/json" }, (opts && opts.headers) || {});
        return fetch(url, Object.assign({ credentials: "same-origin" }, opts, { headers }));
    }

    function _esc(s) {
        return String(s ?? "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;");
    }

    function switchSettingsTab(tabId) {
        const modal = document.getElementById("modalSettings");
        if (!modal) return;
        modal.querySelectorAll(".settings-tab-btn").forEach((b) => {
            b.classList.toggle("active", b.dataset.settingsTab === tabId);
        });
        modal.querySelectorAll(".settings-pane").forEach((p) => {
            p.classList.toggle("active", p.id === tabId);
        });
    }

    async function loadAllSettingsData() {
        const [appRes, prRes, modRes] = await Promise.all([
            _api("/api/config/app"),
            _api("/api/config/prompts"),
            _api("/api/config/models"),
        ]);

        if (appRes.ok) {
            const d = await appRes.json();
            _appConfig = d.config || {};
            _semester = d.semester || {};
            _whisperAvailable = !!d.whisper_available;
            _isDefaultPin = !!d.is_default_pin;
            window.__UNI_APP_CONFIG = _appConfig;
            if (window.I18n && _appConfig.ui_language && window.I18n.getLang() !== _appConfig.ui_language) {
                window.I18n.setLang(_appConfig.ui_language);
            }
        }
        if (prRes.ok) {
            const d = await prRes.json();
            _prompts = d.prompts || {};
        }
        if (modRes.ok) {
            const d = await modRes.json();
            _modelsConfig = d.models_config || { models: [], whisper_models: [] };
        }
    }

    function populateSettingsForm() {
        const cfg = _appConfig || {};
        const sem = _semester || {};
        const pr = _prompts || {};

        const setVal = (id, v) => {
            const el = document.getElementById(id);
            if (el) el.value = v ?? "";
        };
        const setChk = (id, v) => {
            const el = document.getElementById(id);
            if (el) el.checked = !!v;
        };

        // General & Calendar
        setVal("setUiLanguage", cfg.ui_language || "en");
        setVal("setCalendarSystem", sem.calendar_system || cfg.calendar_system || "gregorian");
        setVal("setWeekStart", sem.week_start_day || cfg.week_start_day || "mon");
        setVal("setTimezone", sem.timezone || cfg.timezone || "UTC");
        setVal("setSemesterName", sem.name || "");
        setVal("setSemesterStart", sem.start_date || "");
        setVal("setSemesterEnd", sem.end_date || "");

        // API & Engine
        const keyInput = document.getElementById("setGeminiApiKey");
        const keyBadge = document.getElementById("setApiKeyStatusBadge");
        if (keyInput) {
            keyInput.value = "";
            keyInput.placeholder = cfg.has_gemini_api_key
                ? `${cfg.gemini_api_key_masked} (${cfg.gemini_api_key_source})`
                : "AIza...";
        }
        if (keyBadge) {
            keyBadge.textContent = cfg.has_gemini_api_key
                ? `Configured (${cfg.gemini_api_key_masked} · ${cfg.gemini_api_key_source})`
                : "Not Configured";
            keyBadge.className = `settings-status-pill ${cfg.has_gemini_api_key ? "ok" : "warn"}`;
        }

        setVal("setDefaultEngine", cfg.default_engine || "gemini");
        setVal("setChunkMinutes", cfg.chunk_minutes ?? 15);
        setChk("setDefaultPolish", cfg.default_polish);
        setChk("setGeoGuardEnabled", cfg.geo_guard_enabled);
        setVal(
            "setGeoBlockedCountries",
            Array.isArray(cfg.geo_guard_blocked_countries)
                ? cfg.geo_guard_blocked_countries.join(", ")
                : "IR"
        );

        const whisperNote = document.getElementById("setWhisperAvailNote");
        if (whisperNote) {
            whisperNote.textContent = _whisperAvailable
                ? "Local Whisper package detected and ready."
                : "Local Whisper not installed (optional: pip install -r requirements-whisper.txt).";
        }

        renderModelCatalogRows();

        // Prompt Studio
        const presetSel = document.getElementById("setPromptPreset");
        if (presetSel && pr.presets) {
            presetSel.innerHTML = Object.entries(pr.presets)
                .map(([pid, pObj]) => `<option value="${_esc(pid)}">${_esc(pObj.label || pid)}</option>`)
                .join("");
            if (pr.active_preset && pr.presets[pr.active_preset]) {
                presetSel.value = pr.active_preset;
            }
        }
        setVal("setStage1Prompt", pr.stage_1_system_prompt || "");
        setVal("setStage2Prompt", pr.stage_2_system_prompt || "");
        setVal("setPolishTemplate", pr.polish_notes_prompt_template || "");

        // Security
        const defaultPinBanner = document.getElementById("setDefaultPinWarning");
        if (defaultPinBanner) {
            defaultPinBanner.classList.toggle("hidden", !_isDefaultPin);
        }
        setVal("setCurrentPin", "");
        setVal("setNewPin", "");
        setVal("setConfirmPin", "");
    }

    function renderModelCatalogRows() {
        const container = document.getElementById("setModelsCatalogList");
        if (!container) return;
        const models = (_modelsConfig && _modelsConfig.models) || [];
        if (!models.length) {
            container.innerHTML = `<div class="muted-note">No models configured.</div>`;
            return;
        }
        container.innerHTML = models.map((m, idx) => `
            <div class="model-editor-row" data-model-idx="${idx}">
                <input type="checkbox" class="mdl-enabled" ${m.enabled !== false ? "checked" : ""} title="Enabled">
                <input type="text" class="form-control form-control-sm ltr-mono mdl-id" value="${_esc(m.id)}" placeholder="gemini-2.5-flash">
                <input type="text" class="form-control form-control-sm mdl-name" value="${_esc(m.name || m.id)}" placeholder="Display Name">
                <input type="number" class="form-control form-control-sm mdl-rpd tabular-nums" value="${Number(m.rpd || 500)}" min="1" title="RPD" style="width:74px;">
                <div class="model-row-actions">
                    <button type="button" class="btn-secondary btn-sm btn-icon-only" data-mdl-act="up" data-idx="${idx}" title="Move Up">↑</button>
                    <button type="button" class="btn-secondary btn-sm btn-icon-only" data-mdl-act="down" data-idx="${idx}" title="Move Down">↓</button>
                    <button type="button" class="btn-danger-outline btn-sm btn-icon-only" data-mdl-act="del" data-idx="${idx}" title="Remove">×</button>
                </div>
            </div>
        `).join("");

        container.querySelectorAll("[data-mdl-act]").forEach((btn) => {
            btn.addEventListener("click", () => {
                collectModelsFromDom();
                const act = btn.dataset.mdlAct;
                const i = Number(btn.dataset.idx);
                const list = _modelsConfig.models;
                if (act === "up" && i > 0) {
                    [list[i - 1], list[i]] = [list[i], list[i - 1]];
                } else if (act === "down" && i < list.length - 1) {
                    [list[i + 1], list[i]] = [list[i], list[i + 1]];
                } else if (act === "del" && list.length > 1) {
                    list.splice(i, 1);
                }
                list.forEach((item, r) => { item.rank = r + 1; });
                renderModelCatalogRows();
            });
        });
    }

    function collectModelsFromDom() {
        const container = document.getElementById("setModelsCatalogList");
        if (!container) return [];
        const rows = Array.from(container.querySelectorAll(".model-editor-row"));
        const existing = (_modelsConfig && _modelsConfig.models) || [];
        const out = [];
        rows.forEach((row, idx) => {
            const prev = existing[idx] || {};
            const id = row.querySelector(".mdl-id")?.value.trim();
            if (!id) return;
            out.push(Object.assign({}, prev, {
                id,
                name: row.querySelector(".mdl-name")?.value.trim() || id,
                enabled: !!row.querySelector(".mdl-enabled")?.checked,
                rpd: Number(row.querySelector(".mdl-rpd")?.value || 500),
                rank: idx + 1,
                provider: prev.provider || "gemini",
            }));
        });
        if (_modelsConfig) _modelsConfig.models = out;
        return out;
    }

    async function saveGeneralAndSemester() {
        const ui_language = document.getElementById("setUiLanguage")?.value || "en";
        const calendar_system = document.getElementById("setCalendarSystem")?.value || "gregorian";
        const week_start_day = document.getElementById("setWeekStart")?.value || "mon";
        const timezone = document.getElementById("setTimezone")?.value.trim() || "UTC";
        const name = document.getElementById("setSemesterName")?.value.trim() || "";
        const start_date = document.getElementById("setSemesterStart")?.value.trim() || "";
        const end_date = document.getElementById("setSemesterEnd")?.value.trim() || "";

        const res1 = await _api("/api/config/app", {
            method: "PUT",
            body: JSON.stringify({ ui_language, calendar_system, week_start_day, timezone }),
        });
        if (!res1.ok) {
            const err = await res1.json().catch(() => ({}));
            throw new Error(err.detail || "Failed to save general settings.");
        }

        const semPayload = { calendar_system, week_start_day, timezone };
        if (name) semPayload.name = name;
        if (start_date) semPayload.start_date = start_date;
        if (end_date) semPayload.end_date = end_date;

        const res2 = await _api("/api/schedule/semester", {
            method: "PUT",
            body: JSON.stringify(semPayload),
        });
        if (!res2.ok) {
            const err = await res2.json().catch(() => ({}));
            throw new Error(err.detail || "Failed to save semester dates.");
        }

        if (window.I18n) window.I18n.setLang(ui_language);
        await loadAllSettingsData();
        populateSettingsForm();
        if (typeof window.fetchSchedule === "function") window.fetchSchedule();
        window.dispatchEvent(new CustomEvent("uni:config-updated"));
        _toast(_t("semester_saved", "Saved!"), "success");
    }

    async function saveEngineAndModels() {
        const apiKeyVal = document.getElementById("setGeminiApiKey")?.value.trim();
        const payload = {
            default_engine: document.getElementById("setDefaultEngine")?.value || "gemini",
            chunk_minutes: Number(document.getElementById("setChunkMinutes")?.value || 15),
            default_polish: !!document.getElementById("setDefaultPolish")?.checked,
            geo_guard_enabled: !!document.getElementById("setGeoGuardEnabled")?.checked,
            geo_guard_blocked_countries: document.getElementById("setGeoBlockedCountries")?.value || "IR",
        };
        if (apiKeyVal) payload.gemini_api_key = apiKeyVal;

        const res1 = await _api("/api/config/app", {
            method: "PUT",
            body: JSON.stringify(payload),
        });
        if (!res1.ok) {
            const err = await res1.json().catch(() => ({}));
            throw new Error(err.detail || "Failed to save engine settings.");
        }

        const models = collectModelsFromDom();
        if (models.length) {
            const res2 = await _api("/api/config/models", {
                method: "PUT",
                body: JSON.stringify({ models }),
            });
            if (!res2.ok) {
                const err = await res2.json().catch(() => ({}));
                throw new Error(err.detail || "Failed to save model catalog.");
            }
        }

        await loadAllSettingsData();
        populateSettingsForm();
        window.dispatchEvent(new CustomEvent("uni:config-updated"));
        _toast(_t("models_saved", "Engine & models saved."), "success");
    }

    async function savePrompts() {
        const payload = {
            active_preset: document.getElementById("setPromptPreset")?.value || "",
            stage_1_system_prompt: document.getElementById("setStage1Prompt")?.value || "",
            stage_2_system_prompt: document.getElementById("setStage2Prompt")?.value || "",
            polish_notes_prompt_template: document.getElementById("setPolishTemplate")?.value || "",
        };
        const res = await _api("/api/config/prompts", {
            method: "PUT",
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || "Failed to save prompts.");
        }
        await loadAllSettingsData();
        populateSettingsForm();
        _toast(_t("prompts_saved", "Prompts saved."), "success");
    }

    async function changePin() {
        const current_pin = document.getElementById("setCurrentPin")?.value.trim() || "";
        const new_pin = document.getElementById("setNewPin")?.value.trim() || "";
        const confirm_pin = document.getElementById("setConfirmPin")?.value.trim() || "";
        if (!new_pin || new_pin !== confirm_pin) {
            _toast(_t("pin_mismatch", "PIN confirmation does not match."), "danger");
            return;
        }
        const res = await _api("/api/auth/change-pin", {
            method: "POST",
            body: JSON.stringify({ current_pin, new_pin }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
            _toast(data.detail || "Failed to update PIN.", "danger");
            return;
        }
        await loadAllSettingsData();
        populateSettingsForm();
        _toast(_t("pin_updated", "PIN updated."), "success");
    }

    function wireModalListeners() {
        if (_initialized) return;
        _initialized = true;

        const modal = document.getElementById("modalSettings");
        if (modal) {
            modal.querySelectorAll(".settings-tab-btn").forEach((btn) => {
                btn.addEventListener("click", () => switchSettingsTab(btn.dataset.settingsTab));
            });

            const closeBtn = document.getElementById("btnCloseSettingsModal");
            if (closeBtn) closeBtn.addEventListener("click", close);

            modal.addEventListener("click", (e) => {
                if (e.target === modal) close();
            });

            document.getElementById("btnSaveGeneralSettings")?.addEventListener("click", async () => {
                try { await saveGeneralAndSemester(); } catch (e) { _toast(e.message, "danger"); }
            });

            document.getElementById("btnSaveEngineSettings")?.addEventListener("click", async () => {
                try { await saveEngineAndModels(); } catch (e) { _toast(e.message, "danger"); }
            });

            document.getElementById("btnTestGeminiKey")?.addEventListener("click", async () => {
                const btn = document.getElementById("btnTestGeminiKey");
                const rawKey = document.getElementById("setGeminiApiKey")?.value.trim() || "";
                if (btn) btn.disabled = true;
                try {
                    const res = await _api("/api/config/test-api-key", {
                        method: "POST",
                        body: JSON.stringify({ api_key: rawKey }),
                    });
                    const d = await res.json();
                    if (d.ok) {
                        _toast(`Gemini API OK (${(d.sample_models || []).slice(0, 3).join(", ")})`, "success");
                    } else {
                        _toast(d.error || "API key verification failed.", "danger");
                    }
                } catch (e) {
                    _toast(e.message || "Network error.", "danger");
                } finally {
                    if (btn) btn.disabled = false;
                }
            });

            document.getElementById("btnAddModelRow")?.addEventListener("click", () => {
                collectModelsFromDom();
                if (!_modelsConfig) _modelsConfig = { models: [] };
                _modelsConfig.models.push({
                    id: "",
                    name: "",
                    provider: "gemini",
                    tier: "standard",
                    rank: _modelsConfig.models.length + 1,
                    rpm: 10,
                    tpm: 250000,
                    rpd: 500,
                    enabled: true,
                });
                renderModelCatalogRows();
            });

            document.getElementById("btnResetModels")?.addEventListener("click", async () => {
                const res = await _api("/api/config/models/reset", { method: "POST" });
                if (res.ok) {
                    await loadAllSettingsData();
                    populateSettingsForm();
                    window.dispatchEvent(new CustomEvent("uni:config-updated"));
                    _toast("Model catalog reset to defaults.", "success");
                }
            });

            document.getElementById("btnApplyPromptPreset")?.addEventListener("click", async () => {
                const preset_id = document.getElementById("setPromptPreset")?.value || "";
                if (!preset_id) return;
                const res = await _api("/api/config/prompts/reset", {
                    method: "POST",
                    body: JSON.stringify({ preset_id }),
                });
                if (res.ok) {
                    await loadAllSettingsData();
                    populateSettingsForm();
                    _toast("Prompt preset applied.", "success");
                }
            });

            document.getElementById("btnSavePrompts")?.addEventListener("click", async () => {
                try { await savePrompts(); } catch (e) { _toast(e.message, "danger"); }
            });

            document.getElementById("btnResetPrompts")?.addEventListener("click", async () => {
                const res = await _api("/api/config/prompts/reset", { method: "POST", body: JSON.stringify({}) });
                if (res.ok) {
                    await loadAllSettingsData();
                    populateSettingsForm();
                    _toast("Prompts reset to defaults.", "success");
                }
            });

            document.getElementById("btnChangePinSubmit")?.addEventListener("click", changePin);
        }

        // First-Run Setup Wizard
        const wiz = document.getElementById("modalSetupWizard");
        if (wiz) {
            document.getElementById("btnWizardSkip")?.addEventListener("click", async () => {
                await _api("/api/config/app", { method: "PUT", body: JSON.stringify({ setup_completed: true }) });
                wiz.classList.add("hidden");
            });
            document.getElementById("btnWizardFinish")?.addEventListener("click", async () => {
                const lang = document.getElementById("wizLanguage")?.value || "en";
                const cal = document.getElementById("wizCalendar")?.value || (lang === "fa" ? "jalali" : "gregorian");
                const payload = {
                    ui_language: lang,
                    calendar_system: cal,
                    week_start_day: cal === "jalali" ? "sat" : "mon",
                    timezone: cal === "jalali" ? "Asia/Tehran" : "UTC",
                    geo_guard_enabled: !!document.getElementById("wizGeoGuard")?.checked,
                    gemini_api_key: document.getElementById("wizApiKey")?.value.trim() || undefined,
                    new_pin: document.getElementById("wizNewPin")?.value.trim() || undefined,
                    semester_name: document.getElementById("wizSemName")?.value.trim() || undefined,
                    semester_start_date: document.getElementById("wizSemStart")?.value.trim() || undefined,
                    semester_end_date: document.getElementById("wizSemEnd")?.value.trim() || undefined,
                    prompt_preset: lang === "fa" ? "bilingual_fa_en" : "english_academic",
                };
                const res = await _api("/api/setup/complete", {
                    method: "POST",
                    body: JSON.stringify(payload),
                });
                const d = await res.json().catch(() => ({}));
                if (!res.ok) {
                    _toast(d.detail || "Setup failed.", "danger");
                    return;
                }
                if (window.I18n) window.I18n.setLang(lang);
                wiz.classList.add("hidden");
                await loadAllSettingsData();
                if (typeof window.fetchSchedule === "function") window.fetchSchedule();
                window.dispatchEvent(new CustomEvent("uni:config-updated"));
                _toast(_t("saved_ok", "Setup completed!"), "success");
            });
        }
    }

    async function open(defaultTab) {
        wireModalListeners();
        const modal = document.getElementById("modalSettings");
        if (!modal) return;
        switchSettingsTab(defaultTab || "settingsPaneGeneral");
        modal.classList.remove("hidden");
        try {
            await loadAllSettingsData();
            populateSettingsForm();
        } catch (e) {
            _toast(e.message || "Could not load settings.", "danger");
        }
    }

    function close() {
        const modal = document.getElementById("modalSettings");
        if (modal) modal.classList.add("hidden");
    }

    async function syncFromAppConfig() {
        wireModalListeners();
        try {
            await loadAllSettingsData();
            const wiz = document.getElementById("modalSetupWizard");
            if (wiz && _appConfig && _appConfig.setup_completed === false) {
                wiz.classList.remove("hidden");
            }
        } catch (_e) {}
        return _appConfig;
    }

    window.SettingsStudio = {
        open,
        close,
        syncFromAppConfig,
        getConfig: () => _appConfig,
    };
})();
