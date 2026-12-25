<!-- =============================================================================
SYNWAVE-TOOLS
Copyright (C) JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
GPL-3.0-or-later - see LICENSE
============================================================================= -->

<p align="center">
  <img src="images/SYNWAVE_BANNER.svg" alt="SYNWAVE-TOOLS banner" width="100%">
</p>

# SYNWAVE-TOOLS

<p align="center">
  <a href="README.md">English</a> |
  <a href="README_spa.md">Español</a> |
  <a href="README_deu.md">Deutsch</a> |
  <a href="README_fra.md">Français</a> |
  <a href="README_ita.md">Italiano</a> |
  <b>日本語</b> |
  <a href="README_zho.md">简体中文</a> |
  <a href="README_por.md">Português</a>
</p>

**開発ツール。検証、診断、ログ解析、実験室向けの補助を提供します。**

<p align="center">
  <img src="https://img.shields.io/badge/License-GPL%203.0--or--later-D90429.svg" alt="GPL-3.0-or-later">
  <img src="https://img.shields.io/badge/Language-Python-5E656E.svg" alt="Language: Python">
  <img src="https://img.shields.io/badge/Version-0.0.5-D90429.svg" alt="Version: 0.0.5">
  <img src="https://img.shields.io/badge/Maturity-scaffolding-0B0B0D.svg" alt="Maturity: scaffolding">
</p>

---

**現状の正直な説明:** このリポジトリは初期段階です。実装されているのは以下に挙げる内容だけで、SYNWAVE の実機で動かしたものもありません。

---

## 📋 概要

| | |
|---|---|
| バージョン | `0.0.5` |
| 成熟度 | 初期段階 |
| 技術構成 | Python 3.11+ |
| 対象 | 開発用コンピューター |
| ライセンス | GPL-3.0-or-later |
| テスト | 165 (`unittest`) |

## 📡 これは何か

開発ツール。検証、診断、ログ解析、実験室向けの補助を提供します。

SYNWAVE は、外部増幅器向けの小信号 RF 出力を持つデジタル FM（87-108 MHz）と DAB（174-230 MHz）の送信機・励振器のプロジェクトです。数値は設計目標であり、実測値ではありません。

## 🧩 アーキテクチャ

<p align="center">
  <img src="images/architecture.svg" alt="アーキテクチャ" width="100%">
</p>

製品の構成要素が実行時にこれらへ依存することはありません。

## 🔧 現時点の内容

隣にある各 SYNWAVE チェックアウトのマニフェストを読み、バージョンと問題を報告するコマンドとテストがあります。周波数計画の計算ツールと、ログ記録を SYNWAVE-CORE のスキーマと照合する検査もあります。2 つのアナライザーが DAB の ETI(NI) と EDI のストリームを読みます。ストリームを作るコードとは何も共有しないため、そのコードを検査できます。オーディオリーダーは ETI または EDI からサブチャンネルを 1 つ取り出します。DAB の音声は WAV に、DAB+ はオーディオのスーパーフレームとアクセスユニット（AAC の音声は利用者が用意するデコーダーを通した場合のみ）、ダイナミックラベル、スライドショーを扱います。ストリームインスペクターは ETI または EDI を解析し、FIC の内容すべて（サービス、ラベル、コンポーネント、誤り保護、シグナリング）、各 FIG の頻度、エラーをテキストまたは JSON で出力します。CI ではその結果を etisnoop の結果と比較します。ソフトウェア受信機（無線なし）は ETI または EDI ストリームのサービスを一覧表示し、1 つを WAV か標準出力に出します（DAB+ の AAC はシステムの libfaad2 を使用）。ラベル、スライドショー、レベルメーターも備えます。ストリームコンバーターは、ETI（raw、streamed、framed）と EDI（AF、および誤り保護付き PFT）をファイル、UDP、TCP、WebSocket で受信、変換、切り出し、記録し、多重の周期どおりに再生します。検索ツールはローカルネットワーク内の EDI サーバーを一覧にします。CI では odr-dabmux、dablin、odr-dabmod と照合して確認します。

変換ツールは ETI(NA)、MPEG トランスポートストリーム、ZeroMQ の読み書きもできます。サーバーはアドレスを指定しない限りこのコンピューターだけで待ち受け、パスワードを求めることもできます（設定しない限りオフ。暗号化ではありません）。模擬データでのみ試しています。

