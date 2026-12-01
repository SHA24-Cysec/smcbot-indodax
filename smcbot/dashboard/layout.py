MODE_PENUH = "penuh"
MODE_SEDANG = "sedang"
MODE_SEMPIT = "sempit"
MODE_MINI = "mini"

ALL_MODES = (MODE_PENUH, MODE_SEDANG, MODE_SEMPIT, MODE_MINI)

PANELS = ("header", "watchlist", "posisi", "log", "statistik", "sparkline")


def layout_for_width(width: int) -> str:
    if width >= 140:
        return MODE_PENUH
    if width >= 100:
        return MODE_SEDANG
    if width >= 70:
        return MODE_SEMPIT
    return MODE_MINI


def visible_panels(mode: str) -> set[str]:
    if mode == MODE_PENUH:
        return {"header", "watchlist", "posisi", "log", "statistik", "sparkline"}
    if mode == MODE_SEDANG:
        return {"header", "watchlist", "posisi", "log", "statistik"}
    if mode == MODE_SEMPIT:
        return {"header", "watchlist", "posisi", "log"}
    return {"header", "log"}
