# 知网 + bsk 浏览器操作要点（实测于 2026-10 / 2026-11 两批）

## 起会话

```bash
bsk --version
BSK_AUTO_START=0 bsk daemon start --foreground   # 必须 run_in_background=true
BSK_AUTO_START=0 bsk status --json               # 另起一次调用验证
BSK_AUTO_START=0 bsk browsers                    # 拿 instance_id
BSK_AUTO_START=0 bsk session start --json --browser <instance_id>
```

收尾**必须** `bsk session stop --all`（批量跑容易攒下多个 session）。

### 会话寿命与容错（批量跑必读）

- **session 空闲 5 分钟被回收**。之后所有命令报 `session_idle_timeout` /
  `no active session` / `control context no longer belongs` 等。封装一个
  helper：检测到这些串（还包括 `page frame is not responding`、
  `Page frames cannot be observed`、`frame_unobservable`）就自动
  `session start` 重开并替换 `--session` 参数，重试一次。不要手动逐条重跑。
- **新 session 首屏是 about:blank**，带着 observation context 的
  `navigate` 会报 `Page frames cannot be observed: 0 (about:)`。处置：
  navigate 失败时回退**裸调用**（不带 `--context`）一次，页面就进来了。
- **target control 模式下 navigate 必须** `cooperate sync` 拿 context
  再带上；不带 context 的 navigate 会整批失败。
- `evaluate` 返回 `{}` 或 null 多半是页面没加载完：sleep 2–3 秒重试一次
  再判失败。

## 入口与登录

- 国内站入口：`https://kns.cnki.net/kns8s/defaultresult/index`（直接进，不要走 www.cnki.net，可能被劫到 oversea）。
- 页面标题含 `检索-中国知网`、header 出现机构名（如"暨南大学"）即为机构 IP 已识别。
- 检索项默认 `主题`；切到 `学术期刊` 会把检索重跑一遍，比在结果里筛更省事。

## 检索与抓表

输入框填词后 `bsk press Enter --ref <ref>`。结果表结构与提取 JS：

```js
// 每页行
(()=>{const rows=[...document.querySelectorAll("table.result-table-list tbody tr")];
return rows.map((tr,i)=>{const a=tr.querySelector("td.name a");
const tds=[...tr.querySelectorAll("td")].map(td=>td.innerText.trim().replace(/\s+/g," "));
return {i:i+1,title:a?a.innerText.trim():"",href:a?a.getAttribute("href"):"",cells:tds};});})()
```

`cells` 实为 **9 列**：0 站内序号、1 标题、2 作者（`;` 分隔）、3 出处、4 日期、
**5 数据库类型**（学术期刊/学位论文/图书…）、6 被引、7 下载、8 操作。
第 5 列决定条目类型分流（journalArticle / thesis / book）和预期行为
（图书子库无全文），**抓表时就把它存下来**，别等入库才补。

翻页：`div.pages a[data-curpage="2"]`，点完 `sleep 3` 再抓。
**该 selector 渲染两份**（`matched 2 elements`）——别用 `bsk click --ref`，
用 `document.querySelector('div.pages a[data-curpage="2"]').click()`。
**分页会有整段重复**（第 3 页可能重复第 2 页的内容）。

### 去重键：不要用 href

详情页链接里的 `v=` token **每次检索都变**——同一条文献两次检索 href 不同，
换词重跑时"按 href 去重"会全程零命中、总数虚高（实测 202 行"零重复"）。
去重键用 **标题 + 作者 + 出处 + 日期** 拼接归一化（去空白/标点后比对）。
另外旧 token 会被风控标记成验证码拦截，见下文"验证码"。

## 详情页题录

```js
(()=>{const g=s=>{const e=document.querySelector(s);return e?e.innerText.trim().replace(/\s+/g," "):""};
return {title:document.title.replace(/\s*-\s*中国知网\s*$/,""),authors:g(".author"),
tip:g(".top-tip"),abstract:g("#ChDivSummary"),keywords:g(".keywords")};})()
```

