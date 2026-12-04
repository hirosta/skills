#!/usr/bin/env python3
"""日本語の業務表を点検し、指定時に新しいCSVへ書き出す。"""

import argparse
import csv
import posixpath
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

FULLWIDTH = "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ"
ASCII = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
ALNUM = str.maketrans(FULLWIDTH, ASCII)
PARSE_WIDTH = str.maketrans("，．％＋－（）／", ",.%+-()/")
MISSING = {"", "-", "―", "なし", "不明"}
ID_HEADER = re.compile(r"コード|番号|[品型]番|識別子|電話|内線|郵便|口座|(?:^|[ _（(])id(?:$|[ _）)])", re.I)
UNIT = r"千円|円|個|%"
NUMBER = re.compile(
    rf"(?P<number>[+-]?(?:[0-9]{{1,3}}(?:,[0-9]{{3}})+|[0-9]+)(?:\.[0-9]+)?"
    rf"(?:[eE][+-]?[0-9]+)?)[ \t]*(?P<unit>{UNIT})?"
)
ERA = re.compile(
    r"(令和|平成|[RH])(元|[0-9]{1,2})(?:年([0-9]{1,2})月([0-9]{1,2})日|"
    r"([./-])([0-9]{1,2})\5([0-9]{1,2}))", re.I
)
WESTERN = re.compile(
    r"([0-9]{4})(?:年([0-9]{1,2})月([0-9]{1,2})日|([/.-])([0-9]{1,2})\4([0-9]{1,2}))"
)
YEARLESS = re.compile(r"(?:[0-9]{1,2}月[0-9]{1,2}日|[0-9]{1,2}/[0-9]{1,2})")
ERAS = {
    "令和": (date(2019, 5, 1), date.max),
    "平成": (date(1989, 1, 8), date(2019, 4, 30)),
}
METADATA = re.compile(r"^(?:作成(?:日|日時)?|更新(?:日|日時)?|出力(?:日|日時)?|対象期間)(?:$|[:： \u3000])")
TOTAL_NOTE = re.compile(r"^(?:(?:小計|合計|総計|総合計)(?:$|[:： \u3000])|注(?:記|釈|意)(?:$|[:： \u3000])|※)")
MONTH_HEADER = re.compile(r"(?:[0-9]{4}年)?(?:0?[1-9]|1[0-2])月(?:$|[（(])")
SHOP_HEADER = re.compile(r"(?:.+(?:店舗|支店|営業所|店)(?:$|[（(])|(?:店舗|支店|営業所)[-_ A-Za-z0-9])")
REGISTRATION = re.compile(r"株式会社|[（(]株[）)]|㈱")
HEADER_FIELD = re.compile(r"(?:日付|年月日|氏名|名称|番号|コード|金額|単価|数量|件数|区分|状態)(?:$|[（(])")


@dataclass
class Cell:
    value: str
    kind: str = "text"
    color: str = ""


@dataclass
class Sheet:
    name: str
    rows: dict = field(default_factory=dict)
    merges: list = field(default_factory=list)
    conditional: list = field(default_factory=list)
    csv: bool = False


def clean_text(value):
    return value.strip().translate(ALNUM)


def parse_width(value):
    return clean_text(value).translate(PARSE_WIDTH)


def date_info(value):
    """日付の表記と、実在する年月日のときだけISOの値を返す。"""
    value = parse_width(value)
    match = ERA.fullmatch(value)
    if match:
        era, year, month_ja, day_ja, separator, month, day = match.groups()
        era = {"R": "令和", "H": "平成"}.get(era.upper(), era)
        start, end = ERAS[era]
        year = 1 if year == "元" else int(year)
        result = calendar_date(start.year + year - 1, month_ja or month, day_ja or day)
        valid = year > 0 and result is not None and start <= result <= end
        return f"{era}（{separator or '年月日'}）", result.isoformat() if valid else None

    match = WESTERN.fullmatch(value)
    if match:
        year, month_ja, day_ja, separator, month, day = match.groups()
        result = calendar_date(int(year), month_ja or month, day_ja or day)
        if result and result.isoformat() == value:
            return "ISO", value
        return f"西暦（{separator or '年月日'}）", result.isoformat() if result else None

    if YEARLESS.fullmatch(value):
        return "年なし", None
    return "", None


