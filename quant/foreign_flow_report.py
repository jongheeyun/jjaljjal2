"""Interactive chart and CLI for the foreign-investor flow cache."""

import argparse
from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP
import html
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile
import webbrowser

import pandas as pd

from quant.foreign_flow import (
    DEFAULT_DB, DEFAULT_OUTPUT, DEFAULT_START, FUTURES_SCOPE, KRX_CONFIRMED_CLOSURES, SOURCES,
    KOSPI200_SPOT_SOURCES, FlowDataError, kospi200_spot_series, load_series, open_db, parse_day,
    update_data, weekdays, yesterday_kst,
)


TITLE = "외국인 현선물 수급과 KOSPI200 추이"
KOSPI200_SPOT_TITLE = "KOSPI200 외국인 현물 순매수"
BAR_MODES = {
    "daily": ("foreign_total_net", "일별 현선물 순매수"),
    "20sum": ("foreign_total_20sum", "현선물 순매수 20일 합계"),
    "20ma": ("foreign_total_20ma", "현선물 순매수 20MA"),
}
PERIODS = {"3m": 3, "6m": 6, "1y": 12, "2y": 24, "all": None}
DEFAULT_PERIOD = "3m"
HOVER_FIELDS = (
    ("kospi200_close", "KOSPI200 종가", "pt"),
    ("foreign_spot_net", "외국인 현물", "억"),
    ("foreign_futures_net", "외국인 선물", "억"),
    ("foreign_total_net", "현선물 합계", "억"),
    ("foreign_total_20ma", "20MA", "억"),
    ("foreign_total_60ma", "20MA의 60MA", "억"),
    ("foreign_total_120ma", "20MA의 120MA", "억"),
)


RESCALE_Y_AXES = r"""
const chart = document.getElementById('{plot_id}');
const dates = chart.data[0].x.map(day => Date.parse(day));
const traceAxes = new Set(chart.data.map(trace => trace.yaxis || 'y'));
let viewportAxis = 'xaxis';

function rescaleYAxes() {
    const xaxis = chart.layout[viewportAxis];
    const [start, end] = xaxis.autorange || !xaxis.range
        ? [-Infinity, Infinity]
        : xaxis.range.map(value => typeof value === 'number' ? value : Date.parse(value));
    const update = {};
    for (const traceAxis of traceAxes) {
        const layoutAxis = 'yaxis' + traceAxis.slice(1);
        const visible = chart.data.filter(trace =>
            (trace.yaxis || 'y') === traceAxis && trace.visible !== false && trace.visible !== 'legendonly');
        let min = Infinity;
        let max = -Infinity;
        for (const trace of visible) {
            for (let i = 0; i < dates.length; i++) {
                const value = trace.y[i];
                if (dates[i] < start || dates[i] > end || !Number.isFinite(value)) continue;
                min = Math.min(min, value);
                max = Math.max(max, value);
                if (trace.type === 'bar') {
                    min = Math.min(min, 0);
                    max = Math.max(max, 0);
                }
            }
        }
        if (!Number.isFinite(min)) continue;
        if (chart.layout[layoutAxis].rangemode === 'tozero') {
            min = Math.min(min, 0);
            max = Math.max(max, 0);
        }
        const padding = Math.max((max - min) * 0.05, 1);
        update[layoutAxis + '.range'] = [min - padding, max + padding];
    }
    if (Object.keys(update).length) Plotly.relayout(chart, update);
}

chart.on('plotly_relayout', changes => {
    const key = Object.keys(changes).find(key => /^xaxis\d*\.(range(\[\d+\])?|autorange)$/.test(key));
    if (key) {
        viewportAxis = key.split('.')[0];
        rescaleYAxes();
    }
});
chart.on('plotly_restyle', rescaleYAxes);
chart.on('plotly_update', rescaleYAxes);
"""


def fit_initial_y_axes(figure, first, last):
    """Size a static render using the same in-view bounds as the HTML."""
    start, end = first.strftime("%Y-%m-%d"), last.strftime("%Y-%m-%d")
    for trace_axis in dict.fromkeys(trace.yaxis or "y" for trace in figure.data):
        in_range = []
        for trace in figure.data:
            if (trace.yaxis or "y") != trace_axis or not trace.visible:
                continue
            values = [value for day, value in zip(trace.x, trace.y) if start <= day <= end and value is not None]
            if values and trace.type == "bar":
                values.append(0)
            in_range.extend(values)
        if in_range:
            low, high = min(in_range), max(in_range)
            axis = figure.layout["yaxis" + trace_axis[1:]]
            if axis.rangemode == "tozero":
                low, high = min(low, 0), max(high, 0)
            padding = max((high - low) * 0.05, 1)
            axis.range = [low - padding, high + padding]


