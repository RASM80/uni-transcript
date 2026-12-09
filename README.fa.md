<div align="center" dir="rtl">

# Uni-Transcript Studio

**استودیو خودمیزبان ضبط کلاس، برنامه‌ریزی هوشمند، پیاده‌سازی صوت با هوش مصنوعی و جزوه‌سازی دانشگاهی**

<p dir="ltr">
  <a href="README.md">English</a> &nbsp;|&nbsp; <strong>فارسی (Persian)</strong>
</p>

<p dir="ltr">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-3b82f6.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/Python-3.10%2B-10b981.svg" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/Backend-FastAPI-009688.svg" alt="FastAPI">
  <img src="https://img.shields.io/badge/Engines-Gemini%20%2B%20Local%20Whisper-8b5cf6.svg" alt="Gemini + Whisper">
  <img src="https://img.shields.io/badge/UI-Desktop%20%2B%20Mobile%20%7C%20Dark%20%26%20Light-f59e0b.svg" alt="Desktop + Mobile Studio UI">
</p>

</div>

---

<div dir="rtl">

## فهرست مطالب

1. [معرفی](#overview)
2. [راه‌اندازی سریع در ۵ دقیقه (راهنمای نصب)](#quick-start)
3. [رابط وب استودیو](#web-ui)
4. [تقویم و زمان‌بندی دروس](#calendar-timing)
5. [استودیو پرامپت و حافظه واژگان](#prompt-studio)
6. [نسخه موبایل و ضبط روی وای‌فای](#mobile-companion)
7. [خط فرمان (CLI) و مدل‌های Local Whisper](#cli-reference)
8. [تنظیمات (`.env`) و ساختار داده‌ها](#self-hosting)
9. [رفع اشکال و تست‌ها](#troubleshooting)
10. [مجوز (License)](#license)

---

<a id="overview"></a>
## معرفی

- **خودمیزبان و خصوصی:** تمام صوت‌ها، متن‌ها، دروس، پرامپت‌ها و کلیدهای API داخل پوشه‌های مستثنی از Git (`data/`، `Voice/`، `output/`) ذخیره می‌شوند.
- **مناسب دروس تخصصی و دوزبانه:** واژه‌نامه اختصاصی هر درس، پرامپت‌های قابل تنظیم و حافظه خودآموز خطاهای آوایی برای گفتار ترکیبی فارسی–انگلیسی.
- **رابط کاربری دسکتاپ و موبایل:** تم تیره/روشن، تغییر آنی **فارسی RTL** و **انگلیسی LTR** و اتصال سریع گوشی با QR کد.
- **دو موتور پیاده‌سازی:** **Google Gemini ابری** (Fallback چسبنده، صف FIFO، جزوه‌سازی مرحله ۲) + موتور آفلاین **Local Whisper** (`CUDA` / `MPS` / `CPU`).
- **تقویم آزاد:** پشتیبانی همزمان از **شمسی (جلالی)** و **میلادی**، انتخاب شروع هفته، منطقه زمانی IANA و ۴ الگوی زمان‌بندی.

---

<a id="quick-start"></a>
## راه‌اندازی سریع در ۵ دقیقه (راهنمای نصب)

برای شروع **نیازی به ویرایش دستی فایل‌های JSON یا تنظیم متغیر محیطی در ترمینال نیست**. تمام تنظیمات از داخل رابط وب قابل انجام است.

### گام ۱: نصب پیش‌نیازها

1. **پایتون ۳.۱۰ به بالا** — دانلود از [python.org](https://www.python.org/downloads/).
2. **FFmpeg و FFprobe** (برای فیلتر صدا و برش فایل‌های صوتی الزامی است):
   - **ویندوز (PowerShell):**

</div>

```powershell
winget install Gyan.FFmpeg
```

<div dir="rtl">

   - **مک (Homebrew):**

</div>

```bash
brew install ffmpeg
```

<div dir="rtl">

   - **لینوکس (Ubuntu / Debian):**

</div>

```bash
sudo apt update && sudo apt install -y ffmpeg
```

<div dir="rtl">

3. **کلید API گوگل جمینی** (نسخه رایگان در دسترس است) — دریافت از [Google AI Studio](https://aistudio.google.com/apikey) *(در صورت استفاده انحصاری از Local Whisper آفلاین اختیاری است)*.

### گام ۲: نصب خودکار با یک دستور (پیشنهادی)

اسکریپت نصب به‌صورت خودکار پایتون `3.10+` و `FFmpeg` را بررسی می‌کند، محیط مجازی `env` را می‌سازد، پیش‌نیازها را نصب می‌کند، پوشه `data/` و فایل `.env` را (بدون بازنویسی فایل‌های موجود) آماده می‌کند و در پایان اجرای استودیو را پیشنهاد می‌دهد:

**ویندوز (PowerShell):**

</div>

```powershell
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
.\install.ps1
```

<div dir="rtl">

*(یا نصب مستقیم تک‌خطی در PowerShell:)*

</div>

```powershell
irm https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.ps1 | iex
```

<div dir="rtl">

**لینوکس، مک و ویندوز (Git Bash / WSL):**

</div>

```bash
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
chmod +x install.sh
./install.sh
```

<div dir="rtl">

*(یا نصب مستقیم تک‌خطی:)*

</div>

```bash
curl -fsSL https://raw.githubusercontent.com/RASM80/uni-transcript/main/install.sh | bash
```

<div dir="rtl">

> **گزینه‌های نصاب:** برای نصب هم‌زمان موتور آفلاین Local Whisper از `--whisper` (در PowerShell: `-Whisper`)، برای اجرای خودکار پس از نصب از `--start` (`-Start`) و برای نصب بدون اجرا از `--no-start` (`-NoStart`) استفاده کنید.

<details>
<summary>نصب دستی (روش جایگزین)</summary>

**ویندوز (PowerShell):**

</div>

```powershell
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
python -m venv env
.\env\Scripts\Activate.ps1
pip install -r requirements.txt
```

<div dir="rtl">

**لینوکس و مک (Bash/Zsh):**

</div>

```bash
git clone https://github.com/RASM80/uni-transcript.git
cd uni-transcript
python3 -m venv env
source env/bin/activate
pip install -r requirements.txt
```

<div dir="rtl">

*(اختیاری — فقط در صورت نیاز به پیاده‌سازی آفلاین با Whisper محلی):*

</div>

```bash
pip install -r requirements-whisper.txt
```

<div dir="rtl">

</details>

<div dir="rtl">

### گام ۳: اجرای استودیو

</div>

```bash
python run_dashboard.py
```

<div dir="rtl">

در ترمینال آدرس `http://localhost:8000`، آدرس و QR کد موبایل، وضعیت FFmpeg و رمز اولیه چاپ می‌شود.

### گام ۴: ورود و ویزارد راه‌اندازی

1. آدرس `http://localhost:8000` را باز کرده و با رمز اولیه **`123456`** وارد شوید.
2. در ویزارد: زبان (`فارسی`/`انگلیسی`)، تقویم (`شمسی`/`میلادی`)، تاریخ ترم، کلید API (اختیاری) و PIN شخصی خود را ثبت کنید.

---

<a id="web-ui"></a>
## رابط وب استودیو

| بخش | امکانات کلیدی |
|---|---|
| **برنامه (Schedule)** | جلسات هفتگی یا بر اساس درس، فیلتر وضعیت، اتصال صوت، ثبت تعطیلی. |
| **دروس (Courses)** | **مشخصات و زمان‌بندی** (رنگ، تاریخ، الگو، زنگ‌ها) + **دانش و پرامپت** (زبان، کلمات کلیدی، واژه‌نامه، پرامپت اختصاصی). |
| **بارگذاری (Upload)** | آپلود قطعه‌بندی‌شده (`.m4a`, `.mp3`, `.wav`, `.ogg`, `.opus`, `.webm`, `.flac`, `.mp4`)، مدیریت صف، حذف ایمن صوت. |
| **پردازش (Transcribe)** | انتخاب **Gemini** یا **Local Whisper**، اولویت مدل‌ها، مرحله ۲ `--polish`، طول قطعه، Fallback چسبنده، پیشرفت زنده SSE و صف FIFO. |
| **متن (Transcripts)** | پخش‌کننده هماهنگ، پرش با کلیک روی `[HH:MM:SS]`، جستجو، کلید متن خام / جزوه علمی و خروجی **TXT / SRT / MD**. |
| **واژه‌نامه (Lexicon)** | بانک واژگان پایه و قواعد آوایی یادگرفته‌شده هر درس. |
| **تنظیمات (Settings)** | **عمومی و تقویم**، **API و موتور** (تست کلید، کاتالوگ مدل‌ها، Geo-Guard)، **استودیو پرامپت**، **امنیت** (تغییر PIN). |

---

<a id="calendar-timing"></a>
## تقویم و زمان‌بندی دروس

- **تبدیل خودکار تقویم:** جابه‌جایی بین **شمسی** و **میلادی** در تنظیمات همراه با تبدیل خودکار تاریخ دروس.
- **شروع هفته و منطقه زمانی:** `شنبه` / `دوشنبه` / `یکشنبه` + منطقه زمانی IANA (مثلاً `Asia/Tehran`).
- **بازه زمانی اختصاصی درس:** ارث‌بری از ترم یا ثبت `Start Date` / `End Date` مجزا برای هر درس.
- **۴ حالت زمان‌بندی:** `weekly` (پشتیبانی از چند زنگ در یک روز)، `biweekly` (یک‌هفته‌درمیان)، `ad_hoc` (تاریخ‌های دستی)، `undated` (بدون تقویم ثابت).

---

<a id="prompt-studio"></a>
## استودیو پرامپت و حافظه واژگان

- **استودیو پرامپت:** ۳ قالب آماده یک‌کلیکی (`Bilingual Persian–English`، `English Academic`، `General Verbatim`)، ویرایش پرامپت‌های سراسری و پرامپت اختصاصی برای هر درس.
- **حافظه خودآموز:** ممیزی مرحله ۲ اصلاحات فنی تکرارشونده را در `data/lexicon_memory.json` ثبت و در جلسات بعدی همان درس به مرحله ۱ تزریق می‌کند.

---

<a id="mobile-companion"></a>
## نسخه موبایل و ضبط روی وای‌فای

با اسکن QR کد (یا آدرس `http://<your-ip>:8000/?view=mobile`) باز می‌شود:
- بارگذاری صوت از گوشی روی `http://` معمولی کار می‌کند.
- **ضبط مستقیم با میکروفون مرورگر در موبایل** به **HTTPS** نیاز دارد: ساخت گواهی با `mkcert` (یا پروکسی Caddy/Nginx/Tailscale)، ثبت `SSL_CERTFILE` و `SSL_KEYFILE` در `.env` و اجرای مجدد `run_dashboard.py`.

---

<a id="cli-reference"></a>
## خط فرمان (CLI) و مدل‌های Local Whisper

### Gemini ابری (`api_transcribe.py`)

</div>

```bash
python api_transcribe.py Voice/lecture.m4a --dry-run
python api_transcribe.py Voice/lecture.m4a -c auto --polish
python api_transcribe.py Voice/lecture.m4a -c statinf --resume
python api_transcribe.py Voice/ -s 600 --skip-existing
python api_transcribe.py Voice/ --batch --detach
python api_transcribe.py --check-batch
```

<div dir="rtl">

### Whisper محلی (`transcribe.py`) و دانلود جداگانه مدل‌ها

نیازمند `pip install -r requirements-whisper.txt`. تشخیص خودکار `cuda` / `mps` / `cpu`.

- **دانلود خودکار یا جداگانه (آفلاین):** در اولین اجرا، مدل به‌صورت خودکار در پوشه `whisper_models/` (قابل تغییر با `WHISPER_MODELS_DIR`) دانلود می‌شود. همچنین می‌توانید فایل مدل را **به‌صورت جداگانه دانلود کرده** و مستقیماً داخل `whisper_models/` قرار دهید تا بدون نیاز به اینترنت اجرا شود.
- **فایل‌های مدل پشتیبانی‌شده:** فقط فایل‌های رسمی چک‌پوینت PyTorch کتابخانه **`openai-whisper` با پسوند `.pt`** *(فایل‌های `.bin` / `.gguf` مربوط به `faster-whisper` یا `whisper.cpp` پشتیبانی نمی‌شوند)*:

| فلگ CLI | نام فایل در `whisper_models/` | شناسه هاب OpenAI Whisper | توضیح |
|---|---|---|---|
| `--model turbo` *(پیش‌فرض)* | `large-v3-turbo.pt` | `turbo` | تعادل بهینه سرعت و دقت |
| `--model v3` | `large-v3.pt` | `large-v3` | بیشترین دقت چندزبانه |

</div>

```bash
python transcribe.py Voice/lecture.m4a --course statinf --model turbo --out-dir output --enhance
python transcribe.py Voice/lecture.m4a --language fa --device auto --model v3 --out-dir output
```

<div dir="rtl">

### پالایشگر جزوه (`polish_notes.py`)

</div>

```bash
python polish_notes.py output/lecture/lecture_raw.txt --course statinf --clip
python polish_notes.py output/lecture/lecture_raw.txt --course statinf --api gemini
```

<div dir="rtl">

---

<a id="self-hosting"></a>
## تنظیمات (`.env`) و ساختار داده‌ها

| متغیر | پیش‌فرض | کاربرد |
|---|---|---|
| `GEMINI_API_KEY` | *(خالی)* | کلید API جمینی (یا ثبت از رابط وب) |
| `DATA_DIR` / `VOICE_DIR` / `OUTPUT_DIR` | `data` / `Voice` / `output` | مسیر داده‌ها، صوت‌ها و خروجی‌ها |
| `WHISPER_MODELS_DIR` | `whisper_models` | پوشه نگهداری فایل‌های `.pt` مدل Whisper |
| `HOST` / `PORT` / `ROOT_PATH` | `0.0.0.0` / `8000` / *(خالی)* | آدرس، پورت و پیشوند Reverse Proxy |
| `SSL_CERTFILE` / `SSL_KEYFILE` / `HTTPS_ONLY` | *(خالی)* / `false` | گواهی TLS مستقیم یا کوکی امن پشت پروکسی HTTPS |
| `ALLOWED_ORIGINS` / `TRUST_PROXY_HEADERS` | *(local+LAN)* / `false` | لیست مجاز CORS و اعتماد به `X-Forwarded-For` |
| `MAX_UPLOAD_CHUNK_MB` / `MAX_UPLOAD_TOTAL_CHUNKS` | `25` / `500` | محدودیت حجم و تعداد قطعات آپلود |
| `GEO_GUARD_ENABLED` / `GEO_GUARD_BLOCKED_COUNTRIES` | `false` / `IR` | کنترل اختیاری موقعیت آی‌پی پیش از تماس ابری |

- **قالب‌های مخزن:** `templates/*.example.json`
- **داده‌های محلی (`data/` در `.gitignore`):** `app_config.json`، `courses_config.json`، `course_schedule.json`، `prompts_config.json`، `models_config.json`، `lexicon_memory.json`، `.web_auth.json` (`scrypt`)، `.web_sessions.json`، `server.log`، `.trash/`.
- **Healthcheck:** مسیر `GET /healthz` وضعیت سرور، FFmpeg و Whisper را برمی‌گرداند.

---

<a id="troubleshooting"></a>
## رفع اشکال و تست‌ها

- **نبود FFmpeg:** نصب کنید و ترمینال را دوباره باز کنید (`ffmpeg -version`).
- **فراموشی PIN:** سرور را ببندید، `data/.web_auth.json` را حذف و سرور را دوباره اجرا کنید (`123456`).
- **به‌روزرسانی:** `git pull` و `pip install -r requirements.txt` — اطلاعات پوشه‌های `data/`، `Voice/` و `output/` دست‌نخورده می‌مانند.

</div>

```bash
python -m unittest discover -p "test_*.py" -v
node --check static/js/icons.js static/js/i18n.js static/js/ui_effects.js static/js/settings_studio.js static/js/upload_manager.js static/js/app.js static/js/mobile.js
```

<div dir="rtl">

---

<a id="license"></a>
## مجوز (License)

منتشرشده تحت مجوز [MIT](LICENSE).

</div>
