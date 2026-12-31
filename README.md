# mechanized-agent-dev

エージェントの誤りを検査(型、lint、テスト、hook)へ移し、文書に頼らずに開発するための、検査の本体と検証の環境。

## 空のリポジトリに入れる

```
git init
uv init --bare
uv add --dev "mechanized-agent-dev @ git+https://github.com/hiroki-furuta-dev/mechanized-agent-dev@<commit>" pytest prek
uv run mad init
```

`<commit>` には、入れる版の commit の ID(40 桁)を書く。残りの手順は `uv run mad init` が出す。

## 新しい版を取り込む

```
uv add --dev "mechanized-agent-dev @ git+https://github.com/hiroki-furuta-dev/mechanized-agent-dev@<新しい commit>"
uv run mad init --update
```

## Codex と Antigravity で使う

`uv run mad agents` が、エージェントごとに、作れる機能と、無い機能の理由を出す。hook の設定は、次のコマンドの出力を置く。

```
mkdir -p .codex && uv run mad agents --hooks codex > .codex/hooks.json
mkdir -p .agents && uv run mad agents --hooks antigravity > .agents/hooks.json
```

- 置いた設定は、`[tool.mad]` の `protected` に `.codex/` と `.agents/` を足して守る。
- Codex は、プロジェクトと hook を人が信頼するまで、hook を黙って飛ばす。置いた後と、中身を変えた後に、Codex の `/hooks` で信頼する。
- 区切りを求めるしきい値は、`[tool.mad]` の `handoff_tokens`(既定 400000)である。会話の記録から文脈の窓が読めるとき(Codex)は、窓の `handoff_ratio` 倍(既定 0.4)のほうが小さければ、そちらを使う。

このリポジトリの検証の環境は、同じシナリオを実物のエージェントで流せる。Antigravity は、起動する人の権限の規則を引き継ぎ、試験用のリポジトリの `.git` を読む許可だけを足して起動する。

```
uv run python -m lab run --agent antigravity --only "エージェント:"   # claude(既定)、codex、antigravity
```

## 検査と hook が働くかを点検する

`uv run mad doctor` が、設定、commit の前の検査、エージェントの hook を点検し、足りないものと直し方を出す。不合格があれば、終了コードは 1 になる。`--agent codex` のように、エージェントを1つ選べる。`--json` もある。hook が実際に呼ばれたかは分からないので、Claude Code と Codex では `/hooks` でも確かめる。

## 用語をそろえる

`docs/GLOSSARY.md` に語の表を置くと、`uv run mad check` が、識別子の中の「避ける語」を止め、代わりに使う正式名と定義を出す。ファイルが無ければ、この検査は何もしない。

```
| 語 | 定義 | 正式名 | 避ける語 | 例 | 反例 |
| --- | --- | --- | --- | --- | --- |
| 会員 | 登録を済ませ、注文できる人 | member | user, customer | 退会していない登録者 | 登録せずに見ている人 |
```

- `例` と `反例` の列は無くてもよい。`避ける語` は読点かカンマで区切り、無ければ `-` と書く。
- 識別子を単語に分けて比べる。`user` を避けると、`user_id` と `UserRecord` は止まり、`refused` と `superuser` は止まらない。複数形の `users` は別の単語なので、避けるなら並べて書く。コメントと文字列は見ない。
- 正式名の一部として現れた避ける語は止めない(`user_account` が正式名なら、`user` を避けても `user_account_id` は通る)。
- `docs/GLOSSARY.md` の変更は、人の承認を待たずに通す(暫定承認)。代わりに、足した語、変わった語(前 → 後)、消した語のまとめを、`mad check` の出力と `mad run` の報告に毎回出す。

```
uv run mad glossary               # 語の一覧(正式名、定義、避ける語)
uv run mad glossary --base main   # main と分かれてからの変更まとめ
uv run mad glossary --since HEAD  # commit していない変更まとめ
```

どれも `--json` を付けられる。

## 別のモデルにレビューさせる

`uv run mad review` が、変更の全体を、実装とは別のモデル1社にレビューさせる。hook からは呼ばないので、PR やブランチの単位で流す。

```
uv run mad review --base main                      # main と分かれてから commit したもの
uv run mad review                                  # commit していない変更も含める(--since REF で比較元を選べる)
uv run mad review --base main --agent antigravity  # claude、codex(既定)、antigravity から選ぶ
```

終了コードは、指摘なしか変更なしが 0、指摘ありが 1、起動の失敗か、読めない答えか、設定の誤りが 2。`--json` もある。

```toml
[tool.mad.review]
agent = "codex"
timeout = 300
command = ["codex", "exec", "--json", "--sandbox", "read-only", "--model", "<モデル>", "-"]
```

