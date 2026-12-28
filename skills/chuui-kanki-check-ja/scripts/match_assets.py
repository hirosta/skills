"""注意喚起の製品と版を、手元の製品一覧に照らす。"""

import argparse
import csv
import io
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

FIELDS = {"製品名", "版", "使っている場所", "担当", "保守会社"}
WARNING = "一覧にない製品と、組み込まれた製品は、この結果では分からない"
# CP932とShift_JISの読み方で変わる文字は、製品名を比べるときに同じ文字として扱う。
SAME_CHARACTERS = str.maketrans("〜−—‖", "～－―∥")
# 似た名前を探すときだけ、見分けにくい横棒をハイフンにそろえる。
HYPHENS = str.maketrans(dict.fromkeys("‐‑–—―−ー", "-"))


def version(value):
    if not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*))*", value):
        return None
    if re.fullmatch(r"(?:19|20)[0-9]{2}(?:[0-9]{4}|\.[0-9]{1,2}\.[0-9]{1,2})", value):
        return None
    return tuple(int(part) for part in value.split("."))


def read_assets(path):
    data = path.read_bytes()
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            content = data.decode("cp932")
        except UnicodeDecodeError:
            raise ValueError("製品一覧の文字を読めません。UTF-8で保存し直してください") from None
    reader = csv.reader(io.StringIO(content, newline=""), strict=True)
    header = next(reader, [])
    if len(header) != len(FIELDS) or set(header) != FIELDS:
        raise ValueError(
            "見出しは 製品名,版,使っている場所,担当,保守会社 の5列です。"
            "文字化けしている場合はUTF-8で保存し直してください"
        )
    while True:
        line = reader.line_num + 1
        values = next(reader, None)
        if values is None:
            return
        if not values:
            continue
        if len(values) != len(header):
            raise ValueError(f"{line}行目の列数が違います")
        row = dict(zip(header, (v.strip() for v in values)))
        if not all(row[key] for key in ("製品名", "使っている場所", "担当")):
            raise ValueError(f"{line}行目の製品名・使っている場所・担当は必須です")
        yield line, row["製品名"], row["版"]


def unify(name):
    return name.translate(SAME_CHARACTERS)


def similar(left, right):
    def normalize(name):
        name = unicodedata.normalize("NFKC", unify(name)).translate(HYPHENS)
        return "".join(name.casefold().split())

    a, b = normalize(left), normalize(right)
    return a in b or b in a or SequenceMatcher(None, a, b).ratio() >= 0.75


def classify(value, lower, upper, inclusive):
    if not value:
        return "確かめる", "版が空欄"
    if upper is None:
        return "確かめる", "影響を受ける版が不明"
    current = version(value)
    if current is None or len(current) != len(upper):
        return "確かめる", "版を比較できない"
    if lower is not None and current < lower:
        # 表計算ソフトが2.10を数値の2.1に変えた場合を見落とさない。
        if len(current) == 2:
            for count in range(1, len(str(lower[1])) + 1):
                padded = (current[0], current[1] * 10**count)
                if lower <= padded and (padded < upper or (inclusive and padded == upper)):
                    return "確かめる", "版の末尾の0が落ちている可能性"
        return "対象外", "下限より前"
    if current > upper:
        return "対象外", "上限より新しい"
    if current == upper and not inclusive:
        return "対象外", "未満の境目と一致"
    return "対象", "製品名が一致し、版が範囲内"


def match(args, lower, upper):
    results = []
    assets = list(read_assets(args.csv))
    if not assets:
        raise ValueError("製品が1行もありません")
    for line, name, value in assets:
        if unify(name) == unify(args.product):
            label, reason = classify(value, lower, upper, args.through is not None)
        elif similar(name, args.product):
            label, reason = "確かめる", "製品名が似ているため同一か不明"
        else:
            continue
        results.append((f"{line}行目", label, reason))
    if args.embedded:
        reason = "他製品への組み込みの可能性あり"
        if upper is None:
            reason += "。影響版も不明"
        results.append(("行不明", "確かめる", reason))
    if not results:
        if upper is None:
            results.append(("該当行なし", "確かめる", "一覧に載っていない。影響版も不明"))
        else:
            results.append(("該当行なし", "対象外", "一覧に載っていない"))
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("csv", type=Path, help="製品一覧")
    parser.add_argument("--product", required=True, type=str.strip, help="製品名")
    parser.add_argument("--since", help="下限（以上）")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--through", help="上限（以前）")
    group.add_argument("--before", help="上限（未満）")
    group.add_argument("--unknown", action="store_true", help="影響範囲が不明")
    parser.add_argument("--embedded", action="store_true", help="組み込みの可能性あり")
    args = parser.parse_args()
    if not args.product or (args.unknown and args.since is not None):
        parser.error("製品名が空か、範囲不明と下限を同時に指定しています")
    try:
        lower = version(args.since) if args.since is not None else None
        bound = args.before if args.before is not None else args.through
        upper = version(bound) if bound is not None else None
        if bound == "" or args.since == "":
            parser.error("版の引数が空です")
        if args.since is not None and lower is None:
            upper = None
        if lower is not None and upper is not None:
            if len(lower) != len(upper):
                upper = None
            elif lower > upper or (lower == upper and args.before is not None):
                parser.error("指定範囲が空です")
        results = match(args, lower, upper)
    except (OSError, ValueError, csv.Error) as error:
        parser.error(str(error))
    for line, label, reason in results:
        print(line, label, reason, sep="\t")
    print(WARNING)
    return int(any(label != "対象外" for _, label, _ in results))


if __name__ == "__main__":
    raise SystemExit(main())