プレーヤー（`python -m synwave_tools.player`、リリース 0.0.5 以降）は、ETI または EDI ストリームのサービスを 8 言語の Web ページに表示し、1 つをブラウザーで再生して、テキスト、画像、レベルを示します。自動では起動せず、アドレスを指定しない限り本体からの接続だけを受け付けます。パスワードを要求することもできます。

## 📸 スクリーンショット

表示されているコマンドの実際の出力を `tools/screenshots.py`（ワークフロー `Screenshots`）が画像にしたものです。公開リポジトリのマニフェストを読み取ったもので、バージョンと成熟度は撮影時点のものです。

<p align="center">
  <img src="docs/screenshots/manifest-scan.png" alt="ファミリーのマニフェストのスキャン" width="90%">
  <br>
  <sub>ファミリーのマニフェストのスキャン</sub>
</p>

## 📊 プロジェクトの状況

| 項目 | 状態 |
|---|---|
| 構成、テスト、CI | 🟡 |
| 機能 | 🟡 |
| 実機での検証 | 🔴 |

🟡 着手済み、💡 予定、🔴 未実施。

## 📂 リポジトリ構成

```text
SYNWAVE-TOOLS/
├── .github/
│       # ワークフローとテンプレート
├── docs/
│       # ドキュメントと図の元データ
├── images/
│       # バナー、アイコン、図
├── src/
│       # ソースコード
├── tests/
│       # テスト
├── tools/
│       # ツールと検証スクリプト
├── README.md, README_deu.md, README_fra.md, README_ita.md
│   README_jpn.md, README_por.md, README_spa.md, README_zho.md
│       # この文書の 8 言語版
├── CODE_OF_CONDUCT.md, CONTRIBUTING.md, SECURITY.md
│   SUPPORT.md
│       # 貢献、行動規範、セキュリティ、サポート
├── .gitattributes, .gitignore
│       # Git の設定
├── pyproject.toml
│       # ビルド設定
├── build-test.bat, build-test.sh, build.bat, build.sh
│   run.bat, run.sh, test.bat, test.sh
│       # ビルド・テスト・実行用スクリプト
├── CHANGELOG.md
│       # 変更履歴
├── LICENSE
│       # ライセンス本文
└── synwave.project.json
        # プロジェクトマニフェスト
```

<p align="center">
  <img src="images/repository-structure.svg" alt="リポジトリ構成" width="100%">
</p>

## 🚀 はじめに

リポジトリを検査してから、ビルドとテストを行います。ビルドは GitHub Actions でも実行されます。

```bash
python tools/synwave_ci_validate.py
python -m compileall -q tools tests
python -m unittest discover -s tests -v
```

## 🛡️ 安全

既定では何も送信しません。アームは設定とは別の操作で、独立したハードウェアの RF 禁止が最終決定権を持ちます。古い値や欠けた値は不明であり、正常とは扱いません。多くの国で送信には免許が必要です。

## 🔗 関連リポジトリ

**SYNWAVE** は独立したリポジトリで構成されています。それぞれに固有のバージョン、テスト、README があります。全体は次のとおりです。

