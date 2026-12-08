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