def chart_dates(days, period, visible_start=None, visible_end=None, closed_days=()):
    """Keep trading days equally spaced while retaining date range controls."""
    buttons = [
        {"label": label, "step": "month", "count": count, "stepmode": "backward"}
        for label, count in (("3개월", 3), ("6개월", 6), ("1년", 12), ("2년", 24))
    ] + [{"label": "전체", "step": "all"}]
    xaxis = dict(
        type="date", tickformat="%Y-%m-%d", hoverformat="%Y-%m-%d", nticks=9,
        rangeselector={"buttons": buttons, "y": 1.05, "font": {"size": 12}},
        rangeslider={"visible": True, "thickness": 0.08, "yaxis": {"rangemode": "auto"}},
        rangebreaks=[{"bounds": ["sat", "mon"]}, {"values": list(closed_days)}],
    )
    first = last = None
    if days:
        last = pd.Timestamp(visible_end or days[-1])
        months = PERIODS[period]
        first = pd.Timestamp(visible_start or days[0])
        if visible_start is None and months:
            first = max(first, last - pd.DateOffset(months=months))
        padding = pd.Timedelta(hours=12)
        xaxis["range"] = [(first - padding).isoformat(), (last + padding).isoformat()]
    return xaxis, first, last


def build_chart(frame, *, period=DEFAULT_PERIOD, bar_mode="20ma", split=False, visible_start=None,
                visible_end=None, closed_days=()):
    import plotly.graph_objects as go

    days = frame.index.strftime("%Y-%m-%d").tolist()
    hover = []
    for day, row in frame.iterrows():
        detail = [f"<b>{day:%Y-%m-%d}</b>"]
        for field, label, unit in HOVER_FIELDS:
            value = row[field]
            formatted = "—" if pd.isna(value) else f"{value:,.2f} {unit}"
            detail.append(f"{label}  {formatted}")
        hover.append("<br>".join(detail))

    def values(field):
        return [None if pd.isna(value) else float(value) for value in frame[field]]

    fig = go.Figure()
    field, label = BAR_MODES[bar_mode]
    bars = values(field)
    has_kospi200 = bool(frame["kospi200_close"].notna().any())
    fig.add_bar(
        x=days, y=bars, name=label, visible=not split,
        marker_color=["#c33645" if value is not None and value > 0 else
                      "#2857a8" if value is not None and value < 0 else "#8092a9" for value in bars],
        customdata=hover, hovertemplate="%{customdata}<extra>%{fullData.name}</extra>",
    )
    lines = [
        ("foreign_total_60ma", "20MA의 60MA", "#b76b09", not split, "y"),
        ("foreign_total_120ma", "20MA의 120MA", "#239ac4", not split, "y"),
        ("foreign_spot_net", "외국인 현물", "#b53145", split, "y"),
        ("foreign_futures_net", "외국인 선물", "#235caa", split, "y"),
        ("foreign_total_net", "현선물 합계", "#20766e", split, "y"),
        ("kospi200_close", "KOSPI200", "#15171d", has_kospi200, "y2"),
    ]
    for field, name, color, visible, axis in lines:
        fig.add_scatter(
            x=days, y=values(field), mode="lines", name=name, visible=visible, yaxis=axis,
            line={"color": color, "width": 2}, connectgaps=False,
            customdata=hover, hovertemplate="%{customdata}<extra>%{fullData.name}</extra>",
        )

    xaxis, first, last = chart_dates(days, period, visible_start, visible_end, closed_days)

    fig.update_layout(
        title={"text": TITLE, "x": 0.055, "y": 0.97, "font": {"size": 24}},
        template="plotly_white", height=670, hovermode="closest",
        paper_bgcolor="white", plot_bgcolor="white", bargap=0.35,
        font={"family": "Apple SD Gothic Neo, Malgun Gothic, Noto Sans CJK KR, sans-serif",
              "color": "#263144"},
        margin={"l": 80, "r": 85, "t": 125, "b": 125},
        legend={"orientation": "h", "x": 0, "y": -0.26},
        xaxis=xaxis,
        yaxis={"title": "외국인 순매수 (억원)", "zeroline": True, "zerolinecolor": "#8290a1",
               "showgrid": True, "gridcolor": "#e9edf3", "tickformat": ",.0f"},
        yaxis2={"title": "KOSPI200 (pt)", "side": "right", "overlaying": "y", "visible": has_kospi200,
                "showgrid": False, "zeroline": False, "tickformat": ",.0f"},
        updatemenus=[{
            "type": "buttons", "direction": "right", "showactive": True, "active": int(split),
            "x": 1, "xanchor": "right", "y": 1.05, "yanchor": "bottom",
            "buttons": [
                {"label": "통합 수급", "method": "restyle",
                 "args": [{"visible": [True, True, True, False, False, False, has_kospi200]}]},
                {"label": "현물·선물 분리", "method": "restyle",
                 "args": [{"visible": [False, False, False, True, True, True, has_kospi200]}]},
            ],
        }],
    )
    if days:
        fit_initial_y_axes(fig, first, last)
    if frame.empty or not any(any(value is not None for value in trace.y) for trace in fig.data if trace.visible):
        message = ("선택한 기간에 저장된 데이터가 없습니다." if frame.empty
                   else "표시할 이동평균 또는 지수가 없습니다. 현물·선물 분리 버튼으로 일별 수급을 볼 수 있습니다.")
        fig.add_annotation(text=message, x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False)
        if not frame.empty:
            for button in fig.layout.updatemenus[0].buttons:
                button.method = "update"
                annotations = [item.to_plotly_json() for item in fig.layout.annotations]
                button.args = (*button.args, {"annotations": [] if button.label == "현물·선물 분리"
                                              else annotations})
    return fig


