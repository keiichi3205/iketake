# Instagram へ投稿するまでの手順

この仕組みは **Instagram API with Unified Login**（統合ログイン、
ホスト: `graph.facebook.com`）を使う。

以前は Instagram ログインによる経路（`graph.instagram.com`）を使っていたが、
2026年末の時点で管理画面にこう出るようになった。

> InstagramログインによるAPI設定は、新しいアプリでは利用できません。
> 代わりに、アプリは統合ログインを使用したAPI設定を使用します。

つまり新しいアプリでは統合ログインしか選べない。Instagram ログイン経路との違いは
四点だけで、やることの筋は変わらない。

- **ビジネスポートフォリオが必要**（Facebook ページは不要のまま）
- 認可に **ログイン設定ID（config_id）** を渡す
- 受け取るのが **システムユーザーアクセストークン**。既定のテンプレートでは
  「トークンは期限切れになりません」と書かれている。60日ごとの更新が要らない
- 権限の名前が `instagram_basic` / `instagram_content_publish`

所要はだいたい40分。Meta の管理画面は公式文書より先に変わるので、
文言が食い違っていたら**画面のほうを信じる**。

---

## 0. 前提

- Instagram のアカウントが **プロアカウント**（ビジネスまたはクリエイター）で、
  かつ**公開**であること
  アプリの 設定 → アカウントの種類とツール → プロアカウントに切り替える
- **ビジネスポートフォリオ**を一つ持っていること
  <https://business.facebook.com/> で作る。アカウントを作る操作なので自分で行う
- 投稿する画像を**公開URLで配れること**
  Meta 側が画像を取りに来るため。既定では GitHub の public リポジトリに
  コミットして `raw.githubusercontent.com` から配る（`publish.uploader: github_raw`）

---

## 1. Meta のアプリを作る

1. <https://developers.facebook.com/apps/> を開き、**アプリを作成**
2. **アプリの詳細** — アプリ名と連絡先メール
3. **ユースケース** — 左のフィルタを「すべて」にして
   **「Instagramでメッセージとコンテンツを管理」** を選ぶ
   （「その他」の中にはない。公式文書の "Other → Business" は古い）
4. **ビジネスポートフォリオ** — 持っているものを選ぶ。必須
5. 作成後、左メニューの **Instagram → API設定**

## 2. ログイン設定を作る

**Instagram → API設定** の画面で、上の選択肢が
「Instagram API（統合ログイン）」になっていることを確かめる。

1. **1. ビジネス向けFacebookログインを設定する** の
   **新しい設定を作成** を押す
2. 「ログイン設定の詳細を確認」が出たら **テンプレートから作成**
3. できた設定の **設定ID** を控える → `.env` の `IG_CONFIG_ID`
4. 同じ画面の **リダイレクトURL** に、自分の到達できるURLを入れて保存する

```
https://keiichi3205.github.io/iketake/
```

実際にページが無くてもよい。許可した直後にブラウザがこのURLへ
`?code=...` を付けて飛ぶので、そのURLをコピーして使うだけである。
`https://localhost/` は弾かれることがあるので、GitHub Pages のURLが無難。

> 末尾のスラッシュまで含めて、ここで登録した文字列と `.env` の
> `IG_REDIRECT_URI` が**完全に一致**していないと `redirect_uri` エラーになる。

テンプレートは必要以上の権限（`ads_management`、`instagram_manage_messages` など）を
求めてくる。作成時には外せないが、あとから
**ビジネス向けFacebookログイン → 設定** で削れる。
この仕組みが実際に使うのは `instagram_basic` と `instagram_content_publish` だけ。

## 3. 投稿先のアカウントを割り当てる

**2. アクセストークンを生成する** で、投稿したい Instagram アカウントを追加する。
加えて **アプリの役割 → 役割** で、そのアカウントに
**Instagram テスター** の役割を割り当てる。

自分が持っていてアプリに役割を与えたアカウントへ投稿するだけなら、
**App Review は要らない**。管理画面の アクセス許可と機能 で
`instagram_basic` と `instagram_content_publish` が
**「テスト準備完了」** と表示されていれば、その状態である。

## 4. `.env` を書く

使うのは **アプリの設定 → ベーシック** にある「アプリID」と「app secret」。
**Instagram アプリIDとシークレットではない。**公式文書が明記している。

