#!/usr/bin/env python3
"""Extract GPS coordinates from image watermarks via OCR and inject them into JPEG EXIF."""

from __future__ import annotations

import argparse
import csv
import math
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
import piexif
from PIL import Image, ImageEnhance, ImageOps
from rapidocr_onnxruntime import RapidOCR

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
JPEG_EXTENSIONS = {".jpg", ".jpeg"}


@dataclass(frozen=True)
class Coordinates:
    latitude: float
    longitude: float
    raw_text: str


# Pattern 1: Timemark / degree-with-direction format, e.g. "7.063562°S, 109.639043°E"
# Tolerates common OCR artifacts for the degree symbol (° -> o, 0, *, space) and comma/dot confusion.
DEGREE_DIR_RE = re.compile(
    r"(?P<lat>\d{1,2}[.,]\d{3,8})\s*[°ºo0\*]?\s*(?P<lat_dir>[NSns])\s*[,;\s]+\s*"
    r"(?P<lon>\d{1,3}[.,]\d{3,8})\s*[°ºo0\*]?\s*(?P<lon_dir>[EWew])"
)

# Pattern 2: DMS format, e.g. 7°3'48.8"S 109°38'20.5"E
DMS_RE = re.compile(
    r"(?P<lat_d>\d{1,2})\s*[°º]\s*(?P<lat_m>\d{1,2})\s*['’′]\s*(?P<lat_s>\d{1,2}(?:[.,]\d+)?)\s*[\"”″]?\s*(?P<lat_dir>[NSns])"
    r"[,;\s]+"
    r"(?P<lon_d>\d{1,3})\s*[°º]\s*(?P<lon_m>\d{1,2})\s*['’′]\s*(?P<lon_s>\d{1,2}(?:[.,]\d+)?)\s*[\"”″]?\s*(?P<lon_dir>[EWew])"
)

# Pattern 3: Signed decimal format, e.g. "-7.063562, 109.639043"
SIGNED_DD_RE = re.compile(
    r"(?P<lat>-?\d{1,2}\.\d{4,8})\s*[,;\s]+\s*(?P<lon>-?\d{1,3}\.\d{4,8})"
)


def _to_float(num_str: str) -> float:
    return float(num_str.replace(",", "."))


def _is_valid_lat_lon(lat: float, lon: float) -> bool:
    return -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0


def parse_coordinates_from_text(text: str) -> Coordinates | None:
    """Parse latitude and longitude from OCR-extracted text."""
    for match in DEGREE_DIR_RE.finditer(text):
        lat = _to_float(match.group("lat"))
        lon = _to_float(match.group("lon"))
        if match.group("lat_dir").upper() == "S":
            lat = -lat
        if match.group("lon_dir").upper() == "W":
            lon = -lon
        if _is_valid_lat_lon(lat, lon):
            return Coordinates(lat, lon, match.group(0))

    for match in DMS_RE.finditer(text):
        lat = (
            int(match.group("lat_d"))
            + int(match.group("lat_m")) / 60.0
            + _to_float(match.group("lat_s")) / 3600.0
        )
        lon = (
            int(match.group("lon_d"))
            + int(match.group("lon_m")) / 60.0
            + _to_float(match.group("lon_s")) / 3600.0
        )
        if match.group("lat_dir").upper() == "S":
            lat = -lat
        if match.group("lon_dir").upper() == "W":
            lon = -lon
        if _is_valid_lat_lon(lat, lon):
            return Coordinates(lat, lon, match.group(0))

    for match in SIGNED_DD_RE.finditer(text):
        lat = float(match.group("lat"))
        lon = float(match.group("lon"))
        if _is_valid_lat_lon(lat, lon):
            return Coordinates(lat, lon, match.group(0))

    return None


def _decimal_to_dms_rational(
    value: float,
) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]]:
    """Convert decimal degrees to EXIF GPS rational ((deg, 1), (min, 1), (sec, 10000))."""
    abs_val = abs(value)
    deg = int(math.floor(abs_val))
    minutes_float = (abs_val - deg) * 60.0
    minutes = int(math.floor(minutes_float))
    seconds_float = (minutes_float - minutes) * 60.0
    seconds_scaled = int(round(seconds_float * 10000))

    if seconds_scaled >= 600000:
        seconds_scaled -= 600000
        minutes += 1
    if minutes >= 60:
        minutes -= 60
        deg += 1

    return ((deg, 1), (minutes, 1), (seconds_scaled, 10000))


def inject_gps_exif(image_path: Path, coords: Coordinates) -> None:
    """Losslessly inject GPS EXIF tags into a JPEG file using piexif."""
    try:
        exif_dict = piexif.load(str(image_path))
    except Exception:
        exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}

    gps_ifd = exif_dict.get("GPS", {})
    gps_ifd[piexif.GPSIFD.GPSVersionID] = (2, 3, 0, 0)
    gps_ifd[piexif.GPSIFD.GPSLatitudeRef] = b"S" if coords.latitude < 0 else b"N"
    gps_ifd[piexif.GPSIFD.GPSLatitude] = _decimal_to_dms_rational(coords.latitude)
    gps_ifd[piexif.GPSIFD.GPSLongitudeRef] = b"W" if coords.longitude < 0 else b"E"
    gps_ifd[piexif.GPSIFD.GPSLongitude] = _decimal_to_dms_rational(coords.longitude)
    exif_dict["GPS"] = gps_ifd

    exif_bytes = piexif.dump(exif_dict)
    piexif.insert(exif_bytes, str(image_path))


