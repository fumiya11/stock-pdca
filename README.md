# 株PDCAノート

日本株のスイングトレードを、過去10年で検証したルールと、3つのAI（ChatGPT・Gemini・Claude）の審査で週1回提案するアプリです。
毎日自動で株価を集め、仮想売買で成績を記録し、毎週PDCAを回してルールを少しずつ調整します。
人間がやるのは、**週明けに提案どおりの注文を証券会社に入れることだけ**です（最初の1〜3か月は仮想売買なので注文も不要）。

> 研究・学習用のツールです。利益を保証するものではなく、AIの判断は誤ります。投資判断はご自身の責任で行ってください。
> このアプリの提案を**他人に有償で提供する場合は、投資助言・代理業の登録が必要になる可能性**があります。

## 考え方
- **銘柄選びはルール**（過去10年で検証済み）、**AIは文章を読む審査役**、と役割を分けています。
  AIは株価の予測より、適時開示やニュースを読んで「悪材料のある銘柄を避ける」ほうが得意だからです。
- 目指すのは勝率そのものではなく、**1回あたりの期待値**（平均損益）です。画面にも勝率と並べて表示します。
- 設定は毎週ではなく**月1回**、しかも「選ぶときに見ていない期間でも今の設定に勝ったとき」だけ変えます。

## 1週間の流れ

| いつ | 何が起きるか | PDCA |
|---|---|---|
| 平日 16:40 | 全60銘柄の株価を取得してスコアを記録。仮想売買の約定（寄付の買い・損切り・利確）を判定 | Do |
| 土曜 9:40 | ① 先週の判断を答え合わせ（ルールのみ／最終判断／AIごとの拒否の目利き） | Check |
| | ② 月初だけ：過去10年の株価で42通りの設定を検証し、今より良ければ切り替え（AIの改善案も候補に入れて検証） | Act |
| | ③ 地合い判定：TOPIX連動ETFが75日線の下なら、今週は新規の買いを止める | Plan |
| | ④ ルールのスコア順に候補を並べ、2週間以内に決算発表がある銘柄は外す | Plan |
| | ⑤ 3つのAIが適時開示・ニュース・PBR/PERを読み、**2つ以上が拒否した銘柄**を外して上から採用 | Plan |
| | ⑥ 保有銘柄は「AIの売り警告2票」「決算が近い」「6週保有」のどれかで売り | Plan |
| 月曜の寄付 | 提案どおりに成行注文 → 約定後に OCO（損切り逆指値＋利確指値）を入れる | Do |

## スコアに使う指標（日本株向け）
日本株はモメンタム（上がっている株がさらに上がる）が効きにくい市場として知られているため、次を組み合わせます。どれを重視するかは月1回の過去検証で決まります。

| 指標 | 中身 |
|---|---|
| 短期の戻り | 直近1週間で下げすぎた銘柄の反発 |
| 52週高値への近さ | 高値圏にある強い銘柄 |
| 値動きの穏やかさ | 値動きが小さい銘柄ほど高評価 |
| トレンド | 株価と25日線・75日線の並び |
| 押し目（RSI） | RSIが55前後 |
| 20日・60日の勢い／出来高増 | 補助 |

損切り・利確の幅は一律ではなく、**銘柄ごとの普段の値動き（ATR）**に合わせます（例：損切りATR×2、利確ATR×4）。

## 費用

| もの | 費用 |
|---|---|
| GitHub Actions（自動実行）／GitHub Pages（画面） | 無料（公開リポジトリ） |
| 株価・決算日・ニュース（yfinance） | 無料 |
| 適時開示の見出し（webapi.yanoshin.jp、非公式の無料API） | 無料（止まっていても他の処理は続きます） |
| Gemini API | 無料枠で収まる見込み（週1回の呼び出し） |
| ChatGPT（OpenAI API）・Claude（Anthropic API） | 従量課金。週1回なら合わせて月数十円程度の見込み |

API の請求が心配なら、各サービスの管理画面で**月の上限額（例：500円）を設定**しておくと安心です。
なお Gemini の無料枠では、送った内容が Google のサービス改善に使われる場合があります（送るのは株価の指標と仮想売買の成績だけで、個人情報は含みません）。

## セットアップ（15分ほど）

### 1. APIキーを3つ取る
- ChatGPT：https://platform.openai.com/api-keys（支払い方法の登録が必要）
- Gemini：https://aistudio.google.com/apikey（無料）
- Claude：https://console.anthropic.com/settings/keys（支払い方法の登録が必要）

使わないAIがあれば `config.json` の `"enabled"` を `false` にしてください。