def write_text(path, content):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
        temporary_path = Path(temp.name)
        try:
            temp.write(content)
            temp.close()
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


def write_png(figure, path):
    for attempt in range(3):
        try:
            figure.write_image(path, width=1400, height=670, scale=2)
            return
        except Exception as exc:
            # Kaleido can invoke the page before its local renderer script loads.
            if attempt == 2 or "kaleido_scopes is not defined" not in str(exc):
                raise


def chart_markup(figure, name, *, include_plotlyjs=True):
    return figure.to_html(
        full_html=False, include_plotlyjs=include_plotlyjs,
        post_script=RESCALE_Y_AXES,
        config={
            "scrollZoom": True, "displaylogo": False, "responsive": True,
            "toImageButtonOptions": {"format": "png", "filename": name, "scale": 2},
        },
    )


def chart_section(chart, footer, problems, *, summary=""):
    issues = "".join(f"<li>{html.escape(problem)}</li>" for problem in problems)
    status = (
        f'<details open><summary>수집 상태 메시지 {len(problems)}건</summary><ul>{issues}</ul></details>'
        if problems else ""
    )
    return f"""
{summary}
<div class="chart">{chart}</div>
<footer>{footer}
{status}
</footer>"""


def chart_page(title, content):
    css = """
    body { margin: 0; background: #f3f6fa; color: #263144;
      font: 14px/1.65 'Apple SD Gothic Neo','Malgun Gothic',sans-serif; }
    main { max-width: 1440px; margin: 24px auto; padding: 0 18px; }
    .chart { background: white; border: 1px solid #dce4ed; border-radius: 12px; overflow: hidden; }
    footer { margin-top: 14px; padding: 12px 18px; background: white;
      border: 1px solid #dce4ed; border-radius: 12px; }
    footer p { margin: 4px 0; }
    details { margin-top: 8px; }
    .report-nav { margin-bottom: 14px; }
    .report-nav a { color: #2857a8; }
    #kospi200-spot { margin-top: 28px; }
    .summary { background: white; border: 1px solid #dce4ed; border-radius: 12px;
      padding: 12px 18px; margin-bottom: 14px; overflow-x: auto; }
    table { border-collapse: collapse; width: 100%; white-space: nowrap; font-variant-numeric: tabular-nums; }
    caption { text-align: left; font-weight: bold; margin-bottom: 6px; }
    th, td { padding: 6px 12px; text-align: right; }
    th:first-child { text-align: left; }
    thead th { border-bottom: 1px solid #dce4ed; }
    """
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>{css}</style></head>
<body><main>
{content}
</main></body></html>"""


def make_report(frame, output, *, problems=(), png=False, csv=False, spot_section="", **chart_options):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    fig = build_chart(frame, **chart_options)
    complete = frame[frame["is_complete"]]
    last_complete = f"{complete.index[-1]:%Y-%m-%d}" if not complete.empty else "없음"
    updates = frame["updated_at"].dropna()
    last_updated = updates.max() if not updates.empty else None
    if last_updated:
        last_updated = pd.Timestamp(last_updated).tz_convert("Asia/Seoul").strftime("%Y-%m-%d %H:%M KST")
    sources = " · ".join(SOURCES[source] for source in ("kospi200", "spot", "futures"))
    footer = f"""