- 選んだエージェントの CLI に、先にログインしておく。差分は、そのエージェントの提供元へ送られる。
- エージェントには道具を使わせず、差分と検証の観点だけを渡す。Codex と Antigravity は、空のフォルダで起動する。Antigravity は、会話の記録を自分の保存場所に残す(残さない引数が無い)。
- `command` は `agent` と同じエージェントで頼むときだけ使う。指示は標準入力で渡り、出力は `agent` の形として読む。環境変数 `MAD_REVIEW_COMMAND` は、どのエージェントのときも優先する。

## 作業を無人で実行する

作業を1つ、新しいプロセスのエージェント(既定は Claude Code)に実行させる。合否は、エージェントの報告ではなく、終わった後に流す `mad check --since <開始の commit>` で決める。

```
uv run mad run "calc.py に、差を返す関数とテストを足して、commit して"
uv run mad run --file job.md --name 差の関数 --max-turns 40 --max-budget-usd 2 --timeout 900
uv run mad report --days 7
```

合格は、変更があり、全部が commit され、検査が全部合格し、未解決の記録が増えていないときだけである。終了コードは、合格が 0、不合格が 1、引数か設定の誤りが 2。

| 止まった場所 | 意味 |
|---|---|
| `開始前` | commit していない変更がある、commit が1つも無い、同じ作業ツリーで別の `mad run` が実行中、頼まれた隔離を用意できない、のどれかで、始めなかった |
| `実行` | 時間、費用、ターン数の上限に達したか、エージェントが異常終了した。検査は流していない |
| `成果` | 変更が無い、commit していない変更が残った、開始の commit が履歴から無くなった、のどれか |
| `検査` | 検査が落ちた。落ちた検査の名前と文が報告に出る |
| `未解決` | 検査は合格したが、差し戻しの上限か、検証の係の指摘が残った。人が確かめる |

上限と通知は `pyproject.toml` にも書ける。引数が優先する。

```toml
[tool.mad.run]
max_turns = 40
max_budget_usd = 2.0
timeout = 900
check_timeout = 3600
notify = ["sh", "tools/notify.sh"]
worktree = true
isolate = "systemd"
review_agent = "codex"
```

`--review codex`(か `review_agent`)を付けると、検査に合格した後、別のモデル1社が差分を1回だけレビューする。

- 指摘は、実装したエージェントへ1回だけ返す。Claude Code なら同じセッションを再開し、そのために会話の記録を残す。`command` で起動するエージェントは、新しいプロセスで、指摘と元の指示を受け取る。
- 差分が変わったら、検査をもう一度流して合否を決める。直さずに理由を報告したときは、合格のまま、指摘と返答を報告に並べる。
- レビューを受けられなかったときも、合否は変えず、報告の「注意」に残す。
- 時間の上限は、指摘を返した実行にもう一度使う。費用の上限は、2回の実行の合計に働く。レビューの費用は、費用にも上限にも入らない。

- 記録は `.git/mad-runs.jsonl` に1件1行で残る(`--log` で変えられる)。`mad report` がこれを集計する。
- `--notify`(か `notify`)のコマンドは、不合格のときに呼ばれ、標準入力で JSON を受け取る。`text` が報告の文である。`--notify-always` で合格のときも呼ぶ。
- 別のエージェントを使うときは、`command` か環境変数 `MAD_RUN_COMMAND` に起動のコマンドを書く。指示は標準入力で渡り、`{max_turns}` と `{max_budget_usd}` は上限の値に置き換わる。費用は、Claude Code の `stream-json` と同じ形の結果の行からだけ読む。読めないときは「不明」と出る。
- 費用の上限は、エージェントが1回の応答を終えるごとに見るので、少し超えてから止まる。終わる前の hook が呼ぶ検証の係の費用は、費用にも上限にも入らない。
- 既定では、終わりと時間切れで、エージェントを起こしたセッション(プロセスのグループ)だけを止める。エージェントが別のセッションに切り離したプロセスは止まらない。残さないことが要るなら、下の `--isolate systemd` を使う。
- 既定では、失敗した回の変更は消さない。作業ツリーに残っていると、次の回は `開始前` で止まる。

### 並べて実行する、元の作業ツリーを変えない、プロセスを残さない

- 排他ロック(いつも働く): 同じ作業ツリーで別の `mad run` が実行中なら、エージェントを起動せずに `開始前` で止まる。別の worktree どうしは並べて実行できる。
- `--worktree`(`worktree = true`。打ち消すのは `--no-worktree`): `HEAD` から作った一時の作業ツリーと新しいブランチの中で、エージェントと外側の検査を動かす。元の作業ツリーは変えない。commit していない変更があっても始められるが、その変更は入らない。
  - 一時の作業ツリーは、終わったら消す。commit していない変更も一緒に消え、ファイルの名前だけが報告の「注意」に出る。
  - ブランチは、commit が増えていれば、不合格でも残し、名前を報告と記録(`branch`)に出す。増えていなければ消す。名前は `--branch <名前>` で選べる(既定は `mad-run/<時刻>-<短い ID>`)。既にある名前なら始めない。
  - git の管理の外のファイル(`.env` や `node_modules/` など)は、一時の作業ツリーに無い。外側の検査は、元の環境に入っている道具で動く。
