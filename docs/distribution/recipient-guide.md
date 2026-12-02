# Windows配布資料の案内

配布候補向けの案内である。本体のMIT適用と担当・保持方針は確定している。正式配布前に台帳の未確認事項、公開用ソースと最終成果物を確認する。

配布先は [markup-diff-review-pub](https://github.com/jirokichi-dev/markup-diff-review-pub) である。監査中の候補はPrivateで検証・保管し、承認した固定commitから正式配布する。

公開側へ対象版のソースをcommitし、移動するbranch先端ではなく固定commitを記録する。初回はWindows x64 exeと、対応ソース・本体LICENSE・第三者通知・再ビルド資料を含む対応資料ZIPを同じGitHub Releaseから取得できる形にし、Releaseページのリンクを共有する。GitHubの自動生成Source codeだけではリポジトリにないlibiconv等のソースを含まないため、対応資料ZIPも保管する。本体はMIT Licenseを適用し、著作権表示は `Copyright (c) 2026 jirokichi` とする。第三者ソフトウェアには各部品の条件を適用し、最終配布構成での確認結果を記録する。

更新・問い合わせ・配布判断の担当は `jirokichi` である。公開時の問い合わせ先は公開先リポジトリのGitHub Issuesとし、ローカル準備中は公開窓口未設置である。後からソースを請求する書面による申出には依存しない。正式配布した各版のexe・対応資料ZIP・対応記録を原則削除・上書きせず保持し、受領者にも資料ZIPの保存を案内する。

## exeを使用・再配布する前に

Windows x64版の単体exeと対応資料ZIP内のexeには、同じMicrosoft製ランタイムが含まれる。[受領者向け条件](recipient-terms.md)を開き、「Windows版に同梱するMicrosoftコードの条件」を確認する。CPythonの追加条件の原文は、展開したZIPの `notices/runtime/cpython/LICENSE.txt` でも参照できる。

## 内容と照合

- `distribution.json`: アプリ版、source commit、配布入力の未コミット変更の有無、添付物のhash。
- `LICENSE`: 本体のMIT許諾本文。アプリソース内の同名ファイルと同じ正本を格納する。
- `artifacts/`: 対応exe、構成証跡、再リンクの報告とpatch。調査用の資料では添付物が不足する場合がある。
- `application/markup-diff-review-source.tar`: 再ビルドに使う対象commitのアプリソース、ビルド定義とlockfile。
- `sources/`: lxmlと内包ライブラリの固定ソース、静的ライブラリ、原版wheel。
- `notices/`: ライセンス本文、著作権表示、付随通知。
- `docs/distribution/`: 再ビルド手順と受領者向け条件。
- `manifest.json`: 全ファイルのSHA-256。`ledger.json`に対象と確認状態を記録する。

ZIPとアプリソースのtarを別のディレクトリへ展開する。アプリソース内でREADMEのPython環境を用意し、`uv run python bin/distribution_materials.py --verify-record <recordの場所>`で資料を照合する。改変・欠落・余分なファイルがある場合は失敗する。アプリソースのGit checkoutは必須ではない。

## 再リンク

`rebuild-windows.md`のGit、Visual Studio C++ x64、対象Windows SDK、Python 3.12.10 x64等を用意する。Gitはソースへのpatch適用に使用する。標準ビルドツールと固定Python/Node/npm依存の初回準備には公式配布元への接続が必要になる場合がある。

アプリソースのルートで、次のPowerShell例により同梱取得物をcacheへ置く。`$record`は展開した資料の場所へ設定する。

```powershell
$record = 'C:\materials\対象のrecord-ID'
$cache = Join-Path (Get-Location) 'build/distribution-cache'
$ledger = Get-Content (Join-Path $record 'ledger.json') -Raw | ConvertFrom-Json
foreach ($asset in $ledger.assets) {
    $directory = Join-Path $cache $asset.sha256
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
    Copy-Item (Join-Path (Join-Path $record 'sources') $asset.filename) (Join-Path $directory $asset.filename)
}
uv run python bin/distribution_materials.py --verify-assets
```

続いて`rebuild-windows.md`の手順を使う。スクリプトはlibiconvに文字コード別名を追加し、原版で失敗する変換が改変版で成功すること、lxmlの再リンク、改変pydを含む検証用exeの起動を確認する。正式exeを上書きしない。実測compiler・SDKと入力hashは添付の再リンク報告を参照する。

ライブラリ等の条件は`notices/`を参照する。アプリ独自部分のMIT許諾と改変・再リンク・デバッグについては`LICENSE`と`recipient-terms.md`を参照する。本案内やhash検証の成功だけで配布承認済みとはならない。
