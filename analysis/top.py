"""予想ページのメイン画面「本日の買い目」の選び方と、これまでの成績。

買い目 = 単勝で、締切11:00以降・期待値 (1着確率 × 予想オッズ) 1.1以上・1着確率10%以上の艇を、期待値の高い順に並べた上位10点。
自動投票パネルの「回収率重視（おすすめ）」と同じ条件で、パネルはこの上から買う (初期値は上位3点を300円ずつ)。

  history(pred_dir)   答え合わせが出ている日ごとに、上位3点 (300円ずつ) と上位10点 (100円ずつ) を買っていたらの成績
                      → site.py が data/tophist.json に、サーバーが /api/tophist で返す
  bought(date)        自動投票パネルがこのパソコンで買った舟券 (teleboat の記録)。サーバーが /api/bought で返す
"""
import json
import os

import pandas as pd

EV, PROB, FROM, TOP = 1.1, 0.10, "11:00", 10
TOP3_STAKE = 300  # 毎日1,000円で上位3点 (過去5年の検証で回収率 約124%。analysis/osusume/)


def picks(rows, ev=EV, prob=PROB, frm=FROM, top=TOP):
    """予想の行 (dict) から買い目を選ぶ。[{race_id, lane, p, o, ev}] を期待値の高い順に"""
    out = []
    for r in rows:
        if frm and str(r.get("締切") or "") < frm:
            continue
        for l in range(1, 7):
            try:
                p, o = float(r.get(f"{l}号艇")), float(r.get(f"{l}号艇の予想オッズ"))
            except (TypeError, ValueError):
                continue
            if not (p > 0 and o > 0):
                continue
            if p * o >= ev and p >= prob:
                out.append({"race_id": r["race_id"], "lane": l, "p": p, "o": o, "ev": p * o})
    out.sort(key=lambda c: -c["ev"])
    return out[:top]


def _csv(path):
    return pd.read_csv(path, encoding="utf-8-sig", dtype={"単勝買い目": str}).to_dict("records")


def history(pred_dir):
    files = set(os.listdir(pred_dir)) if os.path.isdir(pred_dir) else set()
    days = []
    for f in sorted(files):
        if not (len(f) == 12 and f.endswith(".csv") and f[:8].isdigit()) or f[:8] + "_check.csv" not in files:
            continue
        try:
            pk = picks(_csv(os.path.join(pred_dir, f)))
            chk = {r["race_id"]: r for r in _csv(os.path.join(pred_dir, f[:8] + "_check.csv"))}
        except Exception:
            continue
        if not chk or "単勝配当" not in next(iter(chk.values())):  # 2026-11-08 までの答え合わせには単勝の配当が無い
            continue
        row = {"date": f"{f[:4]}-{f[4:6]}-{f[6:8]}"}
        for name, n, stake in (("top3", 3, TOP3_STAKE), ("top10", 10, 100)):
            cost = pay = hits = done = 0
            for c in pk[:n]:
                k = chk.get(c["race_id"])
                if not k or not isinstance(k.get("結果"), str) or not k["結果"]:
                    continue
                done += 1
                cost += stake
                if k["結果"].split("-")[0] == str(c["lane"]):
                    hits += 1
                    pay += (float(k.get("単勝配当") or 0)) * stake / 100
            row[name] = {"n": done, "hits": hits, "cost": cost, "pay": round(pay)}
        days.append(row)
    return {"ev": EV, "prob": PROB, "from": FROM, "days": days}


# ---------- 自動投票パネル (teleboat) の購入記録 ----------
def teleboat_home():
    if os.name == "nt":
        base = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "BoatRaceYosou", "teleboat")
    else:
        base = os.path.join(os.path.expanduser("~"), ".boatrace-teleboat")
    return os.environ.get("TELEBOAT_HOME", base)


def bought(date):
    """その日に自動投票パネルが買った舟券。パネルが入っていなければ found=False"""
    base = teleboat_home()
    if not os.path.isdir(base):
        return {"found": False, "date": date, "tickets": []}
    names = {}
    try:
        with open(os.path.join(base, "settings.json"), encoding="utf-8") as f:
            for i, p in enumerate(json.load(f).get("panels") or [], 1):
                names[i] = p.get("name") or f"投票パネル{i}"
    except (OSError, ValueError):
        pass
    try:
        with open(os.path.join(base, "state", f"{date}.json"), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    tickets = []
    for t in st.get("tickets") or []:
        pn = int(t.get("panel") or 1)
        tickets.append({k: t.get(k) for k in ("key", "race_id", "venue", "rno", "bet", "boat", "stake", "deadline", "ev", "at")}
                       | {"panel": pn, "panel_name": names.get(pn, f"投票パネル{pn}")})
    return {"found": True, "date": date, "tickets": tickets, "spent": st.get("spent", 0)}
