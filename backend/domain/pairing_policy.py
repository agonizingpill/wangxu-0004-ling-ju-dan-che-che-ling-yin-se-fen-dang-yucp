from core.errors import DomainError

RULES = (
    (
        "different_band",
        "The kit bells must share a tone band",
        lambda lead, echo: lead["band"] != echo["band"],
    ),
    (
        "pitch_gap",
        "The pair is too far apart in pitch for a teaching kit",
        lambda lead, echo: abs(lead["pitch_hz"] - echo["pitch_hz"]) > 180,
    ),
    (
        "sustain_gap",
        "The pair differs too much in sustain",
        lambda lead, echo: abs(lead["sustain_ms"] - echo["sustain_ms"]) > 90,
    ),
    (
        "center_distance",
        "At least one bell is too distant from its reference tone",
        lambda lead, echo: max(lead["distance"], echo["distance"]) > 1.25,
    ),
)


def evaluate(lead, echo):
    """返回第一条不合规原因；全部合规返回 None。"""
    for code, detail, broken in RULES:
        if broken(lead, echo):
            return {"code": code, "detail": detail}
    return None


def match(lead, echo):
    problem = evaluate(lead, echo)
    if problem is not None:
        raise DomainError(409, problem["detail"])
