#!/usr/bin/env python3
"""Собирает data/steps.js, data/sleep.js и data/scale.js из экспорта Apple Health (export.zip или export.xml).

    python3 tools/build_health.py ~/Downloads/export.zip
"""
import collections, datetime as dt, json, os, sys, zipfile
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAGES = {"AsleepCore": "core", "AsleepDeep": "deep", "AsleepREM": "rem", "AsleepUnspecified": "core", "Awake": "awake"}


def source(path):
    """Открывает export.xml напрямую или внутри zip."""
    if path.endswith(".zip"):
        z = zipfile.ZipFile(path)
        return z.open(next(n for n in z.namelist() if n.endswith("/export.xml") and "cda" not in n))
    return open(path, "rb")


def local(s, tz):
    """Время записи в поясе, где она сделана (HKTimeZone), без смещения."""
    t = dt.datetime.strptime(s, "%Y-%m-%d %H:%M:%S %z")
    return (t.astimezone(ZoneInfo(tz)) if tz else t).replace(tzinfo=None)


def main(path):
    steps = collections.defaultdict(lambda: [0.0, 0.0])  # день -> [часы, телефон]
    active = collections.defaultdict(float)
    basal = collections.defaultdict(float)
    gym = set()
    sleep = []  # (начало, конец, стадия)
    scale = collections.defaultdict(dict)  # день -> {"w": (время, кг), "f": (время, %)}
    for _, e in ET.iterparse(source(path)):
        if e.tag == "Record":
            t, src = e.get("type"), e.get("sourceName") or ""
            if t == "HKQuantityTypeIdentifierStepCount":
                steps[e.get("startDate")[:10]][0 if "Watch" in src else 1] += float(e.get("value"))
            elif t == "HKQuantityTypeIdentifierActiveEnergyBurned":
                active[e.get("startDate")[:10]] += float(e.get("value"))
            elif t == "HKQuantityTypeIdentifierBasalEnergyBurned":
                basal[e.get("startDate")[:10]] += float(e.get("value"))
            elif t in ("HKQuantityTypeIdentifierBodyMass", "HKQuantityTypeIdentifierBodyFatPercentage"):
                k, v = ("w", float(e.get("value"))) if t.endswith("BodyMass") else ("f", float(e.get("value")) * 100)
                day, when = e.get("startDate")[:10], e.get("startDate")
                if k not in scale[day] or when < scale[day][k][0]:  # первое взвешивание за день
                    scale[day][k] = (when, v)
            elif t == "HKCategoryTypeIdentifierSleepAnalysis" and "Watch" in src:
                st = STAGES.get(e.get("value").replace("HKCategoryValueSleepAnalysis", ""))
                if st:
                    tz = next((m.get("value") for m in e.iter("MetadataEntry") if m.get("key") == "HKTimeZone"), None)
                    sleep.append((local(e.get("startDate"), tz), local(e.get("endDate"), tz), st))
            e.clear()
        elif e.tag == "Workout":
            if e.get("workoutActivityType") == "HKWorkoutActivityTypeTraditionalStrengthTraining":
                gym.add(e.get("startDate")[:10])
            e.clear()

    # шаги: если часы надеты — шаги часов, иначе больший из двух источников
    days = sorted(steps)
    d, end, rows = dt.date.fromisoformat(days[0]), dt.date.fromisoformat(days[-1]), []
    while d <= end:
        k = d.isoformat()
        w, p = steps.get(k, [0, 0])
        n = w if basal.get(k, 0) >= 1200 and w >= 500 else max(w, p)
        worn = basal.get(k, 0) >= 1200 and n >= 500
        rows.append([k, round(n), round(active.get(k, 0)), int(worn), int(k in gym)])
        d += dt.timedelta(1)
    write("steps.js", "Apple Health: [дата, шаги, активные ккал, часы надеты весь день 0/1, силовая 0/1]", "STEPS", rows)

    # сон: сегменты с разрывом меньше 90 мин — одна сессия; за утро берём самую длинную (без дневного сна)
    sessions = []
    for a, b, st in sorted(sleep):
        if not sessions or a - sessions[-1]["b"] > dt.timedelta(minutes=90):
            sessions.append({"core": 0, "deep": 0, "rem": 0, "awake": 0, "a": a, "b": b})
        n = sessions[-1]
        n[st] += (b - a).total_seconds() / 60
        n["b"] = max(n["b"], b)
    nights = {}
    for n in sessions:
        n["total"] = n["core"] + n["deep"] + n["rem"]
        k = n["b"].date().isoformat()
        if n["total"] >= 180 and (k not in nights or n["total"] > nights[k]["total"]):
            nights[k] = n
    srows = [[k, round(n["total"]), round(n["deep"]), round(n["rem"]), round(n["awake"]),
              n["a"].strftime("%H:%M"), n["b"].strftime("%H:%M")] for k, n in sorted(nights.items())]
    write("scale.js", "Весы (BodyMass в Здоровье), первое взвешивание за день: [дата, кг, % жира или null]", "SCALE",
          [[k, round(v["w"][1], 1), round(v["f"][1], 1) if "f" in v else None] for k, v in sorted(scale.items()) if "w" in v])
    write("sleep.js", "Apple Watch: [утро, сон мин, глубокий мин, REM мин, пробуждения мин, заснула, проснулась]", "SLEEP", srows)


def write(name, comment, var, rows):
    out = os.path.join(ROOT, "data", name)
    with open(out, "w", encoding="utf-8") as f:
        f.write(f"// Сгенерировано tools/build_health.py. {comment}\n")
        f.write(f"window.{var}=" + json.dumps(rows, ensure_ascii=False, separators=(",", ":")) + ";\n")
    print(f"{len(rows)} строк ({rows[0][0]} — {rows[-1][0]}) -> {out}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(os.path.expanduser(sys.argv[1]))
