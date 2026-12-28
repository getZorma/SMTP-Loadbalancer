"""Auswahl der aktiven Relays (reine Logik, ohne Seiteneffekte)."""
import math


def target_count(total: int, percent: int) -> int:
    if total <= 0:
        return 0
    percent = min(100, max(1, percent))
    return max(1, math.ceil(total * percent / 100))


def plan(relays: list[dict], percent: int) -> list[int]:
    """Liefert die IDs der Relays, die aktiv sein sollen.

    - Ziel: `percent` % aller konfigurierten Relays (mind. 1).
    - Bereits aktive, weiterhin verfügbare Relays bleiben aktiv (kein Rotieren).
    - Lücken werden aus dem Standby aufgefüllt.
    - Nie ohne erreichbares Relay, solange es eines gibt (siehe pool()).
    """
    target = target_count(len(relays), percent)
    pool = pool_of(relays)
    keep = sorted((r for r in pool if r["active"]),
                  key=lambda r: (r.get("active_since") or 0, r["id"]))[:target]
    chosen = {r["id"] for r in keep}
    for r in sorted(pool, key=lambda r: r["id"]):
        if len(chosen) >= target:
            break
        chosen.add(r["id"])
    return sorted(chosen)


def pool_of(relays: list[dict]) -> list[dict]:
    """Kandidaten für "aktiv": erreichbare, nicht gesperrte Relays; gibt es keine,
    erreichbare *automatisch* gesperrte (gelistet, aber erreichbar ist besser als gar
    nicht zustellbar); sonst nicht gesperrte, auch wenn sie als down gelten (Postfix
    versucht es weiter). Manuell gesperrte Relays werden nie benutzt."""
    unblocked = [r for r in relays if not r["blocked"]]
    return ([r for r in unblocked if r["healthy"]]
            or [r for r in relays if r["blocked"] and r.get("block_auto") and r["healthy"]]
            or unblocked)


def notice_of(relay: dict) -> str:
    """Hinweis, wenn Postfix ein Relay benutzt, das eigentlich nicht benutzt werden sollte."""
    if not relay["active"]:
        return ""
    if relay["blocked"]:
        return "aktiv trotz Sperre – kein anderes Relay erreichbar"
    if not relay["healthy"]:
        return "nicht erreichbar, wird aber weiter benutzt – kein anderes Relay verfügbar"
    return ""


def state_of(relay: dict) -> str:
    if relay["blocked"]:
        return "blocked"
    if not relay["healthy"]:
        return "down"
    return "active" if relay["active"] else "standby"
