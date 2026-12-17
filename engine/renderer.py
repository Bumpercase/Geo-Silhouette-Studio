"""
renderer.py
Compose a 1080x1920 vertical (9:16) Geo-Silhouette frame using the 3-Tier Balanced
layout (original dark-charcoal palette):

  Top bar  : ORIGINAL | SATELLITE * miss thumbnails, active region name, big MATCH %
  Center   : Full-width 1024x768 (4:3, divisible by 2/4/8) satellite Quadtree
  Bottom   : Country mini-map with red matched-tile pins + 2x3 telemetry stat cards
"""

import os
from collections import Counter
from functools import lru_cache

import matplotlib.font_manager as fm
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps
from shapely.geometry import box as shapely_box

from matcher import provinces_in_polygon, sil_rect_to_polygon
from vietnam_data import country_bbox_for, load_country_provinces

CANVAS_W, CANVAS_H = 1080, 1920
VIDEO_BRAND_TITLE = "GEO SILHOUETTE BY BUMPERCASE"
VIDEO_SUBHEADING = "SATELLITE TERRAIN COMPOSITION"
HORIZONTAL_CANVAS_W, HORIZONTAL_CANVAS_H = 1920, 1080
HORIZONTAL_LEFT_W, HORIZONTAL_LEFT_H = 1152, 864  # 4:3; divisible by 16 for all grid densities
CARD_X = 28
CARD_W = 1024
LEFT_W, LEFT_H = 1024, 768  # Exact 4:3 and divisible by 2, 4, and 8

TOP_Y, TOP_H = 200, 146
SAT_Y = TOP_Y + TOP_H + 14
BOT_Y, BOT_H = SAT_Y + LEFT_H + 14, 360

COL_BG = (0, 0, 0)
COL_PANEL = (18, 20, 23)
COL_BORDER = (36, 40, 48)
COL_TILE_BG = (26, 29, 35)
COL_TILE_BD = (42, 46, 55)
COL_GRID = (20, 24, 30)
COL_PILL_BG = (15, 18, 24)
COL_PILL_BD = (55, 60, 72)
COL_TEXT_DIM = (135, 142, 155)
COL_LAND = (46, 92, 54)
COL_CURRENT = (232, 60, 48)
COL_VISITED = (130, 62, 55)
COL_MISS = (245, 130, 32)

FONT_CANDIDATES = {
    True: [
        "/usr/share/fonts/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    False: [
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}


@lru_cache(maxsize=None)
def get_font(size, bold=False):
    """Bulletproof TrueType font loader (Arch, Ubuntu, macOS, and Kaggle via matplotlib)."""
    for p in FONT_CANDIDATES[bold]:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    try:
        fp = fm.findfont("DejaVu Sans:weight=bold" if bold else "DejaVu Sans")
        if fp and os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    except Exception:
        pass
    return ImageFont.load_default()


def _text_w(draw, text, font):
    b = draw.textbbox((0, 0), text, font=font)
    return b[2] - b[0]


# --------------------------------------------------------------------------- #
# Mini-map (dynamic for ANY country ISO-3, antimeridian-safe)
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=8)
def _simplified_provinces(country="VNM"):
    country = country.upper()
    gdf = load_country_provinces(country)
    bbox = country_bbox_for(country)
    max_span = max(bbox[2] - bbox[0], bbox[3] - bbox[1])
    tol = 0.06 if max_span > 40 else 0.01
    clip_poly = shapely_box(*bbox)
    out = []
    for _, row in gdf.iterrows():
        if row.geometry.intersects(clip_poly):
            out.append((row["province34"], row.geometry.intersection(clip_poly).simplify(tol)))
    return out


@lru_cache(maxsize=8)
def _total_regions(country="VNM"):
    return int(load_country_provinces(country)["province34"].nunique())