def calendar_date(year, month, day):
    try:
        return date(year, int(month), int(day))
    except ValueError:
        return None


def address(row, column):
    name = ""
    while column:
        column, letter = divmod(column - 1, 26)
        name = chr(ord("A") + letter) + name
    return f"{name}{row}"


def coordinates(reference):
    match = re.fullmatch(r"([A-Z]{1,3})([1-9][0-9]{0,6})", reference)
    if not match:
        raise ValueError("セル番地が不正です。")
    letters, row = match.groups()
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - ord("A") + 1
    row = int(row)
    if row > 1048576 or column > 16384:
        raise ValueError("セル番地がExcelの範囲外です。")
    return row, column


def read_csv(path):
    data = path.read_bytes()
    try:
        source = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        source = data.decode("shift_jis")
    if "\0" in source:
        raise ValueError("CSVにNUL文字が含まれています。文字コードを確かめてください。")
    rows = {
        row: {column: Cell(value) for column, value in enumerate(values, 1)}
        for row, values in enumerate(csv.reader(StringIO(source, newline=""), strict=True), 1)
    }
    return [Sheet("CSV", rows, csv=True)]


def read_xml(archive, part):
    root = ET.fromstring(archive.read(part))
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    return root


def relationships(archive, part):
    folder, filename = posixpath.split(part)
    rels = posixpath.join(folder, "_rels", f"{filename}.rels") if part else "_rels/.rels"
    result = {}
    for item in read_xml(archive, rels):
        if item.get("TargetMode") == "External":
            continue
        target = item.attrib["Target"]
        target = target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
        result[item.attrib["Id"]] = (item.attrib["Type"].rsplit("/", 1)[-1], posixpath.normpath(target))
    return result


def part_for(rels, kind):
    return next((target for part_kind, target in rels.values() if part_kind == kind), None)


def rich_text(node):
    if node is None:
        return ""
    return "".join(item.text or "" for item in node.findall("t") + node.findall("r/t"))


def nondefault_font(font):
    color = font.find("color")
    return color is not None and not (
        color.get("auto") in {"1", "true"}
        or (color.get("theme") == "1" and not float(color.get("tint", "0")))
        or color.get("rgb", "").upper() in {"00000000", "FF000000"}
        or color.get("indexed") in {"8", "64"}
    )


def number_format(format_id, custom):
    if format_id in {18, 19, 20, 21, 32, 33, 45, 46, 47, 55, 56}:
        return "time"
    if format_id in {14, 15, 16, 17, 22, *range(27, 37), *range(50, 59)}:
        return "date"
    code = custom.get(format_id, "")
    code = re.sub(r'"[^"]*"|\\.|_.|\*.|\[[^\]]+\]', "", code).lower()
    if format_id in {9, 10} or "%" in code:
        return "percent"
    if code != "general" and re.search(r"[ydg]", code):
        return "date"
    if re.search(r"[hs]|m+:", code) or re.search(r"\[[hms]+\]", custom.get(format_id, "").lower()):
        return "time"
    return ""


def read_styles(root):
    if root is None:
        return [("", "")]
    fonts = root.findall("fonts/font")
    fills = root.findall("fills/fill")
    custom = {int(item.attrib["numFmtId"]): item.attrib["formatCode"] for item in root.findall("numFmts/numFmt")}
    styles = []
    base_styles = root.findall("cellStyleXfs/xf")
    for style in root.findall("cellXfs/xf"):
        base_id = int(style.get("xfId", "0"))
        base = base_styles[base_id] if base_id < len(base_styles) else {}
        color = []
        font = int(style.get("fontId", base.get("fontId", "0")))
        fill = int(style.get("fillId", base.get("fillId", "0")))
        if fonts and nondefault_font(fonts[font]):
            color.append("文字色")
        if fills:
            pattern = fills[fill].find("patternFill")
            if fills[fill].find("gradientFill") is not None or (
                pattern is not None and pattern.get("patternType", "none") != "none"
            ):
                color.append("塗りつぶし")
        fmt = number_format(int(style.get("numFmtId", base.get("numFmtId", "0"))), custom)
        styles.append(("・".join(color), fmt))
    return styles or [("", "")]


