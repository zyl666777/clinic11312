"""網站畫面：找診所、統計、資料更新。由 app.py 啟動。"""
from __future__ import annotations

import hmac
import html
import os
import re
import time
from urllib.parse import quote

import altair as alt
import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

import clinic_data as cd

PAGE_SIZE = 10
MAP_LIMIT = 800  # 超過這個數量改以行政區圓圈呈現，避免瀏覽器卡住
NEARBY_LIMIT = 200  # 使用定位時，地圖只標最近的幾家
MAX_FAVORITES = 50
GROUP_COLORS = {"西醫": "#257de0", "牙醫": "#f47230", "中醫": "#00b894", "其他": "#666666"}
RADIUS = {"1 公里": 1, "3 公里": 3, "5 公里": 5, "10 公里": 10, "不限": None}
ALL = "全部"

LOCATE_HTML = """
<button id="locate" type="button">📍 用我的位置找最近的診所</button>
<div id="message" role="status"></div>
"""
LOCATE_CSS = """
button { width: 100%; min-height: 2.75rem; padding: .5rem 1rem; font: inherit; font-weight: 600;
  color: #fff; background: var(--st-primary-color); border: 0; cursor: pointer;
  border-radius: var(--st-button-radius, .5rem); }
button:focus-visible { outline: 3px solid var(--st-text-color); outline-offset: 2px; }
button:disabled { opacity: .6; cursor: wait; }
#message:not(:empty) { margin-top: .5rem; font-size: .9rem; color: var(--st-text-color); }
"""
LOCATE_JS = """
export default function ({ parentElement, setTriggerValue }) {
  const button = parentElement.querySelector("#locate");
  const message = parentElement.querySelector("#message");
  button.onclick = () => {
    if (!navigator.geolocation) {
      message.textContent = "這個瀏覽器不支援定位，請改用縣市與行政區篩選。";
      return;
    }
    button.disabled = true;
    message.textContent = "正在取得位置…";
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        button.disabled = false;
        message.textContent = "";
        setTriggerValue("position", { lat: coords.latitude, lon: coords.longitude });
      },
      (error) => {
        button.disabled = false;
        message.textContent = error.code === 1
          ? "您沒有允許定位。請在瀏覽器網址列開啟位置權限，或改用縣市與行政區篩選。"
          : "暫時無法取得位置，請再試一次，或改用縣市與行政區篩選。";
      },
      { timeout: 15000, maximumAge: 60000 }
    );
  };
}
"""


@st.cache_data(show_spinner="正在載入診所資料…", max_entries=1)
def _load(modified: float) -> pd.DataFrame:  # modified 讓檔案更新後快取自動失效
    return cd.prepare(cd.read_table(cd.DATA_FILE))


def load() -> pd.DataFrame:
    try:
        return _load(cd.DATA_FILE.stat().st_mtime)
    except (OSError, KeyError, ValueError) as error:
        st.error("診所資料暫時無法讀取，請稍後再試。")
        print(f"資料讀取失敗：{error!r}")
        st.stop()


def md(text: object) -> str:
    """避免資料中的符號被當成 Markdown 或 HTML。"""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~$:<>&])", r"\\\1", str(text))


# ---------- 收藏：存在網址裡，重新整理或加入書籤都還在 ----------

def favorites() -> list[str]:
    return [c for c in st.query_params.get("fav", "").split(",") if c]


def toggle_favorite(code: str) -> None:
    codes = favorites()
    if code in codes:
        codes.remove(code)
    elif len(codes) >= MAX_FAVORITES:
        st.toast(f"最多收藏 {MAX_FAVORITES} 家")
        return
    else:
        codes.append(code)
    if codes:
        st.query_params["fav"] = ",".join(codes)
    else:
        st.query_params.pop("fav", None)


# ---------- 找診所 ----------

