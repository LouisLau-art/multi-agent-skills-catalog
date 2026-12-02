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

必须看到 `MoodleSession`。**只剩 `aws-waf-token` 一条就是失败了**：说明 Chrome 启动时
用自己新生成的密钥重写 `Default/Cookies`，把读不出来的行删掉了——拷过来的登录态已经没了。
此时不要重试同样的步骤，让用户从**正在运行**的浏览器里导出 cookie（DevTools → Application
→ Cookies，或 cookie 导出扩展），或者请用户先在那个 Chrome 里点掉人机验证。

### 4. 跑爬虫

```bash
export MOODLE_AUTH=~/Downloads/UOW_Moodle/auth.json      # 默认值同此
export MOODLE_OUT=~/Downloads/UOW_Moodle_Crawl           # 输出目录
python3 scripts/crawl_moodle.py

# 只跑一门课：MOODLE_ONLY=csit985 python3 scripts/crawl_moodle.py
```

产出 `<课程>/files/`、`<课程>/notes/`、`<课程>/INDEX.md`、根目录 `README.md`。

**完成标准**：每门课的 `INDEX.md` 里没有 `ERROR` 行，`files/` 里的 PDF 能 `pdfinfo` 打开。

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