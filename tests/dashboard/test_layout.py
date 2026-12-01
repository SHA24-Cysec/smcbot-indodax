from smcbot.dashboard.layout import (
    MODE_MINI,
    MODE_PENUH,
    MODE_SEDANG,
    MODE_SEMPIT,
    layout_for_width,
    visible_panels,
)


def test_breakpoints():
    assert layout_for_width(220) == MODE_PENUH
    assert layout_for_width(140) == MODE_PENUH
    assert layout_for_width(139) == MODE_SEDANG
    assert layout_for_width(100) == MODE_SEDANG
    assert layout_for_width(99) == MODE_SEMPIT
    assert layout_for_width(70) == MODE_SEMPIT
    assert layout_for_width(69) == MODE_MINI
    assert layout_for_width(20) == MODE_MINI


def test_visible_panels_shrink_monotonically():
    penuh = visible_panels(MODE_PENUH)
    sedang = visible_panels(MODE_SEDANG)
    sempit = visible_panels(MODE_SEMPIT)
    mini = visible_panels(MODE_MINI)
    assert mini <= sempit <= sedang <= penuh
    assert "header" in mini and "log" in mini
    assert "sparkline" in penuh
    assert "statistik" not in sempit