def reset_filters() -> None:
    # 直接指定初始值；只刪除 key 的話，瀏覽器上的元件會保留舊選項
    st.session_state.update(keyword="", city=ALL, district=ALL, groups=[], departments=[],
                            day=ALL, period=ALL, only_fav=False, page=1)
    st.session_state.pop("position", None)


def first_page() -> None:
    st.session_state.page = 1


def change_city() -> None:
    st.session_state.district = ALL
    first_page()


def filters(df: pd.DataFrame) -> pd.DataFrame:
    st.text_input("搜尋名稱、地址、科別或電話", key="keyword", on_change=first_page,
                  placeholder="例如：大安 小兒科診所")
    left, right = st.columns(2)
    city = left.selectbox("縣市", [ALL] + cd.CITIES, key="city", on_change=change_city)
    if city == ALL:
        districts = []
    else:
        found = df.loc[df["縣市"] == city, "行政區"].value_counts().index
        districts = [d for d in found if d != cd.UNKNOWN]
    district = right.selectbox("行政區", [ALL] + districts, key="district", on_change=first_page,
                               disabled=not districts, help="先選縣市，再選行政區")
    groups = st.pills("類別", cd.GROUPS[:3], key="groups", selection_mode="multi", on_change=first_page)
    with st.expander("更多條件：診療科別、看診時段"):
        names = df["診療科別"].str.split(",").explode()
        departments = st.multiselect("診療科別", names[names != ""].value_counts().index.tolist(),
                                     key="departments", on_change=first_page, placeholder="可複選")
        a, b = st.columns(2)
        day = a.selectbox("星期", [ALL] + list(cd.WEEKDAYS), key="day", on_change=first_page,
                          format_func=lambda d: d if d == ALL else f"星期{d}")
        period = b.selectbox("時段", [ALL] + cd.PERIODS, key="period", on_change=first_page)

    def value(choice):
        return "" if choice == ALL else choice

    return cd.search(df, keyword=st.session_state.keyword, city=value(city), district=value(district),
                     groups=groups, departments=departments, day=value(day), period=value(period))


def locate() -> dict | None:
    component = st.components.v2.component(
        "clinic_locate", html=LOCATE_HTML, css=LOCATE_CSS, js=LOCATE_JS)
    found = component(key="locate", on_position_change=lambda: None).position
    if found:
        st.session_state.position = found
        first_page()
    position = st.session_state.get("position")
    if position:
        a, b = st.columns([2, 1], vertical_alignment="bottom")
        a.selectbox("距離範圍", list(RADIUS), key="radius", on_change=first_page)
        if b.button("取消定位", width="stretch"):
            st.session_state.pop("position", None)
            first_page()
            st.rerun()
    return position


def directions_url(row) -> str:
    return "https://www.google.com/maps/search/?api=1&query=" + quote(f"{row['醫事機構名稱']} {row['地址']}")


