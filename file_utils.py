import os
import math
import zipfile
import uuid
import subprocess
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter, ImageEnhance, features

from config import TMP_DIR


def new_tmp_path(suffix: str = "") -> str:
    return os.path.join(TMP_DIR, f"{uuid.uuid4().hex}{suffix}")


def _to_rgb_image(img: Image.Image) -> Image.Image:
    """تصویر را با حفظ جهت EXIF و پس‌زمینه سفید برای تصاویر شفاف به RGB تبدیل می‌کند."""
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB")


def build_pdf_from_images(image_paths: list[str], output_path: str | None = None) -> str:
    """چند تصویر را به یک فایل PDF تبدیل می‌کند."""
    if not image_paths:
        raise ValueError("هیچ تصویری ارسال نشده است")

    images: list[Image.Image] = []
    try:
        for p in image_paths:
            with Image.open(p) as raw:
                images.append(_to_rgb_image(raw))

        output_path = output_path or new_tmp_path(".pdf")
        first, rest = images[0], images[1:]
        first.save(output_path, "PDF", save_all=True, append_images=rest)
        return output_path
    finally:
        for im in images:
            try:
                im.close()
            except Exception:
                pass


def compress_file_to_zip(file_path: str, arcname: str | None = None, output_path: str | None = None) -> str:
    output_path = output_path or new_tmp_path(".zip")
    arcname = arcname or os.path.basename(file_path)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(file_path, arcname=arcname)
    return output_path


def compress_files_to_zip(
    files: list[tuple[str, str]],
    output_path: str | None = None,
) -> str:
    """یک یا چند فایل را در یک آرشیو ZIP فشرده می‌کند (با مدیریت نام‌های تکراری)."""
    if not files:
        raise ValueError("هیچ فایلی برای فشرده‌سازی ارسال نشده است.")
    output_path = output_path or new_tmp_path(".zip")
    used_names: dict[str, int] = {}
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path, raw_name in files:
            name = sanitize_filename(raw_name or os.path.basename(file_path))
            base, ext = os.path.splitext(name)
            key = name.lower()
            if key in used_names:
                used_names[key] += 1
                name = f"{base}_{used_names[key]}{ext}"
            else:
                used_names[key] = 1
            zf.write(file_path, arcname=name)
    return output_path


def extract_zip_archive(
    zip_path: str,
    max_files: int = 20,
    max_total_bytes: int = 50 * 1024 * 1024,
) -> list[tuple[str, str]]:
    """فایل‌های داخل یک آرشیو ZIP را به‌صورت امن (مقاوم در برابر Zip-Slip و Zip-Bomb) استخراج می‌کند.

    خروجی: لیستی از تاپل‌های (مسیر_فایل_موقت، نام_اصلی_فایل).
    """
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("فایل ارسالی یک آرشیو ZIP معتبر نیست.")

    extracted: list[tuple[str, str]] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            entries = [
                info for info in zf.infolist()
                if not info.is_dir()
                and not info.filename.startswith("__MACOSX/")
                and os.path.basename(info.filename)
            ]
            if not entries:
                raise ValueError("فایل ZIP خالی است.")
            if len(entries) > max_files:
                raise ValueError(f"تعداد فایل‌های داخل ZIP زیاد است (حداکثر {max_files} فایل پشتیبانی می‌شود).")

            declared_total = sum(info.file_size for info in entries)
            if declared_total > max_total_bytes:
                max_mb = max_total_bytes / (1024 * 1024)
                raise ValueError(f"حجم استخراج‌شده بیشتر از حد مجاز ({max_mb:.0f} مگابایت) است.")

            actual_total = 0
            for info in entries:
                clean_name = sanitize_filename(os.path.basename(info.filename))
                _, ext = os.path.splitext(clean_name)
                out_path = new_tmp_path(ext or ".bin")
                with zf.open(info, "r") as src, open(out_path, "wb") as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        actual_total += len(chunk)
                        if actual_total > max_total_bytes:
                            raise ValueError("حجم واقعی فایل‌های استخراج‌شده بیشتر از حد مجاز است.")
                        dst.write(chunk)
                extracted.append((out_path, clean_name))
        return extracted
    except Exception:
        for p, _ in extracted:
            cleanup(p)
        raise