def excel_date(value, date_1904, fmt):
    """日付の実値をISOで表し、存在しない1900年2月29日は判別する。"""
    try:
        if fmt == "time":
            return value, "time_serial"
        serial = float(value)
        if not date_1904 and 60 <= serial < 61:
            return value, "date_error"
        origin = datetime(1904, 1, 1) if date_1904 else datetime(1899, 12, 31)
        offset = serial - 1 if not date_1904 and serial >= 61 else serial
        result = origin + timedelta(days=offset)
        if result.time() != datetime.min.time():
            return result.isoformat(), "datetime"
        return result.date().isoformat(), "date"
    except (ValueError, OverflowError):
        return value, "date_error"


def read_cell(node, strings, styles, date_1904):
    value = node.findtext("v", "")
    kind = node.get("t", "n")
    color, fmt = styles[int(node.get("s", "0"))]
    if kind == "s":
        index = int(value)
        if index < 0:
            raise ValueError("共有文字列の番号が不正です。")
        value = strings[index]
    elif kind == "inlineStr":
        value = rich_text(node.find("is"))
    if node.find("f") is not None:
        return Cell(value, "formula", color)
    if kind == "n" and value and fmt == "percent":
        kind = "percent"
    elif kind == "n" and value and fmt:
        value, kind = excel_date(value, date_1904, fmt)
    elif kind == "b":
        value = {"0": "FALSE", "1": "TRUE"}[value]
    elif kind == "d":
        kind = "date" if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) else "datetime"
    elif kind not in {"n", "e"}:
        kind = "text"
    return Cell(value, kind, color)


def read_sheet(root, name, strings, styles, date_1904):
    sheet = Sheet(name)
    sheet.merges = [node.attrib["ref"] for node in root.findall("mergeCells/mergeCell")]
    sheet.conditional = [node.attrib["sqref"] for node in root.findall("conditionalFormatting")]
    row_number = 0
    for row in root.findall("sheetData/row"):
        row_number = int(row.get("r", str(row_number + 1)))
        column = 0
        for node in row.findall("c"):
            reference = node.get("r", address(row_number, column + 1))
            cell_row, column = coordinates(reference)
            if cell_row != row_number:
                raise ValueError("行とセルの番地が一致しません。")
            cell = read_cell(node, strings, styles, date_1904)
            if cell.value or cell.color or cell.kind == "formula":
                sheet.rows.setdefault(row_number, {})[column] = cell
    return sheet


def read_xlsx(path):
    with ZipFile(path) as archive:
        workbook_part = part_for(relationships(archive, ""), "officeDocument")
        if workbook_part is None:
            raise ValueError("ブックの定義がありません。")
        workbook = read_xml(archive, workbook_part)
        rels = relationships(archive, workbook_part)
        props = workbook.find("workbookPr")
        date_1904 = props is not None and props.get("date1904") in {"1", "true"}
        strings_part = part_for(rels, "sharedStrings")
        strings = [rich_text(item) for item in read_xml(archive, strings_part)] if strings_part else []
        styles_part = part_for(rels, "styles")
        styles = read_styles(read_xml(archive, styles_part) if styles_part else None)
        sheets = []
        for entry in workbook.findall("sheets/sheet"):
            relation = next((value for key, value in entry.attrib.items() if key.endswith("}id")), "")
            kind, target = rels[relation]
            if kind == "worksheet":
                root = read_xml(archive, target)
                sheets.append(read_sheet(root, entry.attrib["name"], strings, styles, date_1904))
        return sheets


