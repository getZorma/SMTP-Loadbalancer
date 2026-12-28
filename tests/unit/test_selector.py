import pytest

from smtplb.selector import notice_of, plan, state_of, target_count


def R(i, active=False, blocked=False, healthy=True, since=None):
    if active and since is None:
        since = 100 + i
    return {"id": i, "active": int(active), "blocked": int(blocked), "healthy": int(healthy),
            "active_since": since if active else None}


def fleet(n, **kw):
    return [R(i, **kw) for i in range(1, n + 1)]


# ---------- target_count ----------
@pytest.mark.parametrize("total,pct,want", [
    (0, 50, 0), (-1, 50, 0),
    (1, 25, 1), (1, 50, 1), (1, 100, 1),
    (2, 50, 1), (2, 25, 1), (2, 75, 2),
    (3, 50, 2), (3, 25, 1), (3, 75, 3), (3, 100, 3),
    (4, 25, 1), (4, 50, 2), (4, 75, 3), (4, 100, 4),
    (5, 25, 2), (5, 50, 3), (5, 75, 4), (5, 100, 5),
    (10, 25, 3), (10, 50, 5), (10, 75, 8),
])
def test_target_count_table(total, pct, want):
    assert target_count(total, pct) == want


@pytest.mark.parametrize("pct,want", [(0, 1), (-10, 1), (101, 4), (1000, 4)])
def test_target_count_clamps_percent(pct, want):
    # 4 Relays: <1 % wird auf mindestens 1 Relay, >100 % auf alle begrenzt
    assert target_count(4, pct) == want


# ---------- plan ----------
def test_no_relays():
    assert plan([], 50) == []


def test_one_relay_always_active():
    for pct in (1, 25, 50, 100):
        assert plan(fleet(1), pct) == [1]


def test_one_relay_blocked_gives_empty():
    assert plan([R(1, blocked=True)], 100) == []


def test_four_relays_half_active():
    assert plan(fleet(4), 50) == [1, 2]


def test_sticky_actives_do_not_rotate_when_standby_returns():
    # 3 und 4 sind aktiv, 1 und 2 waren zwischendurch ausgefallen und sind zurück
    relays = [R(1), R(2), R(3, active=True, since=10), R(4, active=True, since=20)]
    assert plan(relays, 50) == [3, 4]


def test_blocked_active_replaced_by_standby():
    relays = [R(1, active=True, since=10), R(2, active=True, since=20, blocked=True), R(3), R(4)]
    assert plan(relays, 50) == [1, 3]


def test_unhealthy_active_replaced_when_healthy_standby_exists():
    relays = [R(1, active=True, since=1), R(2, active=True, since=2, healthy=False), R(3), R(4)]
    assert plan(relays, 50) == [1, 3]


def test_replacement_picks_lowest_id_standby():
    relays = [R(1, active=True, blocked=True), R(2, active=True, since=5), R(3), R(4), R(5), R(6)]
    # 6 Relays @50 % = 3 -> 2 bleibt, zwei Lücken: 3 und 4
    assert plan(relays, 50) == [2, 3, 4]


def test_fewer_available_than_target_uses_all_available():
    relays = [R(1), R(2, blocked=True), R(3, blocked=True), R(4, blocked=True)]
    assert plan(relays, 100) == [1]
    relays = [R(1), R(2), R(3, blocked=True), R(4, blocked=True)]
    assert plan(relays, 75) == [1, 2]  # Ziel 3, verfügbar 2


def test_all_unhealthy_but_unblocked_still_chosen():
    relays = fleet(4, healthy=False)
    assert plan(relays, 50) == [1, 2]


def test_unhealthy_fallback_prefers_sticky_actives():
    relays = [R(1, healthy=False), R(2, healthy=False, active=True, since=1),
              R(3, healthy=False), R(4, healthy=False)]
    assert plan(relays, 25) == [2]


def test_mixed_healthy_never_picks_unhealthy_when_healthy_available():
    relays = [R(1, healthy=False), R(2, healthy=False), R(3), R(4)]
    assert plan(relays, 50) == [3, 4]


def test_unhealthy_only_used_when_no_healthy_left_even_if_fewer_than_target():
    # 1 gesundes Relay bei Ziel 2: es werden NICHT zusätzlich kranke aufgefüllt
    relays = [R(1, healthy=False), R(2, healthy=False), R(3), R(4, blocked=True)]
    assert plan(relays, 50) == [3]


def test_all_blocked_gives_empty():
    assert plan(fleet(4, blocked=True), 50) == []


@pytest.mark.parametrize("pct,want", [(25, 1), (50, 2), (75, 3), (100, 4)])
def test_percent_levels_from_scratch(pct, want):
    assert plan(fleet(4), pct) == list(range(1, want + 1))


def test_percent_growth_keeps_existing_actives():
    relays = [R(1), R(2), R(3, active=True, since=5), R(4)]
    # Ziel 2: 3 bleibt (sticky), Lücke wird mit niedrigster ID (1) gefüllt
    assert plan(relays, 50) == [1, 3]
    assert 3 in plan(relays, 75)


