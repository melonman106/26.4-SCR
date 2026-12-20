#!/usr/bin/env python3
"""Extract the EPK asset archives from an Eaglercraft 26.4 offline HTML file.

The offline HTML embeds a single EPW file (base64, magic ``EAG$WASM``).
The EPW header stores XZ-compressed sections.  Two of them are EPK archives:

* ``assets.epk``   - the 26.4 resource package (assets/...)
* ``lang.tmp.epk`` - the temporary language package

This script decodes the EPW, validates its directory, and decompresses both
EPK archives.  It uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import lzma
import struct
import sys
from pathlib import Path

EPW_MAGIC = b"EAG$WASM"
EPK_MAGIC = b"EAGPKG$$"
ASSETS_URI_KEY = b'assetsURI = "data:application/octet-stream;base64,'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def u32(raw: bytes, offset: int) -> int:
    return struct.unpack_from("<I", raw, offset)[0]


def cstr(raw: bytes, offset: int, length: int) -> bytes:
    return raw[offset:offset + length]


def extract_epw(html_path: Path) -> bytes:
    data = html_path.read_bytes()
    start = data.find(ASSETS_URI_KEY)
    if start < 0:
        raise SystemExit("ERROR: assetsURI base64 payload not found in HTML")
    start += len(ASSETS_URI_KEY)
    end = data.find(b'"', start)
    if end < 0:
        raise SystemExit("ERROR: unterminated assetsURI payload in HTML")
    payload = data[start:end]
    raw = base64.b64decode(payload, validate=True)
    if raw[:8] != EPW_MAGIC:
        raise SystemExit(f"ERROR: unexpected EPW magic: {raw[:8]!r}")
    if u32(raw, 8) != len(raw):
        raise SystemExit(f"ERROR: EPW length field {u32(raw, 8)} != actual {len(raw)}")
    return raw


def read_section(raw: bytes, name_off: int, name_len: int,
                 data_off_field: int, comp_len_field: int, raw_len_field: int,
                 expected_name: bytes) -> bytes:
    name = cstr(raw, u32(raw, name_off), u32(raw, name_len))
    if name != expected_name:
        raise SystemExit(f"ERROR: EPW directory mismatch: expected {expected_name!r}, got {name!r}")
    offset = u32(raw, data_off_field)
    comp_len = u32(raw, comp_len_field)
    raw_len = u32(raw, raw_len_field)
    if offset + comp_len > len(raw):
        raise SystemExit(f"ERROR: {expected_name!r} section outside EPW bounds")
    block = raw[offset:offset + comp_len]
    if block[:6] != b"\xfd7zXZ\x00":
        raise SystemExit(f"ERROR: {expected_name!r} is not an XZ stream")
    out = lzma.decompress(block, format=lzma.FORMAT_XZ)
    if len(out) != raw_len:
        raise SystemExit(f"ERROR: {expected_name!r} unpacked size {len(out)} != declared {raw_len}")
    if out[:8] != EPK_MAGIC:
        raise SystemExit(f"ERROR: {expected_name!r} is not an EPK archive")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("html", type=Path, help="Eaglercraft 26.4 offline HTML file")
    parser.add_argument("--out-dir", type=Path, required=True,
                        help="Directory for assets.epk and lang.tmp.epk")
    args = parser.parse_args()

    raw = extract_epw(args.html)
    # EPW v1 header: name/offset tables are fixed for the WASM-GC offline format.
    # 276 -> (offset, length) of "assets.epk", 292/296/300 -> file offset,
    # compressed length, unpacked length.  308/316 -> "lang.tmp.epk", then
    # 324/328/332 -> file offset, compressed length, unpacked length.
    assets = read_section(raw, 276, 280, 292, 296, 300, b"assets.epk")
    lang = read_section(raw, 308, 312, 324, 328, 332, b"lang.tmp.epk")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for name, blob in (("assets.epk", assets), ("lang.tmp.epk", lang)):
        target = args.out_dir / name
        target.write_bytes(blob)
        print(f"{name}: {len(blob)} bytes sha256={hashlib.sha256(blob).hexdigest()}")
    (args.out_dir / "epk-sha256.txt").write_text(
        "".join(f"{sha256_file(args.out_dir / name)}  {name}\n"
                for name in ("assets.epk", "lang.tmp.epk")),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
