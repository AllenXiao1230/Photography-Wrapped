"""Conservative classification rules separating media type, asset role, and edit status."""

from __future__ import annotations

from photography_wrapped.models import (
    ClassificationResult,
    FileTypeInfo,
    PhotoMetadataRecord,
    VideoMetadataRecord,
)

EDITING_SOFTWARE_MARKERS = (
    "lightroom",
    "photoshop",
    "capture one",
    "darktable",
    "rawtherapee",
    "luminar",
    "affinity photo",
    "pixelmator",
    "photomator",
    "snapseed",
    "vsco",
    "dxo",
    "gimp",
    "canva",
    "illustrator",
    "premiere",
    "davinci resolve",
    "final cut",
    "skylum",
    "on1 photo",
)


def _detect_editing_software(software: str | None) -> str | None:
    if not software:
        return None
    lower = software.lower()
    for marker in EDITING_SOFTWARE_MARKERS:
        if marker in lower:
            return software.strip()
    return None


def classify_asset(
    file_type: FileTypeInfo,
    *,
    source_type: str,
    source_id: str = "",
    photo_metadata: PhotoMetadataRecord | None = None,
    video_metadata: VideoMetadataRecord | None = None,
) -> ClassificationResult:
    """Apply conservative classification without guessing uncertain origins or edits.

    Key invariants (Master Plan §6.2 & §19 Task 3):
    - Camera RAW formats are high-confidence camera_original candidates.
    - JPEG files are NEVER directly classified as confirmed camera_original or
      confirmed edited_export; they remain `jpeg_unclassified` (with `edit_status`
      set to `possibly_edited` only if explicit editing software metadata exists,
      otherwise `unknown`).
    - Sidecar files are marked `sidecar` and excluded from photo/video totals.
    - Unclear raster formats (TIFF, PNG, WEBP, etc.) remain `unknown`.
    """
    if file_type.media_type == "sidecar":
        return ClassificationResult(
            asset_role="sidecar",
            edit_status="unknown",
            classification_method="rule",
            classification_confidence=1.0,
            classification_reason="sidecar_extension",
        )

    if file_type.media_type == "photo":
        if file_type.is_raw:
            confidence = 0.85 if file_type.file_format == "dng" else 0.95
            return ClassificationResult(
                asset_role="camera_original",
                edit_status="original",
                classification_method="rule",
                classification_confidence=confidence,
                classification_reason=f"raw_camera_format:{file_type.file_format}",
            )

        software = photo_metadata.software if photo_metadata else None
        editing_sw = _detect_editing_software(software)
        camera_make = (photo_metadata.camera_make or "").lower() if photo_metadata else ""

        if file_type.file_format == "jpg":
            if editing_sw:
                return ClassificationResult(
                    asset_role="jpeg_unclassified",
                    edit_status="possibly_edited",
                    classification_method="metadata",
                    classification_confidence=0.6,
                    classification_reason=f"jpeg_editing_software_candidate:{editing_sw}",
                )
            return ClassificationResult(
                asset_role="jpeg_unclassified",
                edit_status="unknown",
                classification_method="rule",
                classification_confidence=None,
                classification_reason="jpeg_ambiguous_conservative_policy",
            )

        if file_type.file_format in {"heic", "heif"}:
            if editing_sw:
                return ClassificationResult(
                    asset_role="unknown",
                    edit_status="possibly_edited",
                    classification_method="metadata",
                    classification_confidence=0.6,
                    classification_reason=f"heic_editing_software_candidate:{editing_sw}",
                )
            if "apple" in camera_make:
                return ClassificationResult(
                    asset_role="phone_original",
                    edit_status="original",
                    classification_method="metadata",
                    classification_confidence=0.8,
                    classification_reason="apple_heic_camera_metadata",
                )
            if source_type == "staging" and "iphone" in source_id.lower():
                return ClassificationResult(
                    asset_role="phone_original",
                    edit_status="original",
                    classification_method="rule",
                    classification_confidence=0.7,
                    classification_reason="iphone_staging_heic",
                )
            return ClassificationResult(
                asset_role="unknown",
                edit_status="unknown",
                classification_method="rule",
                classification_confidence=None,
                classification_reason="heic_unverified_origin",
            )

        # PNG, TIFF, WEBP, AVIF, GIF, BMP
        if editing_sw:
            return ClassificationResult(
                asset_role="unknown",
                edit_status="possibly_edited",
                classification_method="metadata",
                classification_confidence=0.6,
                classification_reason=f"raster_editing_software_candidate:{editing_sw}",
            )
        return ClassificationResult(
            asset_role="unknown",
            edit_status="unknown",
            classification_method="rule",
            classification_confidence=None,
            classification_reason=f"raster_unclassified:{file_type.file_format}",
        )

    if file_type.media_type == "video":
        video_sw = video_metadata.software if video_metadata else None
        editing_video_sw = _detect_editing_software(video_sw)
        video_make = (video_metadata.camera_make or "").lower() if video_metadata else ""

        if editing_video_sw:
            return ClassificationResult(
                asset_role="unknown",
                edit_status="possibly_edited",
                classification_method="metadata",
                classification_confidence=0.6,
                classification_reason=f"video_editing_software_candidate:{editing_video_sw}",
            )
        if source_type == "camera_card":
            return ClassificationResult(
                asset_role="camera_original",
                edit_status="original",
                classification_method="rule",
                classification_confidence=0.85,
                classification_reason="camera_card_video",
            )
        if "apple" in video_make:
            return ClassificationResult(
                asset_role="phone_original",
                edit_status="original",
                classification_method="metadata",
                classification_confidence=0.8,
                classification_reason="apple_quicktime_video_metadata",
            )
        if source_type == "staging" and "iphone" in source_id.lower():
            return ClassificationResult(
                asset_role="phone_original",
                edit_status="original",
                classification_method="rule",
                classification_confidence=0.7,
                classification_reason="iphone_staging_video",
            )
        return ClassificationResult(
            asset_role="unknown",
            edit_status="unknown",
            classification_method="rule",
            classification_confidence=None,
            classification_reason="video_unclassified",
        )

    return ClassificationResult(
        asset_role="unknown",
        edit_status="unknown",
        classification_method="rule",
        classification_confidence=None,
        classification_reason=f"unclassified:{file_type.media_type}",
    )
