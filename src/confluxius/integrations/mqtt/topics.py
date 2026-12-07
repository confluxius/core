"""Topic names and topic filters of MQTT 3.1.1 (spec 4.7); pure functions."""

_MAX_BYTES = 65535


def _fits(text: str) -> bool:
    if not text or "\x00" in text:
        return False
    try:
        return len(text.encode("utf-8")) <= _MAX_BYTES
    except UnicodeEncodeError:
        return False


def valid_topic(topic: str) -> bool:
    """A topic name for a publication: no wildcards."""
    return _fits(topic) and "+" not in topic and "#" not in topic


def valid_filter(topic_filter: str) -> bool:
    """A topic filter: `+` is a whole level, `#` is the whole last level."""
    if not _fits(topic_filter):
        return False
    levels = topic_filter.split("/")
    for index, level in enumerate(levels):
        if level == "#":
            if index != len(levels) - 1:
                return False
        elif ("#" in level) or ("+" in level and level != "+"):
            return False
    return True


def matches(pattern: str, topic: str) -> bool:
    """Whether a topic matches a filter; topics starting with `$` never match a leading
    wildcard (spec 4.7.2)."""
    filter_levels = pattern.split("/")
    topic_levels = topic.split("/")
    if topic.startswith("$") and filter_levels[0] in ("#", "+"):
        return False
    for index, level in enumerate(filter_levels):
        if level == "#":
            return True
        if index >= len(topic_levels):
            return False
        if level != "+" and level != topic_levels[index]:
            return False
    return len(filter_levels) == len(topic_levels)
