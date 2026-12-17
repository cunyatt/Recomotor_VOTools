"""Genera assets/votools.ico (Windows) y assets/votools.icns (macOS): cuadrado verde Recomotor con la «r» blanca del
logo del diseño. Solo hace falta volver a lanzarlo si cambia el logo.

    python scripts/generar_icono.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

VERDE = (33, 87, 51, 255)   # #215733, lateral del diseño
BLANCO = (255, 255, 255, 255)
TAMANOS = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
DESTINO = Path(__file__).resolve().parent.parent / "assets" / "votools.ico"
DESTINO_MAC = DESTINO.with_suffix(".icns")


def _fuente(tam: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for nombre in ("segoeuiz.ttf", "segoeuii.ttf", "arialbi.ttf",  # negrita cursiva
                   "/System/Library/Fonts/Supplemental/Arial Bold Italic.ttf"):  # macOS
        try:
            return ImageFont.truetype(nombre, tam)
        except OSError:
            continue
    return ImageFont.load_default()


def dibujar(lado: int = 256) -> Image.Image:
    img = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, lado - 1, lado - 1), radius=lado // 5, fill=VERDE)
    margen = lado // 7
    d.rounded_rectangle((margen, margen, lado - 1 - margen, lado - 1 - margen),
                        radius=lado // 8, outline=BLANCO, width=max(2, lado // 28))
    fuente = _fuente(int(lado * 0.52))
    caja = d.textbbox((0, 0), "r", font=fuente)
    x = (lado - (caja[2] - caja[0])) / 2 - caja[0]
    y = (lado - (caja[3] - caja[1])) / 2 - caja[1]
    d.text((x, y), "r", font=fuente, fill=BLANCO)
    return img


def main() -> None:
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    dibujar().save(DESTINO, sizes=TAMANOS)
    dibujar(1024).save(DESTINO_MAC)
    print(f"Iconos guardados en {DESTINO} y {DESTINO_MAC}")


if __name__ == "__main__":
    main()
