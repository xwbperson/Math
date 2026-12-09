"""Random, exact-integer collision search for seven fixed three-cube targets."""

from __future__ import annotations

import queue
import random
import time
import traceback
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import cache
from math import prod


TARGETS = frozenset((114, 390, 627, 633, 732, 921, 975))
PAIR_PRIMES = (7, 13, 19, 31, 37)
SIEVE_MODULI = (9, *PAIR_PRIMES)
PAIR_PERIOD = 3 * prod(PAIR_PRIMES)
WORK_BATCH_SIZE = 256


def build_pair_filters(targets):
    """For each modulus and x³+y³ residue, record feasible target bits.

    If x³+y³+z³ is a target, its bit is present for every modulus; this
    necessary-condition filter never excludes an actual solution.
    """
    ordered = tuple(sorted(targets))
    tables = []
    for modulus in SIEVE_MODULI:
        cubes = {pow(z, 3, modulus) for z in range(modulus)}
        masks = []
        for pair_residue in range(modulus):
            mask = 0
            for index, target in enumerate(ordered):
                if (target - pair_residue) % modulus in cubes:
                    mask |= 1 << index
            masks.append(mask)
        tables.append((modulus, tuple(masks)))
    return tuple(tables), (1 << len(ordered)) - 1


PAIR_FILTERS, ALL_TARGET_BITS = build_pair_filters(TARGETS)


def possible_pair(pair_sum: int) -> bool:
    mask = ALL_TARGET_BITS
    for modulus, masks in PAIR_FILTERS:
        mask &= masks[pair_sum % modulus]
        if not mask:
            return False
    return True


@cache
def _pair_residue_tables(targets: frozenset[int]):
    """Precompute CRT terms for pairs that can reach each target modulo every prime."""
    crt_terms = {}
    for modulus in (3, *PAIR_PRIMES):
        scale = PAIR_PERIOD // modulus
        crt_terms[modulus] = scale * pow(scale, -1, modulus)

    tables = []
    for target in sorted(targets):
        residue = (target % 9) // 3  # Here targets are 3 or 6 modulo 9.
        prime_options = []
        for prime in PAIR_PRIMES:
            cubes = tuple(pow(r, 3, prime) for r in range(prime))
            cube_residues = set(cubes)
            term = crt_terms[prime]
            prime_options.append(tuple(
                (x * term, y * term)
                for x, x_cube in enumerate(cubes)
                for y, y_cube in enumerate(cubes)
                if (target - x_cube - y_cube) % prime in cube_residues
            ))
        tables.append((residue, residue * crt_terms[3], tuple(prime_options)))
    return tuple(tables)


@dataclass(frozen=True)
class SearchConfig:
    minimum: int
    maximum: int
    workers: int
    seed: int
    digit_bands: tuple[tuple[int, int], ...] = field(init=False, repr=False)
    residue_bands: tuple = field(init=False, repr=False)
    sample_pairs_directly: bool = field(init=False, default=False, repr=False)

    def __post_init__(self):
        bands = []
        if 1 <= self.minimum <= self.maximum < 10**40:
            for digits in range(len(str(self.minimum)), len(str(self.maximum)) + 1):
                low = max(self.minimum, 10 ** (digits - 1))
                high = min(self.maximum, 10**digits - 1)
                if low <= high:
                    bands.append((low, high))
        object.__setattr__(self, "digit_bands", tuple(bands))
        # With a full period in every band, any allowed class can be sampled
        # in any requested digit band and with either sign.
        object.__setattr__(self, "sample_pairs_directly", bool(bands) and all(
            high - low + 1 >= PAIR_PERIOD for low, high in bands
        ))
        # Each entry groups the available signs by digit band. For a negative
        # value, its magnitude must have the opposite residue modulo 3.
        residue_bands = []
        for residue in (1, 2):
            choices = []
            for low, high in bands:
                signed_choices = []
                for sign in (1, -1):
                    magnitude_residue = (sign * residue) % 3
                    first = low + (magnitude_residue - low) % 3
                    if first <= high:
                        count = (high - first) // 3 + 1
                        signed_choices.append((sign, first, count))
                if signed_choices:
                    choices.append(tuple(signed_choices))
            residue_bands.append(tuple(choices))
        object.__setattr__(self, "residue_bands", tuple(residue_bands))


def validate_config(config: SearchConfig) -> None:
    if not (1 <= config.minimum <= config.maximum < 10**40):
        raise ValueError("整数绝对值范围无效；允许 1 至 40 位。")
    if not all(config.residue_bands):
        raise ValueError("整数范围中没有符合目标余数要求的数。")
    if not (1 <= config.workers <= 256):
        raise ValueError("进程数应在 1 到 256 之间。")
    if not (0 <= config.seed < 2**128):
        raise ValueError("随机种子应在 0 到 2^128 − 1 之间。")


