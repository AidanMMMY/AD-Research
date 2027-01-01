"""Render one page of a verified edition in a short-lived, unprivileged process."""

import sys


def main():
    import fitz

    with fitz.open(sys.argv[1]) as pdf:
        page = pdf[int(sys.argv[2]) - 1]
        scale = 2200 / max(page.rect.width, page.rect.height)
        pixmap = page.get_pixmap(
            matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False
        )
        sys.stdout.buffer.write(pixmap.tobytes("jpeg", jpg_quality=88))


if __name__ == "__main__":
    main()