### 2. GitHub にアップロード
1. GitHub で新しいリポジトリを作る（**Public** 推奨。Private だと Pages が有料プラン限定になります）
2. このフォルダの中身をそのまま push

```bash
git init && git add . && git commit -m "first"
git branch -M main
git remote add origin https://github.com/<あなたのID>/<リポジトリ名>.git
git push -u origin main
```

### 3. APIキーを登録（Secrets）
リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で次を登録。
公開リポジトリでも Secrets の中身は外から見えません。

| 名前 | 中身 |
|---|---|
| `OPENAI_API_KEY` | ChatGPTのキー |
| `GEMINI_API_KEY` | Geminiのキー |
| `ANTHROPIC_API_KEY` | Claudeのキー |
| `DISCORD_WEBHOOK_URL` | （任意）週次提案をDiscordに通知したいとき |

### 4. 画面を公開（GitHub Pages）
**Settings → Pages** で Source を「Deploy from a branch」、Branch を `main`、フォルダを `/docs` にして保存。
数分後に `https://<あなたのID>.github.io/<リポジトリ名>/` で見られます。
（Discord通知にURLを載せたいときは、Variables に `PAGES_URL` として登録）

### 5. 初回実行
**Actions** タブ → `daily` → **Run workflow**。続けて `weekly` も **Run workflow**。
以後は自動で動きます。

## 設定を変えたいとき（`config.json`）

| 項目 | 意味 | 初期値 |
|---|---|---|
| `initial_cash` | 仮想資金 | 1,000,000円 |
| `max_positions` | 同時に持つ銘柄数 | 5 |
| `allow_odd_lot` | 単元未満株（1株単位）で買うか | false（100株単位） |
| `veto_votes` | 拒否・売り警告が成立するAIの数 | 2 |
| `earnings_buffer_days` | 決算発表まで何日以内なら買わないか | 14 |
| `earnings_exit_days` | 保有中に決算発表まで何日以内なら売るか | 9 |
| `max_hold_weeks` | 何週持ったら入れ替え対象にするか | 6 |
| `universe` | 監視する銘柄 | 主要60銘柄 |
| `ai.*.model` | 使うモデル名 | 各社の安価なモデル |

損切り・利確の倍率や指標の重みは `data/params.json` にあり、月1回の過去検証で自動的に更新されます。
すぐに過去検証をやり直したいときは、Actions の `weekly` を手動実行する際に「過去検証を今すぐ実行」にチェックを入れてください。

モデル名は各社の更新で変わることがあります。Actions のログに「モデルが見つからない」と出たら、各社の最新のモデル名に書き換えてください。

資金100万円・5銘柄だと1銘柄あたり20万円なので、株価2,000円を超える銘柄は100株単位では買えず候補から外れます。
単元未満株に対応した証券会社を使うなら `allow_odd_lot` を `true` にすると、全銘柄が候補になります。

## 仮想売買から実運用へ
画面右上に「仮想売買 ◯週目」と出ます。目安は1〜3か月。
次の3点を見て判断してください。
- 1回あたりの期待値がプラスで、通算損益が TOPIX に勝っているか
- 「最終判断（AIの拒否後）」が「ルールのみ」より良いか（AIが役に立っているか）
- 仮想売買の成績が、過去検証の検証期間の成績から大きく外れていないか

決済回数が少ないうちは誤差が大きいので（50回で勝率±7ポイント程度）、焦って判断しないのがおすすめです。
実運用に移るときは `config.json` の `"mode"` を `"live"` にすると表示が切り替わります。
（実際の約定価格はずれるため、実運用中も仮想売買の記録は参考値として続きます）

## ファイル構成

```
config.json            設定
src/run_daily.py       日次処理（情報収集・仮想売買）
src/run_weekly.py      週次処理（Check → Act → Plan → 3AI審査）
src/backtest.py        過去10年の検証と設定の見直し
src/ai_council.py      3つのAIへの問い合わせと拒否の多数決
src/scoring.py         指標・スコア・地合い判定
src/paper.py           仮想売買（寄付成行＋ATR基準のOCO）
src/market.py          株価・決算日・適時開示・ニュースの取得
src/evaluate.py        答え合わせ
docs/index.html        画面
data/                  記録（自動で増えます）
```

## 手元で試す（APIキー・ネットなしで動作確認）

```bash
pip install -r requirements.txt
STOCKPDCA_MOCK=1 STOCKPDCA_MOCK_AI=1 python -m src.run_daily
STOCKPDCA_MOCK=1 STOCKPDCA_MOCK_AI=1 python -m src.run_weekly
python -m http.server -d docs 8000   # http://localhost:8000
```
疑似データで動くので、試したあとは `data/` の中身と `docs/data.json` を消してから push してください。
