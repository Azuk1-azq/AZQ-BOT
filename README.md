# 🛡️ AZQ BOT 公式サイト:https://sys.azuk1.com
## /webでダッシュボードを開けます
# /playは停止中です
荒らし対策・メンバー認証・サポートチケット・ロールパネル・過疎診断・モデレーションなど、サーバー管理に必要な機能を1つにまとめた高機能 Discord Bot です。`discord.py` 製で、`bot.py` 1ファイルで動きます。

- 📢 サポートサーバー: [discord.gg/tAKTK9MYdc](https://discord.gg/tAKTK9MYdc)
  (メンテナンス・障害・アップデートのお知らせはここでのみ配信します)
- 🌐 招待リンク: [sys.azuk1.com](https://sys.azuk1.com/)
重要なお知らせ:
if interaction.user.id != 1453953586626166899:,ECO_STOCK_ADMIN_ID = 1453953586626166899が定義されています。必ず自分でホスティングする場合は書き換えてください。

---

## 主な機能

| 機能 | 内容 |
|---|---|
|  荒らし対策 | 連投・同一投稿・メンション爆撃・招待リンク・NGワード・レイド(短時間の大量参加)を自動検知して対処 |
|  メンバー認証 | ボタン / 計算 / 画像CAPTCHA、アカウント年齢制限、未認証ロール、時間内に認証しない人のキック、レイド時の自動強化 |
|  サポートチケット | パネルのボタンから非公開チャンネルを自動作成。担当者、記録(.txt)の保存・DM送信、無操作での自動クローズ |
|  ロールパネル | ボタンを押すとロールを付与・もう一度押すと解除。「1つだけ選択」モードあり |
|  過疎診断 | `/kaso` でサーバーの活発度を診断。しきい値を下回ると通知(過疎アラート) |
|  脳内メーカー | `/nounai` で診断画像を作成 |
|  名言画像 | `/meigen` やメッセージの右クリックでアイコン付きの名言画像を作成 |
|  経済 | 高度な経済の体験 |
|  レベリング | サーバーの活性化 |
|  王様ゲーム | `/ousama` で参加者を募集。開始すると王様と番号が自動で決まり、番号はDMで届く |
|  投票 | `/poll` でボタン投票を作成。単一/複数選択、期間指定での自動締め切り、経過非表示、作成者による早期締め切りに対応 |
|  リマインダー | `/remind set` で指定時間にDMで通知。再起動後も保持され一覧(`/remind list`)と取消(`/remind cancel`)も可能 |
|  モデレーション | kick / ban / timeout / warn(上限で自動タイムアウト) / purge / slowmode / lock など |
|  その他 | ウェルカムメッセージ、自動ロール、ログチャンネル、`/userinfo` `/serverinfo` `/avatar` |
詳しくは公式サイトのコマンドリファレンスを確認するか、/webを使用してください

### 設定ガイド(公式サイト)

- [MEE6・Amariからのレベル移行手順](https://sys.azuk1.com/level-migration/)
- [メンバー認証の設定とVPN・サブ垢対策](https://sys.azuk1.com/verification/)
- [荒らし対策の検知基準と設定](https://sys.azuk1.com/anti-raid/)

---
プログラムがbot.pyだけの1ファイルの理由は初心者でもホスティングを簡単にするためです。

## コマンド一覧

BOT導入後は `/help` でも確認できます。★は管理者のみ実行できます。

### 誰でも使える

| コマンド | 内容 |
|---|---|
| `/help` | コマンド一覧 |
| `/ping` | BOTの応答速度、またはWebサイトのping |
| `/kaso` | サーバーの過疎度を診断 |
| `/nounai`、右クリック「脳内メーカー」 | 脳内メーカー |
| `/meigen`、右クリック「名言画像にする」 | 名言画像を作成(他の人のアイコン・名前を使うには**本人の許可が必要**) |
| `/meigenprivacy` | 自分のアイコン・名前を名言画像に使ってよいかを設定 |
| `/ousama` | 王様ゲームを開始(参加者を募集し、王様と番号を自動で振り分け。番号はDMで届く) |
| `/poll` | 投票を作成(例: `/poll question:昼食は? options:"ラーメン" "カレー" minutes:60`) |
| `/remind set` `/remind list` `/remind cancel` | リマインダー(`30m` `2h` `1d` `1h30m` の形式で指定。最長30日) |
| `/userinfo` `/serverinfo` `/avatar` | 情報表示 |

### チケット内

| コマンド | 内容 |
|---|---|
| `/ticket close` | チケットを閉じる(**作成者・スタッフ・管理者**) — 記録を保存し、チャンネルを閲覧のみにする |
| `/ticket delete` | クローズ済みのチケットを削除(★**管理者のみ**) |
| `/ticket add` `remove` `rename` | メンバーの追加・削除、名前変更(スタッフ用) |

### 管理者向け(★)

| グループ | コマンド |
|---|---|
| `/verify` | `setup` `set` `text` `panel` `status` `approve` `revoke` `bulk_approve` `raid` `disable` |
| `/ticketconfig` | `setup` `set` `staff` `panel` `block` `unblock` `status` `disable` |
| `/rolepanel` | `create` `text` `add` `remove` `delete` `list` |
| `/config` | `log_channel` `welcome` `autorole` `kaso` `automod_set` `ngword` `warn_limit` `automod_ignore` `meigen` `show` |
| モデレーション | `/kick` `/ban` `/unban` `/timeout` `/untimeout` `/warn` `/warnings` `/unwarn` `/clearwarns` `/purge` `/slowmode` `/lock` `/unlock` `/role_add` `/role_remove` |

---

## 王様ゲームの遊び方

1. `/ousama [max_players]` を実行すると、参加者の募集パネルが出ます(3〜20人、既定10人。募集は15分でタイムアウト)。
2. 「参加する」を押して参加します(「退出」で抜けられます)。
3. ホストが「開始」を押すと、王様が1人選ばれ、残りの全員に 1〜(人数-1)番の番号がランダムに配られます。
4. 開始したチャンネルに、**王様**と**参加者の一覧**が表示されます。番号は伏せたままです。
5. 各自の番号は**DM**で1回だけ届きます。王様には、王様に選ばれたことを知らせるDMが届きます。
6. 命令は、王様がチャンネルで自由に出します(例:「2番が5番を褒める」)。BOTは命令の内容に関与しません。

- 開始・中止ができるのは、ホストと「サーバー管理」権限を持つ人です。
- 同じチャンネルで同時に募集できるのは1つまでです。もう一度遊ぶときは `/ousama` をもう一度実行します。
- 参加者はDMを受け取れる設定にしてください。DMを送れなかった人がいると、チャンネルにお知らせが出ます。

---

## セットアップ

### 1. BOTを作る

1. [Discord Developer Portal](https://discord.com/developers/applications) でアプリケーションを作成し、BOTを追加します。
2. **Bot** タブの **Privileged Gateway Intents** で、次の2つを **ON** にします。
   - **Message Content Intent**
   - **Server Members Intent**
3. BOTトークンをコピーします(他人に見せない・GitHubに上げない)。

### 2. サーバーに招待する

公式の招待URLです(自分で作ったBOTを使う場合は `client_id` を差し替えてください)。

```
https://discord.com/oauth2/authorize?client_id=1556124525459013713&permissions=1099780189206&integration_type=0&scope=bot+applications.commands
```

導入後は、**BOTのロールを、管理したいメンバー・付与したいロールより上**に移動してください。下にあると、ロールの付与・剥奪やキックなどが失敗します。

### 3. 起動する

Python 3.9 以上が必要です。

```bash
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -r requirements.txt
export DISCORD_TOKEN=ここにBOTトークン   # Windows: set DISCORD_TOKEN=...
python bot.py
```

`bot.py` 上部の `TOKEN = "YOUR-TOKEN"` に直接貼り付けても動きますが、環境変数のほうを推奨します。

### 4. 環境変数

| 変数 | 内容 | 既定 |
|---|---|---|
| `DISCORD_TOKEN` | BOTトークン(必須) | なし |
| `DEV_GUILD_ID` | 数字のサーバーID。指定するとそのサーバーだけコマンドが即時反映(開発用)。公開時は空 | 空(グローバル同期) |
| `DATA_DIR` | 設定の保存先 | `bot.py` と同じ場所の `data/` |
| `PORT` | ヘルスチェック用HTTPサーバーのポート。コンテナ環境向け | 未設定(起動しない) |
| `HEAVY_WORKERS` | 画像生成(meigen/ウェルカム画像など)の同時実行スレッド数 | `max(2, min(3, CPU数))` |
| `LOOP_CONCURRENCY` | 定期処理(認証キック・チケット自動クローズなど)をサーバーごとに並行実行する数 | 8 |
| `CMD_COOLDOWN` | 全スラッシュコマンド共通の連投ガード(1人あたりコマンドごとの最短間隔/秒)。0で無効 | 3 |

### 複数のサーバーで安定して動かすために

BOTは複数サーバーを1つのプロセスで処理します。1つのサーバーでのエラーや重い処理が他に波及しないよう、次のような作りになっています。

- **サーバーごとの隔離**: 認証の未認証キック・チケットの自動クローズ・過疎アラート・期限ロールの剥奪などの定期処理は、サーバーごとに分けて実行します。1サーバーでエラーが起きても、ログに残して他のサーバーの処理は続きます。
- **同時実行数の制限**: 定期処理は最大 `LOOP_CONCURRENCY` 件ずつ並行実行します。大量のサーバーがあってもDiscord APIに負担をかけすぎません。
- **連投ガード**: すべてのスラッシュコマンドに、1人あたりコマンドごとの最短間隔(既定3秒)があります。連投しても**コマンド本体は実行されず**、「あと◯秒待ってください」と残り秒数だけが返ります。`/rank` `/ranking` `/leaderboard` `/kaso` `/ping` など重めのコマンドは、同じサーバーで同時に1つしか実行できず、前の処理が残っているときは待つように案内します。
- **CPU処理の分離**: 画像の生成(meigen・ウェルカム画像・CAPTCHAなど)はメインの処理とは別のスレッドプール(`HEAVY_WORKERS`)で動くため、生成中も他のサーバーのコマンド応答が止まりません。既定は最大3スレッドで、低コアのサーバーでもCPUを圧迫しません。
- **メモリの上限**: アクティビティ集計・連投検知・認証待ちなどのメモリ上のデータは、すべてサーバー単位・人数単位で上限があり、定期クリーンアップで整理されます。
- **設定の保護**: `guilds.json` の保存時には直前の正常な内容が `guilds.json.bak` に残り、破損時に自動復旧します。

メモリ12GB程度のサーバーであれば、数百サーバー規模でも十分に動作する設計です。CPUコアが少ない場合も、画像処理が既定で最大3スレッドに抑えられるため安心です。画像生成をさらに速くしたい場合だけ `HEAVY_WORKERS` を増やしてください。

---

## 常時起動(Oracle Cloud など Linux サーバー)

`systemd` のサービスにすると、落ちても5秒後に自動で再起動し、サーバーを再起動しても自動で立ち上がります。ファイルの場所とユーザー名は、自分の環境に合わせてください。

**1. トークンを `.env` に保存する**

```bash
echo 'DISCORD_TOKEN=ここにBOTトークン' > ~/myproject/.env
chmod 600 ~/myproject/.env
```

**2. `/etc/systemd/system/azq-bot.service` を作る**

```ini
[Unit]
Description=AZQ BOT (Discord)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=opc
WorkingDirectory=/home/opc/myproject
EnvironmentFile=/home/opc/myproject/.env
ExecStart=/home/opc/myproject/venv/bin/python /home/opc/myproject/bot.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

**3. 起動する**

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now azq-bot
journalctl -u azq-bot -f
```

ログに「ログイン: ○○」と出れば成功です。

---

## 保存されるデータ

`DATA_DIR`(既定は `data/`)に保存されます。**再起動で消えない場所**に置いてください。消えると、認証・チケット・ロールパネルなどの設定が初期化されます。

| ファイル | 内容 |
|---|---|
| `guilds.json` | サーバーごとの設定(認証・チケット・ロールパネル・警告など) |
| `user_prefs.json` | ユーザー個別の設定(名言画像の使用許可) |
| `bot.lock` | 二重起動を防ぐためのロック |
| フォントファイル | 名言画像用の日本語フォント(自動ダウンロード) |

BOTは会話の内容を保存しません。王様ゲームの参加者・王様・番号も保存しません(募集中のみメモリ上で扱い、BOTを再起動すると募集は消えます)。`/remind` で設定した内容は、通知完了または取り消しまで `data/reminders.json` に保存されます。保存する内容の詳細は `privacy.html` を参照してください。

---

## Web認証(任意・外部サービス不要)

BOT自身が、ブラウザ用の認証ページを配信します。Cloudflare・Caddy・ドメイン・トンネルは使いません。ユーザーが認証ボタンを押すと、**あなた専用・10分間・1回限り**のリンクが出て、ページで「認証する」を押すと完了します。

**BOTは接続元のIPアドレスを直接見られる**ので、次の判定もBOTの中だけでできます。

- `block_vpn`: VPN・プロキシ・データセンターの回線から認証させません。GitHub上の公開IPレンジのリストを1日1回取得し、BOTの中で照合します(IPは外部に送りません)。
- `block_alt_ip`: 同じ回線から別のアカウントが認証済みなら、承認待ち(またはキック)にします。IPアドレスは元に戻せない値(ハッシュ)にして保存し、生のIPは保存しません。`/verify clearips` で全削除できます。
- 判定は推測です。学校・会社・家族で同じ回線を使う場合などに、承認待ちになります。通したい人は `/verify approve` で承認できます。

**注意**

- 外部サービスを使わない代わりに、通信は **HTTP(暗号化なし)** です。ブラウザに「保護されていない通信」と表示されます。リンクは1回限り・10分間で、認証以外のことはできません。
- Oracle Cloud の公開IPは、停止・起動で変わることがあります。「予約済みIP」にしておくと固定できます。
- 接続元のIPを確認できない構成(リバースプロキシやトンネルの内側)では、判定を有効にしても動きません。BOTを直接公開してください。

**設定手順**

1. OracleコンソールのVCNのセキュリティリストで、TCP **8080** の受信ルールを追加します(ソース `0.0.0.0/0`)。
2. サーバー側でも開けます。

```bash
sudo firewall-cmd --permanent --add-port=8080/tcp
sudo firewall-cmd --reload
```

3. `.env` に、このサーバーの公開URLを追加して、再起動します。

```bash
echo 'WEB_URL=http://サーバーの公開IP:8080' >> ~/myproject/.env
sudo systemctl restart azq-bot
```

4. Discordで有効にします。

```
/verify set mode:Web認証 block_vpn:True block_alt_ip:True
```

## トラブルシューティング

| 症状 | 対処 |
|---|---|
| 「すでに別のプロセスでこのBOTが起動しています」と出て終了する | 同じ `data/` で別のBOTが動いています。`ps aux \| grep bot.py` で探し、`kill` で止めてください |
| コマンドが表示されない | 反映に時間がかかることがあります。開発中は `DEV_GUILD_ID` を指定すると即時反映されます |
| ロールの付与・キックに失敗する | BOTのロールが対象より下にないか、「ロールの管理」などの権限があるか確認してください |
| メンバーの参加やメッセージに反応しない | Developer Portal で **Message Content Intent** と **Server Members Intent** が ON か確認してください |
| 名言画像の文字が出ない | 日本語フォントを取得できていません。Oracle Linux では `sudo dnf install google-noto-sans-cjk-ttc-fonts` で入れられます |
| 再起動後にパネルのボタンが効かない | `data/guilds.json` が消えていないか確認してください(保存先を再起動で消えない場所にする) |
| 王様ゲームで「DMを送れませんでした」と出る | その参加者のDM設定(サーバーメンバーからのDMを許可)を確認し、`/ousama` をやり直してください |

---

## 権限について

BOTが使う主な権限と用途です。

| 権限 | 用途 |
|---|---|
| チャンネルを見る / メッセージ履歴を読む | 荒らし判定、過疎診断の集計、チケット記録の作成 |
| メッセージを送信 / 埋め込みリンク / ファイルを添付 | ログ、ウェルカム、各コマンドの結果(王様ゲームの募集パネルを含む)、パネル、記録(.txt)の送信 |
| メッセージの管理 | 荒らしメッセージの削除、`/purge` |
| メンバーをキック / BAN / メンバーをタイムアウト | モデレーション、未認証キック、警告上限での自動タイムアウト |
| ロールの管理 | 自動ロール、認証ロール、ロールパネル、`/role_add` `/role_remove` |
| チャンネルの管理 | `/slowmode` `/lock` `/unlock`、チケットチャンネルの作成・ロック・削除 |

---

## リンク

- サポートサーバー: https://discord.gg/tAKTK9MYdc
- GitHub: https://github.com/Azuk1-azq/AZQ-BOT
