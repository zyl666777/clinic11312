"""診所資料的讀取、整理與查詢（不含任何畫面程式，方便測試）。"""
from __future__ import annotations

import io
import os
import re
import tempfile
import unicodedata
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "健保特約醫事機構診所.csv"
TAIPEI = ZoneInfo("Asia/Taipei")

# 健保署資料的縣市別代碼，依北中南東、離島排序
CITY_BY_CODE = {
    "63000": "臺北市", "65000": "新北市", "10017": "基隆市", "68000": "桃園市",
    "10018": "新竹市", "10004": "新竹縣", "10005": "苗栗縣", "66000": "臺中市",
    "10007": "彰化縣", "10008": "南投縣", "10009": "雲林縣", "10020": "嘉義市",
    "10010": "嘉義縣", "10021": "臺南市", "67000": "臺南市", "64000": "高雄市",
    "10013": "屏東縣", "10002": "宜蘭縣", "10015": "花蓮縣", "10014": "臺東縣",
    "10016": "澎湖縣", "9020": "金門縣", "9007": "連江縣",
}
CITIES = list(dict.fromkeys(CITY_BY_CODE.values()))
OLD_CITIES = ["臺北縣", "桃園縣", "臺中縣", "臺南縣", "高雄縣"]  # 升格前的名稱
GROUPS = ["西醫", "牙醫", "中醫", "其他"]
WEEKDAYS = "一二三四五六日"
PERIODS = ["上午", "下午", "晚上"]
UNKNOWN = "未標示"

# 原始檔中的行政區錯字
DISTRICT_FIXES = {
    "褔興鄉": "福興鄉", "穹林鄉": "芎林鄉", "新豊鄉": "新豐鄉",
    "通宵鎮": "通霄鎮", "湖口市": "湖口鄉", "滿洲鄉": "滿州鄉",
}

REQUIRED_COLUMNS = [
    "醫事機構代碼", "醫事機構名稱", "醫事機構種類", "電話", "地址", "診療科別",
    "服務項目", "終止合約或歇業日期", "固定看診時段", "備註", "縣市別代碼", "合約起日",
]
TEXT_COLUMNS = {c: str for c in REQUIRED_COLUMNS}

# 座標離同行政區其他診所太遠時視為定位錯誤（例如林口文化二路被標到基隆外海）。
# 門檻取「10 公里」與「該區一般距離的 8 倍」較大者，讓幅員大的行政區有較寬的範圍。
OUTLIER_KM = 10
OUTLIER_RATIO = 8


def today() -> date:
    return datetime.now(TAIPEI).date()


