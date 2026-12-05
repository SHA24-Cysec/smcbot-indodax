# smcbot

Bot trading spot Indodax multi-coin berbasis port Python dari indikator
Pine Script "Smart Money Concepts [LuxAlgo]". Long-only, semua pair quote
IDR, mode paper dan live memakai kode yang sama dengan data yang terpisah
total.

## Peringatan penting

- Trading kripto berisiko tinggi. Bot ini tidak menjanjikan profit.
- Indodax tidak menyediakan stop order sisi server lewat API. Stop loss
  dikelola bot. Jika bot mati, posisi terbuka tidak terlindungi.
- Trade API v2 Indodax tidak lagi memiliki Deadman Switch sisi server.
  Deadman di bot ini emulasi sisi klien: membatalkan open order bot saat
  stop normal dan saat worker macet tanpa heartbeat. Jika proses bot mati
  mendadak, open order tidak dibatalkan otomatis dan posisi terbuka tetap
  tidak terlindungi.
- Hasil backtest tidak menjamin hasil nyata: overfitting, slippage di pair
  illiquid, dan downtime bot adalah risiko nyata.
- risk_pct bebas diatur tanpa batas atas. Nilai di atas 5% memicu peringatan
  dan konfirmasi saat startup live, tetapi tanggung jawab tetap di pengguna.

## Fitur

- Port logika SMC LuxAlgo tanpa repaint (hanya candle tertutup): struktur
  BOS/CHoCH swing dan internal, order block dengan filter volatilitas dan
  mitigasi, EQH/EQL, zona premium/discount/equilibrium, fair value gap
  (opsional), level MTF harian/mingguan/bulanan (opsional).
- Strategi long-only dengan profil structure_break, ob_retest, mtf_confirm,
  filter opsional, SL awal berbasis struktur dikurangi buffer ATR, trailing
  breakeven termasuk fee lalu mode structure/atr/percent, SL hanya naik.
- Filter konfirmasi entry opsional berbasis candle Heikin Ashi (HA),
  default nonaktif. HA hanya menyaring entry setelah filter FVG dan tidak
  pernah menggantikan candle asli: harga entry, SL, trailing, sizing, fill,
  dan take profit tetap dari candle asli. Candle HA dihitung dari semua
  candle tertutup termasuk saat posisi terbuka dan saat warmup; tracker
  mengabaikan waktu candle yang sudah pernah diproses sehingga aman
  terhadap pemrosesan ulang.
- Risiko: sizing (ekuitas x risk_pct) / jarak SL dengan presisi pair dari
  bursa, batasan opsional (maks posisi, eksposur, loss harian, cooldown),
  kill switch pause/flatten.
- Eksekusi paper identik live: fill disimulasikan VWAP dari orderbook nyata
  plus slippage dan fee. Live memakai limit dengan timeout cancel/replace
  atau market, idempotensi client_order_id, reconcile saat startup,
  watchdog heartbeat, deadman emulasi klien opsional, Telegram opsional.
- Multi pair async dengan state per pair, circuit breaker, retry backoff.
- Scanner multi coin otomatis opsional: memilih top N pair IDR berdasarkan
  volume 24 jam, stablecoin dikecualikan, pemindaian ulang berkala, pair
  dengan posisi terbuka tidak pernah dilepas.
- Penyimpanan SQLite WAL dan JSONL terpisah total antara paper dan live,
  event terstruktur dengan redaksi secret, statistik win rate, profit
  factor, expectancy, max drawdown, PnL per pair.
- Dashboard terminal Textual adaptif, hanya baca, banner merah permanen di
  mode live, crash dashboard tidak mematikan bot.
- Backtest memakai engine, strategi, risiko, dan position manager yang sama
  dengan live, urutan intrabar konservatif (SL dianggap kena lebih dulu);
  `--pair` menerima pair mana pun di bursa walau tidak ada di config.
- Batas rugi harian (`risk.daily_loss_limit_pct`): entry baru berhenti saat
  rugi hari ini (reset 00:00 WIB) menyentuh ambang, bertahan setelah restart.
- Guard pra-entry spread dan kedalaman orderbook (`risk.max_spread_pct`,
  `risk.min_depth_multiple`): entry dibatalkan di pasar tipis atau spread
  lebar, gagal ambil orderbook berarti batal entry.

## Instalasi

```
pip install -r requirements.txt
cp config/config.example.yaml config/config.yaml
```