<p><b>최신 완전 거래일</b> {last_complete} · <b>완전</b> {len(complete):,}일 · <b>불완전</b>
{len(frame) - len(complete):,}일 · <b>마지막 수신</b> {last_updated or "없음"}</p>
<p><b>출처</b> {sources}</p>
<p><b>선물 범위</b> {FUTURES_SCOPE}</p>
<p>현선물 합계는 억원 단위의 합성 수급 지표입니다. 이동평균은 결측을 포함한 거래일 창에서 끊깁니다.</p>
"""
    path = output / "foreign_flow.html"
    content = chart_section(chart_markup(fig, "foreign_flow"), footer, problems)
    if spot_section:
        content = (
            f'<nav class="report-nav"><a href="#kospi200-spot">{KOSPI200_SPOT_TITLE} 보기</a></nav>'
            f'{content}<section id="kospi200-spot" aria-label="{KOSPI200_SPOT_TITLE}">{spot_section}</section>'
        )
    write_text(path, chart_page(TITLE, content))
    if csv:
        write_text(output / "foreign_flow.csv", frame.to_csv())
    if png:
        try:
            write_png(fig, output / "foreign_flow.png")
        except Exception as exc:
            raise FlowDataError(
                f"HTML 저장 완료: {path.resolve()}\n"
                f"PNG 저장 실패 ({type(exc).__name__}). kaleido와 Chrome의 실행 환경을 확인하거나 "
                "HTML의 카메라 버튼을 사용하세요."
            ) from None
    return path.resolve()


def validation_messages(connection, frame, start, end):
    # A day with no row from either vendor can be an exchange closure or an uncollected day.
    cached = {
        row[0]: row[1] == "{}"
        for row in connection.execute(
            "SELECT date, values_json FROM observations WHERE source = 'kospi' AND date BETWEEN ? AND ?",
            (start.isoformat(), end.isoformat()),
        )
    }
    indexed = set(frame.index[frame["updated_at"].notna()].strftime("%Y-%m-%d"))
    closed = {day for day, empty in cached.items() if empty}
    closed.update(day.isoformat() for day in KRX_CONFIRMED_CLOSURES if start <= day <= end)
    closed.difference_update(indexed)
    unknown = [
        day.isoformat() for day in weekdays(start, end)
        if day.isoformat() not in cached and day.isoformat() not in indexed and day.isoformat() not in closed
    ]
    messages = []
    if unknown:
        messages.append(f"거래 여부 미확인 평일 {len(unknown):,}일 ({unknown[0]} ~ {unknown[-1]})")
    for field, label, _ in HOVER_FIELDS[:3]:
        dates = frame.index[frame[field].isna()]
        if len(dates):
            messages.append(f"{label} 자료 누락 {len(dates):,}일 ({dates[0]:%Y-%m-%d} ~ {dates[-1]:%Y-%m-%d})")
    return messages, sorted(closed)


def _chart_table(frame, fields):
    """Use the chart's numeric values, including gaps, before tooltip rounding."""
    values = frame[[key for key, _ in fields]]
    return {
        "columns": ["날짜", *(label for _, label in fields)],
        "rows": [
            [day.strftime("%Y-%m-%d"), *(None if pd.isna(v) else float(v) for v in row)]
            for day, *row in values.itertuples(name=None)
        ],
    }


def generate_foreign_flow_report(output_dir, *, broker, db_path=DEFAULT_DB, export=None):
    """Refresh the chart sources in the shared cache and write an offline report."""
    start, end = DEFAULT_START, yesterday_kst()
    with closing(open_db(db_path)) as connection:
        problems = update_data(connection, start, end, broker=broker, include_kospi=False)
        frame = load_series(connection, start, end)
        findings, closed_days = validation_messages(connection, frame, start, end)
    path = make_report(frame, output_dir, problems=[*problems, *findings], closed_days=closed_days)
    if export is not None:
        fields = [(key, f"{label} ({unit})") for key, label, unit in HOVER_FIELDS]
        export["series"] = _chart_table(frame, fields)
    return path


