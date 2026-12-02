"""Byte counters shared by download providers and the updater UI."""
from dataclasses import dataclass
from math import floor

from updater_i18n import tr


@dataclass(frozen=True)
class DownloadProgress:
    received: int | None
    total: int | None = None
    estimated: bool = False

    @property
    def percent(self):
        if self.received is not None and self.total is not None and self.total > 0:
            return min(100, self.received * 100 / self.total)
        return None

    def display(self):
        label = tr("모드 파일을 내려받는 중…")
        if self.percent is None:
            return tr("{0} · {1} / 전체 크기 확인 불가", label, format_size(self.received))
        marker = "≈" if self.estimated else ""
        percent = floor(self.percent * 10) / 10
        return tr("{0} · {1}% · {2} / {3}", label, f"{percent:.1f}".removesuffix(".0"),
                  marker + format_size(self.received), marker + format_size(self.total))


def format_size(size):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024 or unit == "GiB":
            return f"{size:.0f} B" if unit == "B" else f"{size:.2f} {unit}"
        size /= 1024