Sunting `config/config.yaml` sesuai kebutuhan. Semua opsi beserta nilai
default ada di `config/config.example.yaml`. Konfigurasi divalidasi ketat
saat startup; kunci yang tidak dikenal langsung ditolak.

## Menjalankan

Paper (default, tanpa kredensial):

```
python -m smcbot --config config/config.yaml
```

Validasi config dan pair tanpa trading:

```
python -m smcbot --check
```

Backtest:

```
python -m smcbot --backtest --pair btc_idr --days 30
```

Live, butuh flag eksplisit dan konfirmasi ketik manual:

```
python -m smcbot --mode live --config config/config.yaml
```

Dashboard tampil otomatis di terminal interaktif; tambah `--headless` untuk
mematikannya. Detail operasional, tombol dashboard, dan kontrol sinyal
mengikuti bagian Fitur di atas; repo ini tidak menyertakan direktori `docs/`.

## Filter Heikin Ashi

Filter ini adalah konfirmasi tambahan, bukan pengganti harga. Candle HA
dihitung dari candle asli dengan rumus:

```
ha_close = (o + h + l + c) / 4
ha_open  = (ha_open_sebelumnya + ha_close_sebelumnya) / 2   (bar pertama: (o + c) / 2)
ha_high  = max(h, ha_open, ha_close)
ha_low   = min(l, ha_open, ha_close)
```

Candle HA disebut `bullish` bila `ha_close > ha_open` dan `strong` bila
`bullish` sekaligus `ha_low >= ha_open` (tanpa lower wick HA). Arah
"strong" lebih ketat sehingga sinyal lebih sedikit. Entry lolos bila
`streak` (jumlah candle HA berurutan yang memenuhi mode, sampai dan
termasuk bar sinyal) `>= min_consecutive`. Penolakan tercatat sebagai
`filter_heikin_ashi` di `last_rejections`.

```yaml
entry:
  filters:
    heikin_ashi:
      enabled: false
      mode: strong
      min_consecutive: 1
```

- `enabled` (bool, default `false`): `false` berarti perilaku identik
  tanpa filter (dibuktikan tes backtest dan paritas baseline).
- `mode` (`"bullish" | "strong"`, default `"strong"`).
- `min_consecutive` (int 1-10, default 1): makin besar, makin ketat dan
  makin telat karena HA memakai close bar berjalan sehingga tertinggal
  dari candle asli.

## Kredensial

Hanya lewat environment variable `INDODAX_API_KEY` dan `INDODAX_API_SECRET`,
atau file .env berizin 0600 di luar repo yang ditunjuk lewat
`SMCBOT_ENV_FILE`. Token Telegram lewat `TELEGRAM_BOT_TOKEN`. Jangan pernah
menaruh secret di dalam repo. Key harus **Trade API V2** yang dibuat di
`https://indodax.com/trade_api`; key Trade API V1 legacy tidak didukung
karena bot memakai TAPI v2 (`https://api.indodax.com`). Gunakan API key
dengan izin view dan trade saja, tanpa withdraw, dan aktifkan IP whitelist
jika tersedia.

## Struktur data

`data/paper/` dan `data/live/` masing-masing berisi `bot.db` (SQLite WAL)
dan `events.jsonl`. Database menyimpan mode di tabel meta dan menolak dibuka
oleh mode lain. Hasil backtest di `data/backtest/runs/<timestamp>-<pair>/`.
Akar data bisa dipindah lewat `data_dir` di config atau `SMCBOT_DATA_DIR`.

## Pengembangan

```
pip install -r requirements.txt
ruff check .
pytest
pip-audit -r requirements.txt --disable-pip --no-deps
```

Tes mencakup paritas SMC terhadap fixture golden, no-lookahead, strategi,
risiko, posisi, eksekusi, store, backtest, dashboard, dan tes isolasi
arsitektur (smc murni tanpa I/O, dashboard tanpa impor eksekusi, path DB
hanya dari satu fungsi).

## Lisensi dan atribusi

Indikator asli "Smart Money Concepts [LuxAlgo]" adalah karya LuxAlgo
(https://www.luxalgo.com/) dengan lisensi Creative Commons
Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0).

Proyek ini adalah karya turunan dari indikator tersebut dan dirilis dengan
lisensi yang sama, CC BY-NC-SA 4.0:

- Atribusi: LuxAlgo sebagai pencipta indikator asli.
- Non-komersial: dilarang dipakai untuk tujuan komersial.
- ShareAlike: karya turunan wajib memakai lisensi yang sama.

Teks lengkap ada di file `LICENSE`, rincian atribusi di file `NOTICE`.