- `--isolate systemd`(`isolate = "systemd"`): エージェントを `systemd-run --user` の unit(cgroup)の中で動かし、終わり、時間切れ、中断で、別のセッションに切り離されたプロセスも全部止める。使えない環境では、隔離なしに切り替えずに `開始前` で止まる。
  - 止めるのは、この unit の中のプロセスだけである。エージェントが自分で `systemd-run` を呼んで別の unit に入れたプロセスは止まらない。ファイルやネットワークへのアクセスは制限しない。

## CI を働かせる

`uv run mad init` は `.github/workflows/check.yml` を置く。この workflow は、main 宛ての PR の中身を、main が固定した版の検査で検査する。workflow と検査のコードは main の側から取るので、PR は自分を検査するものを書き換えられない。

- 保護する対象に触れない PR は、`check-strict` が合格すると `check` が緑になる。
- 保護する対象(`pyproject.toml` と、`[tool.mad]` の `protected` に書いたもの)を変える PR は、`check-strict` が落ち、Environment `protected-change` の承認を待つ。承認の後、PR の側の環境(PR の `uv.lock`)で、main が固定した版の検査のコードがもう一度検査する。依存を足す PR と、この道具の版を上げる PR は、この道を通る。
- 既定のブランチの名前は `main` に固定している。
- 検査は、既定では1つの job で続けて流す。テストが長いリポジトリでは、リポジトリの変数で3つに分けて並べられる(下の「検査を分けて並べる」)。

置いただけでは働かない。リポジトリの管理者が、GitHub の画面で次の設定をする。

1. Environment: 「Settings」→「Environments」で `protected-change` を作り、「Required reviewers」に承認する人を入れる。
2. Actions の方針: 「Settings」→「Actions」→「Policies」で方針を作る。対象は全部の workflow にし、「Restrict events」で許すイベントを `pull_request_target` だけにする。公開リポジトリでは、この方針が無いと `pull_request_target` の workflow は始まらない。
3. 必須の検査: 「Settings」→「Rules」→「Rulesets」で、main への変更に PR を必須にし、必須の検査に `check`(出どころは GitHub Actions)を入れる。
4. 確かめ: 保護する対象に触れない PR が承認なしで緑になることと、触れる PR が承認待ちで止まることを、試しの PR で見る。

必須の検査が見るのは、検査の名前と、出どころが GitHub Actions であることだけである。別の workflow の `check` という名前の job でも満たせる。方針の許すイベントは、この点で選ぶ。

| イベント | 方針に足してよいか | 理由 |
|---|---|---|
| `schedule`、`repository_dispatch`、`workflow_run` | よい | 既定のブランチにある workflow だけで始まり、結果は既定のブランチの commit に付く |
| `push`、`pull_request` | いけない | ブランチの側の workflow で始まる。PR が足した workflow の `check` が、その PR の必須の検査を満たす |
| `workflow_dispatch` | いけない | 既定のブランチにある workflow を、任意のブランチに対して起動でき、結果はそのブランチの commit に付く |

`pull_request_target` だけを許す方針で、PR が足した workflow が `push` でも `pull_request` でも始まらないことは、このリポジトリで確かめた。表のほかの行は GitHub の文書の記述によるもので、実物では確かめていない。

### 検査を分けて並べる

「Settings」→「Secrets and variables」→「Actions」→「Variables」で、リポジトリの変数 `MAD_PARTS` を `3` にすると、テストを3つの job に分けて並べ、全部が終わった後に、コードを変えて確かめる検査も3つに分けて並べる。変数が無いときと、`3` のほかの値のときは分けない。

- 2段目は、流したテストの名前をテストの一覧と照合する。抜けか重なりがあれば落ちる。
- 必須の検査は `check` の1つのまま変わらない。分けた job が1つでも落ちるか、流れなければ、緑にならない。
- 途中で変数を変えた実行は、緑にならないことがある。もう一度流す。
- テストが数分で終わるなら、分けない方が早い。job ごとに準備の時間がかかる。

### 別の機械で動かす

別の機械(self-hosted runner)で動かす workflow を足すときは、`schedule` か `repository_dispatch` で始め、job の名前を `check` にしない。公開リポジトリで、PR のコードを自分の機械の runner で自動で動かす形にはしない。