* **[SYNWAVE-CORE](https://github.com/JuanenRac/SYNWAVE-CORE)** - SYNWAVE の共通モデル。他のリポジトリが土台にする契約と定義です。
* **[SYNWAVE-DOCS](https://github.com/JuanenRac/SYNWAVE-DOCS)** - SYNWAVE の公開ドキュメントと、ブランド画像と全リポジトリの README を生成するツールです。
* **[SYNWAVE-SERVER](https://github.com/JuanenRac/SYNWAVE-SERVER)** - SYNWAVE のサーバー。API、状態、オーケストレーションについてクライアントが接続する唯一の窓口です。
* **[SYNWAVE-STUDIO](https://github.com/JuanenRac/SYNWAVE-STUDIO)** - コンピューターから SYNWAVE を設定・操作する Web アプリケーションです。
* **[SYNWAVE-HMI](https://github.com/JuanenRac/SYNWAVE-HMI)** - ESP32-P4 タッチディスプレイ上の、装置のローカル操作卓です。
* **[SYNWAVE-ANDROID](https://github.com/JuanenRac/SYNWAVE-ANDROID)** - スマートフォンやタブレットから SYNWAVE を監視・操作する Android アプリです。
* **[SYNWAVE-IOS](https://github.com/JuanenRac/SYNWAVE-IOS)** - SYNWAVE を監視・操作する iPhone アプリです。Android 版を移植したものです。
* **[SYNWAVE-WATCH-ANDROID](https://github.com/JuanenRac/SYNWAVE-WATCH-ANDROID)** - 手首でアラートと簡単な状態を確認する Wear OS アプリです。
* **[SYNWAVE-MEDIA](https://github.com/JuanenRac/SYNWAVE-MEDIA)** - メディアの取り込み。符号化の前段となる入力、バッファ、リサンプリング、メタデータを担当します。
* **[SYNWAVE-ENCODER](https://github.com/JuanenRac/SYNWAVE-ENCODER)** - プロジェクトで独自開発する SYNWAVE の符号化エンジンです。
* **[SYNWAVE-MUX](https://github.com/JuanenRac/SYNWAVE-MUX)** - 放送方式ごとの多重化を担当します。対象は FM と DAB です。
* **[SYNWAVE-BROADCAST](https://github.com/JuanenRac/SYNWAVE-BROADCAST)** - 放送サービスの編成と調整。プロファイル、継続性、切り替えを扱います。
* **[SYNWAVE-CONTROL](https://github.com/JuanenRac/SYNWAVE-CONTROL)** - サービスとハードウェアの境界。抽象化、ドライバー、監視を担当します。
* **[SYNWAVE-FPGA](https://github.com/JuanenRac/SYNWAVE-FPGA)** - FPGA 設計。信号経路のリアルタイム部分とハードウェア保護を担当します。
* **[SYNWAVE-RF](https://github.com/JuanenRac/SYNWAVE-RF)** - RF 制御。プロファイル、送信許可、校正データ、テレメトリを扱います。
* **[SYNWAVE-RF-ANALYZER](https://github.com/JuanenRac/SYNWAVE-RF-ANALYZER)** - 出力信号から結合して取り出したサンプルの取得と測定を担当します。
* **[SYNWAVE-HARDWARE](https://github.com/JuanenRac/SYNWAVE-HARDWARE)** - キャリア基板の設計ファイル。変換器、クロック、小信号 RF、インターロックを含みます。
* **[SYNWAVE-PA](https://github.com/JuanenRac/SYNWAVE-PA)** - FM と DAB を分けた電力増幅段と、そのフィルター・冷却の設計です。
* **[SYNWAVE-POWER](https://github.com/JuanenRac/SYNWAVE-POWER)** - 電源、直流配電、保護、電源投入順序の設計です。
* **[SYNWAVE-FIRMWARE](https://github.com/JuanenRac/SYNWAVE-FIRMWARE)** - モジュール内のコントローラー用ファームウェアです。増幅段、電源、補助監視を対象とします。
* **[SYNWAVE-OS](https://github.com/JuanenRac/SYNWAVE-OS)** - 演算モジュール用の Linux イメージ。サービス、更新、復旧を含みます。
* **[SYNWAVE-INFRA](https://github.com/JuanenRac/SYNWAVE-INFRA)** - 配布まわり。パッケージ化、署名、構成部品一覧、展開、切り戻しを担当します。
* **SYNWAVE-TOOLS** (このリポジトリ) - 開発ツール。検証、診断、ログ解析、実験室向けの補助を提供します。
* **[SYNWAVE-TEST](https://github.com/JuanenRac/SYNWAVE-TEST)** - エコシステム全体向けのシミュレーター、適合性テストベクトル、試験ベンチです。
* **[SYNWAVE-SDK](https://github.com/JuanenRac/SYNWAVE-SDK)** - SYNWAVE の公開 API を使うプログラム向けのクライアントライブラリです。
* **[SYNWAVE-UPDATER](https://github.com/JuanenRac/SYNWAVE-UPDATER)** - コンピューター上の SYNWAVE リポジトリを、コマンドラインまたは 8 言語のウィンドウから、1 プロジェクトずつ検出・インストール・更新します。

## 👤 作者

**JuanenRac (Electro Hobby 3D)** · electrohobby3d@gmail.com

## 📄 ライセンス

詳細は [LICENSE](LICENSE) (GPL-3.0-or-later).
