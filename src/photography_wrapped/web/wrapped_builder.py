"""Phase 6 Interactive Web Wrapped offline HTML/JSON bundle builder.

All pages render strictly from the unified Phase 4 SQLite analytics snapshot
— never rescanning source directories and never leaking raw GPS or serial numbers.
"""

from __future__ import annotations

import html
import json
import shutil
from pathlib import Path
from typing import Any

from photography_wrapped.db import assert_path_outside_sources
from photography_wrapped.exports.export_runs import record_export_run
from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.media.thumbnails import (
    DEFAULT_CACHE_DIR,
    generate_asset_thumbnail,
    get_cached_thumbnail_path,
)


def render_wrapped_html(
    snapshot: dict[str, Any],
    *,
    title: str | None = None,
    subtitle: str | None = None,
    thumb_url_map: dict[int, str] | None = None,
    is_live_server: bool = False,
) -> str:
    """Render a self-contained, offline Traditional Chinese Interactive Web Wrapped SPA."""
    year = snapshot.get("year")
    page_title = title or (f"Photography Wrapped {year}" if year else "Photography Wrapped 年度回顧")
    page_subtitle = subtitle or "本機唯讀索引驅動・單一可信統計口徑・原始素材完整保護"
    safe_json = json.dumps(snapshot, ensure_ascii=False).replace("</", "<\\/")
    safe_thumbs = json.dumps(
        {str(k): v for k, v in (thumb_url_map or {}).items()}, ensure_ascii=False
    ).replace("</", "<\\/")
    browser_link = (
        '<a class="nav-pill" href="/">返回素材瀏覽器</a>' if is_live_server else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{html.escape(page_title)}</title>
<style>
  :root {{
    --bg: #0f1115;
    --panel: #171a21;
    --panel-2: #1f242e;
    --text: #eef1f7;
    --muted: #98a2b3;
    --accent: #f59e0b;
    --accent-2: #38bdf8;
    --ok: #34d399;
    --border: #2a3140;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: radial-gradient(circle at top right, #1b2232 0%, var(--bg) 55%);
    color: var(--text);
    font-family: "PingFang TC", "Noto Sans TC", "Hiragino Sans CNS", -apple-system, BlinkMacSystemFont, sans-serif;
    line-height: 1.6;
  }}
  header.topbar {{
    position: sticky; top: 0; z-index: 20;
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 12px; padding: 12px 24px;
    background: rgba(15,17,21,0.92); backdrop-filter: blur(10px);
    border-bottom: 1px solid var(--border);
  }}
  .brand {{ font-weight: 700; letter-spacing: 0.03em; color: var(--accent); }}
  nav {{ display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }}
  .nav-pill, .tab-btn {{
    border: 1px solid var(--border); background: var(--panel); color: var(--text);
    padding: 6px 12px; border-radius: 999px; font-size: 13px; cursor: pointer; text-decoration: none;
  }}
  .tab-btn.active {{ background: var(--accent); color: #111; border-color: var(--accent); font-weight: 600; }}
  .toggle-wrap {{ display: flex; align-items: center; gap: 8px; font-size: 13px; color: var(--muted); }}
  main {{ max-width: 1120px; margin: 0 auto; padding: 28px 20px 80px; }}
  section.page {{ display: none; animation: fadeIn 0.2s ease; }}
  section.page.active {{ display: block; }}
  @keyframes fadeIn {{ from {{ opacity: 0; transform: translateY(4px); }} to {{ opacity: 1; transform: none; }} }}
  .hero {{
    background: linear-gradient(135deg, #1d2433 0%, #141821 100%);
    border: 1px solid var(--border); border-radius: 20px; padding: 40px 32px;
    display: grid; grid-template-columns: 1.3fr 1fr; gap: 28px; align-items: center;
  }}
  @media (max-width: 780px) {{ .hero {{ grid-template-columns: 1fr; }} }}
  .hero h1 {{ margin: 0 0 8px; font-size: 38px; line-height: 1.15; }}
  .hero .sub {{ color: var(--muted); margin-bottom: 20px; }}
  .note-box {{
    width: 100%; min-height: 92px; padding: 12px; border-radius: 12px;
    border: 1px solid var(--border); background: rgba(0,0,0,0.28); color: var(--text);
    font-family: inherit; font-size: 14px; resize: vertical;
  }}
  .cover-frame {{
    aspect-ratio: 4/3; border-radius: 14px; overflow: hidden; background: var(--panel-2);
    border: 1px solid var(--border); display: flex; align-items: center; justify-content: center; color: var(--muted);
  }}
  .cover-frame img {{ width: 100%; height: 100%; object-fit: cover; }}
  .grid-4 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 16px; margin-top: 20px; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 20px; margin-top: 20px; }}
  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 16px; padding: 20px;
  }}
  .kpi-label {{ font-size: 13px; color: var(--muted); }}
  .kpi-val {{ font-size: 30px; font-weight: 700; margin-top: 6px; }}
  .kpi-sub {{ font-size: 12px; color: var(--muted); margin-top: 4px; }}
  h2 {{ margin: 0 0 14px; font-size: 22px; }}
  h3 {{ margin: 0 0 10px; font-size: 16px; color: var(--accent-2); }}
  .bar-chart {{ display: grid; grid-template-columns: repeat(12, 1fr); gap: 8px; align-items: end; height: 220px; padding-top: 20px; }}
  .bar-col {{ display: flex; flex-direction: column; align-items: center; height: 100%; justify-content: flex-end; cursor: pointer; }}
  .bar-fill {{ width: 100%; min-height: 4px; border-radius: 6px 6px 2px 2px; background: linear-gradient(180deg, var(--accent) 0%, #d97706 100%); transition: opacity 0.15s; }}
  .bar-col:hover .bar-fill {{ opacity: 0.85; }}
  .bar-lbl {{ font-size: 11px; color: var(--muted); margin-top: 6px; }}
  .bar-num {{ font-size: 11px; margin-bottom: 4px; color: var(--text); }}
  .hbar-row {{ display: grid; grid-template-columns: 160px 1fr 56px; gap: 10px; align-items: center; margin: 8px 0; font-size: 13px; }}
  .hbar-track {{ height: 10px; background: var(--panel-2); border-radius: 999px; overflow: hidden; }}
  .hbar-fill {{ height: 100%; background: var(--accent-2); border-radius: 999px; }}
  .gallery {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 18px; margin-top: 16px; }}
  .work-card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 14px; overflow: hidden; }}
  .work-thumb {{ aspect-ratio: 4/3; background: var(--panel-2); display: flex; align-items: center; justify-content: center; color: var(--muted); overflow: hidden; }}
  .work-thumb img {{ width: 100%; height: 100%; object-fit: cover; }}
  .work-body {{ padding: 14px; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 11px; background: var(--panel-2); color: var(--accent); border: 1px solid var(--border); margin-right: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; }}
  .muted {{ color: var(--muted); font-size: 13px; }}
  .privacy-banner {{ padding: 12px 16px; border-radius: 12px; background: rgba(56,189,248,0.1); border: 1px solid rgba(56,189,248,0.3); font-size: 13px; margin-bottom: 16px; }}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">{html.escape(page_title)}</div>
  <nav id="tabs">
    <button class="tab-btn active" data-page="cover">1. 封面</button>
    <button class="tab-btn" data-page="overview">2. 年度總覽</button>
    <button class="tab-btn" data-page="timeline">3. 時間軸</button>
    <button class="tab-btn" data-page="gear">4. 器材與曝光</button>
    <button class="tab-btn" data-page="places">5. 地點分佈</button>
    <button class="tab-btn" data-page="selected">6. 年度精選</button>
    <button class="tab-btn" data-page="quality">7. 資料品質</button>
    {browser_link}
  </nav>
  <div class="toggle-wrap">
    <span>統計口徑：</span>
    <button id="metricToggle" class="nav-pill" type="button">唯一素材 (unique_assets)</button>
  </div>
