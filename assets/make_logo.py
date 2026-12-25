"""Dessine le logo de ZK Odoo Sync : logo.png, logo.ico et les images de l'installateur.

    python assets/make_logo.py
"""
import math
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024
TOP = (142, 95, 130)      # violet clair
BOTTOM = (90, 59, 82)     # violet Odoo foncé
ACCENT = (0, 160, 157)    # sarcelle (rappel Odoo)
WHITE = (255, 255, 255)


def gradient(w, h, c1, c2):
    img = Image.new("RGB", (w, h), c1)
    d = ImageDraw.Draw(img)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(c1, c2)))
    return img


def arrow_head(d, cx, cy, r, angle_deg, size, color, clockwise=True):
    a = math.radians(angle_deg)
    px, py = cx + r * math.cos(a), cy + r * math.sin(a)
    # tangente dans le sens de rotation
    tx, ty = (-math.sin(a), math.cos(a)) if clockwise else (math.sin(a), -math.cos(a))
    nx, ny = math.cos(a), math.sin(a)
    tip = (px + tx * size, py + ty * size)
    b1 = (px + nx * size * 0.75, py + ny * size * 0.75)
    b2 = (px - nx * size * 0.75, py - ny * size * 0.75)
    d.polygon([tip, b1, b2], fill=color)


def logo(size=S):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=220, fill=255)
    img.paste(gradient(S, S, TOP, BOTTOM), (0, 0), mask)
    d = ImageDraw.Draw(img)
    cx, cy, r, w = S // 2, S // 2, 300, 62

    # anneau de synchronisation : deux arcs fléchés
    d.arc([cx - r, cy - r, cx + r, cy + r], start=200, end=330, fill=WHITE, width=w)
    d.arc([cx - r, cy - r, cx + r, cy + r], start=20, end=150, fill=WHITE, width=w)
    arrow_head(d, cx, cy, r - w / 2 + 2, 330, 105, WHITE)
    arrow_head(d, cx, cy, r - w / 2 + 2, 150, 105, WHITE)

    # cadran : horloge de pointage
    rc = 170
    d.ellipse([cx - rc, cy - rc, cx + rc, cy + rc], fill=WHITE)
    d.line([(cx, cy), (cx, cy - 115)], fill=BOTTOM, width=40)
    d.line([(cx, cy), (cx + 85, cy + 45)], fill=ACCENT, width=40)
    d.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=BOTTOM)
    return img.resize((size, size), Image.LANCZOS)


def font(px, bold=False):
    for name in (("segoeuib.ttf" if bold else "segoeui.ttf"), "arial.ttf"):
        try:
            return ImageFont.truetype(os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", name), px)
        except OSError:
            pass
    return ImageFont.load_default()


def wizard_images():
    # Grande image latérale (164x314, doublée pour les écrans haute densité)
    w, h = 328, 628
    side = gradient(w, h, TOP, BOTTOM)
    side.paste(logo(200), ((w - 200) // 2, 150), logo(200))
    d = ImageDraw.Draw(side)
    for text, y, f in (("ZK Odoo Sync", 380, font(34, True)), ("Présences ZKBio Time", 432, font(21)),
                       ("vers Odoo", 460, font(21))):
        tw = d.textlength(text, font=f)
        d.text(((w - tw) / 2, y), text, fill=WHITE, font=f)
    side.save(os.path.join(HERE, "wizard.bmp"))
    small = Image.new("RGB", (110, 110), WHITE)
    small.paste(logo(110), (0, 0), logo(110))
    small.save(os.path.join(HERE, "wizard_small.bmp"))


if __name__ == "__main__":
    big = logo(S)
    big.save(os.path.join(HERE, "logo.png"))
    logo(256).save(os.path.join(HERE, "logo_256.png"))
    logo(64).save(os.path.join(HERE, "logo_64.png"))
    big.save(os.path.join(HERE, "logo.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64),
                                                     (128, 128), (256, 256)])
    wizard_images()
    print("Logo et images de l'installateur créés dans", HERE)
