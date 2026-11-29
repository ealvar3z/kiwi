"""Schedule matching, background data loading, and the terminal world map."""

import calendar
import re
from datetime import timedelta
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

DATA = Path(__file__).with_name("map_data")
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
WEEKDAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


def site_key(country, code):
    if code.startswith("/"):
        key = code[1:]
        return key if re.fullmatch(r"[A-Z]{1,3}(?:-[a-zA-Z]{1,3})?", key) else None
    if not re.fullmatch(r"[A-Z]{1,3}", country):
        return None
    return f"{country}-{code}" if code else country


def matches_day(rule, day):
    weekday = day.weekday()
    if not rule:
        return True
    if re.fullmatch(r"[1-7]+", rule):
        return str(weekday + 1) in rule
    if re.fullmatch(r"(?:Mo|Tu|We|Th|Fr|Sa|Su)(?:,?(?:Mo|Tu|We|Th|Fr|Sa|Su))*", rule):
        return WEEKDAYS[weekday] in rule
    start, _, end = rule.partition("-")
    if start in WEEKDAYS and end in WEEKDAYS:
        first, last = WEEKDAYS.index(start), WEEKDAYS.index(end)
        return (weekday - first) % 7 <= (last - first) % 7
    match = re.fullmatch(r"([1-5])\.?(Mo|Tu|We|Th|Fr|Sa|Su)", rule)
    if match:
        return WEEKDAYS[weekday] == match[2] and (day.day - 1) // 7 + 1 == int(match[1])
    match = re.fullmatch(r"Last([1-7]|Mo|Tu|We|Th|Fr|Sa|Su)", rule)
    if match:
        return match[1] in (str(weekday + 1), WEEKDAYS[weekday]) and (
            day.day + 7 > calendar.monthrange(day.year, day.month)[1]
        )
    match = re.fullmatch(r"(\d{1,2})([A-Z][a-z]{2})", rule)
    return bool(
        match and match[2] == MONTHS[day.month - 1] and int(match[1]) == day.day
    )


def month_day(value):
    match = re.fullmatch(r"(\d{2})(\d{2})(?:\[\d{4}\])?", value)
    if match:
        day, month = map(int, match.groups())
        if 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2000, month)[1]:
            return month, day
    return None


def scheduled_now(broadcast, now):
    start, end = broadcast.minutes
    minute = now.hour * 60 + now.minute
    day = now.date()
    if end < start and minute < end:
        day -= timedelta(days=1)
    elif not start <= minute < (1440 if end < start else end):
        return False
    if broadcast.partial:
        first, last = map(month_day, broadcast.dates)
        if first is None or last is None:
            return False
        today = day.month, day.day
        if not (
            first <= today <= last if first <= last else today >= first or today <= last
        ):
            return False
    return matches_day(broadcast.days, day)


def project(point, width, height):
    lat, lon = point
    return min(height - 1, int((90 - lat) * height / 180)), min(
        width - 1, int((lon + 180) * width / 360)
    )


def map_size(rows, columns):
    if rows < 17 or columns < 60:
        return None
    height = min(rows - 8, (columns - 1) // 4)
    return height * 4, height


def render(
    land, width, height, receivers, transmitters, selected_receiver, selected_site
):
    cells = [
        [
            land[int((y + 0.5) * len(land) / height)][
                int((x + 0.5) * len(land[0]) / width)
            ].replace("-", " ")
            for x in range(width)
        ]
        for y in range(height)
    ]
    for points, mark in ((receivers, "r"), (transmitters, "t")):
        for y, x in {project(point, width, height) for point in points}:
            cells[y][x] = "+" if cells[y][x] == "r" and mark == "t" else mark
    for point, mark in ((selected_receiver, "R"), (selected_site, "T")):
        if point is not None:
            y, x = project(point, width, height)
            cells[y][x] = "*" if cells[y][x] == "R" else mark
    return ["".join(row) for row in cells]


class WorldMap:
    def __init__(self, receiver_loader, schedule_loader):
        self.land = (DATA / "land.txt").read_text().splitlines()
        self.sites = {}
        for line in (DATA / "sites.tsv").read_text().splitlines():
            key, lat, lon = line.split("\t")
            self.sites[key] = float(lat), float(lon)
        self.loaders = {"Receivers": receiver_loader, "Schedule": schedule_loader}
        self.results = SimpleQueue()
        self.pending = set()
        self.errors = {}
        self.data = {}
        self.season = None
        self.requested_season = None
        self.projection_key = None
        self.visible_sites = set()

    def refresh(self, season, *, all_layers=False):
        if all_layers:
            self.start("Receivers")
        if self.start("Schedule", season):
            self.requested_season = season

    def start(self, layer, season=None):
        if layer in self.pending:
            return False
        self.pending.add(layer)

        def load():
            try:
                loader = self.loaders[layer]
                value = loader(season) if season is not None else loader()
            except (OSError, ValueError) as error:
                self.results.put((layer, season, None, str(error)))
            else:
                self.results.put((layer, season, value, None))

        Thread(target=load, daemon=True).start()
        return True

    def update(self, season):
        while True:
            try:
                layer, version, value, error = self.results.get_nowait()
            except Empty:
                break
            self.pending.remove(layer)
            if error:
                self.errors[layer] = error
            else:
                self.errors.pop(layer, None)
                self.data[layer] = value
                if layer == "Schedule":
                    self.season = version
                    self.projection_key = None
        if self.requested_season != season:
            self.refresh(season)

    def on_air(self, now, season):
        key = now.replace(second=0, microsecond=0), season
        if key != self.projection_key:
            self.visible_sites = set()
            if self.season == season:
                self.visible_sites = {
                    self.sites[broadcast.site]
                    for broadcast in self.data.get("Schedule", ())
                    if broadcast.site in self.sites and scheduled_now(broadcast, now)
                }
            self.projection_key = key
        return self.visible_sites

    def status(self, season):
        for layer in self.loaders:
            if layer in self.pending:
                yield f"{layer}: loading"
            elif layer in self.errors:
                stale = layer in self.data and (
                    layer != "Schedule" or self.season == season
                )
                yield f"{layer}: {'stale' if stale else 'unavailable'}"
