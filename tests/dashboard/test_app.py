import asyncio
import time

from smcbot.dashboard.app import DashboardApp, DashboardControls
from smcbot.scheduler.state import BotState


class FakeRepo:
    def fetch_closed_trades(self, limit=500):
        return []


def make_state(mode="paper"):
    state = BotState(mode=mode, started_at=time.time())
    ps = state.pair("btc_idr")
    ps.last_price = 1000000.0
    ps.swing_bias = 1
    ps.status = "jalan"
    state.push_event(
        {
            "ts_utc": "2026-11-30T10:00:00Z",
            "event_type": "STARTUP",
            "level": "INFO",
            "pair": None,
            "payload": {"mode": mode},
        }
    )
    return state


def test_dashboard_renders_and_keys_work():
    aksi = {"pause": 0, "reset": 0, "flatten": 0, "quit": 0}
    controls = DashboardControls(
        on_pause_toggle=lambda: aksi.__setitem__("pause", aksi["pause"] + 1),
        on_kill_reset=lambda: aksi.__setitem__("reset", aksi["reset"] + 1),
        on_flatten=lambda: aksi.__setitem__("flatten", aksi["flatten"] + 1),
        on_quit=lambda: aksi.__setitem__("quit", aksi["quit"] + 1),
    )

    async def scenario():
        app = DashboardApp(make_state(), FakeRepo(), controls)
        async with app.run_test(size=(150, 42)) as pilot:
            assert app.layout_mode == "penuh"
            await pilot.press("p")
            await pilot.press("k")
            await pilot.press("f")
            await pilot.press("f")
            await pilot.press("question_mark")
            assert app.query_one("#bantuan").has_class("tampil")
            await pilot.press("question_mark")
            assert not app.query_one("#bantuan").has_class("tampil")
            await pilot.press("q")

    asyncio.run(scenario())
    assert aksi == {"pause": 1, "reset": 1, "flatten": 1, "quit": 1}


def test_dashboard_adapts_to_narrow_terminal():
    async def scenario():
        app = DashboardApp(make_state(), FakeRepo(), DashboardControls())
        async with app.run_test(size=(60, 24)):
            assert app.layout_mode == "mini"
            akar = app.query_one("#akar")
            assert akar.has_class("mode-mini")

    asyncio.run(scenario())


def test_live_banner_visible_only_in_live():
    async def paper():
        app = DashboardApp(make_state("paper"), FakeRepo(), DashboardControls())
        async with app.run_test(size=(150, 42)):
            assert not app.query_one("#banner-live").has_class("tampil")

    async def live():
        app = DashboardApp(make_state("live"), FakeRepo(), DashboardControls())
        async with app.run_test(size=(150, 42)):
            assert app.query_one("#banner-live").has_class("tampil")

    asyncio.run(paper())
    asyncio.run(live())


def test_log_filter_applied():
    async def scenario():
        state = make_state()
        state.push_event(
            {
                "ts_utc": "2026-11-30T10:01:00Z",
                "event_type": "API_ERROR",
                "level": "ERROR",
                "pair": "btc_idr",
                "payload": {"error": "timeout"},
            }
        )
        app = DashboardApp(state, FakeRepo(), DashboardControls())
        async with app.run_test(size=(150, 42)):
            app.filter_text = "API_ERROR"
            teks = app._render_log().plain
            assert "gangguan API" in teks
            assert "mulai" not in teks

    asyncio.run(scenario())


def test_stats_cache_survives_repo_error():
    class RepoRusak:
        def fetch_closed_trades(self, limit=500):
            raise RuntimeError("db terkunci")

    async def scenario():
        app = DashboardApp(make_state(), RepoRusak(), DashboardControls())
        async with app.run_test(size=(150, 42)):
            app._refresh_stats_cache()
            assert app._stats_cache == {}

    asyncio.run(scenario())


def test_dashboard_tidak_mengimpor_execution():
    from pathlib import Path

    import smcbot.dashboard.app as dash_app
    import smcbot.dashboard.format as dash_format
    import smcbot.dashboard.layout as dash_layout

    for module in (dash_app, dash_format, dash_layout):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "smcbot.execution" not in source
        assert "smcbot.exchange" not in source
