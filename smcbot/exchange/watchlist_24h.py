"""Daily watchlist selection only. Does not generate trade signals or orders."""
import math

from smcbot.exchange.pump import HasilScan, MetrikPump, PumpDetector, sanitasi_summaries


class Watchlist24hDetector(PumpDetector):
    """Reuse universe exclusions/cooldown settings, never local-window snapshots."""

    def scan(self, now, tickers, prices_24h, registry, dipantau, terlindungi):
        if not math.isfinite(now):
            raise ValueError("scan time must be finite")
        samples, prices, invalid = sanitasi_summaries(tickers, prices_24h)
        s = self._scanner
        self._cooldown_sampai = {p: t for p, t in self._cooldown_sampai.items() if t > now}
        eligible = {}
        reasons = {}
        missing = 0
        for pair, sample in samples.items():
            if not self._layak_universum(pair, sample, registry):
                reasons[pair] = "universum_atau_likuiditas"
                continue
            reference = prices.get(pair)
            if reference is None:
                missing += 1
                reasons[pair] = "harga_acuan_24h_tidak_valid"
                invalid.append({"pair": pair, "alasan": reasons[pair]})
                continue
            gain = (sample.last / reference - 1.0) * 100.0
            if not math.isfinite(gain):
                reasons[pair] = "gain_24h_tidak_finite"
                invalid.append({"pair": pair, "alasan": reasons[pair]})
                continue
            if gain < s.pump_min_gain_pct and not math.isclose(
                gain, s.pump_min_gain_pct, abs_tol=1e-10, rel_tol=0
            ):
                reasons[pair] = "gain_24h_di_bawah_minimum"
                continue
            if gain > s.pump_max_gain_24h_pct and not math.isclose(
                gain, s.pump_max_gain_24h_pct, abs_tol=1e-10, rel_tol=0
            ):
                reasons[pair] = "gain_24h_di_atas_maksimum"
                continue
            eligible[pair] = MetrikPump(pair, sample.last, gain, None, sample.vol_idr, gain)
        keep = {}
        release = []
        for pair in sorted(dipantau):
            if pair in terlindungi:
                self._hitung_lemah.pop(pair, None)
                if pair in eligible:
                    keep[pair] = eligible[pair]
                continue
            if pair in eligible:
                keep[pair] = eligible[pair]
                self._hitung_lemah.pop(pair, None)
                continue
            count = self._hitung_lemah.get(pair, 0) + 1
            self._hitung_lemah[pair] = count
            if count >= s.pump_release_after_scans:
                release.append((pair, reasons.get(pair, "data_24h_tidak_tersedia")))
                self._hitung_lemah.pop(pair, None)
                if s.pump_cooldown_minutes:
                    self._cooldown_sampai[pair] = now + s.pump_cooldown_minutes * 60
        self._hitung_lemah = {p: c for p, c in self._hitung_lemah.items() if p in dipantau}
        new = [m for p, m in eligible.items()
               if p not in dipantau and p not in terlindungi and p not in self._cooldown_sampai]
        new.sort(key=lambda m: (-m.gain_24h_pct, m.pair))
        return HasilScan(terdeteksi=new, dipertahankan=keep, dilepas=release,
                         dilewati=invalid, warmup=False, gain_24h_tidak_tersedia=missing)
