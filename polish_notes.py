#!/usr/bin/env python3
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

# Ensure UTF-8 console output on Windows
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


# ==============================================================================
# 1. COURSE CONTEXTS & DOMAIN DICTIONARIES
# ==============================================================================
COURSE_CONTEXTS = {
    "power": {
        "title": "الکترونیک قدرت (Power Electronics)",
        "glossary": (
            "- Buck (باک): مبدل کاهنده ولتاژ\n"
            "- Boost (بوست): مبدل افزاینده ولتاژ\n"
            "- Buck-Boost (باک-بوست): مبدل معکوس‌کننده/کاهنده-افزاینده\n"
            "- CCM (Continuous Conduction Mode): مد هدایت پیوسته جریان سلف\n"
            "- DCM (Discontinuous Conduction Mode): مد هدایت ناپیوسته/گسسته جریان سلف\n"
            "- Vo, Vout: ولتاژ خروجی | Vin, Vs: ولتاژ ورودی/منبع\n"
            "- IL, i_L(t): جریان سلف | Io, Iout: جریان بار/خروجی | Is: جریان منبع\n"
            "- D: دیوتی سایکل (Duty Cycle, 0 <= D <= 1)\n"
            "- Ts: دوره تناوب سوئیچینگ | fs: فرکانس سوئیچینگ (fs = 1 / Ts)\n"
            "- ΔIL: ریپل جریان سلف | ΔVo: ریپل ولتاژ خروجی خازن\n"
            "- ESR: مقاومت معادل سری خازن (Equivalent Series Resistance)\n"
            "- ZVS / ZCS: سوئیچینگ در ولتاژ/جریان صفر (Soft Switching)\n"
            "- Line Regulation: تنظیم ولتاژ خروجی در برابر تغییرات ولتاژ ورودی\n"
            "- Load Regulation: تنظیم ولتاژ خروجی در برابر تغییرات جریان بار"
        )
    },
    "machines": {
        "title": "نظریه جامع ماشین‌های الکتریکی (Generalized Theory of Electrical Machines)",
        "glossary": (
            "- Park Transformation (تبدیل پارک): انتقال متغیرهای abc به دستگاه مرجع dq0\n"
            "- Clarke Transformation (تبدیل کلارک): انتقال متغیرهای سه فاز abc به دو فاز آلفا-بتا\n"
            "- d-q axis: محور مستقیم (direct) و محور متعامد (quadrature)\n"
            "- lambda_d, lambda_q: شارهای پیوندی محور d و q\n"
            "- v_ds, v_qs / i_ds, i_qs: ولتاژها و جریان‌های استاتور در محور dq\n"
            "- omega_r, omega_e: سرعت مکانیکی و سرعت سنکرون/الکتریکی روتور\n"
            "- Te: گشتاور الکترومغناطیسی تولیدی ماشین\n"
            "- L_d, L_q: اندوکتانس‌های محورهای d و q\n"
            "- MMF / EMF: نیروی محرکه مغناطیسی و الکتریکی"
        )
    },
    "fem": {
        "title": "روش اجزای محدود در مهندسی برق (Finite Element Method in EE)",
        "glossary": (
            "- Maxwell Equations (معادلات ماکسول): div(D)=rho, curl(E)=-dB/dt, curl(H)=J, div(B)=0\n"
            "- Mesh (مش‌بندی): تقسیم هندسه به المان‌های مثلثی یا چهارضلعی\n"
            "- Shape Functions N_i (توابع شکل یا توابع پایه المان)\n"
            "- Stiffness Matrix [K]: ماتریس سختی یا هدایت سیستم\n"
            "- Force Vector {F}: بردار بار، چشمه‌ها یا نیرو\n"
            "- Matrix Equation: [K]{u} = {F}\n"
            "- Dirichlet Boundary Condition: شرایط مرزی اساسی (مقدار پتانسیل روی مرز مشخص است)\n"
            "- Neumann Boundary Condition: شرایط مرزی طبیعی (مشتق عمودی یا شار مشخص است)\n"
            "- Galerkin Method (روش باقیمانده وزنی گالرکین)"
        )
    },
    "general": {
        "title": "مهندسی برق و سیستم‌های دینامیکی",
        "glossary": (
            "- State-Space: dx/dt = Ax + Bu, y = Cx + Du\n"
            "- Transfer Function: H(s) = Y(s) / U(s)\n"
            "- Laplace & Fourier Transforms\n"
            "- Bode Plot, Nyquist, Stability margins"
        )
    }
}


