# 远程 OCR 服务

手机 App 可以关闭本地 LiteOCR，把截图 POST 到这台服务做 RapidOCR 识别。
服务只依赖 Docker；默认监听 `127.0.0.1:3390`，不直接暴露公网。

## 目录

```text
ocr/
  ocr_service.py           HTTP 服务（RapidOCR 1.4.4）
  Dockerfile
  docker-compose.yml
  Caddyfile.example        Caddy 反代示例
  .env.example             token 配置示例
```

## 1. 准备

服务器需要：

- Docker
- Docker Compose v2（`docker compose`）
- 一个已解析到服务器的域名（可选；仅内网使用可跳过 Caddy）
- Caddy 或 Nginx（把 HTTP 反代成 HTTPS）

## 2. 配置 token

```bash
cd ocr
cp .env.example .env
openssl rand -hex 32
```

把生成的随机串写入 `.env`：

```dotenv
WERSS_OCR_TOKEN=换成刚生成的随机串
```

## 3. 启动

```bash
docker compose up -d --build
```

检查容器和健康状态：

```bash
docker compose ps
curl http://127.0.0.1:3390/health
```

健康检查应返回：

```json
{"ok": true}
```

查看日志：

```bash
docker compose logs -f --tail=100
```

更新代码后重建：

```bash
docker compose up -d --build
```

## 4. HTTPS 反向代理

服务默认只绑定 `127.0.0.1:3390`。用 Caddy 暴露 `/ocr`：

```caddy
www.example.com {
    handle /ocr* {
        request_body {
            max_size 12MB
        }
        reverse_proxy 127.0.0.1:3390
    }
}
```

如果整站都是 OCR，也可以直接把 `reverse_proxy 127.0.0.1:3390` 放在站点块里。
Nginx 对应配置需要允许较大的 `client_max_body_size`（至少 12MB）。

## 5. 验证

```bash
export WERSS_OCR_TOKEN='与 .env 相同'
curl -X POST \
  -H "Authorization: Bearer $WERSS_OCR_TOKEN" \
  -H "Content-Type: image/png" \
  --data-binary @screen.png \
  https://www.example.com/ocr
```

返回：

```json
{
  "ok": true,
  "items": [
    {"text": "公众号", "score": 0.99, "left": 1, "top": 2, "right": 3, "bottom": 4}
  ],
  "elapsed_ms": 1200
}
```

鉴权失败返回 401；图片超过 12MB 返回 413；图片格式错误返回 400。

## 6. 手机端设置

App → 右上角 `⋯` → `设置` → `远程 OCR`：

- 服务地址：`https://www.example.com/ocr`
- Token：与 `WERSS_OCR_TOKEN` 相同
- 打开 `远程 OCR`
- 保存

抓取时如果远程请求失败，会自动回退手机本地 LiteOCR，不会中断任务。

## 说明

- OCR 模型在容器首次构建时安装，镜像体积较大；之后启动不需要联网。
- 服务内全局加锁串行识别，避免多个请求同时占满 CPU/内存。
- `WERSS_OCR_TOKEN` 为空时服务拒绝启动；不要在没有 token 的情况下把端口暴露到公网。
