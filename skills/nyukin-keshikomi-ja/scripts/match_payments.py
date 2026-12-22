"""円建ての入金明細と請求一覧を照合し、判断材料を表示する。"""

import argparse
import csv
import io
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from itertools import combinations
from pathlib import Path


@dataclass(frozen=True)
class Payment:
    row: int
    date: date
    amount: int
    name: str


@dataclass(frozen=True)
class Invoice:
    number: str
    client: str
    kana: str
    amount: int
    due: date


@dataclass
class Choice:
    payment: Payment | None
    bills: tuple
    status: str
    reason: str
    hint: str
    distance: int


def printable(value):
    return value.replace("　", " ").isprintable()


def read_rows(path, columns, *, name_column=None):
    data = path.read_bytes()
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp932")
    rows = csv.reader(io.StringIO(content, newline=""), strict=True)
    header = next(rows, [])
    if not header or len(set(header)) != len(header):
        raise ValueError("見出しがないか重複しています")
    if len(columns) != len(set(columns)) or not set(columns) <= set(header):
        raise ValueError("列の対応が重複しているか、指定した列がありません")
    indices = [header.index(c) for c in columns]
    for i, row in enumerate(rows, 1):
        if len(row) != len(header):
            raise ValueError(f"データ{i}件目の列数が違います")
        values = [row[j].strip() for j in indices]
        if name_column is not None:
            # 入金と対応表でタブや改行を同じ空白として扱う。
            values[name_column] = re.sub(r"[^\S 　]", " ", values[name_column])
        if any(
            i_col != name_column and not printable(v) for i_col, v in enumerate(values)
        ):
            raise ValueError(f"データ{i}件目に制御文字などがあります")
        yield i, values


def yen(value):
    if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
        raise ValueError("金額は整数の円で指定してください")
    amount = int(value.replace(",", ""))
    if amount <= 0:
        raise ValueError("金額は正の整数にしてください")
    return amount


def day(value):
    try:
        parts = re.fullmatch(r"([0-9]{4})[-/]([0-9]{1,2})[-/]([0-9]{1,2})", value)
        if not parts:
            raise ValueError
        return date(*map(int, parts.groups()))
    except ValueError:
        raise ValueError("日付は年月日の順で - または / で区切ってください") from None


def wide(value):
    return unicodedata.normalize("NFKC", value).upper().strip()


SMALL = str.maketrans("ァィゥェォッャュョヮヵヶ", "アイウエオツヤユヨワカケ")
# NFKCで「㈱」「（株）」はどちらも「(株)」になる。漢字の略号は両括弧が必須。
CORP_FORMS = (
    r"株式会社|有限会社|合同会社|合名会社|合資会社",
    r"(?:一般|公益)?(?:社団|財団)法人|医療法人",
    r"\((?:株|有|合|同|代|財|社)\)",
    r"{left}(?:シャ|シヤ|ザイ|ゴウ|カ|ユ|ド|イ|ゴ){right}",
)
CORP_PATTERN = "(?:" + "|".join(CORP_FORMS) + ")+"
CORP_PREFIX = re.compile("^" + CORP_PATTERN.format(left=r"\(?", right=r"\)"))
CORP_SUFFIX = re.compile(CORP_PATTERN.format(left=r"\(", right=r"\)?") + "$")


def key(value, loose=False):
    name = re.sub(r"\s+", "", wide(value))
    if loose:
        # 「***カ)」などの法人略語を識別するまで括弧は残す。
        name = "".join(c for c in name if c in "()" or (c.isalnum() and c != "ー"))
    name = CORP_SUFFIX.sub("", CORP_PREFIX.sub("", name))
    if loose:
        name = name.translate(SMALL).replace("(", "").replace(")", "")
    return name