def _run_ocr_on_image(ocr: RapidOCR, img: Image.Image) -> str:
    arr = np.array(img.convert("RGB"))
    result, _ = ocr(arr)
    if not result:
        return ""
    return "\n".join(line[1] for line in result if len(line) >= 2)


def extract_coordinates(
    ocr: RapidOCR, image_path: Path, bottom_ratio: float = 0.35
) -> Coordinates | None:
    """Extract coordinates from bottom ROI (with preprocessing fallback), then full image."""
    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img)
        width, height = img.size

        if 0.0 < bottom_ratio < 1.0:
            top = int(height * (1.0 - bottom_ratio))
            roi = img.crop((0, top, width, height))
            roi_text = _run_ocr_on_image(ocr, roi)
            coords = parse_coordinates_from_text(roi_text)
            if coords:
                return coords

            # Fallback preprocessing for bright/busy backgrounds: upscale + high contrast + threshold
            roi_up = roi.resize((roi.width * 2, roi.height * 2), Image.Resampling.BICUBIC)
            roi_gray = ImageOps.grayscale(roi_up)
            roi_contrast = ImageEnhance.Contrast(roi_gray).enhance(2.5)
            for candidate in (
                roi_up,
                roi_contrast,
                roi_contrast.point(lambda p: 255 if p > 200 else 0),
                ImageOps.invert(roi_contrast.point(lambda p: 255 if p > 200 else 0)),
            ):
                coords = parse_coordinates_from_text(_run_ocr_on_image(ocr, candidate))
                if coords:
                    return coords

        full_text = _run_ocr_on_image(ocr, img)
        return parse_coordinates_from_text(full_text)


def collect_images(inputs: list[Path], recursive: bool) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        if item.is_file() and item.suffix.lower() in IMAGE_EXTENSIONS:
            files.append(item)
        elif item.is_dir():
            iterator: Iterable[Path] = item.rglob("*") if recursive else item.iterdir()
            for child in sorted(iterator):
                if child.is_file() and child.suffix.lower() in IMAGE_EXTENSIONS:
                    files.append(child)
    return files


def resolve_target_path(
    src: Path, output_dir: Path | None, in_place: bool
) -> Path:
    if in_place:
        return src
    assert output_dir is not None
    output_dir.mkdir(parents=True, exist_ok=True)
    dst = output_dir / src.name
    shutil.copy2(src, dst)
    return dst


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract watermark coordinates via OCR and inject into JPEG EXIF GPS."
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        type=Path,
        help="Image file(s) or directory containing images.",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("./output"),
        help="Directory to write geotagged copies (ignored if --in-place is set).",
    )
    parser.add_argument(
        "--in-place",
        action="store_true",
        help="Modify original JPEG files directly instead of copying to output-dir.",
    )
    parser.add_argument(
        "-r",
        "--recursive",
        action="store_true",
        help="Scan directories recursively.",
    )
    parser.add_argument(
        "--bottom-ratio",
        type=float,
        default=0.35,
        help="Bottom fraction of image to scan first (default: 0.35).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Extract and print coordinates without modifying or copying files.",
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=None,
        help="Optional path to save extraction results as CSV.",
    )
    parser.add_argument(
        "--failed-dir",
        type=Path,
        default=None,
        help="Optional directory to move images whose coordinates could not be extracted.",
    )
    args = parser.parse_args()

    images = collect_images(args.inputs, args.recursive)
    if not images:
        print("Tidak ada file gambar ditemukan.", file=sys.stderr)
        return 1

    ocr = RapidOCR()
    rows: list[dict[str, str]] = []
    success_count = 0

    for img_path in images:
        coords = extract_coordinates(ocr, img_path, bottom_ratio=args.bottom_ratio)
        if not coords:
            msg = f"[SKIP] {img_path.name} -> Koordinat tidak ditemukan"
            if args.failed_dir and not args.dry_run:
                args.failed_dir.mkdir(parents=True, exist_ok=True)
                failed_dst = args.failed_dir / img_path.name
                shutil.move(str(img_path), str(failed_dst))
                msg += f" (moved: {failed_dst})"
            print(msg)
            rows.append(
                {
                    "file": str(img_path),
                    "status": "not_found",
                    "latitude": "",
                    "longitude": "",
                    "raw_text": "",
                }
            )
            continue

        status = "extracted"
        if not args.dry_run:
            if img_path.suffix.lower() not in JPEG_EXTENSIONS:
                print(
                    f"[WARN] {img_path.name} -> {coords.latitude:.6f}, {coords.longitude:.6f} "
                    "(bukan JPEG, skip inject EXIF)"
                )
                status = "non_jpeg_skipped"
            else:
                target = resolve_target_path(img_path, args.output_dir, args.in_place)
                inject_gps_exif(target, coords)
                status = "injected"
                success_count += 1
                print(
                    f"[OK] {img_path.name} -> {coords.latitude:.6f}, {coords.longitude:.6f} "
                    f"(saved: {target})"
                )
        else:
            success_count += 1
            print(
                f"[DRY-RUN] {img_path.name} -> {coords.latitude:.6f}, {coords.longitude:.6f} "
                f"(raw: {coords.raw_text!r})"
            )

        rows.append(
            {
                "file": str(img_path),
                "status": status,
                "latitude": f"{coords.latitude:.6f}",
                "longitude": f"{coords.longitude:.6f}",
                "raw_text": coords.raw_text,
            }
        )

    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(
                f, fieldnames=["file", "status", "latitude", "longitude", "raw_text"]
            )
            writer.writeheader()
            writer.writerows(rows)
        print(f"Laporan CSV disimpan ke: {args.csv}")

    print(f"\nSelesai: {success_count}/{len(images)} gambar berhasil diproses.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
