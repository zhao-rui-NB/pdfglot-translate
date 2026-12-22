"""Make the pictures of the README from a bilingual translation of the invented pages.

    python examples/make_samples.py 7 output/samples.pdf
    pdfglot translate output/samples.pdf -o output/translated.pdf
    python examples/make_pictures.py output/translated.pdf docs/images

The pages are shown exactly as they were translated. Only the empty lower part is cut off.
"""

import argparse
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageChops

PAGES = {"text": 2, "paper": 3, "registers": 4, "code": 5}
SCALE, EDGE = 2, 20
FOOTER = 60  # points at the bottom of the page


def picture(page: pdfium.PdfPage) -> Image.Image:
    whole = page.render(scale=SCALE).to_pil().convert("RGB")
    whole = whole.crop((0, 0, whole.width, whole.height - FOOTER * SCALE))
    _, top, _, bottom = ImageChops.difference(
        whole, Image.new("RGB", whole.size, "white")
    ).getbbox()
    shown = whole.crop((0, max(top - EDGE, 0), whole.width, bottom + EDGE))
    middle = shown.width // 2
    shown.paste("#b9bfc9", (middle - 1, 0, middle + 1, shown.height))
    return shown


def main() -> None:
    parser = argparse.ArgumentParser(description="Make the pictures of the README.")
    parser.add_argument("translated", type=Path)
    parser.add_argument("folder", type=Path)
    options = parser.parse_args()
    with pdfium.PdfDocument(options.translated) as pdf:
        for name, number in PAGES.items():
            picture(pdf[number - 1]).quantize(64).save(
                options.folder / f"sample-{name}.png", optimize=True
            )


if __name__ == "__main__":
    main()
