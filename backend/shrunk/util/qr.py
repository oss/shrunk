"""Generate the public download's existing PNG format."""

from io import BytesIO
import segno


def qr_png(url: str) -> bytes:
    output = BytesIO()
    segno.make(url).save(output, kind="png", scale=10)
    return output.getvalue()
