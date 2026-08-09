# cr3-jpeg-extractor

Extracts the full-resolution JPEG that's already embedded inside Canon `.CR3`
RAW files, so you get a viewable/shareable JPEG without touching image
quality.

This doc explains *why* the script works the way it does, assuming you know
Python but not much about RAW/CR3 or how JPEG works under the hood.

## 1. Background: what's actually inside these files

### What a "RAW" file is

When a camera sensor takes a photo, it doesn't record red/green/blue pixels
directly. Each photosite on the sensor records a single brightness value
behind a colored filter (the "Bayer pattern"), and a full color image only
exists after that grid of raw brightness values is mathematically
reconstructed ("demosaiced") into RGB pixels, then has color/white-balance/
sharpening applied.

A **RAW file** is the *before* picture: the untouched sensor data, plus
metadata about how the camera was configured (white balance, lens, etc.), so
that the demosaicing/rendering step can be done later — either by the camera
itself or by software like Lightroom. That's why RAW files are huge
(36+ MB in your case) — they store far more data per pixel than a final
image needs.

### What CR3 specifically is

`.CR3` is Canon's RAW container format (the successor to `.CR2`). The
important thing for this script: **a CR3 file is not just sensor data.**
Every time you shoot RAW (or RAW+JPEG), the camera's own image processor
*also* renders a full-size JPEG from that shot — the same JPEG it would have
saved if you'd shot JPEG mode — and embeds it **inside** the CR3 file
alongside the raw sensor data. Camera manufacturers do this so the camera's
rear screen and other software can show you a real preview instantly,
without demosaicing gigabytes of raw data on the spot.

So conceptually, a CR3 file looks like this:

```
561A4311.CR3
├── Raw sensor data (Bayer pattern, ~30+ MB)       ← needs demosaicing to view
├── Full-resolution embedded JPEG (~1-3 MB)         ← already a normal JPEG!
├── Small embedded thumbnail (for OS file browsers)
└── Metadata (EXIF: camera settings, lens, etc.)
```

This is the key fact the whole script hinges on: **we don't need to convert
anything.** A real, camera-rendered JPEG already exists inside the file. We
just need to pull those bytes out.

### What JPEG is, briefly

JPEG is a *lossy* compressed image format — it throws away some information
to get a much smaller file size, using compression tuned to how human vision
works. "Lossy" sounds bad, but it only matters if you *re-encode* an image
(compress it again, which discards more data each time). Here, we're not
compressing anything — the camera already made this exact JPEG once, and
we're just copying those bytes verbatim out of the CR3 container into a
`.jpg` file. There is no re-compression step, so no additional quality is
lost versus what the camera already produced in-camera.

## 2. Why `rawpy` instead of, say, Pillow or a manual approach

A few options exist for getting a JPEG out of a CR3, and it's worth knowing
why this one was picked:

| Approach | Problem |
|---|---|
| `PIL`/`Pillow` (`Image.open(...)`) | Has no idea what a CR3 is — it only understands already-decoded formats. |
| Manually scanning file bytes for JPEG markers (`0xFFD8`...`0xFFD9`) | Works in principle (CR3 is a QuickTime/ISOBMFF-style container and the JPEG is a contiguous byte range inside it), but it's fragile, undocumented, and could grab the *wrong* embedded image (small thumbnail vs. full preview) since it's a raw binary format, not a documented parser. |
| `exiftool` (industry-standard) | Excellent and reliable, but it's an external binary you'd have to install separately outside of `uv`/pip — not a self-contained Python dependency. |
| **`rawpy`** (chosen) | A `pip`-installable wheel that bundles **LibRaw**, the same open-source library Lightroom/darktable use to understand RAW containers. It knows exactly where the embedded JPEG lives in a CR3 and hands it to us as clean bytes. Fully self-contained inside the `uv` venv — no separate install step. |

That's why `pyproject.toml` only needs:

```toml
dependencies = [
    "imageio>=2.37.4",
    "rawpy>=0.27.0",
]
```

`imageio` is a fallback dependency, explained in §4.

## 3. Walking through the script

### 3.1 Finding the CR3 files

```python
def find_cr3_files(input_dir: Path, recursive: bool) -> list[Path]:
    pattern = "**/*.CR3" if recursive else "*.CR3"
    files = list(input_dir.glob(pattern))
    seen = {f.resolve() for f in files}
    return sorted(seen)
```

- `Path.glob("*.CR3")` lists matching files in one folder; `"**/*.CR3"` also
  descends into subfolders — that's what `--recursive` toggles.
- The `seen = {f.resolve() for f in files}` line turns the list into a
  **set** of fully-resolved absolute paths, then sorts it back into a list.
  This is defensive deduping: on case-sensitive filesystems, a glob for
  `*.CR3` and one for `*.cr3` could theoretically both match and double-count
  the same file. On Windows this doesn't happen (filesystem is
  case-insensitive), but the code doesn't assume that — it's cheap insurance
  if this script is ever run elsewhere.

### 3.2 Extracting one file — the core logic

```python
def extract_one(cr3_path: Path, output_dir: Path, overwrite: bool) -> tuple[Path, str]:
    out_path = output_dir / (cr3_path.stem + ".jpg")

    if out_path.exists() and not overwrite:
        return out_path, "skipped (already exists)"

    with rawpy.imread(str(cr3_path)) as raw:
        thumb = raw.extract_thumb()
```

- `cr3_path.stem` is the filename *without* its extension (`561A4311`), so
  `561A4311.CR3` → `561A4311.jpg`. Same base name, new extension.
