"""Text counterparts of the full market dashboard. No quote, account or network access."""

import json
from pathlib import Path
import re

from bs4 import BeautifulSoup

from quant.foreign_flow_report import write_text


STOCK_LINK = re.compile(r"/stock-info/([A-Za-z0-9]{6})$")
RECENT_ROWS = 20
GUIDE = (
    "생성 시각과 각 자료의 기준일은 다를 수 있습니다. 종목코드는 앞의 0을 포함한 문자열입니다. "
    "표는 열 순서대로 읽고, 표시값의 부호와 단위를 유지합니다. 시계열은 날짜 오름차순의 차트 원값입니다. "
    "null, —, -는 결측이며 0과 구분합니다. 보고서 미생성과 조건 충족 종목 없음도 구분합니다."
)


def _text(tag):
    return " ".join(tag.get_text(" ", strip=True).split())


def _table(table):
    """Preserve displayed precision and row headers. Some lists identify stocks only by link."""
    columns, rows, codes = [], [], []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        if all(cell.name == "th" for cell in cells):
            columns = [_text(cell) for cell in cells]
            continue
        link = tr.find("a", href=STOCK_LINK)
        code = STOCK_LINK.search(link["href"]).group(1) if link else None
        if link and link.small and _text(link.small) == code:
            link.small.decompose()
        codes.append(code)
        rows.append([_text(cell) for cell in cells])

    if not columns and rows:
        columns = ["종목명"] if len(rows[0]) == 1 else [f"열{i+1}" for i in range(len(rows[0]))]
    if any(codes) and not {"티커", "종목코드"}.intersection(columns):
        columns.insert(0, "종목코드")
        for row, code in zip(rows, codes):
            row.insert(0, code)
    if any(len(row) != len(columns) for row in rows):
        raise ValueError("inconsistent table width")
    result = {"columns": columns, "rows": rows}
    if table.caption:
        result["caption"] = _text(table.caption)
    return result


def _read_page(path):
    """Read only report content, in document order, without scripts, styles or link URLs."""
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    body = soup.body or soup
    diagnostics = []
    for detail in body.select("details.diagnostic"):
        stock = _text(detail.summary)
        code = re.search(r"\(([A-Za-z0-9]{6})\) · ", stock)
        diagnostics.append({
            "ticker": code.group(1) if code else None,
            "stock": stock,
            "conditions": _table(detail.table),
            "reasons": _text(detail.p),
        })
        detail.decompose()

    # The MA200 table is populated by JavaScript. Its real rows come from screening below.
    for placeholder in body.select("#stock-table, .metrics-grid"):
        placeholder.decompose()
    blocks = []
    for tag in body.select("h1,h2,.section-header,.card,.timestamp,.chart-title,.chart-desc:not(details),"
                           "main > small,p,summary,.info-card,li,table"):
        if tag.name == "li" and tag.find_parent(class_="info-card"):
            continue
        if tag.name == "table":
            blocks.append(_table(tag))
        elif value := _text(tag):
            heading = tag.name in ("h1", "h2", "h3") or "section-header" in tag.get("class", ())
            blocks.append({"heading" if heading else "text": value})
    if not blocks and _text(body):
        blocks.append({"text": _text(body)})
    if not blocks:
        raise ValueError("empty report")
    return blocks, diagnostics


def _breadth(data, blocks):
    metrics, screening = data["metrics"], data["screening"]
    assessment = metrics["assessment"]
    change = metrics["kospi_change_pct"]
    if change is not None:
        blocks.append({"text": f"KOSPI 전일 대비 {metrics['kospi_change']:+.2f}pt ({change:+.2f}%)"})
    blocks.append({"text": f"동일가중지수 200일선 {metrics['ewi']['label']} · 상회 종목 비율 "
                           f"{metrics['ratio']['label']} · {assessment['label']} · {assessment['description']}"})
    blocks.append({"heading": "MA200 관측 후보 (확정 매매 신호 아님)"})
    blocks.append({"text": screening["error"] or
                   f"평가일 {screening['evaluation_date']} · 대상 {screening['universe_count']}종목 · "
                   f"충족 {screening['pass_count']}종목 · 상위 {len(screening['recommendations'])}종목 표시"})
    if screening["stale_sessions"]:
        blocks.append({"text": f"DB가 최신 KOSPI 관측일보다 {screening['stale_sessions']}거래일 이전입니다."})
    recommendations = []
    for item in screening["recommendations"]:
        m = item["metrics"]
        recommendations.append([
            item["rank"], item["ticker"], item["name"], m["close"], m["distance_ma200_pct"],
            m["slope_ma60_pct"], m["slope_ma200_pct"], m["rs60_pp"], m["foreign_flow_20d"],
            m["institution_flow_20d"], m["volume_ratio"], item["breakout_status"],
        ])
    if recommendations:
        blocks.append({
            "columns": ["순위", "종목코드", "종목명", "종가(원)", "200일선 이격도(%)", "60일선 기울기(%)",
                        "200일선 기울기(%)", "RS60(%p)", "외국인 20일(주)", "기관 20일(주)", "거래량(배)",
                        "당일 돌파 및 거래량 충족"],
            "rows": recommendations,
        })
    blocks.extend({"text": note} for note in screening["limitations"])
    for label, key in [("판정", "status_counts"), ("제외 사유(중복)", "reason_counts")]:
        if screening[key]:
            blocks.append({"text": label + " · " + " · ".join(f"{k} {v}" for k, v in screening[key].items())})

    fields = ["date", "kospi", "kospi_norm", "ewi", "ewi_norm", "ewi_ma200_norm", "breadth_ratio"]
    return {
        "columns": ["날짜", "KOSPI(pt)", "KOSPI(정규화)", "EWI", "EWI(정규화)",
                    "EWI 200일선(정규화)", "200일선 상회 비율(%)"],
        "rows": [[point[key] for key in fields] for point in data["series"]],
    }


