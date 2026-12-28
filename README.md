# hirosta skills

日本語の文章の見直しやWebページの点検など、日本の業務で使えるAIエージェント向けのスキル集です。株式会社hirostaが公開し、Claude Code などで利用できます。

日本語・日本の業務で使えることを重視しています。各スキルは架空の素材で試し、その結果を各スキルの README と、hirostaの検証ラボの記事で公開します。

## スキル一覧

| スキル | 内容 |
| --- | --- |
| [ai-smell-ja](skills/ai-smell-ja/) | 日本語の決まり文句や文型の繰り返しを確認し、意味を保って書き直す。 |
| [internal-notice-ja](skills/internal-notice-ja/) | 社内のお知らせ・週報・連絡を、読み手と転送先に合わせて書く。 |
| [jiko-houkoku-ja](skills/jiko-houkoku-ja/) | 事故・障害の原因と再発防止策を責めない形でまとめ、社外へのお詫び・お知らせを別に下書きする。 |
| [gijiroku-ja](skills/gijiroku-ja/) | 打ち合わせの記録を決定・宿題・持ち帰り・持ち越しに分け、内容確認のメールを下書きする。 |
| [proposal-deck-ja](skills/proposal-deck-ja/) | 日本語の提案書を固定のHTML部品で組み、横向き16:9のPDFを作る。 |
| [dads-page-check](skills/dads-page-check/) | DADS β版を参考にWebページの読みやすさと操作を点検し、修正案を出す。 |
| [invoice-check-ja](skills/invoice-check-ja/) | 日本の請求書の記載事項・税額・期日を点検し、催促の文面を下書きする。 |
| [nyukin-keshikomi-ja](skills/nyukin-keshikomi-ja/) | 入金明細と請求の一覧を照合し、消込の候補と確認が必要な差額を示す。 |
| [x-post-check-ja](skills/x-post-check-ja/) | 会社のXの投稿原稿を公開前に点検し、直す点・修正案・人が確かめる点を返す。 |
| [task-brief-check-ja](skills/task-brief-check-ja/) | AIエージェントに渡す日本語の依頼文を点検し、決めることと書き直し案を返す。 |
| [excel-tidy-ja](skills/excel-tidy-ja/) | 日本の業務で使うExcel・CSVの表を機械で読めるか点検し、修正案を示す。 |
| [research-report-check-ja](skills/research-report-check-ja/) | 調査報告を資料と照らし、今直す箇所・回答を保留する問い・未確認のまま添える補足に分ける。 |
| [chuui-kanki-check-ja](skills/chuui-kanki-check-ja/) | セキュリティの注意喚起を製品一覧と照らし、自社が対象か、何をするかを根拠付きで整理する。 |

## 使い方

### CLIで入れる

Node.js 22.20以上とnpxが使える環境で、導入先のプロジェクトから次を実行します。リポジトリのスキルをまとめて入れるには、対話画面ですべてのスキルを選び、利用するAIエージェントと導入先を確認してください。

```bash
npx skills add hirosta/skills
```

CLIには匿名の利用集計（テレメトリー）があり、環境変数 `DISABLE_TELEMETRY=1` で無効にできます。たとえば、`DISABLE_TELEMETRY=1 npx skills add hirosta/skills` と実行します。詳しくは[公式ドキュメント](https://www.skills.sh/docs)と[FAQ](https://www.skills.sh/docs/faq)を参照してください。

### 手でコピーする

Claude Code向けにコピーする場合は、次を実行します。同名のフォルダーがある場合は内容を確認し、上書きするか決めてからコピーしてください。

```bash
git clone https://github.com/hirosta/skills.git
mkdir -p ~/.claude/skills/
cp -r skills/skills/<スキル名> ~/.claude/skills/
```

## 方針

- 公開するスキルは、架空の素材で試してから公開します。効果を保証するものではありません。
- ほかのスキルを参考にした場合は、着想元を各スキルの README に書きます。
- 認証情報・お客様の情報は含めません。

## ライセンス

[MIT](LICENSE)

## 運営

[株式会社hirosta](https://hirosta.com)