> Use your Meta app ID and app secret, not your Instagram app ID and secret.

```
IG_APP_ID=29985571227796878
IG_APP_SECRET=（アプリの設定 → ベーシック の app secret）
IG_CONFIG_ID=1944686903576904
IG_REDIRECT_URI=https://keiichi3205.github.io/iketake/
```

`.env` は `.gitignore` に入っている。GitHub には絶対に入れないこと。

## 5. 認可してトークンを取る

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli auth
```

出てきたURLをブラウザで開き、Facebook でログインして、
ビジネスポートフォリオと Instagram アカウントを選んで許可する。
リダイレクト先で「ページが見つかりません」と出るが、それで正しい。
**アドレスバーのURLをまるごとコピー**して次を実行する。

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli auth --code "https://keiichi3205.github.io/iketake/?code=AQB..." --save
```

`--save` を付けると、トークンと user ID を画面に出さずに `.env` へ直に書く。
付けなければ何も保存しない。

確認する。

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli whoami
```

`username` が出れば通っている。24時間あたりの投稿枠の残りも一緒に出る。

## 6. GitHub の Secrets に入れる

```bash
gh secret set IG_USER_ID
gh secret set IG_ACCESS_TOKEN
```

（`OPENAI_API_KEY` は設定済み。`GITHUB_TOKEN` はワークフローが自動で持つ）

## 7. まず DRY_RUN のまま試す

`.env` の `DRY_RUN=1` のあいだは、どれだけ叩いても Instagram へは送信しない。

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli generate
PYTHONPATH=src .venv/bin/python -m shiitake.cli publish        # 画像のアップロードまで
```

画像の公開URLが表示される。ブラウザで開いて見えることを確かめる。
見えなければ Meta 側も取りに行けない。

本番で投稿するときだけ `DRY_RUN=0`。GitHub Actions では
`publish.yml` が `/post` コメントを受けたときだけ `DRY_RUN=0` で走る。

---

## つまずきやすいところ

| 症状 | 原因 |
|---|---|
| ユースケースに Instagram が見つからない | フィルタが「その他」になっている。「すべて」にする |
| ビジネスポートフォリオが必要と言われる | 統合ログインでは必須。business.facebook.com で作る |
| ビジネス設定の画面が出ない | ポートフォリオが複数あると選択画面に飛ぶ。一つ選べば開く |
| リダイレクトURLが保存できない | `https://localhost/` は弾かれる。到達できる https のURLにする |
| `redirect_uri` が一致しないと言われる | 登録したURLと `.env` の文字列が違う。末尾のスラッシュまで揃える |
| `code` を渡しても失敗する | 認可コードは発行から1時間で失効し、一度しか使えない。取り直す |
| トークンは取れたがアカウントが空 | 役割タブで Instagram テスターを割り当てていない |
| メディア作成で `image_url` を取得できないと言われる | 画像URLが非公開。リポジトリが private だと raw は配信されない |
| `(#10) Application does not have permission` | アカウントがプロアカウントでない。または公開になっていない |

## この経路で分かっていること

- トークン交換は `GET graph.facebook.com/v27.0/oauth/access_token` に
  `client_id` `client_secret` `code` の三つだけ。`redirect_uri` も
  `grant_type` も渡さない（Instagram ログイン経路とは違う）
- 投稿先のIDは `/me` では**取れない**。`/me` は「ビジネス統合システムユーザー」を
  指すので、`/me/assigned_instagram_accounts` から取る
- 画像は**公開到達可能なJPEGのURL**でしか渡せない（Meta がサーバー側で取得する）
- コンテナを作ってから公開するまで二段階。コンテナが `FINISHED` になるのを待つ
- `is_ai_generated` を立てて送っている。AI生成であることをプラットフォームにも伝える
- `alt_text` に代替テキストを入れている（キャプションとは別）
- 24時間の移動枠で **API からの投稿は100件まで**（公式ページ内にカルーセルの項だけ
  50件と書かれた箇所もあり、数字が食い違っている）。1日1件なら関係ない。
  `whoami` で残り枠を確認できる
- システムユーザートークンは、既定のテンプレートでは期限切れにならない。
  ただしパスワード変更やアプリの権限取り消しで無効になるので、
  `whoami` が通らなくなったら手順5からやり直す
