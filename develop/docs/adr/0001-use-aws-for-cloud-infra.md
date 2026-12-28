# ADR 0001: クラウドインフラにAWSを採用する

- ステータス: 承認
- 日付: 2026-12-28
- 対象: `develop/api`（FastAPI）と軽量フロントエンド
- 関連: [#24 Infra設計](https://github.com/nishibu97/ml-sandbox/issues/24)

## 背景

個人実験用のFastAPIコンテナを常時公開し、リクエストが来た時だけ動かしたい。用途はAI機能とファイルアップロードなどで、最優先は費用の安さ。直近の利用者は自分だけ。OpenAI APIを呼び出し、DBは使わない。

## 決定

クラウドベンダーはAWSに統一し、APIはAWS Lambdaで動かす。

## 理由

1. 待機中の実行費が0円で、想定利用量ならLambdaの無料枠に収まる
2. 費用はCloud Runとほぼ同じで、差がつかない
3. IAM、S3、Lambdaを日常的に使うことが、AWS SAAの学習になる
4. Lambda Web Adapterを使えば、今のコンテナをほぼそのまま動かせる

構築の手軽さではCloud Runが優れる。費用に差がないため、学習効果を決め手とした。

### 見送った候補

| 候補 | 理由 |
|---|---|
| Google Cloud Run | 構築は最も簡単だが、AWSの学習にならない |
| Cloudflare Workers | 今のコンテナをそのまま動かせない |
| Cloudflare Containers | コンテナは動くが、月$5の有料プランが必須 |
| Azure Container Apps | Cloud Runに対する優位点がない |
| AWS Fargate + ALB | 待機中も月$29以上かかる |

## 構成

| 役割 | サービス |
|---|---|
| 入口、画面の配信 | CloudFront（定額Freeプラン、WAF込み）+ S3 |
| API | Lambda（コンテナ、arm64、関数URL） |
| ログイン | Amazon Cognito（LiteまたはEssentials） |
| ファイル | S3（ブラウザから直接アップロード） |
| APIキー | SSM Parameter Store（標準、SecureString） |
| イメージ | ECR |
| 構築 | Terraform（stateは非公開のS3） |
| デプロイ | GitHub Actions（OIDC） |

- リージョンは東京
- 常駐料金がかかるALB、NAT Gateway、Provisioned Concurrencyは使わない
- 独自ドメインは使わない

## 守ること

- 関数URLは`AWS_IAM`とOACで保護し、CloudFront以外から呼べないようにする
- AIを呼ぶAPIとファイルをアップロードするAPIは、ログインの実装が終わるまで公開しない
- Cognitoの自己サインアップは無効にする
- APIキーをコード、イメージ、Terraformのstateに含めない
- AIの呼び出しとAWS固有の処理は`app/clients/`に閉じ込める
- コンテナは、Lambda以外でも動く状態を保つ

## 費用

月1,000回、1回20秒、512MBの場合、使用量は10,000 GB秒で、無料枠（400,000 GB秒）の2.5%。CloudFrontとCognitoは$0。S3とECRの保管料を含めても、AWSは月$1未満の見込み。OpenAIの料金は別。

### 使いすぎの防止

| 対象 | 対策 |
|---|---|
| 大量アクセス | WAFのIP単位レート制限 |
| Lambda | 同時実行数2、メモリ512MB |
| AWS全体 | 月$5の予算。$1、$3、$5で通知し、$5でAPIのLambdaを停止 |
| OpenAI | 前払い$10、自動チャージは無効 |

- 停止は、AWS Budgets → SNS → 停止用Lambdaの順に動かし、APIの同時実行数を0にする。構築時に実際に止まることを確かめる
- クレジットで相殺されても通知と停止が働くよう、予算の集計からクレジットを除く（`IncludeCredit = false`）
- 予算の反映は遅れるため、$5は上限の保証ではない
- Lambdaの計算料金は、同時実行数2なら最大で1日約$1.2
- 新規アカウントの同時実行枠が10の場合、2件の予約はできない。引き上げまでは上限10で運用し、最大で1日約$5.8となる

## 影響とリスク

- しばらく使わないと、初回の応答が数秒遅れる。数週間使わないと初回の呼び出しは失敗し、復帰を待って再試行が必要になる
- POSTでは、ブラウザが本文のSHA-256を`x-amz-content-sha256`で送る必要がある
- OACが`Authorization`を使うため、ログイン情報は別の方法で渡す
- CloudFront定額プランへの加入は、Terraformとは別の手順になる見込み
- AWSアカウントの無料プランは最長6か月で終了し、アカウントが閉鎖される。また、無料プランではCloudFront定額プランに加入できない。このため有料プランを使う

## 今は決めないこと

必要になった時に決める。

- 応答方式（ストリーミングの有無）と、それに合わせたタイムアウト
- フロントエンドの技術（[#26](https://github.com/nishibu97/ml-sandbox/issues/26)）
- 入出力、ファイルサイズ、保存期間などの上限値
- OpenAI以外のAI、GPU、DB

## 補足

AWSの主な料金と制限は、2026-12-28に公式情報で確認した。S3とECRの保管料、見送った他社の料金は2026年10月時点の情報に基づく。構築前に公式ページで再確認する。