def rename_file(file_path: str, new_name: str) -> str:
    """فایل را کپی به مسیر جدید با نام جدید می‌کند (پسوند اصلی حفظ می‌شود اگر کاربر پسوند نداده باشد)."""
    _, orig_ext = os.path.splitext(file_path)
    new_base, new_ext = os.path.splitext(new_name)
    if not new_ext:
        new_name = new_name + orig_ext

    new_path = os.path.join(TMP_DIR, f"{uuid.uuid4().hex}_{new_name}")
    os.replace(file_path, new_path) if False else None
    with open(file_path, "rb") as src, open(new_path, "wb") as dst:
        dst.write(src.read())
    return new_path


def cleanup(*paths: str):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except OSError:
            pass


SUPPORTED_IMAGE_FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}


def convert_image_format(input_path: str, target_ext: str, output_path: str | None = None) -> str:
    """تبدیل فرمت عکس بین jpg / png / webp."""
    target_ext = target_ext.lower().lstrip(".")
    if target_ext not in SUPPORTED_IMAGE_FORMATS:
        raise ValueError("فرمت پشتیبانی نمی‌شود. فرمت‌های مجاز: jpg, png, webp")

    pil_format = SUPPORTED_IMAGE_FORMATS[target_ext]
    output_path = output_path or new_tmp_path(f".{target_ext}")

    img = Image.open(input_path)
    if pil_format == "JPEG" and img.mode in ("RGBA", "P"):
        img = img.convert("RGB")
    img.save(output_path, pil_format)
    return output_path


def resize_compress_image(input_path: str, quality: int = 70, max_dimension: int | None = None,
                           output_path: str | None = None) -> str:
    """کیفیت/حجم عکس را کاهش می‌دهد. quality بین 1 تا 95."""
    quality = max(1, min(95, quality))
    img = Image.open(input_path)
    if img.mode in ("RGBA", "P"):
        img = img.convert("RGB")

    if max_dimension:
        img.thumbnail((max_dimension, max_dimension))

    output_path = output_path or new_tmp_path(".jpg")
    img.save(output_path, "JPEG", quality=quality, optimize=True)
    return output_path


