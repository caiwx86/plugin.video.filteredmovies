#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate the self-contained artwork used by the add-on's own windows.

No third-party skin is required: every texture referenced by
resources/skins/Default/1080i/*.xml is produced here (dark Arctic-Fuse-like
look: flat dark background, translucent white 9-patch panels, rounded poster
masks, monochrome line icons).

Run:  python3 dev/gen_skin_assets.py
"""
import os
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "resources", "skins", "Default", "media", "fm")
ICONS = os.path.join(OUT, "icons")

WHITE = (255, 255, 255, 255)


def ensure_dirs():
    os.makedirs(ICONS, exist_ok=True)


def rounded_alpha(size, radius):
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255
    )
    return mask


def white_texture(size, mask=None):
    img = Image.new("RGBA", size, WHITE)
    if mask is not None:
        img.putalpha(mask)
    return img


def background():
    import numpy as np
    w, h = 1920, 1080
    # Vertical ramp: near-black at the top, slightly lighter towards the bottom.
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    top = np.array([9, 9, 10], dtype=np.float32)
    bottom = np.array([20, 21, 24], dtype=np.float32)
    img = top[None, None, :] + (bottom - top)[None, None, :] * ys[:, :, None]
    img = np.repeat(img, w, axis=1)
    # Soft radial highlight near the top centre (Arctic Fuse "dark glass" feel).
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cx, cy = w * 0.5, h * 0.28
    r = np.sqrt(((xx - cx) / (w * 0.62)) ** 2 + ((yy - cy) / (h * 0.70)) ** 2)
    glow = np.clip(1.0 - r, 0.0, 1.0) ** 2 * 0.55
    img += glow[:, :, None] * np.array([26, 27, 31], dtype=np.float32)[None, None, :]
    # Vignette to keep the corners deep.
    vig = np.clip(r - 0.55, 0.0, 1.0) ** 2 * 0.9
    img *= (1.0 - vig)[:, :, None]
    out = Image.fromarray(np.clip(img, 0, 255).astype('uint8'), 'RGB')
    out.save(os.path.join(OUT, "bg.png"))

def panels():
    # 9-patch panel: white, tinted by colordiffuse in the XML (border="20").
    white_texture((96, 96), rounded_alpha((96, 96), 18)).save(
        os.path.join(OUT, "box.png")
    )
    # Rounded poster / landscape masks (used through <texture diffuse="...">).
    white_texture((480, 720), rounded_alpha((480, 720), 24)).save(
        os.path.join(OUT, "poster_mask.png")
    )
    white_texture((480, 270), rounded_alpha((480, 270), 18)).save(
        os.path.join(OUT, "landscape_mask.png")
    )


def _glyph_film(d, box, color):
    x0, y0, x1, y1 = box
    d.rounded_rectangle((x0, y0, x1, y1), radius=8, fill=color)
    hole = int((y1 - y0) * 0.16)
    step = (x1 - x0 - 24) // 3
    for i in range(3):
        x = x0 + 12 + i * step
        d.rectangle((x, y0 + 8, x + step - 10, y0 + 8 + hole), fill=(0, 0, 0, 0))
        d.rectangle((x, y1 - 8 - hole, x + step - 10, y1 - 8), fill=(0, 0, 0, 0))


def fallbacks():
    size = (430, 612)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=24, fill=(20, 20, 21, 255))
    _glyph_film(d, (120, 210, 310, 402), (44, 45, 47, 255))
    img.save(os.path.join(OUT, "fallback_poster.png"))

    # 类型缺省海报：电影 / 剧集
    def _type_poster(name, drawer):
        poster = Image.new("RGBA", (430, 612), (0, 0, 0, 0))
        d = ImageDraw.Draw(poster)
        d.rounded_rectangle((0, 0, 429, 611), radius=24, fill=(20, 20, 21, 255))
        drawer(d)
        poster.save(os.path.join(OUT, name))

    def _movie_glyph(d):
        _glyph_film(d, (120, 230, 310, 382), (52, 53, 56, 255))

    def _tv_glyph(d):
        d.rounded_rectangle((120, 220, 310, 360), radius=12, outline=(52, 53, 56, 255), width=10)
        d.rectangle((150, 250, 280, 330), fill=(52, 53, 56, 255))
        d.line((215, 360, 215, 392), fill=(52, 53, 56, 255), width=10)
        d.line((170, 392, 260, 392), fill=(52, 53, 56, 255), width=10)

    _type_poster("fallback_movie.png", _movie_glyph)
    _type_poster("fallback_tvshow.png", _tv_glyph)

    size = (480, 270)
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=18, fill=(20, 20, 21, 255))
    d.rounded_rectangle((160, 75, 320, 195), radius=10, outline=(44, 45, 47, 255), width=6)
    d.polygon([(222, 108), (222, 162), (272, 135)], fill=(44, 45, 47, 255))
    img.save(os.path.join(OUT, "fallback_landscape.png"))


# ---------------------------------------------------------------- line icons
S = 128


def _mask():
    return Image.new("L", (S, S), 0)


def _save(mask, name):
    img = Image.new("RGBA", (S, S), (255, 255, 255, 0))
    img.putalpha(mask)
    img.save(os.path.join(ICONS, name))


def icon_search():
    m = _mask(); d = ImageDraw.Draw(m)
    d.ellipse((30, 26, 82, 78), outline=255, width=9)
    d.line((78, 74, 100, 98), fill=255, width=11)
    _save(m, "search.png")


def icon_filter():
    m = _mask(); d = ImageDraw.Draw(m)
    d.polygon([(24, 30), (104, 30), (74, 64), (74, 96), (54, 108), (54, 64)], fill=255)
    _save(m, "filter.png")


def icon_settings():
    m = _mask(); d = ImageDraw.Draw(m)
    for y in (40, 64, 88):
        d.line((20, y, 108, y), fill=255, width=8)
    for x, y in ((46, 40), (84, 64), (58, 88)):
        d.ellipse((x - 12, y - 12, x + 12, y + 12), fill=255)
        d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=0)
    _save(m, "settings.png")


def icon_robot():
    m = _mask(); d = ImageDraw.Draw(m)
    d.line((64, 44, 64, 24), fill=255, width=7)
    d.ellipse((56, 10, 72, 26), fill=255)
    d.rounded_rectangle((24, 42, 104, 100), radius=14, fill=255)
    d.ellipse((42, 60, 58, 76), fill=0)
    d.ellipse((70, 60, 86, 76), fill=0)
    d.line((46, 88, 82, 88), fill=0, width=6)
    _save(m, "robot.png")


def icon_video():
    m = _mask(); d = ImageDraw.Draw(m)
    d.rounded_rectangle((20, 30, 108, 98), radius=12, fill=255)
    d.polygon([(52, 46), (52, 82), (84, 64)], fill=0)
    _save(m, "video.png")


def _film_icon(name):
    m = _mask(); d = ImageDraw.Draw(m)
    d.rounded_rectangle((20, 34, 108, 94), radius=8, fill=255)
    for i in range(4):
        x = 28 + i * 20
        d.rectangle((x, 40, x + 12, 48), fill=0)
        d.rectangle((x, 80, x + 12, 88), fill=0)
    _save(m, name)


def icon_tv():
    m = _mask(); d = ImageDraw.Draw(m)
    d.rounded_rectangle((22, 30, 106, 86), radius=8, outline=255, width=8)
    d.line((64, 86, 64, 100), fill=255, width=8)
    d.line((44, 102, 84, 102), fill=255, width=8)
    _save(m, "tv.png")


def icon_sets():
    m = _mask(); d = ImageDraw.Draw(m)
    d.rounded_rectangle((20, 52, 84, 110), radius=8, outline=255, width=7)
    d.rounded_rectangle((34, 38, 98, 96), radius=8, outline=255, width=7)
    d.rounded_rectangle((48, 24, 112, 82), radius=8, outline=255, width=7)
    _save(m, "sets.png")


def icon_music():
    m = _mask(); d = ImageDraw.Draw(m)
    d.ellipse((30, 74, 58, 102), fill=255)
    d.ellipse((74, 66, 102, 94), fill=255)
    d.line((54, 88, 54, 40), fill=255, width=8)
    d.line((98, 80, 98, 32), fill=255, width=8)
    d.line((54, 40, 98, 32), fill=255, width=9)
    _save(m, "music.png")


def icon_photofilm():
    _film_icon("photo-film.png")


def icon_film():
    _film_icon("film.png")


def icon_arrow_right():
    m = _mask(); d = ImageDraw.Draw(m)
    d.line((44, 26, 82, 64), fill=255, width=13)
    d.line((82, 64, 44, 102), fill=255, width=13)
    d.ellipse((76, 58, 88, 70), fill=255)
    _save(m, "arrow-right.png")


def icon_addons():
    m = _mask(); d = ImageDraw.Draw(m)
    d.rounded_rectangle((24, 24, 104, 104), radius=18, outline=255, width=8)
    d.line((64, 44, 64, 84), fill=255, width=9)
    d.line((44, 64, 84, 64), fill=255, width=9)
    _save(m, "addons.png")


def main():
    ensure_dirs()
    background()
    panels()
    fallbacks()
    icon_search(); icon_filter(); icon_settings(); icon_robot(); icon_video()
    icon_film(); icon_photofilm(); icon_tv(); icon_sets(); icon_music()
    icon_arrow_right(); icon_addons()
    print("generated assets in", os.path.normpath(OUT))


if __name__ == "__main__":
    main()