def render_minimap(width, height, current, visited, points, country="VNM"):
    """
    Dark mini-map for ANY country (ISO-3), auto-fitted to its bounds,
    with Hoàng Sa / Trường Sa when country=='VNM' and red pins at matched tiles.
    """
    country = country.upper()
    img = Image.new("RGB", (width, height), COL_PANEL)
    draw = ImageDraw.Draw(img)
    if country == "VNM":
        lon_min, lon_max, lat_min, lat_max = 101.8, 114.8, 7.8, 23.8
    else:
        lon_min, lat_min, lon_max, lat_max = country_bbox_for(country)
    scale = min((width - 20) / max(lon_max - lon_min, 1e-3), (height - 20) / max(lat_max - lat_min, 1e-3))
    ox = (width - (lon_max - lon_min) * scale) / 2
    oy = (height - (lat_max - lat_min) * scale) / 2

    def px(lon, lat):
        return ox + (lon - lon_min) * scale, oy + (lat_max - lat) * scale

    current_set, visited_set = set(current), set(visited)
    for name, geom in _simplified_provinces(country):
        fill = COL_LAND
        if name in current_set and len(points) <= 1:
            fill = COL_CURRENT
        elif name in visited_set and len(points) <= 1:
            fill = COL_VISITED
        polys = geom.geoms if hasattr(geom, "geoms") else [geom]
        for poly in polys:
            if poly.geom_type != "Polygon":
                continue
            pts = [px(x, y) for x, y in poly.exterior.coords]
            if len(pts) >= 3:
                draw.polygon(pts, fill=fill)

    if country == "VNM":
        f = get_font(11)
        for label, (lon, lat) in (("Hoàng Sa", (112.0, 16.5)), ("Trường Sa", (113.5, 10.0))):
            x, y = px(lon, lat)
            for ddx, ddy in ((-5, 0), (0, 4), (4, -2), (7, 5)):
                draw.ellipse((x + ddx - 1.5, y + ddy - 1.5, x + ddx + 1.5, y + ddy + 1.5), fill=(120, 140, 125))
            draw.text((x - 18, y - 18), label, fill=(150, 155, 165), font=f)

    r_dot = 5.0 if len(points) == 1 else 4.0
    for lat, lon in points:
        mx, my = px(lon, lat)
        draw.ellipse(
            (mx - r_dot, my - r_dot, mx + r_dot, my + r_dot),
            fill=COL_CURRENT,
            outline=(255, 220, 210) if len(points) == 1 else None,
            width=1,
        )
    return img


def _longitude_unwrap_origin(longitudes):
    """Choose the start of the smallest circular longitude interval."""
    values = sorted(float(value) % 360.0 for value in longitudes)
    if not values:
        return 0.0
    if len(values) == 1:
        return values[0]
    gaps = [((values[(i + 1) % len(values)] - values[i]) % 360.0, i)
            for i in range(len(values))]
    _, largest_gap_index = max(gaps)
    return values[(largest_gap_index + 1) % len(values)]


def _unwrap_longitude(longitude, origin):
    return origin + ((float(longitude) % 360.0 - origin) % 360.0)


def render_minimap_multi(width, height, current, visited, points, countries):
    """Draw two selected countries together on one fitted green mini-map."""
    codes = list(dict.fromkeys(str(code).upper() for code in countries if code))
    records = []
    longitudes, latitudes = [], []
    for code in codes:
        for name, geom in _simplified_provinces(code):
            if geom is None or geom.is_empty:
                continue
            polygons = geom.geoms if hasattr(geom, "geoms") else [geom]
            valid_polygons = [poly for poly in polygons if poly.geom_type == "Polygon" and not poly.is_empty]
            if not valid_polygons:
                continue
            records.append((code, name, valid_polygons))
            for poly in valid_polygons:
                for lon, lat in poly.exterior.coords:
                    longitudes.append(float(lon))
                    latitudes.append(float(lat))
    loaded_codes = {record[0] for record in records}
    if not records or not longitudes or not latitudes or not set(codes).issubset(loaded_codes):
        # A partial two-country map would be misleading; show the full map instead.
        return render_minimap(width, height, current, visited, points, country="WORLD")

    origin = _longitude_unwrap_origin(longitudes)
    unwrapped = [_unwrap_longitude(lon, origin) for lon in longitudes]
    lon_min, lon_max = min(unwrapped), max(unwrapped)
    lat_min, lat_max = min(latitudes), max(latitudes)
    lon_span = max(lon_max - lon_min, 0.5)
    lat_span = max(lat_max - lat_min, 0.5)
    margin = 12
    scale = min((width - margin * 2) / lon_span, (height - margin * 2) / lat_span)
    draw_w, draw_h = lon_span * scale, lat_span * scale
    ox = (width - draw_w) / 2.0
    oy = (height - draw_h) / 2.0

    def px(lon, lat):
        return ox + (_unwrap_longitude(lon, origin) - lon_min) * scale, oy + (lat_max - float(lat)) * scale

    img = Image.new("RGB", (width, height), COL_PANEL)
    draw = ImageDraw.Draw(img)
    for _code, _name, polygons in records:
        for poly in polygons:
            coords = [px(lon, lat) for lon, lat in poly.exterior.coords]
            if len(coords) >= 3:
                draw.polygon(coords, fill=COL_LAND, outline=(27, 45, 31))

    radius = 5.0 if len(points) == 1 else 3.8
    for lat, lon in points:
        mx, my = px(lon, lat)
        if -radius <= mx <= width + radius and -radius <= my <= height + radius:
            draw.ellipse((mx - radius, my - radius, mx + radius, my + radius),
                         fill=COL_CURRENT, outline=(255, 220, 210), width=1)
    return img


