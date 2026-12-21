"""Rebuild reference.html from reference.src.html by inlining the fonts.

Usage (from the repo root; DM Sans is already a frontend dependency, DM Mono is added by this design):

    python3 docs/design/home-launch/build.py \
        frontend/node_modules/@fontsource/dm-sans/files \
        frontend/node_modules/@fontsource/dm-mono/files

reference.html is a design reference only. It is generated, git-ignored and not shipped.
"""
import base64
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def face(name, path, weight):
    data = base64.b64encode(open(path, "rb").read()).decode()
    return (
        '@font-face{font-family:"%s";font-style:normal;font-display:block;font-weight:%d;'
        'src:url(data:font/woff2;base64,%s) format("woff2")}'
    ) % (name, weight, data)


def fonts(sans_dir, mono_dir):
    out = [face("DM Sans", "%s/dm-sans-latin-%d-normal.woff2" % (sans_dir, w), w) for w in (400, 500, 600, 700)]
    out += [face("DM Mono", "%s/dm-mono-latin-%d-normal.woff2" % (mono_dir, w), w) for w in (400, 500)]
    return "\n".join(out)


def main():
    css = fonts(sys.argv[1], sys.argv[2])
    src = io.open(os.path.join(HERE, "reference.src.html"), encoding="utf-8").read()
    out = os.path.join(HERE, "reference.html")
    io.open(out, "w", encoding="utf-8").write(src.replace("/*FONTS*/", css))
    print("wrote", out)


if __name__ == "__main__":
    main()
