from smcbot.exchange.signing import build_v2_payload, sign_v2_payload

DOC_SECRET = "f60617a68fcce028f0a90bc9eb765d17379eb548cc935c01a7ee3186eecf870e9b68f27a31bcfe8d"
DOC_QUERY = "symbol=btcidr&limit=100&timestamp=1578304294000&recvWindow=5000"
DOC_SIGN = "58b503019a8f2754af7097b4d981913a8dca9e5cb2b408061cbd48736a940558"


def test_sign_matches_official_doc_vector():
    assert sign_v2_payload(DOC_SECRET, DOC_QUERY) == DOC_SIGN


def test_build_payload_places_params_before_timestamp_and_recv_window():
    body = build_v2_payload({"symbol": "BTCIDR", "side": "BUY"}, 1700000000000, 5000)
    assert body == "symbol=BTCIDR&side=BUY&timestamp=1700000000000&recvWindow=5000"


def test_build_payload_drops_none():
    body = build_v2_payload({"price": None, "quantity": 0.5}, 1700000000000, 5000)
    assert body == "quantity=0.5&timestamp=1700000000000&recvWindow=5000"
