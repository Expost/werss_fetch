# werss 静态源站（Cloudflare Worker + KV）

一个 Worker 同时负责只读站点和 APK 上传，不需要 R2、Pages、Access。

## 当前部署（2026-12-02）

Cloudflare `workers.dev` 在手机网络下 TLS 被重置，现改为自有服务器：

- 站点：`https://stock.213312.xyz/`
- Caddy：`stock.213312.xyz { reverse_proxy 127.0.0.1:3388; encode zstd gzip }`
- 服务：`werss-feed.service`（systemd，用户 `lighthouse`）
- 代码：`/home/lighthouse/werss-feed/server.py`（本目录的 `server.py`）
- 数据：`/home/lighthouse/werss-feed/data/<slug>.xml` + `manifest.json`
- 上传：`POST https://stock.213312.xyz/api/feeds/<slug>?name=<名称>`，
  请求头 `Authorization: Bearer <WERSS_TOKEN>`
- 手机 `config.json`：`publish_url` 指向
  `https://stock.213312.xyz/api/feeds`

旧 Cloudflare Worker 方案保留在本目录作参考，不再是当前发布路径。

## OCR 服务（Docker Compose）

OCR 服务作为项目的一部分，使用 RapidOCR 1.4.4，提供 HTTP 识别接口。

```bash
cd site
cp .env.example .env
# 编辑 .env，设置 WERSS_OCR_TOKEN
docker compose -f docker-compose.ocr.yml up -d --build
```

服务默认只发布到 `127.0.0.1:3390`，请用 Caddy 反代到 HTTPS：

```caddy
www.example.com {
    handle /ocr* {
        request_body { max_size 12MB }
        reverse_proxy 127.0.0.1:3390
    }
}
```

接口：

```bash
curl -X POST \
  -H "Authorization: Bearer $WERSS_OCR_TOKEN" \
  -H "Content-Type: image/png" \
  --data-binary @screen.png \
  https://www.example.com/ocr
```

返回：

```json
{"ok": true, "items": [{"text": "...", "score": 0.99, "left": 1, "top": 2, "right": 3, "bottom": 4}], "elapsed_ms": 1200}
```

健康检查：`GET /health`。

手机 App「设置 → 远程 OCR」填：

- 服务地址：`https://www.example.com/ocr`
- Token：与 `WERSS_OCR_TOKEN` 相同

请求失败会自动回退手机本地 LiteOCR。

> 旧的 systemd/uv 部署（`/home/ghost/ocr-service`、`werss-ocr.service`）仍保留在 ngz 上作兼容。

## 部署

```bash
npm install -g wrangler
wrangler login
wrangler kv namespace create FEEDS
# 把输出里的 id 填到 wrangler.toml 的 kv_namespaces.id
cp site/wrangler.toml.example site/wrangler.toml
cd site
wrangler deploy
wrangler secret put UPLOAD_TOKEN   # 输入一个 32+ 位随机串
```

部署后：

- `https://<worker>.workers.dev/`：源列表
- `https://<worker>.workers.dev/feed/guoke.xml`：RSS
- `POST https://<worker>.workers.dev/api/feeds/guoke?name=果壳`：上传

测试上传：

```bash
curl -X POST \
  -H "Authorization: Bearer $UPLOAD_TOKEN" \
  --data-binary @feed/guoke/rss.xml \
  "https://<worker>.workers.dev/api/feeds/guoke?name=果壳"
```

## APK 配置

在手机 `config.json` 加：

```json
{
  "publish_enabled": true,
  "publish_url": "https://<worker>.workers.dev/api/feeds",
  "publish_token": "和 UPLOAD_TOKEN 相同的随机串"
}
```

`publish_token` 不要写进 APK assets；首次配置时填。Worker 只接受带
`Authorization: Bearer <token>` 的 POST；接口被扫到也改不了内容。

## 安全

- 公开只读；写接口必须带 token，token 用 Cloudflare secret 存。
- slug 白名单、5MB 上限、拒绝 DOCTYPE/ENTITY、校验 RSS。
- 如果 token 泄露：`wrangler secret put UPLOAD_TOKEN` 换一个，手机端同步更新。
- 需要更强时可把 `/api/*` 放到 Cloudflare Access 的 Service Auth 后面，APK 再加对应 headers。
- 建议在 Cloudflare WAF 给 `/api/*` 加限流（例如 10 次/分钟/IP）。

## 说明

这个方案用 KV 存 RSS（单值上限 25MB，足够现在 100KB 级 feed）。如果以后要历史版本/大文件，再换 R2。
