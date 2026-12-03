"""Gera os ícones do app (torii branco sobre fundo vermelho) em src-tauri/icons/.

Uso, a partir da raiz do projeto:
    pip install pillow
    python tools/make_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "src-tauri" / "icons"
OUT.mkdir(parents=True, exist_ok=True)

SIZE = 1024
RED = (173, 52, 40, 255)
CREAM = (246, 242, 231, 255)

img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([0, 0, SIZE, SIZE], radius=180, fill=RED)

cx = SIZE / 2
# postes
d.rounded_rectangle([cx - 260, 330, cx - 260 + 70, 330 + 560], radius=18, fill=CREAM)
d.rounded_rectangle([cx + 190, 330, cx + 190 + 70, 330 + 560], radius=18, fill=CREAM)
# viga superior (kasagi) e segunda viga (shimaki)
d.rounded_rectangle([cx - 330, 230, cx + 330, 230 + 80], radius=30, fill=CREAM)
d.rounded_rectangle([cx - 300, 330, cx + 300, 330 + 55], radius=22, fill=CREAM)
# viga intermediária (nuki)
d.rounded_rectangle([cx - 230, 480, cx + 230, 480 + 55], radius=20, fill=CREAM)

img.save(OUT / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(OUT / "icon.png")
img.resize((32, 32), Image.LANCZOS).save(OUT / "32x32.png")
img.resize((128, 128), Image.LANCZOS).save(OUT / "128x128.png")
img.resize((256, 256), Image.LANCZOS).save(OUT / "128x128@2x.png")

print("Ícones gerados em", OUT)