</header>

<main>
  <section id="page-cover" class="page active">
    <div class="hero">
      <div>
        <div class="badge">SQLite 單一資料來源</div>
        <div class="badge" id="hashBadge"></div>
        <h1>{html.escape(page_title)}</h1>
        <p class="sub">{html.escape(page_subtitle)}</p>
        <label class="muted" for="annualNote">年度回顧註記（僅保存在本機瀏覽器）：</label>
        <textarea id="annualNote" class="note-box" placeholder="寫下今年最難忘的拍攝旅程、相機心得或代表作故事..."></textarea>
      </div>
      <div class="cover-frame" id="coverFrame">尚未設定精選封面照片</div>
    </div>
    <div class="grid-4" id="coverKpis"></div>
  </section>

  <section id="page-overview" class="page">
    <h2>年度總覽（Overview）</h2>
    <div class="grid-4" id="overviewKpis"></div>
    <div class="grid-2">
      <div class="card"><h3>媒體類型分佈</h3><div id="mediaTypeBars"></div></div>
      <div class="card"><h3>原始檔／成品／未分類（不含 Sidecar）</h3><div id="classificationBars"></div></div>
    </div>
  </section>

  <section id="page-timeline" class="page">
    <h2>年度時間軸（Timeline）</h2>
    <div class="grid-4" id="timelineKpis"></div>
    <div class="card" style="margin-top:20px;">
      <h3>每月拍攝量（點擊月份查看摘要）</h3>
      <div class="bar-chart" id="monthlyChart"></div>
      <div id="monthDetail" class="muted" style="margin-top:14px;">點擊任一月份柱狀圖以檢視該月照片／影片明細。</div>
    </div>
    <div class="grid-2">
      <div class="card"><h3>星期拍攝分佈</h3><div id="weekdayBars"></div></div>
      <div class="card"><h3>一日拍攝時段（僅統計具本地時區素材）</h3><div id="dayPartBars"></div></div>
    </div>
  </section>

  <section id="page-gear" class="page">
    <h2>相機、鏡頭與曝光參數（Gear）</h2>
    <div class="card" style="margin-bottom:20px;"><h3>Metadata 欄位覆蓋率</h3><div id="gearCoverage"></div></div>
    <div class="grid-2">
      <div class="card"><h3>機身統計</h3><div id="cameraBars"></div></div>
      <div class="card"><h3>鏡頭統計</h3><div id="lensBars"></div></div>
      <div class="card"><h3>焦距分佈</h3><div id="focalBars"></div></div>
      <div class="card"><h3>光圈分佈</h3><div id="apertureBars"></div></div>
      <div class="card"><h3>快門速度分佈</h3><div id="shutterBars"></div></div>
      <div class="card"><h3>ISO 分佈</h3><div id="isoBars"></div></div>
    </div>
  </section>

  <section id="page-places" class="page">
    <h2>地點分佈（Places — 粗粒度隱私保護）</h2>
    <div class="privacy-banner" id="placesPrivacy"></div>
    <div class="grid-4" id="placesKpis"></div>
    <div class="card" style="margin-top:20px;">
      <h3>粗粒度聚集區（僅顯示網格中心，不公開精確 GPS）</h3>
      <div id="placesTable"></div>
    </div>
  </section>

  <section id="page-selected" class="page">
    <h2>年度精選作品（Selected Works）</h2>
    <div class="grid-4" id="selectedKpis"></div>
    <div id="collectionsContainer"></div>
  </section>

  <section id="page-quality" class="page">
    <h2>資料品質與統計口徑（Data Quality）</h2>
    <div class="grid-4" id="qualityKpis"></div>
    <div class="card" style="margin-top:20px;">
      <h3>統計方法與隱私口徑說明</h3>
      <ul id="methodologyList"></ul>
    </div>
  </section>
