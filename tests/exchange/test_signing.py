from smcbot.exchange.signing import build_tapi_body, sign_tapi_body

DOC_SECRET = "da78a39e9dda31c399bcc293d997a347dc7fd0408cb5151931243a302b273ec3238510ea61e11f7c"
DOC_BODY = "pair=btc_idr%2Ceth_idr&countdownTime=10000&timestamp=1578304294001&recvWindow=1578303937000"
DOC_SIGN = (
    "29ff89378b9f33954b0f5319488190078f091c7723d886c5c2a4a0b06ef793d7"
    "d3b99155d63410203a21355e5e2757cb4e566adbd67ec37b8257a68d8c72877c"
)


def test_sign_matches_official_doc_vector():
    assert sign_tapi_body(DOC_SECRET, DOC_BODY) == DOC_SIGN


def test_build_body_contains_method_timestamp_recv_window():
    body = build_tapi_body("getInfo", {}, 1700000000000, 5000)
    assert body == "method=getInfo&timestamp=1700000000000&recvWindow=5000"


def test_build_body_drops_none_and_encodes():
    body = build_tapi_body(
        "trade",
        {"pair": "btc_idr", "price": None, "client_order_id": "abc_1-2"},
        1700000000000,
        5000,
    )
    assert "price" not in body
    assert "pair=btc_idr" in body
    assert "client_order_id=abc_1-2" in body
