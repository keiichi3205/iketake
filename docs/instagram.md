# Instagram へ投稿するまでの手順

この仕組みは **Instagram API with Instagram Login**（ホスト: `graph.instagram.com`）を使う。
Facebook ページを作らなくてよく、自分の持っているアカウントへ投稿するだけなら
App Review も要らない経路である。

所要はだいたい30分。Meta の管理画面は呼び名がよく変わるので、
ボタンの文言が違っていても「Instagram」「API setup with Instagram login」の
あたりを探せばたどり着く。

---

## 0. 前提

- Instagram のアカウントが **プロアカウント**（ビジネスまたはクリエイター）であること
  アプリの 設定 → アカウントの種類とツール → プロアカウントに切り替える
- 投稿する画像を**公開URLで配れること**
  Meta 側が画像を取りに来るため。既定では GitHub の public リポジトリに
  コミットして `raw.githubusercontent.com` から配る（`publish.uploader: github_raw`）

---

## 1. Meta のアプリを作る

1. <https://developers.facebook.com/apps/> を開き、**アプリを作成**
2. ユースケースは **「Instagram API」系**（「Instagram へのアクセスを許可する」などと
   表示される）を選ぶ。ビジネスポートフォリオの紐付けを求められたら作って紐付ける
3. 作成後、**App Dashboard → Instagram → API setup with Instagram login**
   → **3. Set up Instagram business login → Business login settings** を開く
   （公式文書がこのパスで案内している画面）

この画面に、以降で使う値が全部ある。

| 画面の表示 | .env の名前 |
|---|---|
| Instagram app ID | `IG_APP_ID` |
| Instagram app secret | `IG_APP_SECRET` |

## 2. リダイレクトURIを登録する

同じ **Business login settings** の **OAuth redirect URIs** に次を登録して保存する。

```
https://localhost/
```

実際にサーバーを立てる必要はない。許可した直後にブラウザが
`https://localhost/?code=...` へ飛ぶので、そのURLをコピーして使う。

> 末尾のスラッシュまで含めて、ここで登録した文字列と `.env` の
> `IG_REDIRECT_URI` が**完全に一致**していないと `redirect_uri` エラーになる。

## 3. 投稿先のアカウントを追加する

同じ画面の **Add account**（または Instagram business login の
「Generate token」の近く）から、投稿したい Instagram アカウントを追加して連携する。
Standard Access のままでも、ここで追加した自分のアカウントには投稿できる。

## 4. `.env` を書く

```
IG_APP_ID=1234567890
IG_APP_SECRET=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
IG_REDIRECT_URI=https://localhost/
```

`.env` は `.gitignore` に入っている。GitHub には絶対に入れないこと。

使う権限（スコープ）は `instagram_business_basic` と
`instagram_business_content_publish` の二つだけ。コードに書いてある。
自分が持っていてダッシュボードに追加したアカウントへ投稿するだけなら
**Standard Access で足りる**（Advanced Access は他人のアカウントを扱う場合）。

## 5. 認可してトークンを取る

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli auth
```

出てきたURLをブラウザで開き、投稿したいアカウントでログインして許可する。
`https://localhost/?code=...` に飛んで「このサイトにアクセスできません」と
出るが、それで正しい。**アドレスバーのURLをまるごとコピー**して次を実行する。

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli auth --code "https://localhost/?code=AQB..."
```

長期トークン（約60日）と user ID が表示されるので、`.env` に書き足す。

```
IG_USER_ID=17841400000000000
IG_ACCESS_TOKEN=IGAA...
```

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

## トークンの更新（60日ごと）

長期トークンは60日で切れる。発行から24時間経っていれば更新できる。

```bash
PYTHONPATH=src .venv/bin/python -m shiitake.cli refresh-token
gh secret set IG_ACCESS_TOKEN
```

切らしたら手順5からやり直すだけなので、そこまで神経質にならなくてよい。
カレンダーに50日後のリマインダを置いておくと楽。

---

## つまずきやすいところ

| 症状 | 原因 |
|---|---|
| `redirect_uri` が一致しないと言われる | 登録したURIと `.env` の文字列が違う。末尾のスラッシュまで揃える |
| `code` を渡しても失敗する | 認可コードは発行から1時間で失効し、一度しか使えない。取り直す |
| メディア作成で `image_url` を取得できないと言われる | 画像URLが非公開。リポジトリが private だと raw は配信されない |
| `(#10) Application does not have permission` | アカウントがプロアカウントでない。または Add account で連携していない |
| 画像が投稿されるが正方形でない | `image.output_size` は 1080 の正方形。Instagram の比率制限内 |

## この経路で分かっていること

- 画像は**公開到達可能なJPEGのURL**でしか渡せない（Meta がサーバー側で取得する）
- コンテナを作ってから公開するまで二段階。コンテナが `FINISHED` になるのを待つ
- `is_ai_generated` を立てて送っている。AI生成であることをプラットフォームにも伝える
- `alt_text` に代替テキストを入れている（キャプションとは別）
- 24時間の移動枠で **API からの投稿は100件まで**（公式ページ内にカルーセルの項だけ
  50件と書かれた箇所もあり、数字が食い違っている）。1日1件なら関係ない。
  `whoami` で残り枠を確認できる
- 長期トークンは60日。発行から24時間以上経てば更新でき、更新するとまた60日になる。
  **60日間一度も更新しないと失効し、以後は更新できない**（手順5からやり直し）
