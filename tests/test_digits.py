"""digits.trace: finger joints from a hand's own shape (Ennix, 2026-12-21)."""
import numpy as np

from reference_asset_compiler.digits import DIGITS, branches, trace, walk_from


def hand(thumb=True, turn=0.0):
    """A flat palm grid with tubes for fingers, pointing down (-z), knuckles along y with the index forward (-y)."""
    points, pairs, index = [], [], {}

    def ring(key, middle, radius):
        ids = []
        for k in range(8):
            a = k * np.pi / 4
            ids.append(len(points))
            points.append(np.array(middle) + radius * np.array([np.cos(a), np.sin(a), 0.0]))
        pairs.extend((ids[k], ids[(k + 1) % 8]) for k in range(8))
        index[key] = ids

    def join(a, b):
        for i, j in zip(index[a], index[b]):
            pairs.append((i, j))
    for z in range(9):                                  # palm: 8 cm long
        ring(('palm', z), (0, 0, -0.01 * z), 0.03)
        if z:
            join(('palm', z - 1), ('palm', z))
    def cap(name, end):                                 # one point closes the tube: the fingertip
        points.append(np.array(end))
        pairs.extend((len(points) - 1, i) for i in index[(name, 8)])
    tips = {}
    spots = {'index': (-0.03, 0.07), 'middle': (-0.01, 0.075), 'ring': (0.01, 0.07), 'pinky': (0.03, 0.055)}
    for name, (y, length) in spots.items():
        for z in range(9):
            ring((name, z), (0, y, -0.09 - length * z / 8), 0.007)
            if z:
                join((name, z - 1), (name, z))
        near = min(index[('palm', 8)], key=lambda i: abs(points[i][1] - y))
        pairs.extend((near, i) for i in index[(name, 0)])
        tips[name] = np.array([0, y, -0.095 - length])
        cap(name, tips[name])
    if thumb:
        for z in range(9):
            ring(('thumb', z), (0, -0.045 - 0.004 * z, -0.04 - 0.005 * z), 0.007)
            if z:
                join(('thumb', z - 1), ('thumb', z))
        cap('thumb', (0, -0.081, -0.084))
        near = min(index[('palm', 3)], key=lambda i: points[i][1])
        pairs.extend((near, i) for i in index[('thumb', 0)])
    c, s = np.cos(turn), np.sin(turn)
    turned = np.array(points) @ np.array([[1, 0, 0], [0, c, -s], [0, s, c]]).T
    return turned, np.array(pairs), np.array(index[('palm', 0)]), tips


def test_five_digits_are_found_and_named_from_the_thumb_side():
    points, pairs, start, tips = hand()
    found = trace(points, pairs, np.zeros(3), start)
    assert set(found) == set(DIGITS)
    ys = [found[d][1][1] for d in ('index', 'middle', 'ring', 'pinky')]
    assert ys == sorted(ys)
    for name, tip in tips.items():
        knuckle, middle, end, inside = found[name]
        assert abs(middle[1] - tip[1]) < 0.004 and abs(middle[0]) < 0.003      # down the finger's own middle
        assert knuckle[2] > middle[2] > end[2] > inside[2] > tip[2]


def test_a_turned_hand_is_named_the_same():
    points, pairs, start, _ = hand(turn=1.2)
    upright = trace(*hand()[:2], np.zeros(3), start)
    c, s = np.cos(1.2), np.sin(1.2)
    turn = np.array([[1, 0, 0], [0, c, -s], [0, s, c]])
    found = trace(points, pairs, np.zeros(3), start)
    for name in ('index', 'middle', 'ring', 'pinky'):      # the thumb's web is a tie on so even a hand
        assert np.allclose(found[name], np.array(upright[name]) @ turn.T, atol=4e-3), name


def test_a_hand_without_five_digits_is_left_to_the_template():
    points, pairs, start, _ = hand(thumb=False)
    assert trace(points, pairs, np.zeros(3), start) is None


def test_a_bump_is_not_a_digit():
    points, pairs, start, _ = hand()
    points = np.vstack([points, points[0] + [0.004, 0, 0]])
    pairs = np.vstack([pairs, [(0, len(points) - 1)]])
    far = walk_from(points, pairs, start)
    assert len(branches(far, pairs, 0.12 * far.max())) == 5
