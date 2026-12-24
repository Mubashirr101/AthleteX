"""Invented data for the public demo.

Everything here is generated from fixed random seeds and round textbook values.
None of it comes from anyone's records, and nothing here connects to a database.

SampleData.table() returns the same columns as the real tables, so the app
treats both the same way. SampleData also stands in for the storage client.
"""
import json
import math
from datetime import date, datetime, time, timedelta

import numpy as np
import pandas as pd

DAYS = 90
OFFSET = "UTC+0000"
# Home only counts steps from this source.
STEP_SOURCE = "VfS0qUERdZ"

WORKOUT_HOUR = 18
WALK_HOUR = 7
WALK_MINUTES = 30

INBUILT_EXERCISES = {
    1: "Bench Press", 2: "Triceps Extension", 3: "Lat Pulldown",
    4: "Biceps Curl", 5: "Squat", 6: "Shoulder Press",
}
# weekday: (custom_id, routine name, exercises)
ROUTINES = {
    0: ("sample-chest", "Chest & Triceps", [1, 2]),
    2: ("sample-back", "Back & Biceps", [3, 4]),
    4: ("sample-legs", "Legs & Shoulders", [5, 6]),
}
# (activity type, minutes): 10 warm-up, 20 exercise, 40 break, 50 cool-down
WORKOUT_PLAN = [(10, 5), (20, 15), (40, 2), (20, 15), (50, 5)]

# Loop around the Central Park reservoir in New York, a public running track.
ROUTE_CENTRE = (40.7857, -73.9625)
ROUTE_RADIUS = (0.0030, 0.0043)


def _rng(day, kind):
    return np.random.default_rng([day.toordinal(), *kind.encode()])


def _at(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute))


def _epoch_ms(moment):
    return int((moment - datetime(1970, 1, 1)).total_seconds() * 1000)


def _minutes(kind, day):
    """One invented value for each minute of a day."""
    rng = _rng(day, kind)
    minute = np.arange(1440)
    awake = (minute >= 7 * 60) & (minute < 23 * 60)
    drift = np.repeat(rng.normal(0, 1, 48), 30)
    if kind == "hr":
        values = np.where(awake, 75, 58) + 4 * drift + rng.normal(0, 2, 1440)
        walk = slice(WALK_HOUR * 60, WALK_HOUR * 60 + WALK_MINUTES)
        values[walk] = 105 + rng.normal(0, 4, WALK_MINUTES)
        if day.weekday() in ROUTINES:
            length = sum(minutes for _, minutes in WORKOUT_PLAN)
            start = WORKOUT_HOUR * 60
            effort = 25 * np.sin(np.linspace(0, math.pi, length))
            values[start:start + length] = 110 + effort + rng.normal(0, 4, length)
        return np.clip(values, 48, 170).round()
    if kind == "stress":
        values = np.where(awake, 35, 15) + 10 * drift + rng.normal(0, 4, 1440)
        return np.clip(values, 1, 95).round()
    if kind == "spo2":
        return np.clip(97 + 0.5 * drift + rng.normal(0, 0.7, 1440), 93, 100).round()
    raise KeyError(kind)