</main>

<script>
const SNAPSHOT = {safe_json};
const THUMB_MAP = {safe_thumbs};
let metricMode = 'unique_assets'; // or 'physical_files'

function fmtBytes(n) {{
  let v = Number(n || 0);
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {{ v /= 1024; i++; }}
  return i === 0 ? `${{v}} B` : `${{v.toFixed(2)}} ${{units[i]}}`;
}}
function fmtPct(r) {{ return r == null ? 'N/A' : `${{(r * 100).toFixed(1)}}%`; }}
function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
function kpiCard(label, value, sub='') {{
  return `<div class="card"><div class="kpi-label">${{esc(label)}}</div><div class="kpi-val">${{esc(value)}}</div><div class="kpi-sub">${{esc(sub)}}</div></div>`;
}}
function renderHbars(elId, rows) {{
  const el = document.getElementById(elId);
  if (!rows || !rows.length) {{ el.innerHTML = '<div class="muted">尚無資料</div>'; return; }}
  const maxVal = Math.max(1, ...rows.map(r => r.value));
  el.innerHTML = rows.map(r => `
    <div class="hbar-row">
      <div title="${{esc(r.label)}}">${{esc(r.label)}}</div>
      <div class="hbar-track"><div class="hbar-fill" style="width:${{(r.value / maxVal * 100).toFixed(1)}}%"></div></div>
      <div style="text-align:right">${{esc(r.value)}}</div>
    </div>`).join('');
}}

