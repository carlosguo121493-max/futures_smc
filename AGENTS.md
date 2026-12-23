# AGENTS.md —— 给 AI 协作者 / 新贡献者的项目须知

本项目是「期货 SMC + 缠论分析与复盘系统」：FastAPI 后端 + 原生 JS 单页前端 + Android WebView 壳。
开始改动前请先读本文件，能避免大部分踩坑。

## 1. 目录结构

```
app.py                  FastAPI 入口：所有 /api/* 路由 + 静态资源挂载 + /download/app.apk
backend/
  data.py               行情数据（akshare 新浪期货：主力连续与月合约；本地/内存缓存）
  smc.py / chan.py      SMC 结构（BOS/CHoCH/OB/FVG/流动性）与缠论（笔/中枢/背驰/买卖点）
  macro.py              宏观趋势指标（均线排列、ADX、区间位置、相对动量 momentum_gap）
  burst.py              交易突变识别（量 45% + 振幅 35% + 持仓 20%，≥58 为突变）
                        及多周期共振 analyze_burst_multi（当前形态 state.forms + 历史簇 clusters）
  session.py            时段规律（分时段统计、summarize_trend_sync 支持任意时段子集重算）
  recommend.py          推荐池（含 SPACE_FLOOR=5% 空间过滤）
  entry.py              入场体检（方向、入场区/止损/目标/盈亏比）
  history.py            历史相似走势（形态特征 + 加权欧氏距离匹配）
  gap.py / readiness.py / fundamentals.py / options.py / plan.py / review.py / signals.py
  daycache.py           面板级日缓存（按收盘时段失效）
  ocr.py                成交截图 OCR（rapidocr_onnxruntime，懒加载）
  intraday.py / external.py / fundflow.py / trading_calendar.py
static/
  index.html            单页页面；<script>/<link> 带 ?v=YYYYMMDDx 版本戳（防缓存）
  js/app.js             全部前端逻辑（无构建步骤，原生 JS，直接改即可）
  css/style.css         样式（霓虹终端风，CSS 变量在 :root）
  js/lightweight-charts.min.js、tesseract/* 第三方库（本地化，不走 CDN）
  download.html         安卓 APK 下载页
android/                Android WebView 壳工程（java/、res/、AndroidManifest.xml、build_apk.sh）
data/                   仅两个品种名称映射表入库；signals*.json、trades.json 为个人数据，已 gitignore
README.md               功能清单与逐版本变更记录（每次改动请追加一行）
```

## 2. 运行与自测

```bash
pip3 install -r requirements.txt
python3 app.py                    # 默认 8000 端口，http://127.0.0.1:8000/
```

- 行情来自 akshare 新浪接口，首次请求较慢，可先用 `backend.data.get_bars('MA0','daily',240)` 预热。
- 改完后端的快速冒烟：`python3 -c "from backend import burst; print(burst.analyze_burst_multi('MA0','甲醇')['state']['label'])"`。
- 改完前端建议用 Playwright/浏览器实际点一遍（项目在手机宽度 390×844 下有专门适配）；注意面板默认折叠，测试时需先展开对应卡片。
- 不要用 `pkill -f app.py`（会误杀），用 `ps -eo pid,args | awk '/python3 app.py/ && !/awk/ {print $1}' | xargs -r kill`。

## 3. 编码与协作约定（重要）

1. **版本戳必须升级**：只要改了 `static/js/app.js`、`static/css/style.css` 或 `static/index.html`，就把 `index.html` 里的 `?v=YYYYMMDDx`（x 为 a/b/c…）整体递增，否则线上会命中旧缓存。
2. **每次改动追加 README 变更记录**：在 `README.md` 末尾按现有格式追加 `- **网页更新/修复（日期，v=版本，主题）**：...` 一行，写清改了什么、为什么、影响哪个函数/元素 id。
3. **禁止提交个人数据**：`uploads/`、`data/signals*.json`、`data/trades.json`、`data/*.bak`、`.env`、任何 keystore/apk/zip。已在 `.gitignore` 排除，请勿 `git add -f`。
4. **签名密钥不入库**：`android/*.keystore` 只保存在本地；`android/build_apk.sh` 会优先复用 `android/futures.keystore`（若不存在会新建）。密码可用环境变量 `FUTURES_KS_PASS` 覆盖。
5. **前后端字段契约**：前端直接消费接口 JSON，不打包不转译；改接口返回结构时请同步改 `static/js/app.js` 对应 `render*` 函数，并保留旧字段以防缓存页报错（可新增字段，慎删字段）。
6. **数据缺失就留空**：逐笔开平、库存、地缘、移仓日等未接入的数据源不允许估算或编造，界面上不展示。
7. **中文文案与红涨绿跌**：面向中文用户，涨=红（`#ff9ba7` 系）、跌=绿（`#7ee6c0` 系），不要按欧美习惯反转。
8. **无构建步骤**：前端不要引入 npm/webpack；如需第三方库请本地化放到 `static/js/` 或 `static/tesseract/`。
9. **提交信息**：中文、一行动词开头概括，例如「时段多选改为可点击切换按钮；去掉盯盘建议」。

## 4. 发布（部署到线上环境时）

站点由平台托管，发布命令见 README「源码获取与协作」一节；发布前先停掉本地 8000 端口测试进程。
本仓库源码本身不包含任何平台凭证，任何环境变量/令牌都不要写进代码或提交。