def load(args):
    payments = []
    for i, (paid_on, amount, name) in read_rows(
        args.payments, args.bank_cols, name_column=2
    ):
        payments.append(Payment(i, day(paid_on), yen(amount), name))

    groups = defaultdict(list)
    numbers = {}
    cols = args.bill_cols + ([args.kana_col] if args.kana_col else [])
    for i, values in read_rows(args.invoices, cols):
        number, client, amount, due, state = values[:5]
        kana = values[5] if args.kana_col else ""
        if not number or wide(number) in numbers or not key(client, True):
            raise ValueError(
                f"請求{i}件目の請求番号の空欄・重複または取引先名を確認してください"
            )
        numbers[wide(number)] = client
        if state == "未入金":
            groups[client].append(Invoice(number, client, kana, yen(amount), day(due)))
        elif state not in ("入金済", "入金済み", "取消", "取消済"):
            raise ValueError(f"請求{i}件目の状態を確認してください")
    if any(not b.kana for bills in groups.values() for b in bills):
        print(
            "カナがない請求があります。取引先名のカナの登録を勧めます。",
            file=sys.stderr,
        )

    aliases = {}
    if args.aliases:
        for i, (name, client) in read_rows(
            args.aliases, ["名義", "取引先"], name_column=0
        ):
            if not name or wide(name) in aliases or not client:
                raise ValueError(f"対応表{i}件目の空欄・重複を確認してください")
            aliases[wide(name)] = client
    ordered = sorted(numbers, key=lambda n: (-len(n), n))
    return payments, groups, aliases, {n: numbers[n] for n in ordered}


def split_hints(name, numbers):
    """検出した番号と、対応表を引くための名義を別々に保持する。"""
    hints = {}
    names = []
    starts = []
    ends = []
    for n, client in numbers.items():
        if name.startswith(n):
            hints[n] = client
            starts.append(len(n))
            names.append(name[len(n) :].strip())
        if name.endswith(n):
            hints[n] = client
            ends.append(len(name) - len(n))
            names.append(name[: -len(n)].strip())
    # 同じ文字を先頭と末尾の番号で二重に消さない。
    for start in starts:
        for end in ends:
            if start <= end:
                names.append(name[start:end].strip())
    return hints, list(dict.fromkeys(names))


def name_match(name, bills):
    names = {b.kana for b in bills} | {bills[0].client}
    strict = key(name)
    loose = key(name, True)
    if strict and any(strict == key(n) for n in names):
        return "名義一致"
    if loose and any(loose == key(n, True) for n in names):
        return "小書き・長音・記号をそろえると同じ"
    if loose and any(key(n, True).startswith(loose) for n in names):
        return "名義の途中切れ"
    return ""


def selections(payment, bills, limit, fee, hints):
    """合計一致を優先し、探索を打ち切った場合は全件を判断保留にする。"""
    exact = [(b,) for b in bills if b.amount == payment.amount]
    smaller = [b for b in bills if b.amount < payment.amount]
    count = 0
    for size in range(2, len(smaller) + 1):
        for group in combinations(smaller, size):
            count += 1
            if count > limit:
                return [(b,) for b in bills], True
            if sum(b.amount for b in group) == payment.amount:
                exact.append(group)
    if not exact:
        return [(b,) for b in bills], False
    # 同額の別案があっても、番号が示す単独の請求は重複判定に残す。
    alternatives = [
        (b,)
        for b in bills
        if b.amount != payment.amount
        and (0 < b.amount - payment.amount <= fee or wide(b.number) in hints)
    ]
    return exact + alternatives, False


def classify(payment, group, match, hints, overflow, args):
    diff = sum(b.amount for b in group) - payment.amount
    distance = max(abs((payment.date - b.due).days) for b in group)
    reasons = [match]
    status = "候補"
    if overflow:
        status = "要確認"
        reasons.append("組み合わせ上限超過")
    elif diff < 0:
        status = "要確認"
        reasons.append("過入金")
    elif diff > 0:
        reasons.append(
            "手数料差引の可能性"
            if diff <= args.fee
            else f"一部入金の候補（残額{diff}円）"
        )
    elif len(group) > 1:
        reasons.append("まとめ入金")
    else:
        reasons.append("金額一致")
        if match == "名義一致":
            status = "一致"
    if distance > args.days:
        reasons.append("期日範囲外")
        if status == "一致":
            status = "候補"
    if hints.keys() - {wide(b.number) for b in group}:
        reasons.append("請求番号の相違")
        status = "要確認"
    return Choice(
        payment, group, status, "・".join(reasons), " / ".join(hints), distance
    )


