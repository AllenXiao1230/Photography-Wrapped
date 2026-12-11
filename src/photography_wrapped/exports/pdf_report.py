"""Phase 7 Traditional Chinese A4 PDF Annual Report generator (Master Plan §13.2).

Renders all 9 chapters strictly from the Phase 4 SQLite analytics snapshot + cached thumbnails,
using macOS Traditional Chinese typography and offline headless Chromium print-to-PDF.
"""

from __future__ import annotations

import base64
import html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from photography_wrapped.db import assert_path_outside_sources, atomic_move_file
from photography_wrapped.exports.export_runs import record_export_run
from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.media.thumbnails import (
    DEFAULT_CACHE_DIR,
    generate_asset_thumbnail,
    get_cached_thumbnail_path,
)

CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


class PdfRenderError(RuntimeError):
    """Raised when PDF rendering fails or produces an invalid PDF."""


def find_headless_browser() -> str | None:
    """Locate an offline-capable Chromium-family browser for print-to-PDF."""
    for path in CHROME_CANDIDATES:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    for name in ("google-chrome", "chromium", "chromium-browser"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _fmt_bytes(num_bytes: int) -> str:
    val = float(num_bytes or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{int(val)} B" if unit == "B" else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"


def _fmt_pct(rate: float | None) -> str:
    if rate is None:
        return "N/A"
    return f"{rate * 100:.1f}%"


def _svg_monthly_bar_chart(monthly: list[dict[str, Any]]) -> str:
    if not monthly:
        return '<p class="muted">尚無可信拍攝時間資料。</p>'
    width = 640
    height = 190
    pad_left = 24
    pad_bottom = 28
    pad_top = 22
    chart_h = height - pad_bottom - pad_top
    bar_gap = 8
    n = len(monthly)
    bar_w = max(14, (width - pad_left * 2 - bar_gap * (n - 1)) / max(1, n))
    max_val = max(1, max(int(m["unique_assets"]) for m in monthly))

    bars: list[str] = []
    for idx, m in enumerate(monthly):
        val = int(m["unique_assets"])
        bh = max(2.0, (val / max_val) * chart_h) if val > 0 else 2.0
        x = pad_left + idx * (bar_w + bar_gap)
        y = pad_top + (chart_h - bh)
        label = str(m["month"])[-2:] + "月"
        color = "#d97706" if val > 0 else "#d1d5db"
        bars.append(
            f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w:.1f}" height="{bh:.1f}" rx="3" fill="{color}" />'
            f'<text x="{x + bar_w / 2:.1f}" y="{y - 5:.1f}" text-anchor="middle" font-size="9" fill="#374151">{val}</text>'
            f'<text x="{x + bar_w / 2:.1f}" y="{height - 8}" text-anchor="middle" font-size="9" fill="#6b7280">{html.escape(label)}</text>'
        )

    return (
        f'<svg viewBox="0 0 {width} {height}" width="100%" xmlns="http://www.w3.org/2000/svg">'
        + "".join(bars)
        + "</svg>"
    )


def _html_hbar_table(rows: list[tuple[str, int]], *, empty_text: str = "尚無資料") -> str:
    if not rows:
        return f'<p class="muted">{html.escape(empty_text)}</p>'
    max_v = max(1, max(v for _, v in rows))
    items = []
    for label, val in rows[:10]:
        pct = min(100.0, (val / max_v) * 100.0)
        items.append(
            f'<div class="hbar-row">'
            f'<div class="hbar-lbl">{html.escape(label)}</div>'
            f'<div class="hbar-track"><div class="hbar-fill" style="width:{pct:.1f}%"></div></div>'
            f'<div class="hbar-num">{val}</div>'
            f"</div>"
        )
    return "".join(items)


def _embed_image_data_uri(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    raw = path.read_bytes()
    b64 = base64.b64encode(raw).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def render_pdf_report_html(
    snapshot: dict[str, Any],
    *,
    title: str | None = None,
    closing_note: str | None = None,
    image_data_uris: dict[int, str] | None = None,
) -> str:
    """Render the 9-chapter Traditional Chinese A4 print HTML document."""
    year = snapshot.get("year")
    report_title = title or (f"Photography Wrapped {year} 年度攝影報告" if year else "Photography Wrapped 年度攝影報告")
    ov = snapshot["overview"]
    tl = snapshot["timeline"]
    eq = snapshot["equipment"]
    loc = snapshot["locations"]
    sw = snapshot.get("selected_works", {"collections_count": 0, "curated_unique_assets": 0, "collections": []})
    dq = snapshot["data_quality"]
    cls = snapshot["classification"]
    uris = image_data_uris or {}

    # Cover image
    cover_uri = None
    for col in sw.get("collections", []):
        if col.get("cover_asset_id") and int(col["cover_asset_id"]) in uris:
            cover_uri = uris[int(col["cover_asset_id"])]
            break
    cover_img_html = (
        f'<div class="cover-photo"><img src="{cover_uri}" alt="Cover" /></div>'
        if cover_uri
        else '<div class="cover-placeholder">年度精選封面（尚未指定精選封面照片）</div>'
    )

    # Selected works (respecting include_in_pdf and hide_location)
    selected_cards: list[str] = []
    for col in sw.get("collections", []):
        pdf_items = [it for it in col.get("items", []) if it.get("include_in_pdf", True)]
        if not pdf_items:
            continue
        cards_html = []
        for it in pdf_items:
            aid = int(it["asset_id"])
            img_uri = uris.get(aid)
            img_tag = (
                f'<img src="{img_uri}" alt="{html.escape(it.get("title") or "")}" />'
                if img_uri
                else f'<div class="no-img">Asset #{aid} ({html.escape(str(it.get("file_format", "")))})</div>'
            )
            loc_piece = f" · {html.escape(str(it['display_location']))}" if it.get("display_location") else ""
            gear_piece = " ".join(x for x in [it.get("camera_model"), it.get("lens_model")] if x)
            cards_html.append(
                f'<div class="work-card">'
                f'<div class="work-img">{img_tag}</div>'
                f'<div class="work-meta">'
                f'<div class="work-title">{html.escape(it.get("title") or f"Asset #{aid}")}</div>'
                f'<div class="muted">{html.escape(str(it.get("display_date") or ""))}{loc_piece}</div>'
                f'<div class="work-cap">{html.escape(str(it.get("caption") or ""))}</div>'
                f'<div class="muted">{html.escape(gear_piece)}</div>'
                f"</div></div>"
            )
        selected_cards.append(
            f'<h3>{html.escape(col["title"])}</h3>'
            f'<p class="muted">{html.escape(col.get("description") or "")}</p>'
            f'<div class="works-grid">{"".join(cards_html)}</div>'
        )
    selected_section_html = (
        "".join(selected_cards)
        if selected_cards
        else '<p class="muted">目前尚未建立納入 PDF 的年度精選作品。</p>'
    )

    # Places table
    if loc.get("clusters"):
        places_rows = "".join(
            f"<tr><td>{html.escape(c['cluster_id'])}</td>"
            f"<td>{c['coarse_latitude']}</td><td>{c['coarse_longitude']}</td>"
            f"<td>{c['unique_assets']}</td><td>{c['photos']} / {c['videos']}</td>"
            f"<td>{html.escape(str(c.get('first_date') or '-'))} ~ {html.escape(str(c.get('last_date') or '-'))}</td></tr>"
            for c in loc["clusters"][:20]
        )
        places_table_html = (
            "<table><thead><tr><th>聚集區</th><th>粗略緯度</th><th>粗略經度</th>"
            "<th>唯一素材</th><th>照片 / 影片</th><th>日期範圍</th></tr></thead>"
            f"<tbody>{places_rows}</tbody></table>"
        )
    else:
        places_table_html = '<p class="muted">目前尚無可顯示的粗粒度 GPS 資料。</p>'

    methodology_li = "".join(f"<li>{html.escape(n)}</li>" for n in dq.get("methodology_notes", []))
    dp = tl.get("by_day_part", {})
    closing_text = closing_note or "感謝這一年的每一次快門與凝視。所有原始照片與影片皆保持完整唯讀保存，統計資料均可追溯至本機 SQLite 索引。"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<title>{html.escape(report_title)}</title>
<style>
  @page {{ size: A4 portrait; margin: 16mm 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; color: #111827; background: #ffffff;
    font-family: "PingFang TC", "STHeiti", "Hiragino Sans CNS", "Noto Sans TC", -apple-system, sans-serif;
    font-size: 10.5pt; line-height: 1.55;
  }}
  .page-break {{ page-break-before: always; break-before: page; }}
  .cover {{
    min-height: 245mm; display: flex; flex-direction: column; justify-content: space-between;
    border: 1.5pt solid #1f2937; border-radius: 10pt; padding: 22mm 16mm;
  }}
  .cover-tag {{ color: #b45309; font-weight: 700; letter-spacing: 0.08em; font-size: 9.5pt; }}
  .cover h1 {{ font-size: 28pt; line-height: 1.2; margin: 10pt 0 8pt; color: #111827; }}
  .cover-photo {{ margin: 14pt 0; max-height: 120mm; overflow: hidden; border-radius: 6pt; border: 1pt solid #e5e7eb; }}
  .cover-photo img {{ width: 100%; height: 115mm; object-fit: cover; display: block; }}
  .cover-placeholder {{ height: 90mm; border: 1pt dashed #cbd5e1; border-radius: 6pt; display: flex; align-items: center; justify-content: center; color: #64748b; margin: 16pt 0; }}
  h2 {{ font-size: 16pt; color: #111827; border-bottom: 1.5pt solid #d97706; padding-bottom: 4pt; margin: 0 0 12pt; }}
  h3 {{ font-size: 12pt; color: #1f2937; margin: 14pt 0 6pt; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8pt; margin-bottom: 14pt; }}
  .kpi {{ border: 1pt solid #e5e7eb; border-radius: 6pt; padding: 8pt 10pt; background: #f9fafb; break-inside: avoid; }}
  .kpi-lbl {{ font-size: 8.5pt; color: #6b7280; }}
  .kpi-val {{ font-size: 15pt; font-weight: 700; margin-top: 2pt; }}
  .kpi-sub {{ font-size: 8pt; color: #6b7280; margin-top: 2pt; }}
  .two-col {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12pt; }}
  .box {{ border: 1pt solid #e5e7eb; border-radius: 6pt; padding: 10pt 12pt; margin-bottom: 10pt; break-inside: avoid; }}
  .hbar-row {{ display: grid; grid-template-columns: 110pt 1fr 34pt; gap: 6pt; align-items: center; margin: 4pt 0; font-size: 9pt; }}
  .hbar-lbl {{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
  .hbar-track {{ height: 7pt; background: #e5e7eb; border-radius: 4pt; overflow: hidden; }}
  .hbar-fill {{ height: 100%; background: #0284c7; }}
  .hbar-num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 9pt; margin-top: 6pt; }}
  th, td {{ border-bottom: 0.75pt solid #e5e7eb; padding: 5pt 6pt; text-align: left; }}
  th {{ background: #f3f4f6; color: #374151; font-weight: 600; }}
  .works-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10pt; margin-top: 8pt; }}
  .work-card {{ border: 1pt solid #e5e7eb; border-radius: 6pt; overflow: hidden; break-inside: avoid; }}
  .work-img {{ height: 55mm; background: #f3f4f6; overflow: hidden; }}
  .work-img img {{ width: 100%; height: 100%; object-fit: cover; display: block; }}
  .no-img {{ height: 100%; display: flex; align-items: center; justify-content: center; color: #6b7280; font-size: 9pt; }}
  .work-meta {{ padding: 8pt; font-size: 9pt; }}
  .work-title {{ font-weight: 700; font-size: 10pt; }}
  .work-cap {{ margin: 4pt 0; }}
  .muted {{ color: #6b7280; font-size: 8.5pt; }}
  .notice {{ padding: 8pt 10pt; background: #eff6ff; border-left: 3pt solid #2563eb; font-size: 9pt; margin-bottom: 10pt; }}
  .closing {{ border: 1pt solid #d97706; border-radius: 8pt; padding: 16pt; background: #fffbeb; white-space: pre-wrap; }}
</style>
</head>
<body>

<!-- 1. 封面 -->
<div class="cover">
  <div>
    <div class="cover-tag">PHOTOGRAPHY WRAPPED · LOCAL-FIRST ARCHIVE REPORT</div>
    <h1>{html.escape(report_title)}</h1>
    <p class="muted">單一 SQLite 索引驅動 · 原始素材唯讀保護 · 繁體中文可列印版本</p>
  </div>
  {cover_img_html}
  <div class="muted">
    統計年份：{html.escape(str(year or "全部年份"))} ｜ 資料庫版本：Schema v{snapshot["db_schema_version"]} ｜
    快照校驗碼：{html.escape(snapshot["content_sha256"][:16])} ｜ 產生時間：{html.escape(snapshot["generated_at"])}
  </div>
</div>

<!-- 2. 年度總覽 -->
<div class="page-break">
  <h2>二、年度總覽（Overview）</h2>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">唯一素材數</div><div class="kpi-val">{ov["unique_assets"]}</div><div class="kpi-sub">SHA-256 精確去重</div></div>
    <div class="kpi"><div class="kpi-lbl">實體檔案數</div><div class="kpi-val">{ov["physical_files"]}</div><div class="kpi-sub">失蹤紀錄 {ov["missing_file_locations"]}</div></div>
    <div class="kpi"><div class="kpi-lbl">唯一總容量</div><div class="kpi-val">{_fmt_bytes(ov["unique_bytes"])}</div><div class="kpi-sub">實體總量 {_fmt_bytes(ov["physical_bytes"])}</div></div>
    <div class="kpi"><div class="kpi-lbl">精確重複多餘副本</div><div class="kpi-val">{ov["exact_duplicate_extra_files"]}</div><div class="kpi-sub">理論節省 {_fmt_bytes(ov["exact_duplicate_theoretical_savings_bytes"])}</div></div>
  </div>
  <div class="two-col">
    <div class="box">
      <h3>媒體類型（唯一素材）</h3>
      {_html_hbar_table([(k, int(v["unique_assets"])) for k, v in snapshot.get("by_media_type", {}).items()])}
    </div>
    <div class="box">
      <h3>原始檔／成品／未分類（不含 Sidecar）</h3>
      {_html_hbar_table([
          ("已確認原始檔", int(cls["confirmed_original"]["unique_assets"])),
          ("已確認成品", int(cls["confirmed_edited"]["unique_assets"])),
          ("可能後製候選", int(cls["possibly_edited"]["unique_assets"])),
          ("未分類 JPEG", int(cls["jpeg_unclassified"]["unique_assets"])),
          ("其他未分類", int(cls["unclassified"]["unique_assets"])),
      ])}
    </div>
  </div>
</div>

<!-- 3. 年度時間軸 -->
<div class="page-break">
  <h2>三、年度時間軸（Timeline）</h2>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">納入時間軸素材</div><div class="kpi-val">{tl["trusted_assets_included"]}</div><div class="kpi-sub">僅含可信拍攝時間</div></div>
    <div class="kpi"><div class="kpi-lbl">活躍拍攝天數</div><div class="kpi-val">{tl["active_shooting_days"]}</div><div class="kpi-sub">不重複拍攝日</div></div>
    <div class="kpi"><div class="kpi-lbl">最密集月份</div><div class="kpi-val">{html.escape(tl["busiest_month"]["month"] if tl.get("busiest_month") else "N/A")}</div><div class="kpi-sub">{tl["busiest_month"]["unique_assets"] if tl.get("busiest_month") else 0} 筆素材</div></div>
    <div class="kpi"><div class="kpi-lbl">最長連續拍攝日</div><div class="kpi-val">{tl["longest_streak"]["days"]} 天</div><div class="kpi-sub">{html.escape(str(tl["longest_streak"].get("start_date") or "-"))} ~ {html.escape(str(tl["longest_streak"].get("end_date") or "-"))}</div></div>
  </div>
  <div class="box">
    <h3>每月拍攝量分佈（唯一照片與影片）</h3>
    {_svg_monthly_bar_chart(tl.get("monthly", []))}
  </div>
  <p class="muted">註：缺乏可信 EXIF／FFprobe／Takeout 拍攝時間的素材共 {tl["timestamp_basis"]["missing_capture_time"]} 筆，未納入主要時間軸。</p>
</div>

<!-- 4. 相機與鏡頭分析 -->
<div class="page-break">
  <h2>四、相機與鏡頭分析（Camera &amp; Lens）</h2>
  <div class="notice">
    Metadata 覆蓋率（共 {eq["photos_analyzed"]} 張唯一照片）：
    機身 {_fmt_pct(eq["metadata_coverage"]["camera"]["rate"])} ｜
    鏡頭 {_fmt_pct(eq["metadata_coverage"]["lens"]["rate"])} ｜
    焦距 {_fmt_pct(eq["metadata_coverage"]["focal_length"]["rate"])} ｜
    光圈 {_fmt_pct(eq["metadata_coverage"]["aperture"]["rate"])} ｜
    快門 {_fmt_pct(eq["metadata_coverage"]["shutter_speed"]["rate"])} ｜
    ISO {_fmt_pct(eq["metadata_coverage"]["iso"]["rate"])}
  </div>
  <div class="two-col">
    <div class="box">
      <h3>機身統計（唯一照片）</h3>
      {_html_hbar_table([(f"{c['camera_make']} {c['camera_model']}", int(c["unique_photos"])) for c in eq.get("cameras", [])])}
    </div>
    <div class="box">
      <h3>鏡頭統計（唯一照片）</h3>
      {_html_hbar_table([(str(l["lens_model"]), int(l["unique_photos"])) for l in eq.get("lenses", [])])}
    </div>
  </div>
  <div class="two-col">
    <div class="box">
      <h3>焦距分佈</h3>
      {_html_hbar_table([(b["bucket"], int(b["unique_photos"])) for b in eq.get("focal_length", {}).get("buckets", [])])}
    </div>
    <div class="box">
      <h3>RAW 與 JPEG 比例</h3>
      <p>RAW 唯一照片：{eq["raw_vs_jpeg"]["raw_unique"]}（實體 {eq["raw_vs_jpeg"]["raw_physical"]}）</p>
      <p>JPEG 唯一照片：{eq["raw_vs_jpeg"]["jpeg_unique"]}（實體 {eq["raw_vs_jpeg"]["jpeg_physical"]}）</p>
      <p>影片總數：{eq["videos"]["total_unique"]} 支（總時長 {eq["videos"]["total_duration_seconds"]} 秒）</p>
    </div>
  </div>
</div>

<!-- 5. 拍攝習慣 -->
<div class="page-break">
  <h2>五、拍攝習慣與曝光參數（Shooting Habits）</h2>
  <div class="two-col">
    <div class="box">
      <h3>星期拍攝分佈</h3>
      {_html_hbar_table([(w["weekday"], int(w["unique_assets"])) for w in tl.get("by_weekday", [])])}
    </div>
    <div class="box">
      <h3>一日拍攝時段（樣本數 {tl["hour_of_day_sample_size"]}）</h3>
      {_html_hbar_table([
          ("深夜 (00-05)", int(dp.get("night_00_05", 0))),
          ("上午 (06-11)", int(dp.get("morning_06_11", 0))),
          ("下午 (12-17)", int(dp.get("afternoon_12_17", 0))),
          ("晚間 (18-23)", int(dp.get("evening_18_23", 0))),
      ])}
    </div>
    <div class="box">
      <h3>光圈分佈</h3>
      {_html_hbar_table([(b["bucket"], int(b["unique_photos"])) for b in eq.get("aperture_buckets", [])])}
    </div>
    <div class="box">
      <h3>ISO 分佈</h3>
      {_html_hbar_table([(b["bucket"], int(b["unique_photos"])) for b in eq.get("iso_buckets", [])])}
    </div>
  </div>
</div>

<!-- 6. 地點分析（粗粒度） -->
<div class="page-break">
  <h2>六、地點分析（粗粒度隱私保護）</h2>
  <div class="notice">
    隱私聲明：本報告預設僅呈現約 {loc["privacy"]["approximate_radius_km"]} km 粗粒度網格（{loc["privacy"]["coarse_grid_precision_deg"]}°），絕不公開精確 GPS 座標與相機序號，且已排除使用者標記隱藏的 {loc["gps_hidden_by_user"]} 筆素材。
  </div>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">可顯示 GPS 素材</div><div class="kpi-val">{loc["gps_visible_assets"]}</div><div class="kpi-sub">覆蓋率 {_fmt_pct(loc["gps_coverage_rate"])}</div></div>
    <div class="kpi"><div class="kpi-lbl">使用者隱藏 GPS</div><div class="kpi-val">{loc["gps_hidden_by_user"]}</div><div class="kpi-sub">user_overrides.hide_gps</div></div>
    <div class="kpi"><div class="kpi-lbl">粗粒度聚集區</div><div class="kpi-val">{loc["clusters_count"]}</div><div class="kpi-sub">離線網格統計</div></div>
    <div class="kpi"><div class="kpi-lbl">反向地理編碼</div><div class="kpi-val">關閉</div><div class="kpi-sub">不傳送第三方服務</div></div>
  </div>
  {places_table_html}
</div>

<!-- 7. 年度精選作品 -->
<div class="page-break">
  <h2>七、年度精選作品（Selected Works）</h2>
  {selected_section_html}
</div>

<!-- 8. 資料品質與未分類說明 -->
<div class="page-break">
  <h2>八、資料品質與統計口徑說明（Data Quality）</h2>
  <div class="kpi-grid">
    <div class="kpi"><div class="kpi-lbl">未分類唯一素材</div><div class="kpi-val">{dq["unclassified_unique_assets"]}</div><div class="kpi-sub">未分類率 {_fmt_pct(dq["unclassified_rate"])}</div></div>
    <div class="kpi"><div class="kpi-lbl">未分類 JPEG</div><div class="kpi-val">{dq["jpeg_unclassified_unique_assets"]}</div><div class="kpi-sub">保守政策不猜測</div></div>
    <div class="kpi"><div class="kpi-lbl">相片 Metadata 正常率</div><div class="kpi-val">{_fmt_pct(dq["photo_metadata_ok_rate"])}</div><div class="kpi-sub">可重試錯誤 {dq["retryable_photo_metadata_errors"]}</div></div>
    <div class="kpi"><div class="kpi-lbl">影片 Metadata 正常率</div><div class="kpi-val">{_fmt_pct(dq["video_metadata_ok_rate"])}</div><div class="kpi-sub">可重試錯誤 {dq["retryable_video_metadata_errors"]}</div></div>
  </div>
  <div class="box">
    <h3>方法論與隱私原則</h3>
    <ul>{methodology_li}</ul>
  </div>
</div>

<!-- 9. 使用者自訂結語 -->
<div class="page-break">
  <h2>九、年度結語</h2>
  <div class="closing">{html.escape(closing_text)}</div>
</div>

</body>
</html>
"""


def verify_pdf_integrity(pdf_path: Path) -> tuple[bool, str]:
    """Check that generated PDF file exists, starts with %PDF-, and ends with %%EOF."""
    if not pdf_path.is_file():
        return False, "PDF file does not exist"
    size = pdf_path.stat().st_size
    if size < 500:
        return False, f"PDF file unexpectedly small ({size} bytes)"
    data = pdf_path.read_bytes()
    if not data.startswith(b"%PDF-"):
        return False, "Missing %PDF- header"
    if b"%%EOF" not in data[-1024:]:
        return False, "Missing %%EOF trailer"
    return True, f"ok ({size} bytes)"


def generate_pdf_report(
    db_path: Path,
    output_pdf_path: Path,
    *,
    year: int | None = None,
    title: str | None = None,
    closing_note: str | None = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    gps_grid_deg: float = 0.1,
    keep_html: bool = False,
    analytics_snapshot_id: int | None = None,
    snapshot_override: dict[str, Any] | None = None,
    privacy_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate the 9-chapter Traditional Chinese A4 PDF report and record an export_run."""
    resolved_db = Path(db_path).expanduser()
    out_pdf = assert_path_outside_sources(
        resolved_db, Path(output_pdf_path), label="PDF output path"
    )
    out_pdf.parent.mkdir(parents=True, exist_ok=True)

    browser = find_headless_browser()
    if not browser:
        raise PdfRenderError(
            "No headless Chromium/Chrome browser found for A4 Traditional Chinese PDF rendering."
        )

    snapshot = (
        snapshot_override
        if snapshot_override is not None
        else build_annual_analytics_snapshot(resolved_db, year=year, gps_grid_deg=gps_grid_deg)
    )

    # Prepare cached preview/thumbnail data URIs for cover + Selected Works
    image_uris: dict[int, str] = {}
    asset_ids: set[int] = set()
    for col in snapshot.get("selected_works", {}).get("collections", []):
        if col.get("cover_asset_id"):
            asset_ids.add(int(col["cover_asset_id"]))
        for it in col.get("items", []):
            if it.get("include_in_pdf", True):
                asset_ids.add(int(it["asset_id"]))

    for aid in sorted(asset_ids):
        cached = (
            get_cached_thumbnail_path(resolved_db, aid, variant="preview_1600")
            or get_cached_thumbnail_path(resolved_db, aid, variant="thumb_400")
            or get_cached_thumbnail_path(resolved_db, aid, variant="video_poster")
        )
        if cached is None:
            try:
                res = generate_asset_thumbnail(
                    resolved_db, aid, cache_dir=cache_dir, variant="thumb_400"
                )
                if res["status"] == "ok":
                    cached = Path(res["cache_path"])
            except Exception:
                cached = None
        uri = _embed_image_data_uri(cached)
        if uri:
            image_uris[aid] = uri

    html_doc = render_pdf_report_html(
        snapshot,
        title=title,
        closing_note=closing_note,
        image_data_uris=image_uris,
    )

    with tempfile.TemporaryDirectory(prefix="pw_pdf_") as td:
        tmp_dir = Path(td)
        html_file = tmp_dir / "report.html"
        tmp_pdf = tmp_dir / "report.pdf"
        html_file.write_text(html_doc, encoding="utf-8")

        if keep_html:
            out_pdf.with_suffix(".html").write_text(html_doc, encoding="utf-8")

        base_cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={tmp_pdf}",
            html_file.as_uri(),
        ]
        # Prefer Chromium WITH OS sandbox enabled; fall back to --no-sandbox only if restricted env blocks it.
        proc = subprocess.run(base_cmd, capture_output=True, text=True, timeout=90, check=False)
        if proc.returncode != 0 or not tmp_pdf.is_file():
            proc = subprocess.run(
                [base_cmd[0], "--no-sandbox", *base_cmd[1:]],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        if proc.returncode != 0 or not tmp_pdf.is_file():
            raise PdfRenderError(
                f"Headless browser PDF export failed (rc={proc.returncode}): {proc.stderr.strip()}"
            )

        ok, msg = verify_pdf_integrity(tmp_pdf)
        if not ok:
            raise PdfRenderError(f"Generated PDF failed integrity check: {msg}")

        atomic_move_file(tmp_pdf, out_pdf)

    eff_privacy = privacy_options or {
        "omit_exact_gps": True,
        "gps_grid_deg": gps_grid_deg,
        "omit_camera_serial": True,
        "omit_private_paths": True,
    }
    export_run_id = record_export_run(
        resolved_db,
        export_type="pdf_report",
        target_name=f"report_{year or 'all'}",
        output_path=out_pdf,
        analytics_sha256=snapshot["content_sha256"],
        analytics_snapshot_id=analytics_snapshot_id,
        privacy_options=eff_privacy,
        items_count=len(asset_ids),
        config={
            "year": year,
            "paper": "A4",
            "gps_grid_deg": gps_grid_deg,
            "images_embedded": len(image_uris),
        },
        status="completed",
    )

    return {
        "export_run_id": export_run_id,
        "pdf_path": str(out_pdf),
        "size_bytes": out_pdf.stat().st_size,
        "analytics_sha256": snapshot["content_sha256"],
        "images_embedded": len(image_uris),
        "integrity": "ok",
    }
