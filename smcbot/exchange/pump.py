import math
import re
from dataclasses import dataclass, field

from smcbot.exchange.pairs import PairRegistry
from smcbot.settings.schema import PAIR_PATTERN, ScannerSettings

POLA_PAIR = re.compile(PAIR_PATTERN)
MENIT_PER_HARI = 1440.0


def angka_valid(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def harga_valid(value: object) -> float | None:
    number = angka_valid(value)
    if number is None or number <= 0:
        return None
    return number


def normalisasi_pair_id(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    pair = raw.strip().lower()
    if not pair:
        return None
    if "_" not in pair and pair.endswith("idr"):
        pair = f"{pair[:-3]}_idr"
    if POLA_PAIR.fullmatch(pair) is None:
        return None
    return pair


@dataclass(frozen=True)
class SamplePair:
    last: float
    vol_idr: float


@dataclass(frozen=True)
class Snapshot:
    waktu: float
    last: float
    vol_idr: float


@dataclass(frozen=True)
class MetrikPump:
    pair: str
    last: float
    gain_window_pct: float
    volume_multiple: float | None
    vol_idr_24h: float
    gain_24h_pct: float | None


@dataclass(frozen=True)
class HasilScan:
    terdeteksi: list[MetrikPump] = field(default_factory=list)
    dilepas: list[tuple[str, str]] = field(default_factory=list)
    dipertahankan: dict[str, MetrikPump] = field(default_factory=dict)
    dilewati: list[dict] = field(default_factory=list)
    warmup: bool = True
    warmup_event_baru: bool = False
    gain_24h_tidak_tersedia: int = 0


def sanitasi_summaries(
    tickers: object, prices_24h: object
) -> tuple[dict[str, SamplePair], dict[str, float], list[dict]]:
    samples: dict[str, SamplePair] = {}
    dilewati: list[dict] = []
    if not isinstance(tickers, dict):
        return samples, {}, [{"pair": None, "alasan": "tickers_bukan_mapping"}]
    for pair_id, ticker in tickers.items():
        pair = normalisasi_pair_id(pair_id)
        if pair is None:
            dilewati.append({"pair": str(pair_id)[:32], "alasan": "pair_tidak_sesuai_pola"})
            continue
        if not isinstance(ticker, dict):
            dilewati.append({"pair": pair, "alasan": "ticker_bukan_mapping"})
            continue
        last = harga_valid(ticker.get("last"))
        vol = angka_valid(ticker.get("vol_idr"))
        if last is None or vol is None:
            dilewati.append({"pair": pair, "alasan": "last_atau_vol_idr_tidak_valid"})
            continue
        samples[pair] = SamplePair(last=last, vol_idr=vol)
    return samples, normalisasi_prices_24h(prices_24h), dilewati


def normalisasi_prices_24h(prices: object) -> dict[str, float]:
    out: dict[str, float] = {}
    if not isinstance(prices, dict):
        return out
    for raw_pair, raw_harga in prices.items():
        pair = normalisasi_pair_id(raw_pair)
        if pair is None:
            continue
        harga = harga_valid(raw_harga)
        if harga is None:
            continue
        out[pair] = harga
    return out


class PumpDetector:
    def __init__(self, scanner: ScannerSettings):
        self._scanner = scanner
        self._snapshots: dict[str, list[Snapshot]] = {}
        self._cooldown_sampai: dict[str, float] = {}
        self._hitung_lemah: dict[str, int] = {}
        self._mulai: float | None = None
        self._warmup_dicatat = False

    @property
    def jendela_detik(self) -> float:
        return self._scanner.pump_window_minutes * 60.0

    def _margin_detik(self) -> float:
        return 2.0 * self._scanner.scan_interval_seconds

    def _catat(self, now: float, samples: dict[str, SamplePair]) -> None:
        if self._mulai is None:
            self._mulai = now
        batas = now - self.jendela_detik - self._margin_detik()
        for pair, sample in samples.items():
            riwayat = self._snapshots.setdefault(pair, [])
            riwayat.append(Snapshot(waktu=now, last=sample.last, vol_idr=sample.vol_idr))
            idx = 0
            while idx < len(riwayat) and riwayat[idx].waktu < batas:
                idx += 1
            if idx:
                del riwayat[:idx]
        for pair in [p for p, r in self._snapshots.items() if not r]:
            self._snapshots.pop(pair, None)

    def _acuan(self, pair: str, now: float) -> Snapshot | None:
        riwayat = self._snapshots.get(pair)
        if not riwayat:
            return None
        target = now - self.jendela_detik
        terbaik: Snapshot | None = None
        selisih_terbaik = math.inf
        for snap in riwayat:
            if snap.waktu > now:
                continue
            selisih = abs(snap.waktu - target)
            if selisih < selisih_terbaik:
                terbaik = snap
                selisih_terbaik = selisih
        if terbaik is None or selisih_terbaik > self._scanner.scan_interval_seconds:
            return None
        return terbaik

    def _metrik(
        self,
        pair: str,
        sample: SamplePair,
        acuan: Snapshot,
        prices_24h: dict[str, float],
    ) -> tuple[MetrikPump | None, bool]:
        if acuan.last <= 0:
            return None, False
        gain_window = (sample.last / acuan.last - 1.0) * 100.0
        volume_jendela = max(0.0, sample.vol_idr - acuan.vol_idr)
        laju_acuan = sample.vol_idr * self._scanner.pump_window_minutes / MENIT_PER_HARI
        if laju_acuan <= 0:
            return None, False
        volume_multiple = volume_jendela / laju_acuan
        harga_24j = prices_24h.get(pair)
        gain_24h: float | None = None
        if harga_24j is not None and harga_24j > 0:
            gain_24h = (sample.last / harga_24j - 1.0) * 100.0
        if not all(
            math.isfinite(nilai) for nilai in (gain_window, volume_multiple, sample.last)
        ):
            return None, False
        if gain_24h is not None and not math.isfinite(gain_24h):
            gain_24h = None
        return (
            MetrikPump(
                pair=pair,
                last=sample.last,
                gain_window_pct=gain_window,
                volume_multiple=volume_multiple,
                vol_idr_24h=sample.vol_idr,
                gain_24h_pct=gain_24h,
            ),
            gain_24h is None,
        )

    def _layak_universum(self, pair: str, sample: SamplePair, registry: PairRegistry) -> bool:
        scanner = self._scanner
        if pair in scanner.exclude_pairs:
            return False
        try:
            info = registry.get(pair)
        except Exception:
            return False
        if info.base_currency != "idr":
            return False
        if info.is_maintenance or info.is_market_suspended:
            return False
        if info.traded_currency.lower() in scanner.exclude_coins:
            return False
        return sample.vol_idr >= scanner.min_volume_idr_24h

    def scan(
        self,
        now: float,
        tickers: object,
        prices_24h: object,
        registry: PairRegistry,
        dipantau: set[str],
        terlindungi: set[str],
    ) -> HasilScan:
        samples, prices, dilewati = sanitasi_summaries(tickers, prices_24h)
        self._catat(now, samples)
        scanner = self._scanner
        self._cooldown_sampai = {
            pair: sampai for pair, sampai in self._cooldown_sampai.items() if sampai > now
        }
        warmup = self._mulai is None or now - self._mulai < self.jendela_detik
        event_baru = warmup and not self._warmup_dicatat
        if warmup:
            self._warmup_dicatat = True
            return HasilScan(dilewati=dilewati, warmup=True, warmup_event_baru=event_baru)

        ambang_lepas = scanner.pump_min_gain_pct / 2.0
        terdeteksi: list[MetrikPump] = []
        dipertahankan: dict[str, MetrikPump] = {}
        jumlah_tanpa_24h = 0
        for pair, sample in samples.items():
            if not self._layak_universum(pair, sample, registry):
                continue
            if pair in self._cooldown_sampai:
                continue
            acuan = self._acuan(pair, now)
            if acuan is None:
                continue
            metrik, tanpa_24h = self._metrik(pair, sample, acuan, prices)
            if metrik is None:
                continue
            jumlah_tanpa_24h += int(tanpa_24h)
            if metrik.gain_window_pct < ambang_lepas:
                continue
            if pair in dipantau:
                dipertahankan[pair] = metrik
                self._hitung_lemah[pair] = 0
                continue
            if metrik.gain_window_pct < scanner.pump_min_gain_pct:
                continue
            if metrik.volume_multiple < scanner.pump_min_volume_multiple:
                continue
            if (
                metrik.gain_24h_pct is not None
                and metrik.gain_24h_pct > scanner.pump_max_gain_24h_pct
            ):
                continue
            terdeteksi.append(metrik)

        dilepas: list[tuple[str, str]] = []
        cooldown_detik = scanner.pump_cooldown_minutes * 60.0
        for pair in sorted(dipantau):
            if pair in terlindungi:
                continue
            sample = samples.get(pair)
            acuan = self._acuan(pair, now)
            if sample is None or acuan is None:
                continue
            metrik, _ = self._metrik(pair, sample, acuan, prices)
            if metrik is None:
                continue
            if metrik.gain_window_pct < ambang_lepas:
                hitung = self._hitung_lemah.get(pair, 0) + 1
                self._hitung_lemah[pair] = hitung
                if hitung >= scanner.pump_release_after_scans:
                    dilepas.append((pair, "gain_jendela_melemah"))
                    self._hitung_lemah.pop(pair, None)
                    dipertahankan.pop(pair, None)
                    if cooldown_detik > 0:
                        self._cooldown_sampai[pair] = now + cooldown_detik
            else:
                self._hitung_lemah[pair] = 0

        terdeteksi.sort(key=lambda m: (-m.gain_window_pct, m.pair))
        return HasilScan(
            terdeteksi=terdeteksi,
            dilepas=dilepas,
            dipertahankan=dipertahankan,
            dilewati=dilewati,
            warmup=False,
            warmup_event_baru=False,
            gain_24h_tidak_tersedia=jumlah_tanpa_24h,
        )
