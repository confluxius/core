from confluxius.status import attachment_of


def test_the_kind_of_the_resource_gives_the_attachment():
    kinds = {"bus": "serial", "head": "serial_stream", "wr": "tcp", "web": "http", "mq": "mqtt"}
    assert [attachment_of(r, kinds) for r in ("bus", "head", "wr", "web", "mq")] == [
        "serial",
        "serial",
        "network",
        "network",
        "network",
    ]


def test_without_a_resource_the_attachment_is_unknown():
    assert attachment_of(None, {}) == "unknown"
    assert attachment_of("gone", {"bus": "serial"}) == "unknown"
