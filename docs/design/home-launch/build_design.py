"""Rebuild design.html (the single-file design document) from design.src.html.

    python3 docs/design/home-launch/build_design.py <dm-sans files dir> <dm-mono files dir> <dir of .webp screenshots>

The screenshots are shots/*.png converted to WebP (ffmpeg -c:v libwebp -quality 84).
design.html is generated and git-ignored.
"""
import base64
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build import HERE, fonts  # noqa: E402


def main():
    sans, mono, img_dir = sys.argv[1:4]
    s = io.open(os.path.join(HERE, "design.src.html"), encoding="utf-8").read()
    s = s.replace("/*FONTS*/", fonts(sans, mono).replace("font-display:block", "font-display:swap"))

    def img(m):
        data = open(os.path.join(img_dir, m.group(1) + ".webp"), "rb").read()
        return "data:image/webp;base64," + base64.b64encode(data).decode()

    s = re.sub(r"\{\{img:([a-z0-9-]+)\}\}", img, s)
    io.open(os.path.join(HERE, "design.html"), "w", encoding="utf-8").write(s)
    print("wrote design.html")


if __name__ == "__main__":
    main()