# نگاشت شکل‌های حروف فارسی و عربی برای نمایش صحیح زمانی که libraqm در Pillow فعال نیست
# ترتیب تاپل: (تنها، چسبان از راست/آخر، چسبان از چپ/اول، چسبان دوطرف/وسط)
_ARABIC_FORMS: dict[str, tuple[str, str | None, str | None, str | None]] = {
    "\u0621": ("\uFE80", None, None, None),         # ء
    "\u0622": ("\uFE81", "\uFE82", None, None),     # آ
    "\u0623": ("\uFE83", "\uFE84", None, None),     # أ
    "\u0624": ("\uFE85", "\uFE86", None, None),     # ؤ
    "\u0625": ("\uFE87", "\uFE88", None, None),     # إ
    "\u0626": ("\uFE89", "\uFE8A", "\uFE8B", "\uFE8C"),  # ئ
    "\u0627": ("\uFE8D", "\uFE8E", None, None),     # ا
    "\u0628": ("\uFE8F", "\uFE90", "\uFE91", "\uFE92"),  # ب
    "\u0629": ("\uFE93", "\uFE94", None, None),     # ة
    "\u062A": ("\uFE95", "\uFE96", "\uFE97", "\uFE98"),  # ت
    "\u062B": ("\uFE99", "\uFE9A", "\uFE9B", "\uFE9C"),  # ث
    "\u062C": ("\uFE9D", "\uFE9E", "\uFE9F", "\uFEA0"),  # ج
    "\u062D": ("\uFEA1", "\uFEA2", "\uFEA3", "\uFEA4"),  # ح
    "\u062E": ("\uFEA5", "\uFEA6", "\uFEA7", "\uFEA8"),  # خ
    "\u062F": ("\uFEA9", "\uFEAA", None, None),     # د
    "\u0630": ("\uFEAB", "\uFEAC", None, None),     # ذ
    "\u0631": ("\uFEAD", "\uFEAE", None, None),     # ر
    "\u0632": ("\uFEAF", "\uFEB0", None, None),     # ز
    "\u0633": ("\uFEB1", "\uFEB2", "\uFEB3", "\uFEB4"),  # س
    "\u0634": ("\uFEB5", "\uFEB6", "\uFEB7", "\uFEB8"),  # ش
    "\u0635": ("\uFEB9", "\uFEBA", "\uFEBB", "\uFEBC"),  # ص
    "\u0636": ("\uFEBD", "\uFEBE", "\uFEBF", "\uFEC0"),  # ض
    "\u0637": ("\uFEC1", "\uFEC2", "\uFEC3", "\uFEC4"),  # ط
    "\u0638": ("\uFEC5", "\uFEC6", "\uFEC7", "\uFEC8"),  # ظ
    "\u0639": ("\uFEC9", "\uFECA", "\uFECB", "\uFECC"),  # ع
    "\u063A": ("\uFECD", "\uFECE", "\uFECF", "\uFED0"),  # غ
    "\u0641": ("\uFED1", "\uFED2", "\uFED3", "\uFED4"),  # ف
    "\u0642": ("\uFED5", "\uFED6", "\uFED7", "\uFED8"),  # ق
    "\u0643": ("\uFED9", "\uFEDA", "\uFEDB", "\uFEDC"),  # ك
    "\u0644": ("\uFEDD", "\uFEDE", "\uFEDF", "\uFEE0"),  # ل
    "\u0645": ("\uFEE1", "\uFEE2", "\uFEE3", "\uFEE4"),  # م
    "\u0646": ("\uFEE5", "\uFEE6", "\uFEE7", "\uFEE8"),  # ن
    "\u0647": ("\uFEE9", "\uFEEA", "\uFEEB", "\uFEEC"),  # ه
    "\u0648": ("\uFEED", "\uFEEE", None, None),     # و
    "\u0649": ("\uFEEF", "\uFEF0", None, None),     # ى
    "\u064A": ("\uFEF1", "\uFEF2", "\uFEF3", "\uFEF4"),  # ي
    "\u067E": ("\uFB56", "\uFB57", "\uFB58", "\uFB59"),  # پ
    "\u0686": ("\uFB7A", "\uFB7B", "\uFB7C", "\uFB7D"),  # چ
    "\u0698": ("\uFB8A", "\uFB8B", None, None),     # ژ
    "\u06A9": ("\uFB8E", "\uFB8F", "\uFB90", "\uFB91"),  # ک
    "\u06AF": ("\uFB92", "\uFB93", "\uFB94", "\uFB95"),  # گ
    "\u06CC": ("\uFBFC", "\uFBFD", "\uFBFE", "\uFBFF"),  # ی
}

_LAM_ALEF_LIGATURES: dict[str, tuple[str, str]] = {
    "\u0622": ("\uFEF5", "\uFEF6"),  # لآ
    "\u0623": ("\uFEF7", "\uFEF8"),  # لأ
    "\u0625": ("\uFEF9", "\uFEFA"),  # لإ
    "\u0627": ("\uFEFB", "\uFEFC"),  # لا
}

_TRANSPARENT_MARKS = set(chr(c) for c in range(0x064B, 0x0660)) | {"\u0670"}


def _is_rtl_char(ch: str) -> bool:
    code = ord(ch)
    return (
        (0x0600 <= code <= 0x06FF)
        or (0x0750 <= code <= 0x077F)
        or (0x08A0 <= code <= 0x08FF)
        or (0xFB50 <= code <= 0xFDFF)
        or (0xFE70 <= code <= 0xFEFF)
    )


