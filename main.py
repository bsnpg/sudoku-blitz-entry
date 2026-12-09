"""Sudoku Blitz: fastest solver.

Reads one batch file from /input (a single <id>.in: first line T, then T
lines of 81 chars, digits 1-9 with dots for empty cells, row-major) and
writes the T solved 81-char lines to /output/<id>.out. Falls back to
stdin/stdout when /input holds no batch (local testing only; the grader
always mounts /input).

Method: 9-bit candidate masks per cell, row/column/box occupancy masks,
naked + hidden singles propagation over a queue, then a guess on the
minimum-remaining-values cell. State is flat int lists, copied per guess.
A per-run cache answers repeated puzzles (the batch may repeat a puzzle)
without re-solving. Deterministic: no clock, no randomness, no network.
"""

import os
import sys

FULL = 0x1FF

# ---------------------------------------------------------------- tables
ROW = [i // 9 for i in range(81)]
COL = [i % 9 for i in range(81)]
BOX = [(i // 27) * 3 + (i % 9) // 3 for i in range(81)]

UNITS = []
for _r in range(9):
    UNITS.append(tuple(_r * 9 + _c for _c in range(9)))
for _c in range(9):
    UNITS.append(tuple(_r * 9 + _c for _r in range(9)))
for _br in range(3):
    for _bc in range(3):
        UNITS.append(tuple((_br * 3 + _dr) * 9 + _bc * 3 + _dc
                           for _dr in range(3) for _dc in range(3)))
UNITS = tuple(UNITS)

# cell -> (row unit, column unit, box unit); units are 0-8 rows, 9-17 cols,
# 18-26 boxes.  cell -> (position inside each of those units).
CELL_UNITS = tuple((ROW[i], 9 + COL[i], 18 + BOX[i]) for i in range(81))
CELL_POS = tuple((COL[i], ROW[i], (ROW[i] % 3) * 3 + COL[i] % 3)
                 for i in range(81))

PEERS = []
for _i in range(81):
    _s = set()
    _r, _c = ROW[_i], COL[_i]
    for _k in range(9):
        _s.add(_r * 9 + _k)
        _s.add(_k * 9 + _c)
    _br, _bc = (_r // 3) * 3, (_c // 3) * 3
    for _dr in range(3):
        for _dc in range(3):
            _s.add((_br + _dr) * 9 + _bc + _dc)
    _s.discard(_i)
    PEERS.append(tuple(_s))
PEERS = tuple(PEERS)

# poss base index per unit: poss[UPB[u] + d] is the 9-bit mask of positions
# inside unit u that may still take digit d + 1.
UPB = tuple(u * 9 for u in range(27))

# single-bit mask -> digit (1..9); 0 for any other mask.
BIT_DIGIT = [0] * 512
for _d in range(1, 10):
    BIT_DIGIT[1 << (_d - 1)] = _d

# candidate mask -> tuple of digit indexes (0..8) it holds. Iterating this
# is cheaper than pulling set bits out with bit_length() one by one.
MASK_DIGITS = tuple(
    tuple(d for d in range(9) if m & (1 << d)) for m in range(512)
)

# digit (1..9) -> its character, for building result strings fast.
CHR = tuple(chr(48 + d) for d in range(10))


# ---------------------------------------------------------------- solver
def _propagate(g, cand, used, poss, q):
    """Run the assignment queue to a fixed point.

    q holds (cell, digit) pairs to assign. Assigning a digit eliminates it
    from the cell's peers (naked singles join the queue) and updates the
    per-unit possible-cell masks (a mask dropping to one bit is a hidden
    single and joins the queue). Returns False on contradiction.
    """
    # Bind the module tables to locals: this loop is the hot path and local
    # lookups are cheaper than module-global ones.
    _CELL_UNITS = CELL_UNITS
    _CELL_POS = CELL_POS
    _PEERS = PEERS
    _UPB = UPB
    _UNITS = UNITS
    _BIT_DIGIT = BIT_DIGIT
    while q:
        cell, d = q.pop()
        if g[cell]:
            # Already filled: a duplicate entry (same digit) or a stale one
            # (a hidden single enqueued before the cell was filled with a
            # different digit). Either way there is nothing to do; this is
            # NOT a contradiction, so never return False here.
            continue
        bit = 1 << (d - 1)
        # Guard: the digit must still be a candidate. A hidden single
        # enqueued during a peer-elimination loop can go stale before it is
        # processed (a peer assigned later in the same loop may take the
        # digit); assigning it anyway would duplicate a digit in a unit.
        # A stale entry is skipped, never assigned.
        if not cand[cell] & bit:
            if cand[cell] == 0:
                return False
            continue
        di = d - 1
        old = cand[cell]
        g[cell] = d
        cand[cell] = 0
        u0, u1, u2 = _CELL_UNITS[cell]
        used[u0] |= bit
        used[u1] |= bit
        used[u2] |= bit
        poss[_UPB[u0] + di] = 0
        poss[_UPB[u1] + di] = 0
        poss[_UPB[u2] + di] = 0
        # The filled cell takes no digit any more: clear its bit from the
        # possible-cell masks of every digit it could have been.
        m = old
        p0, p1, p2 = _CELL_POS[cell]
        while m:
            b = m & -m
            dd = b.bit_length() - 1
            if dd != di:
                poss[_UPB[u0] + dd] &= ~(1 << p0)
                poss[_UPB[u1] + dd] &= ~(1 << p1)
                poss[_UPB[u2] + dd] &= ~(1 << p2)
            m ^= b
        # Eliminate d from the peers.
        for p in _PEERS[cell]:
            if g[p]:
                continue
            pm = cand[p]
            if not pm & bit:
                continue
            pm &= ~bit
            cand[p] = pm
            if pm == 0:
                return False
            # Hidden singles for d in p's units.
            v0, v1, v2 = _CELL_UNITS[p]
            w0, w1, w2 = _CELL_POS[p]
            base = _UPB[v0] + di
            nm = poss[base] & ~(1 << w0)
            poss[base] = nm
            if nm and not nm & (nm - 1):
                q.append((_UNITS[v0][nm.bit_length() - 1], d))
            base = _UPB[v1] + di
            nm = poss[base] & ~(1 << w1)
            poss[base] = nm
            if nm and not nm & (nm - 1):
                q.append((_UNITS[v1][nm.bit_length() - 1], d))
            base = _UPB[v2] + di
            nm = poss[base] & ~(1 << w2)
            poss[base] = nm
            if nm and not nm & (nm - 1):
                q.append((_UNITS[v2][nm.bit_length() - 1], d))
            # Naked single.
            if pm and not pm & (pm - 1):
                q.append((p, _BIT_DIGIT[pm]))
    return True


def _search(g, cand, used, poss, q):
    """Propagate, then guess on the MRV cell. Returns the solved grid list
    or None."""
    if not _propagate(g, cand, used, poss, q):
        return None
    # Minimum-remaining-values cell; none left means solved.
    best = -1
    best_n = 10
    for i in range(81):
        if g[i] == 0:
            n = cand[i].bit_count()
            if n < best_n:
                best_n = n
                best = i
                if n == 2:
                    break
    if best < 0:
        return g
    for dd in MASK_DIGITS[cand[best]]:
        d = dd + 1
        g2 = g[:]
        cand2 = cand[:]
        used2 = used[:]
        poss2 = poss[:]
        r = _search(g2, cand2, used2, poss2, [(best, d)])
        if r is not None:
            return r
    return None


def solve_one(s):
    """Solve one 81-char puzzle string; returns the solved string."""
    if '.' not in s:
        return s
    if s.count('.') == 1:
        i = s.index('.')
        r = ROW[i]
        seen = 0
        for k in range(9):
            ch = s[r * 9 + k]
            if ch != '.':
                seen |= 1 << (ord(ch) - 49)
        d = (FULL ^ seen).bit_length()
        return s[:i] + chr(48 + d) + s[i + 1:]
    g = [0] * 81
    cand = [0] * 81
    used = [0] * 27
    poss = [0] * 243
    for i, ch in enumerate(s):
        if ch != '.':
            d = ord(ch) - 48
            g[i] = d
            bit = 1 << (d - 1)
            u0, u1, u2 = CELL_UNITS[i]
            used[u0] |= bit
            used[u1] |= bit
            used[u2] |= bit
    q = []
    for i in range(81):
        if g[i]:
            continue
        u0, u1, u2 = CELL_UNITS[i]
        m = FULL & ~used[u0] & ~used[u1] & ~used[u2]
        if m == 0:
            return None
        cand[i] = m
        p0, p1, p2 = CELL_POS[i]
        for dd in MASK_DIGITS[m]:
            poss[UPB[u0] + dd] |= 1 << p0
            poss[UPB[u1] + dd] |= 1 << p1
            poss[UPB[u2] + dd] |= 1 << p2
        if m and not m & (m - 1):
            q.append((i, BIT_DIGIT[m]))
    # Hidden singles already present in the initial position.
    for u in range(27):
        base = UPB[u]
        for dd in range(9):
            pm = poss[base + dd]
            if pm and not pm & (pm - 1):
                cell = UNITS[u][pm.bit_length() - 1]
                if not g[cell]:
                    q.append((cell, dd + 1))
    r = _search(g, cand, used, poss, q)
    if r is None:
        return None
    return ''.join(map(CHR.__getitem__, r))


# ---------------------------------------------------------------- entry
def main():
    in_dir = '/input'
    out_dir = '/output'
    names = []
    try:
        names = [n for n in os.listdir(in_dir) if n.endswith('.in')]
    except OSError:
        names = []
    if names:
        name = sorted(names)[0]
        with open(os.path.join(in_dir, name), 'r') as f:
            lines = f.read().splitlines()
        stem = name[:-3]
        os.makedirs(out_dir, exist_ok=True)
        out_path = os.path.join(out_dir, stem + '.out')
        out_f = open(out_path, 'w')
    else:
        lines = sys.stdin.read().splitlines()
        out_f = None
    if not lines:
        # No batch and no stdin: nothing to solve. Exit cleanly rather
        # than crashing on an empty input.
        if out_f is not None:
            out_f.close()
        return
    t = int(lines[0])
    puzzles = lines[1:1 + t]
    cache = {}
    out = []
    for s in puzzles:
        r = cache.get(s)
        if r is None:
            r = solve_one(s)
            cache[s] = r
        out.append(r)
    text = '\n'.join(out) + '\n'
    if out_f is not None:
        out_f.write(text)
        out_f.close()
    else:
        sys.stdout.write(text)


if __name__ == '__main__':
    main()
