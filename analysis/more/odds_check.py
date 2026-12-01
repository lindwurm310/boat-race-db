"""確定オッズ (Release odds-history) を使った検証。

  python analysis/more/odds_check.py --bt <more_bt の out/> --odds <odds_*.jsonl.gz のフォルダ> --out analysis/more/result

  1. 今の予想が使っている「予想オッズ」(番組表から作るオッズのモデル) は、確定オッズとどれくらい合っているか
  2. 今の買い方 (単勝 期待値1.1以上・1着確率10%以上・締切11時以降、その日の期待値上位3点×300円) で、
     期待値を予想オッズの代わりに確定オッズで出したら回収率はどうなるか (締切直前のオッズで買えたらの上限)
  3. 3連単も同じく、確定オッズ × 予想確率 (単勝の確率から Harville の式で出した近似) で期待値の高い目を買うとどうなるか
  予想は extra_bt.py --set more の「なし」(今の予想と同じ特徴量) の、その年より前で学習したもの。
"""
import argparse
import glob
import gzip
import itertools
import json
import os

import numpy as np
import pandas as pd

PERMS3 = list(itertools.permutations(range(1, 7), 3))


def load_odds(d):
    rows = []
    for f in sorted(glob.glob(os.path.join(d, "odds_*.jsonl.gz"))):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                x = json.loads(line)
                o = x.get("o") or {}
                rid = f"{x['d'].replace('-', '')}-{x['j']:02d}-{x['r']:02d}"
                tan = o.get("単勝") or {}
                tri = o.get("3連単") or {}
                if len(tan) < 1 or len(tri) < 100:
                    continue
                rows.append({"race_id": rid, **{f"t{l}": tan.get(str(l)) for l in range(1, 7)},
                             "tri": np.array([tri.get(f"{a}-{b}-{c}", np.nan) or np.nan for a, b, c in PERMS3], float)})
    return pd.DataFrame(rows).drop_duplicates("race_id").set_index("race_id")


def load_pred(bt, model):
    ps, cs = [], []
    for f in sorted(glob.glob(os.path.join(bt, f"*_{model}_pred.csv"))):
        ps.append(pd.read_csv(f, encoding="utf-8-sig"))
        cs.append(pd.read_csv(f.replace("_pred", "_check"), encoding="utf-8-sig")[["race_id", "結果", "単勝配当"]])
    km = pd.concat([pd.read_csv(f, encoding="utf-8-sig")[["race_id", "3連単配当"]]
                    for f in sorted(glob.glob(os.path.join(bt, f"*_{model}_kaime.csv")))])
    m = pd.concat(ps).merge(pd.concat(cs), on="race_id").merge(km, on="race_id", how="left")
    return m[m["結果"].notna()].drop_duplicates("race_id").set_index("race_id")


def num(s):
    return pd.to_numeric(s, errors="coerce")