def format_spot_amount(value, *, signed=False):
    if pd.isna(value):
        return "—"
    rounded = int(Decimal(str(value)).quantize(Decimal("1E2"), rounding=ROUND_HALF_UP))
    return f"{rounded:+,d}" if signed and rounded else f"{rounded:,d}"


SPOT_GROUPS = (
    ("kospi200_spot", "KOSPI200 전체", "#2857a8"),
    ("excluded_spot", "삼성전자·SK하이닉스 제외", "#b76b09"),
)
SPOT_PERIODS = (("", "일별"), ("_5d", "5거래일 합계"), ("_20d", "20거래일 합계"))


def kospi200_spot_section(frame, problems, closed_days, *, include_plotlyjs=True,
                         period=DEFAULT_PERIOD, visible_start=None, visible_end=None):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    days = frame.index.strftime("%Y-%m-%d").tolist()
    figure = make_subplots(
        rows=len(SPOT_PERIODS), cols=1, shared_xaxes=True, vertical_spacing=0.10,
        subplot_titles=[label for _, label in SPOT_PERIODS],
    )
    for row, (suffix, _) in enumerate(SPOT_PERIODS, start=1):
        for field, label, color in SPOT_GROUPS:
            amounts = frame[field + suffix]
            figure.add_trace(go.Scatter(
                x=days, y=[None if pd.isna(value) else float(value) for value in amounts],
                mode="lines+markers", marker={"size": 3}, line={"color": color},
                name=label, legendgroup=field, showlegend=row == 1, visible=True, connectgaps=False,
                customdata=[format_spot_amount(value) for value in amounts],
                hovertemplate="%{customdata}억원<extra>%{fullData.name}</extra>",
            ), row=row, col=1)
    xaxis, first, last = chart_dates(days, period, visible_start, visible_end, closed_days)
    rangeselector = xaxis.pop("rangeselector")
    rangeslider = xaxis.pop("rangeslider")
    figure.update_xaxes(**xaxis)
    figure.update_xaxes(rangeselector=rangeselector, row=1, col=1)
    figure.update_xaxes(rangeslider=rangeslider, row=len(SPOT_PERIODS), col=1)
    figure.update_yaxes(
        title_text="억원", tickformat=",.0f", rangemode="tozero", fixedrange=True,
        zeroline=True, zerolinecolor="#394554", zerolinewidth=3,
    )
    figure.update_layout(
        title={"text": KOSPI200_SPOT_TITLE, "x": 0.055}, template="plotly_white",
        height=970, margin={"l": 80, "r": 35, "t": 140, "b": 120}, hovermode="x unified",
        font={"family": "Apple SD Gothic Neo, Malgun Gothic, Noto Sans CJK KR, sans-serif"},
        legend={"orientation": "h", "y": -0.19},
    )
    if days:
        fit_initial_y_axes(figure, first, last)

    summary = ""
    if days:
        latest = frame.iloc[-1]
        headers = "".join(f'<th scope="col">{label}</th>' for _, label in SPOT_PERIODS)
        rows = ""
        for field, label, _ in SPOT_GROUPS:
            cells = []
            for suffix, _ in SPOT_PERIODS:
                amount = format_spot_amount(latest[field + suffix], signed=True)
                cells.append(f"<td>{amount}</td>")
            rows += f'<tr><th scope="row">{label}</th>{"".join(cells)}</tr>'
        summary = f"""
<div class="summary"><table>
<caption>{days[-1]} 기준 외국인 현물 순매수 (억원)</caption>
<thead><tr><th scope="col">구분</th>{headers}</tr></thead>
<tbody>{rows}</tbody></table></div>"""
    sources = " · ".join(SOURCES[source] for source in KOSPI200_SPOT_SOURCES)
    footer = f"""
<p><b>제외 합계</b> KOSPI200 순매수액에서 삼성전자(005930)와 SK하이닉스(000660)의 순매수액을 차감합니다.</p>
<p>KRX 현물 기준입니다. 5일·20일은 해당일을 포함한 거래일 합계이며 입력값이 빠진 구간은 비워 둡니다.</p>
<p>요약표와 그래프 툴팁의 금액은 100억원 단위로 반올림합니다.</p>
<p><b>출처</b> {sources}</p>"""
    chart = chart_markup(figure, "kospi200_foreign_spot", include_plotlyjs=include_plotlyjs)
    return chart_section(chart, footer, problems, summary=summary)


