"""Draw the Physio Recorder and Session Runner icons (multi-size .ico + 256 px .png)."""
import sys
from pathlib import Path
from PIL import Image, ImageDraw

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
S = 1024                       # drawing size; downsampled for each icon size
SIZES = [16, 24, 32, 48, 64, 128, 256]


def base(color_top, color_bottom):
    """Rounded square with a vertical gradient."""
    grad = Image.new("RGBA", (S, S))
    d = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        c = tuple(int(a + (b - a) * t) for a, b in zip(color_top, color_bottom)) + (255,)
        d.line([(0, y), (S, y)], fill=c)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([40, 40, S - 40, S - 40], radius=200, fill=255)
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    img.paste(grad, (0, 0), mask)
    return img


def physio():
    img = base((214, 64, 69), (150, 30, 45))
    d = ImageDraw.Draw(img)
    # ECG trace: baseline, P wave, QRS spike, T wave
    y0 = 560
    pts = [(130, y0), (300, y0), (340, y0 - 40), (380, y0), (430, y0), (470, y0 + 70),
           (530, y0 - 330), (590, y0 + 150), (630, y0), (700, y0), (760, y0 - 80),
           (820, y0), (894, y0)]
    d.line(pts, fill=(255, 255, 255, 255), width=58, joint="curve")
    for p in (pts[0], pts[-1]):
        d.ellipse([p[0] - 29, p[1] - 29, p[0] + 29, p[1] + 29], fill=(255, 255, 255, 255))
    # recording dot, top right
    d.ellipse([700, 150, 860, 310], fill=(255, 255, 255, 255))
    d.ellipse([730, 180, 830, 280], fill=(214, 40, 50, 255))
    return img


def runner():
    img = base((52, 120, 198), (24, 70, 140))
    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)
    rows = [300, 512, 724]
    for i, y in enumerate(rows):
        # tick box
        d.rounded_rectangle([170, y - 75, 320, y + 75], radius=30, outline=white, width=34)
        if i < 2:   # first two steps done
            d.line([(200, y), (240, y + 45), (300, y - 50)], fill=white, width=40, joint="curve")
        # step line
        d.rounded_rectangle([380, y - 32, 860 if i < 2 else 700, y + 32], radius=32, fill=white)
    # "next" arrow on the open step
    d.polygon([(750, 724 - 70), (860, 724), (750, 724 + 70)], fill=white)
    return img


for name, draw in (("physio_recorder", physio), ("session_runner", runner)):
    big = draw()
    frames = [big.resize((s, s), Image.LANCZOS) for s in SIZES]
    frames[-1].save(OUT / f"{name}.ico", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
    frames[-1].save(OUT / f"{name}.png")
    print("wrote", OUT / f"{name}.ico")
