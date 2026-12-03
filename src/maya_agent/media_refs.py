from __future__ import annotations

IMAGE_REFERENCE_MARKERS = ("media:", "data:image", "![", "[image attached")


def has_image_reference(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in IMAGE_REFERENCE_MARKERS)