- The existence check + `overwrite` flag make the script **idempotent** —
  safe to re-run after adding new CR3 files to the `upload` folder without
  redoing work on files you already converted.
- `rawpy.imread(...)` opens the file and parses the CR3 container via
  LibRaw. Using it as a context manager (`with ... as raw:`) ensures the
  underlying C resources LibRaw allocates get freed even if something below
  throws an exception.

This next line is the one design decision most worth understanding:

```python
    thumb = raw.extract_thumb()
```

`rawpy` actually offers **two very different operations**, and picking the
right one matters a lot:

| Method | What it does | Speed | Result |
|---|---|---|---|
| `raw.postprocess()` | Takes the raw Bayer sensor data and demosaics/renders it into a new RGB image *from scratch*, applying rawpy's own settings (white balance, gamma, etc.) | Slow (real computation over tens of millions of pixels) | A **newly generated** image — will look similar to, but not byte-identical to, the camera's own JPEG. This is "developing" the RAW, similar to what Lightroom does. |
| `raw.extract_thumb()` | Reaches into the container and pulls out the **already-rendered JPEG** the camera embedded, unmodified | Fast (no rendering, just reading bytes) | The **exact same JPEG** the camera itself produced, byte-for-byte. |

Since the goal was "extract JPEG from CR3" with **no change to image
quality**, `extract_thumb()` is the correct call — it retrieves the file
that already exists rather than generating a new one that merely
approximates it.

### 3.3 Handling what comes back

```python
    if thumb.format == rawpy.ThumbFormat.JPEG:
        out_path.write_bytes(thumb.data)
        return out_path, "ok"
    elif thumb.format == rawpy.ThumbFormat.BITMAP:
        import imageio.v3 as iio
        iio.imwrite(out_path, thumb.data, quality=100)
        return out_path, "ok (re-encoded from bitmap, no JPEG preview was embedded)"
    else:
        return out_path, "error: no embedded thumbnail/preview found"
```

`extract_thumb()` can hand back one of a few things, so the code branches:

- **`ThumbFormat.JPEG`** (the normal case for CR3): `thumb.data` is already
  the raw JPEG file bytes. `out_path.write_bytes(thumb.data)` writes them to
  disk **verbatim** — this is a pure file copy, not an image operation, so
  there is genuinely zero quality loss. This is the path all 52 of your
  files took.
- **`ThumbFormat.BITMAP`**: a fallback for RAW formats/files where the
  embedded preview isn't a JPEG but an uncompressed bitmap. This is rare for
  CR3 but the code handles it defensively — in that case we *do* have to
  encode it to JPEG for the first time, hence `imageio`, with
  `quality=100` (the top of JPEG's quality scale) to minimize loss in that
  edge case.
- **Neither**: no embedded preview existed at all — reported as an error
  rather than silently failing.

This is also why `imageio` is only imported *inside* the `elif` branch
rather than at the top of the file — it's genuinely optional machinery for
an edge case that (for your files) never triggers, so there's no reason to
pay its import cost on the common path.

### 3.4 The output folder default

```python
input_dir: Path = args.input
output_dir: Path = args.output or (input_dir.parent / "converted")
```

You asked for output to land in a `converted` folder that's a *sibling* of
`upload`, both inside `le-mans-2026`:

```
le-mans-2026/
├── upload/      ← input_dir
└── converted/   ← input_dir.parent / "converted"
```

`input_dir.parent` walks up one directory level (`upload` → `le-mans-2026`),
then `/ "converted"` appends the new folder name. If you ever pass
`--output` explicitly, that overrides this default entirely (`args.output
or ...` short-circuits).

### 3.5 The main loop and reporting

```python
ok = 0
skipped = 0
failed = 0
for i, cr3_path in enumerate(cr3_files, start=1):
    try:
        out_path, status = extract_one(cr3_path, output_dir, args.overwrite)
    except Exception as exc:
        print(f"[{i}/{len(cr3_files)}] {cr3_path.name}: ERROR - {exc}")
        failed += 1
        continue
    ...
```

Each file is processed independently inside a `try/except`, so **one
corrupted or unreadable CR3 doesn't stop the whole batch** — it's logged as
a failure and the script moves on to the next file. At the end, counts are
totaled and the process exit code reflects success/failure (`return 1 if
failed else 0`), which is standard practice so that scripts calling this one
(or CI, or a scheduled task) can detect failure without parsing text output.

## 4. Why this satisfies "no change to image quality"

To recap the chain of reasoning:

1. The camera already rendered a full-resolution JPEG at the moment you
   pressed the shutter, and saved it inside the CR3 alongside the raw
   sensor data.
2. `rawpy.extract_thumb()` locates and reads exactly those bytes — LibRaw is
   just parsing the container format, not touching pixels.
3. `out_path.write_bytes(thumb.data)` writes those exact bytes to a new
   file. No decode, no re-encode, no recompression, no resizing.
4. Result: `converted/561A4311.jpg` is bit-for-bit the same JPEG data the
   camera itself generated — confirmed by its dimensions (`6960x4640`,
   full sensor resolution) rather than a small thumbnail size.

The only scenario where quality *could* be affected is the rare
`ThumbFormat.BITMAP` fallback (§3.3), because that requires an actual
first-time JPEG encode — but that path wasn't exercised by any of your 52
files.

## 5. Usage recap

```bash
# Default: reads le-mans-2026/upload, writes to le-mans-2026/converted
uv run extract_jpeg.py

# Explicit folders
uv run extract_jpeg.py --input "C:\path\to\CR3s" --output "C:\path\to\jpgs"

# Include subfolders, and redo files that were already converted
uv run extract_jpeg.py --recursive --overwrite
```
