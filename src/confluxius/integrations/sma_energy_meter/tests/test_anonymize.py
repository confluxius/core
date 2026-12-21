from confluxius.integrations.sma_energy_meter.anonymize import anonymize_serial


def test_anonymize_keeps_last_four_digits():
    assert anonymize_serial(1900000001) == "XXXXXX0001"
    assert anonymize_serial("1900000002") == "XXXXXX0002"
    assert anonymize_serial("123") == "123"


def test_anonymize_packet_zeroes_only_the_serial():
    from packets import build_packet

    from confluxius.integrations.sma_energy_meter.anonymize import anonymize_packet
    from confluxius.integrations.sma_energy_meter.protocol import parse

    raw = build_packet(1900000001, {(1, 4): 32050})
    hidden = anonymize_packet(raw)
    assert len(hidden) == len(raw) and (1900000001).to_bytes(4, "big") not in hidden
    assert hidden[:20] == raw[:20] and hidden[24:] == raw[24:]
    assert parse(hidden).serial == 0
    assert anonymize_packet(b"short") is None
