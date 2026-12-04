# example01

Markup Diff Reviewの動作確認に使う最小サンプルである。

## 構成

```text
example01/
  antora-playbook.yml
  docs/
    antora.yml
    modules/
      ROOT/
        nav.adoc
        pages/
          index.adoc
          setup.adoc
  old-site/
    example/1.0/
      index.html
      setup.html
      removed.html
  new-site/
    example/1.0/
      index.html
      setup.html
      added.html
```

`docs/`はAntoraコンポーネントの最小例である。`old-site/`と`new-site/`は、Antoraが生成したHTMLを模した簡易出力であり、`article.doc`、`nav`、`header`、`footer`などの要素を含む。

## 比較例

Markup Diff ReviewのCLI引数として、以下の2フォルダーを指定する。

```bash
uv run markup-diff-review sample/example01/old-site sample/example01/new-site
```

現時点ではCLI起動確認のみでWeb UIは未実装である。差分処理の単体テストや手動確認では、この2フォルダーを入力サンプルとして利用する。


## Pages preview fixture A

Public preview revision A2.

![Fixture image](pages-preview-fixture.svg)
