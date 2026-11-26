/**
 * upload_manager.js - Non-blocking Concurrent Audio Upload Manager
 * 
 * Provides background multi-file upload queueing (up to 10 files),
 * controlled concurrency limiter (default 2 on desktop, 1 on mobile),
 * slice transport via XMLHttpRequest with real-time per-byte progress,
 * speed/ETA calculations, retry logic, screen wake lock persistence,
 * and unified event pub/sub for desktop and mobile drawer UI widgets.
 */

(function (window) {
    "use strict";

    function toPersianDigits(num) {
        if (num === null || num === undefined) return "";
        const farsiDigits = ["۰", "۱", "۲", "۳", "۴", "۵", "۶", "۷", "۸", "۹"];
        return String(num).replace(/[0-9]/g, function (w) {
            return farsiDigits[+w];
        });
    }

    function formatBytes(bytes) {
        if (!bytes || bytes === 0) return "۰ MB";
        const mb = bytes / (1024 * 1024);
        return toPersianDigits(mb.toFixed(1)) + " MB";
    }

    function formatSpeed(bytesPerSec) {
        if (!bytesPerSec || bytesPerSec <= 0) return "۰ KB/s";
        const mbps = bytesPerSec / (1024 * 1024);
        if (mbps >= 1.0) {
            return toPersianDigits(mbps.toFixed(1)) + " MB/s";
        }
        const kbps = bytesPerSec / 1024;
        return toPersianDigits(Math.round(kbps)) + " KB/s";
    }

    function formatEta(seconds) {
        if (!seconds || seconds <= 0 || !isFinite(seconds)) return "";
        if (seconds < 60) {
            return toPersianDigits(Math.ceil(seconds)) + " ثانیه باقی‌مانده";
        }
        const m = Math.floor(seconds / 60);
        const s = Math.ceil(seconds % 60);
        return toPersianDigits(m) + " دقیقه و " + toPersianDigits(s) + " ثانیه";
    }

    const UploadManager = {
        MAX_CAPACITY: 10,
        concurrencyLimit: 2,
        chunkSize: 5 * 1024 * 1024, // 5MB standard
        queue: [], // Array of UploadTask
        listeners: [],
        wakeLock: null,
        activeCount: 0,
        isMobile: false,

        init(options) {
            options = options || {};
            this.isMobile = !!options.isMobile;
            if (this.isMobile) {
                this.concurrencyLimit = options.concurrencyLimit || 1;
                this.chunkSize = options.chunkSize || 2 * 1024 * 1024; // 2MB on mobile
            } else {
                this.concurrencyLimit = options.concurrencyLimit || 2;
                this.chunkSize = options.chunkSize || 5 * 1024 * 1024;
            }

            // Beforeunload warning
            window.addEventListener("beforeunload", (e) => {
                if (this.hasActive()) {
                    e.preventDefault();
                    e.returnValue = "بارگذاری فایل‌ها در حال انجام است. آیا مطمئنید که می‌خواهید صفحه را ترک کنید؟";
                    return e.returnValue;
                }
            });

            // Visibility change WakeLock re-acquisition
            document.addEventListener("visibilitychange", async () => {
                if (document.visibilityState === "visible" && this.hasActive()) {
                    await this.acquireWakeLock();
                }
            });
        },

        subscribe(fn) {
            if (typeof fn === "function" && !this.listeners.includes(fn)) {
                this.listeners.push(fn);
            }
            return () => {
                this.listeners = this.listeners.filter(l => l !== fn);
            };
        },

        notify() {
            const snapshot = this.getSnapshot();
            for (const fn of this.listeners) {
                try {
                    fn(snapshot);
                } catch (err) {
                    console.error("UploadManager listener error:", err);
                }
            }
        },

        getSnapshot() {
            const total = this.queue.length;
            const queued = this.queue.filter(t => t.status === "queued").length;
            const uploading = this.queue.filter(t => t.status === "uploading").length;
            const completed = this.queue.filter(t => t.status === "completed").length;
            const error = this.queue.filter(t => t.status === "error").length;
            const cancelled = this.queue.filter(t => t.status === "cancelled").length;

            let totalBytes = 0;
            let uploadedBytes = 0;
            for (const t of this.queue) {
                totalBytes += t.size;
                uploadedBytes += (t.bytesUploaded || 0);
            }
            const overallPct = totalBytes > 0 ? Math.round((uploadedBytes / totalBytes) * 100) : 0;

            return {
                tasks: this.queue.map(t => ({ ...t })),
                total,
                queued,
                uploading,
                completed,
                error,
                cancelled,
                overallPct,
                concurrencyLimit: this.concurrencyLimit,
                hasActive: uploading > 0 || queued > 0
            };
        },

        hasActive() {
            return this.queue.some(t => t.status === "uploading" || t.status === "queued");
        },

        async acquireWakeLock() {
            try {
                if ("wakeLock" in navigator && !this.wakeLock) {
                    this.wakeLock = await navigator.wakeLock.request("screen");
                    this.wakeLock.addEventListener("release", () => {
                        this.wakeLock = null;
                    });
                }
            } catch (e) {
                // Ignore wakeLock failures
            }
        },

        async releaseWakeLock() {
            if (this.wakeLock) {
                try {
                    await this.wakeLock.release();
                } catch (e) {}
                this.wakeLock = null;
            }
        },

        setConcurrency(limit) {
            limit = parseInt(limit, 10);
            if (limit >= 1 && limit <= 5) {
                this.concurrencyLimit = limit;
                this.processQueue();
                this.notify();
            }
        },

        enqueue(files, metadata) {
            metadata = metadata || {};
            const incoming = Array.isArray(files) ? files : Array.from(files);
            if (incoming.length === 0) return 0;

            // Capacity enforcement (max 10 items in queue)
            const availableSlots = this.MAX_CAPACITY - this.queue.length;
            if (availableSlots <= 0) {
                if (window.showToast) {
                    window.showToast("ظرفیت صف بارگذاری تکمیل است (حداکثر ۱۰ فایل همزمان).", "warning");
                }
                return 0;
            }

            const accepted = incoming.slice(0, availableSlots);
            if (incoming.length > availableSlots && window.showToast) {
                window.showToast(`تنها ${toPersianDigits(availableSlots)} فایل به دلیل سقف صف بارگذاری پذیرفته شد.`, "warning");
            }

            for (const file of accepted) {
                let filename = file.name;
                // Collision check against current queue
                let counter = 1;
                const existingNames = new Set(this.queue.map(t => t.filename));
                const stem = filename.substring(0, filename.lastIndexOf(".")) || filename;
                const ext = filename.substring(filename.lastIndexOf(".")) || "";
                while (existingNames.has(filename)) {
                    filename = `${stem} (${counter})${ext}`;
                    counter++;
                }

                const totalChunks = Math.ceil(file.size / this.chunkSize) || 1;
                const uploadId = "upl_" + Date.now() + "_" + Math.floor(Math.random() * 10000);

                const task = {
                    id: uploadId,
                    file: file,
                    filename: filename,
                    size: file.size,
                    sizeMb: (file.size / (1024 * 1024)).toFixed(1),
                    courseId: metadata.courseId || "",
                    courseName: metadata.courseName || "",
                    sessionDate: metadata.sessionDate || "",
                    status: "queued", // queued, uploading, completed, error, cancelled
                    totalChunks: totalChunks,
                    currentChunk: 0,
                    progressPct: 0,
                    bytesUploaded: 0,
                    speedBytesSec: 0,
                    etaSeconds: 0,
                    errorMsg: null,
                    xhr: null,
                    retryCount: 0,
                    startTime: 0,
                    chunkStartTime: 0
                };

                this.queue.push(task);
            }

            this.acquireWakeLock();
            this.notify();
            this.processQueue();
            return accepted.length;
        },

        processQueue() {
            const activeTasks = this.queue.filter(t => t.status === "uploading");
            this.activeCount = activeTasks.length;

            while (this.activeCount < this.concurrencyLimit) {
                const nextTask = this.queue.find(t => t.status === "queued");
                if (!nextTask) break;

                this.activeCount++;
                this.uploadTask(nextTask);
            }

            if (this.activeCount === 0 && !this.hasActive()) {
                this.releaseWakeLock();
            }
        },

        async uploadTask(task) {
            task.status = "uploading";
            task.startTime = Date.now();
            task.errorMsg = null;
            this.notify();

            const backoffDelays = [1000, 2000, 4000, 8000, 15000];

            for (let i = task.currentChunk; i < task.totalChunks; i++) {
                if (task.status === "cancelled") {
                    break;
                }

                task.currentChunk = i;
                task.chunkStartTime = Date.now();

                const start = i * this.chunkSize;
                const end = Math.min(task.size, start + this.chunkSize);
                const chunkBlob = task.file.slice(start, end);

                let chunkSuccess = false;
                task.retryCount = 0;

                while (!chunkSuccess && task.retryCount <= 4) {
                    if (task.status === "cancelled") break;

                    try {
                        await this.sendChunk(task, i, chunkBlob, start);
                        chunkSuccess = true;
                    } catch (err) {
                        task.retryCount++;
                        if (task.retryCount > 4 || task.status === "cancelled") {
                            task.status = "error";
                            task.errorMsg = err.message || "خطا در برقراری ارتباط با سرور";
                            break;
                        }
                        const delay = backoffDelays[task.retryCount - 1] || 3000;
                        await new Promise(r => setTimeout(r, delay));
                    }
                }

                if (!chunkSuccess) {
                    break;
                }
            }

            if (task.status === "cancelled") {
                this.abortServerStaging(task.id);
            } else if (task.status === "uploading" && task.currentChunk >= task.totalChunks - 1) {
                task.status = "completed";
                task.progressPct = 100;
                task.bytesUploaded = task.size;
                task.speedBytesSec = 0;
                task.etaSeconds = 0;

                // Session Linking Hook
                if (task.courseId && task.sessionDate) {
                    this.linkUploadedSession(task);
                }

                // Batch Queue Hook
                this.addToBatchQueue(task.filename);

                if (window.showToast) {
                    window.showToast(`بارگذاری ${task.filename} با موفقیت پایان یافت.`, "success");
                }
            }

            this.activeCount = Math.max(0, this.activeCount - 1);
            this.notify();
            this.processQueue();
        },

        sendChunk(task, chunkIndex, chunkBlob, offset) {
            return new Promise((resolve, reject) => {
                if (task.status === "cancelled") {
                    return reject(new Error("Upload cancelled"));
                }

                const xhr = new XMLHttpRequest();
                task.xhr = xhr;

                const formData = new FormData();
                formData.append("upload_id", task.id);
                formData.append("chunk_index", chunkIndex);
                formData.append("total_chunks", task.totalChunks);
                formData.append("filename", task.filename);
                formData.append("chunk_file", chunkBlob, task.filename);

                let lastBytesLoaded = 0;

                xhr.upload.onprogress = (e) => {
                    if (e.lengthComputable) {
                        const currentUploaded = offset + e.loaded;
                        task.bytesUploaded = Math.min(task.size, currentUploaded);
                        task.progressPct = Math.round((task.bytesUploaded / task.size) * 100);

                        // Rolling speed calculation
                        const now = Date.now();
                        const timeDelta = (now - task.chunkStartTime) / 1000;
                        if (timeDelta > 0.3) {
                            task.speedBytesSec = e.loaded / timeDelta;
                            const remainingBytes = task.size - task.bytesUploaded;
                            if (task.speedBytesSec > 0) {
                                task.etaSeconds = remainingBytes / task.speedBytesSec;
                            }
                        }

                        UploadManager.notify();
                    }
                };

                xhr.onload = () => {
                    task.xhr = null;
                    if (xhr.status >= 200 && xhr.status < 300) {
                        try {
                            const res = JSON.parse(xhr.responseText);
                            if (res.status === "complete" && res.filename) {
                                task.filename = res.filename; // Server safe name
                            }
                            resolve(res);
                        } catch (e) {
                            resolve({});
                        }
                    } else if (xhr.status === 401) {
                        // Unauthorized
                        if (window.showLoginScreen) {
                            window.showLoginScreen();
                        }
                        reject(new Error("نیاز به ورود مجدد به سامانه (خطای احراز هویت)"));
                    } else {
                        reject(new Error(`خطای سرور (${xhr.status})`));
                    }
                };

                xhr.onerror = () => {
                    task.xhr = null;
                    reject(new Error("قطعی ارتباط شبکه یا سرور"));
                };

                xhr.onabort = () => {
                    task.xhr = null;
                    reject(new Error("بارگذاری لغو شد"));
                };

                xhr.open("POST", "/api/upload", true);
                xhr.send(formData);
            });
        },

        cancelTask(taskId) {
            const task = this.queue.find(t => t.id === taskId);
            if (!task) return;

            task.status = "cancelled";
            if (task.xhr) {
                try {
                    task.xhr.abort();
                } catch (e) {}
                task.xhr = null;
            }
            this.abortServerStaging(task.id);
            this.notify();
            this.processQueue();
        },

        retryTask(taskId) {
            const task = this.queue.find(t => t.id === taskId);
            if (!task || task.status === "uploading") return;

            task.status = "queued";
            task.errorMsg = null;
            this.acquireWakeLock();
            this.notify();
            this.processQueue();
        },

        clearCompleted() {
            this.queue = this.queue.filter(t => t.status !== "completed" && t.status !== "cancelled");
            this.notify();
        },

        abortServerStaging(uploadId) {
            try {
                const formData = new FormData();
                formData.append("upload_id", uploadId);
                if (window.apiFetch) {
                    window.apiFetch("/api/upload/abort", { method: "POST", body: formData }).catch(() => {});
                } else {
                    const xhr = new XMLHttpRequest();
                    xhr.open("POST", "/api/upload/abort", true);
                    xhr.send(formData);
                }
            } catch (e) {}
        },

        async linkUploadedSession(task) {
            try {
                const body = {
                    course_id: task.courseId,
                    date_jalali: task.sessionDate,
                    audio_files: [task.filename]
                };
                if (window.apiFetch) {
                    await window.apiFetch("/api/sessions/link", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify(body)
                    });
                }
                if (window.fetchSchedule) {
                    window.fetchSchedule();
                }
            } catch (err) {
                console.warn("Session linking background error:", err);
            }
        },

        addToBatchQueue(filename) {
            try {
                let current = [];
                const saved = localStorage.getItem("uni_batch_queue");
                if (saved) {
                    current = JSON.parse(saved);
                }
                if (!Array.isArray(current)) current = [];
                if (!current.includes(filename)) {
                    current.push(filename);
                    localStorage.setItem("uni_batch_queue", JSON.stringify(current));
                }
                if (window.batchQueue && !window.batchQueue.includes(filename)) {
                    window.batchQueue.push(filename);
                    if (window.updateBatchQueueDisplay) {
                        window.updateBatchQueueDisplay();
                    }
                }
                if (window.fetchVoiceFiles) {
                    window.fetchVoiceFiles();
                }
            } catch (err) {
                console.warn("Batch queue add error:", err);
            }
        },

        // Helper renderers for UI
        formatBytes: formatBytes,
        formatSpeed: formatSpeed,
        formatEta: formatEta,
        toPersianDigits: toPersianDigits
    };

    window.UploadManager = UploadManager;

})(window);
