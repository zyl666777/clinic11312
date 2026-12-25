"""替還沒有經緯度的診所補上座標（在自己的電腦執行，不需要任何金鑰）。

    python map.py            只補沒有座標的診所
    python map.py --recheck  連同座標可疑的診所一起重新查詢

使用 OpenStreetMap 的免費服務 Nominatim，規定每秒最多查一次，因此數量多時需要較久。
找不到門牌時會改用同一條路的位置，查不到就留白，不會亂填。
"""
import argparse
import re
import unicodedata

from geopy.exc import GeocoderServiceError
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import Nominatim

import clinic_data as cd

SAVE_EVERY = 100
SECTION = dict(zip("123456789", "一二三四五六七八九"))


def queries(address: str) -> list[str]:
    """把地址整理成好查的寫法：先查門牌，再查路名。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", address)).replace("台", "臺")
    text = re.sub(r"([1-9])段", lambda m: SECTION[m[1]] + "段", text)
    match = re.match(r"^\d*([一-龥]{2}[縣市])?([一-龥]{1,3}?[區鄉鎮市])?(.*)$", text)
    area = (match[1] or "") + (match[2] or "")
    rest = re.sub(r"\d+鄰", "", match[3])
    rest = re.sub(r"^[^\d]{1,3}?[里村](?![路街\d])", "", rest)
    result = []
    for pattern in (r"^.*?\d+(?:[-之]\d+)?號", r"^.*?(?:路|街|大道)(?:.段)?"):
        found = re.match(pattern, rest)
        if found and area + found[0] not in result:
            result.append(area + found[0])
    return result


def main():
    parser = argparse.ArgumentParser(description="補上診所的經緯度")
    parser.add_argument("--recheck", action="store_true", help="座標可疑的也重新查詢")
    args = parser.parse_args()

    raw = cd.read_table(cd.DATA_FILE)
    data = cd.prepare(raw)
    raw[["緯度", "經度"]] = data[["緯度", "經度"]]
    need = data["緯度"].isna() | data["經度"].isna()
    if args.recheck:
        need |= ~data["可定位"]
    todo = data.index[need & (data["地址"] != "")]
    print(f"需要查詢：{len(todo)} 筆")
    if todo.empty:
        return

    service = Nominatim(user_agent="tw-clinic-map-geocoder", timeout=15)
    geocode = RateLimiter(service.geocode, min_delay_seconds=1.1, max_retries=2,
                          error_wait_seconds=10, swallow_exceptions=False)
    found = 0
    try:
        for count, index in enumerate(todo, 1):
            for query in queries(data.at[index, "地址"]):
                place = geocode(query, country_codes="tw", language="zh-TW")
                if place:
                    raw.loc[index, ["緯度", "經度"]] = [place.latitude, place.longitude]
                    found += 1
                    break
            if count % SAVE_EVERY == 0:
                cd.save_data(cd.to_csv_bytes(raw))
                print(f"已處理 {count} 筆")
    except (GeocoderServiceError, KeyboardInterrupt) as error:
        print(f"已停止，先儲存完成的部分：{error!r}")
    cd.save_data(cd.to_csv_bytes(raw))
    print(f"完成，補上 {found} 筆座標")


if __name__ == "__main__":
    main()