def reconcile(payments, groups, aliases, numbers, args):
    choices = []
    for p in payments:
        original = wide(p.name)
        hints, remainders = split_hints(original, numbers)
        names = [original, *remainders]
        targets = dict.fromkeys(aliases[name] for name in names if name in aliases)
        # 番号自体を読める名義と数えない。対応表にあれば略語だけでも使う。
        ordinary = []
        if not targets:
            # 「シャ)」の「シ」が番号でも、元の法人略語を必ず検査する。
            if not printable(original) or not all(key(name, True) for name in names):
                choices.append(
                    Choice(
                        p,
                        (),
                        "要確認",
                        "名義から取引先を判別できません。対応表を確認してください",
                        " / ".join(hints),
                        0,
                    )
                )
                continue
            ordinary = names
        conflicts = [
            f"対応表「{target}」と請求{number}の取引先「{client}」が相違"
            for target in targets
            for number, client in hints.items()
            if client != target
        ]
        found = []
        for bills in groups.values():
            if bills[0].client in targets:
                match = "対応表"
            else:
                matches = [name_match(name, bills) for name in ordinary]
                match = " / ".join(dict.fromkeys(filter(None, matches)))
            if match:
                # 同じ請求案を名義の解釈ごとに重複して数えない。
                selected, overflow = selections(p, bills, args.limit, args.fee, hints)
            elif conflicts:
                # 矛盾の確認用に番号が指す請求だけを並べる。
                selected = [(b,) for b in bills if wide(b.number) in hints]
                overflow = False
                match = "番号のみ・名義不一致"
            else:
                continue
            for group in selected:
                choice = classify(p, group, match, hints, overflow, args)
                if conflicts:
                    choice.status = "要確認"
                    choice.reason += "・" + "・".join(conflicts)
                elif original in aliases and aliases[original] != bills[0].client:
                    choice.status = "要確認"
                    choice.reason += "・元の名義の対応表と相違"
                found.append(choice)
        choices.extend(sorted(found, key=lambda c: c.distance))
        if not found:
            status = "要確認" if conflicts else "請求なし"
            reason = "・".join(["対応する未入金請求なし", *conflicts])
            choices.append(Choice(p, (), status, reason, " / ".join(hints), 0))

    counts = Counter(c.payment.row for c in choices)
    used = Counter(b.number for c in choices for b in c.bills)
    for c in choices:
        if counts[c.payment.row] > 1 or any(used[b.number] > 1 for b in c.bills):
            c.status = "要確認"
            c.reason += "・候補重複"
        yield result(c)
    for bills in groups.values():
        for b in bills:
            if not used[b.number]:
                yield result(Choice(None, (b,), "入金なし", "対応する入金なし", "", 0))


def result(c):
    p = c.payment
    total = sum(b.amount for b in c.bills)
    return [
        p.row if p else "",
        c.status,
        "".join(ch if printable(ch) else repr(ch)[1:-1] for ch in p.name) if p else "",
        c.bills[0].client if total else "",
        " + ".join(b.number for b in c.bills),
        p.amount if p else "",
        total or "",
        total - p.amount if total and p else "",
        c.distance if total and p else "",
        c.hint,
        c.reason,
    ]


def safe(value):
    if isinstance(value, str) and wide(value).startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("payments", type=Path, help="入金明細")
    parser.add_argument("invoices", type=Path, help="請求一覧")
    parser.add_argument("--bank-cols", nargs=3, default=["日付", "金額", "振込名義"])
    parser.add_argument(
        "--bill-cols",
        nargs=5,
        default=["請求番号", "取引先名", "請求額", "支払期日", "状態"],
    )
    parser.add_argument("--kana-col", help="取引先名のカナの列名")
    parser.add_argument("--aliases", type=Path, help="名義と取引先の対応表")
    parser.add_argument("--fee", required=True, type=int, help="手数料差の上限（円）")
    parser.add_argument("--days", required=True, type=int, help="期日の前後の日数")
    parser.add_argument("--limit", type=int, default=1000, help="組み合わせの探索上限")
    parser.add_argument("--out", type=Path, help="新規出力先")
    args = parser.parse_args()
    if min(args.fee, args.days) < 0 or args.limit < 1:
        parser.error("差額と日数は0以上、探索上限は1以上です")
    try:
        rows = list(reconcile(*load(args), args))
        if not rows:
            raise ValueError("照合対象がありません")
        output = io.StringIO()
        writer = csv.writer(output, lineterminator="\n")
        writer.writerow(
            [
                "入金順",
                "分類",
                "振込名義",
                "取引先",
                "請求番号",
                "入金額",
                "請求合計",
                "差額",
                "最大期日差(日)",
                "番号手掛かり",
                "根拠",
            ]
        )
        writer.writerows([safe(v) for v in row] for row in rows)
        if args.out:
            with args.out.open("x", encoding="utf-8", newline="") as file:
                file.write(output.getvalue())
        print(output.getvalue(), end="")
        print("候補と要確認は、人が明細と請求を見て決める")
        return int(any(row[1] != "一致" for row in rows))
    except FileExistsError:
        parser.error("出力先は既に存在します。別名を指定してください")
    except (ValueError, OSError, csv.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    sys.exit(main())
