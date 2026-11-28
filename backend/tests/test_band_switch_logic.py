from itertools import permutations

from domain.band_switches import BANDS, best_matching, tally_votes


def grade(serial, band):
    return {
        "serial": serial,
        "band": band,
        "pitch_hz": 1.0,
        "sustain_ms": 1.0,
        "distance": 0.1,
    }


def test_tally_counts_each_bell_once_for_its_own_pair():
    old = {f"N-{i}": grade(f"N-{i}", (i % 3) + 1) for i in range(6)}
    new = {f"N-{i}": grade(f"N-{i}", ((i + 1) % 3) + 1) for i in range(6)}
    tally, voters = tally_votes(old, new)
    assert voters == 6
    assert sum(tally.values()) == 6
    # 配对：旧1->新2 两票，旧2->新3 两票，旧3->新1 两票
    assert tally[(1, 2)] == 2
    assert tally[(2, 3)] == 2
    assert tally[(3, 1)] == 2
    assert tally[(1, 1)] == 0


def test_best_matching_picks_highest_total_permutation():
    # 六枚铃：旧1->新2 两票，旧2->新3 两票，旧3->新1 两票 → 循环置换六票全胜
    tally = {(o, n): 0 for o in BANDS for n in BANDS}
    tally[(1, 2)] = 2
    tally[(2, 3)] = 2
    tally[(3, 1)] = 2
    best, highest, tied, zero_pair = best_matching(tally)
    assert highest == 6
    assert tied is False
    assert zero_pair is False
    assert best["permutation"] == {1: 2, 2: 3, 3: 1}


def test_tied_highest_votes_blocks_switch():
    tally = {(o, n): 0 for o in BANDS for n in BANDS}
    # 两种配法都拿到 4 票，且各自含一个零票配对
    tally[(1, 1)] = 2
    tally[(2, 2)] = 2
    tally[(3, 3)] = 0
    tally[(1, 2)] = 2
    tally[(2, 1)] = 2
    best, highest, tied, zero_pair = best_matching(tally)
    assert tied is True
    assert zero_pair is True


def test_zero_vote_pair_blocks_switch_even_with_unique_winner():
    tally = {(o, n): 0 for o in BANDS for n in BANDS}
    tally[(1, 1)] = 3
    tally[(2, 2)] = 3
    # 旧3 的铃全部投给了新1，没有任何 3->3 票
    tally[(3, 1)] = 2
    best, highest, tied, zero_pair = best_matching(tally)
    assert best["permutation"] == {1: 1, 2: 2, 3: 3}
    assert highest == 6
    assert tied is False
    assert zero_pair is True


def test_all_six_permutations_are_enumerated():
    assert list(permutations(BANDS)) and len(list(permutations(BANDS))) == 6
