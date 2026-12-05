import time
from collections.abc import Callable
from dataclasses import dataclass

from rich import box
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, Static

from smcbot.dashboard.format import (
    bias_label,
    cocok_filter,
    format_duration,
    format_idr,
    format_log_minimal,
    format_pct,
    format_price,
    format_ratio,
    format_uptime,
    jam_wib_sekarang,
    label_timeframe,
    sparkline_text,
    trade_rows_from_db,
)
from smcbot.dashboard.layout import ALL_MODES, layout_for_width, visible_panels
from smcbot.stats.metrics import compute_trade_stats

HIJAU = "#00ff00"
HIJAU_TEKS = "#00dd00"
HIJAU_REDUP = "#008800"
KUNING = "#ffbb00"
MERAH = "#ff5555"
CYAN = "#00d7ff"
BIRU = "#5599ff"
MAGENTA = "#ff77ff"
PUTIH = "#e8e8e8"
ABU = "#9a9a9a"
ABU_REDUP = "#666666"

def warna_gain(nilai: float | None) -> str:
    if nilai is None:
        return ABU_REDUP
    return HIJAU_TEKS if nilai > 0 else MERAH


WARNA_EVENT = {
    "SIGNAL": f"bold {HIJAU}",
    "ORDER_SENT": CYAN,
    "ORDER_FILLED": f"bold {CYAN}",
    "ORDER_REJECTED": MERAH,
    "SL_SET": KUNING,
    "SL_MOVED": KUNING,
    "TRAIL_ACTIVATED": KUNING,
    "EXIT": f"bold {MAGENTA}",
    "SCAN": BIRU,
    "RECONCILE": BIRU,
    "STARTUP": BIRU,
    "SHUTDOWN": BIRU,
    "CONFIG": BIRU,
    "RISK_BLOCK": MERAH,
    "KILL_SWITCH": f"bold {MERAH}",
}


def warna_pnl(nilai: float | None) -> str:
    if nilai is None:
        return HIJAU_TEKS
    if nilai > 0:
        return f"bold {HIJAU}"
    if nilai < 0:
        return f"bold {MERAH}"
    return PUTIH


def warna_bias(label: str) -> str:
    if label == "naik":
        return HIJAU
    if label == "turun":
        return MERAH
    return ABU_REDUP

HELP_TEXT = """TOMBOL:
  q  berhenti rapi (bot dan dashboard)
  p  pause/lanjut entri baru
  k  reset kill switch ke normal
  f  flatten: tutup semua posisi (tekan dua kali)
  tab  pindah fokus panel
  /  filter log
  ?  tutup/buka bantuan ini"""

FOOTER_TEXT = (
    "Q BERHENTI   P PAUSE ENTRI   K RESET KILL   F FLATTEN   "
    "TAB FOKUS   / FILTER   ? BANTUAN"
)


@dataclass
class DashboardControls:
    on_pause_toggle: Callable[[], None] | None = None
    on_kill_reset: Callable[[], None] | None = None
    on_flatten: Callable[[], None] | None = None
    on_quit: Callable[[], None] | None = None