function renderAll() {{
  const ov = SNAPSHOT.overview;
  const tl = SNAPSHOT.timeline;
  const eq = SNAPSHOT.equipment;
  const loc = SNAPSHOT.locations;
  const sw = SNAPSHOT.selected_works || {{collections_count:0, curated_unique_assets:0, collections:[], labels:[]}};
  const dq = SNAPSHOT.data_quality;
  const isUnique = metricMode === 'unique_assets';

  document.getElementById('hashBadge').textContent = `Snapshot #${{(SNAPSHOT.content_sha256 || '').slice(0, 10)}}`;
  document.getElementById('metricToggle').textContent = isUnique ? '唯一素材 (unique_assets)' : '實體檔案 (physical_files)';

  // Cover photo
  const coverCol = (sw.collections || []).find(c => c.cover_asset_id);
  const coverFrame = document.getElementById('coverFrame');
  if (coverCol && THUMB_MAP[String(coverCol.cover_asset_id)]) {{
    coverFrame.innerHTML = `<img src="${{esc(THUMB_MAP[String(coverCol.cover_asset_id)])}}" alt="Cover" />`;
  }}

  const totalCount = isUnique ? ov.unique_assets : ov.physical_files;
  const totalBytes = isUnique ? ov.unique_bytes : ov.physical_bytes;
  document.getElementById('coverKpis').innerHTML = [
    kpiCard(isUnique ? '唯一素材總數' : '實體檔案總數', totalCount, `唯一 ${{ov.unique_assets}} / 實體 ${{ov.physical_files}}`),
    kpiCard('活躍拍攝天數', tl.active_shooting_days, `最長連續 ${{tl.longest_streak.days}} 天`),
    kpiCard('總容量', fmtBytes(totalBytes), `重複理論節省 ${{fmtBytes(ov.exact_duplicate_theoretical_savings_bytes)}}`),
    kpiCard('年度精選', sw.curated_unique_assets, `${{sw.collections_count}} 個精選集`)
  ].join('');

  // Overview
  document.getElementById('overviewKpis').innerHTML = [
    kpiCard('唯一素材數', ov.unique_assets, `含已失蹤歷史共 ${{ov.unique_assets_total_including_missing}}`),
    kpiCard('實體檔案數', ov.physical_files, `失蹤位置 ${{ov.missing_file_locations}}`),
    kpiCard('精確重複多餘副本', ov.exact_duplicate_extra_files, '僅作統計，絕不自動刪除'),
    kpiCard('相片 Metadata 完整率', fmtPct(SNAPSHOT.metadata_coverage.photos.ok_rate), `可信時間率 ${{fmtPct(SNAPSHOT.metadata_coverage.photos.with_capture_time_rate)}}`)
  ].join('');

  renderHbars('mediaTypeBars', Object.entries(SNAPSHOT.by_media_type || {{}}).map(([k, v]) => ({{
    label: k, value: isUnique ? v.unique_assets : v.physical_files
  }})));
  const cls = SNAPSHOT.classification;
  renderHbars('classificationBars', [
    {{label: '已確認原始檔', value: cls.confirmed_original[metricMode]}},
    {{label: '已確認成品', value: cls.confirmed_edited[metricMode]}},
    {{label: '可能後製候選', value: cls.possibly_edited[metricMode]}},
    {{label: '未分類 JPEG', value: cls.jpeg_unclassified[metricMode]}},
    {{label: '其他未分類', value: cls.unclassified[metricMode]}}
  ]);

  // Timeline
  document.getElementById('timelineKpis').innerHTML = [
    kpiCard('納入時間軸素材', isUnique ? tl.trusted_assets_included : tl.trusted_physical_files_included, `缺拍攝時間 ${{tl.timestamp_basis.missing_capture_time}}`),
    kpiCard('最密集月份', tl.busiest_month ? tl.busiest_month.month : 'N/A', tl.busiest_month ? `${{tl.busiest_month.unique_assets}} 筆` : ''),
    kpiCard('最常拍攝星期', tl.busiest_weekday ? tl.busiest_weekday.weekday : 'N/A', tl.busiest_weekday ? `${{tl.busiest_weekday.unique_assets}} 筆` : ''),
    kpiCard('最長連續拍攝日', `${{tl.longest_streak.days}} 天`, tl.longest_streak.start_date ? `${{tl.longest_streak.start_date}} ~ ${{tl.longest_streak.end_date}}` : '')
  ].join('');

  const mData = tl.monthly || [];
  const maxM = Math.max(1, ...mData.map(m => isUnique ? m.unique_assets : m.physical_files));
  document.getElementById('monthlyChart').innerHTML = mData.map(m => {{
    const val = isUnique ? m.unique_assets : m.physical_files;
    const h = Math.max(3, Math.round((val / maxM) * 165));
    return `<div class="bar-col" data-month="${{esc(m.month)}}">
      <div class="bar-num">${{val}}</div>
      <div class="bar-fill" style="height:${{h}}px"></div>
      <div class="bar-lbl">${{esc(m.month.slice(5))}}月</div>
    </div>`;
  }}).join('');
  document.querySelectorAll('#monthlyChart .bar-col').forEach(col => {{
    col.addEventListener('click', () => {{
      const mk = col.dataset.month;
      const m = mData.find(x => x.month === mk);
      if (m) {{
        document.getElementById('monthDetail').textContent =
          `${{m.month}}：唯一素材 ${{m.unique_assets}} 筆（照片 ${{m.photos}}、影片 ${{m.videos}}），實體檔案 ${{m.physical_files}} 筆。`;
      }}
    }});
  }});

  renderHbars('weekdayBars', (tl.by_weekday || []).map(w => ({{label: w.weekday, value: w.unique_assets}})));
  const dp = tl.by_day_part || {{}};
  renderHbars('dayPartBars', [
    {{label: '深夜 (00-05)', value: dp.night_00_05 || 0}},
    {{label: '上午 (06-11)', value: dp.morning_06_11 || 0}},
    {{label: '下午 (12-17)', value: dp.afternoon_12_17 || 0}},
    {{label: '晚間 (18-23)', value: dp.evening_18_23 || 0}}
  ]);

  // Gear
  const cov = eq.metadata_coverage || {{}};
  document.getElementById('gearCoverage').innerHTML = Object.entries(cov)
    .map(([k, v]) => `<span class="badge">${{esc(k)}}: ${{fmtPct(v.rate)}} (${{v.known}}/${{v.total}})</span>`).join(' ');
  renderHbars('cameraBars', (eq.cameras || []).map(c => ({{
    label: `${{c.camera_make}} ${{c.camera_model}}`, value: isUnique ? c.unique_photos : c.physical_files
  }})));
  renderHbars('lensBars', (eq.lenses || []).map(l => ({{label: l.lens_model, value: l.unique_photos}})));
  renderHbars('focalBars', ((eq.focal_length || {{}}).buckets || []).map(b => ({{label: b.bucket, value: b.unique_photos}})));
  renderHbars('apertureBars', (eq.aperture_buckets || []).map(b => ({{label: b.bucket, value: b.unique_photos}})));
  renderHbars('shutterBars', (eq.shutter_buckets || []).map(b => ({{label: b.bucket, value: b.unique_photos}})));
  renderHbars('isoBars', (eq.iso_buckets || []).map(b => ({{label: b.bucket, value: b.unique_photos}})));

  // Places
  document.getElementById('placesPrivacy').textContent =
    `隱私保護啟用：僅彙整於約 ${{loc.privacy.approximate_radius_km}} km 粗粒度網格（${{loc.privacy.coarse_grid_precision_deg}}°），不顯示精確座標，反向地理編碼已關閉。`;
  document.getElementById('placesKpis').innerHTML = [
    kpiCard('含 GPS 可顯示素材', loc.gps_visible_assets, `覆蓋率 ${{fmtPct(loc.gps_coverage_rate)}}`),
    kpiCard('使用者隱藏 GPS 素材', loc.gps_hidden_by_user, '遵守 user_overrides.hide_gps'),
    kpiCard('粗粒度聚集區數', loc.clusters_count, '依素材量排序')
  ].join('');
  if ((loc.clusters || []).length) {{
    document.getElementById('placesTable').innerHTML = `<table><thead><tr><th>聚集區</th><th>粗略緯度</th><th>粗略經度</th><th>唯一素材</th><th>照片/影片</th><th>日期範圍</th></tr></thead><tbody>` +
      loc.clusters.map(c => `<tr><td>${{esc(c.cluster_id)}}</td><td>${{c.coarse_latitude}}</td><td>${{c.coarse_longitude}}</td><td>${{c.unique_assets}}</td><td>${{c.photos}} / ${{c.videos}}</td><td>${{esc(c.first_date || '-')}} ~ ${{esc(c.last_date || '-')}}</td></tr>`).join('') +
      `</tbody></table>`;
  }} else {{
    document.getElementById('placesTable').innerHTML = '<div class="muted">目前尚無可顯示的粗粒度 GPS 資料。</div>';
  }}

  // Selected Works
  document.getElementById('selectedKpis').innerHTML = [
    kpiCard('精選集數', sw.collections_count),
    kpiCard('精選唯一素材數', sw.curated_unique_assets),
    kpiCard('人工標籤數', (sw.labels || []).length)
  ].join('');
  const cWrap = document.getElementById('collectionsContainer');
  if (!(sw.collections || []).length) {{
    cWrap.innerHTML = '<div class="card" style="margin-top:16px;"><div class="muted">尚無年度精選集，可使用 photo-wrapped collections 或素材瀏覽器建立。</div></div>';
  }} else {{
    cWrap.innerHTML = sw.collections.map(col => `
      <div class="card" style="margin-top:20px;">
        <h3>${{esc(col.title)}} ${{col.year ? '(' + col.year + ')' : ''}}</h3>
        <p class="muted">${{esc(col.description || '')}}</p>
        <div class="gallery">${{(col.items || []).map(it => {{
          const thumb = THUMB_MAP[String(it.asset_id)];
          return `<div class="work-card">
            <div class="work-thumb">${{thumb ? `<img src="${{esc(thumb)}}" alt="${{esc(it.title || '')}}" />` : `<span>Asset #${{it.asset_id}} (${{esc(it.file_format)}})</span>`}}</div>
            <div class="work-body">
              <div style="font-weight:600;">${{esc(it.title || 'Asset #' + it.asset_id)}}</div>
              <div class="muted">${{esc(it.display_date || '')}} ${{it.display_location ? '· ' + esc(it.display_location) : ''}}</div>
              <div style="font-size:13px; margin-top:6px;">${{esc(it.caption || '')}}</div>
              <div class="muted" style="margin-top:8px;">${{esc(it.camera_model || '')}} ${{esc(it.lens_model || '')}}</div>
            </div>
          </div>`;
        }}).join('')}}</div>
      </div>`).join('');
  }}

  // Data Quality
  document.getElementById('qualityKpis').innerHTML = [
    kpiCard('未分類唯一素材', dq.unclassified_unique_assets, `未分類率 ${{fmtPct(dq.unclassified_rate)}}`),
    kpiCard('未分類 JPEG', dq.jpeg_unclassified_unique_assets, '保守政策：不猜測原始／成品'),
    kpiCard('可重試 Metadata 錯誤', dq.retryable_photo_metadata_errors + dq.retryable_video_metadata_errors, '可用 scan --retry-errors 補齊'),
    kpiCard('失蹤檔案位置', dq.missing_file_locations, '歷史索引保留不刪除')
  ].join('');
  document.getElementById('methodologyList').innerHTML = (dq.methodology_notes || [])
    .map(n => `<li style="margin:6px 0;">${{esc(n)}}</li>`).join('');
}}