def build_report(cards, generated_at, directory=Path("reports")):
    """Follow this run's dashboard manifest only, never glob previously generated reports."""
    reports = {}
    for card in cards:
        key, filename = card["id"], card["filename"]
        report = {"title": card["title"], "description": card["desc"], "source": filename}
        reports[key] = report
        if not filename:
            report["status"] = "unavailable"
            continue
        try:
            blocks, diagnostics = _read_page(directory / filename)
            report.update(status="ok", blocks=blocks)
            if diagnostics:
                report["diagnostics"] = diagnostics
            if key == "breadth":
                data = card["data"]
                report.update(series=_breadth(data, blocks), metrics=data["metrics"],
                              screening=data["screening"])
            elif key in ("foreign_flow", "kospi200_spot"):
                report["series"] = card["data"]["series"]
            # A corrupt section must not prevent delivery of the other reports.
            json.dumps(report, allow_nan=False)
        except Exception as exc:
            print(f"AI 보고서 변환 실패: {key} ({type(exc).__name__})")
            reports[key] = {"title": card["title"], "description": card["desc"],
                            "source": filename, "status": "export_error"}
    return {
        "schema_version": 1, "generated_at": generated_at, "guide": GUIDE,
        "format": "reports의 항목은 대시보드 순서입니다. blocks는 원문 순서의 제목·본문·표입니다. 표와 series는 columns 순서의 rows 배열입니다. "
                  "breadth.screening.results는 MA200 전 종목 결과, qullamaggie.diagnostics는 종목별 조건 판정입니다. "
                  "ok는 변환 성공, unavailable은 원본 미생성, export_error는 변환 실패입니다. 수집 상태는 본문을 확인하세요.",
        "reports": reports,
    }


def _markdown_table(table):
    def cell(value):
        text = "—" if value is None else str(value)
        return text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")

    def line(values):
        return "| " + " | ".join(map(cell, values)) + " |"

    lines = [line(table["columns"]), line(["---"] * len(table["columns"]))]
    lines.extend(line(row) for row in table["rows"])
    return "\n".join(lines)


def markdown(document):
    sections = [
        "# 시장 추세 전체 분석", f"생성 일시 {document['generated_at']}", document["guide"],
        f"이 파일은 주요 표와 시계열별 최근 {RECENT_ROWS}행을 담습니다. 전체 시계열과 MA200·쿨라매기 "
        "종목별 상세 진단은 같은 실행의 market_report.json에 있습니다.",
    ]
    for index, report in enumerate(document["reports"].values(), 1):
        sections.extend([f"## {index}. {report['title']}", report["description"]])
        if report["status"] != "ok":
            sections.append("원본 보고서 미생성" if report["status"] == "unavailable" else "변환 실패 · HTML 확인 필요")
            continue
        for block in report["blocks"]:
            if "columns" in block:
                if "caption" in block:
                    sections.append(block["caption"])
                sections.append(_markdown_table(block))
            elif "heading" in block:
                sections.append("### " + block["heading"])
            else:
                sections.append(block["text"])
        if "series" in report:
            series = report["series"]
            rows = series["rows"]
            if rows:
                sections.append(f"### 차트 원값 · 전체 {len(rows)}행 중 최근 {min(len(rows), RECENT_ROWS)}행")
                sections.append(_markdown_table({**series, "rows": rows[-RECENT_ROWS:]}))
            else:
                sections.append("차트 데이터 없음")
    return "\n\n".join(sections) + "\n"


def export_reports(cards, generated_at, archive_dir, value_analysis=None):
    document = build_report(cards, generated_at)
    if value_analysis is not None:
        document["schema_version"] = 2
        document["format"] += " value_analysis.stocks에 종목별 가치 분석과 코스닥 상세 진단이 있습니다."
        try:
            json.dumps(value_analysis, allow_nan=False)
            document["value_analysis"] = value_analysis
        except (TypeError, ValueError):
            document["value_analysis"] = {"status": "error", "errors": ["INVALID_VALUE_DATA"], "stocks": []}
    files = {
        "market_report.json": json.dumps(document, ensure_ascii=False, allow_nan=False, indent=1) + "\n",
        "market_report.md": markdown(document),
    }
    try:
        archive_dir.mkdir(parents=True, exist_ok=True)
        for name, content in files.items():
            write_text(archive_dir / name, content)
        print(f"AI 보고서 저장 완료: {archive_dir.resolve()}")
    except OSError as exc:
        print(f"AI 보고서 로컬 저장 실패 ({type(exc).__name__}) · ZIP에 포함합니다.")
    return files