class DashboardApp(App):
    AUTO_FOCUS = None
    CSS = """
    Screen { background: #000000; }
    Static { background: #000000; color: #00dd00; }
    #banner-live {
        background: red;
        color: white;
        text-style: bold;
        text-align: center;
        height: 1;
        display: none;
    }
    #banner-live.tampil { display: block; }
    #header { height: 4; border: double #00ff00; padding: 0 1; }
    #body { height: 1fr; }
    #kiri { width: 2fr; }
    #watchlist-scroll { border: heavy #008800; height: 3fr; min-height: 6; }
    #posisi-scroll { border: heavy #008800; height: 2fr; min-height: 5; }
    #watchlist { height: auto; padding: 0 1; }
    #posisi { height: auto; padding: 0 1; }
    #samping { width: 1fr; min-width: 40; }
    #statistik { border: heavy #008800; height: 1fr; padding: 0 1; }
    #sparkline { border: heavy #008800; height: 5; padding: 0 1; }
    #log-wrap { border: heavy #008800; height: 12; }
    #log { padding: 0 1; }
    #log-filter {
        display: none;
        height: 1;
        background: #000000;
        color: #00ff00;
        border: none;
    }
    #log-filter.tampil { display: block; }
    #footer { height: 1; color: #00aa00; padding: 0 1; }
    #bantuan {
        display: none;
        layer: atas;
        dock: top;
        margin: 4 8;
        padding: 1 2;
        border: double #ffbb00;
        background: #000000;
        color: #00dd00;
        height: auto;
    }
    #bantuan.tampil { display: block; }
    .mode-sedang #sparkline { display: none; }
    .mode-sempit #sparkline { display: none; }
    .mode-sempit #samping { display: none; }
    .mode-sempit #statistik { display: none; }
    .mode-mini #sparkline { display: none; }
    .mode-mini #samping { display: none; }
    .mode-mini #statistik { display: none; }
    .mode-mini #watchlist-scroll { display: none; }
    .mode-mini #posisi-scroll { display: none; }
    .mode-mini #kiri { display: none; }
    .mode-mini #body { height: auto; }
    .mode-mini #log-wrap { height: 1fr; }
    """

    BINDINGS = [
        ("q", "keluar", "Berhenti"),
        ("p", "pause", "Pause entri"),
        ("k", "reset_kill", "Reset kill"),
        ("f", "flatten", "Flatten"),
        ("tab", "focus_next", "Fokus"),
        ("/", "filter_log", "Filter log"),
        ("?", "bantuan", "Bantuan"),
    ]

    def __init__(self, state, repo, controls: DashboardControls | None = None):
        super().__init__()
        self.state = state
        self.repo = repo
        self.controls = controls or DashboardControls()
        self.filter_text = ""
        self.konfirmasi_flatten = False
        self._stats_cache: dict = {}
        self._stats_tick = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="akar"):
            yield Static("", id="banner-live")
            yield Static("", id="header")
            with Horizontal(id="body"):
                with Vertical(id="kiri"):
                    with VerticalScroll(id="watchlist-scroll"):
                        yield Static("", id="watchlist")
                    with VerticalScroll(id="posisi-scroll"):
                        yield Static("", id="posisi")
                with Vertical(id="samping"):
                    yield Static("", id="statistik")
                    yield Static("", id="sparkline")
            with Vertical(id="log-wrap"):
                yield Input(placeholder="filter log, Enter untuk terapkan", id="log-filter")
                with VerticalScroll(id="log-scroll"):
                    yield Static("", id="log")
            yield Static(FOOTER_TEXT, id="footer")
        yield Static(HELP_TEXT, id="bantuan")

    def on_mount(self) -> None:
        if self.state.mode == "live":
            banner = self.query_one("#banner-live", Static)
            banner.update("MODE LIVE - ORDER NYATA DENGAN DANA NYATA")
            banner.add_class("tampil")
        self._apply_layout(self.size.width)
        self.set_focus(None)
        self.set_interval(1.0, self.refresh_panels)
        self.refresh_panels()

    def on_resize(self, event) -> None:
        self._apply_layout(event.size.width)

    def _apply_layout(self, width: int) -> None:
        mode = layout_for_width(width)
        akar = self.query_one("#akar")
        for m in ALL_MODES:
            akar.remove_class(f"mode-{m}")
        akar.add_class(f"mode-{mode}")
        self.layout_mode = mode

    def refresh_panels(self) -> None:
        panels = visible_panels(getattr(self, "layout_mode", "penuh"))
        self._render_header()
        if "watchlist" in panels:
            self.query_one("#watchlist", Static).update(self._render_watchlist())
        if "posisi" in panels:
            self.query_one("#posisi", Static).update(self._render_posisi())
        if "statistik" in panels:
            self._stats_tick += 1
            if self._stats_tick % 5 == 1:
                self._refresh_stats_cache()
            self.query_one("#statistik", Static).update(self._render_statistik())
        if "sparkline" in panels:
            self.query_one("#sparkline", Static).update(self._render_sparkline())
        self.query_one("#log", Static).update(self._render_log())

    @staticmethod
    def _tabel(judul: str) -> Table:
        return Table(
            title=judul,
            box=box.ASCII_DOUBLE_HEAD,
            expand=True,
            pad_edge=False,
            header_style=f"bold {HIJAU}",
            border_style=HIJAU_REDUP,
            title_style=f"bold {HIJAU}",
            style=HIJAU_TEKS,
        )

    def _render_header(self) -> None:
        s = self.state
        kill = {"none": "NORMAL", "pause_entries": "PAUSE ENTRI", "flatten_all": "FLATTEN"}.get(
            s.kill_state, s.kill_state.upper()
        )
        koneksi = "TERHUBUNG" if s.connected else "PUTUS"
        tfs = {ps.timeframe for ps in s.pairs.values() if ps.timeframe}
        tf_info = f" :: TF {label_timeframe(next(iter(tfs)))}" if len(tfs) == 1 else ""
        line1 = (
            f"SMCBOT :: MODE {s.mode.upper()} :: INDODAX SPOT{tf_info} :: "
            f"{jam_wib_sekarang()} WIB"
        )
        text = Text(line1 + "\n", style=f"bold {HIJAU}")
        label = HIJAU_REDUP
        risks = {ps.risk_pct for ps in s.pairs.values() if ps.risk_pct is not None}
        if not risks:
            risk_str = "-"
        elif len(risks) == 1:
            risk_str = f"{next(iter(risks)):.4g}%"
        else:
            risk_str = f"{min(risks):.4g}-{max(risks):.4g}%"
        for nama, nilai in (
            ("SALDO ", format_idr(s.balance_idr)),
            ("   EKUITAS ", format_idr(s.equity_idr)),
            ("   RISK ", f"{risk_str}/trade"),
            ("   UPTIME ", format_uptime(s.started_at)),
        ):
            text.append(nama, style=label)
            text.append(nilai, style=PUTIH)
        text.append("   KONEKSI ", style=label)
        text.append(koneksi, style=HIJAU if s.connected else f"bold {MERAH}")
        text.append("   KILL SWITCH ", style=label)
        text.append(kill, style=HIJAU if s.kill_state == "none" else f"bold {KUNING}")
        self.query_one("#header", Static).update(text)

    def _render_watchlist(self) -> Table:
        judul = "== WATCHLIST =="
        total = self.state.total_koin_bursa
        if total:
            judul = f"== WATCHLIST {len(self.state.pairs)}/{total} KOIN IDR =="
        table = self._tabel(judul)
        table.add_column("Pair")
        table.add_column("TF")
        table.add_column("Harga", justify="right")
        table.add_column("Swing")
        table.add_column("Internal")
        table.add_column("Status")
        table.add_column("Sinyal")
        table.add_column("Gain%", justify="right")
        table.add_column("VolX", justify="right")
        for pair, ps in sorted(self.state.pairs.items()):
            swing = bias_label(ps.swing_bias)
            internal = bias_label(ps.internal_bias)
            gain = format_pct(ps.pump_gain_pct)
            table.add_row(
                Text(pair, style=f"bold {CYAN}"),
                Text(label_timeframe(ps.timeframe), style=BIRU),
                Text(format_price(ps.last_price), style=PUTIH),
                Text(swing, style=warna_bias(swing)),
                Text(internal, style=warna_bias(internal)),
                Text(ps.status, style=HIJAU_TEKS),
                Text(ps.last_signal or "-", style=MAGENTA if ps.last_signal else ABU_REDUP),
                Text(gain, style=warna_gain(ps.pump_gain_pct)),
                Text(format_ratio(ps.pump_volume_multiple), style=warna_gain(ps.pump_gain_pct)),
            )
        return table

    def _render_posisi(self) -> Table:
        table = self._tabel("== POSISI TERBUKA ==")
        table.add_column("Pair")
        table.add_column("Entry", justify="right")
        table.add_column("SL", justify="right")
        table.add_column("Qty", justify="right")
        table.add_column("PnL", justify="right")
        table.add_column("Trail")
        ada = False
        for pair, ps in sorted(self.state.pairs.items()):
            if ps.position_qty is None or ps.position_entry is None:
                continue
            ada = True
            pnl = None
            if ps.last_price is not None:
                pnl = (ps.last_price - ps.position_entry) * ps.position_qty
            table.add_row(
                Text(pair, style=f"bold {CYAN}"),
                Text(format_price(ps.position_entry), style=PUTIH),
                Text(format_price(ps.position_sl), style=KUNING),
                Text(f"{ps.position_qty:.8g}", style=PUTIH),
                Text(format_idr(pnl), style=warna_pnl(pnl)),
                Text("ya", style=HIJAU) if ps.trailing_active else Text("belum", style=ABU_REDUP),
            )
        if not ada:
            table.add_row(*(Text("-", style=ABU_REDUP) for _ in range(6)))
        return table

    def _refresh_stats_cache(self) -> None:
        try:
            rows = self.repo.fetch_closed_trades(limit=500)
        except Exception:
            return
        trades = trade_rows_from_db(rows)
        equity = [value for _, value in self.state.equity_history]
        self._stats_cache = compute_trade_stats(trades, equity or None)

    def _render_statistik(self) -> Text:
        out = Text("== STATISTIK ==\n", style=f"bold {HIJAU}")
        st = self._stats_cache
        if not st:
            out.append("(belum ada trade selesai)", style=HIJAU_TEKS)
            return out
        baris = [
            ("trade selesai  ", str(st.get("total_trades", 0)), PUTIH),
            ("win rate       ", f"{format_ratio(st.get('win_rate_pct'), 1)}%", PUTIH),
            ("profit factor  ", format_ratio(st.get("profit_factor")), PUTIH),
            ("expectancy R   ", format_ratio(st.get("expectancy_r")), PUTIH),
            ("max drawdown   ", f"{format_ratio(st.get('max_drawdown_pct'))}%", KUNING),
            (
                "total PnL      ",
                format_idr(st.get("total_pnl")),
                warna_pnl(st.get("total_pnl")),
            ),
            ("durasi rerata  ", format_duration(st.get("avg_duration_sec")), PUTIH),
        ]
        for nama, nilai, warna in baris:
            out.append(nama, style=HIJAU_REDUP)
            out.append(nilai + "\n", style=warna)
        per_pair = st.get("pnl_per_pair") or {}
        for pair, pnl in sorted(per_pair.items()):
            out.append(f"  {pair} ", style=CYAN)
            out.append(format_idr(pnl) + "\n", style=warna_pnl(pnl))
        out.remove_suffix("\n")
        return out

    def _render_sparkline(self) -> Text:
        values = [value for _, value in self.state.equity_history]
        if not values:
            out = Text("== EKUITAS ==\n", style=f"bold {HIJAU}")
            out.append("(belum ada data)", style=HIJAU_TEKS)
            return out
        delta = values[-1] - values[0]
        pct = (delta / values[0] * 100) if values[0] else 0.0
        out = Text(f"== EKUITAS {format_pct(pct)} ==\n", style=f"bold {HIJAU}")
        out.append(sparkline_text(values, width=40), style=HIJAU)
        return out

    def _render_log(self) -> Text:
        lines = []
        for record in list(self.state.recent_events)[-200:]:
            waktu, pair, label, isi = format_log_minimal(record)
            teks_baris = f"{waktu} {pair} {label} {isi}"
            if not cocok_filter(record, teks_baris, self.filter_text):
                continue
            lines.append(
                (waktu, pair, label, isi, record.get("level", "INFO"),
                 str(record.get("event_type", "")))
            )
        out = Text()
        for waktu, pair, label, isi, level, tipe in lines[-100:]:
            gaya = {
                "ERROR": f"bold {MERAH}",
                "WARNING": f"bold {KUNING}",
                "DEBUG": ABU_REDUP,
            }.get(level)
            if gaya is None:
                gaya = WARNA_EVENT.get(tipe, HIJAU_TEKS)
            out.append(f"{waktu}  ", style=ABU_REDUP)
            if pair:
                out.append(f"{pair:14}", style=CYAN)
            else:
                out.append(" " * 14)
            out.append(f"{label:16}", style=gaya)
            if isi:
                out.append(isi, style=ABU)
            out.append("\n")
        if not lines:
            out.append(
                "(log kosong" + (" untuk filter ini" if self.filter_text else "") + ")",
                style=HIJAU_REDUP,
            )
        return out

    def action_keluar(self) -> None:
        if self.controls.on_quit is not None:
            self.controls.on_quit()
        self.exit()

    def action_pause(self) -> None:
        if self.controls.on_pause_toggle is not None:
            self.controls.on_pause_toggle()
        self.refresh_panels()

    def action_reset_kill(self) -> None:
        if self.controls.on_kill_reset is not None:
            self.controls.on_kill_reset()
        self.refresh_panels()

    def action_flatten(self) -> None:
        if not self.konfirmasi_flatten:
            self.konfirmasi_flatten = True
            self.notify(
                "Tekan f sekali lagi dalam 5 detik untuk menutup SEMUA posisi",
                severity="warning",
            )
            self.set_timer(5.0, self._reset_konfirmasi)
            return
        self.konfirmasi_flatten = False
        if self.controls.on_flatten is not None:
            self.controls.on_flatten()
        self.refresh_panels()

    def _reset_konfirmasi(self) -> None:
        self.konfirmasi_flatten = False

    def action_filter_log(self) -> None:
        kolom = self.query_one("#log-filter", Input)
        kolom.add_class("tampil")
        kolom.focus()

    def action_bantuan(self) -> None:
        self.query_one("#bantuan", Static).toggle_class("tampil")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "log-filter":
            self.filter_text = event.value.strip()
            if not self.filter_text:
                event.input.remove_class("tampil")
            self.set_focus(None)
            self.refresh_panels()

    def now(self) -> float:
        return time.time()