def render_horizontal_map(width, height, map_points, country="WORLD", countries=None):
    """Choose the horizontal map based on the actual selected tile-source countries."""
    selected = list(dict.fromkeys(str(code).upper() for code in (countries or [country]) if code))
    if not selected:
        selected = [str(country or "WORLD").upper()]

    if "WORLD" in selected or len(selected) >= 3:
        return (render_minimap(width, height, [], [], map_points, country="WORLD"),
                "WORLDWIDE TILE LOCATIONS")
    if len(selected) == 2:
        return (render_minimap_multi(width, height, [], [], map_points, selected),
                f"{selected[0]} + {selected[1]} TILE LOCATIONS")
    code = selected[0]
    return (render_minimap(width, height, [], [], map_points, country=code),
            f"{code} TILE LOCATIONS")


def _make_miss_preview(orig_bin, matched_bin):
    """SATELLITE * miss thumbnail: white = matched land, black = water, orange = mismatch."""
    o = orig_bin > 0
    m = matched_bin > 0
    rgb = np.zeros((*o.shape, 3), dtype=np.uint8)
    rgb[m & o] = (255, 255, 255)
    rgb[m ^ o] = COL_MISS
    return rgb


# --------------------------------------------------------------------------- #
# 3-Tier Balanced Frame Composer (Layout B)
# --------------------------------------------------------------------------- #
def _compose_frame(
    output_path,
    satellite_rgb,
    silhouette_bin,
    matched_mask,
    tile_rects,
    match_pct,
    iou_pct,
    provs_ordered,
    map_points,
    stats,
    frame_idx,
    subtitle_text,
    footer_text,
    title="",
    country="VNM",
):
    canvas = Image.new("RGB", (CANVAS_W, CANVAS_H), COL_BG)
    draw = ImageDraw.Draw(canvas)

    heading = title.strip() or VIDEO_BRAND_TITLE
    f_title = get_font(44, bold=True)
    while _text_w(draw, heading, f_title) > CANVAS_W - 72 and f_title.size > 30:
        f_title = get_font(f_title.size - 2, bold=True)
    draw.text(((CANVAS_W - _text_w(draw, heading, f_title)) // 2, 108), heading, fill="white", font=f_title)
    f_subheading = get_font(14, bold=True)
    draw.text(((CANVAS_W - _text_w(draw, VIDEO_SUBHEADING, f_subheading)) // 2, 166),
              VIDEO_SUBHEADING, fill=COL_TEXT_DIM, font=f_subheading)

    sea_lbl = "East Sea" if country.upper() == "VNM" else "Ocean"
    provs = provs_ordered or [sea_lbl]
    unit = "provinces" if country.upper() == "VNM" else "regions"

    # ---- TIER 1: Top Monitor Bar --------------------------------------------
    draw.rounded_rectangle([CARD_X, TOP_Y, CARD_X + CARD_W, TOP_Y + TOP_H], radius=10,
                           fill=COL_PANEL, outline=COL_BORDER)

    tw, th = 148, 111
    tx1, tx2, ty = CARD_X + 14, CARD_X + 14 + tw + 10, TOP_Y + 10
    orig = Image.fromarray((silhouette_bin > 0).astype(np.uint8) * 255).convert("RGB")
    canvas.paste(orig.resize((tw, th), Image.Resampling.LANCZOS), (tx1, ty))
    miss = Image.fromarray(_make_miss_preview(silhouette_bin, matched_mask))
    canvas.paste(miss.resize((tw, th), Image.Resampling.LANCZOS), (tx2, ty))
    draw.rectangle([tx1, ty, tx1 + tw, ty + th], outline=COL_PILL_BD)
    draw.rectangle([tx2, ty, tx2 + tw, ty + th], outline=COL_PILL_BD)

    f_cap = get_font(10, bold=True)
    draw.text((tx1, TOP_Y + 125), "ORIGINAL", fill=COL_TEXT_DIM, font=f_cap)
    draw.text((tx2, TOP_Y + 125), "SATELLITE ", fill=COL_TEXT_DIM, font=f_cap)
    draw.text((tx2 + _text_w(draw, "SATELLITE ", f_cap), TOP_Y + 125), "* miss", fill=COL_MISS, font=f_cap)

    m_str = f"{match_pct:.1f}%"
    f_big = get_font(44, bold=True)
    m_w = _text_w(draw, m_str, f_big)
    draw.text((CARD_X + CARD_W - 22 - m_w, TOP_Y + 28), m_str, fill="white", font=f_big)
    f_mlbl = get_font(12, bold=True)
    draw.text((CARD_X + CARD_W - 22 - _text_w(draw, "MATCH", f_mlbl), TOP_Y + 84), "MATCH", fill=COL_TEXT_DIM, font=f_mlbl)

    info_x = tx2 + tw + 28
    max_info_w = (CARD_X + CARD_W - 22 - m_w) - info_x - 16
    p0_txt = provs[0]
    f_prov = get_font(34, bold=True)
    for sz in (34, 28, 24, 20):
        f_prov = get_font(sz, bold=True)
        if _text_w(draw, p0_txt, f_prov) <= max_info_w:
            break
    while len(p0_txt) > 6 and _text_w(draw, p0_txt + "...", f_prov) > max_info_w and _text_w(draw, p0_txt, f_prov) > max_info_w:
        p0_txt = p0_txt[:-1]
    if p0_txt != provs[0]:
        p0_txt = p0_txt.rstrip() + "..."
    draw.text((info_x, TOP_Y + 22), p0_txt, fill="white", font=f_prov)

    f_sub = get_font(16)
    sub = f"+ {provs[1]} ({len(provs)} {unit})" if len(provs) > 1 else f"(1 {unit[:-1]})"
    if _text_w(draw, sub, f_sub) > max_info_w:
        while len(sub) > 8 and _text_w(draw, sub + "...", f_sub) > max_info_w:
            sub = sub[:-1]
        sub = sub.rstrip() + "..."
    draw.text((info_x, TOP_Y + 66), sub, fill=COL_TEXT_DIM, font=f_sub)
    draw.text((info_x, TOP_Y + 96), subtitle_text, fill=(102, 110, 122), font=get_font(13))

    # ---- TIER 2: Full-Width 1024x768 Satellite Viewport ---------------------
    sat = Image.fromarray(satellite_rgb)
    if sat.size != (LEFT_W, LEFT_H):
        sat = sat.resize((LEFT_W, LEFT_H), Image.Resampling.LANCZOS)
    canvas.paste(sat, (CARD_X, SAT_Y))

    for rx_f, ry_f, rw_f, rh_f, cell_g, label in tile_rects:
        x0 = CARD_X + int(round(rx_f * LEFT_W))
        y0 = SAT_Y + int(round(ry_f * LEFT_H))
        x1 = CARD_X + int(round((rx_f + rw_f) * LEFT_W))
        y1 = SAT_Y + int(round((ry_f + rh_f) * LEFT_H))
        draw.rectangle([x0, y0, x1, y1], outline=COL_GRID, width=1 if cell_g >= 8 else 2)

        if cell_g >= 8 and label in ("East Sea", "Ocean"):
            continue
        if cell_g <= 2:
            f_pill, pxp, pyp, off = get_font(16, bold=True), 8, 5, 8
        elif cell_g <= 4:
            f_pill, pxp, pyp, off = get_font(12, bold=True), 6, 3, 6
        else:
            f_pill, pxp, pyp, off = get_font(9, bold=True), 4, 2, 4
        b = draw.textbbox((0, 0), label, font=f_pill)
        pw, ph = (b[2] - b[0]) + pxp * 2, (b[3] - b[1]) + pyp * 2
        if pw < (x1 - x0) - 4:
            draw.rounded_rectangle(
                [x0 + off, y0 + off, x0 + off + pw, y0 + off + ph],
                radius=3 if cell_g >= 8 else 4,
                fill=COL_PILL_BG,
                outline=COL_PILL_BD,
            )
            draw.text((x0 + off + pxp, y0 + off + pyp - b[1]), label, fill=(240, 242, 246), font=f_pill)
    draw.rectangle([CARD_X, SAT_Y, CARD_X + LEFT_W, SAT_Y + LEFT_H], outline=COL_BORDER, width=2)

    # ---- TIER 3: Mini-Map + 2x3 Stat Cards ----------------------------------
    draw.rounded_rectangle([CARD_X, BOT_Y, CARD_X + CARD_W, BOT_Y + BOT_H], radius=10,
                           fill=COL_PANEL, outline=COL_BORDER)
    mw, mh = 356, BOT_H - 24
    canvas.paste(
        render_minimap(mw, mh, provs, stats.get("visited", []), map_points, country=country),
        (CARD_X + 14, BOT_Y + 12),
    )

    gx = CARD_X + 14 + mw + 16
    gw = CARD_W - (gx - CARD_X) - 16
    gy, gh = BOT_Y + 16, BOT_H - 32
    gap = 10
    bw = (gw - gap * 2) // 3
    bh = (gh - gap) // 2

    alt = stats.get("altitude")
    total_reg = _total_regions(country)
    cards = [
        (f"{iou_pct:.1f}%", "IOU SCORE"),
        (f"{alt:.0f} m" if alt is not None else "-", "MEAN ALTITUDE"),
        (f"{stats['km']:,.0f}", "KM TRAVELLED"),
        (f"{frame_idx:,}", "FRAME"),
        (f"{stats['photos']:,}", "PLACES"),
        (f"{stats['provinces_visited']} / {total_reg}", "PROVINCES" if country.upper() == "VNM" else "REGIONS"),
    ]
    f_val, f_lbl = get_font(22, bold=True), get_font(10, bold=True)
    for i, (val, lbl) in enumerate(cards):
        r, c = divmod(i, 3)
        bx, by = gx + c * (bw + gap), gy + r * (bh + gap)
        draw.rounded_rectangle([bx, by, bx + bw, by + bh], radius=6, fill=COL_TILE_BG, outline=COL_TILE_BD)
        draw.text((bx + (bw - _text_w(draw, val, f_val)) // 2, by + int(bh * 0.24)), val, fill="white", font=f_val)
        draw.text((bx + (bw - _text_w(draw, lbl, f_lbl)) // 2, by + int(bh * 0.66)), lbl, fill=COL_TEXT_DIM, font=f_lbl)

    f_foot = get_font(14)
    draw.text(((CANVAS_W - _text_w(draw, footer_text, f_foot)) // 2, BOT_Y + BOT_H + 18),
              footer_text, fill=(95, 102, 114), font=f_foot)

    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        canvas.save(output_path, optimize=True)
        return output_path
    return canvas


# --------------------------------------------------------------------------- #
# Horizontal video composer (terrain left, monitor/map/stats right)
# --------------------------------------------------------------------------- #
def _compose_frame_horizontal(
    output_path, satellite_rgb, silhouette_bin, matched_mask, tile_rects,
    match_pct, iou_pct, provs_ordered, map_points, stats, frame_idx,
    subtitle_text, footer_text, title="", country="WORLD", countries=None,
):
    """Render a 1920x1080 horizontal composition without changing tile matching."""
    canvas = Image.new("RGB", (HORIZONTAL_CANVAS_W, HORIZONTAL_CANVAS_H), COL_BG)
    draw = ImageDraw.Draw(canvas)

    left_x, left_y = 36, 142
    left_w, left_h = HORIZONTAL_LEFT_W, HORIZONTAL_LEFT_H
    right_x, right_w = 1220, 664
    inner_x, inner_w = right_x + 18, right_w - 36

    heading = title.strip() or VIDEO_BRAND_TITLE
    f_heading = get_font(42, bold=True)
    while _text_w(draw, heading, f_heading) > left_w and f_heading.size > 28:
        f_heading = get_font(f_heading.size - 2, bold=True)
    draw.text((left_x, 42), heading, fill="white", font=f_heading)
    draw.text((left_x + 2, 96), VIDEO_SUBHEADING, fill=COL_TEXT_DIM, font=get_font(14, bold=True))
    draw.text((left_x + left_w, 105), subtitle_text, fill=COL_TEXT_DIM, font=get_font(13), anchor="ra")

    sat = Image.fromarray(satellite_rgb)
    if sat.size != (left_w, left_h):
        sat = sat.resize((left_w, left_h), Image.Resampling.LANCZOS)
    canvas.paste(sat, (left_x, left_y))

    for rx_f, ry_f, rw_f, rh_f, cell_g, label in tile_rects:
        x0 = left_x + int(round(rx_f * left_w))
        y0 = left_y + int(round(ry_f * left_h))
        x1 = left_x + int(round((rx_f + rw_f) * left_w))
        y1 = left_y + int(round((ry_f + rh_f) * left_h))
        draw.rectangle([x0, y0, x1, y1], outline=COL_GRID, width=1 if cell_g >= 8 else 2)
        if cell_g >= 8 and label in ("East Sea", "Ocean"):
            continue
        if cell_g <= 2:
            f_pill, pxp, pyp, off = get_font(16, bold=True), 8, 5, 8
        elif cell_g <= 4:
            f_pill, pxp, pyp, off = get_font(12, bold=True), 6, 3, 6
        else:
            f_pill, pxp, pyp, off = get_font(9, bold=True), 4, 2, 4
        bounds = draw.textbbox((0, 0), str(label), font=f_pill)
        pill_w = (bounds[2] - bounds[0]) + pxp * 2
        pill_h = (bounds[3] - bounds[1]) + pyp * 2
        if pill_w < (x1 - x0) - 4 and pill_h < (y1 - y0) - 4:
            draw.rounded_rectangle(
                [x0 + off, y0 + off, x0 + off + pill_w, y0 + off + pill_h],
                radius=3 if cell_g >= 8 else 4, fill=COL_PILL_BG, outline=COL_PILL_BD,
            )
            draw.text((x0 + off + pxp, y0 + off + pyp - bounds[1]), str(label),
                      fill=(240, 242, 246), font=f_pill)
    draw.rectangle([left_x, left_y, left_x + left_w, left_y + left_h], outline=COL_BORDER, width=2)

    # Header and match summary on the right.
    header_y = 34
    draw.rounded_rectangle([right_x, header_y, right_x + right_w, 142], radius=10,
                           fill=COL_PANEL, outline=COL_BORDER)
    regions = provs_ordered or ["Ocean"]
    region_label = regions[0]
    if len(regions) > 1:
        region_label += f"  + {len(regions) - 1} more"
    f_region = get_font(23, bold=True)
    while len(region_label) > 16 and _text_w(draw, region_label, f_region) > 400:
        region_label = region_label[:-1]
    if region_label != (regions[0] + (f"  + {len(regions) - 1} more" if len(regions) > 1 else "")):
        region_label = region_label.rstrip() + "…"
    draw.text((inner_x + 8, 54), region_label, fill="white", font=f_region)
    draw.text((inner_x + 8, 94), subtitle_text, fill=COL_TEXT_DIM, font=get_font(13))
    match_text = f"{match_pct:.1f}%"
    f_match = get_font(46, bold=True)
    draw.text((right_x + right_w - 24, 48), match_text, fill="white", font=f_match, anchor="ra")
    draw.text((right_x + right_w - 26, 102), "MATCH", fill=COL_TEXT_DIM, font=get_font(12, bold=True), anchor="ra")

    # Original silhouette and discrepancy previews.
    thumb_y, thumb_h = 160, 176
    gap = 16
    thumb_w = (inner_w - gap) // 2
    orig = Image.fromarray((silhouette_bin > 0).astype(np.uint8) * 255).convert("RGB")
    miss = Image.fromarray(_make_miss_preview(silhouette_bin, matched_mask))
    for x, img, label in ((inner_x, orig, "SOURCE SILHOUETTE"), (inner_x + thumb_w + gap, miss, "MATCH DIFFERENCE")):
        draw.rounded_rectangle([x, thumb_y, x + thumb_w, thumb_y + thumb_h], radius=8,
                               fill=COL_PANEL, outline=COL_BORDER)
        img = ImageOps.contain(img, (thumb_w - 16, thumb_h - 40), method=Image.Resampling.LANCZOS)
        paste_x = x + (thumb_w - img.width) // 2
        paste_y = thumb_y + 8 + ((thumb_h - 40) - img.height) // 2
        canvas.paste(img, (paste_x, paste_y))
        draw.text((x + 10, thumb_y + thumb_h - 24), label, fill=COL_TEXT_DIM, font=get_font(10, bold=True))

    # World map is deliberately the original green land palette, with red location pins.
    map_y, map_h = 352, 326
    draw.rounded_rectangle([right_x, map_y, right_x + right_w, map_y + map_h], radius=10,
                           fill=COL_PANEL, outline=COL_BORDER)
    map_img, map_caption = render_horizontal_map(
        inner_w - 20, map_h - 42, map_points, country=country, countries=countries
    )
    canvas.paste(map_img, (inner_x + 10, map_y + 30))
    draw.text((inner_x + 10, map_y + 10), map_caption, fill=COL_TEXT_DIM, font=get_font(11, bold=True))

    # Six familiar statistics, arranged in a compact 3 x 2 block.
    stats_y, stats_h = 694, 294
    draw.rounded_rectangle([right_x, stats_y, right_x + right_w, stats_y + stats_h], radius=10,
                           fill=COL_PANEL, outline=COL_BORDER)
    total_reg = int(stats.get("total_regions") or _total_regions(country))
    region_stat_label = stats.get("region_stat_label") or ("COUNTRIES" if country.upper() == "WORLD" else "REGIONS")
    altitude = stats.get("altitude")
    cards = [
        (f"{iou_pct:.1f}%", "IOU SCORE"),
        (f"{altitude:.0f} m" if altitude is not None else "-", "MEAN ALTITUDE"),
        (f"{stats.get('km', 0):,.0f}", "KM TRAVELLED"),
        (f"{frame_idx:,}", "FRAME"),
        (f"{stats.get('photos', 0):,}", "PLACES"),
        (f"{stats.get('provinces_visited', 0)} / {total_reg}", region_stat_label),
    ]
    pad, card_gap = 14, 10
    card_w = (right_w - pad * 2 - card_gap * 2) // 3
    card_h = (stats_h - pad * 2 - card_gap) // 2
    for i, (value, label) in enumerate(cards):
        row, col = divmod(i, 3)
        x = right_x + pad + col * (card_w + card_gap)
        y = stats_y + pad + row * (card_h + card_gap)
        draw.rounded_rectangle([x, y, x + card_w, y + card_h], radius=7,
                               fill=COL_TILE_BG, outline=COL_TILE_BD)
        value_font = get_font(24, bold=True)
        if _text_w(draw, value, value_font) > card_w - 14:
            value_font = get_font(18, bold=True)
        draw.text((x + card_w / 2, y + card_h * 0.30), value, fill="white", font=value_font, anchor="mm")
        draw.text((x + card_w / 2, y + card_h * 0.70), label, fill=COL_TEXT_DIM,
                  font=get_font(9, bold=True), anchor="mm")

    draw.text((left_x, 1030), footer_text, fill=(95, 102, 114), font=get_font(12))
    draw.text((right_x + right_w, 1030), f"FRAME {frame_idx:,}", fill=COL_TEXT_DIM,
              font=get_font(12, bold=True), anchor="ra")
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        canvas.save(output_path, optimize=True)
        return output_path
    return canvas


# --------------------------------------------------------------------------- #
# Public renderers (single-region mode + adaptive Quadtree/grid mode)
# --------------------------------------------------------------------------- #
def tile_labels(match):
    """Region with largest overlap for each 2x2 quadrant, or 'East Sea'."""
    h, w = match["sil_shape"]
    rects = [(0, 0, w / 2, h / 2), (w / 2, 0, w, h / 2), (0, h / 2, w / 2, h), (w / 2, h / 2, w, h)]
    return [(provinces_in_polygon(sil_rect_to_polygon(match, r)) or ["East Sea"])[0] for r in rects]


def render_final_frame(output_path, satellite_rgb, silhouette_bin, matched_mask, match, stats,
                       frame_idx, title="", country="VNM", layout="vertical"):
    """Render single-region Sentinel-2 match frame."""
    sub = f"{match['center_lat']:.4f}N  {match['center_lon']:.4f}E  ·  {match['width_km']:.1f} km wide"
    foot = "ESA WorldCover 10m + Sentinel-2 L2A"
    lbls = tile_labels(match)
    rects = [(c / 2, r / 2, 0.5, 0.5, 2, lbls[r * 2 + c]) for r in range(2) for c in range(2)]
    iou_pct = match["iou"] * 100.0
    composer = _compose_frame_horizontal if layout == "horizontal" else _compose_frame
    return composer(
        output_path=output_path,
        satellite_rgb=satellite_rgb,
        silhouette_bin=silhouette_bin,
        matched_mask=matched_mask,
        tile_rects=rects,
        match_pct=iou_pct,
        iou_pct=iou_pct,
        provs_ordered=match.get("provinces") or ["East Sea"],
        map_points=[(match["center_lat"], match["center_lon"])],
        stats=stats,
        frame_idx=frame_idx,
        subtitle_text=sub,
        footer_text=foot,
        title=title,
        country=country,
    )


def render_tile_grid_frame(output_path, satellite_rgb, silhouette_bin, grid_match, stats,
                           frame_idx, title="", country="VNM", layout="vertical", countries=None):
    """Render uniform 2x2/4x4 or adaptive Quadtree (2x2->4x4->8x8) match frame for any country."""
    tiles = grid_match["tiles"]
    G_default = grid_match["grid_size"]
    rects = []
    for t in tiles:
        g = t.get("grid_size", G_default)
        rx = t.get("rx", t["col"] / g)
        ry = t.get("ry", t["row"] / g)
        rw = t.get("rw", 1.0 / g)
        rh = t.get("rh", 1.0 / g)
        rects.append((rx, ry, rw, rh, g, t["province"]))

    sea_set = {"East Sea", "Ocean"}
    prov_counts = Counter(t["province"] for t in tiles if t["province"] not in sea_set)
    provs_ordered = [p for p, _ in prov_counts.most_common()] or [("East Sea" if country.upper() == "VNM" else "Ocean")]
    map_points = [(t["lat"], t["lon"]) for t in tiles if t["province"] not in sea_set]
    if not map_points:
        map_points = [(tiles[0]["lat"], tiles[0]["lon"])]
    sub = f"Quadtree ({len(tiles)} tiles, max {G_default}x{G_default})" if grid_match.get("is_quadtree") else f"{G_default}x{G_default} grid"
    foot = "ESA WorldCover 2021 + Esri World Imagery + GADM"
    composer = _compose_frame_horizontal if layout == "horizontal" else _compose_frame
    render_kwargs = dict(
        output_path=output_path,
        satellite_rgb=satellite_rgb,
        silhouette_bin=silhouette_bin,
        matched_mask=grid_match["matched_mask"],
        tile_rects=rects,
        match_pct=grid_match["accuracy"] * 100.0,
        iou_pct=grid_match["iou"] * 100.0,
        provs_ordered=provs_ordered,
        map_points=map_points,
        stats=stats,
        frame_idx=frame_idx,
        subtitle_text=sub,
        footer_text=foot,
        title=title,
        country=country,
    )
    if layout == "horizontal":
        render_kwargs["countries"] = countries or [country]
    return composer(**render_kwargs)
