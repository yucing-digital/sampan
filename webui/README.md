# webui（模擬畫面）

sampan 單機網頁介面的**模擬畫面**：純靜態 HTML／CSS／JS，資料全部是假的，按鈕只會跳確認框和提示，不會動到任何東西。

```
cd webui
python3 -m http.server 8765 --bind 127.0.0.1
# 打開 http://127.0.0.1:8765/
```

- `SCREENS.md`：畫面清單與流程草稿
- `API-GAPS.md`：畫面需要、但 sampan 現在沒有（或不是機器可讀）的資料與動作，以及安全設計
- `mock-data.js`：假資料（alice、bob、box1）
- `app.js`、`style.css`、`index.html`：畫面本身（hash 路由：`#/`、`#/s/<名稱>`、`#/dispatches`、`#/inbox`、`#/channels`、`#/settings`、`#/locked`）

不用建置工具、不連外：字型用系統字，沒有第三方函式庫。淺色／深色跟著系統，右上角可以切換。
