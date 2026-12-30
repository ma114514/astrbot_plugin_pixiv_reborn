# Pixiv Reborn 精简版

为 [AstrBot](https://astrbot.app/) 提供插画搜索、排行榜、推荐、作品详情、动图转换和画师订阅。

本仓库的 `main` 从 [v1.8.0 开发预览版](https://github.com/ma114514/astrbot_plugin_pixiv_reborn/releases/tag/v1.8.0) 起维护精简版。更新会移除完整版中的小说、Fanbox、随机检索及定时随机推送、LLM 工具。需要保留原功能的实例请先停留在原版本。

## 安装

需使用 AstrBot 4.x 和有效的 Pixiv 账号。在 AstrBot WebUI 上传发布页中的 `astrbot_plugin_pixiv_reborn_v1.8.0_slim.zip`，也可用仓库地址 `https://github.com/ma114514/astrbot_plugin_pixiv_reborn` 安装。打开插件配置，填写自己的 Pixiv Refresh Token，保存后用 `/pixiv_help` 查看命令。请勿在聊天中发送令牌。

## 命令

### 搜索功能
- `/pixiv <标签>` - 标签搜索插画
- `/pixiv_deepsearch <标签>` - 深度搜索更多相关作品
- `/pixiv_and <标签>` - 与搜索(同时包含所有标签)
- `/pixiv_user_search <用户名>` - 搜索用户

### 热度搜索
- `/pixiv_hot <标签> [时间范围] [页数]` - 按收藏数排序搜索（时间范围: day/week/month/all）

### 配置管理
- `/pixiv_config show` - 显示当前配置
- `/pixiv_config <参数名>` - 查看指定参数值
- `/pixiv_config <参数名> <值>` - 由 AstrBot 管理员修改全局设置，含空格的值用下划线连接
- `/pixiv_config help` - 显示配置帮助

### 排除插画
- `-<tag>` - 排除包含 `<tag>` 的插画（支持多个负面标签）
- 示例：`/pixiv 风景,-夜景`
- 在 WebUI 的「插画排除关键词」中，每项填写一个词。原始标签或标签译名包含任一关键词时跳过作品，包括按画师订阅推送的作品。匹配忽略大小写。

### 内容获取
- `/pixiv_recommended` - 获取推荐作品
- `/pixiv_ranking [模式] [日期]` - 排行榜作品
- `/pixiv_trending_tags` - 获取趋势标签
- `/pixiv_illust_new [类型] [最大作品ID]` - 获取大家的新插画作品

### 详情查询
- `/pixiv_specific <作品ID>` - 指定作品详情（支持动图）
- `/pixiv_user_detail <用户ID>` - 用户详细信息
- `/pixiv_user_illusts <用户ID>` - 查看画师作品
- `/pixiv_related <作品ID>` - 相关作品推荐
- `/pixiv_showcase_article <特辑ID>` - 特辑详情

### 评论功能
- `/pixiv_illust_comments <作品ID> [偏移量]` - 获取作品评论

### 特殊功能
- `/pixiv_ai_show_settings <设置>` - 由 AstrBot 管理员同步修改 Pixiv 账号及本地 AI 作品过滤设置

### 订阅功能
- `/pixiv_subscribe_add <画师ID>` - 订阅画师
- `/pixiv_subscribe_remove <画师ID>` - 取消订阅画师
- `/pixiv_subscribe_list` - 查看当前订阅列表

每个平台、群聊和私聊独立记录进度。订阅时先确认画师。无法确认身份时不会新增订阅。

| 列表状态 | 后续处理 |
| --- | --- |
| 待建立起点 | 暂时无法读取作品列表。首次成功时只记录当时的最新作品，期间发布的作品也不会回推。 |
| 暂无作品 | 已确认列表为空，从第一件作品开始推送。 |
| 已处理至某作品 ID | 按页查到原进度或末页，去重后按作品 ID 从小到大处理。 |

翻页中断时，尚未查到原进度的会话会等待下一轮。命中过滤规则的作品直接记为已处理。其他作品须收到全部所需图片的成功回执才会推进进度。单个会话投递失败时从该作品重试，不影响其他会话。多图部分送达或回执丢失时，重试可能重复发送。

升级前可备份 `data/plugin_data/pixiv_search/subscriptions.db`。已被旧版本跳过的历史作品不会自动补发。可用 `/pixiv_user_illusts <画师ID>` 查看画师作品。

## 账号和网络设置

获取 `refresh_token` 可参考以下链接。

- [pixivpy3 官方文档](https://pypi.org/project/pixivpy3/)
- [Pixiv OAuth 教程](https://gist.github.com/ZipFile/c9ebedb224406f4f11845ab700124362)

### 部署反代服务（中国大陆用户）

若无法使用代理且直连 Pixiv API 失败，可自建 Cloudflare Workers 反向代理：

**仓库地址**: [vmoranv/pixiv-proxy](https://github.com/vmoranv/pixiv-proxy)

**部署步骤**：

1. 登录 [Cloudflare Dashboard](https://dash.cloudflare.com)
2. 进入 **Workers & Pages** → **Create Application** → **Create Worker**
3. 将 [pixiv-proxy.js](https://raw.githubusercontent.com/vmoranv/pixiv-proxy/main/pixiv-proxy.js) 的代码粘贴到编辑器中
4. 点击 **Deploy** 部署
5. 部署完成后复制 Worker 域名（如 `xxx.workers.dev`）
6. 在插件配置中设置：
   - `api_proxy_host` = `xxx.workers.dev`（用于 API 访问）
   - 或 `image_proxy_host` = `xxx.workers.dev`（用于图片下载）

> **提示**: 建议绑定自定义域名以避免 `workers.dev` 域名被墙

## 使用示例

```bash
# 基础搜索
/pixiv 初音ミク,VOCALOID
/pixiv 茉莉安,-ntr

# 高级搜索
/pixiv_deepsearch 原神,风景
/pixiv_and 初音ミク,可爱

# 获取推荐和排行榜
/pixiv_recommended
/pixiv_ranking daily

# 获取最新作品
/pixiv_illust_new

# 评论功能
/pixiv_illust_comments 12345678

# 特殊功能
/pixiv_ai_show_settings true

# 用户相关
/pixiv_user_search 某个画师名
/pixiv_user_detail 123456

# 特辑功能
/pixiv_showcase_article 123456

# 获取帮助
/pixiv_help

# 订阅功能
/pixiv_subscribe_add 123456
/pixiv_subscribe_remove 123456
/pixiv_subscribe_list

# 热度搜索
/pixiv_hot 可莉 week 5

# 配置管理
/pixiv_config show
/pixiv_config r18_mode 仅_R18
/pixiv_config min_bookmarks 500
/pixiv_config min_views 5000
```

## 配置选项

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `refresh_token` | Pixiv API 认证令牌 | 必填 |
| `return_count` | 每次搜索返回的图片数量 (1-10) | 1 |
| `r18_mode` | R18内容处理模式 | 过滤 R18 |
| `filter_r18g_only` | 是否额外过滤 R18G | false |
| `ai_filter_mode` | AI作品显示设置 | 显示 AI 作品 |
| `ai_detection_mode` | AI判定策略：`field_or_tag`/`field_only`/`tag_only` | field_or_tag |
| `excluded_keywords` | 原始标签或标签译名包含任一关键词时跳过插画（忽略大小写） | 空列表 |
| `min_bookmarks` | 过滤书签数小于该值的插画，0 表示关闭 | 0 |
| `min_views` | 过滤阅读量小于该值的插画，0 表示关闭 | 0 |
| `min_likes` | 过滤点赞数小于该值的插画，0 表示关闭；若 API 未返回点赞字段则自动忽略 | 0 |
| `deep_search_depth` | 深度搜索时搜索页数深度 (-1无限制, 0-50) | 3 |
| `show_details` | 是否在发送图片时附带详细信息 | true |
| `forward_threshold` | 是否启用消息转发功能 | false |
| `show_filter_result` | 是否显示过滤内容提示 | true |
| `pixiv_urlsearch_enabled` | 自动识别插画链接 | true |
| `single_response_mode` | 是否仅在搜索完成后发送一条合并消息 | true |
| `image_send_method` | 图片发送方式：`url`/`file`/`byte` | url |
| `image_quality` | 默认发送的图片质量 (original/large/medium) | medium |
| `pil_compress_quality` | 本地 PIL 压缩百分比(1-100，仅file/byte生效，100为不压缩) | 100 |
| `pil_compress_target_kb` | 本地 PIL 目标大小KB(>0优先按大小压缩，仅file/byte生效) | 0 |
| `refresh_token_interval_minutes` | 自动刷新 Refresh Token 的间隔时间（分钟） | 180 |
| `subscription_enabled` | 关闭后暂停检查及订阅命令，保留进度 | true |
| `subscription_force_forward` | 单张图片优先合并转发，多张始终优先合并。合并内容不完整或平台明确拒绝时可能直接发图 | true |
| `subscription_max_pages` | 每件作品最多发送的图片数，0 表示全部，不限制作品列表翻页 | 0 |
| `subscription_check_interval_minutes` | 订阅更新检查间隔（分钟） | 30 |
| `proxy` | 网络代理地址，如 `http://127.0.0.1:7890` | 留空 |
| `api_proxy_host` | API 反代域名 | 留空 |
| `image_proxy_host` | 图片反代服务器地址 | i.pixiv.re |
| `use_image_proxy` | 是否启用图片反代服务器（`url` 发送模式建议开启） | true |

## 故障排除

**SSL 错误**: 如遇到 `SSLError`，请更新 DNS 解析设置。参考: [SSLError 解决方案](https://github.com/upbit/pixivpy/issues/244)

**模块未找到**: 重启 AstrBot 以确保依赖正确安装

**API 认证失败**: 检查 `refresh_token` 是否有效和正确配置

**无代理直连失败**: 若在中国大陆无法使用代理且 ByPassSniApi 模式失效，可自建 Cloudflare Workers 反向代理。详见 [vmoranv/pixiv-proxy](https://github.com/vmoranv/pixiv-proxy) 仓库，部署后在插件配置中设置 `api_proxy_host` 为你的 Worker 域名。

## 开发验证

使用 Python 3.12 和已安装依赖的 AstrBot 4.30.4 源码环境，设置 `ASTRBOT_SRC` 指向宿主源码根目录。仓库目录名应为 `astrbot_plugin_pixiv_reborn`。在该目录运行以下命令。使用 Ruff 0.11.9 和 pre-commit。

```bash
export PYTHONPATH="$ASTRBOT_SRC"
export ASTRBOT_ROOT="$(mktemp -d)"
mkdir -p "$ASTRBOT_ROOT/data/config" "$ASTRBOT_ROOT/data/plugins"
python -m pip install -r requirements.txt
python -m pip check
pre-commit validate-config
pre-commit run --all-files
ruff check .
ruff format --check .
python -m unittest discover -s tests -v
python -m compileall -q .
git diff --check
python scripts/package.py
archive=astrbot_plugin_pixiv_reborn_v1.8.0_slim.zip
python -m zipfile -t "../$archive"
(cd .. && sha256sum -c "$archive.sha256")
python tests/integration_astrbot.py "../$archive"
```

集成测试用 AstrBot 插件管理器安装 ZIP，模拟 OneBot 消息并检查重载和停用。Pixiv 接口和图片下载使用测试数据，无需提供账号或令牌。

## 项目信息

基于 [vmoranv-reborn/astrbot_plugin_pixiv_reborn](https://github.com/vmoranv-reborn/astrbot_plugin_pixiv_reborn) 开发，沿用 [AGPL-3.0 许可证](LICENSE)。
