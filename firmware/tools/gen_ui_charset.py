#!/usr/bin/env python3
"""Generate the fixed Flash-resident Chinese+ASCII subset font for LVGL v8.3.

Per ADR-0003 (display status only, no dynamic rewrite text), the ESP32-C3
firmware packs ONLY the fixed UI labels, symbols ('·', '≈'), and printable
ASCII (0x20..0x7E) into Flash `.rodata` (0 bytes SRAM).

Usage:
    # Print exact lv_font_conv command for regeneration with Noto Sans SC:
    python firmware/tools/gen_ui_charset.py --print-lv-font-conv

    # Generate firmware/components/ui/src/ui_font_zh_16.c using Pillow + TTF:
    python firmware/tools/gen_ui_charset.py --ttf /path/to/NotoSansSC-VF.ttf
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Iterable, List, Tuple

ASCII_START = 0x20
ASCII_END = 0x7E

# Single source of truth for all fixed UI Chinese labels & symbols (ADR-0003)
FIXED_UI_PHRASES: Tuple[str, ...] = (
    # Bottom navigation
    "状态",
    "统计",
    "设置",
    # Page 1: Link, engine, job status, badges, controls
    "USB已连接",
    "已离线",
    "引擎就绪",
    "加载中",
    "引擎异常",
    "检测中",
    "已离线 · 保留末次状态",
    "已连接 · 引擎就绪",
    "已连接 · 引擎未就绪",
    "任务模式",
    "分片进度",
    "空闲",
    "排队中",
    "改写中",
    "暂停中",
    "已暂停",
    "已完成",
    "已取消",
    "改写失败",
    "排队",
    "暂停",
    "继续",
    "取消",
    "≈",
    "·",
    # Page 2: History statistics
    "历史统计",
    "累计任务",
    "累计字数",
    "平均速度",
    "最近耗时",
    "次",
    "字",
    # Page 3: Settings & default rewrite mode
    "设置与模式",
    "默认改写模式",
    "保守润色",
    "标准降AI",
    "深度改写",
    "新任务生效",
    "切换中...",
    "切换失败",
    "连接信息",
    "传输通道",
    "节点地址",
    "USB串口",
)


def collect_non_ascii_codepoints(phrases: Iterable[str]) -> List[int]:
    cps = {ord(ch) for phrase in phrases for ch in phrase if ord(ch) > 0x7F}
    return sorted(cps)


def format_lv_font_conv_cmd(non_ascii_cps: List[int]) -> str:
    symbols = "".join(chr(cp) for cp in non_ascii_cps)
    return (
        "npx lv_font_conv --no-compress --bpp 2 --size 16 "
        "--font NotoSansSC-Regular.ttf "
        "--range 0x20-0x7E "
        f'--symbols "{symbols}" '
        "--format lvgl "
        "-o firmware/components/ui/src/ui_font_zh_16.c"
    )


def pack_2bpp_bits(pixels: List[int]) -> bytes:
    """Pack 2-bit-per-pixel alpha values (MSB first, matching LVGL bpp=2)."""
    out = bytearray()
    acc = 0
    bits = 0
    for v in pixels:
        acc = (acc << 2) | (v & 0x03)
        bits += 2
        if bits == 8:
            out.append(acc)
            acc = 0
            bits = 0
    if bits > 0:
        out.append(acc << (8 - bits))
    return bytes(out)


def render_glyphs_pillow(
    ttf_path: Path,
    codepoints: List[int],
    font_size: int = 16,
) -> Tuple[int, int, bytes, List[dict]]:
    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(str(ttf_path), font_size)
    ascent, descent = font.getmetrics()
    line_height = ascent + descent
    base_line = descent

    bitmap_all = bytearray()
    glyph_dscs: List[dict] = []

    for cp in codepoints:
        ch = chr(cp)
        adv_f = font.getlength(ch)
        adv_w = max(1, int(round(adv_f * 16.0)))

        # Render onto an oversized grayscale canvas relative to a fixed baseline
        canvas_w = font_size * 3
        canvas_h = font_size * 3
        origin_x = font_size
        origin_y = font_size

        img = Image.new("L", (canvas_w, canvas_h), 0)
        draw = ImageDraw.Draw(img)
        draw.text((origin_x, origin_y), ch, fill=255, font=font)
        bbox = img.getbbox()

        if bbox is None:
            glyph_dscs.append(
                {
                    "cp": cp,
                    "bitmap_index": len(bitmap_all),
                    "adv_w": adv_w,
                    "box_w": 0,
                    "box_h": 0,
                    "ofs_x": 0,
                    "ofs_y": 0,
                }
            )
            continue

        x0, y0, x1, y1 = bbox
        box_w = x1 - x0
        box_h = y1 - y0
        ofs_x = x0 - origin_x
        # LVGL v8: ofs_y is distance from baseline upward to bottom edge of glyph box
        baseline_y = origin_y + ascent
        ofs_y = baseline_y - y1

        cropped = img.crop(bbox)
        raw_vals = list(cropped.tobytes())
        # Quantize 0..255 -> 0..3 (2bpp)
        q2 = [(px * 3 + 127) // 255 for px in raw_vals]
        packed = pack_2bpp_bits(q2)

        glyph_dscs.append(
            {
                "cp": cp,
                "bitmap_index": len(bitmap_all),
                "adv_w": adv_w,
                "box_w": box_w,
                "box_h": box_h,
                "ofs_x": ofs_x,
                "ofs_y": ofs_y,
            }
        )
        bitmap_all.extend(packed)

    return line_height, base_line, bytes(bitmap_all), glyph_dscs


def emit_c_source(
    out_path: Path,
    source_font_name: str,
    line_height: int,
    base_line: int,
    bitmap: bytes,
    glyph_dscs: List[dict],
    non_ascii_cps: List[int],
) -> None:
    ascii_count = ASCII_END - ASCII_START + 1
    non_ascii_start = non_ascii_cps[0]
    non_ascii_range_len = (non_ascii_cps[-1] - non_ascii_start) + 1
    total_glyphs = ascii_count + len(non_ascii_cps)

    lines: List[str] = []
    lines.append("/*")
    lines.append(" * Auto-generated by firmware/tools/gen_ui_charset.py")
    lines.append(f" * Source font: {source_font_name} (SIL Open Font License 1.1)")
    lines.append(" * Fixed UI Chinese + ASCII subset font (16px, 2bpp, Flash const .rodata)")
    lines.append(f" * Total glyphs: {total_glyphs} ({ascii_count} ASCII + {len(non_ascii_cps)} CJK/symbols)")
    lines.append(f" * Bitmap size in Flash: {len(bitmap)} bytes (0 bytes SRAM)")
    lines.append(" */")
    lines.append("")
    lines.append('#include "ui_font_zh_16.h"')
    lines.append("")
    lines.append("#include <stddef.h>")
    lines.append("#include <stdint.h>")
    lines.append("")

    # Host-visible sorted non-ASCII table for 100% charset verification tests
    lines.append("static const uint32_t s_non_ascii_codepoints[] = {")
    row: List[str] = []
    for cp in non_ascii_cps:
        row.append(f"0x{cp:04X}u")
        if len(row) == 10:
            lines.append("    " + ", ".join(row) + ",")
            row = []
    if row:
        lines.append("    " + ", ".join(row))
    lines.append("};")
    lines.append("")
    lines.append("bool ui_font_zh_16_contains_codepoint(uint32_t cp) {")
    lines.append("    size_t lo = 0u;")
    lines.append("    size_t hi = sizeof(s_non_ascii_codepoints) / sizeof(s_non_ascii_codepoints[0]);")
    lines.append(f"    if (cp >= 0x{ASCII_START:02X}u && cp <= 0x{ASCII_END:02X}u) {{")
    lines.append("        return true;")
    lines.append("    }")
    lines.append("    while (lo < hi) {")
    lines.append("        size_t mid = lo + (hi - lo) / 2u;")
    lines.append("        uint32_t v = s_non_ascii_codepoints[mid];")
    lines.append("        if (v == cp) {")
    lines.append("            return true;")
    lines.append("        }")
    lines.append("        if (v < cp) {")
    lines.append("            lo = mid + 1u;")
    lines.append("        } else {")
    lines.append("            hi = mid;")
    lines.append("        }")
    lines.append("    }")
    lines.append("    return false;")
    lines.append("}")
    lines.append("")
    lines.append("size_t ui_font_zh_16_glyph_count(void) {")
    lines.append(
        f"    return (size_t)({ascii_count}u + "
        "(sizeof(s_non_ascii_codepoints) / sizeof(s_non_ascii_codepoints[0])));"
    )
    lines.append("}")
    lines.append("")

    # LVGL v8.3 const font structures (Flash .rodata)
    lines.append("#if defined(ESP_PLATFORM) || defined(LV_LVGL_H_INCLUDE_SIMPLE)")
    lines.append("")
    lines.append("#ifndef LV_ATTRIBUTE_LARGE_CONST")
    lines.append("#define LV_ATTRIBUTE_LARGE_CONST")
    lines.append("#endif")
    lines.append("")
    lines.append("static LV_ATTRIBUTE_LARGE_CONST const uint8_t glyph_bitmap[] = {")
    for i in range(0, len(bitmap), 16):
        chunk = bitmap[i : i + 16]
        hex_str = ", ".join(f"0x{b:02x}" for b in chunk)
        comma = "," if (i + 16) < len(bitmap) else ""
        lines.append(f"    {hex_str}{comma}")
    lines.append("};")
    lines.append("")

    lines.append("static const lv_font_fmt_txt_glyph_dsc_t glyph_dsc[] = {")
    lines.append("    {.bitmap_index = 0, .adv_w = 0, .box_w = 0, .box_h = 0, .ofs_x = 0, .ofs_y = 0},")
    for idx, g in enumerate(glyph_dscs):
        comma = "," if idx + 1 < len(glyph_dscs) else ""
        lines.append(
            f"    {{.bitmap_index = {g['bitmap_index']}, .adv_w = {g['adv_w']}, "
            f".box_w = {g['box_w']}, .box_h = {g['box_h']}, "
            f".ofs_x = {g['ofs_x']}, .ofs_y = {g['ofs_y']}}}{comma} /* U+{g['cp']:04X} */"
        )
    lines.append("};")
    lines.append("")

    lines.append("static const uint16_t unicode_list_1[] = {")
    row = []
    for cp in non_ascii_cps:
        delta = cp - non_ascii_start
        assert 0 <= delta <= 0xFFFF, f"Delta out of uint16 range for U+{cp:04X}"
        row.append(f"0x{delta:04x}")
        if len(row) == 10:
            lines.append("    " + ", ".join(row) + ",")
            row = []
    if row:
        lines.append("    " + ", ".join(row))
    lines.append("};")
    lines.append("")

    lines.append("static const lv_font_fmt_txt_cmap_t cmaps[] = {")
    lines.append("    {")
    lines.append(f"        .range_start = 0x{ASCII_START:02x}, .range_length = {ascii_count}, .glyph_id_start = 1,")
    lines.append("        .unicode_list = NULL, .glyph_id_ofs_list = NULL, .list_length = 0,")
    lines.append("        .type = LV_FONT_FMT_TXT_CMAP_FORMAT0_TINY")
    lines.append("    },")
    lines.append("    {")
    lines.append(
        f"        .range_start = 0x{non_ascii_start:04x}, .range_length = {non_ascii_range_len}, "
        f".glyph_id_start = {1 + ascii_count},"
    )
    lines.append(
        f"        .unicode_list = unicode_list_1, .glyph_id_ofs_list = NULL, "
        f".list_length = {len(non_ascii_cps)},"
    )
    lines.append("        .type = LV_FONT_FMT_TXT_CMAP_SPARSE_TINY")
    lines.append("    }")
    lines.append("};")
    lines.append("")

    lines.append("static const lv_font_fmt_txt_dsc_t font_dsc = {")
    lines.append("    .glyph_bitmap = glyph_bitmap,")
    lines.append("    .glyph_dsc = glyph_dsc,")
    lines.append("    .cmaps = cmaps,")
    lines.append("    .kern_dsc = NULL,")
    lines.append("    .kern_scale = 0,")
    lines.append("    .cmap_num = 2,")
    lines.append("    .bpp = 2,")
    lines.append("    .kern_classes = 0,")
    lines.append("    .bitmap_format = 0")
    lines.append("};")
    lines.append("")

    lines.append("const lv_font_t ui_font_zh_16 = {")
    lines.append("    .get_glyph_dsc = lv_font_get_glyph_dsc_fmt_txt,")
    lines.append("    .get_glyph_bitmap = lv_font_get_bitmap_fmt_txt,")
    lines.append(f"    .line_height = {line_height},")
    lines.append(f"    .base_line = {base_line},")
    lines.append("    .subpx = LV_FONT_SUBPX_NONE,")
    lines.append("    .underline_position = -2,")
    lines.append("    .underline_thickness = 1,")
    lines.append("    .dsc = &font_dsc,")
    lines.append("    .fallback = NULL,")
    lines.append("    .user_data = NULL")
    lines.append("};")
    lines.append("")
    lines.append("#endif /* ESP_PLATFORM || LV_LVGL_H_INCLUDE_SIMPLE */")
    lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate LVGL Flash subset Chinese UI font.")
    parser.add_argument(
        "--ttf",
        type=Path,
        default=None,
        help="Path to open-source CJK TTF/OTF (e.g. NotoSansSC-VF.ttf).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent.parent / "components" / "ui" / "src" / "ui_font_zh_16.c",
        help="Output C file path.",
    )
    parser.add_argument(
        "--size",
        type=int,
        default=16,
        help="Pixel height of generated font (default: 16).",
    )
    parser.add_argument(
        "--print-lv-font-conv",
        action="store_true",
        help="Print equivalent lv_font_conv command and charset summary, then exit.",
    )
    args = parser.parse_args()

    non_ascii_cps = collect_non_ascii_codepoints(FIXED_UI_PHRASES)
    all_cps = list(range(ASCII_START, ASCII_END + 1)) + non_ascii_cps

    if args.print_lv_font_conv:
        print(f"ASCII glyphs    : {ASCII_END - ASCII_START + 1} (0x20..0x7E)")
        print(f"Non-ASCII glyphs: {len(non_ascii_cps)}")
        print("Symbols         :", "".join(chr(cp) for cp in non_ascii_cps))
        print("\nlv_font_conv command:")
        print(format_lv_font_conv_cmd(non_ascii_cps))
        return 0

    ttf_path = args.ttf
    if ttf_path is None:
        candidates = [
            Path(r"C:\Windows\Fonts\NotoSansSC-VF.ttf"),
            Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
            Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
        ]
        for cand in candidates:
            if cand.exists():
                ttf_path = cand
                break

    if ttf_path is None or not ttf_path.exists():
        print(
            "ERROR: Open-source CJK TTF not found. Pass --ttf <path> or use --print-lv-font-conv.",
            file=sys.stderr,
        )
        return 1

    line_height, base_line, bitmap, glyph_dscs = render_glyphs_pillow(ttf_path, all_cps, args.size)
    emit_c_source(
        args.out,
        ttf_path.name,
        line_height,
        base_line,
        bitmap,
        glyph_dscs,
        non_ascii_cps,
    )
    print(
        f"Generated {args.out} ({len(all_cps)} glyphs: "
        f"{ASCII_END - ASCII_START + 1} ASCII + {len(non_ascii_cps)} CJK/symbols, "
        f"bitmap={len(bitmap)} bytes in Flash)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