def occupied(cell):
    return bool(cell.value.strip()) or cell.kind in {"formula", "e"}


def cell_at(row, column):
    return row[column] if column in row else Cell("")


def gaps(numbers):
    numbers = sorted(numbers)
    for left, right in zip(numbers, numbers[1:]):
        if right - left > 1:
            yield left + 1, right - 1


def area(first, last):
    return first if first == last else f"{first}:{last}"


def approx_number(value):
    return bool(re.search(r"[0-9]", value) and re.search(r"約|[〜～~]|以上|以下|未満|超", value))


def number_like(value):
    value = parse_width(value)
    return NUMBER.fullmatch(value) is not None or approx_number(value)


def check_structure(sheet, active, report):
    """先頭付近の候補を見つけ、列ごとの点検に使う見出しを返す。"""
    if not active:
        report("×", "A1", "値のあるセルがありません。")
        return None, set(), False

    columns = {column for _, row in active for column in row}
    row_gaps = list(gaps(row for row, _ in active))
    column_gaps = list(gaps(columns))
    for first, last in row_gaps:
        report("×", area(address(first, min(columns)), address(last, min(columns))), "表の間に空行があります。")
    for first, last in column_gaps:
        report("×", area(address(active[0][0], first), address(active[0][0], last)), "表の間に空列があります。")

    extra = set()
    header_index = 0
    for index, (row, cells) in enumerate(active[:3]):
        if index + 1 >= len(active):
            break
        first = clean_text(cells[min(cells)].value)
        next_row = active[index + 1][1]
        metadata = METADATA.match(first) and (
            ":" in first or "：" in first
            or (len(cells) == 2 and any(date_info(cell.value)[0] for cell in cells.values()))
        )
        if not metadata and not (len(cells) == 1 and len(next_row) > 1):
            break
        report("△", address(row, min(cells)), "題名・作成日などの行の候補です。")
        extra.add(row)
        header_index += 1

    header_row, headers = active[header_index]
    stacked = False
    for index in range(header_index + 1, min(header_index + 3, len(active) - 1)):
        row, cells = active[index]
        if row != active[index - 1][0] + 1:
            break
        header_like = all(
            not number_like(cell.value) and not date_info(cell.value)[0]
            for cell in cells.values()
        )
        if not (len(cells) >= 2 and header_like):
            break
        same_group = len(headers) < len(cells) or len({cell.value for cell in headers.values()}) < len(headers)
        typed_data = any(
            number_like(cell.value) or date_info(cell.value)[0]
            for _, following in active[index + 1:header_index + 4]
            for cell in following.values()
        )
        field_labels = any(HEADER_FIELD.fullmatch(clean_text(cell.value)) for cell in cells.values())
        if same_group or (field_labels and typed_data):
            report("△", address(row, min(cells)), "複数行の見出しの候補です。")
            extra.add(header_row)
            header_row, headers = row, cells
            stacked = True
        else:
            break

    labels = [(column, parse_width(cell.value)) for column, cell in sorted(headers.items())]
    for pattern, label in [(MONTH_HEADER, "月"), (SHOP_HEADER, "店舗")]:
        matches = [column for column, value in labels if pattern.match(value)]
        if len(matches) >= 2:
            report("△", area(address(header_row, matches[0]), address(header_row, matches[-1])),
                   f"{label}が列に並ぶ横持ちの候補です。縦持ちへの組み替えを検討してください。")

    for row, cells in active:
        if row == header_row or row in extra:
            continue
        column = min(cells)
        if TOTAL_NOTE.match(clean_text(cells[column].value)):
            extra.add(row)
            report("×", address(row, column), "小計・合計・注記の行の候補です。")

    header_values = {column: clean_text(cell.value) for column, cell in headers.items()}
    for row, cells in active:
        if row <= header_row or row in extra:
            continue
        if {column: clean_text(cell.value) for column, cell in cells.items()} == header_values:
            extra.add(row)
            report("△", address(row, min(cells)), "見出しの繰り返しです。表が複数あるか確かめてください。")

    safe_header = (
        header_index == 0 and not stacked and not extra and not sheet.merges
        and not row_gaps and not column_gaps and set(headers) == columns
        and len(set(header_values.values())) == len(headers)
        and all(cell.kind == "text" and not number_like(cell.value) for cell in headers.values())
    )
    return header_row, extra, safe_header


