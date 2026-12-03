"""追加で集めたデータ (Release more-data) の特徴量 (検証用。extra_bt.py --set more から使う)。

  fan_*    ファン手帳 (fan.csv.gz)。その期の適用開始日 (前期 1/1・後期 7/1) から使う。
           枠番と同じコースの出走数・1着率・3着内率・2連率・平均ST・ST順位・F/L の率、能力指数とその変化、身長など
  tide_*   潮位 (tide_hourly.csv.gz / tide_hilo.csv.gz)。締切予定時刻の潮位・その日の平均との差・上げ下げ・次の満潮まで。
           潮の影響がある場だけ (それ以外は空)。前もってわかる値なので朝から使える
  wx_*     気温・水温 (weather_bi.csv.gz、直前情報のページから。2022-10-25〜2026-10-24 だけ)。直前の値
"""
import numpy as np
import pandas as pd


def _hours(s):
    t = pd.to_datetime(s, format="%H:%M", errors="coerce")
    return t.dt.hour + t.dt.minute / 60


# ---------------- ファン手帳 ----------------
CLS = {"B2": 0, "B1": 1, "A2": 2, "A1": 3}


def add_fan(df, path):
    f = pd.read_csv(path, low_memory=False)
    f["valid_from"] = pd.to_datetime(f["year"].astype(str) + np.where(f["term"] == 1, "-01-01", "-07-01"))
    f = f.sort_values("valid_from").drop_duplicates(["racer_no", "valid_from"], keep="last")
    cols = {}
    for c in range(1, 7):
        n = f[f"c{c}_n"].where(f[f"c{c}_n"] > 0)
        cols[c] = pd.DataFrame({
            "fan_cn_n": f[f"c{c}_n"],
            "fan_cn_r1": f[f"c{c}_f1"] / n,
            "fan_cn_r3": (f[f"c{c}_f1"] + f[f"c{c}_f2"] + f[f"c{c}_f3"]) / n,
            "fan_cn_rate2": f[f"c{c}_rate2"].where(n.notna()),
            "fan_cn_st": f[f"c{c}_st"].where(n.notna()),
            "fan_cn_strk": f[f"c{c}_st_rank"].where(n.notna()),
            "fan_cn_fl": (f[f"c{c}_F"] + f[f"c{c}_L0"] + f[f"c{c}_L1"]) / n})
    g = pd.DataFrame({
        "racer_no": f["racer_no"], "valid_from": f["valid_from"],
        "fan_ability": f["ability"].where(f["ability"] > 0),
        "fan_ability_chg": (f["ability"] - f["ability_prev"]).where((f["ability"] > 0) & (f["ability_prev"] > 0)),
        "fan_cls_chg": f["class"].map(CLS) - f["class_prev"].map(CLS),
        "fan_height": f["height"].where(f["height"] > 0),
        "fan_avg_st": f["avg_st"].where(f["starts"] > 0),
        "fan_wins": f["wins"], "fan_finals": f["finals"],
        "fan_fl_all": sum(f[f"c{c}_F"] + f[f"c{c}_L0"] + f[f"c{c}_L1"] for c in range(1, 7)),
    })
    for c in range(1, 7):  # c{c}_* は枠番 c のときに使う
        for k, v in cols[c].items():
            g[f"{k}#{c}"] = v.values
    g = g.sort_values("valid_from")
    key = df[["racer_no"]].copy()
    key["_t"] = pd.to_datetime(df["race_date"])
    key["_i"] = np.arange(len(df))
    m = pd.merge_asof(key.sort_values("_t"), g, left_on="_t", right_on="valid_from", by="racer_no",
                      direction="backward").sort_values("_i")
    m.index = df.index
    new = [c for c in g.columns if c not in ("racer_no", "valid_from") and "#" not in c]
    for c in new:
        df[c] = m[c].astype("float32")
    lane = df["lane"].values
    for k in cols[1].columns:
        v = np.full(len(df), np.nan, dtype="float32")
        for c in range(1, 7):
            s = lane == c
            v[s] = m[f"{k}#{c}"].values[s]
        df[k] = v
        new.append(k)
    rg = df.groupby("race_id")
    for c in ["fan_cn_r1", "fan_cn_r3", "fan_cn_st", "fan_ability"]:
        df[c + "_d"] = df[c] - rg[c].transform("mean")
        new.append(c + "_d")
    return new