class SampleData:
    def __init__(self, today: date):
        self.days = [today - timedelta(days=n) for n in range(DAYS - 1, -1, -1)]
        self.last_workout_day = max(d for d in self.days if d.weekday() in ROUTINES)

    def session_defaults(self):
        """Open each page on a date that has something to show."""
        today = self.days[-1]
        defaults = {f"{m}_date_filter": today for m in ("stress", "hr", "spo2", "steps")}
        defaults.update({f"{m}_time_filter": time(10, 0) for m in ("stress", "hr", "spo2")})
        defaults["indoor_activity_date"] = self.last_workout_day
        defaults["outdoor_activity_date_filter"] = today
        defaults["outdoor_activity_file_type"] = "TCX"
        return defaults

    # ---------- tables ----------
    def table(self, name, columns):
        builders = {
            "stress": self._stress,
            "tracker_heart_rate": self._heart_rate,
            "tracker_oxygen_saturation": self._spo2,
            "tracker_pedometer_step_count": self._steps,
            "step_daily_trend": self._daily_steps,
            "calories_burned_details": self._calories,
            "exercise": self._exercise,
            "exercise_routine": self._routines,
            "exercise_custom_exercise": self._custom_exercises,
            "inbuilt_exercises": self._inbuilt_exercises,
            "food_intake": self._food,
            "sleep": self._sleep,
        }
        return pd.DataFrame(builders[name](), columns=columns)

    def _hourly(self, kind):
        for day in self.days:
            hours = _minutes(kind, day).reshape(24, 60)
            for hour, values in enumerate(hours):
                yield _at(day, hour), values, f"{kind}_{day:%Y%m%d}_{hour * 60}_60"

    def _stress(self):
        return [{"start_time": start, "score": v.mean().round(), "min": v.min(), "max": v.max(),
                 "time_offset": OFFSET, "binning_data": file}
                for start, v, file in self._hourly("stress")]

    def _heart_rate(self):
        return [{"heart_rate_start_time": start, "heart_rate_heart_rate": v.mean().round(),
                 "heart_rate_min": v.min(), "heart_rate_max": v.max(),
                 "heart_rate_time_offset": OFFSET, "heart_rate_heart_beat_count": int(v.sum()),
                 "heart_rate_deviceuuid": "sample", "heart_rate_binning_data": file}
                for start, v, file in self._hourly("hr")]

    def _spo2(self):
        return [{"oxygen_saturation_start_time": start, "oxygen_saturation_spo2": v.mean().round(),
                 "oxygen_saturation_heart_rate": 60, "oxygen_saturation_time_offset": OFFSET,
                 "oxygen_saturation_binning": file}
                for start, v, file in self._hourly("spo2")]

    def _steps(self):
        rows = []
        for day in self.days:
            rng = _rng(day, "steps")
            for quarter in range(7 * 4, 22 * 4):
                walking = quarter // 4 == WALK_HOUR and quarter % 4 < WALK_MINUTES // 15
                count = int(rng.integers(1400, 1700) if walking else rng.gamma(1.2, 90))
                run = int(count * 0.1) if walking else 0
                rows.append({
                    "step_count_start_time": _at(day, quarter // 4, quarter % 4 * 15),
                    "step_count_count": count, "run_step": run, "walk_step": count - run,
                    "step_count_speed": round(rng.uniform(1.0, 1.6), 2),
                    "step_count_distance": round(count * 0.75, 1),
                    "step_count_calorie": round(count * 0.04, 1),
                    "step_count_time_offset": OFFSET,
                })
        return rows

    def _daily_steps(self):
        steps = pd.DataFrame(self._steps())
        rows = []
        for day, group in steps.groupby(steps["step_count_start_time"].dt.date):
            rows.append({
                "create_time": _at(day, 0), "day_time": _epoch_ms(_at(day, 0)),
                "count": int(group["step_count_count"].sum()),
                "speed": group["step_count_speed"].mean(),
                "distance": group["step_count_distance"].sum(),
                "calorie": group["step_count_calorie"].sum(),
                "deviceuuid": STEP_SOURCE, "binning_data": "",
            })
        return rows

    def _calories(self):
        rows = []
        for day in self.days:
            rng = _rng(day, "calories")
            rows.append({
                "calories_burned_day_time": _epoch_ms(_at(day, 0)),
                "calories_burned_create_time": _at(day, 0),
                "active_calories_goal": 500,
                "total_exercise_calories": 280 if day.weekday() in ROUTINES else 120,
                "calories_burned_tef_calorie": int(rng.integers(150, 200)),
                "calories_burned_active_time": int(rng.integers(50, 110)) * 60_000,
                "calories_burned_rest_calorie": 1600,
                "calories_burned_active_calorie": int(rng.integers(350, 650)),
                "extra_data": "",
            })
        return rows

    def _exercise(self):
        rows = []
        for day in self.days:
            if day.weekday() not in ROUTINES:
                continue
            custom_id, _, exercises = ROUTINES[day.weekday()]
            remaining = iter(exercises)
            heart_rate = _minutes("hr", day)
            start = WORKOUT_HOUR * 60
            for activity_type, minutes in WORKOUT_PLAN:
                values = heart_rate[start:start + minutes]
                is_exercise = activity_type == 20
                rows.append({
                    "exercise_start_time": _at(day, start // 60, start % 60),
                    "live_data_internal": "",
                    "routine_datauuid": f"routine-{custom_id}",
                    "custom_id": None,
                    "exercise_duration": minutes * 60_000,
                    "exercise_calorie": float(minutes * 7),
                    "exercise_max_heart_rate": values.max(),
                    "exercise_min_heart_rate": values.min(),
                    "exercise_mean_heart_rate": values.mean(),
                    "activity_type": activity_type,
                    "exercise_exercise_type": next(remaining) if is_exercise else 0,
                    "exercise_count": 36 if is_exercise else None,
                    "exercise_time_offset": OFFSET,
                    "exercise_live_data": f"hr_{day:%Y%m%d}_{start}_{minutes}",
                })
                start += minutes
        return rows

    def _routines(self):
        return [{"datauuid": f"routine-{custom_id}", "custom_id": custom_id,
                 "total_calorie": 280, "activities": ""}
                for custom_id, _, _ in ROUTINES.values()]

    def _custom_exercises(self):
        return [{"custom_name": name, "datauuid": f"custom-{custom_id}", "custom_id": custom_id,
                 "custom_type": 0, "preference": ""}
                for custom_id, name, _ in ROUTINES.values()]

    def _inbuilt_exercises(self):
        return [{"exercise_type": key, "exercise_name": name}
                for key, name in INBUILT_EXERCISES.items()]

    def _food(self):
        meals = [(8, "Porridge", 400), (13, "Rice and lentils", 650), (20, "Vegetable curry", 600)]
        rows = []
        for day in self.days:
            rng = _rng(day, "food")
            for number, (hour, name, calories) in enumerate(meals):
                rows.append({
                    "create_time": _at(day, hour), "name": name, "meal_type": number,
                    "calorie": calories + int(rng.integers(-80, 81)), "time_offset": OFFSET,
                    "food_info_id": f"sample-{number}", "datauuid": f"sample-{day}-{number}",
                })
        return rows

    def _sleep(self):
        rows = []
        for day in self.days:
            rng = _rng(day, "sleep")
            start = _at(day, 0) - timedelta(minutes=int(rng.integers(20, 90)))
            rows.append({"sleep_start_time": start,
                         "sleep_end_time": start + timedelta(minutes=int(rng.integers(400, 500))),
                         "sleep_time_offset": OFFSET})
        return rows

    # ---------- storage client stand-in ----------
    @property
    def storage(self):
        return self

    def from_(self, bucket):
        return _SampleBucket(bucket, self.days)


class _SampleBucket:
    def __init__(self, bucket, days):
        self.bucket = bucket
        self.days = days

    def list(self, folder, options):
        if self.bucket != "healthsync-bucket":
            return []
        names = [{"name": f"WALKING-{day:%d.%m.%Y}-sample.tcx"} for day in self.days]
        return names[options["offset"]:options["offset"] + options["limit"]]

    def download(self, path):
        name = path.rsplit("/", 1)[-1]
        if self.bucket == "healthsync-bucket":
            return _walk_tcx(datetime.strptime(name.split("-")[1], "%d.%m.%Y").date())
        if self.bucket == "json-bucket":
            return _minute_file(name)
        raise FileNotFoundError(f"No sample file for {path}")


def _minute_file(name):
    kind, day, start, length = name.split("_")
    day = datetime.strptime(day, "%Y%m%d").date()
    start, length = int(start), int(length)
    value = {"hr": "heart_rate", "stress": "score", "spo2": "spo2"}[kind]
    spread = {"hr": 3, "stress": 4, "spo2": 1}[kind]
    ceiling = 100 if kind == "spo2" else 200
    midnight = _epoch_ms(_at(day, 0))
    readings = _minutes(kind, day)[start:start + length]
    return json.dumps([{
        "start_time": midnight + (start + n) * 60_000,
        "end_time": midnight + (start + n + 1) * 60_000 - 1,
        value: float(reading),
        f"{value}_min": float(reading - spread),
        f"{value}_max": float(min(reading + spread, ceiling)),
    } for n, reading in enumerate(readings)]).encode()


def _walk_tcx(day):
    first = WALK_HOUR * 60
    heart_rate = _minutes("hr", day)[first:first + WALK_MINUTES]
    points = []
    for n in range(WALK_MINUTES * 4 + 1):
        angle = 2 * math.pi * n / (WALK_MINUTES * 4)
        moment = _at(day, WALK_HOUR) + timedelta(seconds=15 * n)
        bpm = int(heart_rate[min(n // 4, WALK_MINUTES - 1)])
        points.append(
            f"<Trackpoint><Time>{moment.isoformat()}Z</Time><Position>"
            f"<LatitudeDegrees>{ROUTE_CENTRE[0] + ROUTE_RADIUS[0] * math.sin(angle):.6f}</LatitudeDegrees>"
            f"<LongitudeDegrees>{ROUTE_CENTRE[1] + ROUTE_RADIUS[1] * math.cos(angle):.6f}</LongitudeDegrees>"
            f"</Position><AltitudeMeters>{35 + 3 * math.sin(2 * angle):.1f}</AltitudeMeters>"
            f"<HeartRateBpm><Value>{bpm}</Value></HeartRateBpm></Trackpoint>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<TrainingCenterDatabase xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">'
        '<Activities><Activity Sport="Other"><Lap><Track>'
        + "".join(points) +
        "</Track></Lap></Activity></Activities></TrainingCenterDatabase>").encode()
