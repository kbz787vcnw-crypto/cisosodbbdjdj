"""Картинка для /start: готовый арт Continental + аватарка, имя и баланс пользователя."""
import io
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ASSETS = Path(__file__).parent / "assets"
FONT_REG = str(ASSETS / "fonts" / "LiberationSans-Regular.ttf")
FONT_BOLD = str(ASSETS / "fonts" / "LiberationSans-Bold.ttf")
ART = Image.open(ASSETS / "banner.jpg").convert("RGB")  # 1148x1040, без карточек
W, H = ART.size
STRIP, S = 240, 3  # высота нижней полосы и масштаб для сглаживания

BG = (30, 30, 28)
MUTED = (150, 150, 144)
WHITE = (240, 240, 236)
GOLD = (240, 198, 74)
EMOJI = re.compile("[\U0001F000-\U0001FFFF\u2600-\u27BF\u2B00-\u2BFF\uFE00-\uFE0F\u200d]")


def _num(x):
    s = f"{float(x):.2f}".rstrip("0").rstrip(".")
    return s or "0"


def _fit(d, text, size, maxw, path=FONT_REG, min_size=24):
    """Подбирает размер шрифта под ширину; если не влезает, обрезает с многоточием."""
    while size > min_size and d.textlength(text, font=ImageFont.truetype(path, size)) > maxw:
        size -= 2
    f = ImageFont.truetype(path, size)
    if d.textlength(text, font=f) > maxw:
        while text and d.textlength(text + "…", font=f) > maxw:
            text = text[:-1]
        text += "…"
    return text, f


def _initials(name: str) -> str:
    parts = [p for p in name.split() if p]
    if not parts:
        return "?"
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return parts[0][:2].upper()


def _make_avatar(avatar_bytes: bytes | None, fallback_name: str, size_px: int) -> Image.Image:
    """Готовит квадратную аватарку со скруглением в пикселях итогового холста."""
    scale = 3
    big = size_px * scale
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big, big), radius=20 * scale, fill=255)

    av = None
    if avatar_bytes:
        try:
            raw = Image.open(io.BytesIO(avatar_bytes)).convert("RGB")
            rw, rh = raw.size
            side = min(rw, rh)
            left = (rw - side) // 2
            top = (rh - side) // 2
            av = raw.crop((left, top, left + side, top + side)).resize((big, big), Image.LANCZOS)
        except Exception:
            av = None

    if av is None:
        av = Image.new("RGB", (big, big), (50, 52, 46))
        ad = ImageDraw.Draw(av)
        ini = _initials(fallback_name)
        f = ImageFont.truetype(FONT_BOLD, int(big * 0.36))
        bbox = ad.textbbox((0, 0), ini, font=f)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        ad.text(((big - tw) / 2 - bbox[0], (big - th) / 2 - bbox[1]), ini, font=f, fill=GOLD)

    out = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    out.paste(av, (0, 0))
    out.putalpha(mask)
    return out.resize((size_px, size_px), Image.LANCZOS)


def make_banner(
    name: str,
    handle: str,
    balance: float,
    deposit: float,
    avatar_bytes: bytes | None = None,
) -> bytes:
    clean_name = EMOJI.sub("", name or "").strip() or "Пользователь"
    handle = EMOJI.sub("", handle or "").strip()
    strip = Image.new("RGB", (W * S, STRIP * S), BG)
    d = ImageDraw.Draw(strip)

    def card(x0, x1, fill, line):
        d.rounded_rectangle((x0 * S, 8 * S, x1 * S, 208 * S), radius=28 * S, fill=fill, outline=line, width=2 * S)

    def text(x, y, t, font, fill):
        d.text((x * S, y * S), t, font=font, fill=fill)

    # Левая карточка: аватарка внутри рамки карточки + имя и ник
    card(32, 697, (39, 40, 36), (72, 73, 68))
    av_x, av_y, av_w = 52, 34, 148
    text_x = av_x + av_w + 22
    maxw = (697 - text_x - 24) * S

    text(text_x, 22, "Профиль", ImageFont.truetype(FONT_REG, 25 * S), MUTED)
    t, f = _fit(d, clean_name, 42 * S, maxw)
    text(text_x, 60, t, f, WHITE)
    t, f = _fit(d, handle, 27 * S, maxw, min_size=20 * S)
    text(text_x, 136, t, f, MUTED)

    # Правая карточка: баланс и депозит
    card(713, 1116, (42, 40, 32), (76, 76, 64))
    lab = ImageFont.truetype(FONT_REG, 25 * S)
    text(739, 16, "Баланс · USDT", lab, MUTED)
    t, f = _fit(d, _num(balance), 38 * S, (1116 - 739 - 24) * S, min_size=22 * S)
    text(739, 50, t, f, GOLD)
    text(739, 112, "Депозит · USDT", lab, MUTED)
    t, f = _fit(d, _num(deposit), 36 * S, (1116 - 739 - 24) * S, min_size=22 * S)
    text(739, 146, t, f, WHITE)

    canvas = Image.new("RGB", (W, H + STRIP), BG)
    canvas.paste(ART, (0, 0))

    strip_img = strip.resize((W, STRIP), Image.LANCZOS).convert("RGBA")
    av_img = _make_avatar(avatar_bytes, clean_name, av_w)
    strip_img.alpha_composite(av_img, (av_x, av_y))
    ImageDraw.Draw(strip_img).rounded_rectangle(
        (av_x, av_y, av_x + av_w, av_y + av_w), radius=7, outline=(95, 96, 88), width=2
    )

    canvas.paste(strip_img.convert("RGB"), (0, H))
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=90)
    return buf.getvalue()