# ---------------- 潮位 ----------------
def add_tide(df, db, hourly, hilo):
    import sqlite3
    con = sqlite3.connect(db)
    lo, hi = df.race_id.min(), df.race_id.max()
    dl = pd.read_sql_query("SELECT race_id, deadline FROM races WHERE race_id >= ? AND race_id <= ?", con,
                           params=(lo, hi))
    con.close()
    r = df[["race_id", "jcd", "race_date"]].drop_duplicates("race_id").merge(dl, on="race_id", how="left")
    r["t"] = _hours(r["deadline"])
    h = pd.read_csv(hourly)
    hc = [f"h{i:02d}" for i in range(24)]
    h["mean"] = h[hc].mean(axis=1)
    h["range"] = h[hc].max(axis=1) - h[hc].min(axis=1)
    nxt = h.sort_values("date").groupby("jcd")["h00"].shift(-1)  # 次の日の 0 時
    h["h24"] = nxt.reindex(h.index)
    r = r.merge(h.rename(columns={"date": "race_date"})[["race_date", "jcd", "mean", "range", "h24"] + hc],
                on=["race_date", "jcd"], how="left")
    arr = r[hc + ["h24"]].to_numpy(dtype=float)

    def level(t):
        t = np.clip(t, 0, 24)
        i = np.minimum(np.floor(t).astype(int), 23)
        w = t - i
        rows = np.arange(len(arr))
        return arr[rows, i] * (1 - w) + arr[rows, i + 1] * w

    t = r["t"].fillna(12).to_numpy()
    ok = r["t"].notna() & r["mean"].notna()
    r["tide_level"] = np.where(ok, level(t), np.nan)
    r["tide_rel"] = r["tide_level"] - r["mean"]
    r["tide_trend"] = np.where(ok, level(t + 0.5) - level(t - 0.5), np.nan)  # 1時間の上げ下げ (cm)
    r["tide_range"] = r["range"]
    hl = pd.read_csv(hilo)
    hl = hl[hl["kind"] == "high"].copy()
    hl["ht"] = _hours(hl["time"])
    hl = hl.rename(columns={"date": "race_date"})
    x = r[["race_id", "race_date", "jcd", "t"]].merge(hl[["race_date", "jcd", "ht"]], on=["race_date", "jcd"],
                                                      how="left")
    x["d"] = x["ht"] - x["t"]
    x["ad"] = x["d"].abs()
    near = x.dropna(subset=["d"]).sort_values("ad").drop_duplicates("race_id").set_index("race_id")["d"]
    r["tide_to_high"] = r["race_id"].map(near)  # 一番近い満潮までの時間 (マイナス = 満潮の後)
    new = ["tide_level", "tide_rel", "tide_trend", "tide_range", "tide_to_high"]
    m = df[["race_id"]].merge(r[["race_id"] + new], on="race_id", how="left")
    for c in new:
        df[c] = m[c].values.astype("float32")
    return new


# ---------------- 気温・水温 ----------------
def add_weather(df, path):
    w = pd.read_csv(path)
    w["wx_air"] = w["air_c"]
    w["wx_water"] = w["water_c"]
    w["wx_water_air"] = w["water_c"] - w["air_c"]
    new = ["wx_air", "wx_water", "wx_water_air"]
    m = df[["race_id"]].merge(w[["race_id"] + new], on="race_id", how="left")
    for c in new:
        df[c] = m[c].values.astype("float32")
    return new


def add(df, db, fan, tide_hourly, tide_hilo, weather):
    return {"fan": add_fan(df, fan), "tide": add_tide(df, db, tide_hourly, tide_hilo), "wx": add_weather(df, weather)}


# ---------------- BOATCAST のオリジナル展示 ----------------
OT_COLS = {"一周": "lap", "半周ラップ": "lap", "まわり足": "turn", "直線": "str"}


def read_oriten(paths):
    """bc_*.jsonl.gz → (race_id, lane, ot_lap, ot_turn, ot_str)。値は秒 (小さいほど速い)。0 や空は欠け。"""
    import glob
    import gzip
    import json
    rows = []
    for f in sorted(p for g in paths for p in glob.glob(g)):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                x = json.loads(line)
                t = (x.get("t") or {}).get("oriten")
                if not t or not t.startswith("data="):
                    continue
                L = t.split("\n")
                if len(L) < 4:
                    continue
                names = [OT_COLS.get(c.replace("　", "").strip()) for c in L[2].split("\t")]
                rid = f"{x['d'].replace('-', '')}-{x['j']:02d}-{x['r']:02d}"
                for row in L[3:]:
                    c = row.split("\t")
                    if len(c) < 3 or not c[0].strip().isdigit():
                        continue
                    d = {"race_id": rid, "lane": int(c[0])}
                    for nm, v in zip(names, c[2:]):
                        try:
                            v = float(v)
                        except ValueError:
                            v = np.nan
                        if nm:
                            d["ot_" + nm] = v if v > 0 else np.nan
                    rows.append(d)
    return pd.DataFrame(rows).drop_duplicates(["race_id", "lane"])


def add_oriten(df, paths):
    o = read_oriten(paths)
    base = ["ot_lap", "ot_turn", "ot_str"]
    m = df[["race_id", "lane"]].merge(o, on=["race_id", "lane"], how="left")
    g = m.groupby("race_id")
    new = []
    for c in base:
        if c not in m:
            m[c] = np.nan
        df[c] = m[c].values.astype("float32")
        df[c + "_d"] = (m[c] - g[c].transform("mean")).values.astype("float32")
        df[c + "_rk"] = g[c].rank(method="min").values.astype("float32")
        new += [c, c + "_d", c + "_rk"]
    df["ot_any"] = m[base].notna().any(axis=1).values
    return new