def floor_cuberoot(n: int) -> int:
    """Exact floor of the nonnegative integer cube root; never uses floats."""
    if n < 0:
        raise ValueError("floor_cuberoot expects a nonnegative integer")
    if n < 2:
        return n
    x = 1 << ((n.bit_length() + 2) // 3)
    while True:
        candidate = (2 * x + n // (x * x)) // 3
        if candidate >= x:
            return x
        x = candidate


def signed_random_integer(rng: random.Random, config: SearchConfig, residue: int) -> int:
    """Sample a signed integer directly in one allowed residue class.

    Choose digit band and sign first, then sample uniformly within the
    corresponding step-3 progression, with no repeated rejection sampling.
    """
    if residue not in (1, 2) or not config.residue_bands[residue - 1]:
        raise ValueError("没有可用的模 3 余数类别。")
    sign_choices = rng.choice(config.residue_bands[residue - 1])
    sign, first, count = rng.choice(sign_choices)
    return sign * (first + 3 * rng.randrange(count))


def _sample_in_pair_class(config: SearchConfig, rng: random.Random, residue: int) -> int:
    low, high = rng.choice(config.digit_bands)
    if rng.getrandbits(1):
        low, high = -high, -low
    first = low + (residue - low) % PAIR_PERIOD
    return first + PAIR_PERIOD * rng.randrange((high - first) // PAIR_PERIOD + 1)


def _sample_admissible_pair(config: SearchConfig, rng: random.Random) -> tuple[int, int, int]:
    residue, base, prime_options = rng.choice(_pair_residue_tables(TARGETS))
    x_class = y_class = base
    for options in prime_options:
        x_term, y_term = rng.choice(options)
        x_class += x_term
        y_class += y_term
    return (residue, _sample_in_pair_class(config, rng, x_class),
            _sample_in_pair_class(config, rng, y_class))


def nearest_cancellation_z(pair_sum: int, residue: int, minimum: int, maximum: int) -> int | None:
    """Closest permitted z in the residue and magnitude ranges, exactly.

    z³ is monotone; in each of the two signed intervals the minimum is at a
    permitted neighbour of the real cube root or an interval endpoint.
    """
    if residue not in (1, 2) or not 1 <= minimum <= maximum:
        raise ValueError("z 的范围或余数不合法。")
    root = floor_cuberoot(abs(pair_sum))
    center = -root if pair_sum > 0 else root
    candidates = []
    for low, high in ((-maximum, -minimum), (minimum, maximum)):
        clamped = min(high, max(low, center))
        below = clamped - (clamped - residue) % 3
        for z in (below - 3, below, below + 3):
            if low <= z <= high:
                candidates.append(z)
    if not candidates:
        return None
    return min(candidates, key=lambda z: abs(pair_sum + z**3))


def generate_candidate(config: SearchConfig, rng: random.Random):
    """Generate a random triple, using cancellation for most trials.

    Wide digit bands sample x, y directly from the pair sieve's allowed
    classes. Narrow bands use the same necessary constraints by rejection.
    z has the same residue modulo 3 and usually best cancels x³+y³. The
    1/16 random-z branch allows every feasible triple to appear.
    """
    if config.sample_pairs_directly:
        residue, x, y = _sample_admissible_pair(config, rng)
    else:
        residue = rng.randrange(2) + 1
        x = signed_random_integer(rng, config, residue)
        y = signed_random_integer(rng, config, residue)
    pair_sum = x**3 + y**3
    if not config.sample_pairs_directly and not possible_pair(pair_sum):
        return None
    if rng.randrange(16) == 0:
        z = signed_random_integer(rng, config, residue)
    else:
        z = nearest_cancellation_z(pair_sum, residue, config.minimum, config.maximum)
        if z is None:
            return None
    return x, y, z, pair_sum


def classify_sum(value: int) -> tuple[bool, bool]:
    """First check for a positive three-digit result, then the fixed targets."""
    three_digits = 100 <= value <= 999
    return three_digits, three_digits and value in TARGETS


def result_digit_limit(maximum: int) -> int:
    return len(str(3 * maximum**3))


def search_worker(config: SearchConfig, worker_id: int, stop_event, messages) -> None:
    """Spawn-safe worker; sends counters and verified hits, never writes files."""
    rounds = three_digit = 0
    digit_counts = []
    rng = random.Random(config.seed + worker_id * 0x9E3779B97F4A7C15)
    last_report = time.monotonic()

    def report(kind="progress"):
        messages.put({"type": kind, "worker": worker_id, "tested": sum(digit_counts),
                      "three_digit": three_digit, "rounds": rounds,
                      "digit_counts": tuple(digit_counts)})

    try:
        validate_config(config)
        digit_counts = [0] * result_digit_limit(config.maximum)
        # The thresholds map abs(total) to a digit count without string conversion.
        thresholds = tuple(10**digits for digits in range(1, len(digit_counts)))
        report()
        while not stop_event.is_set():
            # Event.is_set() takes a multiprocessing lock. Check between
            # short batches so workers do not contend for it on every draw.
            for _ in range(WORK_BATCH_SIZE):
                rounds += 1
                candidate = generate_candidate(config, rng)
                if candidate is None:
                    continue
                x, y, z, pair_sum = candidate
                # This exact sum is computed before either of the requested checks.
                total = pair_sum + z**3
                digit_counts[bisect_right(thresholds, abs(total))] += 1
                is_three_digit, matches = classify_sum(total)
                three_digit += int(is_three_digit)
                if matches:
                    messages.put({"type": "found", "worker": worker_id,
                                  "target": total, "triple": (x, y, z)})
            now = time.monotonic()
            if now - last_report >= 0.5:
                report()
                last_report = now
    except BaseException:
        messages.put({"type": "error", "worker": worker_id, "error": traceback.format_exc()})
        stop_event.set()
    finally:
        report("done")


def drain_messages(messages):
    while True:
        try:
            yield messages.get_nowait()
        except queue.Empty:
            return