def draw_map(found: pd.DataFrame, position: dict | None) -> None:
    points = found[found["可定位"]]
    if points.empty:
        st.info("這些診所還沒有可靠的地圖座標，請參考下方地址。")
        return
    total = len(points)
    if position:
        points = points.head(NEARBY_LIMIT)  # 已由近到遠排序
    chart = folium.Map(location=[23.7, 120.96], zoom_start=7, control_scale=True)
    bounds = []
    if len(points) > MAP_LIMIT:
        # 結果跨多個縣市時以縣市彙整，單一縣市時以行政區彙整
        keys = ["縣市"] if points["縣市"].nunique() > 1 else ["縣市", "行政區"]
        areas = points.groupby(keys).agg(lat=("緯度", "median"), lon=("經度", "median"), n=("緯度", "size"))
        largest = areas["n"].max()
        for name, area in areas.iterrows():
            label = html.escape("".join(name) if isinstance(name, tuple) else name)
            folium.CircleMarker(
                [area["lat"], area["lon"]], radius=6 + 22 * (area["n"] / largest) ** 0.5,
                color="#1757ac", weight=1, fill=True, fill_color="#257de0", fill_opacity=0.45,
                tooltip=f"{label}：{int(area['n']):,} 家").add_to(chart)
            bounds.append([area["lat"], area["lon"]])
        st.caption(f"結果超過 {MAP_LIMIT} 家，地圖先以圓圈顯示各區數量。縮小範圍後會顯示每一家診所。")
    else:
        cluster = MarkerCluster(options={"maxClusterRadius": 45}).add_to(chart)
        for row in points.to_dict("records"):
            phone = html.escape(row["電話顯示"])
            if row["撥號"]:
                phone = f'<a href="tel:{row["撥號"]}">{phone}</a>'
            popup = (f"<b>{html.escape(row['醫事機構名稱'])}</b><br>{html.escape(row['診療科別'])}<br>"
                     f"{html.escape(row['地址'])}<br>{phone}<br>"
                     f'<a href="{html.escape(directions_url(row))}" target="_blank" rel="noopener">在 Google 地圖開啟</a>')
            folium.CircleMarker(
                [row["緯度"], row["經度"]], radius=8, color="#ffffff", weight=2, fill=True,
                fill_color=GROUP_COLORS[row["類別"]], fill_opacity=1,
                tooltip=html.escape(row["醫事機構名稱"]),
                popup=folium.Popup(popup, max_width=280)).add_to(cluster)
            bounds.append([row["緯度"], row["經度"]])
        if len(points) < total:
            st.caption(f"地圖顯示離您最近的 {len(points)} 家。")
        st.caption("圓點顏色：🔵 西醫　🟠 牙醫　🟢 中醫" + ("　🔴 您的位置" if position else ""))
    if position:
        here = [position["lat"], position["lon"]]
        folium.CircleMarker(here, radius=11, color="#ffffff", weight=3, fill=True, fill_color="#d6262b",
                            fill_opacity=1, tooltip="您的位置").add_to(chart)
        bounds.append(here)
    if bounds:
        chart.fit_bounds(bounds, padding=(25, 25), max_zoom=16)
    st_folium(chart, key="map", height=460, use_container_width=True, returned_objects=[])


def schedule_table(text: str) -> None:
    slots = cd.parse_schedule(text)
    if not slots:
        st.write("沒有看診時段資料，請直接電話詢問。")
        return
    lines = ["| |" + "|".join(cd.WEEKDAYS) + "|", "|---|" + ":-:|" * 7]
    for period in cd.PERIODS:
        lines.append(f"|{period}|" + "|".join(
            "看診" if slots.get((day, period)) else "－" for day in cd.WEEKDAYS) + "|")
    st.markdown("\n".join(lines))


def card(row: dict, saved: bool) -> None:
    code = row["醫事機構代碼"]
    with st.container(border=True):
        distance = f"　{row['距離']:.1f} 公里" if "距離" in row else ""
        st.markdown(f"#### {md(row['醫事機構名稱'])}")
        st.caption(md(f"{row['類別']}｜{row['診療科別'].replace(',', '、') or '科別未標示'}{distance}"))
        phone = md(row["電話顯示"])
        if row["撥號"]:
            phone = f"[{phone}](tel:{row['撥號']})"
        st.markdown(f"{md(row['地址'])}  \n電話：{phone}")
        if not row["可定位"]:
            st.caption("這家的地圖座標待確認，沒有標在地圖上，請以地址為準。")
        a, b = st.columns(2)
        a.link_button("在 Google 地圖開啟", directions_url(row), width="stretch")
        b.button("★ 取消收藏" if saved else "☆ 收藏", key=f"fav_{code}", width="stretch",
                 on_click=toggle_favorite, args=(code,))
        with st.expander("看診時段與備註"):
            schedule_table(row["固定看診時段"])
            if row["備註"] not in ("", "-"):
                st.text("備註：" + row["備註"])