def check_cell(cell, label, report):
    value = cell.value
    if cell.color:
        report("△", label, f"{cell.color}があります。色に意味があるか確かめてください。")
    messages = {
        "formula": "数式があります。式と計算結果を確かめてください。",
        "e": "Excelのエラー値です。",
        "date_error": "Excelの日付を変換できません。要確認。",
        "time_serial": "時刻・経過時間の書式があります。単位を確かめてください。",
        "percent": "Excelのパーセント書式です。CSVで使う値の尺度を確かめてください。",
    }
    if cell.kind in messages:
        report("△", label, messages[cell.kind])
        return
    if value != value.strip():
        report("△", label, "前後に空白があります。")
    if value.translate(ALNUM) != value:
        report("△", label, "全角英数字があります。")
    if re.search(r"[\uff66-\uff9f]", value):
        report("△", label, "半角カナがあります。")
    if re.search(r"\S(?: {2,}|\t+|　+)\S", value):
        report("△", label, "空白で位置をそろえている可能性があります。")
    if "\r" in value or "\n" in value:
        report("△", label, "セル内改行があります。値を分けるか確かめてください。")
    if not date_info(value)[0] and re.search(r"[^、/／\s]\s*[、/／]\s*[^、/／\s]", value):
        report("△", label, "区切り文字があります。複数の値か確かめてください。")


def check_dates(entries, column, report, changes, identifier, csv_input):
    formats = []
    for row, cell in entries:
        if cell.kind not in {"text", "date", "datetime"}:
            continue
        fmt, iso = date_info(cell.value)
        if cell.kind == "datetime":
            formats.append((row, "日時"))
            continue
        if not fmt:
            continue
        if cell.kind == "date":
            fmt = "Excelの日付"
        elif fmt == "ISO" and not csv_input:
            fmt = "文字列（ISO）"
        formats.append((row, fmt))
        label = address(row, column)
        if not iso:
            report("△", label, "年がないか、暦に合わない日付です。要確認。")
        elif fmt.startswith(("令和", "平成")):
            report("△", label, "和暦の表記です。西暦のYYYY-MM-DDにそろえてください。")
            if not identifier:
                changes[row, column] = iso
        elif fmt.startswith(("西暦", "文字列")) or (fmt == "ISO" and clean_text(cell.value) != iso):
            report("△", label, "文字列の日付です。西暦のYYYY-MM-DDにそろえてください。")
    if len({fmt for _, fmt in formats}) > 1:
        report("△", area(address(formats[0][0], column), address(formats[-1][0], column)),
               "日付の表記が混在しています。")


def check_missing(entries, column, report, data_rows):
    markers = {""} if len(entries) < len(data_rows) else set()
    for _, cell in entries:
        if cell.kind not in {"text", "n"}:
            continue
        value = parse_width(cell.value)
        if value in MISSING:
            markers.add(value)
        elif re.fullmatch(r"[+-]?0(?:\.0+)?", value):
            markers.add("0")
    if len(markers) > 1:
        report("△", area(address(data_rows[0], column), address(data_rows[-1], column)),
               "欠損かもしれない表記が混在しています。空欄や0の意味を確かめてください。")


