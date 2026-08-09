"""Extract embedded JPEG images from Canon CR3 RAW files.

CR3 files carry a full-resolution JPEG generated in-camera alongside the raw
sensor data. This script pulls that embedded JPEG out as-is (a raw byte copy
when the embedded preview is already a JPEG), so there is no re-encoding and
no quality loss.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import rawpy


def find_cr3_files(input_dir: Path, recursive: bool) -> list[Path]:
    pattern = "**/*.CR3" if recursive else "*.CR3"
    files = list(input_dir.glob(pattern))
    # Windows filesystems are case-insensitive so this already covers .cr3,
    # but glob elsewhere can be case-sensitive; dedupe defensively.
    seen = {f.resolve() for f in files}
    return sorted(seen)


def extract_one(cr3_path: Path, output_dir: Path, overwrite: bool) -> tuple[Path, str]:
    out_path = output_dir / (cr3_path.stem + ".jpg")

    if out_path.exists() and not overwrite:
        return out_path, "skipped (already exists)"

    with rawpy.imread(str(cr3_path)) as raw:
        thumb = raw.extract_thumb()

    if thumb.format == rawpy.ThumbFormat.JPEG:
        out_path.write_bytes(thumb.data)
        return out_path, "ok"
    elif thumb.format == rawpy.ThumbFormat.BITMAP:
        import imageio.v3 as iio

        iio.imwrite(out_path, thumb.data, quality=100)
        return out_path, "ok (re-encoded from bitmap, no JPEG preview was embedded)"
    else:
        return out_path, "error: no embedded thumbnail/preview found"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=Path(r"C:\Users\dhruv\Documents\photos\le-mans-2026\upload"),
        help="Folder containing .CR3 files to convert.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Folder to write extracted .jpg files to. "
        "Defaults to a 'converted' sibling folder next to the input folder.",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Also search subfolders of --input for .CR3 files.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite .jpg files that already exist in the output folder.",
    )
    args = parser.parse_args()

    input_dir: Path = args.input
    output_dir: Path = args.output or (input_dir.parent / "converted")

    if not input_dir.is_dir():
        print(f"Input folder does not exist: {input_dir}", file=sys.stderr)
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)

    cr3_files = find_cr3_files(input_dir, args.recursive)
    if not cr3_files:
        print(f"No .CR3 files found in {input_dir}")
        return 0

    print(f"Found {len(cr3_files)} .CR3 file(s) in {input_dir}")
    print(f"Writing JPEGs to {output_dir}\n")

    ok = 0
    skipped = 0
    failed = 0
    for i, cr3_path in enumerate(cr3_files, start=1):
        try:
            out_path, status = extract_one(cr3_path, output_dir, args.overwrite)
        except Exception as exc:  # noqa: BLE001
            print(f"[{i}/{len(cr3_files)}] {cr3_path.name}: ERROR - {exc}")
            failed += 1
            continue

        print(f"[{i}/{len(cr3_files)}] {cr3_path.name} -> {out_path.name}: {status}")
        if status.startswith("skipped"):
            skipped += 1
        elif status.startswith("error"):
            failed += 1
        else:
            ok += 1

    print(f"\nDone. {ok} converted, {skipped} skipped, {failed} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
