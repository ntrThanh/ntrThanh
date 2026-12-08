#!/usr/bin/env python3
"""Generate transparent light & dark GitHub analytics SVGs via GitHub GraphQL API."""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import sys
import urllib.request
from collections import defaultdict

USERNAME = os.environ.get("GITHUB_USERNAME", "ntrThanh")
TOKEN = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
OUT_DIR = os.environ.get("OUT_DIR", "assets")


def graphql(query: str, variables: dict | None = None) -> dict:
    if not TOKEN:
        raise RuntimeError("GITHUB_TOKEN or GH_TOKEN environment variable is required")
    payload = json.dumps({"query": query, "variables": variables or {}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "User-Agent": f"{USERNAME}-profile-analytics",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data:
        raise RuntimeError(f"GraphQL error: {data['errors']}")
    return data["data"]


def fetch_stats(username: str) -> dict:
    meta_query = """
    query($login: String!) {
      user(login: $login) {
        name
        login
        createdAt
        repositories(privacy: PUBLIC, ownerAffiliations: OWNER) {
          totalCount
        }
        contributionsCollection {
          contributionYears
        }
      }
    }
    """
    user = graphql(meta_query, {"login": username})["user"]
    years = sorted(user["contributionsCollection"]["contributionYears"])

    year_query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """

    days_map: dict[str, int] = {}
    for y in years:
        res = graphql(
            year_query,
            {
                "login": username,
                "from": f"{y}-01-01T00:00:00Z",
                "to": f"{y}-12-31T23:59:59Z",
            },
        )
        weeks = res["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        for w in weeks:
            for d in w["contributionDays"]:
                days_map[d["date"]] = d["contributionCount"]

    # Determine today in UTC+7 (Vietnam time) capped by latest date in GitHub calendar
    now_vn = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).date()
    all_dates = sorted(days_map.keys())
    if not all_dates:
        raise RuntimeError("No contribution days returned")

    today = min(now_vn, dt.date.fromisoformat(all_dates[-1]))
    created_date = dt.date.fromisoformat(user["createdAt"][:10])

    # Build contiguous daily series from created_date to today
    series: list[tuple[dt.date, int]] = []
    cur = created_date
    while cur <= today:
        series.append((cur, days_map.get(cur.isoformat(), 0)))
        cur += dt.timedelta(days=1)

    total_contributions = sum(c for _, c in series)

    # Longest streak
    longest_len = 0
    longest_start: dt.date | None = None
    longest_end: dt.date | None = None
    run_len = 0
    run_start: dt.date | None = None
    for d, c in series:
        if c > 0:
            if run_len == 0:
                run_start = d
            run_len += 1
            if run_len >= longest_len:
                longest_len = run_len
                longest_start = run_start
                longest_end = d
        else:
            run_len = 0
            run_start = None

    # Current streak (allow today == 0 if yesterday > 0 so streak stays alive mid-day)
    idx = len(series) - 1
    if idx >= 0 and series[idx][1] == 0 and idx > 0 and series[idx - 1][1] > 0:
        idx -= 1
    curr_len = 0
    curr_end = series[idx][0] if idx >= 0 and series[idx][1] > 0 else None
    curr_start = curr_end
    while idx >= 0 and series[idx][1] > 0:
        curr_len += 1
        curr_start = series[idx][0]
        idx -= 1

    # Monthly totals for the last 12 months ending at today's month
    months: list[tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    months.reverse()

    month_counts: dict[tuple[int, int], int] = defaultdict(int)
    for d_str, cnt in days_map.items():
        d_obj = dt.date.fromisoformat(d_str)
        if d_obj <= today:
            month_counts[(d_obj.year, d_obj.month)] += cnt

    monthly = [(dt.date(yy, mm, 1).strftime("%b"), month_counts[(yy, mm)]) for yy, mm in months]
    last_12m_total = sum(v for _, v in monthly)

    return {
        "name": user["name"] or user["login"],
        "login": user["login"],
        "created_date": created_date,
        "today": today,
        "public_repos": user["repositories"]["totalCount"],
        "total_contributions": total_contributions,
        "last_12m_total": last_12m_total,
        "current_streak": (curr_len, curr_start, curr_end),
        "longest_streak": (longest_len, longest_start, longest_end),
        "monthly": monthly,
    }


def fmt_range(start: dt.date | None, end: dt.date | None) -> str:
    if not start or not end:
        return "No active streak"
    if start.year == end.year:
        if start == end:
            return start.strftime("%b %-d, %Y")
        return f"{start.strftime('%b %-d')} – {end.strftime('%b %-d')}"
    return f"{start.strftime('%b %-d, %y')} – {end.strftime('%b %-d, %y')}"


def nice_ceil(val: int) -> tuple[int, list[int]]:
    if val <= 10:
        return 10, [0, 5, 10]
    exp = 10 ** int(math.floor(math.log10(val)))
    for mult in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        top = int(math.ceil(mult * exp))
        if top >= val:
            step = top // 2 if top % 2 == 0 else top // 3
            if top % 4 == 0:
                ticks = [0, top // 2, top]
            elif top % 3 == 0:
                ticks = [0, top // 3, (2 * top) // 3, top]
            else:
                ticks = [0, step, top]
            return top, ticks
    return val, [0, val // 2, val]


def monotone_cubic_path(points: list[tuple[float, float]]) -> str:
    """Fritsch-Carlson monotone cubic Hermite spline (never overshoots below 0)."""
    n = len(points)
    if n < 2:
        return ""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]

    dx = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dy = [ys[i + 1] - ys[i] for i in range(n - 1)]
    sec = [dy[i] / dx[i] if dx[i] != 0 else 0.0 for i in range(n - 1)]

    m = [0.0] * n
    m[0] = sec[0]
    m[-1] = sec[-1]
    for i in range(1, n - 1):
        if sec[i - 1] * sec[i] <= 0:
            m[i] = 0.0
        else:
            m[i] = (sec[i - 1] + sec[i]) / 2.0

    for i in range(n - 1):
        if sec[i] == 0:
            m[i] = 0.0
            m[i + 1] = 0.0
        else:
            a = m[i] / sec[i]
            b = m[i + 1] / sec[i]
            h = math.hypot(a, b)
            if h > 3.0:
                t = 3.0 / h
                m[i] = t * a * sec[i]
                m[i + 1] = t * b * sec[i]

    cmds = [f"M {xs[0]:.2f} {ys[0]:.2f}"]
    for i in range(n - 1):
        step = dx[i] / 3.0
        cx1 = xs[i] + step
        cy1 = ys[i] + m[i] * step
        cx2 = xs[i + 1] - step
        cy2 = ys[i + 1] - m[i + 1] * step
        cmds.append(f"C {cx1:.2f} {cy1:.2f}, {cx2:.2f} {cy2:.2f}, {xs[i + 1]:.2f} {ys[i + 1]:.2f}")
    return " ".join(cmds)


def render_svg(stats: dict, theme: str) -> str:
    if theme == "dark":
        c = {
            "text": "#E6EDF3",
            "muted": "#8B949E",
            "grid": "#30363D",
            "divider": "#30363D",
            "accent": "#88C0D0",
            "accent_soft": "#81A1C1",
            "ring_track": "#30363D",
            "fire": "#BF616A",
            "area_top": "0.30",
            "area_bot": "0.00",
            "dot_stroke": "#0D1117",
        }
    else:
        c = {
            "text": "#1F2328",
            "muted": "#656D76",
            "grid": "#D0D7DE",
            "divider": "#D8DEE9",
            "accent": "#5E81AC",
            "accent_soft": "#88C0D0",
            "ring_track": "#E5E9F0",
            "fire": "#BF616A",
            "area_top": "0.34",
            "area_bot": "0.00",
            "dot_stroke": "#FFFFFF",
        }

    W, H = 820, 294
    chart_l, chart_r = 42.0, 796.0
    chart_t, chart_b = 46.0, 152.0
    chart_h = chart_b - chart_t

    monthly = stats["monthly"]
    vals = [v for _, v in monthly]
    max_val = max(vals) if vals else 1
    y_top, y_ticks = nice_ceil(max_val)

    n = len(monthly)
    pts: list[tuple[float, float]] = []
    for i, (_, v) in enumerate(monthly):
        x = chart_l + (chart_r - chart_l) * (i / max(1, n - 1))
        y = chart_b - (v / y_top) * chart_h
        pts.append((x, y))

    line_d = monotone_cubic_path(pts)
    area_d = f"{line_d} L {pts[-1][0]:.2f} {chart_b:.2f} L {pts[0][0]:.2f} {chart_b:.2f} Z"

    # Peak point
    peak_idx = max(range(n), key=lambda i: vals[i])
    peak_x, peak_y = pts[peak_idx]
    peak_val = vals[peak_idx]

    # Gridlines & y-axis labels
    grid_svg = []
    for tick in y_ticks:
        gy = chart_b - (tick / y_top) * chart_h
        dash = ' stroke-dasharray="3 4"' if tick > 0 else ""
        op = "0.55" if tick > 0 else "0.85"
        grid_svg.append(
            f'<line x1="{chart_l:.1f}" y1="{gy:.1f}" x2="{chart_r:.1f}" y2="{gy:.1f}" '
            f'stroke="{c["grid"]}" stroke-width="1" stroke-opacity="{op}"{dash} />'
        )
        grid_svg.append(
            f'<text x="{chart_l - 8:.1f}" y="{gy + 3.5:.1f}" text-anchor="end" '
            f'class="axis">{tick}</text>'
        )

    # X-axis month labels
    x_labels = []
    for i, (label, _) in enumerate(monthly):
        x = pts[i][0]
        x_labels.append(f'<text x="{x:.1f}" y="{chart_b + 18:.1f}" text-anchor="middle" class="axis">{label}</text>')

    # Streak calculations
    curr_len, curr_start, curr_end = stats["current_streak"]
    long_len, long_start, long_end = stats["longest_streak"]
    joined_str = stats["created_date"].strftime("%b %Y")

    # Circular ring geometry for Current Streak (cx=0, cy=224, r=22)
    ring_r = 22.0
    ring_circ = 2 * math.pi * ring_r
    ratio = min(1.0, curr_len / max(1, long_len)) if curr_len > 0 else 0.0
    dash_filled = ring_circ * ratio
    dash_gap = ring_circ - dash_filled

    # Peak label placement (avoid right edge overflow)
    peak_anchor = "middle"
    peak_tx = peak_x
    if peak_x > chart_r - 30:
        peak_anchor = "end"
        peak_tx = peak_x - 6
    elif peak_x < chart_l + 30:
        peak_anchor = "start"
        peak_tx = peak_x + 6
    peak_ty = max(chart_t - 6, peak_y - 10)

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" fill="none">
  <defs>
    <linearGradient id="areaGrad-{theme}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{c['accent_soft']}" stop-opacity="{c['area_top']}" />
      <stop offset="100%" stop-color="{c['accent_soft']}" stop-opacity="{c['area_bot']}" />
    </linearGradient>
    <linearGradient id="lineGrad-{theme}" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{c['accent']}" />
      <stop offset="100%" stop-color="{c['accent_soft']}" />
    </linearGradient>
    <style>
      .title {{ font: 600 13.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['text']}; }}
      .subtitle {{ font: 400 12px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['muted']}; }}
      .badge-num {{ font: 600 12px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['accent']}; }}
      .axis {{ font: 400 10.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['muted']}; }}
      .peak {{ font: 600 10.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['accent']}; }}
      .kpi-val {{ font: 700 24px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['text']}; }}
      .kpi-ring-val {{ font: 700 17px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['text']}; }}
      .kpi-label {{ font: 500 12px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['muted']}; }}
      .kpi-accent {{ font: 600 12px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['accent']}; }}
      .kpi-sub {{ font: 400 10.5px -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; fill: {c['muted']}; opacity: 0.85; }}
    </style>
  </defs>

  <!-- Chart Header -->
  <text x="20" y="22"><tspan class="title">Contribution Activity</tspan><tspan class="subtitle">  ·  Last 12 months</tspan></text>
  <text x="796" y="22" text-anchor="end" class="badge-num">{stats['last_12m_total']:,} contributions</text>

  <!-- Gridlines & Axes -->
  {"".join(grid_svg)}
  {"".join(x_labels)}

  <!-- Smooth Area & Curve -->
  <path d="{area_d}" fill="url(#areaGrad-{theme})" />
  <path d="{line_d}" stroke="url(#lineGrad-{theme})" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" fill="none" />

  <!-- Peak Highlight -->
  <circle cx="{peak_x:.2f}" cy="{peak_y:.2f}" r="4" fill="{c['accent']}" stroke="{c['dot_stroke']}" stroke-width="2" />
  <text x="{peak_tx:.1f}" y="{peak_ty:.1f}" text-anchor="{peak_anchor}" class="peak">{peak_val}</text>

  <!-- Horizontal Divider -->
  <line x1="20" y1="186" x2="800" y2="186" stroke="{c['divider']}" stroke-width="1" stroke-opacity="0.7" />

  <!-- Vertical Dividers between 4 KPI columns -->
  <line x1="210" y1="208" x2="210" y2="276" stroke="{c['divider']}" stroke-width="1" stroke-opacity="0.55" />
  <line x1="410" y1="208" x2="410" y2="276" stroke="{c['divider']}" stroke-width="1" stroke-opacity="0.55" />
  <line x1="610" y1="208" x2="610" y2="276" stroke="{c['divider']}" stroke-width="1" stroke-opacity="0.55" />

  <!-- Column 1: Total Contributions -->
  <g transform="translate(110, 0)">
    <text x="0" y="236" text-anchor="middle" class="kpi-val">{stats['total_contributions']:,}</text>
    <text x="0" y="262" text-anchor="middle" class="kpi-label">Total Contributions</text>
    <text x="0" y="279" text-anchor="middle" class="kpi-sub">{joined_str} – Present</text>
  </g>

  <!-- Column 2: Current Streak (Ring + Flame) -->
  <g transform="translate(310, 0)">
    <circle cx="0" cy="226" r="{ring_r:.1f}" stroke="{c['ring_track']}" stroke-width="3.2" fill="none" />
    <circle cx="0" cy="226" r="{ring_r:.1f}" stroke="{c['accent']}" stroke-width="3.2" stroke-linecap="round" fill="none"
            stroke-dasharray="{dash_filled:.2f} {dash_gap:.2f}" transform="rotate(-90 0 226)" />
    <g transform="translate(-6.5, 190) scale(0.54)">
      <path d="M12 2C12 2 7 7.2 7 12.2C7 15.6 9.4 18 12 18C14.6 18 17 15.6 17 12.2C17 10.6 16.3 9 15.5 7.8C15.3 9.2 14.3 10.2 13.4 10.2C14.1 8.2 13.8 5 12 2Z" fill="{c['fire']}" />
    </g>
    <text x="0" y="232" text-anchor="middle" class="kpi-ring-val">{curr_len}</text>
    <text x="0" y="262" text-anchor="middle" class="kpi-accent">Current Streak</text>
    <text x="0" y="279" text-anchor="middle" class="kpi-sub">{fmt_range(curr_start, curr_end)}</text>
  </g>

  <!-- Column 3: Longest Streak -->
  <g transform="translate(510, 0)">
    <text x="0" y="236" text-anchor="middle" class="kpi-val">{long_len} <tspan font-size="13" font-weight="500" fill="{c['muted']}">days</tspan></text>
    <text x="0" y="262" text-anchor="middle" class="kpi-label">Longest Streak</text>
    <text x="0" y="279" text-anchor="middle" class="kpi-sub">{fmt_range(long_start, long_end)}</text>
  </g>

  <!-- Column 4: Public Repos -->
  <g transform="translate(710, 0)">
    <text x="0" y="236" text-anchor="middle" class="kpi-val">{stats['public_repos']}</text>
    <text x="0" y="262" text-anchor="middle" class="kpi-label">Public Repos</text>
    <text x="0" y="279" text-anchor="middle" class="kpi-sub">Joined {joined_str}</text>
  </g>
</svg>
"""
    return svg


def main() -> int:
    stats = fetch_stats(USERNAME)
    os.makedirs(OUT_DIR, exist_ok=True)
    for theme in ("light", "dark"):
        path = os.path.join(OUT_DIR, f"analytics-{theme}.svg")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_svg(stats, theme))
        print(f"Wrote {path}")
    print(
        f"Stats: total={stats['total_contributions']}, last12m={stats['last_12m_total']}, "
        f"curr_streak={stats['current_streak'][0]}, longest={stats['longest_streak'][0]}, "
        f"repos={stats['public_repos']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
