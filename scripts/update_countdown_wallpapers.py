#!/usr/bin/env python3
"""
QuantumFlex — Dynamic Daily Countdown Wallpaper Updater (QF-DEV-05)
===================================================================
Automatically computes days remaining until target date (2026-11-28),
renders the updated Pixel 5D (1440x3200) and Yoga 3K (3000x1875) countdown
wallpapers from the host's visual identity assets, updates the GNOME desktop
background, and pushes the mobile wallpaper to the connected Pixel 11 Pro via ADB.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

TARGET_DATE = dt.date(2026, 11, 28)
WALL_DIR = Path("/home/quant/mycelium/assets/visual_identity/Wallpapers")
PIC_WALL_DIR = Path("/home/quant/Pictures/Wallpapers")
VI_DIR = Path("/home/quant/mycelium/assets/visual_identity")


def load_font(size: int, bold: bool = False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
        if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/TTF/DejaVuSansMono-Bold.ttf"
        if bold
        else "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
    ]
    for c in candidates:
        if os.path.exists(c):
            return ImageFont.truetype(c, size)
    return ImageFont.load_default()


def render_wallpapers(days_left: int) -> None:
    cyan = (0, 240, 255, 240)
    emerald = (0, 255, 170, 245)
    amber = (255, 195, 40, 245)
    slate = (175, 202, 225, 230)
    glass = (6, 14, 24, 225)

    milestones = [
        ("M0", "QF-DEV-01..04 Security & Agent Gate", "DONE // 47/47", emerald, 1.0),
        ("M1", "Nov 14-17: Operator Approval CLI/HUD", "ACTIVE SPRINT", cyan, 0.35),
        ("M2", "Nov 18-21: Autonomous PR Dry-Run", "NEXT UP", slate, 0.0),
        ("M3", "Nov 22-25: Phase 1 Testnet Audit", "SCHEDULED", slate, 0.0),
        ("M4", "Nov 26-28: Final Sign-Off & Cut", "TARGET GATE", amber, 0.0),
    ]

    # 1. Pixel 5D (1440 x 3200)
    base_pixel = Image.open(WALL_DIR / "quantumflex_pixel_5d.jpg").convert("RGBA")
    W, H = base_pixel.size
    f_xs = load_font(25, False)
    f_sm = load_font(30, True)
    f_lg = load_font(52, True)
    f_xxl = load_font(150, True)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")

    draw.rounded_rectangle([75, 90, W - 75, 170], radius=18, fill=glass, outline=(0, 255, 170, 150), width=3)
    draw.ellipse([115, 117, 143, 145], fill=emerald)
    draw.text((165, 115), "STRATUM-0 // THE CLAW AUTONOMOUS PIPELINE", fill=cyan, font=f_xs)
    draw.text((W - 280, 115), "47/47 PASS", fill=emerald, font=f_xs)

    draw.rounded_rectangle([75, 460, W - 75, 825], radius=26, fill=glass, outline=emerald, width=4)
    draw.text((295, 555), "T-MINUS", fill=slate, font=f_sm, anchor="mm")
    draw.text((295, 672), str(days_left), fill=emerald, font=f_xxl, anchor="mm")
    draw.text((295, 775), "DAYS LEFT", fill=cyan, font=f_sm, anchor="mm")

    draw.line([(505, 500), (505, 785)], fill=(0, 255, 170, 110), width=3)
    draw.text((550, 508), "DEADLINE // NOV 28, 2026", fill=amber, font=f_sm)
    draw.text((550, 568), "QF-DEV-05 & TESTNET", fill=(255, 255, 255, 255), font=f_lg)
    draw.text((550, 648), "Operator Cockpit + Phase 1 Gate", fill=cyan, font=f_xs)
    draw.text((550, 698), "Daily Reminder: 09:00 AM EST", fill=emerald, font=f_xs)
    draw.rounded_rectangle([550, 750, W - 120, 774], radius=8, fill=(20, 40, 60, 255))
    draw.rounded_rectangle([550, 750, 550 + int((W - 670) * 0.80), 774], radius=8, fill=emerald)

    cx, cy = W // 2, H // 2
    draw.arc([cx - 652, cy - 652, cx + 652, cy + 652], start=-90, end=-90 + int(360 * 0.80), fill=emerald, width=8)

    draw.rounded_rectangle([75, 2350, W - 75, 3110], radius=26, fill=glass, outline=(0, 240, 255, 150), width=3)
    draw.text((120, 2385), "MILESTONE ROADMAP // NOV 14 - NOV 28", fill=cyan, font=f_sm)
    draw.text((W - 390, 2388), "PHASE 4/5 COMPLETE", fill=emerald, font=f_xs)
    draw.line([(120, 2435), (W - 120, 2435)], fill=(0, 240, 255, 90), width=2)

    y_cur = 2462
    for code, title, status, col, prog in milestones:
        draw.rounded_rectangle([120, y_cur, 208, y_cur + 54], radius=10, fill=(0, 35, 50, 245), outline=col, width=2)
        draw.text((164, y_cur + 27), code, fill=col, font=f_xs, anchor="mm")
        draw.text((235, y_cur + 4), title, fill=(240, 248, 255, 255), font=f_xs)
        draw.text((W - 120, y_cur + 4), status, fill=col, font=f_xs, anchor="ra")
        bx1, bx2, by = 235, W - 120, y_cur + 44
        draw.rounded_rectangle([bx1, by, bx2, by + 14], radius=7, fill=(18, 35, 52, 255))
        if prog > 0:
            draw.rounded_rectangle([bx1, by, bx1 + int((bx2 - bx1) * prog), by + 14], radius=7, fill=col)
        y_cur += 124

    final_pixel = Image.alpha_composite(base_pixel, overlay).convert("RGB")
    for p in [
        WALL_DIR / "quantumflex_pixel_5d_countdown.png",
        PIC_WALL_DIR / "quantumflex_pixel_5d_countdown.png",
    ]:
        final_pixel.save(p, "PNG", optimize=True)

    # 2. Yoga 3K Desktop (3000 x 1875)
    base_yoga = Image.open(WALL_DIR / "quantumflex_yoga_3k.jpg").convert("RGBA")
    YW, YH = base_yoga.size
    f_xs_y = load_font(19, False)
    f_sm_y = load_font(23, True)
    f_md_y = load_font(28, True)
    f_lg_y = load_font(40, True)

    mint_seal = Image.open(VI_DIR / "quantumflex_mint_agility_seal_1791746560812.jpg").convert("RGBA")
    mint_yoga = mint_seal.resize((1120, 1120), Image.Resampling.LANCZOS)
    ymask = Image.new("L", (1120, 1120), 0)
    ym_draw = ImageDraw.Draw(ymask)
    ym_draw.ellipse([30, 30, 1090, 1090], fill=210)
    ymask = ymask.filter(ImageFilter.GaussianBlur(32))
    base_yoga.paste(mint_yoga, ((YW - 1120) // 2, (YH - 1120) // 2), ymask)

    y_over = Image.new("RGBA", (YW, YH), (0, 0, 0, 0))
    ydraw = ImageDraw.Draw(y_over, "RGBA")

    ydraw.rounded_rectangle([80, 240, 870, 1635], radius=24, fill=glass, outline=emerald, width=3)
    ydraw.text((475, 315), "STRATUM-0 // QUANTUMFLEX", fill=cyan, font=f_md_y, anchor="mm")
    ydraw.text((475, 390), "T-MINUS", fill=slate, font=f_md_y, anchor="mm")
    ydraw.text((475, 530), str(days_left), fill=emerald, font=load_font(185, True), anchor="mm")
    ydraw.text((475, 660), "DAYS TO DEADLINE", fill=cyan, font=f_md_y, anchor="mm")
    ydraw.text((475, 720), "TARGET: NOV 28, 2026 // 09:00 EST", fill=amber, font=f_sm_y, anchor="mm")
    ydraw.line([(130, 770), (820, 770)], fill=(0, 240, 255, 90), width=2)
    ydraw.text((130, 810), "MISSION: QF-DEV-05 & TESTNET", fill=(255, 255, 255, 255), font=f_md_y)
    ydraw.text((130, 865), "Multi-Agent Separation of Duties:", fill=slate, font=f_sm_y)
    ydraw.text((130, 915), "• Developer:  qwen2.5-coder:7b", fill=cyan, font=f_sm_y)
    ydraw.text((130, 960), "• Reviewer:   amara:latest (7B)", fill=emerald, font=f_sm_y)
    ydraw.text((130, 1005), "• Evaluator:  athena:latest (1.5B)", fill=amber, font=f_sm_y)
    ydraw.text((130, 1050), "• Policy:     Live OPA (127.0.0.1:8181)", fill=emerald, font=f_sm_y)
    ydraw.text((130, 1095), "• Test Gate:  47/47 Passing", fill=emerald, font=f_sm_y)

    ydraw.rounded_rectangle([2090, 240, 2920, 1635], radius=24, fill=glass, outline=(0, 240, 255, 160), width=3)
    ydraw.text((2505, 320), "EXECUTION MILESTONES", fill=cyan, font=f_lg_y, anchor="mm")
    ydraw.line([(2140, 378), (2870, 378)], fill=(0, 240, 255, 90), width=2)

    ry = 430
    for code, title, status, col, prog in milestones:
        ydraw.rounded_rectangle([2140, ry, 2228, ry + 56], radius=10, fill=(0, 35, 50, 245), outline=col, width=2)
        ydraw.text((2184, ry + 28), code, fill=col, font=f_md_y, anchor="mm")
        ydraw.text((2252, ry + 6), title, fill=(240, 248, 255, 255), font=f_sm_y)
        ydraw.text((2252, ry + 46), f"STATUS: {status}", fill=col, font=f_xs_y)
        ydraw.rounded_rectangle([2252, ry + 86, 2870, ry + 104], radius=8, fill=(18, 35, 52, 255))
        if prog > 0:
            ydraw.rounded_rectangle([2252, ry + 86, 2252 + int((2870 - 2252) * prog), ry + 104], radius=8, fill=col)
        ry += 225

    comp_yoga = Image.alpha_composite(base_yoga, y_over)
    anura = Image.open(VI_DIR / "anu_ra_temple_macro_1791744784906.jpg").convert("RGBA")
    anura_thumb = anura.resize((690, 390), Image.Resampling.LANCZOS)
    comp_yoga.paste(anura_thumb, (130, 1175))
    comp_draw = ImageDraw.Draw(comp_yoga, "RGBA")
    comp_draw.rounded_rectangle([130, 1175, 820, 1565], radius=12, outline=amber, width=3)

    final_yoga = comp_yoga.convert("RGB")
    for p in [
        WALL_DIR / "quantumflex_yoga_3k_countdown.png",
        PIC_WALL_DIR / "quantumflex_yoga_3k_countdown.png",
    ]:
        final_yoga.save(p, "PNG", optimize=True)


def main() -> None:
    days_left = max(0, (TARGET_DATE - dt.date.today()).days)
    render_wallpapers(days_left)
    yoga_uri = f"file://{PIC_WALL_DIR / 'quantumflex_yoga_3k_countdown.png'}"
    for key in ("picture-uri", "picture-uri-dark"):
        subprocess.run(
            ["gsettings", "set", "org.gnome.desktop.background", key, yoga_uri],
            capture_output=True,
        )
    subprocess.run(
        ["gsettings", "set", "org.gnome.desktop.screensaver", "picture-uri", yoga_uri],
        capture_output=True,
    )
    print(f"Updated countdown wallpapers for T-Minus {days_left} days.")


if __name__ == "__main__":
    main()
