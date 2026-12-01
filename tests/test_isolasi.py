from pathlib import Path

AKAR = Path(__file__).resolve().parent.parent / "smcbot"


def sumber(paket: str) -> list[tuple[Path, str]]:
    return [
        (p, p.read_text(encoding="utf-8"))
        for p in sorted((AKAR / paket).glob("*.py"))
    ]


def test_smc_murni_tanpa_io():
    terlarang = (
        "smcbot.exchange",
        "smcbot.store",
        "smcbot.dashboard",
        "smcbot.execution",
        "smcbot.scheduler",
        "smcbot.events",
        "import httpx",
        "import sqlite3",
        "import requests",
        "open(",
        "asyncio",
    )
    for path, teks in sumber("smc"):
        for pola in terlarang:
            assert pola not in teks, f"{path.name} memuat {pola}"


def test_dashboard_tidak_impor_execution_dan_exchange():
    for path, teks in sumber("dashboard"):
        assert "smcbot.execution" not in teks, path.name
        assert "smcbot.exchange" not in teks, path.name


def test_strategy_risk_positions_tanpa_io():
    terlarang = ("import httpx", "import sqlite3", "smcbot.exchange", "smcbot.store")
    for paket in ("strategy", "risk", "positions", "stats"):
        for path, teks in sumber(paket):
            for pola in terlarang:
                assert pola not in teks, f"{paket}/{path.name} memuat {pola}"


def test_path_db_hanya_di_satu_fungsi():
    pemakai = []
    for path in sorted(AKAR.rglob("*.py")):
        teks = path.read_text(encoding="utf-8")
        if '"paper"' in teks and "bot.db" in teks:
            pemakai.append(str(path.relative_to(AKAR)))
    assert pemakai == ["store/db.py"], pemakai


def test_tiada_komentar_hash_di_kode():
    import io
    import tokenize

    for path in sorted(AKAR.rglob("*.py")):
        teks = path.read_text(encoding="utf-8")
        for token in tokenize.generate_tokens(io.StringIO(teks).readline):
            if token.type == tokenize.COMMENT and not token.string.startswith("#!"):
                raise AssertionError(
                    f"{path.relative_to(AKAR)}:{token.start[0]} komentar: {token.string}"
                )