def check_company_names(entries, column, report):
    variants = defaultdict(dict)
    for row, cell in entries:
        value = clean_text(cell.value)
        match = REGISTRATION.search(value)
        if match:
            key = REGISTRATION.sub("", value).strip()
            if key:
                variants[key].setdefault(value, row)
    for spellings in variants.values():
        if len(spellings) > 1:
            rows = sorted(spellings.values())
            report("△", area(address(rows[0], column), address(rows[-1], column)),
                   "法人名の表記揺れの候補です。正式表記を確かめてください。")


def digits_with_leading_zero(value):
    return re.match(r"[+-]?0[0-9]", value) is not None


def check_numbers(entries, column, header_row, header, report, changes, safe_header, csv_input):
    heading = parse_width(header)
    if ID_HEADER.search(heading):
        return
    header_unit = re.search(rf"(?:\(({UNIT})\)|(?<![万億])({UNIT}))$", heading)
    expected = (header_unit[1] or header_unit[2]) if header_unit else None
    candidates = []
    for row, cell in entries:
        value = parse_width(cell.value)
        if value not in MISSING:
            match = NUMBER.fullmatch(value) if cell.kind in {"text", "n"} else None
            candidates.append((row, cell, value, match))
    if not candidates:
        return
    matches = [match for _, _, _, match in candidates if match is not None]
    recognized = sum(
        match is not None or (cell.kind == "text" and approx_number(value))
        for _, cell, value, match in candidates
    )
    quantitative = bool(re.search(r"金額|単価|数量|個数|件数|売上|費用|残高|割合|比率|税額|合計|小計", heading))
    if not (expected or quantitative or recognized * 2 >= len(candidates)):
        return

    explicit = {match["unit"] for match in matches if match["unit"]}
    all_numeric = len(matches) == len(candidates)
    unique_unit = next(iter(explicit)) if len(explicit) == 1 else None
    without_unit = expected is None and not re.search(r"\([^()]*\)$|万円$|億円$", heading)
    unit_confirmed = unique_unit and (
        expected == unique_unit or (without_unit and all(match["unit"] == unique_unit for match in matches))
    )
    move_unit = safe_header and all_numeric and unit_confirmed and all(
        not digits_with_leading_zero(match["number"]) for match in matches
    )
    if explicit and not unit_confirmed:
        report("△", address(header_row, column), "単位の混在・省略・見出しとの不一致があります。要確認。")
    if move_unit and expected is None:
        changes[header_row, column] = f"{clean_text(header)}（{unique_unit}）"

    for row, cell, value, match in candidates:
        label = address(row, column)
        if match is None:
            if cell.kind == "text" and approx_number(value):
                report("△", label, "約・範囲・上下限を含む数値です。意味を確かめてください。")
            elif cell.kind == "text":
                report("△", label, "数値の列に文字列がある可能性があります。")
            continue
        number = match["number"]
        unit = match["unit"]
        if unit:
            report("×", label, "数値に単位が付いています。列の単位を確かめてください。")
        if "," in number:
            report("△", label, "数値に桁区切りがあります。")
        if cell.kind == "text" and not csv_input and not unit and "," not in number:
            report("△", label, "数値が文字列として保存されている可能性があります。")
        if unit and move_unit:
            changes[row, column] = number.replace(",", "")
        elif not unit and "," in number and not digits_with_leading_zero(number) and safe_header and all_numeric:
            changes[row, column] = clean_text(cell.value).replace(",", "").replace("，", "")


