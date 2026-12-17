"""調査報告で資料との照合が必要そうな行を表示する。"""

import argparse
import re
import unicodedata
from decimal import Decimal
from pathlib import Path

NOTICE = "資料が一文を裏付けているかと、読み手への影響は人が確かめる"
ERA_OFFSET = {"令和": 2018, "平成": 1988, "昭和": 1925, "大正": 1911, "明治": 1867}
ERA = rf"(?:{'|'.join(ERA_OFFSET)})(?:元|\d{{1,2}})年"
DATE = re.compile(
    rf"(?:{ERA}|\d{{4}}年)(?:\d{{1,2}}月(?:\d{{1,2}}日)?)?"
    r"|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}月\d{1,2}日"
)
URL = re.compile(r"https?://[^\s)、。『|]+")
TITLE = r"『[^』]+』"
LABEL = r"(?:出典|参照|資料名|参考資料)\s*:\s*(?=\S)"
SOURCE = re.compile(rf"(?P<title>{TITLE})|(?P<url>{URL.pattern})|(?P<label>{LABEL})")
CLAIM = re.compile(
    r"結論|変更|対象|適用|施行|開始|締切|期限|上限|必要|不要|決定|"
    r"です|ます|ください|である|となる|[。]|\d+[%円件人]"
)
WORDS = (
    ("断定", re.compile(r"変更(?:は)?なし|すべて|全て|必ず|全員|確実|例外なく")),
    ("伝聞", re.compile(r"とされ(?:る|ている|ます|ています)|報道によると|によれば|という情報")),
)
LIST_MARKER = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
NUMBER = r"\d[\d,]*(?:\.\d+)?"
VALUE = rf"{DATE.pattern}|{NUMBER}(?:万|億)?(?:円|人|件|日|社|%|倍|枠|回|GB|MB)?"
ITEM = re.compile(r"([^、。:|]{1,32}?)(?:は|が|:|\|)\s*(" + VALUE + r")")


def paragraphs(lines):
    """空行・見出しで区切り、箇条書きと表の行は独立させる。"""
    block = []
    section = ""
    section_level = 0
    for number, line in enumerate(lines, 1):
        level = len(line) - len(line.lstrip("#"))
        text = line[level:].strip()
        heading = re.fullmatch(r"【?(要約|概要|本文|詳細)】?:?", text)
        marker = LIST_MARKER.match(line)
        single = marker or level or line.startswith("|")
        if heading or not line or single:
            if block:
                yield section, block
                block = []
        if level and level <= section_level:
            section = ""
            section_level = 0
        if heading:
            section = "要約" if heading[1] in ("要約", "概要") else "本文"
            section_level = level
        elif single:
            if marker:
                text = line[marker.end():]
            yield section, [(number, text)]
        elif line:
            block.append((number, line))
    if block:
        yield section, block


def has_source_date(detail):
    """次の文の適用日などを出典の日付に含めない。"""
    return DATE.search(re.split(r"[。!?]", detail, maxsplit=1)[0])


def undated_sources(line):
    """出典の目印から文末か次の目印までを調べ、資料名と付属のURLはまとめる。"""
    name = kind = None
    end = 0
    for source in SOURCE.finditer(line):
        detail = line[end:source.start()]
        end = source.end()
        if kind == "title" and source.lastgroup == "url":
            # Markdownのリンク文字列に含まれる日付も資料名に結び付ける。
            detail = re.sub(r"\]\(\s*$", "", detail)
            if DATE.fullmatch(detail.strip(" \t()、,")):
                # 資料名と付属URLの間で日付を確認済み。
                name = kind = None
                continue
            if detail.strip() in ("", "("):
                kind = "url"
                continue
        # 「出典：発表元『資料名』」のラベルを別の資料として数えない。
        prefix = kind == "label" and source.lastgroup != "label" and not re.search(
            r"[、。!?,;|]", detail
        )
        if name and not prefix and not has_source_date(detail):
            yield name
        kind = source.lastgroup
        name = "URL" if kind == "url" else source[0].strip()
    if name and not has_source_date(line[end:]):
        yield name


def normalize(value):
    era = re.match(ERA, value)
    if era:
        year = int(era[0][2:-1].replace("元", "1"))
        value = str(ERA_OFFSET[value[:2]] + year) + value[era.end() - 1:]
    parts = re.fullmatch(r"(\d{4})[年./-](\d+)[月./-](\d+)日?", value)
    if parts:
        return tuple(map(int, parts.groups()))
    number = re.match(NUMBER, value)
    if number:
        return Decimal(number[0].replace(",", "")), value[number.end():]
    return value


def check(report):
    lines = [unicodedata.normalize("NFKC", line).strip() for line in report.splitlines()]
    styles = {}
    items = {"要約": {}, "本文": {}}
    for section, block in paragraphs(lines):
        paragraph = " ".join(line for _, line in block)
        if not SOURCE.search(paragraph) and CLAIM.search(paragraph):
            yield block[0][0], "△", "結論候補の段落にURL・資料名の目印なし"
        for number, line in block:
            for label, pattern in WORDS:
                for word in pattern.findall(line):
                    yield number, "△", f"{label}「{word}」"
            for name in undated_sources(line):
                yield number, "△", f"出典の後に日付なし（{name}）"
            # URLの中の数字を資料の日付や本文の数値に含めない。
            content = URL.sub("", line)
            for date in DATE.findall(content):
                if re.match(ERA, date):
                    style = "和暦"
                    yield number, "△", f"和暦の対応を確認「{date}」"
                elif re.match(r"\d{4}", date):
                    style = date[4]
                else:
                    continue
                if styles and style not in styles:
                    first = next(iter(styles.values()))
                    yield number, "△", f"{first}行目と日付表記が混在「{date}」"
                styles.setdefault(style, number)
            if section:
                plain = re.sub(TITLE, "。", content).replace("**", "").replace("__", "")
                for key, value in ITEM.findall(plain):
                    key = key.strip(" -*|")
                    if key:
                        items[section].setdefault(key, []).append((number, value))

    for key, summary in items["要約"].items():
        for row, left in summary:
            for number, right in items["本文"].get(key, []):
                if normalize(left) != normalize(right):
                    yield row, "×", f"{key}「{left}」と本文{number}行目「{right}」が不一致"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="UTF-8の報告ファイル")
    args = parser.parse_args()
    try:
        if not args.report.is_file():
            parser.error("通常のファイルを指定してください")
        report = args.report.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        parser.error("UTF-8の報告ファイルを読み取れません")
    if not report.strip() or "\x00" in report:
        parser.error("空でないテキストを指定してください")
    status = 0
    for number, mark, reason in sorted(check(report)):
        print(f"{mark} {number}行目 {reason}")
        status = 1
    print(NOTICE)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