# ==============================================================================
# 2. SYSTEM PROMPT BUILDER
# ==============================================================================
def build_ai_prompt(course_key: str, transcript_chunk: str, part_info: str = "") -> str:
    ctx = COURSE_CONTEXTS.get(course_key, COURSE_CONTEXTS["general"])
    course_title = ctx["title"]
    glossary = ctx["glossary"]

    prompt = f"""# دستورالعمل تخصصی پالایش و نگارش جزوه درسی مهندسی برق

## مشخصات درس
- **عنوان درس:** {course_title}
- **بخش:** {part_info if part_info else "متن پیاده‌شده از صدای ضبط‌شده کلاس دانشگاهی"}

## فرهنگ واژگان و متغیرهای استاندارد درس:
{glossary}

---

## نقش شما (System Role):
شما یک استاد برجسته مهندسی برق و دستیار آموزشی نخبه دانشگاهی هستید. در زیر، متن پیاده‌شده به صورت گفتار محاوره‌ای (ASR) از ضبط صدای کلاس درس دانشگاه قرار دارد. به علت ضبط در کلاس، ممکن است برخی کلمات دچار غلط املایی یا لکنت باشند.

## وظایف شما در بازنویسی و تبدیل به جزوه:
1. **فرمول‌نویسی استاندارد LaTeX:**
   - تمام فرمول‌ها و روابط ریاضی و مداری را با نمادگذاری دقیق LaTeX بنویسید (فرمول‌های درون‌خطی با `$ ... $` و فرمول‌های اصلی روی سطر جدا با `$$ ... $$`).
   - تبدیل عبارات محاوره‌ای به روابط دقیق (مثال: «دلتا کیو میشه سی دلتا وی» تبدیل شود به `$$ \\Delta Q = C \\Delta V_o $$`).
   - اسامی متغیرها به صورت استاندارد انگلیسی نوشته شوند ($V_o, V_s, I_L, D, T_s, f_s$).

2. **حذف حواشی و تپق‌های گفتاری:**
   - تمام شوخی‌ها، مکث‌ها، سؤالات تکراری مخاطب‌سنجی («قبول دارید؟»، «درسته؟»، «ببینید بچه‌ها»، لکنت‌ها) را حذف کنید.
   - لحن نهایی باید کاملاً آکادمیک، شیوا، پیوسته و مناسب جزوه رتبه‌اول کلاس باشد.

3. **ساختاربندی با مارک‌داون پیشرفته (Obsidian-Friendly):**
   - از تیترهای سلسله‌مراتبی (`##`, `###`) برای عنوان‌بندی مباحث استفاده کنید.
   - از نکات برجسته به سبک Obsidian Callout استفاده کنید:
     `> [!NOTE]` برای تعاریف و نکات مهم
     `> [!TIP]` برای روش‌های حل سریع و قلق‌های طراحی
     `> [!WARNING]` برای خطاهای رایج محاسباتی
   - هر مسئله، مثال عددی یا طراحی پای تخته را با تیتر مجزا، پارامترهای معلوم، مراحل گام‌به‌گام و جواب نهایی کادربندی کنید.

4. **خلاصه آزمونی در پایان:**
   - در انتهای جزوه، یک کادر شامل فرمول‌های کلیدی و نکات پرتکرار امتحانی این بخش اضافه کنید.

---

### متن پیاده‌شده جلسه درس جهت پالایش:

```text
{transcript_chunk.strip()}
```

لطفاً جزوه نهایی این بخش را با بالاترین کیفیت، فرمول‌های زیبای LaTeX و ساختار کامل مارک‌داون بنویسید:
"""
    return prompt