def result_list(found: pd.DataFrame) -> None:
    pages = max(1, -(-len(found) // PAGE_SIZE))
    st.session_state.page = min(max(1, st.session_state.get("page", 1)), pages)
    start = (st.session_state.page - 1) * PAGE_SIZE
    saved = favorites()
    for row in found.iloc[start:start + PAGE_SIZE].to_dict("records"):
        card(row, row["醫事機構代碼"] in saved)
    if pages > 1:
        a, b, c = st.columns([1, 1, 1], vertical_alignment="center")

        def go(step):
            st.session_state.page += step

        a.button("上一頁", disabled=st.session_state.page == 1, on_click=go, args=(-1,), width="stretch")
        b.markdown(f"<div style='text-align:center'>{st.session_state.page} / {pages:,}</div>",
                   unsafe_allow_html=True)
        c.button("下一頁", disabled=st.session_state.page == pages, on_click=go, args=(1,), width="stretch")


def home() -> None:
    everything = load()
    active = cd.only_active(everything)
    st.title("台灣健保診所地圖")
    st.write(f"查詢全台 {len(active):,} 家健保特約診所的位置、電話、科別與看診時段。")

    controls, results = st.columns([2, 3], gap="large")
    with controls:
        position = locate()
        nearest = st.empty()
        found = filters(active)
        count = len(favorites())
        only_fav = st.toggle(f"只看收藏（{count}）", key="only_fav", on_change=first_page)
        st.button("清除所有條件", on_click=reset_filters)
    if only_fav:
        found = found[found["醫事機構代碼"].isin(favorites())]
    if position:
        found = cd.nearby(found, position["lat"], position["lon"], RADIUS[st.session_state.radius])
        if len(found):
            first = found.iloc[0]
            nearest.success(f"離您最近：{md(first['醫事機構名稱'])}，{md(format(first['距離'], '.1f'))} 公里")

    with results:
        st.subheader(f"找到 {len(found):,} 家")
        if found.empty:
            if only_fav and not count:
                st.info("還沒有收藏。按診所卡片上的「☆ 收藏」就會出現在這裡。")
            elif position:
                st.info("這個範圍內沒有符合的診所，請放大距離範圍或減少條件。")
            else:
                st.info("沒有符合的診所，請減少條件或換個關鍵字。")
        else:
            draw_map(found, position)
            result_list(found)
            st.download_button(
                "下載這份清單（CSV）",
                lambda: cd.to_csv_bytes(found[["醫事機構名稱", "類別", "診療科別", "電話顯示", "地址", "固定看診時段"]]
                                        .rename(columns={"電話顯示": "電話"})),
                "診所清單.csv", "text/csv", on_click="ignore")
    footer(everything)


def footer(df: pd.DataFrame) -> None:
    st.divider()
    st.caption(f"資料來源：衛生福利部中央健康保險署健保特約醫事機構資料，內容約為 {cd.data_date(df)}。"
               "已排除終止合約或歇業的機構。看診時間可能異動，出發前請先電話確認。緊急狀況請撥 119。")


# ---------- 統計 ----------

def bar_chart(counts: pd.DataFrame, label: str) -> None:
    base = alt.Chart(counts).encode(
        y=alt.Y(f"{label}:N", sort="-x", title=None, axis=alt.Axis(ticks=False, domain=False, labelLimit=140)),
        x=alt.X("家數:Q", title=None, axis=None),
        tooltip=[alt.Tooltip(f"{label}:N"), alt.Tooltip("家數:Q", format=",")])
    bars = base.mark_bar(color="#257de0", cornerRadiusEnd=4, size=16)
    text = base.mark_text(align="left", dx=5, color="#666666").encode(text=alt.Text("家數:Q", format=","))
    st.altair_chart((bars + text).properties(height=alt.Step(26)), width="stretch")
    with st.expander("以表格查看"):
        st.dataframe(counts, hide_index=True, width="stretch")


def stats() -> None:
    everything = load()
    active = cd.only_active(everything)
    st.title("診所分布統計")
    a, b = st.columns(2)
    city = a.selectbox("縣市", [ALL] + cd.CITIES, key="stats_city")
    group = b.selectbox("類別", [ALL] + cd.GROUPS[:3], key="stats_group")
    chosen = cd.search(active, city="" if city == ALL else city, groups=() if group == ALL else (group,))
    for column, (name, value) in zip(st.columns(4), [("合計", len(chosen))] + [
            (g, int((chosen["類別"] == g).sum())) for g in cd.GROUPS[:3]]):
        column.metric(name, f"{value:,} 家")
    label = "縣市" if city == ALL else "行政區"
    st.subheader(f"各{label}家數")
    counts = chosen[label].value_counts().rename_axis(label).reset_index(name="家數")
    if counts.empty:
        st.info("沒有符合的資料。")
    else:
        bar_chart(counts, label)
    footer(everything)


# ---------- 資料更新（管理者） ----------

def admin_password() -> str:
    try:
        return str(st.secrets.get("ADMIN_PASSWORD", "")) or os.environ.get("ADMIN_PASSWORD", "")
    except FileNotFoundError:
        return os.environ.get("ADMIN_PASSWORD", "")


def signed_in() -> bool:
    password = admin_password()
    if not password:
        st.warning("尚未設定管理密碼，資料更新功能停用中。設定方式請見 README。")
        return False
    if st.session_state.get("admin"):
        return True
    with st.form("login"):
        typed = st.text_input("管理密碼", type="password")
        if st.form_submit_button("登入"):
            if hmac.compare_digest(typed.encode(), password.encode()):
                st.session_state.admin = True
                st.rerun()
            time.sleep(1)  # 拖慢連續猜測
            st.error("密碼不正確。")
    return False


def admin() -> None:
    st.title("更新診所資料")
    if not signed_in():
        return
    st.write("上傳健保署下載的檔案。系統會先檢查內容，地址沒變的診所會沿用現有的地圖座標。")
    upload = st.file_uploader("選擇 CSV 或 Excel 檔", type=["csv", "xlsx"])
    if upload is None:
        return
    current = load()
    try:
        source = upload if upload.name.lower().endswith(".xlsx") else upload.getvalue()
        merged = cd.merge_coordinates(cd.read_table(source, upload.name), current)
        cd.prepare(merged)  # 確認網站能正常使用這份資料
    except Exception as error:  # 上傳內容不可預期，一律擋下並說明
        st.error(f"這個檔案不能使用：{error}")
        return
    a, b, c = st.columns(3)
    a.metric("目前筆數", f"{len(current):,}")
    b.metric("新檔筆數", f"{len(merged):,}")
    c.metric("還沒有座標", f"{int(merged['緯度'].isna().sum()):,}")
    st.caption("還沒有座標的診所仍可搜尋，但不會出現在地圖上。可用 map.py 補上座標。")
    confirmed = True
    if len(merged) < len(current) * 0.8:
        confirmed = st.checkbox("新檔比目前少很多，我確認內容完整")
    content = cd.to_csv_bytes(merged)
    if st.button("套用到網站", type="primary", disabled=not confirmed):
        cd.save_data(content)
        st.success("網站資料已更新。")
    st.download_button("下載整理好的檔案", content, cd.DATA_FILE.name, "text/csv", on_click="ignore")
    st.info("若網站放在 Streamlit Cloud，重新啟動後會回到 GitHub 上的版本。"
            "要永久更新，請下載整理好的檔案，取代 GitHub 專案裡的同名檔案。")


def main() -> None:
    st.set_page_config(page_title="台灣健保診所地圖", page_icon="🏥", layout="wide")
    pages = [st.Page(home, title="找診所", icon="🔍", default=True),
             st.Page(stats, title="統計", icon="📊", url_path="stats")]
    if admin_password():
        pages.append(st.Page(admin, title="資料更新", icon="🔒", url_path="admin"))
    st.navigation(pages, position="top").run()