// Navigation
document.querySelectorAll('.tab-btn').forEach(btn => {{
  btn.addEventListener('click', () => {{
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('section.page').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('page-' + btn.dataset.page).classList.add('active');
  }});
}});
document.getElementById('metricToggle').addEventListener('click', () => {{
  metricMode = metricMode === 'unique_assets' ? 'physical_files' : 'unique_assets';
  renderAll();
}});

// Local-only editable annual note
const noteKey = `pw_note_${{SNAPSHOT.year || 'all'}}`;
const noteEl = document.getElementById('annualNote');
try {{
  noteEl.value = localStorage.getItem(noteKey) || '';
  noteEl.addEventListener('input', () => localStorage.setItem(noteKey, noteEl.value));
}} catch (e) {{}}

renderAll();
</script>
</body>
</html>
"""


def export_web_wrapped(
    db_path: Path,
    output_dir: Path,
    *,
    year: int | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    gps_grid_deg: float = 0.1,
    analytics_snapshot_id: int | None = None,
    snapshot_override: dict[str, Any] | None = None,
    privacy_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate an offline static Interactive Web Wrapped bundle from SQLite analytics."""
    resolved_db = Path(db_path).expanduser()
    out_dir = assert_path_outside_sources(
        resolved_db, Path(output_dir), label="Web Wrapped output directory", check_ancestor_overlap=True
    )
    out_dir.mkdir(parents=True, exist_ok=True)

    snapshot = (
        snapshot_override
        if snapshot_override is not None
        else build_annual_analytics_snapshot(resolved_db, year=year, gps_grid_deg=gps_grid_deg)
    )

    # Copy cached thumbnails for curated selected works + cover into bundle/thumbs/
    thumbs_dir = out_dir / "thumbs"
    thumb_url_map: dict[int, str] = {}
    selected_ids: set[int] = set()
    for col in snapshot.get("selected_works", {}).get("collections", []):
        if col.get("cover_asset_id"):
            selected_ids.add(int(col["cover_asset_id"]))
        for it in col.get("items", []):
            selected_ids.add(int(it["asset_id"]))

    if selected_ids:
        thumbs_dir.mkdir(parents=True, exist_ok=True)
        for aid in sorted(selected_ids):
            cached = get_cached_thumbnail_path(resolved_db, aid, variant="thumb_400")
            if cached is None:
                cached = get_cached_thumbnail_path(resolved_db, aid, variant="video_poster")
            if cached is None:
                try:
                    res = generate_asset_thumbnail(
                        resolved_db, aid, cache_dir=cache_dir, variant="thumb_400"
                    )
                    if res["status"] == "ok":
                        cached = Path(res["cache_path"])
                except Exception:
                    cached = None
            if cached and cached.is_file():
                rel_name = f"asset_{aid}.jpg"
                shutil.copy2(cached, thumbs_dir / rel_name)
                thumb_url_map[aid] = f"thumbs/{rel_name}"

    analytics_path = out_dir / "analytics.json"
    analytics_path.write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    html_content = render_wrapped_html(
        snapshot,
        title=title,
        subtitle=subtitle,
        thumb_url_map=thumb_url_map,
        is_live_server=False,
    )
    index_path = out_dir / "index.html"
    index_path.write_text(html_content, encoding="utf-8")

    eff_privacy = privacy_options or {
        "omit_exact_gps": True,
        "gps_grid_deg": gps_grid_deg,
        "omit_camera_serial": True,
        "omit_private_paths": True,
    }
    export_run_id = record_export_run(
        resolved_db,
        export_type="web_wrapped",
        target_name=f"wrapped_{year or 'all'}",
        output_path=out_dir,
        analytics_sha256=snapshot["content_sha256"],
        analytics_snapshot_id=analytics_snapshot_id,
        privacy_options=eff_privacy,
        items_count=len(selected_ids),
        config={
            "year": year,
            "gps_grid_deg": gps_grid_deg,
            "thumbs_bundled": len(thumb_url_map),
        },
        status="completed",
    )

    return {
        "export_run_id": export_run_id,
        "output_dir": str(out_dir),
        "index_path": str(index_path),
        "analytics_path": str(analytics_path),
        "analytics_sha256": snapshot["content_sha256"],
        "thumbs_bundled": len(thumb_url_map),
    }