def test_percent_shrink_demotes_newest_active():
    relays = [R(1, active=True, since=10), R(2, active=True, since=30),
              R(3, active=True, since=20), R(4, active=True, since=40)]
    assert plan(relays, 100) == [1, 2, 3, 4]
    assert plan(relays, 75) == [1, 2, 3]          # 4 (neuester) fällt weg
    assert plan(relays, 50) == [1, 3]             # dann 2
    assert plan(relays, 25) == [1]                # ältester bleibt


def test_shrink_tie_on_active_since_breaks_by_id():
    relays = [R(1, active=True, since=7), R(2, active=True, since=7), R(3, active=True, since=7)]
    assert plan(relays, 34) == [1, 2]


def test_active_since_none_sorts_first():
    relays = [{"id": 1, "active": 1, "blocked": 0, "healthy": 1, "active_since": None},
              R(2, active=True, since=5)]
    assert plan(relays, 50) == [1]


@pytest.mark.parametrize("n,pct,want", [(3, 50, 2), (5, 50, 3), (3, 25, 1), (5, 25, 2), (5, 75, 4)])
def test_odd_counts(n, pct, want):
    assert len(plan(fleet(n), pct)) == want


def test_blocked_relays_still_count_towards_total_for_target():
    # 4 konfiguriert, 1 gesperrt: Ziel bleibt 2 (50 % von 4), nicht 2 von 3 (=ceil 1.5)
    relays = [R(1, blocked=True), R(2), R(3), R(4)]
    assert len(plan(relays, 50)) == 2


def test_plan_does_not_mutate_input_and_is_sorted():
    relays = [R(4, active=True, since=1), R(2), R(3), R(1)]
    snap = [dict(r) for r in relays]
    out = plan(relays, 50)
    assert out == sorted(out)
    assert relays == snap


def test_plan_idempotent():
    relays = fleet(5)
    first = plan(relays, 50)
    for r in relays:
        r["active"] = int(r["id"] in first)
        r["active_since"] = 50 if r["active"] else None
    assert plan(relays, 50) == first


# ---------- state_of ----------
@pytest.mark.parametrize("kw,want", [
    (dict(blocked=True), "blocked"),
    (dict(blocked=True, healthy=False), "blocked"),
    (dict(blocked=True, active=True), "blocked"),
    (dict(healthy=False), "down"),
    (dict(healthy=False, active=True), "down"),
    (dict(active=True), "active"),
    (dict(), "standby"),
])
def test_state_of(kw, want):
    assert state_of(R(1, **kw)) == want


# ---------- nie ohne erreichbares Relay (Pool-Reihenfolge) ----------
def A(i, **kw):
    """automatisch gesperrt (Blacklist)"""
    r = R(i, blocked=True, **kw)
    r["block_auto"] = 1
    return r


def test_healthy_auto_blocked_beats_unreachable_unblocked():
    relays = [A(1), A(2), R(3, healthy=False), R(4, healthy=False)]
    assert plan(relays, 50) == [1, 2]


def test_healthy_unblocked_preferred_over_auto_blocked():
    relays = [A(1), A(2), R(3), R(4, healthy=False)]
    assert plan(relays, 50) == [3]               # weniger als Soll, aber nur erreichbare freie


def test_manually_blocked_never_used_even_if_only_reachable():
    relays = [R(1, blocked=True), R(2, blocked=True), R(3, healthy=False)]
    assert plan(relays, 50) == [3]
    assert plan([R(1, blocked=True), R(2, blocked=True)], 100) == []


def test_unreachable_auto_blocked_not_used():
    relays = [A(1, healthy=False), R(2, healthy=False)]
    assert plan(relays, 100) == [2]
    assert plan([A(1, healthy=False)], 100) == []


def test_fallback_holds_continuously_when_last_free_relay_goes_down():
    relays = [A(1), R(2, active=True, since=5)]
    assert plan(relays, 50) == [2]
    relays[1]["healthy"] = 0                     # das letzte freie Relay fällt aus
    assert plan(relays, 50) == [1]
    relays[1]["healthy"] = 1                     # zurück: das gesperrte wird wieder abgelöst
    relays[0]["active"], relays[0]["active_since"] = 1, 9
    relays[1]["active"] = 0
    assert plan(relays, 50) == [2]


@pytest.mark.parametrize("kw,auto,want", [
    (dict(active=True), False, ""),
    (dict(), False, ""),
    (dict(active=True, blocked=True), True, "aktiv trotz Sperre – kein anderes Relay erreichbar"),
    (dict(active=True, healthy=False), False,
     "nicht erreichbar, wird aber weiter benutzt – kein anderes Relay verfügbar"),
    (dict(healthy=False), False, ""),                    # down und nicht benutzt: kein Hinweis
    (dict(blocked=True), True, ""),
])
def test_notice_of(kw, auto, want):
    r = R(1, **kw)
    r["block_auto"] = int(auto)
    assert notice_of(r) == want
