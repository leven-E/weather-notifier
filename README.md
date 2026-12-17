# 天気通知 Bot

Open-Meteo の天気情報を Discord に通知します。Discord Bot として常駐させる方法と、Webhook だけで一度通知して終了する軽量モードがあります。

## Teams の気圧急変通知

設定した地点（既定は東京）の地表気圧を、日本時間の毎日 07:00〜21:00（既定）に毎正時チェックします。Open-Meteo の当該時刻と3時間後の予報値の差が上昇・低下いずれかに 3.0 hPa（既定）以上なら、通知文と地表気圧の24時間グラフをテキストの Adaptive Card で送ります。同じ急変が続いている間は再通知せず、基準を下回ってから次に急変した時に改めて送ります（直前の通知対象時刻の判定が同じ向きで基準以上なら送りません。通知対象外の時刻や、向きが反転した場合は新しい急変として送ります）。

Teams の Workflows で、Webhook の受信時に指定のチャネルへカードを投稿するワークフローを作成します。この送信元で使用できる認証設定（「誰でも」）を選び、発行された URL を `WEBHOOK_URL` としてホストの Secret 管理やリポジトリ直下の `.env` に設定します。[Microsoft のリクエスト仕様](https://learn.microsoft.com/en-us/connectors/teams/#request-body-schema)

Linux の systemd ユーザータイマーを使う場合は、リポジトリを `~/weather-notifier` に置き、下記の手順で `.venv` を作成してから、リポジトリで次を実行します。

```sh
install -Dm644 scripts/weather-teams-alert.service ~/.config/systemd/user/weather-teams-alert.service
install -Dm644 scripts/weather-teams-alert.timer ~/.config/systemd/user/weather-teams-alert.timer
systemctl --user daemon-reload
systemctl --user enable --now weather-teams-alert.timer
```

別のディレクトリを使う場合は、サービスユニット内のパスを調整します。ログアウト後も稼働させる場合は、ホストでユーザーの systemd linger を有効にします。手動で同じチェックを実行するには `python teams_alert.py` を使います。時間帯と急変条件を満たした場合は、手動実行でも実際に送信されます。

`python teams_alert.py --test` で通知文のカードを1件テスト送信できます。Teams の投稿先で同じ照合 ID を確認してください。投稿が見つからない場合は Workflows の実行履歴でカード投稿アクションを確認してください。

## Codex cloud / 一般的なクラウド環境での起動

Python 3 と pip を用意した作業ディレクトリで依存を導入します。

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

環境変数 `WEBHOOK_URL` に Discord Webhook URL を設定すると、Bot トークンなしで一度だけ通知できます。

```sh
python main.py --once
```

Bot として常駐させる場合は `DISCORD_BOT_TOKEN` を設定して次を実行します。

```sh
python main.py
```

外部公開が必要な環境ではポート設定も行ってください。常駐モードのみ API サーバーを起動します。

## 環境変数

値は環境変数または実行環境の Secret 管理に設定してください。認証情報を設定ファイルやログに出さないでください。

| 変数 | 用途 |
| --- | --- |
| `WEATHER_DEFAULT_CITY` | 通知対象都市。未設定時は設定ファイルの都市、さらに未指定なら東京 |
| `WEATHER_CONFIG_PATH` | 設定 JSON のパス。既定はリポジトリ内 `config.json` |
| `WEATHER_HISTORY_PATH` | 通知履歴 JSON のパス。既定はリポジトリ内 `history.json` |
| `WEATHER_USER_SETTINGS_PATH` | ユーザー設定 JSON のパス。既定はリポジトリ内 `user_settings.json` |
| `WEATHER_PORT` | 常駐時の API ポート。既定は 8080 |
| `WEBHOOK_URL` | Webhook URL。Teams 通知の場合は Teams Workflows の URL、Discord の単発通知の場合は Discord の URL |
| `TEAMS_WEBHOOK_URL` | `WEBHOOK_URL` が未設定の場合に使用する Teams Webhook URL |
| `ALERT_CITY` | Teams 気圧通知の地点（都市名）。既定は `Tokyo,JP` |
| `ALERT_LATITUDE` / `ALERT_LONGITUDE` | 設定すると `ALERT_CITY` の名前のまま、この座標で判定する（駅周辺など都市名で引けない地点用） |
| `ALERT_LOCATION_NAME` | 座標を指定したときのカード上の地点名。既定は `ALERT_CITY` |
| `PRESSURE_ALERT_THRESHOLD_HPA` | 通知する気圧差（hPa）。既定は 3.0 |
| `ALERT_START_HOUR` / `ALERT_END_HOUR` | 判定する時間帯（日本時間、両端を含む）。既定は 7 と 21 |
| `DISCORD_BOT_TOKEN` | Discord Bot トークン。常駐 Bot モードに必要 |
| `DISCORD_CHANNEL_ID` | Bot の通知先チャンネル ID |

`user_settings.example.json` は個人設定の形式例です。実際の `user_settings.json` はローカルに作成し、Git 管理に含めないでください。

## ライセンス
コードは MIT。同梱の NotoSansCJKjp-Regular.otf は SIL Open Font License 1.1。
