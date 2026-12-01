# many-diffs

比較件数が多い状態を手動確認するためのサンプルである。

## 構成

```text
many-diffs/
  old-site/
    example/2.0/
      _images/
        deprecated-architecture.svg
        overview-architecture.svg
        status-diagram.svg
      api.html
      glossary.html
      image-removed.html
      image-updated.html
      legacy-install.html
      old-cli.html
      operations.html
      overview.html
      permissions.html
      release-notes.html
      setup.html
      troubleshooting.html
  new-site/
    example/2.0/
      _images/
        overview-architecture.svg
        status-diagram.svg
      api.html
      dashboard.html
      glossary.html
      image-removed.html
      image-updated.html
      migration.html
      operations.html
      overview.html
      permissions.html
      release-notes.html
      setup.html
      troubleshooting.html
```

## 比較例

Markup Diff ReviewのCLI引数として、以下の2フォルダーを指定する。

```bash
uv run markup-diff-review sample/many-diffs/old-site sample/many-diffs/new-site --no-open-browser
```

ページ一覧では、14ページの比較結果を確認できる。内訳は`modified`が9件、`unchanged`が1件、`added`が2件、`deleted`が2件である。`overview.html`にはローカル画像を参照するimageblockを含め、差分詳細で画像プレビューを確認できる。`image-removed.html`では画像ブロック削除、`image-updated.html`では同じ`src`の画像ファイル内容更新を確認できる。
