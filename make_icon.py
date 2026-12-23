"""Draws the Pivot icon (emerald rounded square, dark "P") as a multi-size .ico."""
from PIL import Image, ImageDraw, ImageFont

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=112, fill=(62, 207, 142, 255))
font = None
for name in ("segoeuib.ttf", "arialbd.ttf"):
    try:
        font = ImageFont.truetype(name, 330)
        break
    except OSError:
        pass
font = font or ImageFont.load_default()
box = d.textbbox((0, 0), "P", font=font)
w, h = box[2] - box[0], box[3] - box[1]
d.text(((S - w) / 2 - box[0], (S - h) / 2 - box[1]), "P", font=font, fill=(6, 42, 26, 255))
img.save("pivot.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.save("pivot.png")
print("wrote pivot.ico")