def inspect(sheet):
    findings = []
    changes = {}

    def report(mark, location, message):
        findings.append((mark, location, message))

    for location in sheet.merges:
        report("×", location, "結合セルがあります。")
    for location in sheet.conditional:
        report("△", location, "条件付き書式があります。色などに意味があるか確かめてください。")

    active = []
    for row_number, row in sorted(sheet.rows.items()):
        nonempty = {}
        for column, cell in sorted(row.items()):
            label = address(row_number, column)
            check_cell(cell, label, report)
            if occupied(cell):
                nonempty[column] = cell
            if cell.kind == "text" and cell.value != clean_text(cell.value):
                changes[row_number, column] = clean_text(cell.value)
        if nonempty:
            active.append((row_number, nonempty))

    header_row, extra, safe_header = check_structure(sheet, active, report)
    if header_row is None:
        return findings, changes

    headers = sheet.rows[header_row]
    data_rows = []
    columns = defaultdict(list)
    for row, cells in active:
        if row > header_row and row not in extra:
            data_rows.append(row)
            for column, cell in cells.items():
                columns[column].append((row, cell))
    for column, entries in sorted(columns.items()):
        header = cell_at(headers, column).value
        identifier = ID_HEADER.search(parse_width(header))
        check_dates(entries, column, report, changes, identifier, sheet.csv)
        check_missing(entries, column, report, data_rows)
        check_company_names(entries, column, report)
        check_numbers(entries, column, header_row, header, report, changes, safe_header, sheet.csv)
    return findings, changes


def write_csv(path, sheet, changes):
    blockers = {"formula", "e", "date_error"}
    if any(cell.kind in blockers for row in sheet.rows.values() for cell in row.values()):
        raise ValueError("数式・Excelのエラー値・変換できない日付があるシートは、確認後に値の表を用意してください。")
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        for row_number in range(1, max(sheet.rows, default=0) + 1):
            cells = sheet.rows.get(row_number, {})
            values = [""] * max(cells, default=0)
            for column, cell in cells.items():
                values[column - 1] = changes.get((row_number, column), cell.value)
            writer.writerow(values)


def one_line(value):
    return "".join(character if character.isprintable() else "?" for character in value)


def main():
    parser = argparse.ArgumentParser(description="Excel・CSVの表を点検します。")
    parser.add_argument("input", type=Path, help="入力の.xlsxまたは.csv")
    parser.add_argument("--sheet", help="点検・出力するxlsxのシート名（省略時は全シートを点検）")
    parser.add_argument("--fix", type=Path, metavar="出力.csv", help="新しいUTF-8 CSVに自動修正案を書き出す")
    args = parser.parse_args()

    try:
        suffix = args.input.suffix.lower()
        if suffix == ".csv":
            if args.sheet is not None:
                raise ValueError("--sheet はxlsxのシート名を指定するための引数です。")
            sheets = read_csv(args.input)
        elif suffix == ".xlsx":
            sheets = read_xlsx(args.input)
            if args.sheet is not None:
                sheets = [sheet for sheet in sheets if sheet.name == args.sheet]
        else:
            raise ValueError("入力には.xlsxまたは.csvを指定してください。")
        if not sheets:
            raise ValueError("点検できるワークシートが見つかりません。")
        if args.fix is not None:
            if args.fix.suffix.lower() != ".csv":
                raise ValueError("書き出し先の拡張子は.csvにしてください。")
            if len(sheets) != 1:
                raise ValueError("出力するシートを --sheet で1つ指定してください。")

        detected = False
        for sheet in sheets:
            findings, changes = inspect(sheet)
            for mark, location, message in findings:
                print(f"{mark} [{one_line(sheet.name)}] {one_line(location)} {message}")
            detected |= bool(findings)
        if args.fix is not None:
            write_csv(args.fix, sheets[0], changes)
            print("新しいUTF-8 CSVを書き出しました。指摘と終了値は変換前の表に対するものです。")
        print("列の意味と、利用者が決めるものの判断は人が確かめる")
        return int(detected)
    except FileExistsError:
        message = "書き出し先が既にあります。新しい出力名を指定してください。"
    except UnicodeDecodeError:
        message = "CSVをUTF-8またはShift_JISとして読めません。"
    except (BadZipFile, ET.ParseError, KeyError, IndexError, RuntimeError):
        message = "xlsxの構造を読めません。"
    except csv.Error:
        message = "CSVを解析できません。引用符やフィールドの長さを確かめてください。"
    except ValueError as error:
        message = str(error)
    except OSError as error:
        message = error.strerror or "ファイルの読み書きに失敗しました。"
    print(f"エラー: {one_line(message)}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
