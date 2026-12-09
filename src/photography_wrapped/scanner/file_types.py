"""Supported media type detection and read-only magic signature verification."""

from __future__ import annotations

from pathlib import Path

from photography_wrapped.models import FileTypeInfo

RAW_EXTENSIONS = frozenset(
    {"raf", "dng", "arw", "cr2", "cr3", "nef", "nrw", "orf", "rw2", "pef", "srw"}
)

RASTER_PHOTO_EXTENSIONS = frozenset(
    {"jpg", "jpeg", "png", "tiff", "tif", "bmp", "gif", "webp", "heic", "heif", "avif"}
)

PHOTO_EXTENSIONS = RAW_EXTENSIONS | RASTER_PHOTO_EXTENSIONS

VIDEO_EXTENSIONS = frozenset(
    {"mov", "mp4", "m4v", "avi", "mkv", "mts", "m2ts", "3gp", "webm"}
)

AUDIO_EXTENSIONS = frozenset(
    {"wav", "mp3", "m4a", "aac", "aiff", "flac", "ogg"}
)

SIDECAR_EXTENSIONS = frozenset({"xmp", "json"})

SUPPORTED_EXTENSIONS = (
    PHOTO_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | SIDECAR_EXTENSIONS
)

FORMAT_ALIASES = {
    "jpeg": "jpg",
    "tif": "tiff",
}

ISOBMFF_FORMATS = frozenset({"heic", "heif", "avif", "mov", "mp4", "m4v", "m4a", "3gp", "cr3"})
ISOBMFF_ATOMS = frozenset({b"ftyp", b"wide", b"moov", b"mdat", b"free", b"skip", b"pnot"})
TIFF_BASED_FORMATS = frozenset({"tiff", "dng", "cr2", "nef", "nrw", "arw", "pef", "srw"})


def normalize_extension(file_name: str) -> str:
    """Return lowercase extension without leading dot, or empty string."""
    suffix = Path(file_name).suffix
    if not suffix:
        return ""
    return suffix[1:].lower()


def detect_file_type_by_name(file_name: str) -> FileTypeInfo:
    """Classify media_type and normalized file_format from filename extension."""
    ext = normalize_extension(file_name)
    file_format = FORMAT_ALIASES.get(ext, ext)

    if ext in PHOTO_EXTENSIONS:
        return FileTypeInfo(
            media_type="photo",
            file_format=file_format,
            extension=ext,
            is_raw=ext in RAW_EXTENSIONS,
            is_supported=True,
        )
    if ext in VIDEO_EXTENSIONS:
        return FileTypeInfo(
            media_type="video",
            file_format=file_format,
            extension=ext,
            is_raw=False,
            is_supported=True,
        )
    if ext in AUDIO_EXTENSIONS:
        return FileTypeInfo(
            media_type="audio",
            file_format=file_format,
            extension=ext,
            is_raw=False,
            is_supported=True,
        )
    if ext in SIDECAR_EXTENSIONS:
        return FileTypeInfo(
            media_type="sidecar",
            file_format=file_format,
            extension=ext,
            is_raw=False,
            is_supported=True,
        )
    return FileTypeInfo(
        media_type="unknown",
        file_format=file_format or "unknown",
        extension=ext,
        is_raw=False,
        is_supported=False,
    )


def _check_header_matches_format(header: bytes, file_format: str) -> tuple[bool, str | None]:
    if not header:
        return False, "empty_file"

    if file_format == "jpg":
        return (header.startswith(b"\xff\xd8\xff"), None if header.startswith(b"\xff\xd8\xff") else "expected_jpeg_soi")

    if file_format == "png":
        ok = header.startswith(b"\x89PNG\r\n\x1a\n")
        return ok, None if ok else "expected_png_signature"

    if file_format == "gif":
        ok = header.startswith((b"GIF87a", b"GIF89a"))
        return ok, None if ok else "expected_gif_signature"

    if file_format == "bmp":
        ok = header.startswith(b"BM")
        return ok, None if ok else "expected_bmp_signature"

    if file_format == "webp":
        ok = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
        return ok, None if ok else "expected_webp_riff_signature"

    if file_format == "raf":
        ok = header.startswith(b"FUJIFILMCCD-RAW ")
        return ok, None if ok else "expected_fujifilm_raf_signature"

    if file_format in TIFF_BASED_FORMATS:
        ok = header.startswith((b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"))
        return ok, None if ok else "expected_tiff_header"

    if file_format == "orf":
        ok = header.startswith((b"IIRO", b"IIRS", b"MMOR", b"II*\x00", b"MM\x00*"))
        return ok, None if ok else "expected_orf_header"

    if file_format == "rw2":
        ok = header.startswith((b"IIU\x00", b"II*\x00", b"MM\x00*"))
        return ok, None if ok else "expected_rw2_header"

    if file_format in ISOBMFF_FORMATS:
        ok = len(header) >= 8 and header[4:8] in ISOBMFF_ATOMS
        return ok, None if ok else "expected_isobmff_atom"

    if file_format in {"mkv", "webm"}:
        ok = header.startswith(b"\x1a\x45\xdf\xa3")
        return ok, None if ok else "expected_ebml_signature"

    if file_format == "avi":
        ok = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"AVI "
        return ok, None if ok else "expected_avi_riff_signature"

    if file_format == "wav":
        ok = len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
        return ok, None if ok else "expected_wav_riff_signature"

    if file_format == "aiff":
        ok = len(header) >= 12 and header[:4] == b"FORM" and header[8:12] in {b"AIFF", b"AIFC"}
        return ok, None if ok else "expected_aiff_signature"

    if file_format == "flac":
        ok = header.startswith(b"fLaC")
        return ok, None if ok else "expected_flac_signature"

    if file_format == "ogg":
        ok = header.startswith(b"OggS")
        return ok, None if ok else "expected_ogg_signature"

    if file_format == "mp3":
        ok = header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0)
        return ok, None if ok else "expected_mp3_signature"

    if file_format == "json":
        stripped = header.lstrip(b"\xef\xbb\xbf \t\r\n")
        ok = stripped.startswith((b"{", b"["))
        return ok, None if ok else "expected_json_object_or_array"

    if file_format == "xmp":
        stripped = header.lstrip(b"\xef\xbb\xbf \t\r\n")
        ok = stripped.startswith((b"<?xpacket", b"<?xml", b"<x:xmpmeta", b"<rdf:RDF"))
        return ok, None if ok else "expected_xmp_xml_header"

    if file_format in {"mts", "m2ts"}:
        ok = (len(header) >= 1 and header[0] == 0x47) or (len(header) >= 5 and header[4] == 0x47)
        return ok, None if ok else "expected_mpeg_ts_sync"

    return True, None


def verify_file_signature(path: Path, info: FileTypeInfo) -> FileTypeInfo:
    """Read-only check of leading magic bytes against the detected file format."""
    if not info.is_supported:
        return info
    with path.open("rb") as fh:
        header = fh.read(64)
    sig_ok, note = _check_header_matches_format(header, info.file_format)
    return FileTypeInfo(
        media_type=info.media_type,
        file_format=info.file_format,
        extension=info.extension,
        is_raw=info.is_raw,
        is_supported=info.is_supported,
        signature_ok=sig_ok,
        signature_note=note,
    )
