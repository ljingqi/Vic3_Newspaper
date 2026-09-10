# assets/ — 阅读页本地静态资源

阅读页（`output/<国名>/index.html`）按相对路径 `<script src="assets/…">` 加载本目录，
页面因此保持离线可用（`file://` 直接打开也能加载同目录脚本）。
`htmlview.py rebuild` 会把本目录整体复制到每个会话文件夹的 `assets/` 下。

| 文件 | 版本 | 许可 | 来源 | 用途 |
| --- | --- | --- | --- | --- |
| `lightweight-charts.standalone.production.js` | 4.2.3 | Apache-2.0 | https://unpkg.com/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js | 股市板块月K图（蜡烛 + 6/12 月均线 + 月内波幅副图 + 十字光标读数） |

## 升级方式

```powershell
Invoke-WebRequest -Uri 'https://unpkg.com/lightweight-charts@<版本>/dist/lightweight-charts.standalone.production.js' `
  -OutFile 'assets\lightweight-charts.standalone.production.js'
```

升级后跑 `python htmlview.py rebuild <会话名>` 重新生成阅读页，并用
`node --check` 校验库文件、浏览器打开 1849 期目验月K与十字光标。

## 回退行为

库缺失或旧会话（快照无 `monthly` 月K字段）时，`htmlview.py` 内嵌的手写年K SVG
（`candleChartSvg` + `attachCandleTip`）自动接管，页面不报错、仍画出年K单蜡烛。