def generate_kospi200_spot_report(output_dir, *, broker, db_path=DEFAULT_DB, export=None):
    with closing(open_db(db_path)) as connection:
        frame, problems, closed_days = kospi200_spot_series(
            connection, DEFAULT_START, yesterday_kst(), broker=broker,
        )
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "kospi200_foreign_spot.html"
    write_text(path, chart_page(KOSPI200_SPOT_TITLE, kospi200_spot_section(frame, problems, closed_days)))
    if export is not None:
        fields = [(key + suffix, f"{label} {period} (억원)")
                  for suffix, period in SPOT_PERIODS for key, label, _ in SPOT_GROUPS]
        export["series"] = _chart_table(frame, fields)
    return path.resolve()


def cli(argv=None):
    parser = argparse.ArgumentParser(description="외국인 선현물 동향 (한국 시각 전일까지)")
    parser.add_argument("command", choices=("init", "update", "chart", "validate"))
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--start", type=parse_day, default=DEFAULT_START, help="수집·계산 시작일")
    parser.add_argument("--end", type=parse_day, default=yesterday_kst(), help="수집·계산 종료일")
    parser.add_argument("--refresh-recent", action="store_true", help="최근 확정 5거래일 재조회")
    parser.add_argument("--period", choices=PERIODS, default=DEFAULT_PERIOD)
    parser.add_argument("--from", dest="visible_start", type=parse_day, help="차트 표시 시작일")
    parser.add_argument("--to", dest="visible_end", type=parse_day, help="차트 표시 종료일")
    parser.add_argument("--bar", choices=BAR_MODES, default="20ma")
    parser.add_argument("--split", action="store_true")
    parser.add_argument("--png", action="store_true")
    parser.add_argument("--csv", action="store_true")
    parser.add_argument("--open", dest="open_browser", action="store_true")
    options = parser.parse_args(argv)
    if not options.start <= options.end <= yesterday_kst():
        parser.error("수집·계산 기간은 시작일부터 한국 시각 어제까지 지정하세요.")
    visible_start = options.visible_start or options.start
    visible_end = options.visible_end or options.end
    if not options.start <= visible_start <= visible_end <= options.end:
        parser.error("차트 표시 기간을 수집·계산 기간 안에서 지정하세요.")

    writes_html = options.command == "chart" or options.open_browser or options.csv or options.png
    try:
        with closing(open_db(options.db)) as connection:
            problems = []
            if options.command in ("init", "update"):
                problems = update_data(
                    connection, options.start, options.end, refresh_recent=options.refresh_recent,
                    include_kospi200_spot=True,
                )
            frame = load_series(connection, options.start, options.end)
            findings, closed = validation_messages(connection, frame, options.start, options.end)
            if writes_html:
                spot_frame, spot_problems, spot_closed = kospi200_spot_series(connection, options.start, options.end)
        problems.extend(findings)
        if options.command in ("init", "update", "validate"):
            print(f"완전 {int(frame['is_complete'].sum()):,}일 / 관측 {len(frame):,}일")
            for problem in problems:
                print(problem)

        if writes_html:
            spot_section = kospi200_spot_section(
                spot_frame, spot_problems, spot_closed, include_plotlyjs=False,
                period=options.period, visible_start=options.visible_start, visible_end=options.visible_end,
            )
            path = make_report(
                frame, options.output_dir, problems=problems, closed_days=closed,
                spot_section=spot_section,
                period=options.period, bar_mode=options.bar, split=options.split,
                visible_start=options.visible_start, visible_end=options.visible_end,
                png=options.png, csv=options.csv,
            )
            print(f"외국인 선현물 동향 HTML · {path}")
            if options.open_browser:
                webbrowser.open(path.as_uri())
        return int(bool(problems) or frame.empty or (writes_html and bool(spot_problems)))
    except FlowDataError as exc:
        print(exc)
    except ImportError:
        print("차트 패키지를 설치하세요. python -m pip install -r requirements.txt")
    except sqlite3.Error as exc:
        print(f"외국인 선현물 데이터베이스 오류 ({type(exc).__name__})")
    except OSError as exc:
        print(f"외국인 선현물 파일 처리 오류 ({type(exc).__name__})")
    return 1


if __name__ == "__main__":
    raise SystemExit(cli())