def _shape_persian_arabic(text: str) -> str:
    """حروف فارسی/عربی را به فرم‌های چسبان تبدیل و جهت RTL را برای Pillow بدون libraqm اصلاح می‌کند."""
    if not any(_is_rtl_char(ch) for ch in text):
        return text

    if features.check("raqm"):
        return text

    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        pass

    # مرحله ۱: چسباندن حروف (contextual shaping) + لیگاتورهای لا
    chars = list(text)
    shaped: list[str] = []
    n = len(chars)

    def _prev_connects_left(idx: int) -> bool:
        j = idx - 1
        while j >= 0 and chars[j] in _TRANSPARENT_MARKS:
            j -= 1
        if j < 0:
            return False
        prev_ch = chars[j]
        if prev_ch == "\u0640":
            return True
        forms = _ARABIC_FORMS.get(prev_ch)
        return bool(forms and forms[2] is not None)

    def _next_connects_right(idx: int) -> bool:
        j = idx + 1
        while j < n and chars[j] in _TRANSPARENT_MARKS:
            j += 1
        if j >= n:
            return False
        next_ch = chars[j]
        if next_ch == "\u0640":
            return True
        forms = _ARABIC_FORMS.get(next_ch)
        return bool(forms and forms[1] is not None)

    i = 0
    while i < n:
        ch = chars[i]
        if ch == "\u200C":  # نیم‌فاصله: فقط اتصال را قطع می‌کند
            i += 1
            continue

        # بررسی لیگاتور ل + ا/آ/أ/إ
        if ch == "\u0644":
            j = i + 1
            while j < n and chars[j] in _TRANSPARENT_MARKS:
                j += 1
            if j < n and chars[j] in _LAM_ALEF_LIGATURES:
                lig_iso, lig_fin = _LAM_ALEF_LIGATURES[chars[j]]
                shaped.append(lig_fin if _prev_connects_left(i) else lig_iso)
                i = j + 1
                continue

        forms = _ARABIC_FORMS.get(ch)
        if not forms:
            shaped.append(ch)
            i += 1
            continue

        iso, fin, ini, med = forms
        conn_prev = _prev_connects_left(i) and fin is not None
        conn_next = _next_connects_right(i) and ini is not None

        if conn_prev and conn_next and med is not None:
            shaped.append(med)
        elif conn_prev and fin is not None:
            shaped.append(fin)
        elif conn_next and ini is not None:
            shaped.append(ini)
        else:
            shaped.append(iso)
        i += 1

    # مرحله ۲: مرتب‌سازی بصری RTL (حفظ جهت LTR برای بخش‌های انگلیسی/عددی)
    s = "".join(shaped)
    segments: list[tuple[bool, str]] = []
    buf: list[str] = []
    cur_ltr: bool | None = None

    for ch in s:
        is_ltr = ch.isascii() and (ch.isalnum() or ch in "@._-+:/#")
        if cur_ltr is None:
            cur_ltr = is_ltr
            buf.append(ch)
        elif is_ltr == cur_ltr:
            buf.append(ch)
        else:
            segments.append((cur_ltr, "".join(buf)))
            buf = [ch]
            cur_ltr = is_ltr
    if buf:
        segments.append((bool(cur_ltr), "".join(buf)))

    visual_parts: list[str] = []
    for is_ltr, seg in reversed(segments):
        if is_ltr:
            visual_parts.append(seg)
        else:
            # برعکس‌کردن پرانتزها در متن راست‌به‌چپ
            swapped = seg.translate(str.maketrans("()[]{}<>", ")(][}{><"))
            visual_parts.append(swapped[::-1])

    return "".join(visual_parts)


def _load_watermark_font(font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """مناسب‌ترین فونت موجود با پشتیبانی از فارسی و انگلیسی را بارگذاری می‌کند."""
    base_dir = os.path.dirname(os.path.abspath(__file__))
    fonts_dir = os.path.join(base_dir, "fonts")
    candidates: list[str] = []

    if os.path.isdir(fonts_dir):
        for fname in sorted(os.listdir(fonts_dir)):
            if fname.lower().endswith((".ttf", ".otf")):
                candidates.append(os.path.join(fonts_dir, fname))

    candidates.extend([
        "tahoma.ttf",
        "arial.ttf",
        "segoeui.ttf",
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "DejaVuSans.ttf",
    ])

    for path in candidates:
        try:
            return ImageFont.truetype(path, font_size)
        except Exception:
            continue

    try:
        return ImageFont.load_default(size=font_size)
    except TypeError:
        return ImageFont.load_default()


def _fit_font_to_width(
    draw: ImageDraw.ImageDraw,
    text: str,
    start_size: int,
    max_width: int,
    min_size: int = 14,
) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, int, tuple[int, int, int, int]]:
    size = max(min_size, start_size)
    font = _load_watermark_font(size)
    bbox = draw.textbbox((0, 0), text, font=font)
    while (bbox[2] - bbox[0]) > max_width and size > min_size:
        size = max(min_size, int(size * 0.85))
        font = _load_watermark_font(size)
        bbox = draw.textbbox((0, 0), text, font=font)
    return font, size, bbox


