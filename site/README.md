# werss 静态源站（Cloudflare Worker + KV）

一个 Worker 同时负责只读站点和 APK 上传，不需要 R2、Pages、Access。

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
  "publish_mode": "http",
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