# ==============================================================================
# 3. HELPER FUNCTIONS: PARSING, CHUNKING & CLIPBOARD
# ==============================================================================
def copy_to_clipboard(text: str) -> bool:
    """
    Copies Unicode text directly to the Windows clipboard via clip.exe.
    """
    try:
        subprocess.run(["clip"], input=text.encode("utf-16"), check=True)
        return True
    except Exception as e:
        print(f"  [!] Failed to copy to clipboard: {e}")
        return False


def extract_text_and_meta(file_path: Path) -> tuple[str, str]:
    """
    Reads study markdown or lines text, extracts course key from frontmatter if present.
    """
    content = file_path.read_text(encoding="utf-8")
    course_key = "power"  # default

    # Check for YAML frontmatter
    m_course = re.search(r'course_preset:\s*["\']?(\w+)["\']?', content)
    if m_course:
        course_key = m_course.group(1).lower()

    # Strip YAML frontmatter for chunking
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            content = parts[2]

    # Clean header markers
    content = re.sub(r"#+ متن جلسه درس:.*\n", "", content)
    return content.strip(), course_key


def split_into_chunks(text: str, target_chunk_words: int = 1200) -> list[str]:
    """
    Splits transcript text by paragraph headers (### [HH:MM:SS - HH:MM:SS]) into
    coherent topical chunks suitable for LLM context windows.
    """
    sections = re.split(r"(### \[\d{2}:\d{2}:\d{2}\s*-\s*\d{2}:\d{2}:\d{2}\])", text)
    chunks = []
    current_chunk = []
    current_words = 0

    i = 0
    while i < len(sections):
        sec = sections[i].strip()
        if not sec:
            i += 1
            continue

        sec_words = len(sec.split())
        if current_words + sec_words > target_chunk_words and current_chunk:
            chunks.append("\n\n".join(current_chunk))
            current_chunk = [sec]
            current_words = sec_words
        else:
            current_chunk.append(sec)
            current_words += sec_words
        i += 1

    if current_chunk:
        chunks.append("\n\n".join(current_chunk))

    return chunks if chunks else [text]


# ==============================================================================
# 4. OPTIONAL DIRECT API QUERY (GEMINI API)
# ==============================================================================
def query_gemini_api(api_key: str, prompt: str, model: str = "gemini-2.5-flash") -> str:
    """
    Directly refines notes using Gemini API without third-party pip packages.
    """
    import json
    import urllib.request

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192}
    }

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=120) as resp:
        res_data = json.loads(resp.read().decode("utf-8"))
        candidates = res_data.get("candidates", [])
        if candidates:
            return candidates[0]["content"]["parts"][0]["text"]
        raise RuntimeError("No text returned by Gemini API.")


