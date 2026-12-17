"""Share image of paywithprompt.tech (1200x630), drawn with the fonts and colours of the site.

Usage: python3 bin/make-og.py src/pwp/static/og.png
"""
import sys
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pathlib import Path

FONTS = str(Path(__file__).resolve().parent.parent / "src" / "pwp" / "static" / "fonts") + "/"
S = 2  # supersampling
W, H = 1200 * S, 630 * S
BG = (8, 7, 13)
INK = (246, 244, 251)
INK2 = (189, 183, 204)
G1, G2, G3 = (124, 92, 255), (240, 72, 155), (255, 154, 61)


def font(name, size, weight):
    f = ImageFont.truetype(FONTS + name, int(size * S))
    f.set_variation_by_axes([weight])
    return f


def gradient(width, height):
    """Left to right: g1, g2 at 55 %, g3 (the --grad of the site)."""
    row = Image.new("RGB", (width, 1))
    px = row.load()
    for x in range(width):
        t = x / max(1, width - 1)
        if t < 0.55:
            u = t / 0.55
            a, b = G1, G2
        else:
            u = (t - 0.55) / 0.45
            a, b = G2, G3
        px[x, 0] = tuple(round(a[i] + (b[i] - a[i]) * u) for i in range(3))
    return row.resize((width, height))


def glow(base, centre, radius, colour, alpha):
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = centre
    d.ellipse((x - radius, y - radius, x + radius, y + radius), fill=colour + (alpha,))
    layer = layer.filter(ImageFilter.GaussianBlur(radius * 0.55))
    base.alpha_composite(layer)


def gradient_text(base, xy, text, f):
    box = f.getbbox(text)
    w, h = box[2] + 8 * S, box[3] + 8 * S
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).text((0, 0), text, font=f, fill=255)
    base.paste(gradient(w, h), xy, mask)
    return box[2]


def node(d, base, centre, title, sub, f_title, f_sub, w=250, h=96):
    x, y = centre
    w, h = w * S, h * S
    box = (x - w // 2, y - h // 2, x + w // 2, y + h // 2)
    d.rounded_rectangle(box, radius=18 * S, fill=(22, 20, 32), outline=(70, 64, 92), width=2 * S)
    tw = f_title.getlength(title)
    d.text((x - tw / 2, y - 31 * S), title, font=f_title, fill=INK)
    sw = f_sub.getlength(sub)
    d.text((x - sw / 2, y + 6 * S), sub, font=f_sub, fill=INK2)


def main(out):
    img = Image.new("RGBA", (W, H), BG + (255,))
    glow(img, (int(W * 0.80), int(H * 0.20)), int(W * 0.26), G1, 105)
    glow(img, (int(W * 0.93), int(H * 0.72)), int(W * 0.20), G2, 80)
    glow(img, (int(W * 0.70), int(H * 0.98)), int(W * 0.16), G3, 55)
    d = ImageDraw.Draw(img)

    # brand
    bx, by = 72 * S, 66 * S
    dot = gradient(22 * S, 22 * S)
    m = Image.new("L", dot.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, dot.size[0] - 1, dot.size[1] - 1), fill=255)
    img.paste(dot, (bx, by + 4 * S), m)
    d.text((bx + 36 * S, by - 2 * S), "Pay With Prompt", font=font("geist-var.woff2", 25, 600), fill=INK)

    # headline
    f_h = font("geist-var.woff2", 66, 700)
    hx, hy, step = 72 * S, 176 * S, 80 * S
    d.text((hx, hy), "Your client’s agent", font=f_h, fill=INK)
    d.text((hx, hy + step), "has no card.", font=f_h, fill=INK)
    gradient_text(img, (hx, hy + 2 * step), "It pays by working.", f_h)

    # triangle: client on top, merchant and token user below, Pay With Prompt in the middle
    f_t = font("geist-var.woff2", 21, 600)
    f_s = font("geist-var.woff2", 15, 400)
    cx, cy = 938 * S, 308 * S
    top, left, right = (cx, 146 * S), (810 * S, 452 * S), (1066 * S, 452 * S)
    line = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ld = ImageDraw.Draw(line)
    for p in (top, left, right):
        ld.line((cx, cy, p[0], p[1]), fill=(183, 156, 255, 150), width=2 * S)
    img.alpha_composite(line)
    d = ImageDraw.Draw(img)
    node(d, img, top, "Client", "sends its agent", f_t, f_s)
    node(d, img, left, "Merchant", "sells a micro-service", f_t, f_s, w=226)
    node(d, img, right, "Token user", "deposits prompts", f_t, f_s, w=226)
    r = 58 * S
    ring = gradient(2 * r, 2 * r)
    m = Image.new("L", ring.size, 0)
    ImageDraw.Draw(m).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
    img.paste(ring, (cx - r, cy - r), m)
    d = ImageDraw.Draw(img)
    d.ellipse((cx - r + 3 * S, cy - r + 3 * S, cx + r - 3 * S, cy + r - 3 * S), fill=(14, 12, 22))
    f_c = font("geist-var.woff2", 15, 600)
    for i, word in enumerate(("Pay With", "Prompt")):
        d.text((cx - f_c.getlength(word) / 2, cy - 21 * S + i * 21 * S), word, font=f_c, fill=INK)

    # bottom bar
    bar = (72 * S, 532 * S, 1128 * S, 592 * S)
    d.rounded_rectangle(bar, radius=14 * S, fill=(18, 16, 27), outline=(58, 53, 78), width=2 * S)
    f_m = font("geist-mono-var.woff2", 19, 400)
    f_u = font("geist-mono-var.woff2", 20, 600)
    d.text((98 * S, 550 * S), "news · data · weather · timestamp · image · …", font=f_m, fill=INK2)
    url = "paywithprompt.tech"
    d.text((1102 * S - f_u.getlength(url), 549 * S), url, font=f_u, fill=INK)

    img.convert("RGB").resize((1200, 630), Image.LANCZOS).save(out, "PNG", optimize=True)


if __name__ == "__main__":
    main(sys.argv[1])
