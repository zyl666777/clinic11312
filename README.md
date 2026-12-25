# 台灣健保診所地圖

查詢全台健保特約診所的位置、電話、科別與看診時段。

## 功能

- 用名稱、地址、科別或電話搜尋，並可依縣市、行政區、類別、診療科別、看診時段篩選
- 用手機或電腦的定位找出最近的診所
- 收藏診所（存在網址裡，加入書籤即可保留）
- 各縣市與行政區的家數統計
- 管理者上傳健保署的新檔案更新資料

## 在電腦上執行

```bash
pip install -r requirements.txt
streamlit run app.py
```

## 設定資料更新的管理密碼

沒有設定密碼時，網站不會顯示「資料更新」頁。

- **Streamlit Cloud**：App settings → Secrets，加入 `ADMIN_PASSWORD = "您的密碼"`
- **自己的電腦**：建立 `.streamlit/secrets.toml`，內容相同（這個檔案不會上傳到 GitHub）

## 更新診所資料

1. 從健保署開放資料下載健保特約醫事機構診所的 CSV。
2. 在網站的「資料更新」頁上傳。地址沒變的診所會沿用原本的座標。
3. 網站放在 Streamlit Cloud 時，重新啟動會回到 GitHub 上的版本。要永久更新，請按「下載整理好的檔案」，再取代專案裡的 `健保特約醫事機構診所.csv`。
4. 新診所沒有座標，可在電腦上執行 `python map.py` 補上（使用 OpenStreetMap，不需要金鑰）。

## 檔案說明

| 檔案 | 用途 |
|---|---|
| `app.py` | 網站入口 |
| `clinic_app.py` | 畫面 |
| `clinic_data.py` | 資料整理與搜尋 |
| `map.py` | 補座標工具 |
| `upload.py` | 單獨開啟資料更新頁 |
| `try.py`、`test.py` | 舊入口，內容與 `app.py` 相同 |
| `tests/` | 自動測試：`pip install pytest` 後執行 `python -m pytest tests` |