# ==============================================================================
# 5. CLI & MAIN WORKFLOW
# ==============================================================================
def main():
    parser = argparse.ArgumentParser(description="AI Note Polisher & Prompt Generator for Lecture Transcripts")
    parser.add_argument("input", type=str, help="Path to <stem>_study.md or <stem>_lines.txt")
    parser.add_argument("--course", choices=["power", "machines", "fem", "general"], default=None, help="Course preset override")
    parser.add_argument("--clip", action="store_true", help="Copy the primary prompt directly to Windows clipboard")
    parser.add_argument("--api", choices=["gemini"], default=None, help="Directly query API if API key is set")
    parser.add_argument("--api-key", type=str, default=None, help="Gemini API Key override")

    args = parser.parse_args()
    input_path = Path(args.input.strip('"').strip("'"))
    if not input_path.is_file():
        print(f"[ERROR] Input file not found: {input_path}")
        sys.exit(1)

    print("=" * 70)
    print("Uni-Transcript: AI Note Polisher & Prompt Generator")
    print("=" * 70)

    raw_text, detected_course = extract_text_and_meta(input_path)
    course_key = args.course if args.course else detected_course
    stem = input_path.stem.replace("_study", "").replace("_lines", "")
    base_dir = input_path.parent

    print(f"[*] Input File   : {input_path.name}")
    print(f"[*] Course Preset: {course_key} ({COURSE_CONTEXTS[course_key]['title']})")

    # Split into manageable ~10-15 min topical chunks
    chunks = split_into_chunks(raw_text, target_chunk_words=1200)
    print(f"[*] Total Chunks : {len(chunks)} chunk(s) prepared for AI context window.\n")

    # Generate Prompts
    prompt_files = []
    full_prompt_text = ""

    if len(chunks) == 1:
        prompt_text = build_ai_prompt(course_key, chunks[0], part_info="جلسه کامل")
        out_prompt = base_dir / f"{stem}_ai_prompt.md"
        out_prompt.write_text(prompt_text, encoding="utf-8")
        prompt_files.append(out_prompt)
        full_prompt_text = prompt_text
        print(f"  [+] Saved Ready-to-Paste Prompt: {out_prompt.name}")
    else:
        for idx, chunk in enumerate(chunks, start=1):
            part_info = f"بخش {idx} از {len(chunks)}"
            prompt_text = build_ai_prompt(course_key, chunk, part_info=part_info)
            out_prompt = base_dir / f"{stem}_ai_prompt_part{idx}.md"
            out_prompt.write_text(prompt_text, encoding="utf-8")
            prompt_files.append(out_prompt)
            if idx == 1:
                full_prompt_text = prompt_text
            print(f"  [+] Saved Ready-to-Paste Prompt: {out_prompt.name} ({part_info})")

    # Copy to clipboard if requested
    if args.clip:
        if copy_to_clipboard(full_prompt_text):
            chunk_msg = "Part 1" if len(chunks) > 1 else "Complete transcript"
            print(f"\n  [✔] {chunk_msg} copied to clipboard! Just press Ctrl+V in your AI chat.")

    # Optional direct API execution
    if args.api == "gemini":
        gemini_key = args.api_key or os.environ.get("GEMINI_API_KEY")
        if not gemini_key:
            print("\n[!] No GEMINI_API_KEY found in environment or --api-key argument.")
            print("    Prompt files are ready for copy-pasting into chat!")
        else:
            print("\n[*] Sending chunks to Gemini API for automatic note generation...")
            all_polished = []
            for idx, chunk in enumerate(chunks, start=1):
                part_info = f"بخش {idx} از {len(chunks)}"
                print(f"  [*] Processing {part_info}...")
                prompt_text = build_ai_prompt(course_key, chunk, part_info=part_info)
                try:
                    refined = query_gemini_api(gemini_key, prompt_text)
                    all_polished.append(refined)
                except Exception as e:
                    print(f"  [ERROR] Gemini API call failed on part {idx}: {e}")

            if all_polished:
                obsidian_out = base_dir / f"{stem}_obsidian.md"
                obsidian_out.write_text("\n\n---\n\n".join(all_polished), encoding="utf-8")
                print(f"\n  [✔] Successfully generated Obsidian study notes: {obsidian_out.name}")

    print("\n" + "=" * 70)
    print("How to use your prompts:")
    print("1. Open ChatGPT, Claude, Gemini, or NotebookLM.")
    if args.clip:
        print("2. Press Ctrl+V (already copied to your clipboard!).")
    else:
        print(f"2. Open '{prompt_files[0].name}', copy everything, and paste it into the AI.")
    print("3. The AI will output textbook-grade Obsidian notes with LaTeX formulas.")
    print("=" * 70 + "\n")


if __name__ == "__main__":
    main()
