import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import clinic_data as cd


@pytest.fixture(scope="module")
def df():
    return cd.prepare(cd.read_table(cd.DATA_FILE))


@pytest.mark.parametrize("raw, expected", [
    ("(02)29292020", "0229292020"),
    ("(02) 29743698", "0229743698"),
    ("(04-)24731608", "0424731608"),
    ("(02)28321171-2", "0228321171"),
    ("(037)37558666", "037558666"),
    ("(037)752048", "037752048"),
    ("(09)12345678", "0912345678"),
    ("(2)29292020", "0229292020"),
    ("(02)1234", None),
])
def test_phone(raw, expected):
    assert cd.phone_digits(raw) == expected


@pytest.mark.parametrize("address, city, expected", [
    ("高雄市前鎮區一心路１號", "高雄市", "前鎮區"),
    ("台南市新市區中正路１號", "臺南市", "新市區"),
    ("桃園市平鎮區中豐路１號", "桃園市", "平鎮區"),
    ("新竹市光華街２９號", "新竹市", cd.UNKNOWN),
    ("中壢區中山路５２號", "桃園市", "中壢區"),
    ("臺東市新生路５００號", "臺東縣", "臺東市"),
    ("苗栗縣通宵鎮中正路１號", "苗栗縣", "通霄鎮"),
    ("新竹縣竹北市光明路１號", "新竹縣", "竹北市"),
])
def test_district(address, city, expected):
    assert cd.district_of(address, city) == expected


def test_every_clinic_has_city(df):
    assert (df["縣市"] != cd.UNKNOWN).all()
    assert (df["行政區"] == cd.UNKNOWN).mean() < 0.01


def test_closed_clinics_are_hidden(df):
    active = cd.only_active(df, date(2024, 12, 26))
    assert 0 < len(active) < len(df)
    assert not (active["終止日"] <= pd.Timestamp(2024, 12, 26)).any()


def test_search_ignores_width_and_variants(df):
    assert len(cd.search(df, keyword="台北市")) == len(cd.search(df, keyword="臺北市")) > 0
    assert len(cd.search(df, keyword="凱旋二路132號")) > 0
    assert "高雄市立中醫醫院" in set(cd.search(df, keyword="07-7133186")["醫事機構名稱"])
    assert cd.search(df, keyword="(((").empty


def test_search_by_time_and_department(df):
    found = cd.search(df, city="臺北市", departments=["兒科"], day="日", period="上午")
    assert len(found) > 0
    assert found["固定看診時段"].str.contains("星期日上午看診").all()
    assert found["診療科別"].str.contains("兒科").all()


def test_nearby(df):
    found = cd.nearby(df, 25.0478, 121.5170, 1)
    assert found["距離"].is_monotonic_increasing and found["距離"].max() <= 1
    assert (found["縣市"] == "臺北市").all()


def test_wrong_coordinates_are_not_mapped(df):
    bad = df[df["地址"].str.startswith("臺南市東區龍山里林森路１段３６３號")]
    assert len(bad) and not bad["可定位"].any()
    linkou = df[df["地址"].str.startswith("新北市林口區文化二路１段５７７號")]
    assert len(linkou) and not linkou["可定位"].any()
    assert df["可定位"].mean() > 0.99


def test_upload_keeps_known_coordinates(df):
    old = df.head(3)
    new = old[cd.REQUIRED_COLUMNS].copy()
    new.loc[new.index[0], "地址"] = "臺北市中正區新地址１號"
    merged = cd.merge_coordinates(new, old)
    assert pd.isna(merged["緯度"].iloc[0])
    assert merged["緯度"].iloc[1] == old["緯度"].iloc[1]


def test_upload_rejects_bad_files(df):
    with pytest.raises(ValueError, match="缺少欄位"):
        cd.merge_coordinates(pd.DataFrame({"a": [1]}), df)
    twice = pd.concat([df.head(1), df.head(1)])[cd.REQUIRED_COLUMNS]
    with pytest.raises(ValueError, match="重複"):
        cd.merge_coordinates(twice, df)


def test_reads_big5_and_saves(tmp_path):
    table = cd.read_table("醫事機構代碼,地址\n0123,臺北市\n".encode("cp950"))
    assert table["醫事機構代碼"].tolist() == ["0123"]
    target = tmp_path / "x.csv"
    cd.save_data(cd.to_csv_bytes(table), target)
    assert cd.read_table(target).equals(table)


def test_geocode_queries_drop_details():
    from map import queries
    assert queries("臺南市東區龍山里１２鄰林森路１段３６３號１樓") == [
        "臺南市東區林森路一段363號", "臺南市東區林森路一段"]
    assert queries("彰化縣田中鎮中路里中南路三段５１２號")[0] == "彰化縣田中鎮中南路三段512號"
    assert queries("臺中市西區美村路１段５號")[0] == "臺中市西區美村路一段5號"