def _alpha_composite_clipped(dst: Image.Image, src: Image.Image, x: int, y: int):
    """ترکیب امن دو تصویر RGBA حتی اگر مختصات منفی یا خارج از کادر باشد."""
    if x >= dst.width or y >= dst.height or x + src.width <= 0 or y + src.height <= 0:
        return
    src_x = max(0, -x)
    src_y = max(0, -y)
    dst_x = max(0, x)
    dst_y = max(0, y)
    dst.alpha_composite(src, dest=(dst_x, dst_y), source=(src_x, src_y))


def add_watermark_to_image(
    input_path: str,
    text: str,
    output_path: str | None = None,
    style: str = "bottom_right",
) -> str:
    """متن واترمارک را با خوانایی بالا روی پس‌زمینه‌های روشن و تیره به عکس اضافه می‌کند.

    style:
      - "bottom_right": گوشه پایین راست داخل کادر نیمه‌شفاف تیره با متن سفید
      - "center": واترمارک بزرگ مورب در مرکز عکس با حاشیه تیره و متن نیمه‌شفاف
      - "tiled": واترمارک سراسری تکراری روی کل عکس
    """
    text = text.strip()
    if not text:
        raise ValueError("متن واترمارک نمی‌تواند خالی باشد.")

    rendered_text = _shape_persian_arabic(text)

    with Image.open(input_path) as raw:
        rgb_base = _to_rgb_image(raw)
    img = rgb_base.convert("RGBA")
    w, h = img.size
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))

    if style == "center":
        diag_canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(diag_canvas)
        start_size = max(28, int(min(w, h) * 0.09))
        font, size, bbox = _fit_font_to_width(d, rendered_text, start_size, int(w * 0.85))
        stroke_w = max(2, size // 16)
        bbox = d.textbbox((0, 0), rendered_text, font=font, stroke_width=stroke_w)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]

        # رسم متن روی لایه جداگانه و چرخش ۳۰ درجه
        pad = stroke_w * 4 + 20
        txt_layer = Image.new("RGBA", (text_w + pad * 2, text_h + pad * 2), (0, 0, 0, 0))
        td = ImageDraw.Draw(txt_layer)
        tx = pad - bbox[0]
        ty = pad - bbox[1]
        td.text(
            (tx, ty),
            rendered_text,
            font=font,
            fill=(255, 255, 255, 195),
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 165),
        )
        rotated = txt_layer.rotate(30, expand=True, resample=Image.BICUBIC)
        rx = (w - rotated.width) // 2
        ry = (h - rotated.height) // 2
        _alpha_composite_clipped(overlay, rotated, rx, ry)

    elif style == "tiled":
        tmp_draw = ImageDraw.Draw(overlay)
        start_size = max(20, int(min(w, h) * 0.045))
        font, size, _ = _fit_font_to_width(tmp_draw, rendered_text, start_size, int(w * 0.45))
        stroke_w = max(1, size // 18)
        bbox = tmp_draw.textbbox((0, 0), rendered_text, font=font, stroke_width=stroke_w)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]

        pad = stroke_w * 2 + 8
        stamp = Image.new("RGBA", (text_w + pad * 2, text_h + pad * 2), (0, 0, 0, 0))
        sd = ImageDraw.Draw(stamp)
        sd.text(
            (pad - bbox[0], pad - bbox[1]),
            rendered_text,
            font=font,
            fill=(255, 255, 255, 165),
            stroke_width=stroke_w,
            stroke_fill=(0, 0, 0, 130),
        )
        rotated = stamp.rotate(30, expand=True, resample=Image.BICUBIC)
        step_x = max(rotated.width + int(w * 0.08), 80)
        step_y = max(rotated.height + int(h * 0.08), 80)

        for row, y in enumerate(range(-rotated.height // 2, h + rotated.height, step_y)):
            offset_x = (step_x // 2) if (row % 2 == 1) else 0
            for x in range(-rotated.width // 2 - offset_x, w + rotated.width, step_x):
                _alpha_composite_clipped(overlay, rotated, x, y)

    else:
        # پیش‌فرض: گوشه پایین راست با کادر نیمه‌شفاف تیره برای خوانایی کامل روی عکس‌های روشن و تیره
        draw = ImageDraw.Draw(overlay)
        margin = max(14, int(min(w, h) * 0.025))
        start_size = max(22, int(min(w, h) * 0.042))
        max_text_w = max(60, w - margin * 2 - 36)
        font, size, bbox = _fit_font_to_width(draw, rendered_text, start_size, max_text_w)
        text_w = bbox[2] - bbox[0]
        text_h = bbox[3] - bbox[1]

        pad_x = max(12, size // 2)
        pad_y = max(8, size // 3)
        box_w = text_w + pad_x * 2
        box_h = text_h + pad_y * 2

        box_x2 = w - margin
        box_y2 = h - margin
        box_x1 = max(margin, box_x2 - box_w)
        box_y1 = max(margin, box_y2 - box_h)

        radius = max(6, min(box_h // 3, 18))
        draw.rounded_rectangle(
            [box_x1, box_y1, box_x2, box_y2],
            radius=radius,
            fill=(0, 0, 0, 165),
            outline=(255, 255, 255, 110),
            width=max(1, size // 24),
        )

        text_x = box_x1 + ((box_x2 - box_x1) - text_w) // 2 - bbox[0]
        text_y = box_y1 + ((box_y2 - box_y1) - text_h) // 2 - bbox[1]
        draw.text(
            (text_x, text_y),
            rendered_text,
            font=font,
            fill=(255, 255, 255, 245),
        )

    combined = Image.alpha_composite(img, overlay).convert("RGB")
    output_path = output_path or new_tmp_path(".jpg")
    combined.save(output_path, "JPEG", quality=92)
    img.close()
    overlay.close()
    combined.close()
    return output_path


def image_to_telegram_sticker(input_path: str, output_path: str | None = None) -> str:
    """عکس را با ابعاد استاندارد استیکر تلگرام (ضلع بزرگ 512px) به WEBP تبدیل می‌کند."""
    output_path = output_path or new_tmp_path(".webp")
    with Image.open(input_path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGBA")
        scale = 512 / max(img.width, img.height)
        new_w = max(1, min(512, round(img.width * scale)))
        new_h = max(1, min(512, round(img.height * scale)))
        resized = img.resize((new_w, new_h), Image.LANCZOS)
        resized.save(output_path, "WEBP", quality=90, method=6)
        if os.path.getsize(output_path) > 500 * 1024:
            resized.save(output_path, "WEBP", quality=75, method=6)
        resized.close()
        img.close()
    return output_path


def edit_image_effect(input_path: str, effect: str, output_path: str | None = None) -> str:
    """اعمال فیلتر یا چرخش سریع روی عکس."""
    output_path = output_path or new_tmp_path(".jpg")
    with Image.open(input_path) as raw:
        img = _to_rgb_image(raw)

    try:
        if effect == "rot_r":
            out = img.rotate(-90, expand=True)
        elif effect == "rot_l":
            out = img.rotate(90, expand=True)
        elif effect == "rot_180":
            out = img.rotate(180, expand=True)
        elif effect == "gray":
            out = ImageOps.grayscale(img).convert("RGB")
        elif effect == "blur":
            radius = max(3, min(img.width, img.height) // 75)
            out = img.filter(ImageFilter.GaussianBlur(radius=radius))
        elif effect == "enhance":
            out = ImageOps.autocontrast(img, cutoff=1)
            out = ImageEnhance.Color(out).enhance(1.22)
            out = ImageEnhance.Sharpness(out).enhance(1.35)
        else:
            raise ValueError("فیلتر انتخاب‌شده نامعتبر است.")

        out.save(output_path, "JPEG", quality=92, optimize=True)
        out.close()
        return output_path
    finally:
        img.close()


def resize_image_dimensions(
    input_path: str,
    mode: str,
    custom_size: tuple[int, int] | None = None,
    output_path: str | None = None,
) -> tuple[str, tuple[int, int]]:
    """تغییر سایز یا کادربندی عکس به ابعاد آماده یا دلخواه.

    خروجی: (مسیر_فایل_خروجی، (عرض، ارتفاع))
    """
    output_path = output_path or new_tmp_path(".jpg")
    with Image.open(input_path) as raw:
        img = _to_rgb_image(raw)

    try:
        if mode == "1080x1080_crop":
            out = ImageOps.fit(img, (1080, 1080), method=Image.LANCZOS)
        elif mode == "1080x1920_crop":
            out = ImageOps.fit(img, (1080, 1920), method=Image.LANCZOS)
        elif mode == "1280x720_crop":
            out = ImageOps.fit(img, (1280, 720), method=Image.LANCZOS)
        elif mode == "scale50":
            new_w = max(16, img.width // 2)
            new_h = max(16, img.height // 2)
            out = img.resize((new_w, new_h), Image.LANCZOS)
        elif mode == "custom" and custom_size:
            cw = max(16, min(4096, int(custom_size[0])))
            ch = max(16, min(4096, int(custom_size[1])))
            out = img.resize((cw, ch), Image.LANCZOS)
        else:
            raise ValueError("ابعاد انتخاب‌شده نامعتبر است.")

        final_size = out.size
        out.save(output_path, "JPEG", quality=92, optimize=True)
        out.close()
        return output_path, final_size
    finally:
        img.close()


def build_collage(
    image_paths: list[str],
    layout: str = "grid",
    output_path: str | None = None,
) -> str:
    """چند عکس (۲ تا ۹ عکس) را به صورت کلاژ افقی، عمودی یا شبکه‌ای کنار هم می‌چسباند."""
    if len(image_paths) < 2:
        raise ValueError("برای ساخت کلاژ حداقل ۲ عکس لازم است.")

    paths = image_paths[:9]
    output_path = output_path or new_tmp_path(".jpg")
    gap = 14
    bg_color = (255, 255, 255)

    imgs: list[Image.Image] = []
    try:
        for p in paths:
            with Image.open(p) as raw:
                imgs.append(_to_rgb_image(raw))

        if layout == "horizontal":
            target_h = min(max(im.height for im in imgs), 1080)
            resized = []
            for im in imgs:
                new_w = max(1, round(im.width * (target_h / im.height)))
                resized.append(im.resize((new_w, target_h), Image.LANCZOS))
            total_w = sum(im.width for im in resized) + gap * (len(resized) + 1)
            total_h = target_h + gap * 2
            canvas = Image.new("RGB", (total_w, total_h), bg_color)
            x = gap
            for im in resized:
                canvas.paste(im, (x, gap))
                x += im.width + gap
                im.close()

        elif layout == "vertical":
            target_w = min(max(im.width for im in imgs), 1080)
            resized = []
            for im in imgs:
                new_h = max(1, round(im.height * (target_w / im.width)))
                resized.append(im.resize((target_w, new_h), Image.LANCZOS))
            total_w = target_w + gap * 2
            total_h = sum(im.height for im in resized) + gap * (len(resized) + 1)
            canvas = Image.new("RGB", (total_w, total_h), bg_color)
            y = gap
            for im in resized:
                canvas.paste(im, (gap, y))
                y += im.height + gap
                im.close()

        else:
            n = len(imgs)
            cols = 2 if n <= 4 else 3
            rows = math.ceil(n / cols)
            cell = 600
            total_w = cols * cell + gap * (cols + 1)
            total_h = rows * cell + gap * (rows + 1)
            canvas = Image.new("RGB", (total_w, total_h), bg_color)

            for idx, im in enumerate(imgs):
                r = idx // cols
                c = idx % cols
                # اگر ردیف آخر کامل نبود، عکس‌های ردیف آخر را وسط‌چین کن
                items_in_row = n - r * cols if r == rows - 1 else cols
                row_w = items_in_row * cell + gap * (items_in_row - 1)
                start_x = (total_w - row_w) // 2
                x = start_x + c * (cell + gap)
                y = gap + r * (cell + gap)
                tile = ImageOps.fit(im, (cell, cell), method=Image.LANCZOS)
                canvas.paste(tile, (x, y))
                tile.close()

        canvas.save(output_path, "JPEG", quality=92, optimize=True)
        canvas.close()
        return output_path
    finally:
        for im in imgs:
            try:
                im.close()
            except Exception:
                pass


def _ffmpeg_path() -> str:
    """مسیر باینری ffmpeg را برمی‌گرداند. اگر imageio-ffmpeg نصب باشد از نسخه همراه آن
    استفاده می‌شود (بدون نیاز به نصب دستی)، در غیر این صورت به ffmpeg سیستم متکی می‌شود."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def _run_ffmpeg(args: list[str]):
    result = subprocess.run(
        [_ffmpeg_path(), "-y", *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        raise RuntimeError("پردازش ویدیو با خطا مواجه شد.\n" +
                            result.stderr.decode(errors="ignore")[-500:])


def extract_audio_from_video(input_path: str, output_path: str | None = None) -> str:
    """استخراج صدا (mp3) از فایل ویدیویی با استفاده از ffmpeg."""
    output_path = output_path or new_tmp_path(".mp3")
    _run_ffmpeg(["-i", input_path, "-vn", "-acodec", "libmp3lame", "-q:a", "2", output_path])
    return output_path


def convert_to_voice_note(input_path: str, output_path: str | None = None) -> str:
    """تبدیل فایل صوتی یا ویدیویی به ویس استاندارد تلگرام (OGG/Opus با نمایش موج صدا)."""
    output_path = output_path or new_tmp_path(".ogg")
    _run_ffmpeg([
        "-i", input_path,
        "-vn",
        "-c:a", "libopus",
        "-b:a", "64k",
        "-vbr", "on",
        "-compression_level", "10",
        "-ac", "1",
        "-ar", "48000",
        output_path,
    ])
    return output_path


def compress_video(input_path: str, crf: int = 28, output_path: str | None = None) -> str:
    """کاهش حجم ویدیو با استفاده از ffmpeg (crf بالاتر = حجم کمتر و کیفیت کمتر)."""
    output_path = output_path or new_tmp_path(".mp4")
    _run_ffmpeg([
        "-i", input_path,
        "-vcodec", "libx264", "-crf", str(crf),
        "-preset", "veryfast",
        "-acodec", "aac", "-b:a", "128k",
        output_path,
    ])
    return output_path


def mute_video(input_path: str, output_path: str | None = None) -> str:
    """حذف کامل صدای ویدیو (سریع و بدون افت کیفیت)."""
    output_path = output_path or new_tmp_path(".mp4")
    try:
        _run_ffmpeg([
            "-i", input_path,
            "-c:v", "copy", "-an",
            "-movflags", "+faststart",
            output_path,
        ])
    except RuntimeError:
        _run_ffmpeg([
            "-i", input_path,
            "-vcodec", "libx264", "-crf", "23", "-preset", "veryfast",
            "-an", "-movflags", "+faststart",
            output_path,
        ])
    return output_path


def video_to_video_note(input_path: str, output_path: str | None = None, size: int = 384) -> str:
    """تبدیل ویدیو به پیام ویدیویی گرد تلگرام (مربعی 384x384، حداکثر ۶۰ ثانیه)."""
    output_path = output_path or new_tmp_path(".mp4")
    vf = f"crop='min(iw,ih)':'min(iw,ih)',scale={size}:{size}:flags=lanczos"
    _run_ffmpeg([
        "-i", input_path,
        "-t", "60",
        "-vf", vf,
        "-vcodec", "libx264", "-crf", "26", "-preset", "veryfast",
        "-pix_fmt", "yuv420p",
        "-acodec", "aac", "-b:a", "96k",
        "-movflags", "+faststart",
        output_path,
    ])
    return output_path


def video_to_gif(input_path: str, output_path: str | None = None, max_seconds: int = 12) -> str:
    """تبدیل ویدیو (حداکثر ۱۲ ثانیه اول) به GIF با پالت رنگ بهینه."""
    output_path = output_path or new_tmp_path(".gif")
    vf = (
        "fps=10,scale='min(480,iw)':-1:flags=lanczos,"
        "split[s0][s1];[s0]palettegen=stats_mode=diff[p];[s1][p]paletteuse=dither=bayer"
    )
    _run_ffmpeg([
        "-i", input_path,
        "-t", str(max_seconds),
        "-vf", vf,
        "-an",
        output_path,
    ])
    return output_path


def sanitize_filename(name: str) -> str:
    name = name.strip()
    forbidden = '\\/:*?"<>|'
    for ch in forbidden:
        name = name.replace(ch, "_")
    return name[:150] if name else "file"
