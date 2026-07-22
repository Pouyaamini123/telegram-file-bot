import os
import zipfile
import uuid
import subprocess
from PIL import Image, ImageDraw, ImageFont

from config import TMP_DIR


def new_tmp_path(suffix: str = "") -> str:
    return os.path.join(TMP_DIR, f"{uuid.uuid4().hex}{suffix}")


def build_pdf_from_images(image_paths: list[str], output_path: str | None = None) -> str:
    """چند تصویر را به یک فایل PDF تبدیل می‌کند."""
    if not image_paths:
        raise ValueError("هیچ تصویری ارسال نشده است")

    images = []
    for p in image_paths:
        img = Image.open(p).convert("RGB")
        images.append(img)

    output_path = output_path or new_tmp_path(".pdf")
    first, rest = images[0], images[1:]
    first.save(output_path, save_all=True, append_images=rest)
    return output_path


def compress_file_to_zip(file_path: str, arcname: str | None = None, output_path: str | None = None) -> str:
    output_path = output_path or new_tmp_path(".zip")
    arcname = arcname or os.path.basename(file_path)
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(file_path, arcname=arcname)
    return output_path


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


def add_watermark_to_image(input_path: str, text: str, output_path: str | None = None) -> str:
    """متن واترمارک را روی عکس اضافه می‌کند (پایین سمت راست، نیمه‌شفاف)."""
    img = Image.open(input_path).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (255, 255, 255, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = max(16, img.width // 25)
    try:
        font = ImageFont.truetype("arial.ttf", font_size)
    except Exception:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), text, font=font)
    text_w, text_h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    margin = max(10, img.width // 50)
    position = (img.width - text_w - margin, img.height - text_h - margin)

    draw.text(position, text, font=font, fill=(255, 255, 255, 160))
    combined = Image.alpha_composite(img, overlay).convert("RGB")

    output_path = output_path or new_tmp_path(".jpg")
    combined.save(output_path, "JPEG", quality=90)
    return output_path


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


def sanitize_filename(name: str) -> str:
    name = name.strip()
    forbidden = '\\/:*?"<>|'
    for ch in forbidden:
        name = name.replace(ch, "_")
    return name[:150] if name else "file"