def daily_top(b, ev_col, n=3, unit=300, ev_min=1.1, p_min=0.1, first="11:00"):
    x = b[(b[ev_col] >= ev_min) & (b.p >= p_min) & (b.dl >= first)].sort_values(["date", ev_col],
                                                                                   ascending=[True, False])
    t = x[x.groupby("date").cumcount() < n]
    cost, got = len(t) * unit, (t.ret * unit / 100).sum()
    m = t.assign(c=unit, g=t.ret * unit / 100).groupby(t.date.dt.to_period("M"))[["c", "g"]].sum()
    return {"点数": len(t), "的中率": t.win.mean(), "回収率": got / cost if cost else np.nan,
            "一番悪い月": (m.g / m.c).min(), "プラスの月": ((m.g / m.c) >= 1).mean(), "月数": len(m)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bt", required=True)
    ap.add_argument("--odds", required=True)
    ap.add_argument("--model", default="なし")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    od = load_odds(a.odds)
    pr = load_pred(a.bt, a.model)
    ix = pr.index.intersection(od.index)
    pr, od = pr.loc[ix], od.loc[ix]
    print(f"確定オッズのあるレース {len(ix)} ({ix.min()[:8]}〜{ix.max()[:8]})")
    out = []

    # ---- 単勝 ----
    rows = []
    for l in range(1, 7):
        rows.append(pd.DataFrame({"race_id": ix, "lane": l, "dl": pr["締切"].astype(str).values,
                                  "p": num(pr[f"{l}号艇"]).values, "o_pred": num(pr[f"{l}号艇の予想オッズ"]).values,
                                  "o_fin": num(od[f"t{l}"]).values, "pay": num(pr["単勝配当"]).values,
                                  "win": (pr["結果"].astype(str).str.split("-").str[0] == str(l)).values}))
    b = pd.concat(rows)
    b = b[b.p.notna() & b.o_pred.notna() & b.o_fin.notna() & (b.o_fin > 0)]
    b["date"] = pd.to_datetime(b.race_id.str[:8])
    b["ret"] = np.where(b.win, b.pay, 0.0)
    b["ev_pred"], b["ev_fin"] = b.p * b.o_pred, b.p * b.o_fin
    lr = np.log(b.o_pred / b.o_fin)
    w = b[b.win]
    print(f"\n予想オッズと確定オッズ: 相関(log) {np.corrcoef(np.log(b.o_pred), np.log(b.o_fin))[0, 1]:.3f}, "
          f"ずれの中央値 {np.exp(lr.abs().median()):.2f}倍, 1着艇の確定オッズ×100 と払戻の一致 "
          f"{(np.abs(w.o_fin * 100 - w.pay) <= 10).mean():.1%}")
    out.append({"項目": "予想オッズと確定オッズの相関 (対数)", "値": np.corrcoef(np.log(b.o_pred), np.log(b.o_fin))[0, 1]})
    out.append({"項目": "予想オッズのずれ (中央値、倍)", "値": np.exp(lr.abs().median())})
    for k in ("ev_pred", "ev_fin"):
        r = daily_top(b, k)
        name = "予想オッズ (今の買い方)" if k == "ev_pred" else "確定オッズ"
        print(f"単勝 上位3点×300円 {name}: {r}")
        out += [{"項目": f"単勝 上位3点×300円 {name} {kk}", "値": v} for kk, v in r.items()]
    for ev in (1.0, 1.1, 1.2, 1.5):  # 条件を満たす艇を全部 100円ずつ
        for k in ("ev_pred", "ev_fin"):
            x = b[(b[k] >= ev) & (b.p >= 0.1)]
            name = "予想オッズ" if k == "ev_pred" else "確定オッズ"
            out.append({"項目": f"単勝 期待値{ev}以上・1着確率10%以上を全部 {name} 回収率", "値": x.ret.sum() / len(x) / 100})
            out.append({"項目": f"単勝 期待値{ev}以上・1着確率10%以上を全部 {name} 点数", "値": len(x)})

    # ---- 3連単 (Harville の近似) ----
    P = np.stack([num(pr[f"{l}号艇"]).values for l in range(1, 7)], 1)
    P = P / P.sum(1, keepdims=True)
    q = np.zeros((len(P), 120))
    for k, (i, j, m) in enumerate(PERMS3):
        pi, pj = P[:, i - 1], P[:, j - 1]
        q[:, k] = pi * pj / (1 - pi) * P[:, m - 1] / (1 - pi - pj)
    O = np.stack(od["tri"].values)
    res = pr["結果"].astype(str).values
    hit = np.array([[r == f"{i}-{j}-{m}" for i, j, m in PERMS3] for r in res])
    pay = num(pr["3連単配当"]).fillna(0).values[:, None]
    ev = q * O
    for e in (1.0, 1.2, 1.5, 2.0):
        for pmin in (0.0, 0.01, 0.03):
            s = (ev >= e) & (q >= pmin) & np.isfinite(O)
            n = s.sum()
            g = (hit & s).astype(float) * pay
            out.append({"項目": f"3連単 期待値{e}以上・確率{pmin:.0%}以上を全部 確定オッズ 回収率", "値": g.sum() / n / 100 if n else np.nan})
            out.append({"項目": f"3連単 期待値{e}以上・確率{pmin:.0%}以上を全部 確定オッズ 点数", "値": n})
    top = np.argsort(-q, 1)[:, :5]  # 比べる元: 確率の上位5点
    s = np.zeros_like(hit)
    np.put_along_axis(s, top, True, 1)
    out.append({"項目": "3連単 確率の上位5点 (オッズを見ない) 回収率", "値": ((hit & s) * pay).sum() / s.sum() / 100})
    r = pd.DataFrame(out)
    os.makedirs(a.out, exist_ok=True)
    r.to_csv(os.path.join(a.out, "odds_check.csv"), index=False, encoding="utf-8-sig")
    print(r.round(3).to_string())


if __name__ == "__main__":
    main()