def normalize(text: object) -> str:
    """統一全形／半形、台／臺與大小寫，讓搜尋不會因寫法不同而落空。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text))).replace("台", "臺").lower()


def group_of(kind: str) -> str:
    if "牙" in kind:
        return "牙醫"
    if "中醫" in kind:
        return "中醫"
    if "診所" in kind or "醫院" in kind:
        return "西醫"
    return "其他"


def district_of(address: str, city: str) -> str:
    text = normalize(address)
    text = re.sub(r"^\d+", "", text)
    text = re.sub("^(" + "|".join(CITIES + OLD_CITIES) + ")", "", text)
    # 直轄市與省轄市下只有「區」；縣下則是鄉、鎮、市
    pattern = r"^[一-龥]{1,3}?區" if city.endswith("市") else r"^[一-龥]{1,3}?[鄉鎮市]"
    match = re.match(pattern, text)
    if not match:
        return UNKNOWN
    return DISTRICT_FIXES.get(match[0], match[0])


def phone_digits(raw: str) -> str | None:
    """整理成可以直接撥打的號碼；資料明顯不完整時回傳 None。"""
    text = re.sub(r"-\d{1,2}$", "", unicodedata.normalize("NFKC", str(raw)))  # 去掉「-2」這類連號
    digits = re.sub(r"\D", "", text)
    if digits and digits[0] != "0":
        digits = "0" + digits
    # 三碼區碼地區的市話共 9 碼，(037)37558666 這類是把區碼多打了一次
    for area in ("037", "049", "089"):
        if digits.startswith(area + area[1:]) and len(digits) == 11:
            digits = area + digits[5:]
    return digits if len(digits) in (9, 10) else None


def phone_label(digits: str | None, raw: str) -> str:
    if not digits:
        return str(raw)
    if digits.startswith("09"):
        return f"{digits[:4]}-{digits[4:]}"
    size = 3 if digits[:3] in ("037", "049", "089", "082") else 2
    return f"{digits[:size]}-{digits[size:]}"


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (np.radians(v) for v in (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 6371.0088 * 2 * np.arcsin(np.sqrt(a))


def parse_schedule(text: object) -> dict[tuple[str, str], bool]:
    """「星期一上午看診、…」→ {("一", "上午"): True, …}"""
    found = re.findall(r"星期([一二三四五六日])(上午|下午|晚上)(看診|休診)", str(text))
    return {(day, period): state == "看診" for day, period, state in found}


def read_table(source, filename: str = "x.csv") -> pd.DataFrame:
    """讀取健保署的 CSV（UTF-8 或 Big5）或 Excel。"""
    if filename.lower().endswith(".xlsx"):
        table = pd.read_excel(source, dtype=TEXT_COLUMNS)
    else:
        content = source if isinstance(source, bytes) else Path(source).read_bytes()
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = content.decode("cp950")
        table = pd.read_csv(io.StringIO(text), dtype=TEXT_COLUMNS)
    table.columns = table.columns.astype(str).str.strip()
    return table


def prepare(raw: pd.DataFrame) -> pd.DataFrame:
    """補上網站需要的欄位。"""
    df = raw.copy()
    for column in TEXT_COLUMNS:
        df[column] = df[column].fillna("").astype(str).str.strip()
    for column in ("緯度", "經度"):
        df[column] = pd.to_numeric(df[column], errors="coerce") if column in df else np.nan

    df["縣市"] = df["縣市別代碼"].map(CITY_BY_CODE).fillna(UNKNOWN)
    df["行政區"] = [district_of(a, c) for a, c in zip(df["地址"], df["縣市"])]
    df["類別"] = df["醫事機構種類"].map(group_of)
    phones = [phone_digits(raw) for raw in df["電話"]]
    df["撥號"] = [p or "" for p in phones]
    df["電話顯示"] = [phone_label(p, r) for p, r in zip(phones, df["電話"])]
    df["終止日"] = pd.to_datetime(
        df["終止合約或歇業日期"].str.replace(r"\.0$", "", regex=True),
        format="%Y%m%d", errors="coerce")
    df["搜尋"] = [
        normalize(" ".join(v)) + " " + p
        for *v, p in zip(df["醫事機構名稱"], df["地址"], df["診療科別"], df["撥號"])
    ]

    areas = [df["縣市"], df["行政區"]]
    center = df.groupby(areas)[["緯度", "經度"]].transform("median")
    off = haversine_km(df["緯度"], df["經度"], center["緯度"], center["經度"])
    limit = (off.groupby(areas).transform("median") * OUTLIER_RATIO).clip(lower=OUTLIER_KM)
    df["可定位"] = df["緯度"].notna() & df["經度"].notna() & ~(off > limit)
    return df


def data_date(df: pd.DataFrame) -> str:
    """以最新一筆合約起日推估資料的時間。"""
    latest = pd.to_datetime(df["合約起日"], format="%Y%m%d", errors="coerce").max()
    return "不明" if pd.isna(latest) else f"{latest.year} 年 {latest.month} 月"


def only_active(df: pd.DataFrame, on: date | None = None) -> pd.DataFrame:
    """排除已終止合約或歇業的機構。"""
    limit = pd.Timestamp(on or today())
    return df[df["終止日"].isna() | (df["終止日"] > limit)]


def search(df: pd.DataFrame, *, keyword="", city="", district="", groups=(),
           departments=(), day="", period="") -> pd.DataFrame:
    mask = pd.Series(True, index=df.index)
    if city:
        mask &= df["縣市"] == city
    if district:
        mask &= df["行政區"] == district
    if groups:
        mask &= df["類別"].isin(groups)
    if departments:
        wanted = set(departments)
        mask &= df["診療科別"].map(lambda v: not wanted.isdisjoint(v.split(",")))
    for word in str(keyword).split():
        term = normalize(word)
        hit = df["搜尋"].str.contains(term, regex=False)
        number = re.sub(r"[-()]", "", term)
        if number.isdigit() and len(number) >= 4:
            hit |= df["撥號"].str.contains(number, regex=False)
        mask &= hit
    if day or period:
        slots = [f"星期{d}{p}看診" for d in (day or WEEKDAYS) for p in ([period] if period else PERIODS)]
        mask &= df["固定看診時段"].str.contains("|".join(slots))
    return df[mask]


def nearby(df: pd.DataFrame, lat: float, lon: float, radius_km: float | None) -> pd.DataFrame:
    """依距離由近到遠排序；定位有問題的機構不列入。"""
    found = df[df["可定位"]].copy()
    found["距離"] = haversine_km(lat, lon, found["緯度"], found["經度"])
    if radius_km:
        found = found[found["距離"] <= radius_km]
    return found.sort_values("距離")


def merge_coordinates(new: pd.DataFrame, old: pd.DataFrame) -> pd.DataFrame:
    """健保署原始檔沒有經緯度：代碼與地址都沒變的，沿用現有座標。"""
    missing = [c for c in REQUIRED_COLUMNS if c not in new.columns]
    if missing:
        raise ValueError("缺少欄位：" + "、".join(missing))
    if new.empty:
        raise ValueError("檔案裡沒有任何資料")
    if new["醫事機構代碼"].isna().any() or new["醫事機構代碼"].duplicated().any():
        raise ValueError("「醫事機構代碼」有空白或重複，請確認檔案內容")

    result = new.copy()
    keys = [result["醫事機構代碼"], result["地址"].map(normalize)]
    known = old.assign(_a=old["地址"].map(normalize)).set_index(["醫事機構代碼", "_a"])
    index = pd.MultiIndex.from_arrays(keys)
    for column in ("緯度", "經度"):
        carried = pd.Series(known[column].reindex(index).to_numpy(), index=result.index)
        if column in result:
            carried = pd.to_numeric(result[column], errors="coerce").fillna(carried)
        result[column] = carried
    return result


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False).encode("utf-8-sig")


def save_data(content: bytes, target: Path = DATA_FILE) -> None:
    """先寫暫存檔再替換，避免中途失敗把資料寫壞。"""
    handle, temp = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.chmod(temp, 0o644)
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
