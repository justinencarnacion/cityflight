"""Attribution overlay (Google + the tiles' data-provider strings) as a transparent PNG."""
import os
import sys

from PIL import Image, ImageDraw, ImageFont

from gcommon import OUT

w, h, dst = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
with open(os.path.join(OUT, "attribution.txt")) as f:
    names = [s.strip() for s in f.read().split(";") if s.strip() and s.strip() != "Google"]
text = "Google  ·  " + "; ".join(names)
img = Image.new("RGBA", (w, h))
d = ImageDraw.Draw(img)
size = max(round(h / 52), 9)
while True:
    font = ImageFont.load_default(size=size)
    box = d.textbbox((0, 0), text, font=font)
    if box[2] <= w - 28 or size <= 8:
        break
    size -= 1
x, y = w - box[2] - 12, h - box[3] - 9
d.rectangle((x - 6, y + box[1] - 4, w - 6, y + box[3] + 4), fill=(0, 0, 0, 105))
d.text((x, y), text, font=font, fill=(255, 255, 255, 235))
img.save(dst)