- `.top-tip` 示例：`汕头大学学报 . 1991 (01) : 58-64`，正则：
  `^(?P<src>.+?)\s*\.\s*(?P<year>\d{4})\s*(?:,\s*(?P<vol>\d+))?\s*(?:\((?P<iss>[^)]*)\))?\s*(?::\s*(?P<pg>[0-9\-–—+]+))?`
- 末尾 `查看该刊数据库收录来源` 要去掉。
- `h1` 可能命中隐藏的"自动登录"，标题取 `document.title` 更稳。

## 下载（最容易翻车的一段）

1. 结果列表的"下载"**不保证 PDF**（可能给 .caj）。必须在详情页用 **PDF 下载**。
2. 控件：`#pdfDown`（同页还有 `#cajDown`，两者 href 同为 `bar.cnki.net/bar/download/order?id=...`）。
3. **控件归一化**（下载前先跑一次，两个实测坑）：
   `#pdfDown` 会**渲染两份**，`bsk download` 报 `selector matched 2 elements`；
   **学位论文**的"PDF 下载"按钮 id 其实是 `cajDown`。归一化 JS 删重复、
   给按钮赋唯一 id：

```js
(()=>{const ds=[...document.querySelectorAll("#pdfDown")];
ds.slice(1).forEach(e=>e.remove());
const a=[...document.querySelectorAll("a")].find(x=>x.innerText.trim()==="PDF下载");
if(a)a.id="wb_pdf_only";return ds.length+"->"+(a?"wb_pdf_only":"#pdfDown");})()
```

之后 `bsk download "#pdfDown"`（期刊）或 `"#wb_pdf_only"`（学位论文）。
4. 正确姿势：`bsk download "#pdfDown" --out "<绝对路径>.pdf" --session <id> --overwrite`。
   重跑会报 `output already exists`，加 `--overwrite`；下载前先查文件已存在
   且 `%PDF-` 头正常可直接标 OK，省一次点击。
5. **不要**把 `bar.cnki.net` 的地址直接 `bsk navigate` —— 报 `来源应用不正确(01)`，它校验 Referer，必须从详情页点击触发。
6. 页面内 `fetch()` 也拿不到：跨域被 CORS 拦。

### 验证码（点选文字）

症状：详情页被重定向到 `verify/home`，页面文本出现 `安全验证` / `请依次单击`。
触发原因多为**旧 `v=` token 反复使用**被风控标记。处置顺序：

1. **不要对着旧链接反复点**——越点越锁。
2. `bsk request-help --completion-criteria "用户完成点选文字验证码"` 请用户过一次。
3. 过完之后，该条文献用**即时检索刷新链接**（按标题重搜一次拿新 token 的
   href），再用新链接进详情页下载。批量跑时后续条目也尽量即时检索即时下载。

### 图书子库无全文

`cells[5]` 是"图书"的条目，详情页**没有 PDF 下载控件**（整书要另购），
直接 skip 并在清单里标"图书子库无全文"，不要在它身上浪费下载尝试。

### IDM 抢下载

症状：`bsk download` 返回 `error: ... USER_CANCELED`，Downloads 目录零文件，Edge 扩展目录里能找到
`ngpampappnmepgilojfohadhhmbhlaek`（IDM Integration Module）。
处置：请用户到 `edge://extensions` 关掉 IDM 开关，或退出 IDM。**关掉后同样的命令立刻成功**（749KB PDF 一次过）。

### 校验

```python
open(f,'rb').read(5) == b'%PDF-'
```
扩展名不算验证；`application/pdf` 的 CAJ 或错误页存成 .pdf 都算失败。

### 命名

`序号_篇名_第一作者.pdf`，剔除 `\ / : * ? " < > |`。序号沿用站内序号，方便和清单对账。
下载队列用 TSV + bash while read 时，**文件末尾必须有换行**，否则最后一行被静默跳过（本次漏了 1 篇）。
