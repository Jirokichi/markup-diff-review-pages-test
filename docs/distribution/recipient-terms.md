# 受領者向け条件

本体のMIT適用は確定済みである。第三者ソフトウェアの配布条件と、最終exe・対応資料・公開URLの確認は継続中であり、配布台帳は候補状態である。

## 第三者ソフトウェア

GNU libiconvその他の第三者ソフトウェアには、同梱した各ライセンスが適用される。それらが認める複製・改変・再配布等の権利を、アプリ独自部分の条件によって制限しない。対応するソース、patchと再ビルド資料は同じ配布一式へ添付する。

## Windows版に同梱するMicrosoftコードの条件

Windows x64版のexeには、CPython 3.12.10の公式Windows配布物に含まれるMicrosoft Visual C++ランタイム（`VCRUNTIME140.dll`と`VCRUNTIME140_1.dll`）を同梱する。対応資料ZIP内のexeにも同じ条件が適用される。

同梱のMicrosoftコードは、[CPythonのWindows向け追加条件](https://github.com/python/cpython/blob/v3.12.10/PC/crtlicense.txt)と、適用される[Microsoft Visual C++ランタイムの利用条件](https://visualstudio.microsoft.com/license-terms/vs2022-cruntime/)を確認し、これらに同意の上で使用する。CPythonのライセンス本文は、展開した対応資料の `notices/runtime/cpython/LICENSE.txt` と、アプリの「OSSライセンス」画面からも確認できる。

このMicrosoftコードを含むプログラムを再配布する場合は、Microsoftの再配布条件に従い、外部の利用者と再配布者に、Microsoftの条件と同等以上に当該コードを保護する条件への同意を求める。これらの条件の適用範囲は、同梱するMicrosoftコードである。

## アプリ独自部分の条件（MIT）

アプリ独自部分にはMIT Licenseを適用する。著作権表示は `Copyright (c) 2026 jirokichi` であり、許諾本文は [LICENSE](../../LICENSE) を参照する。同じ本文を対応資料に含め、Python配布物にも同梱する。

本体の利用・複製・改変・再配布・販売等はMIT Licenseの条件に従う。複製または実質的な部分へ著作権表示と許諾表示を保持する。原文は <https://opensource.org/license/mit> を参照し、添付するLICENSEを適用本文の正本とする。

## LGPLへの対応に関する許諾

受領者が、同梱LGPLライブラリを改変した版または互換性のある版と組み合わせ、自己の使用のために本アプリを動かす目的に限り、アプリ独自部分の必要な改変・再ビルド・再リンクを許諾する。その改変をデバッグするために必要な解析も許諾する。

本体の一般への再配布は上記のMIT Licenseに従う。上記のLGPL対応に必要な許諾と、第三者ライセンスが認める権利を本体条件によって制限しない。第三者ソフトウェアの権利とアプリ独自部分の権利を区別し、同梱ソフトウェア全体をMIT Licenseへ変更したとは扱わない。

## 資料の同時提供と保管

公開用リポジトリは [markup-diff-review-pub](https://github.com/jirokichi-dev/markup-diff-review-pub) である。初回はWindows x64 exeと、対応ソース・本体LICENSE・第三者通知・再ビルド資料を含む対応資料ZIPを同じGitHub Releaseから取得できるようにし、対象版の固定commitを記録する。

更新・問い合わせ・配布判断は `jirokichi` が担当する。正式配布した各版のexe・対応資料ZIP・対応記録を原則削除・上書きせず保持し、対象版のhashと資料IDを配布時の記録へ残す。受領者には資料ZIPの保存を案内する。公開時の問い合わせ先は公開先リポジトリのGitHub Issuesとし、ローカル準備中は公開窓口未設置である。具体的なURLはGitHub公開先の設定後に記載する。

書面による後日のソース提供申出は採用しない。将来、同時添付以外の提供方法や追加の契約を採用する場合は、適用するライセンスとの整合を別途確認する。
