---
name: uow-moodle
description: 抓取 moodle.uowplatform.edu.au 上已登录账号的课程材料（讲义 PDF、作业说明、文件夹附件、论坛帖），存成本地文件树 + Markdown 索引。当用户说「爬 Moodle」「把课上的讲义下载下来」「整理期末复习资料」「Moodle 上有什么」「下载课程文件」，或给出 moodle.uowplatform.edu.au 链接时使用。
allowed-tools:
  - Bash(agent-browser *)
  - Bash(python3 *)
  - Bash(rsync *)
  - Read
---

# UOW Moodle 抓取

Moodle 要登录，且页面是 JS 渲染的。可行路径只有一条：**复用用户已登录的 Chrome 配置副本**，
导出 cookie，然后用 requests 直连。爬虫脚本是本目录下的 `scripts/crawl_moodle.py`，
课程列表自动从 `/my/courses.php` 发现，不需要手写课程 id。

## 步骤

### 1. 拷贝 profile（不要碰原目录）

```bash
SRC="${CHROME_PROFILE:-$HOME/.config/google-chrome}"   # 也可以指向 chrome-canary
DONOR="$HOME/.moodle-profile"
rm -rf "$DONOR"; mkdir -p "$DONOR"
rsync -a --exclude Cache --exclude 'Code Cache' --exclude GPUCache --exclude 'Service Worker' \
  --exclude IndexedDB --exclude 'File System' --exclude Crashpad "$SRC/" "$DONOR/"
rm -f "$DONOR/SingletonLock" "$DONOR/SingletonSocket" "$DONOR/SingletonCookie"
```

**必须用原 profile 同一个 Chrome 二进制**启动（用户日常那个 Chrome 的版本）。
用 agent-browser 自带的 Chrome 会因版本更低（158 vs 160）**把 cookie 库当成旧格式清空**，
表现为只剩 1 条 cookie、Moodle 弹人机验证。

### 2. 起调试实例

```bash
nohup "$(command -v google-chrome-canary || command -v google-chrome)" \
  --user-data-dir="$HOME/.moodle-profile" --remote-debugging-port=9333 \
  --no-first-run --no-default-browser-check about:blank >/tmp/moodle_chrome.log 2>&1 &
sleep 8; curl -s http://127.0.0.1:9333/json/version   # 确认端口活着
```

以**用户自己**的账号跑（不要 root），否则读不到钥匙串里的 cookie 主密钥。

### 3. 导出登录态

```bash
agent-browser --session moodle --cdp 9333 open "https://moodle.uowplatform.edu.au/my/courses.php"
agent-browser --session moodle state save ~/Downloads/UOW_Moodle/auth.json
```

`state save` 会导出全机所有 cookie（几百条），后续脚本只挑 `uowplatform` / `uow.edu.au`
域的，但 `auth.json` 本身是明文凭证，用完删掉。

**导完立刻验一眼，别急着爬：**

```bash
python3 -c "import json;d=json.load(open('$HOME/Downloads/UOW_Moodle/auth.json'));c=[x for x in d.get('cookies',d) if 'uowplatform' in x['domain']];print([x['name'] for x in c])"
```

**只剩 `aws-waf-token` 一条就是失败了**。先查这三件事，按顺序：

1. **rsync 的目标和 `--user-data-dir` 是不是同一个绝对路径。** 用 root 跑
   `D="$HOME/.moodle-profile"` 会把 profile 拷到 `/root/.moodle-profile`，而 Chrome 用
   `/home/louis/.moodle-profile`（空目录）启动 → 全新 profile，只有访问页面时拿到的
   `aws-waf-token`。别用 `$HOME`，写死绝对路径，跑完再 `du -sh` 确认大小（应该几百 MB）。
2. **Chrome 二进制版本和源 profile 一致**（用用户日常那个 `google-chrome`/`google-chrome-canary`）。
3. 拷贝前 `sqlite3 Default/Cookies "select name from cookies where host_key like '%uow%'"`
   看源里有没有 `MoodleSession`。源里没有 → 用户那边本来就登出了，刷新 profile 也没用。

## 登录态会过期，过期后要过 SSO

Moodle 的 `MoodleSession` 只活几天。过期后 `/my/` 会 302 到 `login/index.php`。
页面上的 **SSO Login** 指向 `login.microsoftonline.com`（SAML）。

- **`login.microsoftonline.com` 在国内直连不通**，Chrome 会报 "This site can't be reached"。
  启动 Chrome 时带 `--proxy-server=http://127.0.0.1:7897`（或用户实际的代理端口，
  `ss -ltnp | grep 7897` 查），否则点 SSO 就卡在那儿。
- profile 里的微软持久登录态（`ESTSAUTHPERSISTENT`）能跳过密码，但**通常仍要过 MFA**
  （短信/电话验证码）。MFA 只有用户能完成——把窗口留在屏幕上，明确告诉用户
  「请在打开的窗口里完成验证」，不要自己重试。
- 用户验证成功后立刻 `state save`，此时的 cookie 才是新鲜的。

### 4. 跑爬虫

```bash
export MOODLE_AUTH=~/Downloads/UOW_Moodle/auth.json      # 默认值同此
export MOODLE_OUT=~/Downloads/UOW_Moodle_Crawl           # 输出目录
python3 scripts/crawl_moodle.py

# 只跑一门课：MOODLE_ONLY=csit985 python3 scripts/crawl_moodle.py
```

产出 `<课程>/files/`、`<课程>/notes/`、`<课程>/INDEX.md`、根目录 `README.md`。

**完成标准**：每门课的 `INDEX.md` 里没有 `ERROR` 行，`files/` 里的 PDF 能 `pdfinfo` 打开。

## 三个脚本

| 脚本 | 用途 |
|---|---|
| `scripts/crawl_moodle.py` | 整课抓取，自动发现课程 |
| `scripts/list_activities.py <course_id>` | 列出某门课的 assign / quiz / folder 活动及 id |
| `scripts/fetch_by_id.py` | 按 id 补抓单个活动（写死 jobs 列表，改一行即可）|

补抓单个活动时 `fetch_by_id.py` 的 `jobs` 这样写：

```python
jobs = [("CSCI946_Big_Data_Analytics", "folder", 4611478)]
```

## Moodle 页面结构（改脚本时用）

- 章节：`li.section`，标题在 `.sectionname` 或 `h3`
- 活动：`li.activity` 里的 `a[href*="/mod/"]`，URL 形如 `/mod/<type>/view.php?id=<n>`
- `resource` 类型要**跟进 302**：`Location` 头指向 `pluginfile.php` 才是真文件
- `folder` 类型：页面里所有 `a[href*="pluginfile.php"]` 就是子文件
- 下载时看 `Content-Disposition` 的 `filename*`，URL 里的文件名常被截断

## 坑

- **别对用户日常 profile 用 `--profile`**，也不要用 root 跑：会把 `Local State`、
  `Default/Cookies` 改成 root:root 0600，用户的 Chrome 下次启动读不到，整个 profile 变新的。
- `agent-browser` 的会话锁在 `$XDG_RUNTIME_DIR/agent-browser/`，root 跑过之后属主变 root，
  普通用户再跑报 `Permission denied`，`chown -R $USER` 修。
- `--profile` 会写回 profile 目录，所以指向的必须是**拷贝**，不能是用户真实 profile。
- 新 profile 会撞 AWS WAF 人机验证（点图）。出现即说明 cookie 没读进来，回头查第 1 步的版本问题。
- 频率：每个活动之间 `sleep 0.3`，不要并发，Moodle 会 429。