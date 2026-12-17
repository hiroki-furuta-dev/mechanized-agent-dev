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

## CI を働かせる

`uv run mad init` は `.github/workflows/check.yml` を置く。この workflow は、main 宛ての PR の中身を、main が固定した版の検査で検査する。workflow と検査のコードは main の側から取るので、PR は自分を検査するものを書き換えられない。

- 保護する対象に触れない PR は、`check-strict` が合格すると `check` が緑になる。
- 保護する対象(`pyproject.toml` と、`[tool.mad]` の `protected` に書いたもの)を変える PR は、`check-strict` が落ち、Environment `protected-change` の承認を待つ。承認の後、PR の側の環境(PR の `uv.lock`)で、main が固定した版の検査のコードがもう一度検査する。依存を足す PR と、この道具の版を上げる PR は、この道を通る。
- 既定のブランチの名前は `main` に固定している。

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

別の機械(self-hosted runner)で動かす workflow を足すときは、`schedule` か `repository_dispatch` で始め、job の名前を `check` にしない。公開リポジトリで、PR のコードを自分の機械の runner で自動で動かす形にはしない。
